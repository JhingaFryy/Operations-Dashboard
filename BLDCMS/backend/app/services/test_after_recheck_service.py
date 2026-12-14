"""Parallel Minor Inspection and Test After - engineering gate B3 with post-recheck invalidation (migration 091).

Test After repeats Test Before's checkpoints to certify the locomotive AFTER maintenance. Its checksheets may be
opened, filled and saved as soon as Test Before is satisfied (completed or officially skipped), in parallel with the
Schedule Inspection - but the readings only become final against the exact PHYSICAL-MAINTENANCE STATE they describe.

Operations Dashboard is the authority for that state (GET /api/internal/shed-visits/{id}/maintenance-state):
  complete - Schedule Inspection stage COMPLETED and every blocking defect booking attended;
  digest   - fingerprint of the inspection stage, every defect booking/assignment and every inspection checksheet.

Rules (all server-side, all fail closed when Dashboard cannot be reached):
  * every save of Test After readings stamps ta_values_basis with the current digest when maintenance is complete,
    otherwise clears it and marks the readings provisional (ta_provisional_at);
  * FINAL SUBMISSION needs maintenance complete AND readings taken under the CURRENT digest; it stamps
    ta_evidence_basis. Readings taken earlier (provisional, or before a later reopened/new defect or inspection
    correction) need a RECHECK first;
  * the RECHECK is allowed only when maintenance is complete, only to an active SHIFT Supervisor, only for a
    DRAFT/REJECTED form that still needs it, and never blindly (every reading CONFIRMED unchanged or UPDATED);
  * APPROVAL / DIGITAL SIGNING needs the evidence stamp to still match the current digest;
  * Operations Dashboard independently treats a submitted Test After whose stamp no longer matches as NOT
    satisfying its requirement, so Test After stage completion, Ready and Shed Out all refuse invalidated readings;
  * a submitted / approved / signed form whose evidence went stale can be REVALIDATED by a SHIFT Supervisor
    (confirm-only: every reading re-confirmed unchanged, nothing rewritten, signature untouched, audited). If a
    reading actually changed, a SUBMITTED form goes back through the existing reject -> correct -> recheck path; for
    an APPROVED/signed form there is no supersede workflow - see REPORT.md (blocker).
  * original readings and every change are kept in activity_logs; signatures and PDFs are never rewritten.
Checksheets that predate migration 091 carry no stamps: submitted ones keep their current behaviour; open drafts
need a recheck before final submission (their basis is unknown).
"""

import hashlib
import json
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.models.activity_log import ActivityLog
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_value import ChecksheetValue
from app.models.user import User

TEST_AFTER = "TEST_AFTER"
TEST_AFTER_LOCKED = "TEST_AFTER_LOCKED"   # a code Android already displays verbatim
EVIDENCE_INVALIDATED = "TEST_AFTER_EVIDENCE_INVALIDATED"
RECHECK_SECTION_CODE = "SHIFT"
EDITABLE = ("DRAFT", "REJECTED")
SUBMITTED_STATES = ("SUBMITTED", "UNDER_REVIEW", "APPROVED")

PROVISIONAL_UNTIL_INSPECTION_MESSAGE = (
    "Test After readings can be saved now but are provisional: they can be finally submitted only after the "
    "Schedule Inspection is completed and every defect on this locomotive has been attended, and after a SHIFT "
    "Supervisor has rechecked any readings taken before that."
)
MAINTENANCE_INCOMPLETE_MESSAGE = (
    "Final Test After is possible only when the Schedule Inspection is completed and every defect on this "
    "locomotive has been attended."
)
RECHECK_REQUIRED_MESSAGE = (
    "These Test After readings were taken before the maintenance work was complete, or the maintenance changed "
    "since. A SHIFT Supervisor must recheck and confirm them in BL-DCMS (Checksheets > Recheck) before this "
    "checksheet can be submitted."
)
EVIDENCE_INVALIDATED_MESSAGE = (
    "Maintenance on this locomotive changed after these Test After readings were submitted (a defect reopened or "
    "added, or an inspection checksheet corrected). The readings must be revalidated by a SHIFT Supervisor before "
    "this checksheet can be approved, and before the locomotive can be Ready or Shed Out."
)
DASHBOARD_UNAVAILABLE = {"code": "OPERATIONS_DASHBOARD_UNAVAILABLE",
                         "message": "Could not confirm the maintenance state with Operations Dashboard. Nothing was changed. Try again."}

