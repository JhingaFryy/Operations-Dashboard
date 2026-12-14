from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.models.user import User
from app.schemas.checksheet_template import (
    ChecksheetTemplateCreate,
    ChecksheetTemplateDetailResponse,
    ChecksheetTemplateResponse,
    ChecksheetTemplateUpdate,
    TemplateDuplicateRequest,
    TemplateVersionRequest,
)
from app.security.dependencies import get_current_user, require_configuration_admin, require_template_editor
from app.services import template_lifecycle_service as lifecycle
from app.services import minor_template_authoring as authoring
from app.services.source_controlled_templates import assert_admin_for_source_generated
from app.services.activity_log_service import Action, log_activity
from app.services.checksheet_template_service import (
    create_template,
    get_templates,
    get_template_by_id,
    get_template_detail,
    update_template,
    delete_template,
)

router = APIRouter(
    prefix="/templates",
    tags=["Checksheet Templates"]
)


def _assert_admin_for_unpublished(db: Session, template_id: int, user: User) -> None:
    """Drafts and archived templates are managed through the Admin lifecycle only."""
    template = get_template_by_id(db, template_id)
    if template is not None and lifecycle.display_status(template) in (lifecycle.DRAFT, lifecycle.ARCHIVED) \
            and user.role != "Admin":
        raise HTTPException(status_code=403, detail="Admin access required")


@router.post("/", response_model=ChecksheetTemplateResponse)
def add_template(
    template: ChecksheetTemplateCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_template_editor)
):
    if (template.as_draft or template.minor_inspection_equipment_id is not None) and current_user.role != "Admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    new_template = create_template(db, template)
    new_template.status = lifecycle.display_status(new_template)
    log_activity(
        db,
        Action.TEMPLATE_CREATED,
        user=current_user,
        entity_type="template",
        entity_id=new_template.id,
        description=f"{current_user.employee_id} created template {new_template.template_name} ({new_template.template_code})",
        new_value={"template_code": new_template.template_code, "template_name": new_template.template_name},
    )
    return new_template


@router.get("/", response_model=list[ChecksheetTemplateResponse])
def list_templates(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return get_templates(db, current_user)


@router.get("/{template_id}", response_model=ChecksheetTemplateDetailResponse)
def get_template(
    template_id: int,
    section_id: Optional[int] = None,
    schedule_variant: Optional[str] = None,
    loco_model: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    # section_id is accepted for older Android builds but has no effect: a template always returns
    # ONLY its own fields - no section "common page" or any other template is ever composed in.
    # schedule_variant (Minor Inspection): the visit's REAL variant; only applicable checkpoints are
    # returned for a Minor Inspection equipment template. Ignored for every other template.
    # loco_model (migrations/060): the locomotive actually being worked on. Model-scoped fields of
    # other models are then not returned at all. Omitted (admin view) returns every field.
    template = get_template_detail(
        db, template_id, current_user, section_id=section_id, schedule_variant=schedule_variant,
        loco_model=loco_model,
    )

    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    return template


@router.put("/{template_id}", response_model=ChecksheetTemplateResponse)
def edit_template(
    template_id: int,
    template: ChecksheetTemplateUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_template_editor)
):
    assert_admin_for_source_generated(db, template_id, current_user)
    _assert_admin_for_unpublished(db, template_id, current_user)
    updated_template = update_template(db, template_id, template)
    updated_template.status = lifecycle.display_status(updated_template)
    log_activity(
        db,
        Action.TEMPLATE_UPDATED,
        user=current_user,
        entity_type="template",
        entity_id=updated_template.id,
        description=f"{current_user.employee_id} updated template {updated_template.template_name} ({updated_template.template_code})",
        new_value={"template_code": updated_template.template_code, "template_name": updated_template.template_name},
    )
    return updated_template


@router.delete("/{template_id}")
def remove_template(
    template_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_template_editor)
):
    assert_admin_for_source_generated(db, template_id, current_user)
    _assert_admin_for_unpublished(db, template_id, current_user)
    existing = get_template_by_id(db, template_id)
    if existing is not None:
        # A source-generated template keeps its provenance: deactivate it rather than delete it.
        authoring.assert_template_can_be_deleted(db, existing)
    template = delete_template(db, template_id)

    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    log_activity(
        db,
        Action.TEMPLATE_DELETED,
        user=current_user,
        entity_type="template",
        entity_id=template_id,
        description=f"{current_user.employee_id} deleted template {template_id}",
    )

    return {"message": "Template deleted successfully"}


