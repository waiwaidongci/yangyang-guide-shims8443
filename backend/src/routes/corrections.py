from fastapi import APIRouter

from src.controllers.dependencies import Actor, Db, Writer
from src.schemas.corrections import CorrectionCreate, CorrectionInfo, CorrectionResult, CorrectionRevoke, SiteGrouping
from src.services import corrections

router = APIRouter(prefix='/datasets/{dataset_id}/corrections')


@router.get('', response_model=list[CorrectionInfo])
def list_all(dataset_id: int, session: Db, actor: Actor):
    return corrections.list_corrections(session, dataset_id)


@router.get('/groups', response_model=SiteGrouping)
def groups(dataset_id: int, session: Db, actor: Actor):
    from src.services.catalog import get_dataset
    return corrections.current_groups(session, get_dataset(session, dataset_id))


@router.post('', response_model=CorrectionResult, status_code=201)
def apply(dataset_id: int, payload: CorrectionCreate, session: Db, actor: Writer):
    return corrections.apply_correction(session, dataset_id, payload, actor)


@router.post('/{correction_id}/revoke', response_model=CorrectionResult)
def revoke(dataset_id: int, correction_id: int, payload: CorrectionRevoke, session: Db, actor: Writer):
    return corrections.revoke_correction(session, correction_id, payload, actor)
