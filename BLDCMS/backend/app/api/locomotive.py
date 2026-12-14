from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.request_context import get_request_context
from app.database.database import get_db
from app.models.user import User
from app.schemas.locomotive import (
	LocomotiveCreate,
	LocomotiveModelOption,
	LocomotiveResponse,
	LocomotiveUpdate
)
from app.security.dependencies import get_current_user, require_locomotive_admin, require_locomotive_manager
from app.services.activity_log_service import Action, log_activity
from app.services.locomotive_service import (
	create_locomotive,
	creatable_models,
	delete_locomotive,
	get_all_locomotives,
	get_locomotive,
	set_locomotive_active,
	snapshot,
	update_locomotive
)

router = APIRouter(
	prefix="/locomotives",
	tags=["Locomotives"]
)

SOURCE_APPLICATION = "BL_DASHBOARD"


def audit_locomotive(db: Session, action: str, actor: User, loco_id: int, loco_number: str, *,
		before: Optional[dict], after: Optional[dict], source_application: str, request_id: Optional[str] = None,
		verb: str = "updated") -> None:
	"""One audit shape for every locomotive write: actor id (user_id column), the actor's role and
	section code AT THE TIME, the locomotive number, before/after values, the source application and
	the request id. Timestamp is the activity row's own created_at. No credentials are ever passed."""
	section = getattr(actor, "section", None)
	ctx_request_id = get_request_context().request_id
	log_activity(
		db,
		action,
		user=actor,
		entity_type="locomotive",
		entity_id=loco_id,
		description=f"{actor.employee_id} {verb} locomotive {loco_number}",
		old_value=before,
		new_value=after,
		metadata={
			"loco_number": loco_number,
			"actor_role": actor.role,
			"actor_section_code": getattr(section, "code", None),
			"source_application": source_application,
			"request_id": request_id or (ctx_request_id if ctx_request_id not in (None, "-") else None),
		},
	)


@router.post("/", response_model=LocomotiveResponse)
def add_locomotive(
	loco: LocomotiveCreate,
	db: Session = Depends(get_db),
	current_user: User = Depends(require_locomotive_manager)
):
	new_loco = create_locomotive(db, loco)
	audit_locomotive(db, Action.LOCOMOTIVE_ADDED, current_user, new_loco.id, new_loco.loco_number,
		before=None, after=snapshot(new_loco), source_application=SOURCE_APPLICATION, verb="added")
	return new_loco

@router.get("/", response_model=list[LocomotiveResponse])
def list_locomotives(
	search: Optional[str] = None,
	db: Session = Depends(get_db),
	current_user: User = Depends(get_current_user)
):
	return get_all_locomotives(db, search, current_user)

@router.get("/models", response_model=list[LocomotiveModelOption])
def list_locomotive_models(current_user: User = Depends(require_locomotive_manager)):
	"""The model/technology pairs a record may use - the add/edit form's only choices."""
	return creatable_models()

@router.put("/{loco_id}", response_model=LocomotiveResponse)
def edit_locomotive(
	loco_id: int,
	loco: LocomotiveUpdate,
	db: Session = Depends(get_db),
	current_user: User = Depends(require_locomotive_manager)
):
	updated_loco, before = update_locomotive(db, loco_id, loco, current_user)
	after = snapshot(updated_loco)
	if after != before:
		audit_locomotive(db, Action.LOCOMOTIVE_UPDATED, current_user, updated_loco.id, updated_loco.loco_number,
			before=before, after=after, source_application=SOURCE_APPLICATION)
	return updated_loco

@router.post("/{loco_id}/deactivate", response_model=LocomotiveResponse)
def deactivate_locomotive(loco_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_locomotive_admin)):
	loco, before = set_locomotive_active(db, loco_id, False)
	audit_locomotive(db, Action.LOCOMOTIVE_UPDATED, current_user, loco.id, loco.loco_number,
		before=before, after=snapshot(loco), source_application=SOURCE_APPLICATION, verb="deactivated")
	return loco

@router.post("/{loco_id}/reactivate", response_model=LocomotiveResponse)
def reactivate_locomotive(loco_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_locomotive_admin)):
	loco, before = set_locomotive_active(db, loco_id, True)
	audit_locomotive(db, Action.LOCOMOTIVE_UPDATED, current_user, loco.id, loco.loco_number,
		before=before, after=snapshot(loco), source_application=SOURCE_APPLICATION, verb="reactivated")
	return loco

@router.delete("/{loco_id}")
def remove_locomotive(
	loco_id: int,
	db: Session = Depends(get_db),
	current_user: User = Depends(require_locomotive_admin)
):
	result, before = delete_locomotive(db, loco_id)
	audit_locomotive(db, Action.LOCOMOTIVE_REMOVED, current_user, loco_id, before["loco_number"],
		before=before, after=None, source_application=SOURCE_APPLICATION, verb="removed")
	return result

@router.get("/{loco_number}", response_model=LocomotiveResponse)
def get_one_locomotive(
	loco_number: str,
	db: Session = Depends(get_db),
	current_user: User = Depends(get_current_user)
):
	return get_locomotive(db, loco_number, current_user)
