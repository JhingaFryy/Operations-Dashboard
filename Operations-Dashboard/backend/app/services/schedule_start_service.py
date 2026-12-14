"""Starting a MINOR visit's Schedule Inspection - the ONE rule both pages use.

WHY THIS EXISTS. A MINOR visit records "the inspection has started" in two places:

  * shed_visits.schedule_started_at - the operational phase (Spare IA -> IA In Progress) that
    Shed Movement shows and Start Schedule wrote (schedule_lifecycle_service.start_schedule);
  * the SCHEDULE_INSPECTION shed_visit_stages row - the workflow stage the Workflow page shows and
    Start Schedule Inspection wrote (schedule_inspection_service.start_schedule_inspection).

Each action wrote only its own record, so the two pages disagreed (a loco "Spare IA" on one page and
"Schedule Inspection In Progress" on the other), and Shed Movement offered Start Schedule from the
phase alone even while Test Before was incomplete - the server then refused it.

NOW: every way of starting the inspection starts BOTH records together, in one transaction, and
what each page offers comes from this module:

  * Test Before satisfied (COMPLETED, Admin-SKIPPED, or legacy-waived) and the inspection not fully
    started                                -> START_SCHEDULE_INSPECTION
  * Test Before not satisfied, but its completion evidence is ready (every required Test Before
    checksheet submitted - the authoritative reconciliation gate, run as a dry run)
                                           -> COMPLETE_TEST_BEFORE_AND_START_SCHEDULE_INSPECTION
  * otherwise                              -> no action; the blockers say what is missing.

Test Before findings (bookings) never block leaving Test Before - that is the existing
reconciliation rule (they stay open for their sections and are enforced at Shed Out). No digital
signature is required for Test Before. Nothing here changes either rule; it reuses the gate.

TIMESTAMPS. The operator enters one instant (defaulted to now, editable). A combined action records
it as Test Before's completion AND the inspection start - the same instant the two separate actions
would have recorded, validated by the same rules (never before arrival, Test Before's start, or the
previous stage; never in the future). Nothing already recorded is rewritten: an existing Test Before
completion, phase start or stage start stays exactly as it is.

AUDIT. One SCHEDULE_STARTED event when the phase starts (the existing event, now carrying what else
the action did); stage audit stays on the stage rows (completed_by / started_by), as before.

CONCURRENCY. The visit row is locked FOR UPDATE for the whole transition - the same serialization
point reconciliation and Shed Out use. A second identical request waits, then finds the inspection
started and returns ALREADY_STARTED without writing anything. Any failure rolls back everything.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from fastapi import status
from sqlalchemy.orm import Session

from app.clients.bldcms import BLDCMSClient
from app.db.models import ShedVisit, ShedVisitStage, User
from app.services.shed_visit_phase import PHASE_ACTIONS, derive_phase
from app.services.workflow_common import (
    STAGE_SATISFIED_STATUSES,
    PARALLEL_WITH_INSPECTION,
    assert_no_later_stage_started,
    assert_visit_view_access,
    error,
    get_stage_or_404,
    get_visit_or_404,
    require_minor,
    test_before_legacy_waived,
)
from app.services.visit_scope_lock import guard_visit_write  # PPIO Phase 2B: scope lock first

TEST_BEFORE = "TEST_BEFORE"
SCHEDULE_INSPECTION = "SCHEDULE_INSPECTION"

ACTION_START = "START_SCHEDULE_INSPECTION"
ACTION_COMPLETE_AND_START = "COMPLETE_TEST_BEFORE_AND_START_SCHEDULE_INSPECTION"
ACTION_LABELS = {
    ACTION_START: "Start Schedule Inspection",
    ACTION_COMPLETE_AND_START: "Complete Test Before & Start Schedule Inspection",
}

STATE_NOT_APPLICABLE = "NOT_APPLICABLE"      # MAJOR, or a closed visit
STATE_STARTED = "STARTED"                    # phase and stage both started
STATE_READY = "READY_TO_START"               # Test Before satisfied
STATE_READY_COMPLETE = "READY_TO_COMPLETE_TEST_BEFORE_AND_START"
STATE_BLOCKED = "BLOCKED"                    # evidence checked: something is missing
STATE_TEST_BEFORE_INCOMPLETE = "TEST_BEFORE_INCOMPLETE"  # list view: evidence not checked

# A visit from before this rule with only HALF of the start recorded. The missing half takes the
# instant already recorded for the other half - the same real-world start, so never a second time.
FILLS_SCHEDULE_START = "SCHEDULE_START"                # stage started, phase (schedule_started_at) missing
FILLS_INSPECTION_STAGE = "SCHEDULE_INSPECTION_STAGE"   # phase started, stage still PENDING
FILL_LABEL = "Record Missing Inspection Start"

OUTCOME_STARTED = "STARTED"
OUTCOME_ALREADY_STARTED = "ALREADY_STARTED"

# Reconciliation reasons meaning "Test Before would complete now" (see reconciliation service).
_TEST_BEFORE_READY_REASONS = ("COMPLETED", "NO_BLOCKING_REQUIREMENTS")

_BLOCKER_MESSAGES = {
    "REQUIRED_CHECKSHEETS_PENDING": "Not every required Test Before checksheet has been submitted.",
    "WORK_PACKAGE_MISSING": "No checksheet work package has been generated for this visit yet.",
    "NO_REQUIRED_CHECKSHEETS": "Test Before has no required checksheets configured for this visit.",
    "BLDCMS_UNAVAILABLE": "BL-DCMS could not be reached, so Test Before's checksheets could not be verified. Try again shortly.",
    "TEST_BEFORE_NOT_STARTED": "Test Before has no recorded start. Start Test Before on the workflow page first.",
    "TEST_BEFORE_MISSING": "This visit has no Test Before stage, so Schedule Inspection cannot start.",
}


@dataclass
class Blocker:
    code: str
    message: str


@dataclass
class ScheduleStartState:
    applicable: bool
    state: str
    action: str | None = None
    blockers: list[Blocker] = field(default_factory=list)
    missing_checksheets: list[str] = field(default_factory=list)
    evidence_checked: bool = False
    # Mismatched visit: which half is missing, and the recorded instant it will be filled with.
    fills: str | None = None
    existing_start_at: datetime | None = None

    @property
    def action_label(self) -> str | None:
        if not self.action:
            return None
        return FILL_LABEL if self.fills else ACTION_LABELS.get(self.action)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def _test_before_satisfied(visit: ShedVisit, test_before: ShedVisitStage | None) -> bool:
    return (test_before is not None and test_before.status in STAGE_SATISFIED_STATUSES) or bool(
        test_before_legacy_waived(visit, test_before)
    )


def _fill(visit: ShedVisit, inspection: ShedVisitStage | None) -> tuple[str | None, datetime | None]:
    """(which half is missing, the instant recorded for the half that exists) - or (None, None)
    for a visit where neither half is started yet. A started stage with no recorded start time has
    nothing to copy, so it is treated as an ordinary start (operator-entered time)."""
    if inspection is None:
        return None, None
    if visit.schedule_started_at is None and inspection.status != "PENDING" and inspection.started_at is not None:
        return FILLS_SCHEDULE_START, _aware(inspection.started_at)
    if visit.schedule_started_at is not None and inspection.status == "PENDING":
        return FILLS_INSPECTION_STAGE, _aware(visit.schedule_started_at)
    return None, None


def _inspection_started(visit: ShedVisit, inspection: ShedVisitStage | None) -> bool:
    """Fully started = the phase AND the stage. Either alone is a visit from before this rule (or a
    drift) and the action stays available to start the missing half - never to rewrite the other.
    A visit with no SCHEDULE_INSPECTION row at all (none in production; some test fixtures) has only
    the phase to start."""
    return visit.schedule_started_at is not None and (inspection is None or inspection.status != "PENDING")


def evaluate(visit: ShedVisit, stages_by_type: dict) -> ScheduleStartState:
    """The database-only half of the rule - what the Shed Movement list uses for every visit at
    once, without a BL-DCMS call per row. It never offers the combined action: whether Test Before's
    evidence is ready needs BL-DCMS, which get_readiness() asks."""
    if visit.schedule_family != "MINOR" or visit.status == "CLOSED":
        return ScheduleStartState(applicable=False, state=STATE_NOT_APPLICABLE)
    if getattr(visit, "workflow_version", 1) == 2:
        # Workflow v2: the schedule started at PPIO assignment - there is never a Start action to offer.
        return ScheduleStartState(applicable=False, state=STATE_NOT_APPLICABLE)
    test_before = stages_by_type.get(TEST_BEFORE)
    inspection = stages_by_type.get(SCHEDULE_INSPECTION)
    if _inspection_started(visit, inspection):
        return ScheduleStartState(applicable=True, state=STATE_STARTED)
    if test_before is None:
        return ScheduleStartState(
            applicable=True, state=STATE_BLOCKED,
            blockers=[Blocker("TEST_BEFORE_MISSING", _BLOCKER_MESSAGES["TEST_BEFORE_MISSING"])],
        )
    if _test_before_satisfied(visit, test_before):
        fills, existing = _fill(visit, inspection)
        return ScheduleStartState(applicable=True, state=STATE_READY, action=ACTION_START,
                                  fills=fills, existing_start_at=existing)
    word = "in progress" if test_before.status == "IN_PROGRESS" else "not started"
    return ScheduleStartState(
        applicable=True, state=STATE_TEST_BEFORE_INCOMPLETE,
        blockers=[Blocker(
            "TEST_BEFORE_NOT_COMPLETED",
            f"Test Before is {word}. Schedule Inspection can start once every required Test Before "
            "checksheet is submitted - see the workflow page for what is outstanding.",
        )],
    )


def _stages_by_type(db: Session, visit_id: int) -> dict:
    return {
        s.stage_type: s
        for s in db.query(ShedVisitStage).filter(ShedVisitStage.retired_at.is_(None), ShedVisitStage.shed_visit_id == visit_id).all()
    }


def _missing_test_before_checksheets(db: Session, client: BLDCMSClient | None, visit_id: int) -> list[str]:
    """Names of the required Test Before checksheets not yet satisfied - for the message only.
    Uses the progress service's own correlation; empty when it cannot be determined."""
    from app.services.checksheet_progress_service import _correlate_requirement, _fetch_checksheet_index
    from app.services.checksheet_work_package_service import _get_existing_package

    package = _get_existing_package(db, visit_id)
    if package is None or client is None:
        return []
    index = _fetch_checksheet_index(client, visit_id, db)
    if index is None:
        return []
    return [
        r.template_name_snapshot
        for r in package.requirements
        if r.workflow_stage_type == TEST_BEFORE and not _correlate_requirement(r, index).satisfied
    ]


