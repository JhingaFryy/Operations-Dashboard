from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.services import template_field_ordering
from app.models.user import User
from app.schemas.template_field import (
    TemplateFieldClone,
    TemplateFieldCreate,
    TemplateFieldOptionChange,
    TemplateFieldResponse,
    TemplateFieldRevise,
    TemplateFieldUpdate
)
from app.security.dependencies import get_current_user, require_configuration_admin
from app.services.source_controlled_templates import assert_admin_for_source_generated
from app.services.activity_log_service import Action, log_activity
from app.services.template_field_service import (
    create_field,
    get_fields_by_template,
    get_field_by_id,
    update_field,
    delete_field,
    serialize_field,
    revise_field,
    clone_field,
    change_option,
    field_history,
)

router = APIRouter(
    prefix="/template-fields",
    tags=["Template Fields"]
)


@router.post("/", response_model=TemplateFieldResponse)
def add_field(
    field: TemplateFieldCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin)
):
    # Source-generated (Minor) templates are editable - by Admins, like every template-management
    # screen. Other templates keep their existing permissions.
    assert_admin_for_source_generated(db, field.template_id, current_user)
    new_field = create_field(db, field)
    log_activity(
        db,
        Action.TEMPLATE_FIELD_ADDED,
        user=current_user,
        entity_type="template_field",
        entity_id=new_field.id,
        description=f"{current_user.employee_id} added template field {new_field.field_label} to template {new_field.template_id}",
        new_value={"template_id": new_field.template_id, "field_label": new_field.field_label},
    )
    return serialize_field(db, new_field)


@router.get("/{template_id}", response_model=list[TemplateFieldResponse])
def list_fields(
    template_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return [serialize_field(db, f) for f in get_fields_by_template(db, template_id)]


@router.put("/{field_id}", response_model=TemplateFieldResponse)
def edit_field(
    field_id: int,
    field: TemplateFieldUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin)
):
    existing = get_field_by_id(db, field_id)
    assert_admin_for_source_generated(db, existing.template_id if existing else None, current_user)
    updated = update_field(db, field_id, field)
    if not updated:
        raise HTTPException(status_code=404, detail="Field not found")
    log_activity(
        db,
        Action.TEMPLATE_FIELD_UPDATED,
        user=current_user,
        entity_type="template_field",
        entity_id=updated.id,
        description=f"{current_user.employee_id} updated template field {updated.field_label}",
        new_value={"template_id": updated.template_id, "field_label": updated.field_label,
                   "field_type": updated.field_type, "is_active": updated.is_active},
    )
    return serialize_field(db, updated)


@router.delete("/{field_id}")
def remove_field(
    field_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin)
):
    existing = get_field_by_id(db, field_id)
    assert_admin_for_source_generated(db, existing.template_id if existing else None, current_user)
    result = delete_field(db, field_id)

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Field not found"
        )

    log_activity(
        db,
        Action.TEMPLATE_FIELD_REMOVED,
        user=current_user,
        entity_type="template_field",
        entity_id=field_id,
        description=f"{current_user.employee_id} removed template field {field_id}",
        new_value={"archived": result["archived"]},
    )

    if result["archived"]:
        return {
            "message": (
                "This template field has already been used in submitted checksheets and "
                "cannot be permanently deleted. It has been archived instead."
            ),
            "archived": True
        }

    return {
        "message": "Field deleted successfully",
        "archived": False
    }

# ============================================================================ position management ==

class FieldPositionRequest(BaseModel):
    """Where a field should sit, expressed as an INTENT rather than a number.

    Exactly one of these is given. The backend computes every display_order itself, so an Admin
    inserting at position 7 never renumbers 8..300 by hand.
    """

    before_field_id: int | None = None
    after_field_id: int | None = None
    to_top: bool = False
    to_bottom: bool = False


class FieldOrderRequest(BaseModel):
    """A complete new order: every field of the template, exactly once (drag and drop sends this)."""

    field_ids: list[int]


@router.patch("/{field_id}/position", response_model=list[TemplateFieldResponse])
def move_field_position(
    field_id: int,
    payload: FieldPositionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin),
):
    field = get_field_by_id(db, field_id)
    if field is None:
        raise HTTPException(status_code=404, detail="Template field not found")
    assert_admin_for_source_generated(db, field.template_id, current_user)
    template_field_ordering.move_field(
        db, field.template_id, field_id,
        before_field_id=payload.before_field_id, after_field_id=payload.after_field_id,
        to_top=payload.to_top, to_bottom=payload.to_bottom,
    )
    db.commit()
    log_activity(
        db, Action.TEMPLATE_FIELD_UPDATED, user=current_user, entity_type="template_field",
        entity_id=field_id,
        description=f"{current_user.employee_id} moved template field {field_id} in template {field.template_id}",
        new_value={"template_id": field.template_id, "position": payload.dict()},
    )
    return [serialize_field(db, f) for f in template_field_ordering.ordered_fields(db, field.template_id)]


