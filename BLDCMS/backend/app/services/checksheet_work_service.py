"""Service for GET /shed-visits/{shed_visit_id}/checksheet-work.

Core architectural principle (see the task brief this module was built for): the SERVER decides
what a technician is authorized and expected to fill for a shed visit; Android only renders the
result. This module is that decision, for both of BL-DCMS's ownership models:

  * PERFORMA-based (TEST_BEFORE/TEST_AFTER): equipment_id is NULL on the template, the owning
    section is SHIFT (app/models/checksheet_template.py's section-wide "common page" shape), and
    only SHIFT technicians may see/fill them.
  * EQUIPMENT-based (SCHEDULE_INSPECTION, i.e. "Minor Inspection"): each template belongs to a
    specific section via checksheet_templates.section_id (resolved through
    checksheet_template_applicability_service.resolve_applicable_templates, which already joins to
    the template for exactly this reason). Only that owning section's technicians may see/fill it.

SHARED VISIBILITY (see app/services/checksheet_visibility_service.py, which owns the rule): this
endpoint returns ACTIONABLE work only. A requirement whose checksheet is already SUBMITTED /
UNDER_REVIEW / APPROVED for this shed visit is not work for anyone any more, so it is not returned
as an Inspection item, and its TB/TA slot comes back unavailable with a reason. DRAFT and REJECTED
stay actionable - a rejected checksheet must come back to the floor, and it resumes the SAME row.
The integration endpoints (app/api/integration.py) are untouched and still report every row,
including the hidden ones, because readiness and Shed Out reconciliation depend on seeing them.

TEST_AFTER unlock rule (overrides the older "just check Test Before" client-side rule): available
only when BOTH (1) Test Before is operationally satisfied for this shed visit, AND (2) every
REQUIRED Minor Inspection checksheet for this shed visit - across every owning section, not just
the caller's own - is also operationally satisfied. "Operationally satisfied" = SUBMITTED /
UNDER_REVIEW / APPROVED (never DRAFT, REJECTED, or absent), matching the existing
ChecksheetStatus.OPERATIONALLY_SATISFIED rule already used elsewhere in this codebase's Android
counterpart (app/../MinorScheduleWorkflow.kt) - not a new vocabulary. This MUST be computed here,
not in Android: a SHIFT technician's own session deliberately cannot see Inspection applicability
rows (they belong to other sections), so Android has no way to correctly compute "all Inspection
checksheets submitted" from what it can see.

MINOR and MAJOR are both real, configured schedule families now (see
app/domain/schedule_matrix.py:SCHEDULE_MATRIX - MINOR/{IA,IB,IC} and MAJOR/{IOH,TOH}). A shed
visit outside that combined domain (or missing the technology this resolver needs) yields
`configured=False` with an honest message - never an empty-but-configured work queue, and never a
silent fall-back to some other selection rule. MAJOR itself is dispatched to an entirely separate
module (app/services/major_checksheet_work_service.py) rather than being folded into the MINOR
branch below - Major does not have, and must never be forced through, Minor's TEST_BEFORE/
SCHEDULE_INSPECTION/TEST_AFTER stage model or the (deliberately still MINOR-only)
checksheet_template_applicability table backing it.
"""

from sqlalchemy.orm import Session

from app.domain.schedule_matrix import is_valid_schedule_pair
from app.models.checksheet_header import ChecksheetHeader
from app.models.section import Section
from app.models.user import User
from app.schemas.checksheet_work import (
    CheckAvailability,
    ChecksheetWorkResponse,
    InspectionWorkItem,
)
from app.services import test_after_recheck_service, visit_schedule_scope
from app.services import checksheet_visibility_service, frozen_work_package, minor_inspection_service
from app.services.major_checksheet_work_service import resolve_major_checksheet_work
from app.services.shed_visit_service import list_active_shed_visits

# Mirrors the Android app's ChecksheetStatus.OPERATIONALLY_SATISFIED (MinorScheduleWorkflow.kt) -
# deliberately the only place this set is spelled out on the backend, so it can't drift from the
# TA-unlock and Inspection-completeness checks that both depend on it.
OPERATIONALLY_SATISFIED_STATUSES = {"SUBMITTED", "UNDER_REVIEW", "APPROVED"}

