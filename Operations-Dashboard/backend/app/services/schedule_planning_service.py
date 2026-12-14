"""PPIO centralized maintenance planning - Phase 1: INITIAL schedule assignment.

THE MODEL
  Shed In records a locomotive's physical arrival only and leaves the visit UNPLANNED
  (schedule_family/schedule_variant NULL - derived, nothing extra stored). PPIO then assigns the
  schedule here. Assignment is the moment a visit acquires checksheet scope: in ONE transaction it
  writes the schedule, creates the workflow stages (Minor: Test Before / Schedule Inspection / Test
  After; Major: none, as always), generates the frozen work package from BL-DCMS's current
  configuration, and records an audit event. Any failure - BL-DCMS unreachable, nothing configured
  for that schedule and technology, an inactive locomotive - rolls ALL of it back and the visit stays
  unplanned. There is no half-planned visit, and no planned visit without a package (the state in
  which BL-DCMS falls back to live applicability) can be produced by this path.

EFFECTIVE START (decision D4)
  PPIO states when the scheduled maintenance is effective from. It may be retrospective - a
  schedule assigned at 10:00 may be effective from 08:00 - but never before the locomotive arrived
  and never in the future. It is a PLANNING fact, separate from SHIFT's Start Schedule (which keeps
  its own Test Before gate, untouched). The actual audit time is always the server's clock and is
  recorded separately (`recorded_at` / created_at): a retrospective effective start never
  back-dates the record of who planned what, when.

STORAGE (no migration in Phase 1)
  The assignment is a shed_visit_events row of the already-permitted type SCHEDULE_CHANGED with
  event_data.action = "SCHEDULE_ASSIGNED": event_time = effective start, created_at = server time,
  created_by = actor, plus actor role/section, the from/to schedule and what was generated. That
  table is already the visit's immutable audit trail and already feeds Visit History. Phase 2 will
  add a revisions table and version columns; it can backfill revision 1 from these rows.

CONCURRENCY
  The visit row is locked (SELECT ... FOR UPDATE) and re-checked under the lock, so of two
  concurrent assignments exactly one wins and the other gets 409 SCHEDULE_ALREADY_ASSIGNED. The
  unique indexes on the package (one per visit) and the stages (visit, type) are the backstop: a
  racing insert that somehow passed the check is refused by the database and mapped to the same 409.

NOT IN PHASE 1
  Changing a schedule once assigned (revision) is Phase 2. A planned visit is refused here with
  409 SCHEDULE_ALREADY_ASSIGNED and an explicit "revision support is Phase 2" message.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.roles import canonical_role
from app.db.models import (
    Booking,
    Locomotive,
    ShedVisit,
    ShedVisitChecksheetPackage,
    ShedVisitEvent,
    ShedVisitScheduleRevision,
    ShedVisitStage,
    User,
)
from app.domain.schedule import (
    AWAITING_PPIO_MESSAGE,
    SCHEDULE_MATRIX,
    is_unplanned,
    validate_schedule_pair,
)
from app.services.workflow_common import error, get_visit_or_404

ACTION_ASSIGNED = "SCHEDULE_ASSIGNED"
EVENT_SCHEDULE_CHANGED = "SCHEDULE_CHANGED"
OPEN_VISIT_STATUSES = ("IN_SHED", "READY")

#: Clock-skew allowance for "not in the future": the operator's minute-precision entry of "now"
#: against the server clock.
FUTURE_TOLERANCE = timedelta(minutes=2)

PHASE_2_MESSAGE = (
    "This visit's schedule has already been assigned. Changing an assigned schedule (schedule "
    "revision) is not available yet - it is part of Phase 2 of PPIO planning."
)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def schedule_options() -> list[dict]:
    """The schedules PPIO may assign - the one schedule matrix (app/domain/schedule.py)."""
    order = {"MINOR": ("IA", "IA0", "IB", "IC", "IC0"), "MAJOR": ("IOH", "TOH")}
    return [
        {"schedule_family": family, "schedule_variants": [v for v in order.get(family, ()) if v in variants]
         + sorted(v for v in variants if v not in order.get(family, ()))}
        for family, variants in SCHEDULE_MATRIX.items()
    ]


# ------------------------------------------------------------------------------- reads --


def _assignment_events(db: Session, visit_ids: list[int]) -> dict[int, ShedVisitEvent]:
    """The latest SCHEDULE_ASSIGNED event per visit."""
    if not visit_ids:
        return {}
    rows = (
        db.query(ShedVisitEvent)
        .filter(ShedVisitEvent.shed_visit_id.in_(visit_ids), ShedVisitEvent.event_type == EVENT_SCHEDULE_CHANGED)
        .order_by(ShedVisitEvent.created_at.asc(), ShedVisitEvent.id.asc())
        .all()
    )
    latest: dict[int, ShedVisitEvent] = {}
    for row in rows:
        if (row.event_data or {}).get("action") == ACTION_ASSIGNED:
            latest[row.shed_visit_id] = row
    return latest


def _names(db: Session, user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    return {u.id: u.name for u in db.query(User).filter(User.id.in_(user_ids)).all()}


def _planning_row(visit: ShedVisit, loco: Locomotive | None, event: ShedVisitEvent | None,
                  names: dict[int, str], package_counts: dict[int, int], stage_counts: dict[int, int],
                  package_versions: dict[int, int] | None = None) -> dict:
    unplanned = is_unplanned(visit)
    data = (event.event_data or {}) if event is not None else {}
    return {
        "id": visit.id,
        "loco_number": visit.loco_number,
        "loco_model": getattr(loco, "loco_model", None),
        "technology": getattr(loco, "technology", None),
        "status": visit.status,
        "arrival_at": visit.arrival_at,
        "arrival_condition": visit.arrival_condition,
        "schedule_family": visit.schedule_family,
        "schedule_variant": visit.schedule_variant,
        "planning_status": "UNPLANNED" if unplanned else "PLANNED",
        "message": AWAITING_PPIO_MESSAGE if unplanned else None,
        # How the visit got its schedule: PPIO planning (an assignment event) or, for every visit
        # shed in before Phase 1, the schedule chosen at Shed In.
        "planned_via": None if unplanned else ("PPIO_PLANNING" if event is not None else "SHED_IN_LEGACY"),
        "effective_from": event.event_time if event is not None else None,
        "assigned_at": event.created_at if event is not None else None,
        "assigned_by": names.get(event.created_by) if event is not None and event.created_by else None,
        "assigned_by_role": data.get("actor_role"),
        "assigned_by_section": data.get("actor_section_code"),
        "schedule_started_at": visit.schedule_started_at,
        "requirement_count": package_counts.get(visit.id, 0),
        "work_package_generated": visit.id in package_counts,
        "stage_count": stage_counts.get(visit.id, 0),
        "can_assign": unplanned and visit.status == "IN_SHED",
        # PPIO Phase 2 (migration 094): the CURRENT planning state. schedule_effective_from is the revised
        # effective start once a revision corrected it (the assignment event keeps the original).
        "schedule_revision": getattr(visit, "schedule_revision", None),
        "current_effective_from": getattr(visit, "schedule_effective_from", None) or (event.event_time if event is not None else None),
        "package_version": (package_versions or {}).get(visit.id),
        "scope_revised": ((package_versions or {}).get(visit.id) or 1) >= 2,
        # Revision availability for THIS visit (open + planned + package); the user capability and the
        # feature flag are separate (capabilities.can_revise_schedule) and the endpoints re-check all.
        "can_revise": (not unplanned) and visit.status in ("IN_SHED", "READY") and visit.id in package_counts,
    }


def list_planning_visits(db: Session, state: str = "all") -> list[dict]:
    """Every OPEN visit (IN_SHED/READY) for the Schedule Planning page, unplanned first, then
    newest arrival first. state = unplanned | planned | all."""
    visits = (
        db.query(ShedVisit)
        .filter(ShedVisit.status.in_(OPEN_VISIT_STATUSES))
        .order_by(ShedVisit.arrival_at.desc(), ShedVisit.id.desc())
        .all()
    )
    if state == "unplanned":
        visits = [v for v in visits if is_unplanned(v)]
    elif state == "planned":
        visits = [v for v in visits if not is_unplanned(v)]
    ids = [v.id for v in visits]
    events = _assignment_events(db, ids)
    names = _names(db, {e.created_by for e in events.values() if e.created_by})
    locos = {
        l.loco_number: l
        for l in db.query(Locomotive).filter(Locomotive.loco_number.in_({v.loco_number for v in visits} or {""})).all()
    }
    package_counts: dict[int, int] = {}
    package_versions: dict[int, int] = {}
    if ids:
        for package in db.query(ShedVisitChecksheetPackage).filter(
                ShedVisitChecksheetPackage.shed_visit_id.in_(ids), ShedVisitChecksheetPackage.superseded_at.is_(None)).all():
            package_counts[package.shed_visit_id] = len(package.requirements)
            package_versions[package.shed_visit_id] = package.version
    stage_counts: dict[int, int] = {}
    if ids:
        for stage in db.query(ShedVisitStage).filter(ShedVisitStage.retired_at.is_(None), ShedVisitStage.shed_visit_id.in_(ids)).all():
            stage_counts[stage.shed_visit_id] = stage_counts.get(stage.shed_visit_id, 0) + 1
    rows = [_planning_row(v, locos.get(v.loco_number), events.get(v.id), names, package_counts, stage_counts, package_versions)
            for v in visits]
    rows.sort(key=lambda r: 0 if r["planning_status"] == "UNPLANNED" else 1)  # stable: keeps arrival order
    return rows


def get_planning_visit(db: Session, visit_id: int) -> dict:
    visit = get_visit_or_404(db, visit_id)
    event = _assignment_events(db, [visit.id]).get(visit.id)
    names = _names(db, {event.created_by} if event is not None and event.created_by else set())
    loco = db.query(Locomotive).filter(Locomotive.loco_number == visit.loco_number).one_or_none()
    package = db.query(ShedVisitChecksheetPackage).filter(
        ShedVisitChecksheetPackage.shed_visit_id == visit.id, ShedVisitChecksheetPackage.superseded_at.is_(None)).one_or_none()
    stages = db.query(ShedVisitStage).filter(ShedVisitStage.retired_at.is_(None), ShedVisitStage.shed_visit_id == visit.id).count()
    row = _planning_row(visit, loco, event, names, {visit.id: len(package.requirements)} if package else {}, {visit.id: stages},
                        {visit.id: package.version} if package else {})
    row["history"] = planning_history(db, visit_id)
    return row


def planning_history(db: Session, visit_id: int) -> list[dict]:
    """The visit's planning trail, oldest first: Shed In (with the schedule it carried, for a
    legacy visit) and every schedule event. Immutable rows; nothing here is editable."""
    get_visit_or_404(db, visit_id)
    events = (
        db.query(ShedVisitEvent)
        .filter(ShedVisitEvent.shed_visit_id == visit_id,
                ShedVisitEvent.event_type.in_(("SHED_IN", EVENT_SCHEDULE_CHANGED)))
        .order_by(ShedVisitEvent.created_at.asc(), ShedVisitEvent.id.asc())
        .all()
    )
    names = _names(db, {e.created_by for e in events if e.created_by})
    out = []
    for e in events:
        data = e.event_data or {}
        if e.event_type == "SHED_IN":
            family, variant = data.get("schedule_family"), data.get("schedule_variant")
            out.append({
                "event_id": e.id, "action": "SHED_IN",
                "description": (f"Shed In with schedule {variant} (before PPIO planning)" if variant
                                else "Shed In without schedule - awaiting PPIO planning"),
                "schedule_family": family, "schedule_variant": variant,
                "effective_from": None, "event_time": e.event_time, "recorded_at": e.created_at,
                "actor": names.get(e.created_by), "actor_role": None, "actor_section": None, "remarks": None,
            })
        else:
            to = data.get("to") or {}
            out.append({
                "event_id": e.id, "action": data.get("action") or EVENT_SCHEDULE_CHANGED,
                "description": f"Schedule {to.get('schedule_variant') or '?'} assigned",
                "schedule_family": to.get("schedule_family"), "schedule_variant": to.get("schedule_variant"),
                "effective_from": e.event_time, "event_time": e.event_time, "recorded_at": e.created_at,
                "actor": names.get(e.created_by), "actor_role": data.get("actor_role"),
                "actor_section": data.get("actor_section_code"), "remarks": data.get("remarks"),
                "requirement_count": data.get("requirement_count"), "stages_created": data.get("stages_created"),
            })
    return out


# ------------------------------------------------------------------------------ write --


def _validate_effective_from(visit: ShedVisit, effective_from: datetime, now: datetime) -> datetime:
    effective = _aware(effective_from)
    if effective is None:
        raise error(422, "EFFECTIVE_FROM_REQUIRED", "An effective maintenance start date and time is required.")
    arrival = _aware(visit.arrival_at)
    if effective < arrival:
        raise error(
            422, "EFFECTIVE_FROM_BEFORE_ARRIVAL",
            "The effective maintenance start cannot be before the locomotive's Shed In time.",
            arrival_at=visit.arrival_at.isoformat(),
        )
    if effective > now + FUTURE_TOLERANCE:
        raise error(422, "EFFECTIVE_FROM_IN_FUTURE", "The effective maintenance start cannot be in the future.")
    return effective


def assign_initial_schedule(
    db: Session,
    loco_client,
    bldcms_client,
    visit_id: int,
    *,
    schedule_family: str,
    schedule_variant: str,
    effective_from: datetime,
    remarks: str | None,
    actor: User,
) -> dict:
    """Assign an UNPLANNED visit's schedule - see the module docstring. Returns the planning row."""
    try:
        validate_schedule_pair(schedule_family, schedule_variant)
    except ValueError as exc:
        raise error(422, "INVALID_SCHEDULE", str(exc))
    remarks = (remarks or "").strip() or None
    if remarks is not None and len(remarks) > 1000:
        raise error(422, "REMARKS_TOO_LONG", "Remarks are limited to 1000 characters.")

    get_visit_or_404(db, visit_id)
    from app.services.checksheet_work_package_service import (
        generate_major_work_package,
        generate_work_package,
        requirement_count,
    )
    from app.services.shed_visit_service import MINOR_STAGE_SEQUENCE

    now = datetime.now(timezone.utc)
    try:
        # Migration 094: the visit's cross-service scope lock, EXCLUSIVE - planning waits for every
        # in-flight scope-dependent write on this visit and blocks new ones until this commits. The
        # BL-DCMS calls made below only resolve applicability (read-only, never take the lock).
        from app.services.visit_scope_lock import lock_for_replan

        lock_for_replan(db, visit_id)
        # populate_existing: re-read the row UNDER the lock - never decide on the pre-lock snapshot
        # the 404 check above loaded into the identity map.
        visit = (db.query(ShedVisit).filter(ShedVisit.id == visit_id)
                 .populate_existing().with_for_update().one())

        if visit.status == "CLOSED":
            raise error(409, "VISIT_CLOSED", "This shed visit has already been Shed Out.")
        if visit.status != "IN_SHED":
            raise error(409, "VISIT_NOT_IN_SHED", "Only a locomotive that is in shed can be planned.")
        if not is_unplanned(visit):
            raise error(409, "SCHEDULE_ALREADY_ASSIGNED", PHASE_2_MESSAGE,
                        schedule_family=visit.schedule_family, schedule_variant=visit.schedule_variant)
        # Data drift guard: an unplanned visit must have no schedule-specific records yet.
        existing_stages = db.query(ShedVisitStage).filter(ShedVisitStage.shed_visit_id == visit.id).count()
        existing_package = db.query(ShedVisitChecksheetPackage).filter(
            ShedVisitChecksheetPackage.shed_visit_id == visit.id).count()
        if existing_stages or existing_package:
            raise error(409, "PLANNING_STATE_INCONSISTENT",
                        "This unplanned visit already has workflow stages or a work package; refusing to plan "
                        "it automatically. Contact the Admin.")

        effective = _validate_effective_from(visit, effective_from, now)

        visit.schedule_family = schedule_family
        visit.schedule_variant = schedule_variant
        # Migration 094: revision 1, and the planning facts of the current revision.
        visit.schedule_revision = 1
        visit.schedule_effective_from = effective
        visit.schedule_assigned_at = now
        if getattr(visit, "workflow_version", 1) == 2 and visit.schedule_started_at is None:
            # Workflow v2: the assignment IS the Schedule Start - same transaction, same instant, never moved later
            # (a retry finds SCHEDULE_ALREADY_ASSIGNED above; a revision never touches schedule_started_at).
            visit.schedule_started_at = now
        visit.updated_by = actor.id
        visit.updated_at = now
        db.flush()

        stages_created = 0
        linked_booking_ids: list[int] = []
        if schedule_family == "MINOR":
            for order, stage_type in enumerate(MINOR_STAGE_SEQUENCE, start=1):
                db.add(ShedVisitStage(shed_visit_id=visit.id, stage_type=stage_type, stage_order=order,
                                      status="PENDING", created_at=now, updated_at=now))
                stages_created += 1
            db.flush()
            linked_booking_ids = _link_pre_planning_stage_bookings(db, visit.id)
            generate_work_package(db, loco_client, bldcms_client, visit.id, actor, commit=False)
            count = requirement_count(db, visit.id)
        else:
            count = generate_major_work_package(db, loco_client, bldcms_client, visit.id, actor, commit=False)

        section = getattr(actor, "section", None)
        package = db.query(ShedVisitChecksheetPackage).filter(
            ShedVisitChecksheetPackage.shed_visit_id == visit.id, ShedVisitChecksheetPackage.superseded_at.is_(None)).one()
        # Migration 096: Test Before / Test After recorded before planning stay exactly as recorded (no schedule
        # is written onto them). For MINOR they are this visit's evidence for the same TB/TA requirements; for
        # MAJOR they stay history - Major has no TB/TA requirement.
        from app.db import shared_tables as bl
        h = bl.checksheet_header
        from sqlalchemy import inspect as _inspect
        pre_planning = db.execute(select(h.c.id, h.c.workflow_stage_type, h.c.status).where(
            h.c.shed_visit_id == visit.id, h.c.schedule_family.is_(None),
            h.c.workflow_stage_type.in_(("TEST_BEFORE", "TEST_AFTER")))).all() \
            if _inspect(db.connection()).has_table("checksheet_header") else []
        event = ShedVisitEvent(
            shed_visit_id=visit.id,
            event_type=EVENT_SCHEDULE_CHANGED,
            event_time=effective,
            source="DASHBOARD",
            remarks=remarks,
            event_data={
                "action": ACTION_ASSIGNED,
                "from": {"schedule_family": None, "schedule_variant": None},
                "to": {"schedule_family": schedule_family, "schedule_variant": schedule_variant},
                "effective_from": effective.isoformat(),
                # The server's own clock: a retrospective effective start never back-dates this.
                "recorded_at": now.isoformat(),
                "actor_role": canonical_role(actor),
                "actor_section_code": getattr(section, "code", None),
                "requirement_count": count,
                "stages_created": stages_created,
                "pre_planning_bookings_linked": linked_booking_ids or None,
                "pre_planning_stage_evidence": {
                    "checksheet_ids": [r.id for r in pre_planning],
                    "associated": schedule_family == "MINOR",
                } if pre_planning else None,
                "remarks": remarks,
            },
            created_by=actor.id,
            created_at=now,
        )
        db.add(event)
        db.flush()
        # Migration 094: the immutable revision history - revision 1, INITIAL_ASSIGNMENT.
        db.add(ShedVisitScheduleRevision(
            shed_visit_id=visit.id, revision=1, source="INITIAL_ASSIGNMENT",
            to_schedule_family=schedule_family, to_schedule_variant=schedule_variant,
            effective_from=effective, recorded_at=now, actor_user_id=actor.id,
            actor_role=canonical_role(actor), actor_section_code=getattr(section, "code", None),
            reason=remarks, to_package_version=package.version, source_event_id=event.id, created_at=now,
        ))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise error(409, "SCHEDULE_ALREADY_ASSIGNED",
                    "This visit was planned by someone else at the same moment. Refresh to see its schedule.")
    except Exception:
        db.rollback()
        raise
    return get_planning_visit(db, visit_id)