@router.put("/template/{template_id}/order", response_model=list[TemplateFieldResponse])
def set_field_order(
    template_id: int,
    payload: FieldOrderRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin),
):
    assert_admin_for_source_generated(db, template_id, current_user)
    template_field_ordering.reorder(db, template_id, payload.field_ids)
    db.commit()
    log_activity(
        db, Action.TEMPLATE_FIELD_UPDATED, user=current_user, entity_type="checksheet_template",
        entity_id=template_id,
        description=f"{current_user.employee_id} reordered the fields of template {template_id}",
        new_value={"template_id": template_id, "field_count": len(payload.field_ids)},
    )
    return [serialize_field(db, f) for f in template_field_ordering.ordered_fields(db, template_id)]


# ======================================================================= Admin customization ==
# migrations/090. All Admin-only; see app/services/template_field_revision.py for the rules.


@router.post("/{field_id}/revise", response_model=TemplateFieldResponse)
def revise_template_field(
    field_id: int,
    payload: TemplateFieldRevise,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin),
):
    """Change an answered field's format or meaning: the current definition is archived WITH its
    answers and a new one replaces it for future checksheets."""
    existing = get_field_by_id(db, field_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Field not found")
    before = {"field_type": existing.field_type, "field_label": existing.field_label, "unit": existing.unit,
              "min_value": existing.min_value, "max_value": existing.max_value}
    new_field = revise_field(db, field_id, payload.model_dump(exclude_unset=True))
    log_activity(
        db, Action.TEMPLATE_FIELD_REVISED, user=current_user, entity_type="template_field", entity_id=new_field.id,
        description=f"{current_user.employee_id} revised template field {field_id} as {new_field.id}",
        old_value={"field_id": field_id, **before},
        new_value={"field_id": new_field.id, "template_id": new_field.template_id, "field_type": new_field.field_type,
                   "field_label": new_field.field_label, "unit": new_field.unit,
                   "min_value": new_field.min_value, "max_value": new_field.max_value},
    )
    return serialize_field(db, new_field)


@router.post("/{field_id}/clone", response_model=TemplateFieldResponse)
def clone_template_field(
    field_id: int,
    payload: TemplateFieldClone,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin),
):
    clone = clone_field(db, field_id, payload.field_key, payload.field_label, payload.parent_field_id,
                        payload.schedule_label)
    log_activity(
        db, Action.TEMPLATE_FIELD_ADDED, user=current_user, entity_type="template_field", entity_id=clone.id,
        description=f"{current_user.employee_id} cloned template field {field_id} as {clone.id}",
        new_value={"template_id": clone.template_id, "field_label": clone.field_label, "cloned_from": field_id},
    )
    return serialize_field(db, clone)


def _option_route(field_id: int, payload: TemplateFieldOptionChange, db: Session, current_user: User, restore: bool):
    field = change_option(db, field_id, payload.option, restore)
    log_activity(
        db, Action.TEMPLATE_FIELD_UPDATED, user=current_user, entity_type="template_field", entity_id=field.id,
        description=f"{current_user.employee_id} {'restored' if restore else 'retired'} an option of template field {field.id}",
        new_value={"template_id": field.template_id, "options": field.options, "retired_options": field.retired_options},
    )
    return serialize_field(db, field)


@router.post("/{field_id}/options/retire", response_model=TemplateFieldResponse)
def retire_field_option(field_id: int, payload: TemplateFieldOptionChange, db: Session = Depends(get_db),
                        current_user: User = Depends(require_configuration_admin)):
    """Withdraw one dropdown option from future input. Answers that chose it keep it exactly."""
    return _option_route(field_id, payload, db, current_user, restore=False)


@router.post("/{field_id}/options/restore", response_model=TemplateFieldResponse)
def restore_field_option(field_id: int, payload: TemplateFieldOptionChange, db: Session = Depends(get_db),
                         current_user: User = Depends(require_configuration_admin)):
    return _option_route(field_id, payload, db, current_user, restore=True)


@router.get("/{field_id}/history")
def get_field_history(field_id: int, db: Session = Depends(get_db),
                      current_user: User = Depends(require_configuration_admin)):
    """The field's revision chain, newest first, with each definition's saved-answer count."""
    return field_history(db, field_id)