NOT_CONFIGURED_MESSAGE = "Checksheets for this schedule are not configured yet."
NO_SECTION_WORK_MESSAGE = (
    "No checksheets are assigned to your section for locomotives currently in shed."
)
TB_NOT_CONFIGURED_REASON = "Test Before checksheet is not configured for this locomotive's technology and schedule."
TA_NOT_CONFIGURED_REASON = "Test After checksheet is not configured for this locomotive's technology and schedule."
TA_LOCKED_REASON = "Available after Test Before is completed or officially skipped."
# Operations Dashboard migration 012.
TB_SKIPPED_REASON = "Test Before was skipped for this shed visit."
# Shown when the requirement has already been submitted for this visit by any technician.
ALREADY_SUBMITTED_REASON = "Already submitted for this shed visit."
TA_INSPECTION_NOT_COMPLETED_REASON = (
    "Available after the Minor Inspection is completed (Complete Schedule) on Operations Dashboard."
)
TA_INSPECTION_CONFIGURATION_INCOMPLETE_REASON = (
    "Test After stays locked: Schedule Inspection is not yet configured for every required section of "
    "this locomotive's technology, so the Inspection stage cannot be complete."
)


class ShedVisitNotFoundError(Exception):
    """Raised when `shed_visit_id` isn't one of Operations Dashboard's currently active visits."""


class TechnicianNotSectionedError(Exception):
    """Raised when the calling technician has no section assigned - there is no ownership model
    (PERFORMA or EQUIPMENT-based) this endpoint can authorize work under without one."""


def _latest_header(
    db: Session, shed_visit_id: int, workflow_stage_type: str, template_id: int
) -> ChecksheetHeader | None:
    return (
        db.query(ChecksheetHeader)
        .filter(
            ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
            ChecksheetHeader.workflow_stage_type == workflow_stage_type,
            ChecksheetHeader.template_id == template_id,
        )
        .order_by(ChecksheetHeader.created_at.desc())
        .first()
    )


def _is_satisfied(header: ChecksheetHeader | None) -> bool:
    return header is not None and header.status in OPERATIONALLY_SATISFIED_STATUSES


def _inspection_units(rows) -> dict[tuple, list]:
    units: dict[tuple, list] = {}
    for row in rows:
        equipment_id = row.template.minor_inspection_equipment_id if row.template is not None else None
        key = ("EQUIPMENT", equipment_id) if equipment_id is not None else ("TEMPLATE", row.template_id)
        units.setdefault(key, []).append(row)
    return units


def _inspection_unit_satisfied(db: Session, shed_visit_id: int, unit: tuple) -> bool:
    kind, ident = unit
    if kind == "EQUIPMENT":
        return _is_satisfied(minor_inspection_service.find_instance(db, shed_visit_id, ident))
    return _is_satisfied(_latest_header(db, shed_visit_id, "SCHEDULE_INSPECTION", ident))


