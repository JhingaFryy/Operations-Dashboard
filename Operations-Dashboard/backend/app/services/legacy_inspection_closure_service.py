"""One-time LEGACY Minor Inspection documentation closure (approved business requirement, 2026-11-24).

The maintenance authorities directed that the historical Minor Inspection DIGITAL DOCUMENTATION backlog be
cleared for open Minor visits Shed In strictly before 2026-11-20 00:00 IST, where the physical maintenance has
been confirmed by the responsible authority.

What a closure IS:
  * a per-visit, Admin-only, password re-verified, explicitly confirmed decision, recorded as ONE durable
    audit event (shed_visit_events MANUAL_CORRECTION, event_data.action = LEGACY_INSPECTION_CLOSURE) with the
    engineering approval reference, the authority's name and designation, the maintenance-evidence reference,
    the reason, the Admin who recorded it, the server time, and the exact documentation it accepts (pending
    Inspection requirements with their real checksheet statuses, pending section sign-offs, sections missing
    from the frozen package);
  * the Schedule Inspection stage set COMPLETED at the SERVER time of the closure (never backdated), by that
    Admin, with completion_remarks naming the closure.
What a closure is NOT - nothing else is written:
  * no checksheet status, answer, measurement, signature, sign-off, PDF, requirement, package flag, booking or
    Shed In record is created, changed or deleted; pending forms stay exactly as pending as they are;
  * Test Before must already be satisfied (COMPLETED, Admin-skipped, or grandfathered) - it is never waived here;
  * every Inspection finding (booking_source SCHEDULE_INSPECTION) must already be attended - the same gate the
    normal completion applies;
  * Test After, its B3 final-evidence validation and SHIFT revalidation, every other defect, Mark Ready (Test
    After COMPLETED + checksheet gate + Complete Schedule) and Shed Out stay exactly as they are. The checksheet
    gate excludes ONLY the Inspection requirements this closure names, and counts them separately
    (legacy_closed) - they are never reported as satisfied. Test Before / Test After requirements always block.
Eligibility is computed by the server only; the caller must echo the preview token of the exact state it reviewed,
so a stale or forged preview is refused.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.clients.bldcms import BLDCMSAuthError, BLDCMSUnavailableError
from app.db.models import Booking, BookingSectionAssignment, Section, ShedVisit, ShedVisitEvent, ShedVisitStage

ACTION = "LEGACY_INSPECTION_CLOSURE"
REVOKED_ACTION = "LEGACY_INSPECTION_CLOSURE_REVOKED"
# Shed In strictly before 2026-11-20 00:00:00 Asia/Kolkata (= 2026-11-19 18:30:00 UTC). Backend constant: never
# taken from a request.
CUTOFF = datetime(2026, 11, 19, 18, 30, tzinfo=timezone.utc)
CUTOFF_LABEL = "2026-11-20 00:00:00 Asia/Kolkata"
STAGES = ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER")
UNATTENDED = ("OPEN", "IN_PROGRESS", "REOPENED")


def _refuse(code, message, http_status=status.HTTP_409_CONFLICT, **extra):
    return HTTPException(status_code=http_status, detail={"code": code, "message": message, **extra})


def _aware(v):
    return None if v is None else (v if v.tzinfo else v.replace(tzinfo=timezone.utc))


def live_closure(db: Session, visit_id: int) -> ShedVisitEvent | None:
    """The visit's closure event, unless a later revocation withdrew it."""
    live = None
    for e in (db.query(ShedVisitEvent)
              .filter(ShedVisitEvent.shed_visit_id == visit_id, ShedVisitEvent.event_type == "MANUAL_CORRECTION")
              .order_by(ShedVisitEvent.id).all()):
        action = (e.event_data or {}).get("action")
        if action == ACTION:
            live = e
        elif action == REVOKED_ACTION:
            live = None
    return live


def closed_requirement_ids(db: Session, visit_id: int) -> set[int]:
    """Inspection requirement ids whose documentation a live closure accepted (used by the checksheet gate)."""
    e = live_closure(db, visit_id)
    return {int(i) for i in (e.event_data or {}).get("accepted_requirement_ids", [])} if e else set()


