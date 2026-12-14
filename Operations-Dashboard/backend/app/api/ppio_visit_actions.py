"""PPIO Phase 3: audited shed-visit cancellation and guarded deletion (PPIO only; see the service)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db.models import User
from app.db.session import get_db
from app.services import ppio_visit_cancellation_service as svc

router = APIRouter(prefix="/api/planning/visits", tags=["ppio-visit-actions"])


class CancelVisitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=10, max_length=2000)


class DeleteEmptyVisitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=10, max_length=2000)
    confirmation: str = Field(min_length=1, max_length=40)


@router.get("/{visit_id}/cancellation-preview")
def cancellation_preview(visit_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return svc.preview(db, visit_id, user)


@router.post("/{visit_id}/cancel")
def cancel_visit(visit_id: int, payload: CancelVisitRequest = Body(...), db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)) -> dict:
    row = svc.cancel_visit(db, visit_id, actor=user, reason=payload.reason)
    out = svc.action_out(row)
    db.commit()
    return out


@router.post("/{visit_id}/delete-empty")
def delete_empty_visit(visit_id: int, payload: DeleteEmptyVisitRequest = Body(...), db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)) -> dict:
    row = svc.delete_visit(db, visit_id, actor=user, reason=payload.reason, confirmation=payload.confirmation)
    out = svc.action_out(row)
    db.commit()
    return out
