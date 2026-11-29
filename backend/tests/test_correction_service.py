"""更正、失效、重签、导出与并发的服务级集成测试。"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.constants.workflow import Decision, RunStatus
from src.models.review import Review
from src.models.run import Run
from src.services import corrections, execution, reviews, runs


class Payload(SimpleNamespace):
    pass


def _make_run(session, dataset, analyst):
    info = runs.create_run(session, Payload(dataset_id=dataset.id, label='集成试算', settings={}), analyst)
    job = execution.claim()
    assert job is not None and job[0] == info['id']
    execution.execute(job)
    run = session.get(Run, info['id'])
    assert run.status == RunStatus.COMPLETED
    return run


def _approve(session, run, admin):
    return reviews.submit(session, run.id, Payload(decision=Decision.APPROVED, note='已核对输入与计算'), admin)


def test_full_correction_lifecycle_invalidates_and_restores_export(session, dataset, accounts):
    analyst, admin, viewer = accounts['analyst'], accounts['admin'], accounts['viewer']
    run = _make_run(session, dataset, analyst)
    review = _approve(session, run, admin)
    assert review['invalidated_at'] is None

    # 正式导出在签核有效时可用。
    table = runs.export_table(session, run.id, 'items', viewer)
    assert table['rows']

    # 训练工地并入留出工地：整组退出训练，名单变化，旧签核失效、运行标记过期。
    outcome = corrections.apply_correction(
        session, dataset.id, Payload(site_a='HY-FJ', site_b='HY-WS', reason='同一工地更换编号'), analyst)
    assert outcome['affected_runs'] >= 1
    session.expire_all()
    run = session.get(Run, run.id)
    review = session.get(Review, run.id)
    assert run.stale is True and run.result is not None  # 旧分数照存。
    assert review.invalidated_at is not None

    # 过期结果不能再签发；查阅账号看不到失效运行（404），正式导出被拦截（409）。
    with pytest.raises(HTTPException) as blocked:
        reviews.submit(session, run.id, Payload(decision=Decision.APPROVED, note='试图给旧结果补签'), admin)
    assert blocked.value.status_code == 409
    with pytest.raises(LookupError):
        runs.get_run(session, run.id, viewer)
    with pytest.raises(HTTPException) as no_export:
        runs.export_table(session, run.id, 'items', admin)
    assert no_export.value.status_code == 409
    assert all(item['id'] != run.id for item in runs.list_runs(session, viewer))

    # 按当前名单重算并重新获批后，恢复正式导出。
    rerun = _make_run(session, dataset, analyst)
    assert rerun.stale is False and rerun.roster_fingerprint == outcome['roster_fingerprint']
    _approve(session, rerun, admin)
    table = runs.export_table(session, rerun.id, 'metrics', viewer)
    assert table['key'] == 'metrics'


def test_revoke_requires_resign_but_keeps_unaffected_reports(session, dataset, accounts):
    analyst, admin, viewer = accounts['analyst'], accounts['admin'], accounts['viewer']
    affected_run = _make_run(session, dataset, analyst)
    _approve(session, affected_run, admin)

    outcome = corrections.apply_correction(
        session, dataset.id, Payload(site_a='HY-FJ', site_b='HY-HW', reason='两个训练工地实为同一处'), analyst)
    # 纯训练合并：有效名单不变，没有运行受影响，报告照常导出。
    assert outcome['affected_runs'] == 0
    session.expire_all()
    assert session.get(Run, affected_run.id).stale is False
    assert runs.export_table(session, affected_run.id, 'items', viewer)['rows']

    # 再制造一次真正改变名单的合并并撤销。
    changed = corrections.apply_correction(
        session, dataset.id, Payload(site_a='HY-FJ', site_b='HY-WS', reason='合并留出工地'), analyst)
    assert changed['affected_runs'] >= 1
    correction_id = corrections.list_corrections(session, dataset.id)[-1]['id']
    revoked = corrections.revoke_correction(
        session, correction_id, Payload(reason='确认编号仍需分开统计'), analyst)
    # 撤销后名单恢复，指纹回到纯训练合并状态；受影响运行仍需重签。
    assert revoked['status'] == 'revoked'
    session.expire_all()
    stale_run = session.get(Run, affected_run.id)
    review = session.get(Review, affected_run.id)
    assert stale_run.stale is True and review.invalidated_at is not None
    # 失效是黏着的：即使撤销后指纹与最初一致，原签核也不会自动复活。
    with pytest.raises(HTTPException):
        runs.export_table(session, affected_run.id, 'items', admin)
    with pytest.raises(LookupError):
        runs.get_run(session, affected_run.id, viewer)


def test_concurrent_correction_blocks_late_review(session, dataset, accounts):
    analyst, admin = accounts['analyst'], accounts['admin']
    info = runs.create_run(session, Payload(dataset_id=dataset.id, label='并发试算', settings={}), analyst)

    # worker 领取任务后、写回结果前，台账名单被更正。
    job = execution.claim()
    corrections.apply_correction(
        session, dataset.id, Payload(site_a='HY-FJ', site_b='HY-WS', reason='计算期间的编号更正'), analyst)
    execution.execute(job)

    session.expire_all()
    run = session.get(Run, info['id'])
    assert run.status == RunStatus.COMPLETED and run.stale is True  # 晚完成的旧结果不能签发。
    with pytest.raises(HTTPException) as blocked:
        _approve(session, run, admin)
    assert blocked.value.status_code == 409


def test_duplicate_and_unknown_corrections_rejected(session, dataset, accounts):
    analyst = accounts['analyst']
    corrections.apply_correction(
        session, dataset.id, Payload(site_a='HY-FJ', site_b='HY-WS', reason='首次合并'), analyst)
    with pytest.raises(HTTPException) as duplicate:
        corrections.apply_correction(
            session, dataset.id, Payload(site_a='HY-WS', site_b='HY-FJ', reason='重复合并'), analyst)
    assert duplicate.value.status_code == 409
    with pytest.raises(ValueError):
        corrections.apply_correction(
            session, dataset.id, Payload(site_a='HY-FJ', site_b='NO-SUCH', reason='未知工地'), analyst)
    assert len(corrections.list_corrections(session, dataset.id)) == 1


def test_groups_endpoint_reflects_chain_and_revoke(session, dataset, accounts):
    analyst = accounts['analyst']
    # 串联 A-B、B-C 后三个编号同属一个规范工地。
    first = corrections.apply_correction(
        session, dataset.id, Payload(site_a='HY-WS', site_b='HY-XL', reason='留出工地串联1'), analyst)
    second = corrections.apply_correction(
        session, dataset.id, Payload(site_a='HY-XL', site_b='HY-FJ', reason='留出工地串联2'), analyst)
    grouping = corrections.current_groups(session, dataset)
    fj_group = next(group for group in grouping['groups'] if 'HY-FJ' in group['original_sites'])
    assert set(fj_group['original_sites']) == {'HY-FJ', 'HY-WS', 'HY-XL'}
    assert grouping['sites_by_split']['holdout'] == [fj_group['canonical_site']]

    # 撤销 B-C（second）后，HY-FJ 回到训练，WS/XL 仍保持合并。
    corrections.revoke_correction(session, second['id'], Payload(reason='撤销第二段串联'), analyst)
    grouping = corrections.current_groups(session, dataset)
    holdout = grouping['sites_by_split']['holdout']
    assert holdout == ['HY-WS']
    assert 'HY-FJ' in grouping['sites_by_split']['train']
