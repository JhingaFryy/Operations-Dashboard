"""Minor Schedule Inspection runtime rules (directory: migrations/028, generalized by 030).

One equipment (e.g. M2-HR "A - VCD", M1-HR "HB CUBICLE-1", "HR Pantograph PT-1") = at most one
checksheet instance per (shed visit, SCHEDULE_INSPECTION, equipment). An equipment normally has one
performa (template); it may have several ALTERNATIVE performas (e.g. per pantograph make) - the
visit's single instance uses whichever one the technician opens, and satisfies the equipment either
way. Which checkpoints (template_fields) of a performa apply to a visit is decided ONLY here, from
minor_inspection_checkpoint_schedule filtered on the visit's REAL schedule_variant - those rows were materialized by the Inspection schedule resolver
(app/domain/minor_inspection_schedule.py), so IA0 already carries the IC checkpoint set without
anything here (or anywhere else) branching on IA0, and without rewriting the visit's variant.
"""

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.domain.minor_inspection_schedule import MINOR_RUNTIME_VARIANTS
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
    MinorInspectionInstanceField,
    MinorInspectionStageConfiguration,
)
from app.models.template_field import TemplateField
from app.services import frozen_work_package
from app.services.section_equipment_map_service import normalize_technology

SCHEDULE_INSPECTION = "SCHEDULE_INSPECTION"

CHECKSHEET_ALREADY_EXISTS = "CHECKSHEET_ALREADY_EXISTS"


@dataclass(frozen=True)
class ApplicableCheckpoint:
    checkpoint: MinorInspectionCheckpoint

    @property
    def field(self):
        return self.checkpoint.field


def get_equipment_for_template(db: Session, template: ChecksheetTemplate | int | None) -> MinorInspectionEquipment | None:
    if template is None:
        return None
    if isinstance(template, int):
        template = db.get(ChecksheetTemplate, template)
        if template is None:
            return None
    if template.minor_inspection_equipment_id is None:
        return None
    return db.get(MinorInspectionEquipment, template.minor_inspection_equipment_id)


def _require_minor_variant(schedule_variant: str | None) -> str:
    if schedule_variant not in MINOR_RUNTIME_VARIANTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Minor Inspection checkpoints need a MINOR schedule_variant "
                f"({', '.join(MINOR_RUNTIME_VARIANTS)}); got {schedule_variant!r}."
            ),
        )
    return schedule_variant


def equipment_label(equipment: MinorInspectionEquipment | None) -> str | None:
    return equipment.display_label if equipment is not None else None


# A checkpoint renders and counts only while its live field is active and not archived. An Admin may
# deactivate a field (and later reactivate it) without touching its provenance row; history is kept.
_LIVE_FIELD = (TemplateField.is_active.is_(True), TemplateField.is_deleted.is_(False))


def applicable_checkpoints(db: Session, template_id: int, schedule_variant: str,
                           include_inactive_fields: bool = False) -> list[MinorInspectionCheckpoint]:
    """Active checkpoints of one performa (template) that apply to the visit's real variant, in
    display order. Includes group headings (template_fields of type 'group'), which carry no result.
    A checkpoint whose field is inactive or archived is excluded unless include_inactive_fields."""
    variant = _require_minor_variant(schedule_variant)
    live = () if include_inactive_fields else _LIVE_FIELD
    return (
        db.query(MinorInspectionCheckpoint)
        .options(joinedload(MinorInspectionCheckpoint.field), joinedload(MinorInspectionCheckpoint.schedules))
        .join(MinorInspectionCheckpointSchedule, MinorInspectionCheckpointSchedule.checkpoint_id == MinorInspectionCheckpoint.id)
        .join(TemplateField, TemplateField.id == MinorInspectionCheckpoint.template_field_id)
        .filter(
            MinorInspectionCheckpoint.template_id == template_id,
            MinorInspectionCheckpoint.is_active.is_(True),
            *live,
            MinorInspectionCheckpointSchedule.schedule_variant == variant,
        )
        .order_by(MinorInspectionCheckpoint.display_order)
        .all()
    )


def checkpoint_coverage(db: Session, template_ids: list[int], from_variant: str, to_variant: str) -> dict[int, dict]:
    """PPIO Phase 2B - schedule revision compatibility of Minor Inspection evidence, per template.

    A form recorded under `from_variant` is technically valid evidence for `to_variant` only when
    EVERY checkpoint the new variant requires was already in the old variant's scope. A checkpoint is
    the same template_field row (one field definition, one standard) whichever variant selects it, so
    coverage is exact set containment of the applicable template_field ids - never a name match.
    Read-only; takes no lock (Operations Dashboard calls it while holding a visit's EXCLUSIVE scope
    lock)."""
    out: dict[int, dict] = {}
    for template_id in sorted(set(int(t) for t in template_ids)):
        def fields(variant):
            return {cp.template_field_id for cp in applicable_checkpoints(db, template_id, variant)
                    if cp.field is not None and cp.field.field_type != "group"}
        before, after = fields(from_variant), fields(to_variant)
        missing = sorted(after - before)
        out[template_id] = {"template_id": template_id, "compatible": not missing and bool(after or not before),
                            "missing_field_ids": missing, "from_count": len(before), "to_count": len(after)}
    return out