# ========================================================================== lifecycle (090) ==
# Admin only. See app/services/template_lifecycle_service.py.


def _lifecycle_response(template):
    template.status = lifecycle.display_status(template)
    return template


def _log(db, action, user, template, description, **values):
    log_activity(db, action, user=user, entity_type="template", entity_id=template.id,
                 description=f"{user.employee_id} {description} template {template.template_name} "
                             f"({template.template_code} v{template.version})",
                 new_value={"template_code": template.template_code, "version": template.version,
                            "status": lifecycle.display_status(template), **values})


@router.post("/{template_id}/duplicate", response_model=ChecksheetTemplateResponse)
def duplicate_template(template_id: int, payload: TemplateDuplicateRequest, db: Session = Depends(get_db),
                       current_user: User = Depends(require_configuration_admin)):
    copy = lifecycle.duplicate_template(db, template_id, template_code=payload.template_code,
                                        template_name=payload.template_name,
                                        minor_inspection_equipment_id=payload.minor_inspection_equipment_id)
    _log(db, Action.TEMPLATE_DUPLICATED, current_user, copy, "duplicated", source_template_id=template_id)
    return _lifecycle_response(copy)


@router.post("/{template_id}/versions", response_model=ChecksheetTemplateResponse)
def create_template_version(template_id: int, payload: TemplateVersionRequest | None = None,
                            db: Session = Depends(get_db),
                            current_user: User = Depends(require_configuration_admin)):
    copy = lifecycle.create_version(db, template_id, payload.template_name if payload else None)
    _log(db, Action.TEMPLATE_VERSION_CREATED, current_user, copy, "drafted a new version of",
         previous_version_id=template_id)
    return _lifecycle_response(copy)


@router.get("/{template_id}/validation")
def validate_template(template_id: int, db: Session = Depends(get_db),
                      current_user: User = Depends(require_configuration_admin)):
    return lifecycle.validate_template(db, template_id)


@router.post("/{template_id}/publish", response_model=ChecksheetTemplateResponse)
def publish_template(template_id: int, db: Session = Depends(get_db),
                     current_user: User = Depends(require_configuration_admin)):
    template = lifecycle.publish(db, template_id)
    _log(db, Action.TEMPLATE_PUBLISHED, current_user, template, "published",
         previous_version_id=template.previous_version_id)
    return _lifecycle_response(template)


@router.post("/{template_id}/archive", response_model=ChecksheetTemplateResponse)
def archive_template(template_id: int, db: Session = Depends(get_db),
                     current_user: User = Depends(require_configuration_admin)):
    template = lifecycle.archive(db, template_id)
    _log(db, Action.TEMPLATE_ARCHIVED, current_user, template, "archived")
    return _lifecycle_response(template)


@router.post("/{template_id}/restore", response_model=ChecksheetTemplateResponse)
def restore_template(template_id: int, db: Session = Depends(get_db),
                     current_user: User = Depends(require_configuration_admin)):
    template = lifecycle.restore(db, template_id)
    _log(db, Action.TEMPLATE_RESTORED, current_user, template, "restored")
    return _lifecycle_response(template)


@router.get("/{template_id}/usage")
def template_usage(template_id: int, db: Session = Depends(get_db),
                   current_user: User = Depends(require_configuration_admin)):
    return lifecycle.usage(db, template_id)


@router.get("/{template_id}/compare/{other_template_id}")
def compare_templates(template_id: int, other_template_id: int, db: Session = Depends(get_db),
                      current_user: User = Depends(require_configuration_admin)):
    return lifecycle.compare(db, template_id, other_template_id)


@router.get("/{template_id}/preview")
def preview_template(template_id: int, schedule_variant: Optional[str] = None, loco_model: Optional[str] = None,
                     db: Session = Depends(get_db), current_user: User = Depends(require_configuration_admin)):
    """What a technician's device would receive for this template, for one schedule variant and
    locomotive model, whatever the template's status."""
    return lifecycle.preview(db, template_id, schedule_variant, loco_model)