ACTION_RECHECK_CONFIRMED = "TEST_AFTER_RECHECK_CONFIRMED"
ACTION_PROVISIONAL_VALUES_REPLACED = "TEST_AFTER_PROVISIONAL_VALUES_REPLACED"
ACTION_REVALIDATED = "TEST_AFTER_REVALIDATED"
ACTION_SUBMITTED_PROVISIONALLY = "TEST_AFTER_SUBMITTED_PROVISIONALLY"

# 2026-11-24 business rule: Test After may be SUBMITTED once Test Before is satisfied, without waiting for the
# Schedule Inspection / defect work. Such a submission is PROVISIONAL, never final: its evidence stamp is this
# sentinel, which can never equal a maintenance digest ("m1:..."), so Operations Dashboard's existing evidence
# check never lets it satisfy the Test After requirement - Test After cannot complete and Ready / Shed Out stay
# blocked - and signing refuses it. It becomes FINAL only through the confirm-only SHIFT Supervisor
# revalidation once maintenance is complete (every reading re-confirmed against the maintained locomotive).
PROVISIONAL_EVIDENCE = "provisional"
PROVISIONAL_SUBMISSION_MESSAGE = (
    "Test After submitted PROVISIONALLY: the maintenance on this locomotive is not complete yet (or its readings "
    "were taken before it was). It is not final: after the Schedule Inspection is completed and every defect is "
    "attended, a SHIFT Supervisor must revalidate each reading (BL-DCMS Checksheets > Revalidate) before Test "
    "After can be approved, completed, and the locomotive made Ready."
)


class TestAfterRecheckField(BaseModel):
    field_id: int
    value: Optional[str] = Field(default=None, max_length=2000)
    decision: Literal["CONFIRMED", "UPDATED"]


class TestAfterRecheckRequest(BaseModel):
    fields: list[TestAfterRecheckField] = Field(min_length=1)
    remarks: Optional[str] = Field(default=None, max_length=1000)
    # The ONE checksheet-level confirmation that replaces a click per reading: the Supervisor attests that every
    # displayed reading was reviewed on the locomotive after the maintenance. Required (no blind confirmation).
    all_readings_reviewed: bool = False
    # ta_review_token from the GET the page was built from: proves the confirmation is about the readings and
    # maintenance state the Supervisor actually saw (stale pages are refused).
    review_token: Optional[str] = Field(default=None, max_length=128)


REVIEW_STALE = "TEST_AFTER_REVIEW_STALE"
REVIEW_STALE_MESSAGE = (
    "This checksheet or the locomotive's maintenance changed after you opened it. Nothing was saved. "
    "Refresh, review the readings again and confirm."
)


def review_token(header, values: dict, state: dict) -> str:
    """Fingerprint of what a reviewing Supervisor is shown: the form's status, every current reading, the live
    maintenance digest and the form's own evidence stamps. Any change to any of them changes the token."""
    material = json.dumps({
        "checksheet_id": header.id, "status": header.status,
        "values": {str(k): v for k, v in sorted(values.items())},
        "maintenance_digest": state.get("digest"),
        "evidence_basis": header.ta_evidence_basis, "values_basis": header.ta_values_basis,
    }, sort_keys=True)
    return hashlib.sha256(material.encode()).hexdigest()[:40]


def _assert_current_review(header, old: dict, state: dict, payload: "TestAfterRecheckRequest") -> None:
    if not payload.all_readings_reviewed:
        _refuse(422, "REVIEW_CONFIRMATION_REQUIRED",
                "Confirm that every reading was reviewed on the locomotive after the maintenance.")
    if not payload.review_token or payload.review_token != review_token(header, old, state):
        _refuse(409, REVIEW_STALE, REVIEW_STALE_MESSAGE)


def supervisor_may_correct(header) -> bool:
    """The ONLY Test After whose readings a SHIFT Supervisor may correct in place, during final revalidation:
    a SUBMITTED form whose evidence is PROVISIONAL (submitted before maintenance was complete), never signed and
    with no stored document. Everything else stays confirm-only: a finally submitted, UNDER_REVIEW or APPROVED
    form, a signed one, and every other checksheet category. The actor, maintenance completion and the review
    token are checked separately by the revalidation itself. Not a general edit permission."""
    return (is_test_after(header) and header.status == "SUBMITTED"
            and header.ta_evidence_basis == PROVISIONAL_EVIDENCE
            and getattr(header, "digital_signature", None) is None and not header.pdf_path)