def compute_test_after_availability(
    db: Session,
    shed_visit_id: int,
    technology: str,
    schedule_variant: str,
    test_before_skipped: bool = False,
    inspection_completed: bool | None = None,
    package: "frozen_work_package.FrozenPackage | None" = None,
    loco_model: str | None = None,
    test_before_status: str | None = None,
) -> tuple[bool, str | None, list]:
    """Returns (available, locked_reason, ta_rows). `ta_rows` is the resolved TEST_AFTER
    applicability (usually 0 or 1 row) so the caller doesn't have to resolve it twice.

    Operations Dashboard migration 012, both taken from the active visit Dashboard reports:
      * test_before_skipped - an Admin skipped Test Before, or Dashboard grandfathered a schedule
        started under the previous workflow; either counts as satisfied for Test After (never as a
        submitted Test Before). Test After itself has no skip.
      * inspection_completed - no longer gates ACCESS (migration 091, parallel Test After); it decides
        whether readings are provisional; final submission is gated by test_after_recheck_service on
        Operations Dashboard's maintenance state (gate B3), at save, recheck, submit and signing.

    A visit with a frozen work package is gated on that package, not on live configuration (see
    app/services/frozen_work_package.py): its own Test Before / Test After / Inspection requirements
    and the Inspection-configuration flag recorded on it. `package` is fetched when not supplied."""
    if schedule_variant is None:
        # PPIO: an UNPLANNED visit - Test Before / Test After resolved variant-independently (same performas
        # for every Minor variant, or none at all). Test Before is then satisfied only by its own forms
        # (there is no stage before planning, and no implicit skip).
        ta_rows = visit_schedule_scope.variant_independent_stage_templates(db, technology, "TEST_AFTER", loco_model)
        tb_rows = visit_schedule_scope.variant_independent_stage_templates(db, technology, "TEST_BEFORE", loco_model)
        if not ta_rows:
            return False, TA_NOT_CONFIGURED_REASON, ta_rows
        forms_ok = bool(tb_rows) and all(
            _is_satisfied(_latest_header(db, shed_visit_id, "TEST_BEFORE", row.template_id)) for row in tb_rows)
        return (True, None, ta_rows) if forms_ok else (False, TA_LOCKED_REASON, ta_rows)

    if package is None:
        package = frozen_work_package.fetch(shed_visit_id)
    ta_rows = frozen_work_package.scoped_rows(db, package, technology, schedule_variant, "TEST_AFTER", loco_model)
    if not ta_rows:
        return False, TA_NOT_CONFIGURED_REASON, ta_rows

    tb_rows = frozen_work_package.scoped_rows(db, package, technology, schedule_variant, "TEST_BEFORE", loco_model)
    forms_satisfied = bool(tb_rows) and all(
        _is_satisfied(_latest_header(db, shed_visit_id, "TEST_BEFORE", row.template_id))
        for row in tb_rows
    )
    # Test Before satisfied = officially skipped (Dashboard's audited skip / legacy waiver), OR every
    # required Test Before checksheet satisfied here AND - when Dashboard reports it - Dashboard's own
    # Test Before stage COMPLETED (the same authoritative state Start Schedule is gated on). Both must
    # agree, so neither an unreconciled stage nor a draft/rejected form unlocks Test After.
    tb_satisfied = test_before_skipped or (
        forms_satisfied and (test_before_status is None or test_before_status == "COMPLETED")
    )

    # Migration 091 - PARALLEL Test After. Test After no longer waits for the Schedule Inspection:
    # once Test Before is satisfied its checksheets can be opened, filled and saved while the
    # inspection proceeds. That is ONLY access - readings saved before the inspection is complete are
    # provisional, and final submission stays gated (test_after_recheck_service: inspection complete
    # AND, for provisional readings, a post-inspection SHIFT recheck). Readiness is unchanged and
    # still needs a COMPLETED Schedule Inspection and a COMPLETED Test After on Operations Dashboard.
    # `inspection_completed` is kept in the signature for callers; it no longer gates access.
    if tb_satisfied:
        return True, None, ta_rows
    return False, TA_LOCKED_REASON, ta_rows


def visit_offers_tbta(db: Session, visit) -> bool:
    """Whether SHIFT's work list offers Test Before or Test After for this ACTIVE visit, resolved exactly
    as get_checksheet_work does: an unplanned visit uses the variant-independent performas, a planned Minor
    visit uses its frozen package (or live applicability when it has none), Major has no TB/TA. No checksheet
    needs to exist. Fails closed (False) when Operations Dashboard cannot return the frozen package."""
    from app.services.operations_dashboard_client import OperationsDashboardIntegrationError

    technology, model = visit.technology, visit.locomotive_type
    if not technology:
        return False
    if visit_schedule_scope.is_unplanned(visit):
        def rows(stage):
            return visit_schedule_scope.variant_independent_stage_templates(db, technology, stage, model)
    elif visit.schedule_family == "MINOR" and is_valid_schedule_pair(visit.schedule_family, visit.schedule_variant):
        try:
            package = frozen_work_package.fetch(visit.shed_visit_id)
        except OperationsDashboardIntegrationError:
            import logging
            logging.getLogger(__name__).warning("TBTA_OPTIONS_PACKAGE_UNAVAILABLE visit=%s - not offered",
                                                visit.shed_visit_id)
            return False

        def rows(stage):
            return frozen_work_package.scoped_rows(db, package, technology, visit.schedule_variant, stage, model)
    else:
        return False
    return any(rows(stage) for stage in ("TEST_BEFORE", "TEST_AFTER"))


