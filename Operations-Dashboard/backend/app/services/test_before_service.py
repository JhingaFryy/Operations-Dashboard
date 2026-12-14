"""Test Before (Minor Schedule, stage_order 1) workflow: view, start,
findings creation, findings listing, and the completion gate.

See app/services/workflow_common.py for the shared visit/stage lookups and
authorization checks (extracted in Phase 3B so Schedule Inspection doesn't
duplicate them), and its module docstring for the shed_visit_events audit
limitation this phase already worked around.
"""

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.clients.bldcms import BLDCMSClient
from app.clients.loco_master import (
    LocoMasterAuthError,
    LocoMasterClient,
    LocoMasterNotFoundError,
    LocoMasterUnavailableError,
)
from app.db.models import (
    Booking,
    BookingDefectType,
    BookingSectionAssignment,
    Section,
    ShedVisit,
    ShedVisitEvent,
    User,
)
from app.core.authz import can_skip_test_before
from app.core.roles import canonical_role
from app.services.shed_visit_phase import compute_minor_workflow_analytics
from app.schemas.bookings import BookingAssignmentDetail, EquipmentPathItemBrief
from app.schemas.section_dashboard import DefectTypeBrief
from app.schemas.workflow import (
    MinorWorkflowAnalyticsOut,
    StageOut,
    TestBeforeBookingIn,
    TestBeforeBookingOut,
    TestBeforeBookingsResponse,
    WorkflowOut,
)
from app.services.booking_creation_service import create_booking, resolve_and_validate_bookings
from app.domain.schedule import is_valid_schedule_pair
from app.services.workflow_common import (
    STAGE_SATISFIED_STATUSES,
    stage_out,
    assert_no_later_stage_started,
    assert_visit_open,
    assert_visit_view_access,
    error,
    get_stage_or_404,
    get_stages,
    get_visit_or_404,
    require_minor,
    test_before_legacy_waived,
)
from app.services.visit_scope_lock import guard_visit_write  # PPIO Phase 2B: scope lock first

TEST_BEFORE = "TEST_BEFORE"


def _stage_out(stage) -> StageOut:
    return stage_out(stage)


def _with_skipper_name(db: Session, out: StageOut, viewer: User) -> StageOut:
    """Name the user who skipped Test Before - only for a viewer who may skip it themselves."""
    if out.status == "SKIPPED" and out.skipped_by is not None and can_skip_test_before(viewer):
        skipper = db.get(User, out.skipped_by)
        out.skipped_by_name = getattr(skipper, "name", None)
    return out


def get_workflow(db: Session, visit_id: int, current_user: User) -> WorkflowOut:
    visit = get_visit_or_404(db, visit_id)
    assert_visit_view_access(db, visit_id, current_user)
    # The read-only workflow summary serves MINOR and valid MAJOR (IOH/TOH) visits. A MAJOR visit has no
    # workflow stages (no Test Before / Schedule Inspection / Test After rows are ever created for it), so it
    # returns an empty stage list; its readiness lives in its work package and checksheets. Every Minor
    # stage ACTION still calls require_minor() and refuses MAJOR. Anything else (no family / an invalid
    # pair) is still WORKFLOW_NOT_APPLICABLE.
    if not (visit.schedule_family == "MAJOR" and is_valid_schedule_pair("MAJOR", visit.schedule_variant)):
        require_minor(visit)

    stages = get_stages(db, visit_id)
    stages_by_type = {s.stage_type: s for s in stages}
    analytics = compute_minor_workflow_analytics(visit, stages_by_type)
    return WorkflowOut(
        shed_visit_id=visit.id,
        loco_number=visit.loco_number,
        arrival_at=visit.arrival_at,
        schedule_family=visit.schedule_family,
        schedule_variant=visit.schedule_variant,
        status=visit.status,
        stages=[_with_skipper_name(db, _stage_out(s), current_user) for s in stages],
        workflow_version=getattr(visit, "workflow_version", 1) or 1,
        schedule_started_at=visit.schedule_started_at,
        inspection_completed_at=visit.inspection_completed_at,
        ready_at=visit.ready_at,
        departed_at=visit.departed_at,
        analytics=MinorWorkflowAnalyticsOut(**vars(analytics)),
        test_before_legacy_waived=test_before_legacy_waived(visit, stages_by_type.get(TEST_BEFORE)),
        **_scope_fields(db, visit, stages_by_type.get(TEST_BEFORE)),
    )


