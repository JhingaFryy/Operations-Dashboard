from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.models.user import User
from app.schemas.checksheet_template_applicability import (
    ApplicabilityBulkRequest,
    ApplicabilityBulkResponse,
    ApplicabilityConfigResponse,
    ChecksheetTemplateApplicabilityCreate,
    ChecksheetTemplateApplicabilityResponse,
    ChecksheetTemplateApplicabilityUpdate,
    ResolvedApplicableTemplate,
)
from app.security.dependencies import get_current_user, require_admin
from app.services.activity_log_service import Action, log_activity
from app.services.checksheet_template_applicability_service import (
    bulk_update_applicability,
    create_applicability,
    get_applicability_config,
    group_signature,
    deactivate_applicability,
    list_applicability,
    resolve_applicable_templates,
    update_applicability,
)

# Unlike /templates (soft-gated - see app/api/checksheet_template.py), every mutating route here
# is Admin-gated via Depends(require_admin) at the route layer itself, per the Phase 2 brief:
# this must be backend-enforced, not left to "the frontend doesn't show it".
router = APIRouter(
    prefix="/admin/checksheet-applicability",
    tags=["Checksheet Template Applicability"],
)

# Separate router: the resolver is read-only and meant to be callable by any authenticated actor
# (including future internal application logic, e.g. Android's own checksheet-creation flow
# eventually asking "what's required here"), not Admin-only like the CRUD above.
resolver_router = APIRouter(
    prefix="/checksheet-applicability",
    tags=["Checksheet Template Applicability"],
)


@router.post("/", response_model=ChecksheetTemplateApplicabilityResponse)
def add_applicability(
    payload: ChecksheetTemplateApplicabilityCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    row = create_applicability(db, payload)
    log_activity(
        db,
        Action.APPLICABILITY_CREATED,
        user=current_user,
        entity_type="checksheet_template_applicability",
        entity_id=row.id,
        description=(
            f"{current_user.employee_id} mapped template {row.template_id} to "
            f"{row.schedule_family}/{row.schedule_variant}/{row.workflow_stage_type} "
            f"(required={row.is_required})"
        ),
        new_value={
            "template_id": row.template_id,
            "schedule_family": row.schedule_family,
            "schedule_variant": row.schedule_variant,
            "workflow_stage_type": row.workflow_stage_type,
            "is_required": row.is_required,
        },
    )
    return row


@router.get("/config", response_model=ApplicabilityConfigResponse)
def get_applicability_config_route(
    template_id: int,
    workflow_stage_type: str,
    schedule_family: str = "MINOR",
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Every variant row of one (template, family, stage) plus its signature - the multi-variant editor's state."""
    rows, signature = get_applicability_config(db, template_id, schedule_family, workflow_stage_type)
    return ApplicabilityConfigResponse(template_id=template_id, schedule_family=schedule_family,
                                       workflow_stage_type=workflow_stage_type, mappings=rows, signature=signature)


VERBS = {"CREATE": "mapped", "REACTIVATE": "reactivated", "UPDATE": "updated", "DEACTIVATE": "deactivated"}


@router.post("/bulk", response_model=ApplicabilityBulkResponse)
def bulk_applicability(
    payload: ApplicabilityBulkRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Save the selected Minor schedule variants of one (template, family, stage) together - one
    transaction, per-variant rows kept (ids preserved), removals and open-visit impact confirmed."""
    rows, changes, removals, impact, applied, batch_id, problems = bulk_update_applicability(db, payload)
    if applied:
        action_for = {"CREATE": Action.APPLICABILITY_CREATED, "REACTIVATE": Action.APPLICABILITY_UPDATED,
                      "UPDATE": Action.APPLICABILITY_UPDATED, "DEACTIVATE": Action.APPLICABILITY_DEACTIVATED}
        for change in changes:
            if change.action == "UNCHANGED":
                continue
            log_activity(
                db,
                action_for[change.action],
                user=current_user,
                entity_type="checksheet_template_applicability",
                entity_id=change.applicability_id,
                description=(
                    f"{current_user.employee_id} {VERBS[change.action]} applicability of template {payload.template_id} "
                    f"for {payload.schedule_family}/{change.schedule_variant}/{payload.workflow_stage_type} "
                    f"(required={(change.after or {}).get('is_required')}, bulk)"
                ),
                old_value=change.before,
                new_value={**(change.after or {}), "template_id": payload.template_id, "schedule_family": payload.schedule_family,
                           "schedule_variant": change.schedule_variant, "workflow_stage_type": payload.workflow_stage_type},
                metadata={"bulk_batch_id": batch_id, "bulk_action": change.action,
                          "open_visits_unfrozen": impact.unfrozen_open_visits, "open_visits_frozen": impact.frozen_open_visits},
            )
    return ApplicabilityBulkResponse(
        template_id=payload.template_id, schedule_family=payload.schedule_family,
        workflow_stage_type=payload.workflow_stage_type, dry_run=payload.dry_run, applied=applied, changes=changes,
        removals_needing_confirmation=removals, open_visits=impact, problems=problems, mappings=rows, signature=group_signature(rows),
    )


@router.get("/", response_model=list[ChecksheetTemplateApplicabilityResponse])
def get_applicability_list(
    template_id: Optional[int] = None,
    schedule_family: Optional[str] = None,
    schedule_variant: Optional[str] = None,
    workflow_stage_type: Optional[str] = None,
    is_active: Optional[bool] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    return list_applicability(
        db,
        template_id=template_id,
        schedule_family=schedule_family,
        schedule_variant=schedule_variant,
        workflow_stage_type=workflow_stage_type,
        is_active=is_active,
    )


@router.put("/{applicability_id}", response_model=ChecksheetTemplateApplicabilityResponse)
def edit_applicability(
    applicability_id: int,
    payload: ChecksheetTemplateApplicabilityUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    row = update_applicability(db, applicability_id, payload)
    log_activity(
        db,
        Action.APPLICABILITY_UPDATED,
        user=current_user,
        entity_type="checksheet_template_applicability",
        entity_id=row.id,
        description=f"{current_user.employee_id} updated applicability mapping {row.id}",
        new_value={"is_required": row.is_required, "is_active": row.is_active},
    )
    return row


@router.delete("/{applicability_id}", response_model=ChecksheetTemplateApplicabilityResponse)
def remove_applicability(
    applicability_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    # Soft-deactivate, not a hard delete - see the service function's docstring.
    row = deactivate_applicability(db, applicability_id)
    log_activity(
        db,
        Action.APPLICABILITY_DEACTIVATED,
        user=current_user,
        entity_type="checksheet_template_applicability",
        entity_id=row.id,
        description=f"{current_user.employee_id} deactivated applicability mapping {row.id}",
    )
    return row


@resolver_router.get("/resolve", response_model=list[ResolvedApplicableTemplate])
def resolve(
    technology: str = Query(...),
    schedule_family: str = Query(...),
    schedule_variant: str = Query(...),
    workflow_stage_type: str = Query(...),
    db: Session = Depends(get_db),
    loco_model: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    rows = resolve_applicable_templates(
        db,
        technology=technology,
        schedule_family=schedule_family,
        schedule_variant=schedule_variant,
        workflow_stage_type=workflow_stage_type,
        loco_model=loco_model,
    )
    return [
        ResolvedApplicableTemplate(
            applicability_id=row.id,
            template_id=row.template.id,
            template_code=row.template.template_code,
            template_name=row.template.template_name,
            version=row.template.version,
            equipment_id=row.template.equipment_id,
            section_id=row.template.section_id,
            technology=row.template.technology,
            is_required=row.is_required,
        )
        for row in rows
    ]
