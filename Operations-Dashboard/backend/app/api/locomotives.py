from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.clients.bldcms import BLDCMSClient
from app.core.authz import require_locomotive_manager, require_operations_user
from app.db.models import User
from app.db.session import get_db
from app.schemas.locomotives import LocomotiveModelOption, LocomotiveOut
from app.services import locomotive_service
from app.services.bldcms_client import get_bldcms_client

router = APIRouter(
    prefix="/api/locomotives", tags=["locomotives"], dependencies=[Depends(require_operations_user)]
)


class LocomotiveCreateIn(BaseModel):
    loco_number: str = Field(..., min_length=1, max_length=20)
    loco_model: str = Field(..., min_length=1, max_length=20)
    technology: str | None = None


@router.get("/search", response_model=list[LocomotiveOut])
def search_locomotives(
    q: str = Query(..., min_length=1),
    limit: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
):
    """Active locomotives from the rdcms locomotive master (see app/services/locomotive_service.py)."""
    return locomotive_service.search_locomotives(db, query=q, limit=limit)


@router.get("/models", response_model=list[LocomotiveModelOption])
def list_locomotive_models(
    current_user: User = Depends(require_locomotive_manager),
    bldcms: BLDCMSClient | None = Depends(get_bldcms_client),
):
    """Model/technology pairs the Add Locomotive form may offer - BL-DCMS's canonical list."""
    return locomotive_service.creatable_models(bldcms)


@router.post("", response_model=LocomotiveOut)
def add_locomotive(
    payload: LocomotiveCreateIn,
    current_user: User = Depends(require_locomotive_manager),
    db: Session = Depends(get_db),
    bldcms: BLDCMSClient | None = Depends(get_bldcms_client),
):
    """Add a locomotive to the master (Admin, SHIFT/PPIO Supervisors). Creates NO shed visit - the
    new active locomotive simply becomes searchable and selectable for a normal Shed In."""
    return locomotive_service.add_locomotive(
        db, bldcms, current_user, loco_number=payload.loco_number, loco_model=payload.loco_model,
        technology=payload.technology,
    )


@router.get("/{loco_number}", response_model=LocomotiveOut)
def get_locomotive(loco_number: str, db: Session = Depends(get_db)):
    return locomotive_service.get_locomotive(db, loco_number)
