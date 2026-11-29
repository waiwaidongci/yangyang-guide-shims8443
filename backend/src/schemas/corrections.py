from pydantic import BaseModel, ConfigDict, constr
from typing import Annotated


class CorrectionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    site_a: Annotated[str, constr(strip_whitespace=True, min_length=1, max_length=80)]
    site_b: Annotated[str, constr(strip_whitespace=True, min_length=1, max_length=80)]
    reason: Annotated[str, constr(strip_whitespace=True, min_length=4, max_length=1000)]


class CorrectionRevoke(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    reason: Annotated[str, constr(strip_whitespace=True, min_length=4, max_length=1000)]


class CorrectionInfo(BaseModel):
    id: int
    dataset_id: int
    site_a: str
    site_b: str
    reason: str
    status: str
    created_at: str
    revoked_at: str | None
    revoke_reason: str | None


class CorrectionResult(CorrectionInfo):
    roster_fingerprint: str
    affected_runs: int


class SiteGroup(BaseModel):
    canonical_site: str
    original_sites: list[str]


class SiteGrouping(BaseModel):
    fingerprint: str
    groups: list[SiteGroup]
    sites_by_split: dict[str, list[str]]