def _refuse_if_lost_update(db: Session, header, payload: "TestAfterRecheckRequest") -> None:
    """The work was already done (by this request's earlier attempt, or by another Supervisor). A true retry -
    every reading it carries equals what is stored - is answered with the result. Anything else would be silently
    discarded, so it is refused as stale instead (another confirmation got there first)."""
    stored = current_values(db, header.id)
    if any((f.value or "").strip() != (stored.get(f.field_id) or "").strip() for f in payload.fields):
        db.rollback()
        _refuse(409, REVIEW_STALE, REVIEW_STALE_MESSAGE)


def _review_counts(decisions: dict) -> dict:
    modified = sum(1 for f in decisions.values() if f.decision == "UPDATED")
    return {"readings_total": len(decisions), "readings_unchanged": len(decisions) - modified,
            "readings_modified": modified, "all_readings_reviewed": True}


def is_test_after(header) -> bool:
    # PPIO: a Test After recorded before planning (no schedule) is still a Test After - gate B3 applies.
    return getattr(header, "schedule_family", None) in ("MINOR", None) and getattr(header, "workflow_stage_type", None) == TEST_AFTER \
        and (getattr(header, "schedule_family", None) == "MINOR" or getattr(header, "shed_visit_id", None) is not None)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------------- maintenance state --

def maintenance_state(shed_visit_id: int) -> dict:
    """Operations Dashboard's authoritative state. Raises OperationsDashboardIntegrationError on any failure."""
    from app.services import operations_dashboard_client

    return operations_dashboard_client.fetch_maintenance_state(shed_visit_id)


def maintenance_state_or_none(shed_visit_id: int) -> dict | None:
    """None whenever the state cannot be confirmed - unreachable, refused (any 4xx relay), or malformed -
    so every caller fails closed (provisional on save, 503 on recheck / submit / sign)."""
    from app.services.operations_dashboard_client import (
        OperationsDashboardIntegrationError,
        OperationsDashboardRequestRejected,
    )

    try:
        state = maintenance_state(shed_visit_id)
    except (OperationsDashboardIntegrationError, OperationsDashboardRequestRejected):
        return None
    return state if isinstance(state, dict) else None


def _complete(state) -> bool:
    return bool(state and state.get("complete") is True and state.get("digest"))


def maintenance_complete(state) -> bool:
    return _complete(state)


def matches_state(basis, state) -> bool:
    """Does a stamp (values or evidence basis) describe Operations Dashboard's CURRENT maintenance state?
    SHIFT workflow correction (2026-12-10): Dashboard's digest no longer moves when the inspection sections are
    signed off (digest "m3"); it lists every digest that describes the current state in `accepted_digests` -
    [m3, the legacy m1 recomputed now] - so a stamp written under m1 stays valid exactly as long as nothing it
    fingerprinted has changed. An older Dashboard sends no list: the single `digest` is compared, as before."""
    if not basis or not state or not state.get("digest"):
        return False
    accepted = state.get("accepted_digests")
    if isinstance(accepted, list) and accepted:
        return basis in accepted
    return basis == state["digest"]


def values_are_final(header, state) -> bool:
    return _complete(state) and matches_state(header.ta_values_basis, state)


V2_EVIDENCE = "v2"       # workflow v2 (migration 099): Test After is final at submission - no provisional, no recheck
_V2_COLUMN: dict = {}


def is_v2_test_after(header) -> bool:
    """Whether this Test After belongs to a workflow-v2 visit (read from the shared shed_visits table through the
    header's own session). False when it cannot be determined (no visit, a database without the 099 column)."""
    from sqlalchemy import inspect as _inspect, text as _text
    from sqlalchemy.orm import object_session
    visit_id = getattr(header, "shed_visit_id", None)
    if visit_id is None:
        return False
    db = object_session(header)
    if db is None:
        # A header not yet added to a session (create-and-submit stamps before the INSERT): read the visit's version
        # on the application engine - an immutable column, so a separate read is exact.
        from app.database.database import engine
        with engine.connect() as conn:
            return _v2_by_connection(conn, visit_id)
    bind = db.get_bind()
    key = str(bind.url)
    if key not in _V2_COLUMN:
        insp = _inspect(bind)
        _V2_COLUMN[key] = insp.has_table("shed_visits") and any(
            c["name"] == "workflow_version" for c in insp.get_columns("shed_visits"))
    if not _V2_COLUMN[key]:
        return False
    return db.execute(_text("SELECT workflow_version FROM shed_visits WHERE id = :v"), {"v": int(visit_id)}).scalar() == 2


