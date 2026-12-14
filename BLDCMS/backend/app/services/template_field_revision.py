"""Changing a checkpoint without rewriting the answers already recorded against it.

A stored answer is a string in checksheet_value.field_value, interpreted through the LIVE
template_fields row it points at: its label, type, options, unit, standard and bounds are what every
detail view, regenerated PDF and PASS/FAIL evaluation reads (pdf_service, checksheet_service,
validation_service). Editing that row in place therefore re-reads every historical answer under the
new definition - the way migration 069 had to add a display-time mapping so old "true" answers to a
boolean control still read as "OK" after the control became a dropdown.

So the rule is, for a field that already has saved answers (or, for a heading, whose descendants do):

  * PRESENTATION / FUTURE-INPUT edits stay in place - help text, required, order, page, parent,
    active flag, model scope, validation message, the default value, and ADDING or REORDERING
    dropdown options. None of them changes what an existing answer means.
  * ANSWER-FORMAT / MEANING edits create a REVISION - type (except within the free-text family
    text / textarea / select / radio, which stays in place as before), label, unit, standard, authority, bounds,
    bound inclusivity, decimal precision, and removing or renaming an option. The current row is
    archived exactly as it is (is_deleted, so the editor and new checksheets no longer use it, while
    every historical answer still resolves to it through its foreign key), and a new row takes its
    place: same template, same field_key (TB/TA pairs answers across templates by key), same position
    and parent, revision_of_field_id pointing back.
  * A field with no saved answers is edited directly, whatever the change - there is nothing to
    reinterpret. Every supported type can then be converted to every other one.

The field_key of an answered field never changes in place: it is the field's stable identity.

Template ids are untouched by a revision, so frozen work packages, applicability and open visits keep
resolving exactly as before; an open DRAFT that held an answer for the archived row keeps it (values
for inactive fields of the same template are accepted, as today) and must answer the new row if it
is required.
"""

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.checksheet_value import ChecksheetValue
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
)
from app.models.template_field import TemplateField
from app.services import minor_template_authoring as authoring

FIELD_REVISION_REQUIRED = "FIELD_REVISION_REQUIRED"
FIELD_KEY_LOCKED = "FIELD_KEY_LOCKED"
FIELD_ARCHIVED = "FIELD_ARCHIVED"
DUPLICATE_FIELD_KEY = "DUPLICATE_FIELD_KEY"
INVALID_FIELD_CONFIGURATION = "INVALID_FIELD_CONFIGURATION"

# Edits that change what a stored answer means or how it is evaluated.
MEANING_ATTRIBUTES = (
    "field_type", "field_label", "unit", "standard_value", "authority_reference",
    "min_value", "max_value", "min_inclusive", "max_inclusive", "decimal_precision",
)
# Copied onto a revision unchanged unless the edit names them.
_COPIED_ATTRIBUTES = (
    "field_key", "field_label", "field_type", "display_order", "required", "unit", "default_value",
    "options", "retired_options", "help_text", "min_value", "max_value", "min_inclusive",
    "max_inclusive", "decimal_precision", "standard_value", "authority_reference", "parent_field_id",
    "page_number", "loco_models", "required_for_loco_models", "validation_rule",
    "validation_threshold", "negative_values", "validation_message",
)
NUMERIC_TYPES = frozenset({"number", "numeric_range"})
_NULLABLE_TEXT = frozenset({"unit", "default_value", "help_text", "standard_value", "authority_reference",
                            "validation_message"})


def _error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def split_options(raw: str | None) -> list[str]:
    return [o.strip() for o in (raw or "").split(",") if o.strip()]


# ---------------------------------------------------------------------------------- history ==

def answered_field_ids(db: Session, field: TemplateField) -> set[int]:
    """The field and, for a heading, every descendant that has a saved answer. A heading carries no
    answer of its own, but its standard/authority/label are inherited by and printed with its
    children (TemplateField.effective_standard_value, breadcrumb_label)."""
    ids, stack = [], [field]
    while stack:
        current = stack.pop()
        ids.append(current.id)
        stack.extend(current.children or [])
    rows = db.query(ChecksheetValue.field_id).filter(ChecksheetValue.field_id.in_(ids)).distinct().all()
    return {r[0] for r in rows}


def has_history(db: Session, field: TemplateField) -> bool:
    return bool(answered_field_ids(db, field))


