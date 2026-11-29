import json
import logging

from sqlalchemy import select, update

from src.config.database import Session
from src.constants.workflow import RunStatus
from src.domain.aliases import SiteLink, build_ledger
from src.domain.evaluation import analyze
from src.domain.records import parse_rows
from src.models.correction import SiteCorrection
from src.models.dataset import Dataset
from src.models.run import Run
from src.services import corrections
from src.services.audit import record


def recover_jobs():
    with Session.begin() as session:
        session.execute(update(Run).where(Run.status == RunStatus.RUNNING).values(status=RunStatus.QUEUED))


def claim():
    with Session.begin() as session:
        run = session.scalar(select(Run).where(Run.status == RunStatus.QUEUED)
                             .order_by(Run.id).limit(1).with_for_update(skip_locked=True))
        if run is None:
            return None
        run.status = RunStatus.RUNNING
        dataset = session.get(Dataset, run.dataset_id)
        links = [(item.site_a, item.site_b) for item in session.scalars(
            select(SiteCorrection)
            .where(SiteCorrection.dataset_id == run.dataset_id, SiteCorrection.status == 'active')
            .order_by(SiteCorrection.id))]
        record(session, 'run.started', run.id)
        return run.id, dataset.rows, run.settings, links


def execute(job):
    run_id, rows, settings, link_pairs = job
    links = [SiteLink(site_a, site_b) for site_a, site_b in link_pairs]
    result = None
    error_message = None
    try:
        result = analyze(parse_rows(rows), settings, links)
        if not result['items']:
            raise ValueError('输入台账未生成可复核条目')
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except ValueError as error:
        result = None
        error_message = str(error)
    except Exception:
        logging.getLogger(__name__).exception('计算运行 %s 失败', run_id)
        result = None
        error_message = '计算遇到内部错误，请检查台账后重试。'
    with Session.begin() as session:
        run = session.get(Run, run_id)
        run.status = RunStatus.FAILED if error_message is not None else RunStatus.COMPLETED
        run.result = result
        run.error = error_message
        if result is not None:
            fingerprint = result['details']['roster_fingerprint']
            active = session.scalars(
                select(SiteCorrection)
                .where(SiteCorrection.dataset_id == run.dataset_id, SiteCorrection.status == 'active')
                .order_by(SiteCorrection.id)).all()
            run.correction_ids = [item.id for item in active]
            run.roster_fingerprint = fingerprint
            dataset = session.get(Dataset, run.dataset_id)
            current = build_ledger(parse_rows(dataset.rows),
                                   corrections.active_links(session, run.dataset_id)).fingerprint
            # 计算期间名单被更正：旧结果照存，但标记过期，即使晚完成也不能签发。
            if current != fingerprint:
                run.stale = True
                record(session, 'run.superseded', run.id)
        record(session, 'run.' + run.status, run.id)