def reconcile_after_assignment(db: Session, bldcms_client, visit_id: int) -> None:
    """Best-effort, AFTER the assignment committed: let the new Minor stages reflect Test Before / Test After
    recorded before planning (a completed Test Before completes its stage at this moment - nothing back-dated).
    Never fails the assignment; BL-DCMS's next submission reconciles anyway."""
    from app.services.checksheet_stage_reconciliation_service import ReconciliationActor, reconcile_visit_checksheet_stages

    try:
        reconcile_visit_checksheet_stages(db, bldcms_client, visit_id, ReconciliationActor(actor_type="SYSTEM", actor_user_id=None))
    except Exception:  # noqa: BLE001
        db.rollback()


def _link_pre_planning_stage_bookings(db: Session, visit_id: int) -> list[int]:
    """Test Before / Test After bookings raised before planning (096) were stored unlinked (stage_id NULL).
    Link them to the stages planning has just created, so the stage's own booking lists include them.
    Only this visit's unlinked TB/TA bookings are touched; ids, sources and visits never change."""
    stages = {st.stage_type: st.id for st in db.query(ShedVisitStage).filter(
        ShedVisitStage.shed_visit_id == visit_id, ShedVisitStage.retired_at.is_(None),
        ShedVisitStage.stage_type.in_(("TEST_BEFORE", "TEST_AFTER"))).all()}
    rows = db.query(Booking).filter(Booking.shed_visit_id == visit_id, Booking.stage_id.is_(None),
                                    Booking.booking_source.in_(tuple(stages))).order_by(Booking.id).all() if stages else []
    for b in rows:
        b.stage_id = stages[b.booking_source]
    db.flush()
    return [b.id for b in rows]