# ------------------------------------------------------------------------------- classification ==

def _changed(field: TemplateField, attr: str, new) -> bool:
    old = getattr(field, attr)
    old = getattr(old, "value", old)
    new = getattr(new, "value", new)
    if isinstance(old, str) and isinstance(new, str):
        return old.strip() != new.strip()
    if old is None and new in ("", None):
        return False
    return old != new


def meaning_changes(field: TemplateField, changes: dict) -> list[str]:
    """Which of `changes` would reinterpret answers already recorded against `field`."""
    out = [a for a in MEANING_ATTRIBUTES if a in changes and _changed(field, a, changes[a])]
    if "field_type" in out:
        old_type = authoring._type_value(field.field_type)
        new_type = authoring._type_value(changes["field_type"])
        # The existing contract: inside the free-text family a stored string reads the same whatever
        # the control, so the type may still change in place there (membership of a select is only
        # checked for NEW input).
        if old_type in authoring.TEXT_COMPATIBLE_TYPES and new_type in authoring.TEXT_COMPATIBLE_TYPES:
            out.remove("field_type")
    if "options" in changes and changes["options"] is not None:
        kept = set(split_options(changes["options"]))
        removed = [o for o in split_options(field.options) if o not in kept]
        if removed:
            out.append("options")
    return out


def assert_in_place_edit_allowed(db: Session, field: TemplateField, changes: dict) -> None:
    """Called by update_field (PUT) before anything is written."""
    if field.is_deleted:
        raise _error(status.HTTP_409_CONFLICT, FIELD_ARCHIVED,
                     "This field is archived and keeps historical answers only; it cannot be edited.")
    if not has_history(db, field):
        return
    if "field_key" in changes and changes["field_key"] is not None and _changed(field, "field_key", changes["field_key"]):
        raise _error(status.HTTP_409_CONFLICT, FIELD_KEY_LOCKED,
                     "This field already has saved answers, so its key is its stable identity and cannot change.")
    changed = meaning_changes(field, changes)
    if changed:
        raise _error(status.HTTP_409_CONFLICT, FIELD_REVISION_REQUIRED,
                     "This field already has saved answers. Changing "
                     + ", ".join(a.replace("_", " ") for a in changed)
                     + " would change how those answers are read, so save it as a new revision instead: "
                       "the current definition is kept with its answers and a new one replaces it for "
                       "future checksheets.",
                     changed=changed, field_id=field.id)


# ------------------------------------------------------------------------------- configuration ==

def validate_configuration(field: TemplateField) -> list[str]:
    """Problems that make a field unusable by the renderers and validators. Empty when valid."""
    problems = []
    ftype = getattr(field.field_type, "value", field.field_type)
    label = field.field_label or field.field_key or f"field {field.id}"
    if not (field.field_label or "").strip():
        problems.append(f"{label}: label is empty")
    if not (field.field_key or "").strip():
        problems.append(f"{label}: key is empty")
    if ftype in authoring.OPTION_TYPES and len(split_options(field.options)) < 2:
        problems.append(f"{label}: a {ftype} field needs at least two active options")
    if field.min_value is not None and field.max_value is not None:
        if field.min_value > field.max_value:
            problems.append(f"{label}: lower bound is above upper bound")
        elif field.min_value == field.max_value and not (field.min_inclusive and field.max_inclusive):
            problems.append(f"{label}: equal bounds must both be inclusive")
    if field.decimal_precision is not None and not 0 <= field.decimal_precision <= 6:
        problems.append(f"{label}: decimal precision must be 0-6")
    # (A numeric_range with no limits is legal: production has hundreds, the device renders it as a
    # plain number. validate_template reports it as a warning only.)
    return problems


def assert_valid_configuration(field: TemplateField) -> None:
    problems = validate_configuration(field)
    if problems:
        raise _error(status.HTTP_400_BAD_REQUEST, INVALID_FIELD_CONFIGURATION, "; ".join(problems),
                     problems=problems)