def _v2_by_connection(conn, visit_id) -> bool:
    from sqlalchemy import inspect as _inspect, text as _text
    key = str(conn.engine.url)
    if key not in _V2_COLUMN:
        insp = _inspect(conn)
        _V2_COLUMN[key] = insp.has_table("shed_visits") and any(
            c["name"] == "workflow_version" for c in insp.get_columns("shed_visits"))
    if not _V2_COLUMN[key]:
        return False
    return conn.execute(_text("SELECT workflow_version FROM shed_visits WHERE id = :v"), {"v": int(visit_id)}).scalar() == 2


def recheck_required(header, state=None) -> bool:
    """For an editable Test After holding readings: are they NOT final for the current maintenance state, so a
    SHIFT Supervisor recheck is needed before final submission? With `state` (Dashboard's current state) this is
    exact; without it, the stored view (readings never stamped under complete maintenance)."""
    if not is_test_after(header) or header.status not in EDITABLE:
        return False
    if is_v2_test_after(header):
        return False
    if header.ta_values_basis is None and not getattr(header, "values", None):
        return False          # nothing entered yet: the first readings decide
    if state is not None and state.get("digest"):
        return not matches_state(header.ta_values_basis, state)
    return header.ta_values_basis is None


def is_provisional_submission(header) -> bool:
    return is_test_after(header) and header.ta_evidence_basis == PROVISIONAL_EVIDENCE


def evidence_invalidated(header, state) -> bool:
    """A submitted Test After whose evidence stamp no longer matches the current maintenance state."""
    if not is_test_after(header) or header.status not in SUBMITTED_STATES or header.ta_evidence_basis is None:
        return False
    if header.ta_evidence_basis == V2_EVIDENCE:
        return False
    if header.ta_evidence_basis != PROVISIONAL_EVIDENCE and _visit_closed(header):
        # SHIFT workflow correction (2026-12-10): a Shed-Out visit's maintenance can no longer change, and its FINAL
        # Test After evidence is what Shed Out itself accepted. It is not re-judged against a digest formula revised
        # since (m1 -> m3) - no closed visit can be revalidated - so its Supervisor can still sign it. A PROVISIONAL
        # Test After stays unsignable, open or closed.
        return False
    return not _complete(state) or not matches_state(header.ta_evidence_basis, state)


def _visit_closed(header) -> bool:
    from sqlalchemy.orm import object_session
    from app.services import visit_scope_lock
    db = object_session(header)
    return db is not None and visit_scope_lock.is_closed_visit(db, getattr(header, "shed_visit_id", None))


def on_values_saved(header, state, *, unverifiable: bool = False, had_values: bool = True,
                    has_readings: bool = True) -> None:
    """Stamp readings just saved. They become FINAL for the current maintenance state only when
      * maintenance is complete (and verifiable) now, AND
      * either they are this form's first readings (never provisional) - post-maintenance by construction -
        or the form's readings are already final for this exact state (an edit after the recheck).
    Otherwise: while maintenance is incomplete or unverifiable they are provisional (basis cleared); once it is
    complete, readings carried over from an earlier / unknown state keep needing the SHIFT Supervisor recheck -
    re-saving them is never a substitute for it."""
    if not is_test_after(header):
        return
    if is_v2_test_after(header):
        header.ta_values_basis = V2_EVIDENCE     # workflow v2: readings are never provisional
        return
    if unverifiable or not _complete(state):
        header.ta_values_basis = None
        if header.ta_provisional_at is None and has_readings:   # an empty form holds nothing provisional
            header.ta_provisional_at = _now()
        return
    if matches_state(header.ta_values_basis, state):
        return
    if not had_values and header.ta_provisional_at is None:
        # Nothing was measured before (an empty form, possibly stamped under an earlier state): these are the
        # first readings, taken now, under complete maintenance.
        header.ta_values_basis = state["digest"]


