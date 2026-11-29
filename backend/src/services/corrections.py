"""工地编号更正的应用、撤销与受影响运行的失效处理。

设计要点：
- 更正按台账隔离，串联关系单独保存，原始台账行永远不改写。
- apply / revoke 在同一事务内先锁定台账行，保证并发更正串行。
- 用有效名单指纹判断哪些旧运行真正受影响：只有训练/留出归属或
  待备料分组变化时才失效；未受影响的报告照常导出。
- 受影响运行的旧分数照存（result 不删），原签核置为失效、运行标记
  stale，必须用新名单重算并重新签核后才能恢复正式导出。
"""

from fastapi import HTTPException
from sqlalchemy import select

from src.domain.aliases import SiteLink, build_ledger, normalize_link
from src.domain.records import parse_rows
from src.models.correction import SiteCorrection
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run
from src.services.audit import record, utc_stamp


def correction_info(correction: SiteCorrection) -> dict:
    return {
        'id': correction.id,
        'dataset_id': correction.dataset_id,
        'site_a': correction.site_a,
        'site_b': correction.site_b,
        'reason': correction.reason,
        'status': correction.status,
        'created_at': correction.created_at,
        'revoked_at': correction.revoked_at,
        'revoke_reason': correction.revoke_reason,
    }


def list_corrections(session, dataset_id):
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise LookupError('找不到来源台账')
    statement = select(SiteCorrection).where(SiteCorrection.dataset_id == dataset_id).order_by(SiteCorrection.id)
    return [correction_info(item) for item in session.scalars(statement)]


def active_links(session, dataset_id) -> list[SiteLink]:
    statement = (select(SiteCorrection)
                 .where(SiteCorrection.dataset_id == dataset_id, SiteCorrection.status == 'active')
                 .order_by(SiteCorrection.id))
    return [SiteLink(item.site_a, item.site_b) for item in session.scalars(statement)]


def current_groups(session, dataset: Dataset) -> dict:
    ledger = build_ledger(parse_rows(dataset.rows), active_links(session, dataset.id))
    return {
        'fingerprint': ledger.fingerprint,
        'groups': [{'canonical_site': root, 'original_sites': list(members)}
                   for root, members in ledger.groups.items()],
        'sites_by_split': {
            split: sorted({row.site_id for row in ledger.rows if row.split == split})
            for split in ('train', 'holdout', 'pending')
        },
    }


def _fingerprint_with(session, dataset, extra_links=()):
    """在显式给定的串联集合上计算名单指纹，先于任何落库完成校验。"""
    links = active_links(session, dataset.id)
    ledger = build_ledger(parse_rows(dataset.rows), [*links, *extra_links])
    return ledger.fingerprint


def _invalidate_affected(session, dataset_id, fingerprint, reason, actor_id):
    """名单指纹不一致的运行全部失效；旧结果保留，签核置为失效。"""
    affected = 0
    statement = select(Run).where(Run.dataset_id == dataset_id).with_for_update()
    for run in session.scalars(statement):
        if run.roster_fingerprint is not None and run.roster_fingerprint != fingerprint:
            run.stale = True
            affected += 1
            review = session.get(Review, run.id)
            if review is not None and review.invalidated_at is None:
                review.invalidated_at = utc_stamp()
                review.invalidated_reason = reason
                record(session, 'review.invalidated', run.id, actor_id)
    return affected


def apply_correction(session, dataset_id, payload, actor):
    dataset = session.scalar(select(Dataset).where(Dataset.id == dataset_id).with_for_update())
    if dataset is None:
        raise LookupError('找不到来源台账')
    link = normalize_link(payload.site_a, payload.site_b)
    existing = session.scalar(
        select(SiteCorrection).where(
            SiteCorrection.dataset_id == dataset_id,
            SiteCorrection.site_a == link.site_a, SiteCorrection.site_b == link.site_b,
            SiteCorrection.status == 'active',
        ).with_for_update())
    if existing is not None:
        raise HTTPException(409, '这两个工地编号已经处于串联状态。')

    # 先在候选串联集合上计算指纹：未知工地等结构错误在此抛出，落库尚未发生。
    fingerprint = _fingerprint_with(session, dataset, [link])
    correction = SiteCorrection(
        dataset_id=dataset_id, site_a=link.site_a, site_b=link.site_b, reason=payload.reason,
        status='active', created_by=actor.id, created_at=utc_stamp(),
    )
    session.add(correction)
    session.flush()
    # 用包含新串联的完整名单让受影响的旧运行/签核失效。
    affected = _invalidate_affected(
        session, dataset_id, fingerprint,
        f'工地串联更正 {link.site_a} = {link.site_b} 改变有效名单，原签核失效，需重算重签。', actor.id)
    record(session, 'correction.applied', correction.id, actor.id)
    session.commit()
    return {**correction_info(correction), 'roster_fingerprint': fingerprint, 'affected_runs': affected}


def revoke_correction(session, correction_id, payload, actor):
    correction = session.get(SiteCorrection, correction_id, with_for_update=True)
    if correction is None:
        raise LookupError('找不到工地更正记录')
    if correction.status != 'active':
        raise HTTPException(409, '该更正已经撤销，不能重复撤销。')
    dataset = session.scalar(select(Dataset).where(Dataset.id == correction.dataset_id).with_for_update())

    # 先按“撤销后剩余的串联”计算目标指纹，再落撤销状态。
    remaining = [link for link in active_links(session, dataset.id)
                 if not (link.site_a == correction.site_a and link.site_b == correction.site_b)]
    fingerprint = build_ledger(parse_rows(dataset.rows), remaining).fingerprint

    correction.status = 'revoked'
    correction.revoked_at = utc_stamp()
    correction.revoked_by = actor.id
    correction.revoke_reason = payload.reason
    session.flush()
    reason = f'撤销工地串联更正 {correction.site_a} = {correction.site_b}，名单恢复，需按当前名单重算重签。'
    affected = _invalidate_affected(session, dataset.id, fingerprint, reason, actor.id)
    record(session, 'correction.revoked', correction.id, actor.id)
    session.commit()
    return {**correction_info(correction), 'roster_fingerprint': fingerprint, 'affected_runs': affected}