def normalize_for_type(field: TemplateField) -> None:
    """Drops settings the new type cannot use, so a converted field never carries stale metadata a
    renderer could misread. Bounds are deliberately KEPT across conversions: validation_service
    evaluates min/max on any field that has them, whatever its type, so clearing them would silently
    stop a check. A heading carries no answer, so it keeps none of them."""
    ftype = getattr(field.field_type, "value", field.field_type)
    if ftype == "group":
        field.min_value = None
        field.max_value = None
        field.min_inclusive = True
        field.max_inclusive = True
        field.decimal_precision = None
    if ftype not in authoring.OPTION_TYPES:
        field.retired_options = None
    if ftype == "group":
        field.unit = None
        field.default_value = None


def assert_unique_live_key(db: Session, template_id: int, field_key: str, exclude_ids: set[int] = frozenset()) -> None:
    """No two LIVE (non-archived) fields of a template share a key. An archived predecessor sharing its
    successor's key is the point of a revision, so archived rows are not counted."""
    query = db.query(TemplateField.id).filter(
        TemplateField.template_id == template_id,
        TemplateField.field_key == field_key.strip(),
        TemplateField.is_deleted.is_(False),
    )
    if exclude_ids:
        query = query.filter(~TemplateField.id.in_(exclude_ids))
    if query.first() is not None:
        raise _error(status.HTTP_409_CONFLICT, DUPLICATE_FIELD_KEY,
                     f"Another field of this template already uses the key '{field_key.strip()}'.")


# ------------------------------------------------------------------------ installed clients ==
# What the Android build in the field (1.8) can represent. It shows numeric limits as "min - max" and
# warns only outside them (inclusive), and it renders model-scoped rows to EVERY locomotive while
# enforcing `required` on whatever it renders. Configuration it would misrepresent is refused here until
# a client that handles it is installed fleet-wide; flip these then (no schema change is needed - the
# columns already exist and default to today's behaviour).
CLIENTS_SUPPORT_EXCLUSIVE_LIMITS = False
CLIENTS_SUPPORT_REQUIRED_MODEL_SCOPED_FIELDS = False
CLIENT_UNSUPPORTED = "CONFIGURATION_NOT_SUPPORTED_BY_INSTALLED_CLIENTS"


def assert_supported_by_installed_clients(field: TemplateField, changes: dict, before: dict | None = None) -> None:
    """Called for a create (changes = every given value), an update and a revision. `before` is the
    row's (required, loco_models) before the edit: an existing row is never refused for what it already
    was - the Dashboard re-sends `required` on every save."""
    problems = []
    if not CLIENTS_SUPPORT_EXCLUSIVE_LIMITS and (
            changes.get("min_inclusive") is False or changes.get("max_inclusive") is False):
        problems.append("exclusive limits (the installed Android app shows and checks limits as inclusive)")
    scope_changed = before is None or before != (bool(field.required), field.loco_models)
    if not CLIENTS_SUPPORT_REQUIRED_MODEL_SCOPED_FIELDS and scope_changed \
            and (changes.keys() & {"loco_models", "required"}) and field.required and field.loco_models:
        problems.append("a REQUIRED field limited to some locomotive models (the installed Android app shows "
                        "it to every model and makes every technician fill it)")
    if problems:
        raise _error(status.HTTP_400_BAD_REQUEST, CLIENT_UNSUPPORTED,
                     "Not supported by the Android app installed on technicians' devices: " + "; ".join(problems)
                     + ". Make the field optional, or keep its limits inclusive.", problems=problems)


# ----------------------------------------------------------------------------------- options ==

def retire_option(field: TemplateField, option: str) -> None:
    """Withdraws one option from future input; answers that already chose it are untouched."""
    options = split_options(field.options)
    target = option.strip()
    if target not in options:
        raise _error(status.HTTP_400_BAD_REQUEST, "UNKNOWN_OPTION", f"'{target}' is not an active option.")
    remaining = [o for o in options if o != target]
    if len(remaining) < 2:
        raise _error(status.HTTP_400_BAD_REQUEST, "INVALID_OPTIONS",
                     "A select or radio field must keep at least two active options.")
    retired = split_options(field.retired_options)
    field.options = ", ".join(remaining)
    field.retired_options = ", ".join(retired + [target]) if target not in retired else ", ".join(retired)


def restore_option(field: TemplateField, option: str) -> None:
    retired = split_options(field.retired_options)
    target = option.strip()
    if target not in retired:
        raise _error(status.HTTP_400_BAD_REQUEST, "UNKNOWN_OPTION", f"'{target}' is not a retired option.")
    field.options = ", ".join(split_options(field.options) + [target])
    remaining = [o for o in retired if o != target]
    field.retired_options = ", ".join(remaining) or None


