"""Live authoring rules for checksheet templates, including source-generated Minor Inspection templates.

A generated Minor template (checksheet_templates.minor_inspection_equipment_id IS NOT NULL) is
SOURCE-GENERATED: it was produced from an approved performa JSON by a reviewed migration. That is
provenance, not a restriction - an Admin may edit the live template directly. Live edits change the
live rows only; the source JSON, its audit and the historical migrations stay the approved baseline,
and the live database may intentionally diverge from them.

What stays true after any live edit:

  * Provenance is evidence of the printed performa and is never rewritten by an edit. A field's
    minor_inspection_checkpoint row keeps its printed serial / Sch. label / page; changing the live
    label or type does not touch it. A manually added field gets a checkpoint row with NO source
    provenance (serial, printed Sch. label and page all NULL) - never an invented one.
  * On a Minor template the checkpoint row is also the runtime anchor: minor_inspection_checkpoint_schedule
    decides which visit variants a field renders on. A manually added Minor field therefore needs an
    explicit runtime schedule (a Sch. label such as 'IA/IB/IC' or 'IC', materialized by the one
    authoritative resolver); it is never silently made all-variant.
  * A requirement is never active on a variant where it has no active result to fill (the defect
    migration 049 repaired): every edit that could empty one - deactivating or archiving a field,
    turning it into a heading, narrowing its schedule, activating an applicability row - is checked
    before commit and refused with 409 EMPTY_MINOR_REQUIREMENT.
  * History is never destroyed: a field with saved values is archived, not deleted, and its type may
    only move inside the free-text family (values are stored as text) once values exist.
"""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.domain.minor_inspection_schedule import (
    EFFECTIVE_INSPECTION_SCHEDULE,
    MINOR_RUNTIME_VARIANTS,
    UnrecognizedScheduleLabel,
    materialize_runtime_variants,
)
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionInstanceField,
)
from app.models.template_field import TemplateField

EMPTY_MINOR_REQUIREMENT = "EMPTY_MINOR_REQUIREMENT"
FIELD_TYPE_CHANGE_BLOCKED = "FIELD_TYPE_CHANGE_BLOCKED"
MINOR_SCHEDULE_REQUIRED = "MINOR_SCHEDULE_REQUIRED"
TEMPLATE_HAS_SOURCE_PROVENANCE = "TEMPLATE_HAS_SOURCE_PROVENANCE"

# Every value is stored as text (checksheet_value.field_value). Inside this family a saved value
# stays a valid, readable answer whatever the new type; select/radio membership is only checked when
# a technician enters a NEW value.
TEXT_COMPATIBLE_TYPES = frozenset({"text", "textarea", "select", "radio"})
OPTION_TYPES = frozenset({"select", "radio"})
EFFECTIVE_ORDER = ("IA", "IB", "IC")


def _error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def _type_value(field_type) -> str | None:
    return getattr(field_type, "value", field_type)


def is_minor_template(template: ChecksheetTemplate | None) -> bool:
    return template is not None and template.minor_inspection_equipment_id is not None


# ------------------------------------------------------------------------------------ options ==

def normalize_options(raw: str | None) -> str:
    """The existing representation (migration 041): one comma-separated string, e.g.
    'Normal, Abnormal'. At least two distinct non-empty options; a comma cannot be part of an option
    because it is the separator every renderer splits on."""
    options = [o.strip() for o in (raw or "").split(",")]
    options = [o for o in options if o]
    if len(options) < 2:
        raise _error(status.HTTP_400_BAD_REQUEST, "INVALID_OPTIONS",
                     "A select or radio field needs at least two non-empty options.")
    if len(set(options)) != len(options):
        raise _error(status.HTTP_400_BAD_REQUEST, "INVALID_OPTIONS", "Options must be distinct.")
    return ", ".join(options)


def apply_type_and_options(field: TemplateField, field_type: str, options: str | None) -> None:
    """Sets type + options together so a select never saves without a valid option list and a
    non-option field never keeps stale options that a renderer could mistake for a dropdown."""
    field.field_type = field_type
    field.options = normalize_options(options) if field_type in OPTION_TYPES else None


# ------------------------------------------------------------------------------- field history ==

def field_has_values(db: Session, field_id: int) -> bool:
    return db.query(ChecksheetValue.id).filter(ChecksheetValue.field_id == field_id).first() is not None