def get_checksheet_work(
    db: Session, shed_visit_id: int, current_user: User
) -> ChecksheetWorkResponse:
    visit = next(
        (v for v in list_active_shed_visits(db) if v.shed_visit_id == shed_visit_id), None
    )
    if visit is None:
        raise ShedVisitNotFoundError(f"Shed visit {shed_visit_id} is not currently active.")

    if current_user.section_id is None:
        raise TechnicianNotSectionedError("Technician has no section assigned.")

    section = db.query(Section).filter(Section.id == current_user.section_id).first()
    section_name = section.name if section else None
    is_shift = (section_name or "").strip().upper() == "SHIFT"

    base_kwargs = dict(
        shed_visit_id=visit.shed_visit_id,
        loco_number=visit.loco_number,
        schedule_family=visit.schedule_family,
        schedule_variant=visit.schedule_variant,
        technology=visit.technology,
        section_id=current_user.section_id,
        section_name=section_name,
        is_shift_section=is_shift,
    )

    # PPIO centralized planning: shed in, schedule not yet assigned. Nothing is offered - not even
    # Test Before, which is schedule-specific - and the technician is told why. configured=False is
    # the signal APK 1.10 already renders as a message rather than an empty work list.
    if visit_schedule_scope.is_unplanned(visit):
        # Test Before / Test After do not depend on PPIO's planning: SHIFT can record them now (variant-
        # independent performas, stored with no schedule). Inspection work waits for PPIO, as before.
        if not is_shift or not visit.technology:
            return ChecksheetWorkResponse(
                **base_kwargs, configured=False, message=visit_schedule_scope.AWAITING_PPIO_MESSAGE
            )
        return _unplanned_stage_work(db, visit, base_kwargs)

    not_configured = (
        not is_valid_schedule_pair(visit.schedule_family, visit.schedule_variant)
        or not visit.technology
    )
    if not_configured:
        return ChecksheetWorkResponse(
            **base_kwargs, configured=False, message=NOT_CONFIGURED_MESSAGE
        )

    technology = visit.technology
    variant = visit.schedule_variant
    # MINOR: an existing visit's frozen work package is its scope; a visit without one resolves live.
    package = frozen_work_package.fetch(shed_visit_id) if visit.schedule_family == "MINOR" else None

    if visit.schedule_family == "MAJOR":
        resolution = resolve_major_checksheet_work(
            db, current_user.section_id, section_name, technology, shed_visit_id=shed_visit_id,
            loco_model=visit.locomotive_type,
        )
        return ChecksheetWorkResponse(
            **base_kwargs,
            configured=resolution.configured,
            message=resolution.message,
            test_before=None,
            test_after=None,
            inspection_items=[],
            major_status=resolution.status,
            major_equipment_items=resolution.equipment_items,
            major_choice_items=resolution.choice_items,
            major_direct_item=resolution.direct_item,
        )

    if is_shift:
        tb_rows = frozen_work_package.scoped_rows(db, package, technology, variant, "TEST_BEFORE", visit.locomotive_type)
        tb_skipped = bool(visit.test_before_skipped)
        tb_legacy_waived = bool(visit.test_before_legacy_waived)

        _ta_state_cache: list = []

        def _ta_state():
            if not _ta_state_cache:
                _ta_state_cache.append(test_after_recheck_service.maintenance_state_or_none(shed_visit_id))
            return _ta_state_cache[0]

        def _stage_item(row, stage: str, stage_available: bool, stage_locked_reason: str | None):
            """One performa of one stage. Identity is (visit, stage, template) - see
            checksheet_visibility_service.find_stage_instance: a stage now carries more than one
            performa and each is independently created, filled and submitted, so each row resolves
            its OWN existing checksheet rather than sharing the stage's first one."""
            header = checksheet_visibility_service.find_stage_instance(
                db, shed_visit_id, stage, row.template_id
            )
            settled = checksheet_visibility_service.is_settled(header)
            # Gate B3: provisional / recheck / invalidated are judged against Operations Dashboard's CURRENT
            # maintenance state (fetched once per work list, only when a Test After row needs it). Display
            # only - every gate re-checks server-side at save, recheck, submit, sign, Ready and Shed Out.
            ta_provisional = ta_recheck = ta_invalidated = False
            if stage == "TEST_AFTER" and stage_available:
                state = _ta_state()
                complete = test_after_recheck_service.maintenance_complete(state)
                ta_provisional = not settled and not complete
                ta_recheck = header is not None and not settled and \
                    test_after_recheck_service.recheck_required(header, state)
                ta_invalidated = header is not None and state is not None and \
                    test_after_recheck_service.evidence_invalidated(header, state)
            return CheckAvailability(
                provisional=bool(ta_provisional),
                recheck_required=bool(ta_recheck),
                evidence_invalidated=bool(ta_invalidated),
                final_submission_note=(
                    (test_after_recheck_service.PROVISIONAL_SUBMISSION_MESSAGE
                     if test_after_recheck_service.is_provisional_submission(header)
                     else test_after_recheck_service.EVIDENCE_INVALIDATED_MESSAGE) if ta_invalidated
                    else test_after_recheck_service.RECHECK_REQUIRED_MESSAGE if ta_recheck
                    else test_after_recheck_service.PROVISIONAL_UNTIL_INSPECTION_MESSAGE if ta_provisional
                    else None
                ),
                workflow_stage_type=stage,
                applicability_id=row.id,
                template_id=row.template_id,
                template_name=row.template.template_name,
                existing_checksheet_id=header.id if header else None,
                existing_status=header.status if header else None,
                # Already submitted by someone: no longer actionable for anyone, including whoever
                # submitted it. A REJECTED performa stays actionable and resumes its own row.
                available=stage_available and not settled,
                locked_reason=(
                    stage_locked_reason if stage_locked_reason
                    else ALREADY_SUBMITTED_REASON if settled
                    else None
                ),
            )

        # Skipped by an Admin (migration 012) is STAGE-WIDE: it satisfies every required Test
        # Before performa of this visit at once, and no checksheet is fabricated to represent it.
        tb_locked_reason = TB_SKIPPED_REASON if tb_skipped else None
        test_before_items = [
            _stage_item(row, "TEST_BEFORE", not tb_skipped, tb_locked_reason) for row in tb_rows
        ]
        if not test_before_items:
            test_before_items = [CheckAvailability(
                workflow_stage_type="TEST_BEFORE",
                available=False,
                locked_reason=TB_NOT_CONFIGURED_REASON,
            )]

        ta_available, ta_locked_reason, ta_rows = compute_test_after_availability(
            db, shed_visit_id, technology, variant,
            test_before_skipped=tb_skipped or tb_legacy_waived,
            inspection_completed=visit.inspection_completed,
            package=package,
            loco_model=visit.locomotive_type,
            test_before_status=getattr(visit, "test_before_status", None),
        )
        test_after_items = [
            _stage_item(row, "TEST_AFTER", ta_available, ta_locked_reason) for row in ta_rows
        ]
        if not test_after_items:
            test_after_items = [CheckAvailability(
                workflow_stage_type="TEST_AFTER",
                available=False,
                locked_reason=ta_locked_reason or TA_NOT_CONFIGURED_REASON,
            )]

        return ChecksheetWorkResponse(
            **base_kwargs,
            configured=True,
            message=None,
            test_before_items=test_before_items,
            test_after_items=test_after_items,
            # Transitional aliases for clients built before a stage could carry more than one
            # performa: the FIRST item of each list, exactly what those clients used to receive.
            # New clients read the lists. See ChecksheetWorkResponse.
            test_before=test_before_items[0] if test_before_items else None,
            test_after=test_after_items[0] if test_after_items else None,
            inspection_items=[],
            inspection_stage_configuration_complete=frozen_work_package.configuration_complete(db, package, technology),
        )

    # Non-SHIFT (equipment-based section): only this section's own SCHEDULE_INSPECTION rows -
    # never TB/TA (those are SHIFT-owned performas), never another section's equipment.
    inspection_rows = frozen_work_package.scoped_rows(db, package, technology, variant, "SCHEDULE_INSPECTION", visit.locomotive_type)
    own_section_rows = [
        row for row in inspection_rows if row.template.section_id == current_user.section_id
    ]

    items = []
    for row in own_section_rows:
        minor_equipment = minor_inspection_service.get_equipment_for_template(db, row.template)
        if minor_equipment is not None:
            # One instance per (visit, stage, equipment): once one of an equipment's alternative
            # performas has been opened, only that performa is offered (and shows its state).
            header = minor_inspection_service.find_instance(db, shed_visit_id, minor_equipment.id)
            if header is not None and header.template_id != row.template_id:
                continue
        else:
            header = _latest_header(db, shed_visit_id, "SCHEDULE_INSPECTION", row.template_id)
        if checksheet_visibility_service.is_settled(header):
            # Submitted by someone - this technician's included. Not work any more, for anyone.
            # It reappears here only if a Supervisor rejects it, and then resumes this same row.
            continue
        items.append(
            InspectionWorkItem(
                applicability_id=row.id,
                template_id=row.template_id,
                template_name=row.template.template_name,
                section_id=row.template.section_id,
                equipment_id=row.template.equipment_id,
                is_required=row.is_required,
                existing_checksheet_id=header.id if header else None,
                existing_status=header.status if header else None,
                minor_inspection_equipment_id=minor_equipment.id if minor_equipment else None,
                minor_inspection_equipment_code=minor_equipment.source_code if minor_equipment else None,
                minor_inspection_equipment_name=minor_equipment.name if minor_equipment else None,
                minor_inspection_equipment_label=minor_equipment.display_label if minor_equipment else None,
                minor_inspection_performa_variant=row.template.minor_inspection_performa_variant,
                applicable_checkpoint_count=(
                    minor_inspection_service.result_checkpoint_count(db, row.template_id, variant)
                    if minor_equipment else None
                ),
            )
        )
    # Directory equipment in performa order (A, B, C, ...); anything else keeps resolver order after.
    order = {id(item): idx for idx, item in enumerate(items)}
    items.sort(key=lambda i: (i.minor_inspection_equipment_id is None, _minor_display_order(db, i),
                              i.minor_inspection_performa_variant or "", order[id(i)]))

    return ChecksheetWorkResponse(
        **base_kwargs,
        configured=True,
        message=(NO_SECTION_WORK_MESSAGE if not items else None),
        test_before=None,
        test_after=None,
        inspection_items=items,
        inspection_stage_configuration_complete=frozen_work_package.configuration_complete(db, package, technology),
    )


