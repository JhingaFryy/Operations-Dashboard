"""PPIO Phase 3: audited shed-visit CANCELLATION and strictly guarded DELETION of an empty visit.

AUTHORITY. Operational visit deletion and cancellation belong to PPIO only (an active PPIO Supervisor or
Technician). Admin holds no implicit authority here, and migration 097 refuses a non-PPIO actor in the
database as well (ppio_visit_action_log actor check), so the rule does not depend on this module.

NOTHING IS DESTROYED THAT IS EVIDENCE. A visit holding any maintenance record - a checksheet of any kind
(including a Test Before / Test After recorded before planning, migration 096), a section sign-off, a
signoff-mode marker, a work package, a schedule revision, a booking, a started/completed/skipped stage or
any event other than its SHED_IN - can only be CANCELLED. Cancellation changes the visit's status to the
terminal CANCELLED and writes the audit record; every checksheet, value, signature, PDF, booking, revision
and package stays exactly where it is. Deletion removes only an empty, unplanned, unstarted, non-MAJOR
IN_SHED visit's mechanical rows (its SHED_IN event and PENDING stages), which are snapshotted into the
audit record first.

FAIL CLOSED where policy is not decided: open bookings (OPEN / IN_PROGRESS / REOPENED) or a section
sign-off that is in progress refuse cancellation - the open work must be resolved first. A MAJOR visit is
never deleted, and is cancelled only before its schedule started and while it holds no protected evidence.
READY / CLOSED (historical) visits are refused.

RACES. The visit's PPIO scope lock is taken EXCLUSIVE first (every scope-dependent writer in both services
holds it SHARED to commit), then the visit row FOR UPDATE; every check runs after both. Migration 097's
write guard takes FOR KEY SHARE on the visit row, so a writer that slipped past the scope lock still
serialises with a deletion and is refused against a cancelled visit.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.authz import is_ppio_member
from app.db import shared_tables as bl
from app.db.models import (
    Booking,
    PpioVisitActionLog,
    ShedVisit,
    ShedVisitChecksheetPackage,
    ShedVisitEvent,
    ShedVisitScheduleRevision,
    ShedVisitStage,
    User,
)
from app.services import visit_scope_lock
from app.services.admin_deletion_service import jsonable, major_protected_evidence

OPEN_BOOKING_STATUSES = ("OPEN", "IN_PROGRESS", "REOPENED")
SECRET_MARKERS = ("password", "passwd", "secret", "bearer ", "jwt", "token=")


def _refuse(code: str, message: str, http_status: int = status.HTTP_409_CONFLICT) -> HTTPException:
    return HTTPException(status_code=http_status, detail={"code": code, "message": message})


def _require_ppio(actor: User) -> None:
    if not is_ppio_member(actor):
        raise _refuse("PPIO_ONLY", "Shed visit cancellation and deletion are performed by PPIO only.",
                      status.HTTP_403_FORBIDDEN)


def validate_reason(reason: str | None) -> str:
    cleaned = " ".join((reason or "").split())
    if len(cleaned) < 10 or len(cleaned.split()) < 2 or len(set(cleaned.lower()) - set(" .,-")) < 5:
        raise _refuse("REASON_REQUIRED", "Give a meaningful reason (at least 10 characters, more than one word). "
                      "It is recorded permanently.", status.HTTP_400_BAD_REQUEST)
    if any(m in cleaned.lower() for m in SECRET_MARKERS):
        raise _refuse("REASON_REJECTED", "The reason must not contain credentials.", status.HTTP_400_BAD_REQUEST)
    return cleaned


def _count(db: Session, stmt) -> int:
    return int(db.execute(stmt).scalar() or 0)


def evidence_of(db: Session, visit: ShedVisit) -> dict[str, Any]:
    """Every record that makes this visit more than a mistaken, empty Shed In (counts only)."""
    ch, so, mode, ds = (bl.checksheet_header, bl.minor_inspection_section_signoff,
                        bl.shed_visit_checksheet_signoff_mode, bl.digital_signatures)
    by_status = dict(db.execute(select(ch.c.status, func.count()).where(ch.c.shed_visit_id == visit.id)
                                .group_by(ch.c.status)).all())
    ids = select(ch.c.id).where(ch.c.shed_visit_id == visit.id).scalar_subquery()
    signoffs = dict(db.execute(select(so.c.status, func.count()).where(so.c.shed_visit_id == visit.id)
                               .group_by(so.c.status)).all())
    current_signoff_in_progress = _count(db, select(func.count()).select_from(so).where(
        so.c.shed_visit_id == visit.id, so.c.superseded_at.is_(None), so.c.status != "SIGNED"))
    bookings = dict(db.execute(select(Booking.status, func.count()).where(Booking.shed_visit_id == visit.id)
                               .group_by(Booking.status)).all())
    stages_touched = _count(db, select(func.count()).select_from(ShedVisitStage).where(
        ShedVisitStage.shed_visit_id == visit.id,
        (ShedVisitStage.status != "PENDING") | ShedVisitStage.started_at.isnot(None)
        | ShedVisitStage.completed_at.isnot(None) | ShedVisitStage.skipped_at.isnot(None)))
    other_events = dict(db.execute(select(ShedVisitEvent.event_type, func.count()).where(
        ShedVisitEvent.shed_visit_id == visit.id, ShedVisitEvent.event_type != "SHED_IN")
        .group_by(ShedVisitEvent.event_type)).all())
    return {
        "checksheets": {str(k): v for k, v in by_status.items()},
        "pre_planning_test_checksheets": _count(db, select(func.count()).select_from(ch).where(
            ch.c.shed_visit_id == visit.id, ch.c.schedule_family.is_(None))),
        "digital_signatures": _count(db, select(func.count()).select_from(ds).where(ds.c.checksheet_id.in_(ids))),
        "section_signoffs": {str(k): v for k, v in signoffs.items()},
        "section_signoff_in_progress": current_signoff_in_progress,
        "signoff_mode_markers": _count(db, select(func.count()).select_from(mode).where(mode.c.shed_visit_id == visit.id)),
        "packages": _count(db, select(func.count()).select_from(ShedVisitChecksheetPackage).where(
            ShedVisitChecksheetPackage.shed_visit_id == visit.id)),
        "schedule_revisions": _count(db, select(func.count()).select_from(ShedVisitScheduleRevision).where(
            ShedVisitScheduleRevision.shed_visit_id == visit.id)),
        "bookings": {str(k): v for k, v in bookings.items()},
        "stages_touched": stages_touched,
        "events_other_than_shed_in": {str(k): v for k, v in other_events.items()},
    }


def _holds_records(ev: dict[str, Any]) -> bool:
    return bool(sum(ev["checksheets"].values()) or ev["digital_signatures"] or sum(ev["section_signoffs"].values())
                or ev["signoff_mode_markers"] or ev["packages"] or ev["schedule_revisions"]
                or sum(ev["bookings"].values()) or ev["stages_touched"] or ev["events_other_than_shed_in"])


def _is_major(visit: ShedVisit) -> bool:
    return visit.visit_type == "MAJOR" or visit.schedule_family == "MAJOR"


def cancel_refusals(db: Session, visit: ShedVisit, ev: dict[str, Any], *, lock: bool = False) -> list[str]:
    reasons = []
    if visit.status != "IN_SHED":
        reasons.append(f"the visit is {visit.status}; only an IN_SHED visit can be cancelled")
    if _is_major(visit):
        if visit.schedule_started_at is not None:
            reasons.append("a MAJOR visit whose schedule has started is protected")
        reasons += major_protected_evidence(db, visit, lock=lock)
    open_bookings = sum(n for s, n in ev["bookings"].items() if s in OPEN_BOOKING_STATUSES)
    if open_bookings:
        reasons.append(f"{open_bookings} open booking(s) must be resolved or reassigned first")
    if ev["section_signoff_in_progress"]:
        reasons.append("a section sign-off is in progress")
    return reasons


def delete_refusals(visit: ShedVisit, ev: dict[str, Any]) -> list[str]:
    reasons = []
    if visit.status != "IN_SHED":
        reasons.append(f"the visit is {visit.status}")
    if _is_major(visit):
        reasons.append("MAJOR visits are never deleted")
    if visit.schedule_family is not None:
        reasons.append("the visit has been planned (use cancellation)")
    if visit.schedule_started_at is not None:
        reasons.append("the schedule has started")
    if _holds_records(ev):
        reasons.append("the visit holds maintenance records (use cancellation)")
    return reasons


def preview(db: Session, visit_id: int, actor: User) -> dict[str, Any]:
    _require_ppio(actor)
    visit = db.get(ShedVisit, visit_id)
    if visit is None:
        raise _refuse("VISIT_NOT_FOUND", "Shed visit not found.", status.HTTP_404_NOT_FOUND)
    ev = evidence_of(db, visit)
    return {"shed_visit_id": visit.id, "loco_number": visit.loco_number, "status": visit.status,
            "schedule_family": visit.schedule_family, "schedule_variant": visit.schedule_variant,
            "evidence": ev, "cancel_refusals": cancel_refusals(db, visit, ev),
            "delete_refusals": delete_refusals(visit, ev), "delete_confirmation": visit.loco_number}


def _locked_visit(db: Session, visit_id: int) -> ShedVisit:
    if db.get(ShedVisit, visit_id) is None:
        raise _refuse("VISIT_NOT_FOUND", "Shed visit not found.", status.HTTP_404_NOT_FOUND)
    visit_scope_lock.lock_visit_scope(db, visit_id, exclusive=True)          # writers hold it SHARED
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(ShedVisit.id).where(ShedVisit.id == visit_id).with_for_update())
    visit = db.get(ShedVisit, visit_id)
    db.refresh(visit)                                                         # state read AFTER both locks
    return visit


def _record(db: Session, visit: ShedVisit, action: str, actor: User, reason: str, evidence: dict) -> PpioVisitActionLog:
    row = PpioVisitActionLog(
        action=action, shed_visit_id=visit.id, loco_number=visit.loco_number,
        schedule_family=visit.schedule_family, schedule_variant=visit.schedule_variant, status_before=visit.status,
        actor_user_id=actor.id, actor_employee_id=actor.employee_id, actor_name=actor.name, reason=reason,
        evidence=jsonable(evidence), created_at=datetime.now(timezone.utc))
    db.add(row)
    db.flush()
    return row


def cancel_visit(db: Session, visit_id: int, *, actor: User, reason: str) -> PpioVisitActionLog:
    """Cancel one visit. The caller commits. Evidence is never modified."""
    _require_ppio(actor)
    reason = validate_reason(reason)
    visit = _locked_visit(db, visit_id)
    if visit.status == "CANCELLED":
        raise _refuse("ALREADY_CANCELLED", "This shed visit is already cancelled.")
    ev = evidence_of(db, visit)
    refusals = cancel_refusals(db, visit, ev, lock=True)
    if refusals:
        raise _refuse("CANCELLATION_REFUSED", "This shed visit cannot be cancelled: " + "; ".join(refusals) + ".")
    row = _record(db, visit, "CANCEL", actor, reason, ev)
    now = datetime.now(timezone.utc)
    visit.status, visit.cancelled_at, visit.cancelled_by_user_id, visit.cancellation_reason = "CANCELLED", now, actor.id, reason
    db.flush()
    return row


def delete_visit(db: Session, visit_id: int, *, actor: User, reason: str, confirmation: str | None) -> PpioVisitActionLog:
    """Delete one EMPTY visit (see module docstring). The caller commits."""
    _require_ppio(actor)
    reason = validate_reason(reason)
    visit = _locked_visit(db, visit_id)
    ev = evidence_of(db, visit)
    refusals = delete_refusals(visit, ev)
    if refusals:
        raise _refuse("DELETION_REFUSED", "This shed visit cannot be deleted: " + "; ".join(refusals) + ".")
    if " ".join((confirmation or "").split()).upper() != visit.loco_number.upper():
        raise _refuse("CONFIRMATION_MISMATCH", f"To confirm, type the locomotive number exactly: {visit.loco_number}",
                      status.HTTP_400_BAD_REQUEST)
    snapshot = {
        "visit": {c.name: getattr(visit, c.key) for c in ShedVisit.__table__.columns},
        "events": [{c.name: getattr(e, c.key) for c in ShedVisitEvent.__table__.columns}
                   for e in db.query(ShedVisitEvent).filter(ShedVisitEvent.shed_visit_id == visit.id).all()],
        "stages": [{c.name: getattr(s, c.key) for c in ShedVisitStage.__table__.columns}
                   for s in db.query(ShedVisitStage).filter(ShedVisitStage.shed_visit_id == visit.id).all()],
    }
    row = _record(db, visit, "DELETE", actor, reason, {**ev, "deleted_rows": snapshot})
    db.query(ShedVisitEvent).filter(ShedVisitEvent.shed_visit_id == visit.id).delete(synchronize_session=False)
    db.query(ShedVisitStage).filter(ShedVisitStage.shed_visit_id == visit.id).delete(synchronize_session=False)
    db.delete(visit)
    db.flush()
    return row


def action_out(row: PpioVisitActionLog) -> dict[str, Any]:
    return {"id": row.id, "action": row.action, "shed_visit_id": row.shed_visit_id, "loco_number": row.loco_number,
            "status_before": row.status_before, "actor_employee_id": row.actor_employee_id,
            "actor_name": row.actor_name, "reason": row.reason, "created_at": row.created_at}