def stamp_submission(header, state) -> dict | None:
    """The one Test After submission gate (DRAFT/REJECTED -> SUBMITTED, and create-and-submit), applied under the
    header row lock. Never refuses on maintenance grounds (2026-11-24 rule). Stamps the evidence:
      * FINAL  - maintenance complete AND the readings were taken / rechecked under exactly this state: the digest;
      * PROVISIONAL - anything else (maintenance incomplete, readings from an earlier / unknown state, or
        Operations Dashboard unreachable): the PROVISIONAL_EVIDENCE sentinel.
    Returns None for a final submission, or the facts to audit for a provisional one."""
    if not is_test_after(header):
        return None
    if is_v2_test_after(header):
        header.ta_evidence_basis = V2_EVIDENCE   # workflow v2: final at submission; only a Supervisor rejection undoes it
        return None
    if _complete(state) and matches_state(header.ta_values_basis, state):
        header.ta_evidence_basis = state["digest"]
        return None
    header.ta_evidence_basis = PROVISIONAL_EVIDENCE
    if state is None:
        reasons = ["OPERATIONS_DASHBOARD_UNAVAILABLE"]
    elif not _complete(state):
        reasons = list(state.get("reasons") or ["MAINTENANCE_NOT_COMPLETE"])
    else:
        reasons = ["READINGS_PREDATE_CURRENT_MAINTENANCE_STATE"]
    return {"reasons": reasons, "maintenance_digest": (state or {}).get("digest"),
            "unresolved_booking_ids": (state or {}).get("unresolved_booking_ids") or [],
            "inspection_stage_status": (state or {}).get("inspection_stage_status"),
            "values_basis": header.ta_values_basis}


def log_provisional_submission(db: Session, header, user, info: dict) -> None:
    """Audit a provisional submission with the exact readings submitted (activity_logs is append-only)."""
    db.add(ActivityLog(
        action=ACTION_SUBMITTED_PROVISIONALLY, entity_type="checksheet", entity_id=header.id,
        user_id=getattr(user, "id", None), section_id=header.section_id,
        description=f"Test After checksheet {header.id} submitted provisionally (not final): {', '.join(info['reasons'])}",
        new_value={"values": {str(k): v for k, v in current_values(db, header.id).items()}},
        activity_metadata={"shed_visit_id": header.shed_visit_id, "template_id": header.template_id, **info},
    ))


def assert_evidence_valid(header, state) -> None:
    """Approval / digital signing of a Test After: its evidence must still describe the current maintenance state.
    Pre-091 submissions (no stamp) keep their previous behaviour."""
    if not is_test_after(header) or header.ta_evidence_basis is None:
        return
    if state is None:
        raise HTTPException(status_code=503, detail=DASHBOARD_UNAVAILABLE)
    if evidence_invalidated(header, state):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": EVIDENCE_INVALIDATED,
            "message": PROVISIONAL_SUBMISSION_MESSAGE if is_provisional_submission(header) else EVIDENCE_INVALIDATED_MESSAGE,
            "revalidation_required": True, "provisional": is_provisional_submission(header)})


# -------------------------------------------------------------------------------------- audit helpers --

def current_values(db: Session, checksheet_id: int) -> dict[int, Optional[str]]:
    rows = db.query(ChecksheetValue).filter(ChecksheetValue.checksheet_id == checksheet_id).order_by(ChecksheetValue.field_id).all()
    return {r.field_id: r.field_value for r in rows}


def log_provisional_values_replaced(db: Session, header, user, old: dict, new: dict) -> None:
    """An edit is about to overwrite readings that were never final: preserve them (activity_logs is append-only)."""
    db.add(ActivityLog(
        action=ACTION_PROVISIONAL_VALUES_REPLACED, entity_type="checksheet", entity_id=header.id,
        user_id=getattr(user, "id", None), section_id=header.section_id,
        description=f"Provisional Test After readings of checksheet {header.id} replaced before the recheck",
        old_value={"values": {str(k): v for k, v in old.items()}},
        new_value={"values": {str(k): v for k, v in new.items()}},
        activity_metadata={"shed_visit_id": header.shed_visit_id, "template_id": header.template_id,
                           "ta_values_basis": header.ta_values_basis,
                           "ta_provisional_at": header.ta_provisional_at.isoformat() if header.ta_provisional_at else None},
    ))


# ------------------------------------------------------------------------------------- authorisation --

def may_recheck_any(user) -> bool:
    """Who may authorise the final recheck or a revalidation: an ACTIVE Supervisor of the SHIFT section (by section
    CODE). SHIFT Technicians enter and update draft readings but do not authorise; Admin, PPIO and every other section
    have no recheck permission. Read from the authenticated user's database row, never the request."""
    if user is None or not getattr(user, "is_active", False) or user.role != "Supervisor":
        return False
    section = getattr(user, "section", None)
    return (getattr(section, "code", None) or "").strip().upper() == RECHECK_SECTION_CODE


