from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_value import ChecksheetValue
from app.models.template_field import TemplateField
from app.schemas.template_field import TemplateFieldCreate, TemplateFieldUpdate
from app.services import template_field_ordering
from app.services import minor_template_authoring as authoring
from app.services import template_field_revision as revision
from app.services.minor_inspection_equipment_service import _clean_loco_models


def _assert_parent_in_template(db: Session, parent_field_id: int | None, template_id: int, field_id: int | None = None):
    if parent_field_id is None:
        return
    parent = get_field_by_id(db, parent_field_id)
    if parent is None or parent.template_id != template_id or parent.id == field_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Parent group must be another field of the same template.")


def create_field(db: Session, field: TemplateFieldCreate):
    new_field = create_field_in_transaction(db, field)
    db.commit()
    db.refresh(new_field)

    return new_field


def create_field_in_transaction(db: Session, field: TemplateFieldCreate) -> TemplateField:
    """create_field() without the commit: every rule (schedule, parent, unique key, type/options,
    configuration, installed-client support, Minor checkpoint, placement) is applied and flushed, so the
    Checksheet Builder can add a template's fields inside its single publish transaction."""
    template = db.get(ChecksheetTemplate, field.template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Template not found")
    is_minor = authoring.is_minor_template(template)
    if is_minor:
        # Fail before anything is written: a manual Minor checkpoint must name its runtime schedule.
        authoring.variants_for_label(field.schedule_label)
    elif field.schedule_label is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="A schedule applies only to Minor Inspection checkpoints.")
    _assert_parent_in_template(db, field.parent_field_id, field.template_id)
    revision.assert_unique_live_key(db, field.template_id, field.field_key)
    field_type = authoring._type_value(field.field_type)

    new_field = TemplateField(
        template_id=field.template_id,
        field_key=field.field_key,
        field_label=field.field_label,
        display_order=field.display_order or 0,
        required=field.required,
        unit=field.unit,
        default_value=field.default_value,
        help_text=field.help_text,
        min_value=field.min_value,
        max_value=field.max_value,
        decimal_precision=field.decimal_precision,
        standard_value=field.standard_value,
        authority_reference=field.authority_reference,
        parent_field_id=field.parent_field_id,
        page_number=field.page_number,
        min_inclusive=True if field.min_inclusive is None else field.min_inclusive,
        max_inclusive=True if field.max_inclusive is None else field.max_inclusive,
        validation_message=field.validation_message,
        loco_models=_clean_loco_models(field.loco_models),
        required_for_loco_models=_clean_loco_models(field.required_for_loco_models),
    )
    authoring.apply_type_and_options(new_field, field_type, field.options)
    revision.normalize_for_type(new_field)
    revision.assert_valid_configuration(new_field)
    revision.assert_supported_by_installed_clients(new_field, field.model_dump(exclude_none=True))

    db.add(new_field)
    db.flush()
    if is_minor:
        authoring.create_manual_checkpoint(db, template, new_field, field.schedule_label)
    # Position: an anchor wins over a typed display_order, and with neither the field goes to the
    # end. Either way the backend leaves the template contiguous 1..N - see
    # app/services/template_field_ordering.py.
    if field.insert_before_field_id is not None or field.insert_after_field_id is not None:
        template_field_ordering.place_new_field(
            db, field.template_id, new_field,
            before_field_id=field.insert_before_field_id,
            after_field_id=field.insert_after_field_id)
    elif not field.display_order:
        template_field_ordering.place_new_field(db, field.template_id, new_field)
    return new_field


def get_fields_by_template(db: Session, template_id: int):
    # Archived fields (is_deleted) must not appear while editing a template - they're kept only
    # for historical checksheet_value integrity, never for further editing. This is distinct from
    # is_active, which an admin can still toggle for a field that was never archived.
    return (
        db.query(TemplateField)
        .filter(
            TemplateField.template_id == template_id,
            TemplateField.is_deleted == False,  # noqa: E712
        )
        .order_by(TemplateField.display_order)
        .all()
    )


def get_field_by_id(db: Session, field_id: int):
    return db.query(TemplateField).filter(TemplateField.id == field_id).first()


