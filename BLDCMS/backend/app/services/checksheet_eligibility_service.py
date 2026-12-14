"""The single eligibility gate: what the work list offers is what create/submit accepts.

Both families resolve "is this checksheet real work for this visit?" through the SAME resolver the
Android work queue renders from, rather than re-implementing the rule at create time:

  * MAJOR  -> major_checksheet_work_service.resolve_major_checksheet_work (section_equipment_map +
    checksheet_templates.equipment_id/technology/maintenance_type, filtered by the locomotive's
    model), see assert_major_selection_is_resolved_work below.
  * MINOR TEST_BEFORE / TEST_AFTER -> checksheet_template_applicability_service
    .resolve_applicable_templates, see assert_minor_stage_template_is_applicable below.

MINOR SCHEDULE_INSPECTION is not duplicated here: minor_inspection_service.validate_new_instance
already resolves it through that same applicability model (plus the equipment's own
section/technology/instance rules), so routing it through a second copy of the rule would be the
exact duplication this module exists to remove.

Every rule that decides whether an item is actionable belongs here or in the resolver it calls -
never only in the create path, which is how a work list can come to offer a checksheet the backend
then refuses (the M4-HR locomotive-model defect).
"""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.locomotive import Locomotive
from app.models.section import Section
from app.schemas.checksheet_header import ChecksheetHeaderCreate

MINOR_STAGE_TYPES = ("TEST_BEFORE", "TEST_AFTER")

TEMPLATE_NOT_APPLICABLE_CODE = "TEMPLATE_NOT_APPLICABLE"
TEMPLATE_NOT_APPLICABLE_MESSAGE = (
    "This checksheet is not configured for this locomotive's technology and this schedule. "
    "Refresh your work list and open the checksheet from there."
)


def assert_major_selection_is_resolved_work(db: Session, checksheet: ChecksheetHeaderCreate) -> None:
    """Reject a MAJOR checksheet whose (section, equipment, template, maintenance_type) is not
    something BL-DCMS's own Major resolver returns for that section.

    Resolves ONE section (the one named on the payload) rather than the whole shed: same
    Pattern A/B/C rules via the same resolve_major_checksheet_work() the Android work queue uses,
    at a fraction of the cost of a shed-wide resolution on every create.
    """
    from app.services.major_checksheet_work_service import (
        FROZEN_MAJOR_PACKAGE_INCONSISTENT,
        FrozenMajorPackageInconsistentError,
        resolve_major_checksheet_work,
    )
    from app.services.operations_dashboard_client import OperationsDashboardIntegrationError

    section = db.query(Section).filter(Section.id == checksheet.section_id).first()
    loco = db.query(Locomotive.technology, Locomotive.loco_model).filter(
        Locomotive.id == checksheet.locomotive_id
    ).first()
    technology, loco_model = (loco.technology, loco.loco_model) if loco else (None, None)

    try:
        resolution = resolve_major_checksheet_work(
            db,
            section_id=checksheet.section_id,
            section_name=section.name if section else None,
            technology=technology,
            loco_model=loco_model,
            # migrations/090: an open visit keeps the template version it started with / pinned;
            # M4-HR split: a visit with a frozen Major package is scoped to exactly that package.
            pin_visit_id=getattr(checksheet, "shed_visit_id", None),
        )
    except OperationsDashboardIntegrationError as exc:
        # The visit's frozen package decides what is creatable; without it nothing is guessed.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not retrieve this visit's work package from Operations Dashboard. Try again.",
        ) from exc
    except FrozenMajorPackageInconsistentError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": FROZEN_MAJOR_PACKAGE_INCONSISTENT, "message": str(exc)},
        ) from exc
    if resolution.status != "OK":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"No Major checksheet work is configured for section "
                f"{section.name if section else checksheet.section_id} and this locomotive's "
                f"technology ({resolution.status})."
            ),
        )

    # Every legal (equipment_id, template_id, maintenance_type) triple this section resolves to.
    allowed: set[tuple] = set()
    for item in resolution.equipment_items:
        allowed.add((item.equipment_id, item.template_id, item.maintenance_type or None))
    for choice_item in resolution.choice_items:
        for choice in choice_item.choices:
            allowed.add((choice_item.equipment_id, choice.template_id, choice.maintenance_type or None))
    if resolution.direct_item is not None:
        allowed.add((None, resolution.direct_item.template_id, None))

    candidate = (
        checksheet.equipment_id,
        checksheet.template_id,
        checksheet.maintenance_type or None,
    )
    if candidate not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "This equipment/template/maintenance_type combination is not Major work resolved "
                f"for section {section.name if section else checksheet.section_id}. Major "
                "checksheets may only be created for work the shed's Major configuration "
                "actually defines."
            ),
        )


def assert_minor_stage_template_is_applicable(db: Session, checksheet: ChecksheetHeaderCreate, package=None) -> None:
    """Reject a MINOR Test Before / Test After checksheet whose template is not applicable to this
    visit's technology, variant and stage.

    The work list resolves TB/TA through resolve_applicable_templates; create previously checked
    only that the template's section and technology matched, so a template that was applicable to
    some OTHER variant or stage (or to no applicability row at all) was still accepted by create
    even though the work list would never offer it. Same resolver, same inputs, so the two can no
    longer disagree - and a variant/stage whose applicability is retired stops being creatable at
    the moment it stops being offered.
    """
    from app.services.checksheet_template_applicability_service import resolve_applicable_templates

    from app.services import visit_schedule_scope
    pre_planning = visit_schedule_scope.is_pre_planning_stage_evidence(checksheet)
    if (checksheet.schedule_family != "MINOR" and not pre_planning) or checksheet.workflow_stage_type not in MINOR_STAGE_TYPES:
        return

    # A visit with a frozen work package: its own pinned TB/TA requirement - even if deactivated
    # live after Shed In - and nothing else (app/services/frozen_work_package.py).
    if package is not None and package.frozen:
        if package.stage_requirement(checksheet.workflow_stage_type, checksheet.template_id) is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": TEMPLATE_NOT_APPLICABLE_CODE, "message": TEMPLATE_NOT_APPLICABLE_MESSAGE},
            )
        return

    technology = db.query(Locomotive.technology).filter(
        Locomotive.id == checksheet.locomotive_id
    ).scalar()
    if technology is None:
        # No locomotive technology recorded: _ensure_template_matches_selection's own technology
        # check is equally inert here, and this function never guesses.
        return

    loco_model = db.query(Locomotive.loco_model).filter(Locomotive.id == checksheet.locomotive_id).scalar()
    try:
        rows = (visit_schedule_scope.variant_independent_stage_templates(
                    db, technology, checksheet.workflow_stage_type, loco_model) if pre_planning else
                resolve_applicable_templates(
            db,
            technology=technology,
            schedule_family="MINOR",
            schedule_variant=checksheet.schedule_variant,
            workflow_stage_type=checksheet.workflow_stage_type,
            loco_model=loco_model,
        ))
    except HTTPException:
        # An unrecognised family/variant/stage vocabulary is already refused upstream (schema and
        # the visit's own family/variant match); re-raised as the same 400 the resolver produces.
        raise

    if checksheet.template_id not in {row.template_id for row in rows}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": TEMPLATE_NOT_APPLICABLE_CODE,
                "message": TEMPLATE_NOT_APPLICABLE_MESSAGE,
            },
        )