def _scope_fields(db: Session, visit: ShedVisit, tb) -> dict:
    """PPIO Phase 2: scope version and the Test Before policy conflict (maintenance began, Test Before pending
    on a revised Minor scope, not carried, so neither a pre-maintenance test nor the ordinary skip exists)."""
    from app.services.visit_scope_lock import active_package_version

    version = active_package_version(db, visit.id)
    out = {"scope_version": version}
    if (version or 1) >= 2 and visit.schedule_family == "MINOR" and tb is not None \
            and tb.status not in STAGE_SATISFIED_STATUSES and visit.schedule_started_at is not None \
            and not test_before_legacy_waived(visit, tb):
        out["test_before_policy_conflict"] = True
        out["test_before_conversion_skip"] = conversion_skip_eligibility(db, visit)
    return out


SKIP_CHANNEL_OPERATIONS_DASHBOARD = "OPERATIONS_DASHBOARD"
SKIP_CHANNEL_BLDCMS_DASHBOARD = "BLDCMS_DASHBOARD"


def _refuse_if_test_before_work_is_complete(db: Session, bldcms_client: BLDCMSClient, visit_id: int, actor: User) -> None:
    """Never relabel finished Test Before work as SKIPPED.

    BL-DCMS asks this service to reconcile after every signature, but that call is fire-and-forget:
    if it was lost (or is still queued behind a lock), Test Before can be fully satisfied yet still
    read IN_PROGRESS. An evaluate-only run of the one reconciliation gate (dry_run=True: no write;
    commit=False: it never commits or rolls back, so the caller's row locks stay held) tells us what
    the stage really is.

    MUST be called while skip_test_before holds the visit and Test Before stage row locks, after its
    own status checks - never before. Evaluated earlier, the evidence can go stale: a submission that
    completes Test Before while the skip waits on the lock would be overwritten as SKIPPED (reproduced
    on PostgreSQL by tests/race_tb_skip.py before this was moved under the lock).

    Refuses when the evidence says Test Before is complete (complete it instead), or when the
    evidence cannot be read (BL-DCMS unreachable - fail closed, never guess). Every other outcome
    (no package yet, Test Before not configured for this locomotive, forms still outstanding,
    already skipped/completed, visit closed or not Minor) is left to skip_test_before's own checks.
    """
    from app.services.checksheet_stage_reconciliation_service import (
        REASON_BLDCMS_UNAVAILABLE,
        REASON_COMPLETED,
        ReconciliationActor,
        reconcile_visit_checksheet_stages,
    )

    try:
        result = reconcile_visit_checksheet_stages(
            db, bldcms_client, visit_id, ReconciliationActor(actor_type="USER", actor_user_id=actor.id),
            target_stage=TEST_BEFORE, dry_run=True, commit=False,
        )
    except HTTPException:
        return  # closed / not Minor: already refused by skip_test_before before this is reached
    stage = next((s for s in result.stages if s.workflow_stage_type == TEST_BEFORE), None)
    if stage is None:
        return
    if stage.reason == REASON_COMPLETED and stage.current_status == "COMPLETED":
        raise error(
            status.HTTP_409_CONFLICT,
            "TEST_BEFORE_WORK_COMPLETE",
            "Every required Test Before checksheet is already complete for this shed visit; "
            "complete Test Before instead of skipping it.",
        )
    if stage.reason == REASON_BLDCMS_UNAVAILABLE:
        raise error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "TEST_BEFORE_EVIDENCE_UNAVAILABLE",
            "BL-DCMS could not be reached to confirm this visit's Test Before checksheets; "
            "Test Before was not skipped. Try again.",
        )