def all_checkpoints(db: Session, template_id: int) -> list[MinorInspectionCheckpoint]:
    return (
        db.query(MinorInspectionCheckpoint)
        .options(joinedload(MinorInspectionCheckpoint.field), joinedload(MinorInspectionCheckpoint.schedules))
        .join(TemplateField, TemplateField.id == MinorInspectionCheckpoint.template_field_id)
        .filter(
            MinorInspectionCheckpoint.template_id == template_id,
            MinorInspectionCheckpoint.is_active.is_(True),
            *_LIVE_FIELD,
        )
        .order_by(MinorInspectionCheckpoint.display_order)
        .all()
    )


def instance_fields(db: Session, template_id: int) -> list[MinorInspectionInstanceField]:
    """Instance-level metadata prompts of a performa (e.g. PT S.N.), in display order. Not checkpoints:
    shown for every schedule variant, optional, never counted or required."""
    return (
        db.query(MinorInspectionInstanceField)
        .options(joinedload(MinorInspectionInstanceField.field))
        .filter(MinorInspectionInstanceField.template_id == template_id)
        .order_by(MinorInspectionInstanceField.display_order)
        .all()
    )


def applicable_field_ids(db: Session, template_id: int, schedule_variant: str | None,
                         include_inactive_fields: bool = False) -> set[int] | None:
    """None when the template is not a Minor Inspection equipment template (no restriction applies);
    otherwise the template_field ids a checksheet for this variant may carry values for: the applicable
    checkpoints plus the performa's instance metadata fields."""
    equipment = get_equipment_for_template(db, template_id)
    if equipment is None:
        return None
    checkpoints = {cp.template_field_id
                   for cp in applicable_checkpoints(db, template_id, schedule_variant, include_inactive_fields)}
    return checkpoints | {f.template_field_id for f in instance_fields(db, template_id)}


def result_checkpoint_count(db: Session, template_id: int, schedule_variant: str) -> int:
    """Checkpoints needing a technician result (group headings excluded)."""
    return sum(
        1 for cp in applicable_checkpoints(db, template_id, schedule_variant)
        if cp.field is not None and cp.field.field_type != "group"
    )


def inspection_stage_configuration_complete(db: Session, technology: str | None) -> bool:
    """True only when every section required for this technology's Minor Inspection has been
    declared configured. Missing row / FALSE / unknown technology -> False (fail closed)."""
    tech = normalize_technology(technology)
    if tech is None:
        return False
    row = db.get(MinorInspectionStageConfiguration, tech)
    return bool(row and row.all_required_sections_configured)


def find_instance(db: Session, shed_visit_id: int, equipment_id: int) -> ChecksheetHeader | None:
    return (
        db.query(ChecksheetHeader)
        .filter(
            ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
            ChecksheetHeader.workflow_stage_type == SCHEDULE_INSPECTION,
            ChecksheetHeader.minor_inspection_equipment_id == equipment_id,
            ChecksheetHeader.superseded_at.is_(None),  # migration 094: superseded forms are history
        )
        .order_by(ChecksheetHeader.id)
        .first()
    )


def already_exists_error(existing: ChecksheetHeader) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": CHECKSHEET_ALREADY_EXISTS,
            "message": (
                "A checksheet for this equipment already exists for this shed visit; open the existing "
                "checksheet instead of creating another."
            ),
            "existing_checksheet_id": existing.id,
            "existing_status": existing.status,
        },
    )


