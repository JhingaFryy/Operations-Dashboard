"""Workflow v2 (migration 099): authorised entry and correction of OPERATIONAL times, always audited.

Operational times describe physical events and may be recorded retrospectively in any order: physical schedule
completion, Test After performed, defect rectified. System times (created/updated/submitted/approved/signed and audit
rows) are never touched here. Bounds kept for every operational time: not before Shed In, not in the future, and not
after Shed Out (Shed Out stays the final physical event); physical order against Ready is kept by the database and by
Mark Ready. Each change writes one append-only shed_visit_timestamp_corrections row: old value, new value, actor,
reason and the actual change time.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import status
from sqlalchemy.orm import Session

from app.core.authz import can_manage_loco_movement, can_use_admin_functions
from app.db.models import (Booking, BookingSectionAssignment, ShedVisit, ShedVisitStage, ShedVisitTimestampCorrection,
                           User)
from app.services.visit_scope_lock import guard_visit_write
from app.services.workflow_common import error, get_visit_or_404
from app.services.workflow_v2 import is_v2

TARGETS = ("INSPECTION_COMPLETED_AT", "TEST_AFTER_COMPLETED_AT", "ASSIGNMENT_RECTIFIED_AT")


def _aware(v: datetime | None) -> datetime | None:
    return None if v is None else (v if v.tzinfo else v.replace(tzinfo=timezone.utc))


def _bounded(visit: ShedVisit, value: datetime, now: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise error(422, "TIMEZONE_REQUIRED", "Provide a date and time with its timezone.")
    value = value.astimezone(timezone.utc)
    if value > now:
        raise error(422, "OPERATIONAL_TIME_IN_FUTURE", f"{label} cannot be in the future.")
    if value < _aware(visit.arrival_at):
        raise error(422, "OPERATIONAL_TIME_BEFORE_SHED_IN", f"{label} cannot be before the locomotive's Shed In.",
                    arrival_at=visit.arrival_at.isoformat())
    if visit.departed_at is not None and value > _aware(visit.departed_at):
        raise error(422, "OPERATIONAL_TIME_AFTER_SHED_OUT", f"{label} cannot be after Shed Out.",
                    departed_at=visit.departed_at.isoformat())
    return value


def validated_rectified_at(db: Session, assignment: BookingSectionAssignment, value: datetime, now: datetime) -> datetime:
    visit = db.query(ShedVisit).join(Booking, Booking.shed_visit_id == ShedVisit.id).filter(
        Booking.id == assignment.booking_id).one()
    if not is_v2(visit):
        raise error(422, "RECTIFIED_AT_NOT_APPLICABLE", "A separate rectification time applies to revised-workflow visits only.")
    return _bounded(visit, value, now, "The rectification time")


def correct(db: Session, visit_id: int, *, target: str, value: datetime, reason: str, actor: User,
            assignment_id: int | None = None) -> ShedVisitTimestampCorrection:
    if not (can_use_admin_functions(actor) or can_manage_loco_movement(actor)):
        raise error(status.HTTP_403_FORBIDDEN, "OPERATIONAL_TIME_FORBIDDEN",
                    "Operational times are recorded by an Admin or a SHIFT (movement) Supervisor.")
    if target not in TARGETS:
        raise error(422, "UNKNOWN_TARGET", f"target must be one of {', '.join(TARGETS)}.")
    reason = " ".join((reason or "").split())
    if len(reason) < 5:
        raise error(422, "REASON_REQUIRED", "A reason is required for an operational time correction.")
    get_visit_or_404(db, visit_id)
    guard_visit_write(db, visit_id)
    now = datetime.now(timezone.utc)
    try:
        visit = db.query(ShedVisit).filter(ShedVisit.id == visit_id).with_for_update().one()
        if not is_v2(visit):
            raise error(409, "OPERATIONAL_TIME_V2_ONLY", "Operational time corrections apply to revised-workflow visits only.")
        if visit.status == "CANCELLED":
            raise error(409, "VISIT_CANCELLED", "This shed visit was cancelled.")
        target_id = None
        if target == "INSPECTION_COMPLETED_AT":
            if visit.inspection_completed_at is None:
                raise error(409, "NOT_RECORDED", "Record Schedule Completion first; this corrects an existing time.")
            new = _bounded(visit, value, now, "Schedule Completion")
            if visit.ready_at is not None and new > _aware(visit.ready_at):
                raise error(422, "COMPLETION_AFTER_READY", "Schedule Completion cannot be after Ready.")
            old, visit.inspection_completed_at = visit.inspection_completed_at, new
        elif target == "TEST_AFTER_COMPLETED_AT":
            stage = (db.query(ShedVisitStage).filter(ShedVisitStage.shed_visit_id == visit.id, ShedVisitStage.retired_at.is_(None),
                                                     ShedVisitStage.stage_type == "TEST_AFTER").with_for_update().one_or_none())
            if stage is None or stage.status != "COMPLETED":
                raise error(409, "NOT_RECORDED", "Test After is not completed; there is no Test After time to correct.")
            new = _bounded(visit, value, now, "The Test After time")
            if visit.ready_at is not None and new > _aware(visit.ready_at):
                raise error(422, "TEST_AFTER_AFTER_READY", "The Test After time cannot be after Ready.")
            target_id, old, stage.completed_at = stage.id, stage.completed_at, new
        else:
            if assignment_id is None:
                raise error(422, "ASSIGNMENT_REQUIRED", "assignment_id is required for a rectification time.")
            a = (db.query(BookingSectionAssignment).join(Booking, Booking.id == BookingSectionAssignment.booking_id)
                 .filter(BookingSectionAssignment.id == assignment_id, Booking.shed_visit_id == visit.id)
                 .with_for_update().one_or_none())
            if a is None or a.status != "ATTENDED":
                raise error(409, "NOT_ATTENDED", "Only an attended defect assignment of this visit has a rectification time.")
            new = _bounded(visit, value, now, "The rectification time")
            target_id, old, a.rectified_at = a.id, a.rectified_at or a.attended_at, new
        row = ShedVisitTimestampCorrection(shed_visit_id=visit.id, target=target, target_id=target_id, old_value=old,
                                           new_value=new, actor_user_id=actor.id, actor_employee_id=actor.employee_id,
                                           reason=reason, changed_at=now)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    except Exception:
        db.rollback()
        raise
