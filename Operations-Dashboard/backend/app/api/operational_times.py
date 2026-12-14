"""Workflow v2 (migration 099): authorised, audited entry/correction of operational times."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db.models import ShedVisitTimestampCorrection, User
from app.db.session import get_db
from app.services import operational_time_service as svc

router = APIRouter(prefix="/api/shed-visits", tags=["operational-times"])


class OperationalTimeCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str = Field(pattern="^(INSPECTION_COMPLETED_AT|TEST_AFTER_COMPLETED_AT|ASSIGNMENT_RECTIFIED_AT)$")
    value: datetime
    reason: str = Field(min_length=5, max_length=1000)
    assignment_id: int | None = Field(default=None, gt=0)


def _out(r: ShedVisitTimestampCorrection) -> dict:
    return {"id": r.id, "shed_visit_id": r.shed_visit_id, "target": r.target, "target_id": r.target_id,
            "old_value": r.old_value, "new_value": r.new_value, "actor_employee_id": r.actor_employee_id,
            "reason": r.reason, "changed_at": r.changed_at}


@router.post("/{visit_id}/operational-times")
def correct_operational_time(visit_id: int, payload: OperationalTimeCorrection, db: Session = Depends(get_db),
                             user: User = Depends(get_current_user)) -> dict:
    return _out(svc.correct(db, visit_id, target=payload.target, value=payload.value, reason=payload.reason,
                            actor=user, assignment_id=payload.assignment_id))


@router.get("/{visit_id}/operational-times")
def list_operational_time_corrections(visit_id: int, db: Session = Depends(get_db),
                                      user: User = Depends(get_current_user)) -> dict:
    from app.core.authz import can_read_operations_org_wide, can_manage_loco_movement
    if not (can_read_operations_org_wide(user) or can_manage_loco_movement(user)):
        from app.services.workflow_common import error
        raise error(403, "FORBIDDEN", "Not permitted.")
    from app.db.models import Booking, BookingSectionAssignment, Section, ShedVisit, ShedVisitStage
    from app.services.workflow_common import get_visit_or_404
    from app.core.authz import can_use_admin_functions
    visit = get_visit_or_404(db, visit_id)
    ta = (db.query(ShedVisitStage).filter(ShedVisitStage.shed_visit_id == visit_id, ShedVisitStage.retired_at.is_(None),
                                          ShedVisitStage.stage_type == "TEST_AFTER").one_or_none())
    assignments = (db.query(BookingSectionAssignment, Booking, Section)
                   .join(Booking, Booking.id == BookingSectionAssignment.booking_id)
                   .join(Section, Section.id == BookingSectionAssignment.section_id)
                   .filter(Booking.shed_visit_id == visit_id, BookingSectionAssignment.status == "ATTENDED")
                   .order_by(BookingSectionAssignment.id).all())
    rows = (db.query(ShedVisitTimestampCorrection).filter(ShedVisitTimestampCorrection.shed_visit_id == visit_id)
            .order_by(ShedVisitTimestampCorrection.id).all())
    return {
        "workflow_version": getattr(visit, "workflow_version", 1) or 1,
        "can_correct": (getattr(visit, "workflow_version", 1) == 2 and visit.status != "CANCELLED"
                        and (can_use_admin_functions(user) or can_manage_loco_movement(user))),
        "arrival_at": visit.arrival_at, "departed_at": visit.departed_at,
        "inspection_completed_at": visit.inspection_completed_at,
        "test_after_completed_at": ta.completed_at if ta is not None and ta.status == "COMPLETED" else None,
        "assignments": [{"assignment_id": a.id, "booking_id": b.id, "section_code": sec.code, "description": b.description,
                         "attended_at": a.attended_at, "rectified_at": a.rectified_at} for a, b, sec in assignments],
        "history": [_out(r) for r in rows],
    }