def get_readiness(db: Session, client: BLDCMSClient | None, visit_id: int, current_user: User) -> ScheduleStartState:
    """The authoritative answer (with BL-DCMS evidence) both pages show before acting."""
    visit = get_visit_or_404(db, visit_id)
    assert_visit_view_access(db, visit_id, current_user)
    stages = _stages_by_type(db, visit_id)
    state = evaluate(visit, stages)
    if state.state != STATE_TEST_BEFORE_INCOMPLETE:
        return state

    from app.services.checksheet_stage_reconciliation_service import (
        ReconciliationActor,
        reconcile_visit_checksheet_stages,
    )

    result = reconcile_visit_checksheet_stages(
        db, client, visit_id, ReconciliationActor(actor_type="USER", actor_user_id=current_user.id),
        target_stage=TEST_BEFORE, dry_run=True,
    )
    reason = next(s.reason for s in result.stages if s.workflow_stage_type == TEST_BEFORE)
    if reason in _TEST_BEFORE_READY_REASONS:
        if stages[TEST_BEFORE].started_at is None:
            # The manual completion rule (stage_timing_service.validate_manual_time) needs a
            # recorded start; offering the action would only end in that refusal.
            return ScheduleStartState(
                applicable=True, state=STATE_BLOCKED, evidence_checked=True,
                blockers=[Blocker("TEST_BEFORE_NOT_STARTED", _BLOCKER_MESSAGES["TEST_BEFORE_NOT_STARTED"])],
            )
        return ScheduleStartState(
            applicable=True, state=STATE_READY_COMPLETE, action=ACTION_COMPLETE_AND_START, evidence_checked=True,
        )
    missing = _missing_test_before_checksheets(db, client, visit_id) if reason == "REQUIRED_CHECKSHEETS_PENDING" else []
    message = _BLOCKER_MESSAGES.get(reason, f"Test Before cannot be completed yet ({reason}).")
    if missing:
        message = f"{message} Outstanding: {', '.join(missing)}."
    return ScheduleStartState(
        applicable=True, state=STATE_BLOCKED, evidence_checked=True,
        blockers=[Blocker(reason, message)], missing_checksheets=missing,
    )


