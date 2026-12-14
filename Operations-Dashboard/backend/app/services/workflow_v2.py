"""Workflow version 2 (migration 099) - one place for every rule that differs from the v1 lifecycle.

A visit's version is stamped by the database at Shed In (shed_visit_workflow_settings) and is immutable, so a
visit never changes lifecycle mid-way and every existing visit stays v1. Nothing here applies to a v1 visit.

v2 in one paragraph: PPIO's schedule assignment is the Schedule Start (Minor and Major) - no manual start. Physical
Schedule Completion is a plain operational record (after Shed In, not in the future) independent of documentation.
Test After stands on its own: once its stage is COMPLETED it remains valid unless a Supervisor rejects it, or a defect
is PHYSICALLY rectified after the Test After was performed (rectified_at, not the data-entry time) - then it must be
retested. Mark Ready and Shed Out share stage_blockers() below; the Minor Inspection section DSC sign-off stays a
release condition while settings.dsc_release_gate is ON (engineering authorisation is needed to turn it off).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from app.db.models import Booking, BookingSectionAssignment, ShedVisit, ShedVisitWorkflowSettings

V2 = 2
EXCLUDED_BOOKING_SOURCES = ("TEST_AFTER",)          # the same exclusion as maintenance_state_service


def is_v2(visit: ShedVisit | None) -> bool:
    return visit is not None and getattr(visit, "workflow_version", 1) == V2


def dsc_release_gate(db: Session) -> bool:
    """Whether v2 release still requires the Minor Inspection section sign-offs. Fails CLOSED (True) when the
    settings row is unreadable."""
    try:
        if not sa_inspect(db.get_bind()).has_table("shed_visit_workflow_settings"):
            return True
        row = db.get(ShedVisitWorkflowSettings, 1)
    except Exception:
        return True
    return True if row is None else bool(row.dsc_release_gate)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def retest_assignment_ids(db: Session, visit: ShedVisit, test_after_at: datetime | None) -> list[int]:
    """Defect assignments PHYSICALLY rectified after the Test After was performed (coalesce(rectified_at,
    attended_at) > test_after_at). Late DATA ENTRY of an earlier rectification does not count."""
    ta = _aware(test_after_at)
    if ta is None:
        return []
    rows = (db.query(BookingSectionAssignment)
            .join(Booking, Booking.id == BookingSectionAssignment.booking_id)
            .filter(Booking.shed_visit_id == visit.id, Booking.booking_source.notin_(EXCLUDED_BOOKING_SOURCES),
                    BookingSectionAssignment.status == "ATTENDED")
            .all())
    return sorted(a.id for a in rows if (_aware(a.rectified_at) or _aware(a.attended_at)) is not None
                  and (_aware(a.rectified_at) or _aware(a.attended_at)) > ta)


def stage_blockers(db: Session, visit: ShedVisit, stages_by_type: dict) -> list[tuple[str, str]]:
    """v2 MINOR release conditions on the workflow stages, as (stage_type, status) pairs - empty when satisfied.
    Shared by Mark Ready and Shed Out (shed_out_service._evaluate) so the two can never disagree."""
    from app.services.workflow_common import test_before_legacy_waived

    out: list[tuple[str, str]] = []
    tb = stages_by_type.get("TEST_BEFORE")
    if tb is None:
        out.append(("TEST_BEFORE", "MISSING"))
    elif tb.status not in ("COMPLETED", "SKIPPED") and not test_before_legacy_waived(visit, tb):
        out.append(("TEST_BEFORE", tb.status))
    if visit.inspection_completed_at is None:
        out.append(("SCHEDULE_INSPECTION", "PHYSICAL_COMPLETION_NOT_RECORDED"))
    elif dsc_release_gate(db):
        si = stages_by_type.get("SCHEDULE_INSPECTION")
        if si is None or si.status != "COMPLETED":
            out.append(("SCHEDULE_INSPECTION", "SECTION_SIGNOFF_PENDING" if si is not None else "MISSING"))
    ta = stages_by_type.get("TEST_AFTER")
    if ta is None:
        out.append(("TEST_AFTER", "MISSING"))
    elif ta.status != "COMPLETED":
        out.append(("TEST_AFTER", ta.status))
    elif retest_assignment_ids(db, visit, ta.completed_at):
        out.append(("TEST_AFTER", "RETEST_REQUIRED"))
    return out