def can_recheck(user: User, header) -> bool:
    return may_recheck_any(user)


def _refuse(code: int, key: str, message: str, **extra):
    raise HTTPException(status_code=code, detail={"code": key, "message": message, **extra})


def _locked_test_after(db: Session, checksheet_id: int, user: User):
    # PPIO Phase 2B: the visit's shared scope lock BEFORE the row lock (one lock order everywhere),
    # and a Test After superseded by a schedule revision is history - never rechecked.
    from app.services import visit_scope_lock
    visit_scope_lock.guard_checksheet_write(db, db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first())
    header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).with_for_update().first()
    if header is None:
        raise HTTPException(status_code=404, detail="Checksheet not found")
    visit_scope_lock.refuse_closed_visit_write(db, header.shed_visit_id)
    if not is_test_after(header):
        _refuse(409, "NOT_A_TEST_AFTER_CHECKSHEET", "Only a Minor Test After checksheet can be rechecked.")
    if not can_recheck(user, header):
        _refuse(403, "TEST_AFTER_RECHECK_NOT_PERMITTED",
                "Only a SHIFT section Supervisor can authorise the recheck of Test After readings.")
    return header


def _state_for(header):
    state = maintenance_state_or_none(header.shed_visit_id)
    if state is None:
        raise HTTPException(status_code=503, detail=DASHBOARD_UNAVAILABLE)
    if not _complete(state):
        _refuse(409, "MAINTENANCE_NOT_COMPLETE", MAINTENANCE_INCOMPLETE_MESSAGE, reasons=state.get("reasons") or [],
                unresolved_booking_ids=state.get("unresolved_booking_ids") or [],
                inspection_stage_status=state.get("inspection_stage_status"))
    return state


def _review(old: dict, payload: TestAfterRecheckRequest, *, allow_updates: bool):
    decisions = {f.field_id: f for f in payload.fields}
    if len(decisions) != len(payload.fields):
        _refuse(422, "DUPLICATE_FIELD", "Each reading may appear once.")
    unreviewed = sorted(fid for fid, v in old.items() if v not in (None, "") and fid not in decisions)
    if unreviewed:
        _refuse(422, "RECHECK_INCOMPLETE", "Every reading must be reviewed (confirmed or updated).", unreviewed_field_ids=unreviewed)
    bad = []
    for fid, f in decisions.items():
        before, after = (old.get(fid) or "").strip(), (f.value or "").strip()
        if f.decision == "CONFIRMED" and after != before:
            bad.append({"field_id": fid, "problem": "CONFIRMED but the value differs from the recorded reading"})
        if f.decision == "UPDATED" and (after == before or not allow_updates):
            bad.append({"field_id": fid, "problem": "UPDATED but the value equals the recorded reading" if allow_updates
                        else "a submitted / signed reading cannot be changed here"})
    if bad:
        _refuse(422, "RECHECK_DECISION_MISMATCH", "Mark a reading UPDATED only when its value changed.", fields=bad)
    return decisions


# ------------------------------------------------------------------------------------- the recheck --

def recheck_test_after(db: Session, checksheet_id: int, payload: TestAfterRecheckRequest, user: User):
    """Final recheck of a DRAFT/REJECTED Test After once maintenance is complete (gate B3), applied through the
    normal update path atomically with its confirmation and audit."""
    from app.services import checksheet_service

    header = _locked_test_after(db, checksheet_id, user)
    if is_v2_test_after(header):
        _refuse(409, "TEST_AFTER_RECHECK_NOT_APPLICABLE",
                "Revised workflow: Test After readings are final when saved; a correction goes through Supervisor rejection.")
    if header.status not in EDITABLE:
        _refuse(409, "TEST_AFTER_RECHECK_NOT_EDITABLE",
                f"A {header.status} checksheet cannot be rechecked; use revalidation for submitted readings.")
    state = _state_for(header)
    if matches_state(header.ta_values_basis, state):
        if header.ta_recheck_confirmed_at is not None:   # retry of a recheck that already succeeded
            _refuse_if_lost_update(db, header, payload)
            db.rollback()
            return checksheet_service.get_checksheet_detail(db, checksheet_id, user)
        db.rollback()
        _refuse(409, "TEST_AFTER_RECHECK_NOT_REQUIRED",
                "These Test After readings were taken after the maintenance was complete; no recheck is needed.")

    old = current_values(db, header.id)
    _assert_current_review(header, old, state, payload)
    decisions = _review(old, payload, allow_updates=True)
    new = {fid: f.value for fid, f in decisions.items()}
    for fid, v in old.items():
        new.setdefault(fid, v)
    loco_model = checksheet_service._loco_model_for_checksheet(db, header.locomotive_id)
    provided = [{"field_id": k, "value": v} for k, v in new.items()]
    missing = checksheet_service._validate_required_values_for_template(
        db, header.template_id, provided, header.schedule_variant, loco_model=loco_model)
    if missing:
        _refuse(422, "RECHECK_REQUIRED_VALUES_MISSING", f"Missing required readings: {', '.join(missing)}")
    checksheet_service._validate_na_answers(db, header.template_id, provided, loco_model)
    try:
        return _apply_recheck(db, header, user, state, old, decisions, new, payload)
    except Exception:
        # All-or-nothing: the confirmation, the stamp, the audit record and the values are one transaction.
        db.rollback()
        raise