def update_field(db: Session, field_id: int, field: TemplateFieldUpdate):
    existing_field = get_field_by_id(db, field_id)
    if not existing_field:
        return None
    template = existing_field.template
    is_minor = authoring.is_minor_template(template)
    if field.schedule_label is not None and not is_minor:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="A schedule applies only to Minor Inspection checkpoints.")

    # An answered field keeps its meaning: edits that would reinterpret its saved answers are refused
    # here (409 FIELD_REVISION_REQUIRED) and go through POST /template-fields/{id}/revise instead. A
    # field with no answers may be converted to any supported type. See template_field_revision.
    changes = field.model_dump(exclude_unset=True)
    revision.assert_in_place_edit_allowed(db, existing_field, changes)
    definition_attrs = ("field_type", "options", "field_label", "field_key", "min_value", "max_value",
                        "min_inclusive", "max_inclusive", "decimal_precision")
    before = {attr: getattr(existing_field, attr) for attr in definition_attrs}
    scope_before = (bool(existing_field.required), existing_field.loco_models)
    if field.field_key is not None and field.field_key != existing_field.field_key:
        revision.assert_unique_live_key(db, existing_field.template_id, field.field_key, {existing_field.id})

    # Type and options move together: a select never saves without a valid option list, and a field
    # that stops being a select/radio drops its options so no renderer mistakes it for a dropdown.
    new_type = authoring._type_value(field.field_type) if field.field_type is not None else authoring._type_value(existing_field.field_type)
    if field.field_type is not None:
        authoring.assert_type_change_allowed(db, existing_field, new_type)
    if field.field_type is not None or field.options is not None:
        authoring.apply_type_and_options(existing_field, new_type,
                                         field.options if field.options is not None else existing_field.options)
    if field.parent_field_id is not None:
        _assert_parent_in_template(db, field.parent_field_id, existing_field.template_id, existing_field.id)

    if field.field_key is not None:
        existing_field.field_key = field.field_key
    if field.field_label is not None:
        existing_field.field_label = field.field_label
    if field.display_order is not None:
        existing_field.display_order = field.display_order
    if field.required is not None:
        existing_field.required = field.required
    if field.unit is not None:
        existing_field.unit = field.unit
    if field.default_value is not None:
        existing_field.default_value = field.default_value
    if field.help_text is not None:
        existing_field.help_text = field.help_text
    if field.is_active is not None:
        existing_field.is_active = field.is_active
    if field.min_value is not None:
        existing_field.min_value = field.min_value
    if field.max_value is not None:
        existing_field.max_value = field.max_value
    if field.decimal_precision is not None:
        existing_field.decimal_precision = field.decimal_precision
    if field.standard_value is not None:
        existing_field.standard_value = field.standard_value
    if field.authority_reference is not None:
        existing_field.authority_reference = field.authority_reference
    if field.parent_field_id is not None:
        existing_field.parent_field_id = field.parent_field_id
    if field.page_number is not None:
        existing_field.page_number = field.page_number
    if field.schedule_label is not None:
        authoring.set_runtime_schedule(db, existing_field, field.schedule_label)
    if field.min_inclusive is not None:
        existing_field.min_inclusive = field.min_inclusive
    if field.max_inclusive is not None:
        existing_field.max_inclusive = field.max_inclusive
    if "validation_message" in changes:
        existing_field.validation_message = (field.validation_message or "").strip() or None
    # Explicit null clears a model scope (every model); a list sets it.
    if "loco_models" in changes:
        existing_field.loco_models = _clean_loco_models(field.loco_models)
    if "required_for_loco_models" in changes:
        existing_field.required_for_loco_models = _clean_loco_models(field.required_for_loco_models)
    if field.field_type is not None:
        revision.normalize_for_type(existing_field)
    # Only an edit that actually CHANGES the definition is held to the full configuration rules, so a
    # legacy row that predates them can still have its help text or order changed (the editor re-sends
    # unchanged label/key/type on every save).
    if any(getattr(existing_field, attr) != value for attr, value in before.items()):
        revision.assert_valid_configuration(existing_field)
    revision.assert_supported_by_installed_clients(existing_field, changes, before=scope_before)

    if is_minor:
        # Deactivating, re-typing to a heading or narrowing the schedule must not leave an active
        # requirement with nothing to fill (rolls back and answers 409 if it would).
        authoring.assert_no_empty_minor_requirement(db, existing_field.template_id)
    db.commit()
    db.refresh(existing_field)
    return existing_field