# ---------------------------------------------------------------------------------- revision ==

def revise_field(db: Session, field_id: int, changes: dict) -> TemplateField:
    """Archives `field_id` exactly as it is and creates its successor with `changes` applied, in one
    transaction (the caller commits). Returns the new field."""
    old = db.get(TemplateField, field_id)
    if old is None:
        raise _error(status.HTTP_404_NOT_FOUND, "FIELD_NOT_FOUND", "Field not found")
    if old.is_deleted:
        raise _error(status.HTTP_409_CONFLICT, FIELD_ARCHIVED, "This field is already archived.")
    if "field_key" in changes and changes["field_key"] not in (None, old.field_key):
        raise _error(status.HTTP_400_BAD_REQUEST, FIELD_KEY_LOCKED,
                     "A revision keeps the field's key; it is the field's stable identity.")

    new = TemplateField(template_id=old.template_id, is_active=True, is_deleted=False,
                        revision_of_field_id=old.id)
    for attr in _COPIED_ATTRIBUTES:
        setattr(new, attr, getattr(old, attr))
    new_type = authoring._type_value(changes.get("field_type") or old.field_type)
    for attr, value in changes.items():
        if attr in ("field_type", "options", "schedule_label", "field_key") or value is None:
            continue
        if hasattr(new, attr):
            if isinstance(value, str) and attr in _NULLABLE_TEXT:
                value = value.strip() or None
            setattr(new, attr, value)
    authoring.apply_type_and_options(
        new, new_type, changes["options"] if changes.get("options") is not None else old.options)
    normalize_for_type(new)
    assert_valid_configuration(new)
    assert_supported_by_installed_clients(new, changes, before=(bool(old.required), old.loco_models))

    # Archive the predecessor exactly as it is - only its lifecycle flags change.
    old.is_active = False
    old.is_deleted = True
    old.deleted_at = datetime.now(timezone.utc)
    db.add(new)
    db.flush()

    # A heading's children move to its successor; their own rows (and answers) are untouched.
    for child in list(old.children or []):
        if not child.is_deleted:
            child.parent_field_id = new.id

    if authoring.is_minor_template(old.template):
        _carry_minor_checkpoint(db, old, new, changes.get("schedule_label"))
    db.flush()
    if authoring.is_minor_template(old.template):
        authoring.assert_no_empty_minor_requirement(db, old.template_id)
    return new


def _carry_minor_checkpoint(db: Session, old: TemplateField, new: TemplateField, schedule_label: str | None) -> None:
    """The successor is the same printed checkpoint, revised: it takes over the predecessor's
    provenance and runtime schedule. The predecessor's checkpoint row stays (deactivated) as the
    record of what was printed against the archived definition."""
    checkpoint = authoring.checkpoint_for_field(db, old.id)
    if checkpoint is None:
        return
    variants = (authoring.variants_for_label(schedule_label) if schedule_label
                else tuple(s.schedule_variant for s in checkpoint.schedules))
    checkpoint.is_active = False
    last = (db.query(MinorInspectionCheckpoint.display_order)
            .filter(MinorInspectionCheckpoint.template_id == old.template_id)
            .order_by(MinorInspectionCheckpoint.display_order.desc()).first())
    successor = MinorInspectionCheckpoint(
        minor_inspection_equipment_id=checkpoint.minor_inspection_equipment_id, template_field_id=new.id,
        template_id=old.template_id, source_serial_no=checkpoint.source_serial_no,
        source_schedule_label=checkpoint.source_schedule_label, source_page=checkpoint.source_page,
        display_order=(last[0] if last else 0) + 1, is_active=True)
    db.add(successor)
    db.flush()
    for v in variants:
        db.add(MinorInspectionCheckpointSchedule(checkpoint_id=successor.id, schedule_variant=v))


def revision_chain(db: Session, field: TemplateField) -> list[TemplateField]:
    """The field and every predecessor, newest first."""
    chain, current, seen = [], field, set()
    while current is not None and current.id not in seen:
        chain.append(current)
        seen.add(current.id)
        current = db.get(TemplateField, current.revision_of_field_id) if current.revision_of_field_id else None
    return chain
