from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.enums import Role
from src.schemas.profile_codes import (
    InspectionItem,
    OpenInspectionInput,
    PublishInput,
    SlipSheet,
    VersionDetail,
    VersionItem,
)
from src.security import current_user, require
from src.services import profile_codes

router = APIRouter(prefix="/profile-code-board", tags=["Profile-code handoff board"])


@router.post("/versions", response_model=VersionDetail, status_code=201)
def publish_version(data: PublishInput, user=Depends(require(Role.REVIEWER))):
    return profile_codes.publish(data.run_id, user["id"])


@router.post("/withdrawal", response_model=VersionDetail)
def withdraw_active(user=Depends(require(Role.REVIEWER))):
    return profile_codes.withdraw(user["id"])


@router.get("/versions", response_model=list[VersionItem])
def versions(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return profile_codes.list_versions(limit, offset)


@router.get("/versions/{version_no}", response_model=VersionDetail)
def version_detail(version_no: int, _user=Depends(current_user)):
    return profile_codes.version_detail(version_no)


@router.post("/inspections", response_model=InspectionItem, status_code=201)
def open_inspection(data: OpenInspectionInput, user=Depends(require(Role.ANALYST))):
    return profile_codes.open_inspection(data.microzone_id, user["id"])


@router.get("/inspections/{microzone_id}/readback", response_model=InspectionItem)
def readback(microzone_id: str, _user=Depends(current_user)):
    return profile_codes.readback(microzone_id)


@router.get("/paper-slips", response_model=SlipSheet)
def paper_slips(
    version_no: Annotated[int | None, Query(ge=1)] = None,
    _user=Depends(current_user),
):
    return profile_codes.slips(version_no)