def delete_field(db: Session, field_id: int):
    """
    Deletes a template field if it has never been used in a submitted checksheet.

    template_fields.id is referenced by checksheet_value.field_id (nullable=False, no ON DELETE
    CASCADE), so a hard DELETE on a field with real historical values would raise a
    ForeignKeyViolation. Instead, such a field is archived (is_active=False, is_deleted=True,
    deleted_at=now) rather than removed: historical checksheets keep reading it fine via
    ChecksheetValue.field (a direct FK lookup, unaffected by these flags - see
    checksheet_service._serialize_detail), while get_fields_by_template (template editing) and
    checksheet_template_service._compose_fields (new checksheets) both already filter it out.

    Returns None if the field doesn't exist, otherwise {"field_id": int, "archived": bool}.
    """
    field = get_field_by_id(db, field_id)
    if not field:
        return None

    in_use = (
        db.query(ChecksheetValue)
        .filter(ChecksheetValue.field_id == field_id)
        .first() is not None
    )

    template_id = field.template_id
    is_minor = authoring.is_minor_template(field.template)

    # A Minor field that carries printed source provenance is archived, never hard-deleted: its
    # provenance row is evidence of the original performa. Only a manually added one (no provenance)
    # is removed outright, together with its runtime schedule rows.
    if not in_use and is_minor and not authoring.remove_manual_provenance(db, field_id):
        in_use = True

    if not in_use:
        try:
            db.delete(field)
            if is_minor:
                authoring.assert_no_empty_minor_requirement(db, template_id)
            db.commit()
            return {"field_id": field_id, "archived": False}
        except IntegrityError:
            # A checksheet_value row referencing this field was inserted between the check above
            # and the DELETE (race condition) - archive instead of surfacing the raw DB error.
            db.rollback()
            field = get_field_by_id(db, field_id)

    field.is_active = False
    field.is_deleted = True
    field.deleted_at = datetime.now(timezone.utc)
    if is_minor:
        authoring.assert_no_empty_minor_requirement(db, template_id)
    db.commit()

    return {"field_id": field_id, "archived": True}


def serialize_field(db: Session, field: TemplateField) -> dict:
    """A field as the admin editor sees it: the live definition plus, for a Minor template, its
    runtime schedule and its (untouched) source provenance."""
    from app.services.checksheet_template_service import _field_to_dict

    out = _field_to_dict(field)
    out.update({"min_inclusive": field.min_inclusive is not False, "max_inclusive": field.max_inclusive is not False,
                "validation_message": field.validation_message, "retired_options": field.retired_options,
                "revision_of_field_id": field.revision_of_field_id})
    out.update({"template_id": field.template_id, "is_deleted": bool(field.is_deleted),
                "deleted_at": field.deleted_at, "is_source_controlled": field.is_source_controlled,
                "has_checksheet_values": authoring.field_has_values(db, field.id)})
    if authoring.is_minor_template(field.template):
        checkpoint = authoring.checkpoint_for_field(db, field.id)
        if checkpoint is not None:
            variants = [s.schedule_variant for s in checkpoint.schedules]
            ordered = [v for v in authoring.MINOR_RUNTIME_VARIANTS if v in variants]
            out.update({"source_serial_no": checkpoint.source_serial_no,
                        "source_schedule_label": checkpoint.source_schedule_label,
                        "source_page": checkpoint.source_page,
                        "schedule_variants": ordered,
                        "runtime_schedule_label": authoring.runtime_schedule_label(ordered),
                        "is_manually_added": authoring.is_manual_checkpoint(checkpoint)})
        else:
            out["instance_metadata"] = db.query(authoring.MinorInspectionInstanceField.id).filter(
                authoring.MinorInspectionInstanceField.template_field_id == field.id).first() is not None
    return out


# ------------------------------------------------------------------------- Admin customization ==

