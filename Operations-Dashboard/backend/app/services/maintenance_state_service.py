"""Physical-maintenance completion state of a Minor shed visit (BL-DCMS migration 091, engineering gate B3).

Test After certifies the locomotive AFTER maintenance, so its final readings are valid only against the
exact maintenance state they were taken (or rechecked) under. This module is the one authority for that
state:

  complete  - the Schedule Inspection is PHYSICALLY complete - its stage is COMPLETED, or (SHIFT workflow
              correction, 2026-12-10) the stage is IN_PROGRESS and every blocking inspection requirement is
              satisfied by a submitted checksheet, so that only the Supervisors' section sign-off (a
              documentation step, migration 076) is outstanding - AND every blocking defect booking of the
              visit is attended (the same "unresolved" rule Shed Out applies). Section sign-off still gates
              the Schedule Inspection stage itself, and therefore the Test After stage, Ready and Shed Out;
              it no longer gates Test After submission, revalidation or signing;
  digest    - a fingerprint of everything that represents physical maintenance on the visit: every defect booking and each of its section assignments (status and attendance time),
              and every inspection checksheet (id, satisfied-or-not, submission time). ANY later change - a defect reopened, a new
              defect registered, a section added to a defect, a defect re-attended, an inspection checksheet
              rejected/added/corrected - produces a different digest.

BL-DCMS stamps each Test After checksheet with the digest its readings were taken / rechecked under and the
digest at final submission. Every gate compares that stamp with the CURRENT digest: a mismatch means the
readings no longer describe the maintained locomotive ("evidence invalidated").

Digest versions. "m3" (current) leaves the inspection STAGE's status/completion time out: that changes when the
sections are signed off, which is documentation, not maintenance - every inspection checksheet's own submission
state stays in the fingerprint. "m1" (2026-11-23 .. 2026-12-10) included it. Stamps already written under m1
stay valid for as long as the state they describe is unchanged: `accepted_digests` = [current m3, current m1],
and every comparison accepts either. Nothing is restamped.

Test After's own findings (booking_source TEST_AFTER) are excluded: they are raised BY the Test After
submission, are enforced by the Test After stage and by Shed Out as before, and including them would make
every Test After invalidate itself.
"""

import hashlib
import json
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.db.models import Booking, BookingSectionAssignment, ShedVisitStage

EXCLUDED_BOOKING_SOURCES = ("TEST_AFTER",)
RESOLVED_ASSIGNMENT_STATUS = "ATTENDED"
SATISFYING_STATUSES = ("SUBMITTED", "UNDER_REVIEW", "APPROVED")
EVIDENCE_INVALIDATED = "EVIDENCE_INVALIDATED"
# BL-DCMS 2026-11-24: a Test After SUBMITTED before maintenance was complete carries this sentinel stamp. It is
# never a digest, so - exactly like stale evidence - it never satisfies its requirement; it is only labelled
# apart so the shed sees "submitted provisionally" rather than "maintenance changed".
PROVISIONAL_EVIDENCE = "provisional"
EVIDENCE_PROVISIONAL = "EVIDENCE_PROVISIONAL"

REASON_INSPECTION_NOT_COMPLETED = "INSPECTION_NOT_COMPLETED"
REASON_UNRESOLVED_BOOKINGS = "UNRESOLVED_BOOKINGS"
REASON_BLDCMS_UNAVAILABLE = "BLDCMS_UNAVAILABLE"
DIGEST_VERSION = "m3"
LEGACY_DIGEST_VERSIONS = ("m1",)          # still accepted, recomputed from the current state


@dataclass
class MaintenanceState:
    complete: bool
    digest: str | None
    inspection_status: str | None
    unresolved_booking_ids: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    # Every digest a stamp may equal to describe THIS state: [current, legacy m1]. Empty when unknowable.
    accepted_digests: list = field(default_factory=list)
    # True when the inspection counts as physically complete although its stage still awaits section sign-off.
    inspection_signoff_pending: bool = False

    def accepts(self, basis) -> bool:
        return bool(basis) and basis in self.accepted_digests


def _hash(payload: dict) -> str:
    return payload["v"] + ":" + hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()[:40]