def _unplanned_stage_work(db: Session, visit, base_kwargs: dict) -> ChecksheetWorkResponse:
    """SHIFT's Test Before / Test After work for a visit PPIO has not planned yet."""
    sid = visit.shed_visit_id
    tb_rows = visit_schedule_scope.variant_independent_stage_templates(db, visit.technology, "TEST_BEFORE", visit.locomotive_type)
    ta_available, ta_reason, ta_rows = compute_test_after_availability(
        db, sid, visit.technology, None, loco_model=visit.locomotive_type)

    def item(row, stage, available, reason):
        header = checksheet_visibility_service.find_stage_instance(db, sid, stage, row.template_id)
        settled = checksheet_visibility_service.is_settled(header)
        provisional = stage == "TEST_AFTER" and available and not settled   # no inspection yet: provisional only
        return CheckAvailability(
            provisional=provisional, recheck_required=False, evidence_invalidated=False,
            final_submission_note=test_after_recheck_service.PROVISIONAL_UNTIL_INSPECTION_MESSAGE if provisional else None,
            workflow_stage_type=stage, applicability_id=row.id, template_id=row.template_id,
            template_name=row.template.template_name,
            existing_checksheet_id=header.id if header else None, existing_status=header.status if header else None,
            available=available and not settled,
            locked_reason=reason if reason else ALREADY_SUBMITTED_REASON if settled else None)

    tb_items = [item(r, "TEST_BEFORE", True, None) for r in tb_rows] or [CheckAvailability(
        workflow_stage_type="TEST_BEFORE", available=False, locked_reason=TB_NOT_CONFIGURED_REASON)]
    ta_items = [item(r, "TEST_AFTER", ta_available, ta_reason) for r in ta_rows] or [CheckAvailability(
        workflow_stage_type="TEST_AFTER", available=False, locked_reason=ta_reason or TA_NOT_CONFIGURED_REASON)]
    return ChecksheetWorkResponse(
        **base_kwargs, configured=True, message=None,
        test_before_items=tb_items, test_after_items=ta_items,
        test_before=tb_items[0], test_after=ta_items[0], inspection_items=[],
        inspection_stage_configuration_complete=False)


def _minor_display_order(db: Session, item: InspectionWorkItem) -> int:
    if item.minor_inspection_equipment_id is None:
        return 0
    from app.models.minor_inspection import MinorInspectionEquipment

    equipment = db.get(MinorInspectionEquipment, item.minor_inspection_equipment_id)
    return equipment.display_order if equipment else 0