def _apply_recheck(db: Session, header, user: User, state: dict, old: dict, decisions: dict, new: dict, payload):
    from app.services import checksheet_service
    from app.schemas.checksheet_header import ChecksheetFieldValue, ChecksheetHeaderUpdate

    now = _now()
    previous_basis = header.ta_values_basis
    if header.ta_provisional_at is None:
        header.ta_provisional_at = now          # a pre-091 draft of unknown basis: recorded as provisional
    header.ta_recheck_confirmed_at = now
    header.ta_recheck_confirmed_by = user.id
    header.ta_values_basis = state["digest"]
    changed = sorted(fid for fid, f in decisions.items() if f.decision == "UPDATED")
    db.add(ActivityLog(
        action=ACTION_RECHECK_CONFIRMED, entity_type="checksheet", entity_id=header.id,
        user_id=user.id, section_id=header.section_id,
        description=f"Post-maintenance SHIFT recheck of Test After checksheet {header.id}: "
                    f"{len(decisions) - len(changed)} reading(s) confirmed, {len(changed)} updated",
        old_value={"provisional_values": {str(k): v for k, v in old.items()}},
        new_value={"rechecked_values": {str(k): v for k, v in new.items()}},
        activity_metadata={
            "shed_visit_id": header.shed_visit_id, "template_id": header.template_id,
            "actor_role": user.role, "actor_section_code": RECHECK_SECTION_CODE,
            "ta_provisional_at": header.ta_provisional_at.isoformat(),
            "maintenance_digest": state["digest"], "previous_values_basis": previous_basis,
            "inspection_stage_status": state.get("inspection_stage_status"),
            "confirmed_field_ids": sorted(fid for fid, f in decisions.items() if f.decision == "CONFIRMED"),
            "updated_field_ids": changed, "remarks": (payload.remarks or "").strip() or None,
            **_review_counts(decisions),
        },
    ))
    # The normal update path (all its validation and ownership rules); it re-stamps nothing because the stamp
    # above already matches, and commits the values, the confirmation and the audit row together.
    return checksheet_service.update_checksheet(
        db, header.id,
        ChecksheetHeaderUpdate(values=[ChecksheetFieldValue(field_id=k, value=v) for k, v in new.items() if v is not None]),
        user, _maintenance_state=state,
    )


# --------------------------------------------------------------------------------- the revalidation --

def _validate_correction(db: Session, header, new: dict, changed: list[int]) -> None:
    """A Supervisor's correction passes the same field rules as a submission: every corrected field belongs to this
    template (and loco model), every required reading is present, and N/A only where it is allowed."""
    from app.services import checksheet_service

    loco_model = checksheet_service._loco_model_for_checksheet(db, header.locomotive_id)
    foreign = checksheet_service._ensure_values_belong_to_template(
        db, header.template_id, changed, loco_model=loco_model, strict_scope=True)
    if foreign:
        _refuse(422, "CORRECTION_FIELD_NOT_APPLICABLE", "A corrected reading does not belong to this checksheet.",
                field_ids=sorted(foreign))
    provided = [{"field_id": k, "value": v} for k, v in new.items()]
    missing = checksheet_service._validate_required_values_for_template(
        db, header.template_id, provided, header.schedule_variant, loco_model=loco_model)
    if missing:
        _refuse(422, "RECHECK_REQUIRED_VALUES_MISSING", f"Missing required readings: {', '.join(missing)}")
    checksheet_service._validate_na_answers(db, header.template_id, provided, loco_model)