def start_inspection_records(
    db: Session, visit: ShedVisit, test_before: ShedVisitStage, inspection: ShedVisitStage | None,
    started_at: datetime, current_user: User | None, *, action: str, test_before_completed_now: bool,
) -> None:
    """Starts whichever half of the inspection is not started yet - the SCHEDULE_INSPECTION stage
    and/or the operational phase - at `started_at`. Caller holds the visit lock and commits.
    Test Before must already be satisfied. Never rewrites a half that is already started."""
    # The prerequisite, enforced here so every entry point (combined action, both legacy starts,
    # half-recorded fills) applies it identically.
    if not _test_before_satisfied(visit, test_before):
        raise error(
            status.HTTP_409_CONFLICT, "TEST_BEFORE_NOT_SATISFIED",
            "Schedule Inspection requires Test Before to be completed, or skipped by an Admin, first.",
            test_before_status=test_before.status if test_before is not None else "MISSING",
        )
    # A naive instant is UTC - the lifecycle path's long-standing reading (_aware), kept so no
    # existing caller changes meaning.
    started_at = started = _aware(started_at)
    # Half already recorded: the missing half is the SAME start, so it takes that recorded instant
    # and the operator's time is not used - never two different "inspection started" times.
    fills, existing = _fill(visit, inspection)
    if existing is not None:
        started_at = started = existing
    if started < _aware(visit.arrival_at):
        raise error(
            422, "SCHEDULE_START_BEFORE_ARRIVAL", "Schedule start cannot be before the locomotive arrived.",
            arrival_at=visit.arrival_at.isoformat(),
        )
    if started > datetime.now(timezone.utc) + timedelta(minutes=1):
        raise error(422, "STAGE_TIME_IN_FUTURE", "The date and time cannot be in the future.")
    satisfied_at = (
        _aware(test_before.skipped_at if test_before.status == "SKIPPED" else test_before.completed_at)
        if test_before is not None
        else None
    )
    if satisfied_at is not None and started < _minute(satisfied_at):
        raise error(
            422, "SCHEDULE_START_BEFORE_TEST_BEFORE",
            "The actual inspection cannot start before Test Before was completed or skipped.",
            test_before_status=test_before.status, test_before_satisfied_at=satisfied_at.isoformat(),
        )

    now = datetime.now(timezone.utc)
    stage_started_now = False
    if inspection is not None and inspection.status == "PENDING":
        assert_no_later_stage_started(db, visit.id, inspection.stage_order, SCHEDULE_INSPECTION,
                                      parallel_stages=PARALLEL_WITH_INSPECTION)
        from app.services.stage_timing_service import validate_manual_time

        inspection.started_at = validate_manual_time(db, visit, inspection, started_at)
        inspection.status = "IN_PROGRESS"
        inspection.started_by = current_user.id if current_user else None
        inspection.updated_at = now
        stage_started_now = True

    if visit.schedule_started_at is None:
        visit.schedule_started_at = started_at
        visit.updated_by = current_user.id if current_user else None
        visit.updated_at = now
        # Written by schedule_lifecycle_service's own event helper and constant, so every schedule
        # start - legacy or combined - produces the same SCHEDULE_STARTED record.
        from app.services import schedule_lifecycle_service

        schedule_lifecycle_service._record_event(
            db, visit, schedule_lifecycle_service.EVENT_SCHEDULE_STARTED, started_at, current_user,
            action=action,
            test_before_completed=test_before_completed_now,
            schedule_inspection_stage_started=stage_started_now,
            # Set when this only completes a half-recorded start: the time is the stage's own.
            filled_from=SCHEDULE_INSPECTION if fills == FILLS_SCHEDULE_START else None,
        )