def assert_type_change_allowed(db: Session, field: TemplateField, new_type: str) -> None:
    old_type = _type_value(field.field_type)
    if new_type == old_type:
        return
    if old_type == "group" and any(c.is_active and not c.is_deleted for c in field.children):
        raise _error(status.HTTP_400_BAD_REQUEST, FIELD_TYPE_CHANGE_BLOCKED,
                     "This heading still has active child fields; move or deactivate them before "
                     "changing its type.")
    if field_has_values(db, field.id) and not (old_type in TEXT_COMPATIBLE_TYPES and new_type in TEXT_COMPATIBLE_TYPES):
        raise _error(status.HTTP_409_CONFLICT, FIELD_TYPE_CHANGE_BLOCKED,
                     f"This field already has saved checksheet values, so its type can only change within "
                     f"text / textarea / select / radio (values are stored as text). '{old_type}' -> "
                     f"'{new_type}' could make those values unreadable. Archive this field and add a new "
                     f"one instead.")


# ------------------------------------------------------------------------ Minor runtime schedule ==

def variants_for_label(label: str | None) -> tuple[str, ...]:
    try:
        return materialize_runtime_variants(label or "")
    except UnrecognizedScheduleLabel:
        raise _error(status.HTTP_400_BAD_REQUEST, MINOR_SCHEDULE_REQUIRED,
                     f"Choose the Minor schedule this checkpoint applies to (e.g. 'IA/IB/IC' or 'IC'); "
                     f"got {label!r}.")


def runtime_schedule_label(variants) -> str | None:
    """'IA/IB/IC', 'IC', ... for a set of runtime variants (the inverse of the resolver)."""
    effective = {EFFECTIVE_INSPECTION_SCHEDULE[v] for v in variants or () if v in EFFECTIVE_INSPECTION_SCHEDULE}
    return "/".join(s for s in EFFECTIVE_ORDER if s in effective) or None


def checkpoint_for_field(db: Session, field_id: int) -> MinorInspectionCheckpoint | None:
    return db.query(MinorInspectionCheckpoint).filter(MinorInspectionCheckpoint.template_field_id == field_id).first()


def is_manual_checkpoint(checkpoint: MinorInspectionCheckpoint | None) -> bool:
    """Every generated checkpoint carries its printed page; a manually added one carries no source
    provenance at all."""
    return (checkpoint is not None and checkpoint.source_page is None and checkpoint.source_serial_no is None
            and checkpoint.source_schedule_label is None)


def create_manual_checkpoint(db: Session, template: ChecksheetTemplate, field: TemplateField, label: str) -> None:
    variants = variants_for_label(label)
    last = (db.query(MinorInspectionCheckpoint.display_order)
            .filter(MinorInspectionCheckpoint.template_id == template.id)
            .order_by(MinorInspectionCheckpoint.display_order.desc()).first())
    checkpoint = MinorInspectionCheckpoint(
        minor_inspection_equipment_id=template.minor_inspection_equipment_id, template_field_id=field.id,
        template_id=template.id, source_serial_no=None, source_schedule_label=None, source_page=None,
        display_order=(last[0] if last else 0) + 1, is_active=True)
    db.add(checkpoint)
    db.flush()
    for v in variants:
        db.add(MinorInspectionCheckpointSchedule(checkpoint_id=checkpoint.id, schedule_variant=v))
    db.flush()


def set_runtime_schedule(db: Session, field: TemplateField, label: str) -> None:
    """Replaces the field's RUNTIME schedule. The printed source_schedule_label is provenance and is
    left exactly as it was."""
    checkpoint = checkpoint_for_field(db, field.id)
    if checkpoint is None:
        raise _error(status.HTTP_400_BAD_REQUEST, MINOR_SCHEDULE_REQUIRED,
                     "This field is not a Minor Inspection checkpoint (e.g. an instance metadata prompt) "
                     "and has no schedule.")
    variants = variants_for_label(label)
    db.query(MinorInspectionCheckpointSchedule).filter(
        MinorInspectionCheckpointSchedule.checkpoint_id == checkpoint.id).delete(synchronize_session=False)
    for v in variants:
        db.add(MinorInspectionCheckpointSchedule(checkpoint_id=checkpoint.id, schedule_variant=v))
    db.flush()
    db.expire(checkpoint)


