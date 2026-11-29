import json

from fastapi import HTTPException
from sqlalchemy import select

from src.constants.workflow import Decision, Role, RunStatus
from src.domain.spec import PARAMETERS
from src.models.review import Review
from src.models.run import Run
from src.services.audit import record, utc_stamp
from src.services.catalog import get_dataset
from src.services.queue import notify_worker


def run_info(run, review):
    fields = ('id', 'label', 'dataset_id', 'created_at', 'status', 'settings',
              'roster_fingerprint', 'stale', 'correction_ids')
    return {**{key: getattr(run, key) for key in fields},
            'decision': review.decision if review else None,
            'review_invalidated': bool(review and review.invalidated_at)}


def _review_effective(review):
    return review is not None and review.decision == Decision.APPROVED and review.invalidated_at is None


def list_runs(session, actor):
    statement = select(Run, Review).outerjoin(Review, Run.id == Review.run_id).order_by(Run.id.desc()).limit(100)
    rows = [(run, review) for run, review in session.execute(statement)]
    if actor.role == Role.VIEWER:
        # 查阅账号只看名单仍有效、签核未失效的获批报告。
        rows = [(run, review) for run, review in rows
                if _review_effective(review) and not run.stale]
    return [run_info(run, review) for run, review in rows]


def get_run(session, run_id, actor):
    run = session.get(Run, run_id)
    review = session.get(Review, run_id)
    if run is None:
        raise LookupError('找不到可查看的运行')
    if actor.role == Role.VIEWER and not (_review_effective(review) and not run.stale):
        raise LookupError('找不到可查看的运行')
    return run, review


def create_run(session, payload, actor):
    get_dataset(session, payload.dataset_id)
    if payload.settings.keys() - PARAMETERS.keys():
        raise ValueError('存在本项目未定义的运行参数')
    json.dumps(payload.settings, allow_nan=False)
    run = Run(label=payload.label, dataset_id=payload.dataset_id, created_by=actor.id,
              created_at=utc_stamp(), status=RunStatus.QUEUED, settings=payload.settings,
              correction_ids=[], stale=False)
    session.add(run)
    session.flush()
    record(session, 'run.queued', run.id, actor.id)
    session.commit()
    notify_worker()
    return run_info(run, None)


def export_table(session, run_id, key, actor):
    run, review = get_run(session, run_id, actor)
    if not _review_effective(review):
        raise HTTPException(409, '复核通过且签核仍有效时才可下载正式 CSV；名单已变化，需重算并重新签核。')
    if run.stale:
        raise HTTPException(409, '该结果依据的工地名单已过期，重算获批后才能正式导出。')
    if key == 'items':
        rows = run.result['items']
        columns = list(dict.fromkeys(column for row in rows for column in row))
        return {'key': key, 'columns': columns, 'rows': rows}
    if key == 'metrics':
        rows = [{'metric': metric, 'value': value if type(value) in (int, float) else json.dumps(value, ensure_ascii=False)}
                for metric, value in run.result['metrics'].items()]
        return {'key': key, 'columns': ['metric', 'value'], 'rows': rows}
    raise LookupError('找不到结果表')