def _inspection_requirements_satisfied(db: Session, visit_id: int, inspection, checksheet_items: list[dict]) -> bool:
    """The Schedule Inspection's CHECKSHEET gate exactly as checksheet_stage_reconciliation_service applies it to
    SCHEDULE_INSPECTION - configured, configuration complete, every blocking requirement (less the rows a
    pre-revision Legacy Inspection closure still covers on a revised scope) satisfied by a submitted form - and
    nothing else: the section sign-off is deliberately NOT part of it. Evaluated over the checksheet items the
    caller already holds; it never calls the reconciliation (whose index read re-enters this module). Read-only.
    Fails closed (False) on anything it cannot evaluate."""
    if inspection is None or inspection.status != "IN_PROGRESS":
        return False                     # PENDING: the schedule has not started; COMPLETED is handled by the caller
    try:
        from app.db.models import ShedVisit
        from app.services import scope_lineage
        from app.services.checksheet_progress_service import _correlate_requirement
        from app.services.checksheet_work_package_service import _get_existing_package

        visit = db.get(ShedVisit, visit_id)
        package = _get_existing_package(db, visit_id)
        if visit is None or package is None or package.minor_inspection_configuration_complete is not True:
            return False
        requirements = [r for r in package.requirements if r.workflow_stage_type == "SCHEDULE_INSPECTION"]
        if not requirements:
            return False                 # NOT CONFIGURED never completes vacuously (same rule as the reconciliation)
        blocking = [r for r in requirements if r.blocks_completion]
        lineage = scope_lineage.for_package(db, visit, package)
        if lineage.revised:
            from app.services.legacy_inspection_closure_service import closed_requirement_ids
            closed = scope_lineage.legacy_closed_current_ids(db, visit, package, lineage, closed_requirement_ids(db, visit_id))
            blocking = [r for r in blocking if r.id not in closed]
        index: dict = {}
        for item in checksheet_items:
            item["checksheet_id"], item["status"]
            index.setdefault((item["workflow_stage_type"], item["template_id"]), []).append(item)
        return all(_correlate_requirement(r, index, lineage).satisfied for r in blocking)
    except (KeyError, TypeError, AttributeError):
        return False


def _iso(value):
    return value.isoformat() if value is not None else None