def _bookings(db, visit_id):
    out = []
    for b in db.query(Booking).filter(Booking.shed_visit_id == visit_id).order_by(Booking.id).all():
        st = [a.status for a in db.query(BookingSectionAssignment).filter(BookingSectionAssignment.booking_id == b.id)]
        if not st or any(s in UNATTENDED for s in st):
            out.append({"booking_id": b.id, "source": b.booking_source})
    return out


def evaluate(db: Session, bldcms_client, visit_id: int, *, lock: bool = False) -> dict:
    """Read-only inventory + eligibility of one visit (lock=True only inside the closure transaction)."""
    from app.services.checksheet_requirement_completion_service import evaluate_requirement_completion
    from app.services.checksheet_stage_reconciliation_service import _stage_bookings_ready
    from app.services.checksheet_work_package_service import (
        _fetch_minor_inspection_configuration, _get_existing_package, _packaged_inspection_section_ids,
        _resolve_loco_type)
    from app.services.workflow_common import test_before_legacy_waived

    q = db.query(ShedVisit).filter(ShedVisit.id == visit_id)
    visit = (q.with_for_update() if lock else q).one_or_none()
    if visit is None:
        raise _refuse("VISIT_NOT_FOUND", "Shed visit not found.", status.HTTP_404_NOT_FOUND)
    if visit.schedule_family != "MINOR":
        raise _refuse("NOT_A_MINOR_VISIT", "Legacy Inspection closure applies to Minor visits only.")
    sq = db.query(ShedVisitStage).filter(ShedVisitStage.retired_at.is_(None), ShedVisitStage.shed_visit_id == visit_id)
    stages = {s.stage_type: s for s in (sq.with_for_update() if lock else sq).all()}
    arrival = _aware(visit.arrival_at)
    out = {
        "shed_visit_id": visit.id, "loco_number": visit.loco_number, "shed_in_at": arrival,
        "schedule_variant": visit.schedule_variant, "visit_status": visit.status,
        "schedule_started_at": visit.schedule_started_at, "inspection_completed_at": visit.inspection_completed_at,
        "stages": {t: (stages[t].status if t in stages else "MISSING") for t in STAGES},
        "cutoff": CUTOFF_LABEL, "eligible": False, "reasons": [],
    }
    reasons = out["reasons"]
    if visit.status == "CLOSED":
        reasons.append("VISIT_CLOSED")
    if arrival is None or arrival >= CUTOFF:
        reasons.append("SHED_IN_ON_OR_AFTER_CUTOFF")
    if live_closure(db, visit_id) is not None:
        reasons.append("ALREADY_CLOSED_BY_LEGACY_CLOSURE")
    si = stages.get("SCHEDULE_INSPECTION")
    if si is None:
        reasons.append("INSPECTION_STAGE_MISSING")
    elif si.status == "COMPLETED":
        reasons.append("INSPECTION_ALREADY_COMPLETED")
    tb = stages.get("TEST_BEFORE")
    if not (tb is not None and tb.status in ("COMPLETED", "SKIPPED")) and not test_before_legacy_waived(visit, tb):
        reasons.append("TEST_BEFORE_NOT_SATISFIED")
    out["outstanding_defects"] = _bookings(db, visit_id)
    if not _stage_bookings_ready(db, visit_id, "SCHEDULE_INSPECTION"):
        reasons.append("INSPECTION_FINDINGS_NOT_ATTENDED")

    package = _get_existing_package(db, visit_id)
    if package is None:
        reasons.append("WORK_PACKAGE_MISSING")
        return out
    if bldcms_client is None:
        raise _refuse("BLDCMS_UNAVAILABLE", "BL-DCMS could not be reached; nothing was changed.", status.HTTP_503_SERVICE_UNAVAILABLE)

    # Documentation state, from the SAME evaluation Ready / Shed Out use (closures ignored for this read).
    completion = evaluate_requirement_completion(db, bldcms_client, visit, honour_legacy_closure=False)
    if any(b.kind == "BLDCMS_UNAVAILABLE" for b in completion.blockers):
        raise _refuse("BLDCMS_UNAVAILABLE", "BL-DCMS could not report this visit's checksheets; nothing was changed.",
                      status.HTTP_503_SERVICE_UNAVAILABLE)
    pending = [b for b in completion.blockers if b.workflow_stage_type == "SCHEDULE_INSPECTION"]
    si_rows = [r for r in package.requirements if r.workflow_stage_type == "SCHEDULE_INSPECTION"
               and r.is_active and r.is_required and not r.under_amc]
    out["checksheets"] = {
        stage: {"required": sum(1 for r in package.requirements if r.workflow_stage_type == stage
                                and (stage != "SCHEDULE_INSPECTION" or r in si_rows)),
                "pending": sum(1 for b in completion.blockers if b.workflow_stage_type == stage)}
        for stage in STAGES}
    out["pending_inspection_checksheets"] = [
        {"requirement_id": b.requirement_id, "section": b.section_name, "label": b.equipment_name or b.template_name,
         "status": b.checksheet_status or "MISSING"} for b in pending]
    try:
        so = bldcms_client.get_minor_section_signoffs(visit_id)
    except (BLDCMSUnavailableError, BLDCMSAuthError):
        raise _refuse("BLDCMS_UNAVAILABLE", "BL-DCMS could not report section sign-offs; nothing was changed.",
                      status.HTTP_503_SERVICE_UNAVAILABLE)
    out["pending_section_signoffs"] = sorted(
        s.get("section_name") or str(s.get("section_id")) for s in (so.get("sections") or []) if not s.get("signed")
    ) if so.get("section_signoff_workflow") else []
    # B3 gap (reported): a Test After submitted before migration 091 carries no evidence stamp, B3 grandfathers it as
    # final and BL-DCMS cannot revalidate it. Closing the Inspection would silently make such pre-closure readings
    # final, so these visits are held for an explicit engineering decision instead.
    try:
        items = bldcms_client.get_visit_checksheets(visit_id).get("items") or []
    except (BLDCMSUnavailableError, BLDCMSAuthError, AttributeError):
        raise _refuse("BLDCMS_UNAVAILABLE", "BL-DCMS could not report this visit's checksheets; nothing was changed.",
                      status.HTTP_503_SERVICE_UNAVAILABLE)
    out["unstamped_test_after"] = sorted(int(i["checksheet_id"]) for i in items
                                         if i.get("workflow_stage_type") == "TEST_AFTER" and not i.get("ta_evidence_basis")
                                         and i.get("status") in ("SUBMITTED", "UNDER_REVIEW", "APPROVED"))
    if out["unstamped_test_after"]:
        reasons.append("PRE_B3_TEST_AFTER_NEEDS_ENGINEERING_DECISION")
    loco_type = _resolve_loco_type(db, visit.loco_number)
    complete, configured = _fetch_minor_inspection_configuration(bldcms_client, loco_type, visit.schedule_variant)
    missing_ids = sorted((configured or set()) - _packaged_inspection_section_ids(package))
    codes = {s.id: s.code for s in db.query(Section).filter(Section.id.in_(missing_ids)).all()} if missing_ids else {}
    out["missing_historical_configuration"] = [codes.get(i, str(i)) for i in missing_ids]
    out["package_configuration_complete"] = package.minor_inspection_configuration_complete
    if (not pending and not out["pending_section_signoffs"] and not missing_ids
            and package.minor_inspection_configuration_complete is True):
        reasons.append("NOTHING_OUTSTANDING_USE_NORMAL_RECONCILIATION")
    out["eligible"] = not reasons
    out["preview_token"] = hashlib.sha256(json.dumps({
        k: out[k] for k in ("shed_visit_id", "stages", "pending_inspection_checksheets", "pending_section_signoffs",
                            "missing_historical_configuration", "outstanding_defects", "unstamped_test_after", "reasons")
    }, sort_keys=True, default=str).encode()).hexdigest()[:24]
    return out