def validate_new_instance(db: Session, checksheet, template: ChecksheetTemplate, locomotive_technology: str | None,
                          package=None, loco_model: str | None = None) -> MinorInspectionEquipment:
    """Every server-side rule for creating a Minor Inspection equipment checksheet. Returns the
    equipment whose id is stamped onto the header. Raises 400 for an invalid request and 409 when
    an instance for the same (visit, stage, equipment) already exists.

    With a frozen work package (app/services/frozen_work_package.py) the package is the visit's
    scope: an equipment slot that is not in it is refused, and the package's own pinned template
    stays creatable even if it - or its equipment, or its applicability - was deactivated after Shed
    In. An alternative performa of a pinned slot still has to be live and active."""
    equipment = get_equipment_for_template(db, template)
    if equipment is None:  # pragma: no cover - caller only invokes this for such templates
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not a Minor Inspection template.")

    def bad(msg: str) -> HTTPException:
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)

    if checksheet.shed_visit_id is None or checksheet.schedule_family != "MINOR" or checksheet.workflow_stage_type != SCHEDULE_INSPECTION:
        raise bad("A Minor Inspection equipment checksheet must belong to a MINOR shed visit's SCHEDULE_INSPECTION stage.")
    _require_minor_variant(checksheet.schedule_variant)
    if checksheet.equipment_id is not None:
        raise bad("Minor Inspection equipment checksheets do not use the legacy equipment_id.")
    pinned = False
    if package is not None and package.frozen:
        requirement = package.inspection_requirement(equipment.id, template.id)
        if requirement is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={
                "code": "NOT_IN_FROZEN_WORK_PACKAGE",
                "message": "This equipment checksheet is not part of this shed visit's work package, which was "
                           "frozen at Shed In; configuration added afterwards applies to later visits only.",
            })
        if requirement.under_amc:
            # The stale-client guard. A technician whose device cached the work list before this
            # requirement was put Under AMC must not be able to create or submit against it, so the
            # check happens at WRITE time against the current package - not only when the list was
            # built. Refused with its own code, because "not part of this visit" and "part of this
            # visit but contracted out" are different facts and the app should say which.
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "code": frozen_work_package.REQUIREMENT_UNDER_AMC,
                "message": frozen_work_package.UNDER_AMC_MESSAGE,
            })
        pinned = requirement.template_id == template.id
    if not pinned and (not equipment.is_active or template.is_active is False):
        raise bad("This Minor Inspection equipment checksheet is not active.")
    if checksheet.section_id != equipment.section_id:
        raise bad("Selected template does not belong to the selected section.")
    if normalize_technology(locomotive_technology) != normalize_technology(equipment.technology):
        raise bad("Selected template does not match the locomotive's technology.")
    # Migration 053: a model-scoped slot (e.g. WAP-7-only HLC) is for its models only; a frozen
    # visit's pinned slot was already resolved for this locomotive when its package was frozen.
    if not pinned and not equipment.applies_to_loco_model(loco_model):
        raise bad("This Minor Inspection equipment checksheet does not apply to this locomotive model.")

    applicable = True if pinned else (
        db.query(ChecksheetTemplateApplicability.id)
        .filter(
            ChecksheetTemplateApplicability.template_id == template.id,
            ChecksheetTemplateApplicability.schedule_family == "MINOR",
            ChecksheetTemplateApplicability.schedule_variant == checksheet.schedule_variant,
            ChecksheetTemplateApplicability.workflow_stage_type == SCHEDULE_INSPECTION,
            ChecksheetTemplateApplicability.is_active.is_(True),
        )
        .first()
    )
    if applicable is None:
        raise bad(f"This equipment checksheet is not configured for schedule {checksheet.schedule_variant}.")

    existing = find_instance(db, checksheet.shed_visit_id, equipment.id)
    if existing is not None:
        raise already_exists_error(existing)
    return equipment


def ensure_values_within_scope(
    db: Session, template_id: int, schedule_variant: str | None, values
) -> set[int]:
    """The field ids to DROP: values for checkpoints this visit's schedule does not include.

    Returns an empty set for a template that is not a Minor Inspection equipment template.

    WHY THESE ARE DROPPED AND NOT REFUSED - the production defect this exists for
    A checkpoint scheduled for IA0/IC/IC0 only is not part of an IA or IB visit's checksheet. The
    template endpoint leaves it out when the client names the visit's variant, but a client that
    does not name it renders every checkpoint, and whatever the technician then does with that row
    comes back in the payload. Refusing the whole request made the checksheet impossible to create
    or submit from such a device - the reported "Unable to submit the checksheet" - for any template
    carrying a variant-specific checkpoint (97 of the 189 active Minor templates, in 12 sections),
    while the same device worked perfectly on templates whose checkpoints all apply.

    Dropping is the only outcome that is correct for the record: the checkpoint is not part of this
    schedule, so an observation against it has no place in this checksheet - storing it would put
    data in a checksheet the printed performa does not have a row for, and refusing it stops work
    that is otherwise valid. The drop is never silent: the caller logs it (see
    checksheet_service._log_dropped_out_of_schedule_values) with the ids and counts, so it stays
    auditable.

    What is NOT relaxed: a value for a field of a DIFFERENT template is still refused
    (checksheet_service._ensure_values_belong_to_template), the frozen work package still decides
    which equipment may be worked at all, and the schedule still decides which checkpoints are
    required - a dropped checkpoint is not required, so nothing becomes submittable that should not
    be.

    Accepts (field_id, value) pairs, objects carrying .field_id, or bare field ids.
    """
    # Schedule scope only: a value for a checkpoint that is scheduled for this variant but whose field
    # an Admin has since deactivated (e.g. carried in an older draft) is not a schedule violation.
    allowed = applicable_field_ids(db, template_id, schedule_variant, include_inactive_fields=True)
    if allowed is None:
        return set()

    field_ids = []
    for value in values:
        if isinstance(value, tuple):
            field_ids.append(value[0])
        elif hasattr(value, "field_id"):
            field_ids.append(value.field_id)
        else:
            field_ids.append(value)
    return {field_id for field_id in field_ids if field_id not in allowed}