def revise_field(db: Session, field_id: int, changes: dict) -> TemplateField:
    """Archive an answered field unchanged and replace it (template_field_revision.revise_field)."""
    acknowledged = bool(changes.pop("acknowledge_open_checksheets", False))
    field = get_field_by_id(db, field_id)
    if field is not None and not acknowledged:
        from app.models.checksheet_header import ChecksheetHeader
        from app.services.template_lifecycle_service import OPEN_STATUSES

        open_count = db.query(ChecksheetHeader.id).filter(
            ChecksheetHeader.template_id == field.template_id,
            ChecksheetHeader.status.in_(OPEN_STATUSES)).count()
        if open_count:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "code": "OPEN_CHECKSHEETS_AFFECTED",
                "message": f"{open_count} open checksheet(s) use this template. A revised checkpoint applies to "
                           "them immediately (an open draft must answer the new one if it is required). To leave "
                           "open work untouched, create a new template version instead; otherwise confirm.",
                "open_checksheet_count": open_count})
    if changes.get("loco_models") is not None:
        changes["loco_models"] = _clean_loco_models(changes["loco_models"])
    if changes.get("required_for_loco_models") is not None:
        changes["required_for_loco_models"] = _clean_loco_models(changes["required_for_loco_models"])
    new_field = revision.revise_field(db, field_id, changes)
    db.commit()
    db.refresh(new_field)
    return new_field


def clone_field(db: Session, field_id: int, field_key: str, field_label: str | None = None,
                parent_field_id: int | None = None, schedule_label: str | None = None) -> TemplateField:
    """A new checkpoint copied from an existing one (its definition, never its answers), placed right
    after it. A Minor checkpoint copies its runtime schedule unless another is named; it never copies
    printed provenance - the copy was not printed."""
    source = get_field_by_id(db, field_id)
    if source is None or source.is_deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Field not found")
    template = source.template
    revision.assert_unique_live_key(db, source.template_id, field_key)
    parent = source.parent_field_id if parent_field_id is None else parent_field_id
    _assert_parent_in_template(db, parent, source.template_id)
    clone = TemplateField(template_id=source.template_id, is_active=True, is_deleted=False)
    for attr in revision._COPIED_ATTRIBUTES:
        setattr(clone, attr, getattr(source, attr))
    clone.field_key = field_key.strip()
    clone.field_label = (field_label or f"{source.field_label} (copy)").strip()
    clone.parent_field_id = parent
    revision.assert_valid_configuration(clone)
    db.add(clone)
    db.flush()
    if authoring.is_minor_template(template):
        label = schedule_label
        if label is None:
            checkpoint = authoring.checkpoint_for_field(db, source.id)
            label = authoring.runtime_schedule_label([s.schedule_variant for s in checkpoint.schedules]) if checkpoint else None
        authoring.create_manual_checkpoint(db, template, clone, label)
    template_field_ordering.place_new_field(db, source.template_id, clone, after_field_id=source.id)
    db.commit()
    db.refresh(clone)
    return clone


def change_option(db: Session, field_id: int, option: str, restore: bool) -> TemplateField:
    """Retire an option from future input, or bring a retired one back. Answers are never touched."""
    field = get_field_by_id(db, field_id)
    if field is None or field.is_deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Field not found")
    if authoring._type_value(field.field_type) not in authoring.OPTION_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail={"code": "NOT_AN_OPTION_FIELD", "message": "Only select and radio fields have options."})
    (revision.restore_option if restore else revision.retire_option)(field, option)
    db.commit()
    db.refresh(field)
    return field


def field_history(db: Session, field_id: int) -> list[dict]:
    """The field's revision chain, newest first, with each definition's answer count."""
    from sqlalchemy import func as sa_func

    field = get_field_by_id(db, field_id)
    if field is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Field not found")
    chain = revision.revision_chain(db, field)
    counts = dict(db.query(ChecksheetValue.field_id, sa_func.count(ChecksheetValue.id))
                  .filter(ChecksheetValue.field_id.in_([f.id for f in chain]))
                  .group_by(ChecksheetValue.field_id).all())
    return [{**serialize_field(db, f), "answer_count": counts.get(f.id, 0)} for f in chain]