def compute(db: Session, visit_id: int, checksheet_items: list[dict] | None, *, lock: bool = False) -> MaintenanceState:
    """`checksheet_items` = BL-DCMS's raw item list for this visit (None = could not be read: the state is
    then unknowable and never complete). lock=True takes FOR SHARE locks on the visit's defect assignments,
    so a concurrent reopen/attend serialises behind the caller's decision (Mark Ready / Shed Out)."""
    inspection = (
        db.query(ShedVisitStage)
        .filter(ShedVisitStage.retired_at.is_(None), ShedVisitStage.shed_visit_id == visit_id, ShedVisitStage.stage_type == "SCHEDULE_INSPECTION")
        .one_or_none()
    )
    bookings = (
        db.query(Booking)
        .filter(Booking.shed_visit_id == visit_id, Booking.booking_source.notin_(EXCLUDED_BOOKING_SOURCES))
        .order_by(Booking.id)
        .all()
    )
    ids = [b.id for b in bookings]
    assignments_by_booking: dict[int, list] = {}
    if ids:
        query = db.query(BookingSectionAssignment).filter(BookingSectionAssignment.booking_id.in_(ids))
        if lock:
            query = query.with_for_update(read=True)
        for a in query.order_by(BookingSectionAssignment.id).all():
            assignments_by_booking.setdefault(a.booking_id, []).append(a)

    unresolved = [
        b.id for b in bookings
        if not assignments_by_booking.get(b.id)
        or any(a.status != RESOLVED_ASSIGNMENT_STATUS for a in assignments_by_booking[b.id])
    ]
    reasons = []
    inspection_done = inspection is not None and inspection.status == "COMPLETED"
    signoff_pending = False
    if not inspection_done and checksheet_items is not None:
        signoff_pending = inspection_done = _inspection_requirements_satisfied(db, visit_id, inspection, checksheet_items)
    if not inspection_done:
        reasons.append(REASON_INSPECTION_NOT_COMPLETED)
    if unresolved:
        reasons.append(REASON_UNRESOLVED_BOOKINGS)
    if checksheet_items is None:
        reasons.append(REASON_BLDCMS_UNAVAILABLE)
        return MaintenanceState(False, None, inspection.status if inspection else None, unresolved, reasons)

    payload = {
        "v": DIGEST_VERSION,
        "bookings": [
            [b.id, b.booking_source,
             [[a.id, a.section_id, a.status, _iso(a.attended_at)] for a in assignments_by_booking.get(b.id, [])]]
            for b in bookings
        ],
        # Review progress (SUBMITTED -> UNDER_REVIEW -> APPROVED) is not a maintenance change, so a satisfied
        # form is fingerprinted as SATISFIED; a rejection/correction changes it, and a resubmission renews
        # submitted_at, so a rejected-then-resubmitted form never restores an earlier digest.
        "inspection_checksheets": sorted(
            [int(i["checksheet_id"]),
             "SATISFIED" if i.get("status") in SATISFYING_STATUSES else str(i.get("status")),
             str(i.get("submitted_at"))]
            for i in checksheet_items if i.get("workflow_stage_type") == "SCHEDULE_INSPECTION"
        ),
    }
    # PPIO Phase 2C: B3 evidence is bound to the ACTIVE MAINTENANCE SCOPE. On a revised scope (package
    # version >= 2) the version is part of the fingerprint, so a Test After stamped under an earlier scope
    # can never match the current one. Omitted for version 1, so every existing stamp keeps its digest.
    from app.services.visit_scope_lock import active_package_version
    scope_version = active_package_version(db, visit_id)
    if scope_version is not None and scope_version >= 2:
        payload["scope_version"] = scope_version
    digest = _hash(payload)
    # m1 = the same payload plus the inspection stage's [status, completed_at] - byte-for-byte the 091 formula.
    legacy = [_hash({**payload, "v": v, "inspection": [inspection.status, _iso(inspection.completed_at)] if inspection else None})
              for v in LEGACY_DIGEST_VERSIONS]
    return MaintenanceState(not reasons, digest, inspection.status if inspection else None, unresolved, reasons,
                            accepted_digests=[digest, *legacy], inspection_signoff_pending=signoff_pending)


def invalidate_stale_test_after(db: Session, visit_id: int, checksheet_items: list[dict] | None,
                                *, lock: bool = False) -> list[dict] | None:
    """Returns the item list with every submitted Test After whose evidence stamp no longer matches the
    current maintenance state re-labelled EVIDENCE_INVALIDATED (a status that never satisfies a
    requirement), so the one correlation every gate uses - Test After stage completion, Mark Ready, Shed
    Out - refuses it. A NEW list of copied items: the caller's response objects are never mutated. Items
    without a stamp (Test After submitted before migration 091) are left exactly as they were."""
    if not isinstance(checksheet_items, list):
        return checksheet_items          # unreadable / malformed: the caller's own validation fails closed
    from app.db.models import ShedVisit
    if getattr(db.get(ShedVisit, visit_id), "workflow_version", 1) == 2:
        return checksheet_items          # workflow v2: Test After is never invalidated by documentation or a digest
    if not any(isinstance(i, dict) and i.get("ta_evidence_basis") for i in checksheet_items):
        return checksheet_items          # nothing stamped (no 091 Test After): nothing to judge, no extra queries
    state = compute(db, visit_id, [i for i in checksheet_items if isinstance(i, dict)], lock=lock)
    out = []
    for item in checksheet_items:
        basis = item.get("ta_evidence_basis") if isinstance(item, dict) else None
        if (basis and item.get("workflow_stage_type") == "TEST_AFTER" and item.get("status") in SATISFYING_STATUSES
                and (not state.complete or not state.accepts(basis))):
            item = {**item, "status_before_invalidation": item["status"],
                    "status": EVIDENCE_PROVISIONAL if basis == PROVISIONAL_EVIDENCE else EVIDENCE_INVALIDATED}
        out.append(item)
    return out