def skip_test_before(
    db: Session,
    visit_id: int,
    actor: User,
    *,
    reason: str | None = None,
    channel: str = SKIP_CHANNEL_OPERATIONS_DASHBOARD,
    bldcms_client: BLDCMSClient | None = None,
    request_id: str | None = None,
) -> StageOut:
    """Audited skip of THIS visit's Test Before (migration 012) by an Admin or a SHIFT Supervisor.

    Not "optional": the stage becomes SKIPPED (never COMPLETED, completed_at stays NULL), no
    checksheet is created, changed or signed, and a TEST_BEFORE_SKIPPED event records who (id,
    role, section code), when, why, from where and for which locomotive. Test After is untouched
    and stays required. Idempotent: skipping an already-skipped Test Before returns the existing
    record and writes nothing (no second event).

    Every route authenticates first; this re-checks the actor (can_skip_test_before, against the
    database row) so no caller - including the internal service route acting for a BL-DCMS user -
    can skip on behalf of anyone else.

    Completed work is never relabelled: when BL-DCMS is configured, Test Before's own completion
    evidence is evaluated under the row locks, immediately before the write (an evaluate-only run
    of the single reconciliation gate). If every required
    Test Before checksheet is already satisfied the skip is refused - the stage must be completed,
    not skipped - and if that evidence cannot be read the skip is refused rather than guessed.
    """
    if not can_skip_test_before(actor):
        raise error(
            status.HTTP_403_FORBIDDEN,
            "TEST_BEFORE_SKIP_NOT_PERMITTED",
            "Only an Admin or a SHIFT section Supervisor can skip Test Before.",
        )

    reason = (reason or "").strip() or None
    if not reason:
        raise error(422, "SKIP_REMARK_REQUIRED", "A reason is required to skip Test Before.")
    get_visit_or_404(db, visit_id)
    guard_visit_write(db, visit_id)
    try:
        visit = db.query(ShedVisit).filter(ShedVisit.id == visit_id).with_for_update().one()
        if visit.status == "CLOSED":
            raise error(
                status.HTTP_409_CONFLICT,
                "VISIT_CLOSED",
                "This shed visit is closed; Test Before can no longer be skipped.",
            )
        require_minor(visit)

        stage = get_stage_or_404(db, visit_id, TEST_BEFORE, for_update=True)
        if stage.status == "SKIPPED":
            db.rollback()
            return _stage_out(stage)
        if stage.status == "COMPLETED":
            raise error(
                status.HTTP_409_CONFLICT,
                "STAGE_ALREADY_COMPLETED",
                "Test Before is already completed for this shed visit; there is nothing to skip.",
            )
        from app.services.workflow_v2 import is_v2
        if (visit.inspection_completed_at is not None) if is_v2(visit) else (visit.schedule_started_at is not None):
            # v2: the schedule "starts" at PPIO assignment (a planning record), so the skip stays available until the
            # physical inspection is recorded complete. v1, unchanged: the skip exists to allow Start Schedule. After the schedule has started it would only
            # write a skipped_at that describes nothing - a schedule started under the previous
            # workflow is grandfathered instead (workflow_common.test_before_legacy_waived).
            raise error(
                status.HTTP_409_CONFLICT,
                "SCHEDULE_ALREADY_STARTED",
                "The schedule has already started; Test Before can no longer be skipped.",
            )
        if visit.status != "IN_SHED":
            raise error(
                status.HTTP_409_CONFLICT,
                "VISIT_NOT_IN_SHED",
                f"This shed visit is {visit.status}; Test Before can only be skipped while the locomotive is in shed.",
            )
        # Re-validate the completion evidence NOW, under the visit + stage row locks: a submission or
        # reconciliation that raced this request is either already visible here (refused) or will
        # queue behind these locks and find the stage SKIPPED - never a stale "incomplete".
        if bldcms_client is not None:
            _refuse_if_test_before_work_is_complete(db, bldcms_client, visit_id, actor)

        now = datetime.now(timezone.utc)
        previous_status = stage.status
        stage.status = "SKIPPED"
        stage.skipped_at = now
        stage.skipped_by = actor.id
        stage.skip_reason = reason
        stage.updated_at = now
        db.add(
            ShedVisitEvent(
                shed_visit_id=visit.id,
                event_type="TEST_BEFORE_SKIPPED",
                event_time=now,
                source="DASHBOARD",
                remarks=reason,
                event_data={
                    "stage": TEST_BEFORE,
                    "previous_stage_status": previous_status,
                    "new_stage_status": "SKIPPED",
                    "channel": channel,
                    "schedule_family": visit.schedule_family,
                    "schedule_variant": visit.schedule_variant,
                    "loco_number": visit.loco_number,
                    "actor_user_id": actor.id,
                    "actor_role": canonical_role(actor),
                    "actor_section_code": getattr(getattr(actor, "section", None), "code", None),
                    "request_id": request_id,
                },
                created_by=actor.id,
                created_at=now,
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(stage)
    return _stage_out(stage)


def start_test_before(db: Session, visit_id: int, current_user: User, occurred_at: datetime | None = None) -> StageOut:
    visit = get_visit_or_404(db, visit_id)
    guard_visit_write(db, visit_id)
    require_minor(visit)

    if visit.status not in ("IN_SHED", "READY"):
        raise error(
            status.HTTP_409_CONFLICT,
            "VISIT_NOT_OPEN",
            f"Shed visit is {visit.status}; TEST_BEFORE can only be started while the visit is open.",
        )

    try:
        stage = get_stage_or_404(db, visit_id, TEST_BEFORE, for_update=True)
        if stage.status != "PENDING":
            raise error(
                status.HTTP_409_CONFLICT,
                "STAGE_NOT_PENDING",
                f"TEST_BEFORE is {stage.status}; it can only be started from PENDING.",
            )
        assert_no_later_stage_started(db, visit_id, stage.stage_order, TEST_BEFORE)

        now = datetime.now(timezone.utc)
        stage.status = "IN_PROGRESS"
        from app.services.stage_timing_service import validate_manual_time
        stage.started_at = validate_manual_time(db, visit, stage, occurred_at) if occurred_at is not None else now
        stage.started_by = current_user.id
        stage.updated_at = now
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(stage)
    return _stage_out(stage)


def list_test_before_bookings(
    db: Session, client: LocoMasterClient, visit_id: int, current_user: User
) -> list[TestBeforeBookingOut]:
    get_visit_or_404(db, visit_id)
    assert_visit_view_access(db, visit_id, current_user)
    stage = get_stage_or_404(db, visit_id, TEST_BEFORE)

    bookings = (
        db.query(Booking)
        .filter(Booking.shed_visit_id == visit_id, Booking.stage_id == stage.id)
        .order_by(Booking.id)
        .all()
    )
    if not bookings:
        return []

    booking_ids = [b.id for b in bookings]
    assignments = (
        db.query(BookingSectionAssignment)
        .filter(BookingSectionAssignment.booking_id.in_(booking_ids))
        .all()
    )
    section_ids = {a.section_id for a in assignments}
    sections = {s.id: s for s in db.query(Section).filter(Section.id.in_(section_ids)).all()} if section_ids else {}
    user_ids = {a.started_by for a in assignments if a.started_by} | {
        a.attended_by for a in assignments if a.attended_by
    }
    user_names = (
        {u.id: u.name for u in db.query(User).filter(User.id.in_(user_ids)).all()} if user_ids else {}
    )

    defect_type_ids = {b.defect_type_id for b in bookings if b.defect_type_id is not None}
    defect_types = (
        {d.id: d for d in db.query(BookingDefectType).filter(BookingDefectType.id.in_(defect_type_ids)).all()}
        if defect_type_ids
        else {}
    )

    equipment_node_ids = {b.equipment_node_id for b in bookings if b.equipment_node_id is not None}
    equipment_names: dict[int, str] = {}
    equipment_paths: dict[int, list[EquipmentPathItemBrief]] = {}
    for node_id in equipment_node_ids:
        try:
            node = client.get_equipment_node(node_id)
            equipment_names[node_id] = node.get("name")
            equipment_paths[node_id] = [
                EquipmentPathItemBrief(id=p["id"], name=p["name"]) for p in node.get("path", [])
            ]
        except (LocoMasterNotFoundError, LocoMasterUnavailableError, LocoMasterAuthError):
            continue

    assignments_by_booking: dict[int, list[BookingSectionAssignment]] = {}
    for a in assignments:
        assignments_by_booking.setdefault(a.booking_id, []).append(a)

    results = []
    for booking in bookings:
        defect_type = defect_types.get(booking.defect_type_id) if booking.defect_type_id else None
        results.append(
            TestBeforeBookingOut(
                id=booking.id,
                status=booking.status,
                description=booking.description,
                equipment_node_id=booking.equipment_node_id,
                equipment_node_name=equipment_names.get(booking.equipment_node_id)
                if booking.equipment_node_id
                else None,
                equipment_path=equipment_paths.get(booking.equipment_node_id, []),
                defect_type=DefectTypeBrief(id=defect_type.id, code=defect_type.code, name=defect_type.name)
                if defect_type
                else None,
                assignments=[
                    BookingAssignmentDetail(
                        id=a.id,
                        section_id=a.section_id,
                        section_code=sections[a.section_id].code,
                        assignment_source=a.assignment_source,
                        status=a.status,
                        assigned_at=a.assigned_at,
                        started_at=a.started_at,
                        started_by_name=user_names.get(a.started_by) if a.started_by else None,
                        attended_at=a.attended_at,
                        attended_by_name=user_names.get(a.attended_by) if a.attended_by else None,
                        attendance_remarks=a.attendance_remarks,
                    )
                    for a in assignments_by_booking.get(booking.id, [])
                ],
            )
        )
    return results


def complete_test_before(
    db: Session, bldcms_client: BLDCMSClient | None, visit_id: int, current_user: User, occurred_at: datetime | None = None
) -> StageOut:
    """Phase 5B.3: completion is now evidence-driven, not an unrestricted Admin action - this is
    a thin wrapper around the single authoritative reconciliation gate
    (checksheet_stage_reconciliation_service.reconcile_visit_checksheet_stages), reused rather
    than duplicated so there is exactly one completion rule in the whole app. If the evidence
    gate doesn't complete this specific stage, the reconciliation's own machine-readable reason
    is surfaced as a structured 409 - never a silent bypass."""
    from app.services.checksheet_stage_reconciliation_service import (
        ReconciliationActor,
        reconcile_visit_checksheet_stages,
    )

    actor = ReconciliationActor(actor_type="USER", actor_user_id=current_user.id)
    result = reconcile_visit_checksheet_stages(db, bldcms_client, visit_id, actor, target_stage=TEST_BEFORE, completed_at=occurred_at)
    guard_visit_write(db, visit_id)  # (reconcile re-takes it: re-entrant)
    stage_result = next(s for s in result.stages if s.workflow_stage_type == TEST_BEFORE)

    if stage_result.reason not in ("COMPLETED", "NO_BLOCKING_REQUIREMENTS", "ALREADY_COMPLETED"):
        raise error(
            status.HTTP_409_CONFLICT,
            "STAGE_NOT_READY_FOR_COMPLETION",
            f"TEST_BEFORE cannot be completed: {stage_result.reason}.",
            stage=TEST_BEFORE,
            reason=stage_result.reason,
            checksheets_ready=stage_result.checksheets_ready,
            bookings_ready=stage_result.bookings_ready,
        )

    stage = get_stage_or_404(db, visit_id, TEST_BEFORE)
    return _stage_out(stage)


# ===================================================================================================
# PPIO Phase 2D - EXCEPTIONAL Test Before skip for a Major -> Minor conversion after maintenance began.
#
# NOT ENGINEERING-AUTHORISED. Disabled unless PPIO_TB_CONVERSION_SKIP_ENABLED=1 (independent of the
# revision flag); disabled means the visit stays blocked exactly as Phase 2C left it (fail closed).
# It never completes Test Before, never creates/back-dates a reading, and leaves Test After and every
# other requirement mandatory. Enable only after written engineering approval (see release docs).
# ===================================================================================================

ACTION_CONVERSION_SKIP = "TEST_BEFORE_CONVERSION_SKIP"


def conversion_skip_enabled() -> bool:
    import os
    return os.environ.get("PPIO_TB_CONVERSION_SKIP_ENABLED", "").strip() == "1"


def conversion_skip_eligibility(db: Session, visit: ShedVisit) -> dict:
    """Why the exception does / does not apply to this visit RIGHT NOW (read-only; reasons are codes)."""
    from app.db.models import ShedVisitChecksheetPackage, ShedVisitChecksheetRequirement, ShedVisitScheduleRevision

    reasons = []
    package = (db.query(ShedVisitChecksheetPackage)
               .filter(ShedVisitChecksheetPackage.shed_visit_id == visit.id, ShedVisitChecksheetPackage.superseded_at.is_(None))
               .one_or_none())
    revision = None
    if package is None or (package.version or 1) < 2:
        reasons.append("NOT_A_REVISED_SCOPE")
    else:
        revision = (db.query(ShedVisitScheduleRevision)
                    .filter(ShedVisitScheduleRevision.shed_visit_id == visit.id,
                            ShedVisitScheduleRevision.to_package_version == package.version,
                            ShedVisitScheduleRevision.from_package_version != package.version)
                    .order_by(ShedVisitScheduleRevision.revision.desc()).first())
        if revision is None or revision.source != "REVISION":
            reasons.append("NOT_A_REVISED_SCOPE")
        elif not (revision.from_schedule_family == "MAJOR" and revision.to_schedule_family == "MINOR"):
            reasons.append("NOT_A_MAJOR_TO_MINOR_CONVERSION")
        tb_rows = (db.query(ShedVisitChecksheetRequirement.carried_from_requirement_id)
                   .filter(ShedVisitChecksheetRequirement.package_id == package.id,
                           ShedVisitChecksheetRequirement.workflow_stage_type == TEST_BEFORE).all())
        if not tb_rows:
            reasons.append("NO_TEST_BEFORE_IN_SCOPE")
        elif any(r[0] is not None for r in tb_rows):
            reasons.append("TEST_BEFORE_CARRIED_INTO_SCOPE")      # it exists in scope: complete it, never skip
    started = visit.schedule_started_at
    if started is None:
        reasons.append("MAINTENANCE_NOT_STARTED")                 # the ordinary SHIFT skip applies instead
    elif revision is not None:
        rec = revision.recorded_at or revision.created_at
        if rec is not None and (started if started.tzinfo else started.replace(tzinfo=timezone.utc)) >= \
                (rec if rec.tzinfo else rec.replace(tzinfo=timezone.utc)):
            reasons.append("MAINTENANCE_NOT_STARTED_BEFORE_CONVERSION")
    if visit.status != "IN_SHED":
        reasons.append("VISIT_NOT_IN_SHED")
    return {"eligible": not reasons, "reasons": reasons, "enabled": conversion_skip_enabled(),
            "revision": revision.revision if revision is not None else None}


def skip_test_before_for_conversion(
    db: Session, visit_id: int, actor: User, *, reason: str | None, engineering_authorization_reference: str | None,
    bldcms_client: BLDCMSClient | None = None, request_id: str | None = None,
) -> StageOut:
    from app.core.authz import can_skip_test_before_for_conversion

    if not conversion_skip_enabled():
        raise error(status.HTTP_409_CONFLICT, "TEST_BEFORE_CONVERSION_SKIP_NOT_AUTHORIZED",
                    "The exceptional Test Before skip for a Major-to-Minor conversion is not authorised by engineering. "
                    "This visit stays blocked until a policy decision is made.")
    if not can_skip_test_before_for_conversion(actor):
        raise error(status.HTTP_403_FORBIDDEN, "TEST_BEFORE_CONVERSION_SKIP_NOT_PERMITTED",
                    "Only an active SHIFT section Supervisor may record this exception.")
    reason = (reason or "").strip()
    reference = (engineering_authorization_reference or "").strip()
    if len(reason) < 20:
        raise error(422, "SKIP_REMARK_REQUIRED", "A reason of at least 20 characters is required.")
    if len(reference) < 3:
        raise error(422, "ENGINEERING_AUTHORIZATION_REQUIRED", "The engineering authorisation reference is required.")
    get_visit_or_404(db, visit_id)
    guard_visit_write(db, visit_id)                          # shared scope lock FIRST (one lock order)
    try:
        visit = db.query(ShedVisit).filter(ShedVisit.id == visit_id).with_for_update().one()
        require_minor(visit)
        stage = get_stage_or_404(db, visit_id, TEST_BEFORE, for_update=True)
        if stage.status in ("SKIPPED", "COMPLETED"):
            raise error(status.HTTP_409_CONFLICT, "STAGE_ALREADY_FINAL", f"Test Before is already {stage.status}.")
        state = conversion_skip_eligibility(db, visit)
        if not state["eligible"]:
            raise error(status.HTTP_409_CONFLICT, "TEST_BEFORE_CONVERSION_SKIP_NOT_ELIGIBLE",
                        "This visit does not qualify for the conversion exception.", reasons=state["reasons"])
        if bldcms_client is not None:
            _refuse_if_test_before_work_is_complete(db, bldcms_client, visit_id, actor)
        now = datetime.now(timezone.utc)                     # server time; never back-dated
        previous_status = stage.status
        stage.status, stage.skipped_at, stage.skipped_by, stage.skip_reason, stage.updated_at = \
            "SKIPPED", now, actor.id, reason, now
        db.add(ShedVisitEvent(
            shed_visit_id=visit.id, event_type="TEST_BEFORE_SKIPPED", event_time=now, source="DASHBOARD", remarks=reason,
            event_data={"action": ACTION_CONVERSION_SKIP, "stage": TEST_BEFORE, "previous_stage_status": previous_status,
                        "new_stage_status": "SKIPPED", "engineering_authorization_reference": reference,
                        "conversion_revision": state["revision"], "schedule_started_at": visit.schedule_started_at.isoformat(),
                        "schedule_family": visit.schedule_family, "schedule_variant": visit.schedule_variant,
                        "loco_number": visit.loco_number, "actor_user_id": actor.id, "actor_role": canonical_role(actor),
                        "actor_section_code": getattr(getattr(actor, "section", None), "code", None),
                        "request_id": request_id},
            created_by=actor.id, created_at=now))
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(stage)
    return _stage_out(stage)