def remove_manual_provenance(db: Session, field_id: int) -> bool:
    """Hard delete of a Minor field is only possible for a manually added one: its checkpoint row
    carries no source evidence. Returns False when the field carries printed provenance (the caller
    archives it instead) - a printed row's evidence is never destroyed."""
    if db.query(MinorInspectionInstanceField.id).filter(MinorInspectionInstanceField.template_field_id == field_id).first():
        return False
    checkpoint = checkpoint_for_field(db, field_id)
    if checkpoint is None:
        return True
    if not is_manual_checkpoint(checkpoint):
        return False
    db.query(MinorInspectionCheckpointSchedule).filter(
        MinorInspectionCheckpointSchedule.checkpoint_id == checkpoint.id).delete(synchronize_session=False)
    db.delete(checkpoint)
    db.flush()
    return True


# ------------------------------------------------------------------------ requirement invariant ==

def empty_minor_requirements(db: Session, template_id: int) -> list[str]:
    """Active MINOR applicability variants of an active Minor template on which it has no active
    result field to fill. Evaluated on the session's pending (flushed) state."""
    from app.services import minor_inspection_service  # local: minor_inspection_service imports models only

    template = db.get(ChecksheetTemplate, template_id)
    if not is_minor_template(template) or template.is_active is False:
        return []
    variants = sorted({
        row.schedule_variant
        for row in db.query(ChecksheetTemplateApplicability).filter(
            ChecksheetTemplateApplicability.template_id == template_id,
            ChecksheetTemplateApplicability.is_active.is_(True),
            ChecksheetTemplateApplicability.schedule_family == "MINOR")
        if row.schedule_variant in MINOR_RUNTIME_VARIANTS
    })
    return [v for v in variants if minor_inspection_service.result_checkpoint_count(db, template_id, v) == 0]


def assert_no_empty_minor_requirement(db: Session, template_id: int) -> None:
    db.flush()
    empty = empty_minor_requirements(db, template_id)
    if empty:
        db.rollback()
        raise _error(status.HTTP_409_CONFLICT, EMPTY_MINOR_REQUIREMENT,
                     f"This change would leave the Minor Inspection requirement active on {', '.join(empty)} "
                     f"with no active checkpoint to fill. Deactivate that applicability first, or keep at "
                     f"least one checkpoint applicable to it.", template_id=template_id, variants=empty)


def assert_minor_applicability_is_valid(db: Session, template_id: int, schedule_family: str) -> None:
    template = db.get(ChecksheetTemplate, template_id)
    if is_minor_template(template) and schedule_family != "MINOR":
        raise _error(status.HTTP_400_BAD_REQUEST, "INVALID_MINOR_APPLICABILITY",
                     "A Minor Inspection template can only apply to MINOR schedules.")


# ------------------------------------------------------------------------ template relationships ==

def assert_minor_template_relationships(template: ChecksheetTemplate, payload) -> None:
    """A generated Minor template belongs to its minor_inspection_equipment slot (same section, same
    technology, no Major equipment). Metadata (name, code, version, description, active) is freely
    editable; re-homing it would silently move a slot into another section or technology."""
    if not is_minor_template(template):
        return
    equipment = template.minor_inspection_equipment
    problems = []
    if payload.section_id is not None and equipment is not None and payload.section_id != equipment.section_id:
        problems.append("section")
    if payload.technology is not None and payload.technology != template.technology:
        problems.append("technology")
    if payload.equipment_id is not None:
        problems.append("Major equipment")
    if problems:
        raise _error(status.HTTP_400_BAD_REQUEST, "MINOR_TEMPLATE_RELATIONSHIP",
                     f"A Minor Inspection template belongs to its inspection slot; its {', '.join(problems)} "
                     f"cannot be changed here.")


def assert_template_can_be_deleted(db: Session, template: ChecksheetTemplate) -> None:
    """A generated Minor template carries source provenance rows (and usually applicability); a hard
    delete would destroy that evidence and cannot succeed against the provenance foreign keys. It can
    be deactivated (is_active=false) instead."""
    if is_minor_template(template):
        raise _error(status.HTTP_409_CONFLICT, TEMPLATE_HAS_SOURCE_PROVENANCE,
                     "This template was generated from an approved source definition and keeps its source "
                     "provenance. Deactivate it instead of deleting it.", template_id=template.id)
