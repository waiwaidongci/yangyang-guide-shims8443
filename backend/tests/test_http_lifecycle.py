"""通过 HTTP 层验证更正全流程、角色权限与导出恢复。"""

import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_db = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
_db.close()
os.environ['DATABASE_URL'] = f'sqlite:///{_db.name}'
os.environ['SEED_DEMO'] = 'false'

from src.constants.workflow import Role  # noqa: E402
from src.main import app  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.config.database import Session  # noqa: E402
from src.utils.security import hash_password  # noqa: E402


@pytest.fixture(scope='module')
def client():
    # 没有 redis/常驻 worker，把唤醒钩子替换为同步执行，模拟 worker 立即处理任务。
    from src.services import execution
    from src.services import runs as runs_service

    def drain():
        job = execution.claim()
        while job is not None:
            execution.execute(job)
            job = execution.claim()

    runs_service.notify_worker = drain
    with TestClient(app) as test_client:
        with Session() as session:
            from sqlalchemy import select
            for role in Role:
                email = f'{role.value}@t.local'
                if session.scalar(select(Account).where(Account.email == email)) is None:
                    session.add(Account(email=email, role=role,
                                        password_hash=hash_password('Demo-2611!')))
            session.commit()
        yield test_client


def _token(client, role):
    resp = client.post('/api/auth/login', json={'email': f'{role}@t.local', 'password': 'Demo-2611!'})
    assert resp.status_code == 200
    return resp.json()['access_token']


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def test_http_correction_lifecycle(client):
    analyst = _token(client, 'analyst')
    admin = _token(client, 'admin')
    viewer = _token(client, 'viewer')

    # 导入演示台账。
    csv_text = client.get('/api/datasets/demo.csv', headers=_auth(analyst)).text
    payload = {'name': 'HTTP全流程台账', 'csv': csv_text}
    created = client.post('/api/datasets', json=payload, headers=_auth(analyst))
    assert created.status_code == 201
    dataset_id = created.json()['id']

    # 跑一次并由负责人获批。
    run = client.post('/api/runs', json={'dataset_id': dataset_id, 'label': 'HTTP试算', 'settings': {}},
                      headers=_auth(analyst))
    assert run.status_code == 202
    run_id = run.json()['id']

    detail = client.get(f'/api/runs/{run_id}', headers=_auth(analyst)).json()
    assert detail['status'] == 'completed'
    review = client.post(f'/api/runs/{run_id}/review',
                         json={'decision': 'approved', 'note': 'HTTP 流程复核通过'}, headers=_auth(admin))
    assert review.status_code == 201

    # 正式导出可用。
    export = client.get(f'/api/runs/{run_id}/export/items', headers=_auth(viewer))
    assert export.status_code == 200

    # 分析员无权撤销/复核，viewer 无权建更正。
    forbidden = client.post(f'/api/datasets/{dataset_id}/corrections',
                            json={'site_a': 'HY-FJ', 'site_b': 'HY-WS', 'reason': 'HTTP 越权尝试'},
                            headers=_auth(viewer))
    assert forbidden.status_code == 403

    # 分析员建立改变名单的更正。
    correction = client.post(f'/api/datasets/{dataset_id}/corrections',
                             json={'site_a': 'HY-FJ', 'site_b': 'HY-WS', 'reason': '同一工地换过编号'},
                             headers=_auth(analyst))
    assert correction.status_code == 201
    body = correction.json()
    assert body['affected_runs'] >= 1

    # 旧报告对 viewer 立即隐藏，正式导出被拦截。
    assert client.get(f'/api/runs/{run_id}', headers=_auth(viewer)).status_code == 404
    blocked = client.get(f'/api/runs/{run_id}/export/items', headers=_auth(admin))
    assert blocked.status_code == 409

    # 旧结果补签被拒。
    resign = client.post(f'/api/runs/{run_id}/review',
                         json={'decision': 'approved', 'note': '试图给旧结果补签'}, headers=_auth(admin))
    assert resign.status_code == 409

    # 重算（同步执行）。
    rerun = client.post('/api/runs', json={'dataset_id': dataset_id, 'label': 'HTTP重算', 'settings': {}},
                        headers=_auth(analyst)).json()
    rerun_id = rerun['id']
    detail = client.get(f'/api/runs/{rerun_id}', headers=_auth(analyst)).json()
    assert detail['status'] == 'completed' and detail['stale'] is False

    # 重签后 viewer 恢复正式导出。
    review2 = client.post(f'/api/runs/{rerun_id}/review',
                          json={'decision': 'approved', 'note': '按新名单重算后复核'}, headers=_auth(admin))
    assert review2.status_code == 201
    export2 = client.get(f'/api/runs/{rerun_id}/export/metrics', headers=_auth(viewer))
    assert export2.status_code == 200

    # 更正可查询，分组接口反映整组退出训练。
    groups = client.get(f'/api/datasets/{dataset_id}/corrections/groups', headers=_auth(analyst)).json()
    assert groups['fingerprint'] == detail['roster_fingerprint']
    fj = next(g for g in groups['groups'] if 'HY-FJ' in g['original_sites'])
    assert set(fj['original_sites']) == {'HY-FJ', 'HY-WS'}
