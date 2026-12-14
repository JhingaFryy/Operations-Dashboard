"""Checksheet Builder API (/admin/checksheet-builder - under the existing /admin proxy rule, so nginx
and the Vite dev proxy need no change). Admin and Supervisor only; never a Technician or a
planning-section account (require_template_editor). Publishing is Admin only (require_configuration_admin).
A Supervisor's section scope is enforced in app/services/checksheet_builder_service.py from the
authenticated user row."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.models.user import User
from app.schemas.checksheet_builder import (BuilderDocument, BuilderDraftSave, BuilderPublishRequest,
                                           BuilderReturnRequest, BuilderSubmitRequest)
from app.security.dependencies import require_configuration_admin, require_template_editor
from app.services import checksheet_builder_service as builder
from app.services.activity_log_service import log_activity

router = APIRouter(prefix="/admin/checksheet-builder", tags=["Checksheet Builder"])


@router.get("/options")
def builder_options(db: Session = Depends(get_db), user: User = Depends(require_template_editor)):
    return builder.options(db, user)


@router.get("/equipment")
def builder_equipment(q: Optional[str] = None, technology: Optional[str] = None, db: Session = Depends(get_db),
                      user: User = Depends(require_template_editor)):
    return builder.search_equipment(db, user, q, technology)


@router.get("/minor-slots")
def builder_slots(section_id: int, technology: str, db: Session = Depends(get_db),
                  user: User = Depends(require_template_editor)):
    return builder.list_slots(db, user, section_id, technology)


@router.get("/templates")
def builder_templates(q: Optional[str] = None, db: Session = Depends(get_db),
                      user: User = Depends(require_template_editor)):
    return builder.list_source_templates(db, user, q)


@router.get("/templates/{template_id}/document")
def builder_template_document(template_id: int, mode: str = Query("CLONE", pattern="^(CLONE|NEW_VERSION)$"),
                              db: Session = Depends(get_db), user: User = Depends(require_template_editor)):
    return builder.template_as_document(db, user, template_id, mode)


@router.post("/plan")
def builder_plan(document: BuilderDocument, db: Session = Depends(get_db),
                 user: User = Depends(require_template_editor)):
    """Validate an (unsaved) document and list the changes publishing it would make. Writes nothing."""
    return builder.plan(db, user, document)


@router.get("/drafts")
def builder_drafts(include_closed: bool = False, section_id: Optional[int] = None,
                   status: Optional[str] = Query(None, pattern="^(DRAFT|SUBMITTED|RETURNED|PUBLISHED|DISCARDED)$"),
                   db: Session = Depends(get_db), user: User = Depends(require_template_editor)):
    return builder.list_drafts(db, user, include_closed, section_id, status)


@router.post("/drafts")
def builder_create_draft(body: BuilderDraftSave, db: Session = Depends(get_db),
                         user: User = Depends(require_template_editor)):
    return builder.draft_detail(db, builder.save_draft(db, user, body.document, None, None))


@router.get("/drafts/{draft_id}")
def builder_get_draft(draft_id: int, db: Session = Depends(get_db), user: User = Depends(require_template_editor)):
    return builder.draft_detail(db, builder.get_draft_for(db, user, draft_id))


@router.put("/drafts/{draft_id}")
def builder_update_draft(draft_id: int, body: BuilderDraftSave, db: Session = Depends(get_db),
                         user: User = Depends(require_template_editor)):
    return builder.draft_detail(db, builder.save_draft(db, user, body.document, draft_id, body.expected_revision))


@router.post("/drafts/{draft_id}/discard")
def builder_discard_draft(draft_id: int, db: Session = Depends(get_db), user: User = Depends(require_template_editor)):
    return builder.draft_detail(db, builder.discard_draft(db, user, draft_id))


@router.post("/drafts/{draft_id}/submit")
def builder_submit_draft(draft_id: int, body: BuilderSubmitRequest, db: Session = Depends(get_db),
                         user: User = Depends(require_template_editor)):
    """Ask an Admin to review the draft. Writes no configuration."""
    return builder.draft_detail(db, builder.submit_draft(db, user, draft_id, body.expected_revision))


@router.post("/drafts/{draft_id}/return")
def builder_return_draft(draft_id: int, body: BuilderReturnRequest, db: Session = Depends(get_db),
                         user: User = Depends(require_configuration_admin)):
    """Admin only: send the draft back to its section for correction, with a note."""
    return builder.draft_detail(db, builder.return_draft(db, user, draft_id, body.expected_revision, body.note))


@router.get("/drafts/{draft_id}/plan")
def builder_draft_plan(draft_id: int, db: Session = Depends(get_db), user: User = Depends(require_template_editor)):
    draft = builder.get_draft_for(db, user, draft_id)
    return {"revision": draft.revision, **builder.plan(db, user, BuilderDocument.model_validate(draft.payload))}


@router.post("/drafts/{draft_id}/publish")
def builder_publish(draft_id: int, body: BuilderPublishRequest, db: Session = Depends(get_db),
                    user: User = Depends(require_configuration_admin)):
    try:
        return builder.publish(db, user, draft_id, body.expected_revision)
    except HTTPException as exc:
        # The publish transaction is already rolled back; record the refusal separately (best effort).
        log_activity(db, "BUILDER_PUBLISH_REFUSED", user=user, entity_type="checksheet_builder_draft",
                     entity_id=draft_id, description=f"{user.employee_id} could not publish builder draft {draft_id}",
                     metadata={"status": exc.status_code, "detail": exc.detail if isinstance(exc.detail, dict) else
                               {"message": str(exc.detail)}})
        raise