def candidates(db: Session, bldcms_client) -> list[dict]:
    """Consolidated read-only preview: every open Minor visit Shed In before the cutoff."""
    ids = [v for (v,) in db.query(ShedVisit.id).filter(ShedVisit.schedule_family == "MINOR", ShedVisit.status.in_(("IN_SHED", "READY")),
                                                     ShedVisit.arrival_at < CUTOFF).order_by(ShedVisit.id)]
    return [evaluate(db, bldcms_client, v) for v in ids]


def close(db: Session, bldcms_client, visit_id: int, *, actor, preview_token: str, confirmation: str,
          engineering_approval_reference: str, authority_name: str, authority_designation: str,
          evidence_reference: str, reason: str) -> dict:
    fields = {"engineering_approval_reference": (engineering_approval_reference, 3), "authority_name": (authority_name, 3),
              "authority_designation": (authority_designation, 2), "evidence_reference": (evidence_reference, 5),
              "reason": (reason, 20)}
    clean = {k: (v or "").strip() for k, (v, _) in fields.items()}
    for k, (_, n) in fields.items():
        if len(clean[k]) < n:
            raise _refuse("FIELD_REQUIRED", f"{k} is required (at least {n} characters).", status.HTTP_422_UNPROCESSABLE_ENTITY, field=k)
    if (confirmation or "").strip() != f"CLOSE VISIT {visit_id}":
        raise _refuse("CONFIRMATION_REQUIRED", f"Type exactly: CLOSE VISIT {visit_id}", status.HTTP_422_UNPROCESSABLE_ENTITY)
    # PPIO Phase 2B: scope lock first. Phase 2C - PERMANENT rule, not a temporary block: a legacy closure is
    # an authorisation of the ORIGINAL pre-cutoff scope. A closure recorded before a revision keeps covering
    # only the UNCHANGED requirements that continue its rows (scope_lineage.legacy_closed_current_ids); a
    # NEW closure is never accepted for a revised scope, whose new / incompatible requirements were never
    # part of a legacy decision.
    from app.services.visit_scope_lock import guard_visit_write, is_scope_revised
    guard_visit_write(db, visit_id)
    if is_scope_revised(db, visit_id):
        raise _refuse("LEGACY_CLOSURE_NOT_FOR_REVISED_SCOPE",
                      "This visit's maintenance scope was revised by PPIO. A legacy Inspection closure applies only to "
                      "a visit's original pre-cutoff scope; the revised scope's requirements must be completed.")
    try:
        state = evaluate(db, bldcms_client, visit_id, lock=True)
        if not state["eligible"]:
            raise _refuse("NOT_ELIGIBLE_FOR_LEGACY_CLOSURE", "This visit is not eligible for legacy Inspection closure.",
                          reasons=state["reasons"])
        if preview_token != state["preview_token"]:
            raise _refuse("PREVIEW_OUT_OF_DATE", "The visit changed since it was reviewed; preview it again.")
        si = db.query(ShedVisitStage).filter(ShedVisitStage.retired_at.is_(None), ShedVisitStage.shed_visit_id == visit_id,
                                             ShedVisitStage.stage_type == "SCHEDULE_INSPECTION").one()
        now = datetime.now(timezone.utc)
        event = ShedVisitEvent(
            shed_visit_id=visit_id, event_type="MANUAL_CORRECTION", event_time=now, source="DASHBOARD",
            remarks=clean["reason"], created_by=actor.id, created_at=now,
            event_data={
                "action": ACTION, "cutoff": CUTOFF_LABEL, "shed_in_at": state["shed_in_at"].isoformat(),
                **clean,
                "accepted_requirement_ids": [p["requirement_id"] for p in state["pending_inspection_checksheets"]],
                "pending_inspection_checksheets": state["pending_inspection_checksheets"],
                "pending_section_signoffs": state["pending_section_signoffs"],
                "missing_historical_configuration": state["missing_historical_configuration"],
                "inspection_stage_before": {"status": si.status, "completed_at": None, "completed_by": si.completed_by,
                                            "completion_remarks": si.completion_remarks},
                "actor_employee_id": actor.employee_id, "actor_role": actor.role, "preview_token": preview_token,
            })
        db.add(event)
        db.flush()
        si.status = "COMPLETED"
        si.completed_at = now                  # the closure instant - never a backdated maintenance time
        si.completed_by = actor.id
        si.completion_remarks = f"Legacy documentation closure (event {event.id}); approval {clean['engineering_approval_reference']}"
        si.updated_at = now
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {**state, "closed": True, "closed_at": now, "event_id": event.id, "eligible": False}
