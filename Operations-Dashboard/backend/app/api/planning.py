"""Schedule Planning (PPIO centralized planning, Phase 1).

READ  - Admin, PPIO members (Supervisor and Technician alike) and SHIFT movement Supervisors, who
        shed locomotives in and need to see whether PPIO has planned them.
WRITE - initial schedule assignment: Admin and PPIO members only (require_schedule_planner).
        Every rule - unplanned only, in shed only, effective start within [arrival, now], one
        winner under concurrency, atomic package + stages - is enforced in
        schedule_planning_service, identically for an Admin.

Schedule revision is Phase 2 and has no route here.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from app.clients.bldcms import BLDCMSClient
from app.clients.loco_master import LocoMasterClient
from app.core.authz import require_planning_reader, require_schedule_planner
from app.db.models import User
from app.db.session import get_db
from app.services import schedule_planning_service
from app.services.bldcms_client import get_bldcms_client
from app.services.loco_master_client import get_loco_master_client

router = APIRouter(prefix="/api/planning", tags=["schedule-planning"])


class AssignScheduleRequest(BaseModel):
    schedule_family: str = Field(..., min_length=1)
    schedule_variant: str = Field(..., min_length=1)
    #: When the scheduled maintenance is effective from. May be retrospective, never before Shed In.
    effective_from: AwareDatetime
    remarks: str | None = Field(default=None, max_length=1000)


@router.get("/schedule-options")
def get_schedule_options(_user: User = Depends(require_planning_reader)) -> list[dict]:
    return schedule_planning_service.schedule_options()


@router.get("/visits")
def list_planning_visits(
    state: str = Query(default="all", pattern="^(unplanned|planned|all)$"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_planning_reader),
) -> list[dict]:
    return schedule_planning_service.list_planning_visits(db, state)


@router.get("/visits/{visit_id}")
def get_planning_visit(visit_id: int, db: Session = Depends(get_db),
                       _user: User = Depends(require_planning_reader)) -> dict:
    return schedule_planning_service.get_planning_visit(db, visit_id)


@router.get("/visits/{visit_id}/history")
def get_planning_history(visit_id: int, db: Session = Depends(get_db),
                         _user: User = Depends(require_planning_reader)) -> list[dict]:
    return schedule_planning_service.planning_history(db, visit_id)


@router.post("/visits/{visit_id}/schedule")
def assign_initial_schedule(
    visit_id: int,
    payload: AssignScheduleRequest,
    db: Session = Depends(get_db),
    loco_client: LocoMasterClient = Depends(get_loco_master_client),
    bldcms_client: BLDCMSClient | None = Depends(get_bldcms_client),
    current_user: User = Depends(require_schedule_planner),
) -> dict:
    result = schedule_planning_service.assign_initial_schedule(
        db, loco_client, bldcms_client, visit_id,
        schedule_family=payload.schedule_family.strip().upper(),
        schedule_variant=payload.schedule_variant.strip().upper(),
        effective_from=payload.effective_from,
        remarks=payload.remarks,
        actor=current_user,
    )
    # Migration 096: Test Before / Test After recorded before planning - let the new stages reflect them now.
    if result.get("schedule_family") == "MINOR" and bldcms_client is not None:
        schedule_planning_service.reconcile_after_assignment(db, bldcms_client, visit_id)
    return result


# ============================================ PPIO Phase 2B: schedule revision (disabled by default) ==
# Off unless PPIO_SCHEDULE_REVISION_ENABLED=1 (404 otherwise). PPIO members only - enforced in
# schedule_revision_service, which also does every other check. Preview is read-only; confirm applies
# atomically under the visit's EXCLUSIVE scope lock and only if the preview token still matches.

class RevisionRequest(BaseModel):
    schedule_family: str = Field(..., min_length=1)
    schedule_variant: str = Field(..., min_length=1)
    effective_from: AwareDatetime
    reason: str = Field(..., min_length=1, max_length=1000)
    expected_revision: int = Field(..., ge=1)


class RevisionConfirmRequest(RevisionRequest):
    preview_token: str = Field(..., min_length=64, max_length=64)


@router.post("/visits/{visit_id}/schedule/preview")
def preview_schedule_revision(visit_id: int, payload: RevisionRequest, db: Session = Depends(get_db),
                              bldcms_client: BLDCMSClient | None = Depends(get_bldcms_client),
                              current_user: User = Depends(require_schedule_planner)) -> dict:
    from app.services import schedule_revision_service as svc

    return svc.preview(db, bldcms_client, visit_id, schedule_family=payload.schedule_family.strip().upper(),
                       schedule_variant=payload.schedule_variant.strip().upper(), effective_from=payload.effective_from,
                       reason=payload.reason, expected_revision=payload.expected_revision, actor=current_user)


@router.post("/visits/{visit_id}/schedule/revise")
def confirm_schedule_revision(visit_id: int, payload: RevisionConfirmRequest, db: Session = Depends(get_db),
                              bldcms_client: BLDCMSClient | None = Depends(get_bldcms_client),
                              current_user: User = Depends(require_schedule_planner)) -> dict:
    from app.services import schedule_revision_service as svc

    return svc.confirm(db, bldcms_client, visit_id, schedule_family=payload.schedule_family.strip().upper(),
                       schedule_variant=payload.schedule_variant.strip().upper(), effective_from=payload.effective_from,
                       reason=payload.reason, expected_revision=payload.expected_revision,
                       preview_token=payload.preview_token, actor=current_user)


@router.get("/visits/{visit_id}/revisions")
def list_schedule_revisions(visit_id: int, db: Session = Depends(get_db),
                            _user: User = Depends(require_planning_reader)) -> list[dict]:
    from app.services import schedule_revision_service as svc

    return svc.list_revisions(db, visit_id)


@router.get("/visits/{visit_id}/packages/{version}")
def get_package_version(visit_id: int, version: int, db: Session = Depends(get_db),
                        _user: User = Depends(require_planning_reader)) -> dict:
    from app.services import schedule_revision_service as svc

    return svc.get_package_version(db, visit_id, version)
