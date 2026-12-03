from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PublishInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID


class GroupItem(BaseModel):
    profile_label: str
    profile_code: str
    match_kind: str
    predecessor_codes: list[str]
    microzones: list[str]


class VersionItem(BaseModel):
    version_no: int
    run_id: UUID
    dataset_sha256: str
    status: str
    predecessor_version_no: int | None
    published_by: UUID
    published_at: datetime
    withdrawn_at: datetime | None


class VersionDetail(VersionItem):
    groups: list[GroupItem]
    inspection_count: int
    open_count: int
    returned_count: int


class OpenInspectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    microzone_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")


class InspectionItem(BaseModel):
    id: UUID
    version_no: int
    microzone_id: str
    board: str
    position: int
    profile_label: str
    profile_code: str
    basis: dict[str, Any]
    state: str
    opened_by: UUID
    opened_at: datetime
    returned_at: datetime | None


class Slip(BaseModel):
    microzone: str
    profile_code: str


class SlipSheet(BaseModel):
    version_no: int
    slips: list[Slip]