def begin_schedule_inspection(
    db: Session, client: BLDCMSClient | None, visit_id: int, current_user: User, started_at: datetime,
) -> tuple[str, bool]:
    """The one action both pages call. Returns (outcome, test_before_completed_now).

    In one transaction: completes Test Before through the authoritative reconciliation gate when it
    is not satisfied yet (refusing - and changing nothing - if its evidence is not ready), then
    starts the inspection stage and phase. Idempotent: an already-started inspection returns
    ALREADY_STARTED and writes nothing."""
    visit = get_visit_or_404(db, visit_id)
    from app.services.workflow_v2 import is_v2
    if is_v2(visit):
        raise error(409, "SCHEDULE_START_AUTOMATIC",
                    "This visit uses the revised workflow: the schedule started automatically when PPIO assigned it.")
    guard_visit_write(db, visit_id)
    try:
        visit = db.query(ShedVisit).filter(ShedVisit.id == visit_id).with_for_update().one()
        if visit.status == "CLOSED":
            raise error(status.HTTP_409_CONFLICT, "VISIT_ALREADY_CLOSED", "This shed visit has already been Shed Out.")
        require_minor(visit)
        if visit.status not in ("IN_SHED", "READY"):
            raise error(status.HTTP_409_CONFLICT, "VISIT_NOT_OPEN", f"Shed visit is {visit.status}.")

        test_before = get_stage_or_404(db, visit_id, TEST_BEFORE, for_update=True)
        inspection = (
            db.query(ShedVisitStage)
            .filter(ShedVisitStage.retired_at.is_(None), ShedVisitStage.shed_visit_id == visit_id, ShedVisitStage.stage_type == SCHEDULE_INSPECTION)
            .with_for_update()
            .one_or_none()
        )
        if _inspection_started(visit, inspection):
            db.rollback()
            return OUTCOME_ALREADY_STARTED, False

        completed_now = False
        if not _test_before_satisfied(visit, test_before):
            from app.services.checksheet_stage_reconciliation_service import (
                ReconciliationActor,
                reconcile_visit_checksheet_stages,
            )

            result = reconcile_visit_checksheet_stages(
                db, client, visit_id, ReconciliationActor(actor_type="USER", actor_user_id=current_user.id),
                target_stage=TEST_BEFORE, completed_at=started_at, commit=False,
            )
            reason = next(s.reason for s in result.stages if s.workflow_stage_type == TEST_BEFORE)
            if reason not in _TEST_BEFORE_READY_REASONS:
                raise error(
                    status.HTTP_409_CONFLICT,
                    "TEST_BEFORE_NOT_READY",
                    _BLOCKER_MESSAGES.get(reason, f"Test Before cannot be completed yet ({reason})."),
                    reason=reason,
                )
            db.flush()
            completed_now = True

        start_inspection_records(
            db, visit, test_before, inspection, started_at, current_user,
            action=ACTION_COMPLETE_AND_START if completed_now else ACTION_START,
            test_before_completed_now=completed_now,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return OUTCOME_STARTED, completed_now


def phase_of(visit: ShedVisit) -> str:
    return derive_phase(
        schedule_started_at=visit.schedule_started_at,
        inspection_completed_at=visit.inspection_completed_at,
        ready_at=visit.ready_at,
        departed_at=visit.departed_at,
    )


def available_actions(visit: ShedVisit, phase: str, stages_by_type: dict) -> list[str]:
    """What Shed Movement offers. MAJOR: the phase's actions, unchanged. MINOR: START_SCHEDULE is
    offered only when this module says the inspection may start - never from the phase alone - and
    the precise action and its label travel in `schedule_start`.

    The action CODE stays START_SCHEDULE on purpose: a browser tab still running the previous
    frontend renders it as before and calls POST /start-schedule, which now starts the stage and
    the phase together - so a stale tab can never show a blank or crashing action after deploy."""
    from app.domain.schedule import is_unplanned

    if is_unplanned(visit):
        # Nothing schedule-specific is offered until PPIO assigns the schedule (Schedule Planning).
        return []
    actions = [a for a in PHASE_ACTIONS.get(phase, ()) if a != "START_SCHEDULE"]
    if getattr(visit, "workflow_version", 1) == 2:
        return actions          # workflow v2: the schedule started at PPIO assignment - no Start action, Minor or Major
    if visit.schedule_family != "MINOR":
        return list(PHASE_ACTIONS.get(phase, ()))
    if evaluate(visit, stages_by_type).action:
        actions.insert(0, "START_SCHEDULE")
    return actions


def stages_for_visits(db: Session, visit_ids: list[int]) -> dict[int, dict]:
    """{visit_id: {stage_type: stage}} in one query - for list views."""
    result: dict[int, dict] = {visit_id: {} for visit_id in visit_ids}
    if visit_ids:
        for stage in db.query(ShedVisitStage).filter(ShedVisitStage.retired_at.is_(None), ShedVisitStage.shed_visit_id.in_(visit_ids)).all():
            result[stage.shed_visit_id][stage.stage_type] = stage
    return result
