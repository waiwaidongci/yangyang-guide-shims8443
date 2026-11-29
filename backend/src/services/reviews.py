from fastapi import HTTPException
from sqlalchemy import select

from src.constants.workflow import RunStatus
from src.domain.aliases import SiteLink, build_ledger
from src.domain.records import parse_rows
from src.models.correction import SiteCorrection
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run
from src.services.audit import record, utc_stamp


def review_info(review):
    return {
        'run_id': review.run_id, 'decision': review.decision, 'note': review.note,
        'created_at': review.created_at,
        'invalidated_at': review.invalidated_at, 'invalidated_reason': review.invalidated_reason,
    }


def _current_fingerprint(session, run):
    links = [item for item in session.scalars(
        select(SiteCorrection)
        .where(SiteCorrection.dataset_id == run.dataset_id, SiteCorrection.status == 'active')
        .order_by(SiteCorrection.id))]
    dataset = session.get(Dataset, run.dataset_id)
    ledger = build_ledger(parse_rows(dataset.rows),
                          [SiteLink(item.site_a, item.site_b) for item in links])
    return ledger.fingerprint


def submit(session, run_id, payload, actor):
    run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
    if not run:
        raise LookupError('找不到运行')
    if run.status != RunStatus.COMPLETED or session.get(Review, run_id):
        raise HTTPException(409, '仅可复核一次，且计算必须成功完成')
    # 签发瞬间再核对一次名单：重算与更正并发时，受影响的旧结果即使晚完成也不能签发。
    if run.stale or run.roster_fingerprint != _current_fingerprint(session, run):
        run.stale = True
        session.commit()
        raise HTTPException(409, '计算依据的工地名单已变化，旧结果不能签发，请按当前名单重新计算。')
    review = Review(run_id=run_id, reviewer_id=actor.id, decision=payload.decision,
                    note=payload.note, created_at=utc_stamp())
    session.add(review)
    record(session, 'review.' + payload.decision, run_id, actor.id)
    session.commit()
    return review_info(review)