def revalidate_test_after(db: Session, checksheet_id: int, payload: TestAfterRecheckRequest, user: User):
    """Revalidation of a SUBMITTED / UNDER_REVIEW / APPROVED (signed) Test After whose evidence was invalidated by
    a later maintenance change, or which was submitted provisionally.

    Confirm-only, except for ONE case (decision 2026-11-25): an unsigned SUBMITTED form with PROVISIONAL evidence
    (supervisor_may_correct), whose readings the SHIFT Supervisor may correct in the same single confirmation.
    The corrected values go through the submission's own field rules, and the values, the final evidence stamp and
    one audit row (original + corrected values) are committed together or not at all. The original submission's
    identity and time are untouched. Everything else - a finally submitted, UNDER_REVIEW, APPROVED or signed form -
    is re-confirmed UNCHANGED, nothing is rewritten and any signature is untouched; a changed reading there still
    goes through the existing reject -> correct -> recheck path (no supersede workflow for a signed form)."""
    from app.services import checksheet_service

    header = _locked_test_after(db, checksheet_id, user)
    if is_v2_test_after(header):
        _refuse(409, "TEST_AFTER_REVALIDATION_NOT_APPLICABLE",
                "Revised workflow: a submitted Test After stays valid unless a Supervisor rejects it; there is nothing "
                "to revalidate.")
    if header.status not in SUBMITTED_STATES:
        _refuse(409, "TEST_AFTER_REVALIDATION_NOT_APPLICABLE", "Only a submitted Test After can be revalidated.")
    if header.ta_evidence_basis is None:
        _refuse(409, "TEST_AFTER_REVALIDATION_NOT_APPLICABLE",
                "This Test After predates the maintenance-state check; it has nothing to revalidate.")
    state = _state_for(header)
    if matches_state(header.ta_evidence_basis, state):
        _refuse_if_lost_update(db, header, payload)
        db.rollback()
        return checksheet_service.get_checksheet_detail(db, checksheet_id, user)   # nothing changed / a retry
    old = current_values(db, header.id)
    _assert_current_review(header, old, state, payload)
    correctable = supervisor_may_correct(header)
    decisions = _review(old, payload, allow_updates=correctable)
    changed = sorted(fid for fid, f in decisions.items() if f.decision == "UPDATED")
    new = dict(old)
    if changed:
        new.update({fid: decisions[fid].value for fid in changed})
        _validate_correction(db, header, new, changed)
    try:
        previous = header.ta_evidence_basis
        was_provisional = previous == PROVISIONAL_EVIDENCE
        for fid in changed:
            row = (db.query(ChecksheetValue)
                   .filter(ChecksheetValue.checksheet_id == header.id, ChecksheetValue.field_id == fid).one())
            row.field_value = new[fid]
        header.ta_evidence_basis = state["digest"]
        header.ta_values_basis = state["digest"]
        db.add(ActivityLog(
            action=ACTION_REVALIDATED, entity_type="checksheet", entity_id=header.id, user_id=user.id,
            section_id=header.section_id,
            description=(f"SHIFT Supervisor revalidated Test After checksheet {header.id} ({header.status}): "
                         + (f"{len(changed)} reading(s) corrected, {len(decisions) - len(changed)} confirmed unchanged"
                            if changed else "every reading re-confirmed unchanged")),
            old_value={"evidence_basis": previous, "values": {str(k): v for k, v in old.items()}},
            new_value={"evidence_basis": state["digest"], "values": {str(k): v for k, v in new.items()}},
            activity_metadata={"shed_visit_id": header.shed_visit_id, "status": header.status,
                               "finalised_provisional_submission": was_provisional,
                               "actor_role": user.role, "actor_section_code": RECHECK_SECTION_CODE,
                               "signed": bool(getattr(header, "digital_signature", None)),
                               "maintenance_digest": state["digest"],
                               "confirmed_field_ids": sorted(fid for fid in decisions if fid not in changed),
                               "updated_field_ids": changed,
                               "supervisor_corrected": bool(changed),
                               "original_submitted_by": header.submitted_by,
                               "original_submitted_at": header.submitted_at.isoformat() if header.submitted_at else None,
                               "remarks": (payload.remarks or "").strip() or None,
                               **_review_counts(decisions)},
        ))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return checksheet_service.get_checksheet_detail(db, checksheet_id, user)
