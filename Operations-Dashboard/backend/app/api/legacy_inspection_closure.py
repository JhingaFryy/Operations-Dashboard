"""Admin-only, password re-verified, per-visit legacy Minor Inspection documentation closure
(rules: app/services/legacy_inspection_closure_service.py)."""

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.orm import Session

from app.clients.bldcms import BLDCMSClient
from app.core.dependencies import require_admin
from app.db.models import User
from app.db.session import get_db
from app.services import legacy_inspection_closure_service as closure
from app.services.admin_reauth_service import verify_destructive_action_password
from app.services.bldcms_client import get_bldcms_client

router = APIRouter(prefix="/api/admin/legacy-inspection-closure", tags=["legacy-inspection-closure"])


class LegacyClosureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr
    preview_token: str = Field(min_length=8, max_length=64)
    confirmation: str = Field(max_length=40)
    engineering_approval_reference: str = Field(min_length=3, max_length=200)
    authority_name: str = Field(min_length=3, max_length=120)
    authority_designation: str = Field(min_length=2, max_length=120)
    evidence_reference: str = Field(min_length=5, max_length=500)
    reason: str = Field(min_length=20, max_length=2000)


@router.get("/candidates")
def consolidated_preview(db: Session = Depends(get_db), bldcms_client: BLDCMSClient | None = Depends(get_bldcms_client),
                         _admin: User = Depends(require_admin)):
    """Read-only: every open Minor visit Shed In before the cutoff, with its documentation state and eligibility."""
    rows = closure.candidates(db, bldcms_client)
    return {"cutoff": closure.CUTOFF_LABEL, "total": len(rows), "eligible": sum(r["eligible"] for r in rows), "visits": rows}


@router.get("/{visit_id}")
def preview(visit_id: int, db: Session = Depends(get_db), bldcms_client: BLDCMSClient | None = Depends(get_bldcms_client),
            _admin: User = Depends(require_admin)):
    return closure.evaluate(db, bldcms_client, visit_id)


@router.post("/{visit_id}")
def close(visit_id: int, payload: LegacyClosureRequest = Body(...), db: Session = Depends(get_db),
          bldcms_client: BLDCMSClient | None = Depends(get_bldcms_client), admin: User = Depends(require_admin)):
    actor = verify_destructive_action_password(db, admin, payload.password)
    return closure.close(db, bldcms_client, visit_id, actor=actor, **payload.model_dump(exclude={"password"}))
