"""Admin routes for the Minor Inspection equipment directory.

EVERY ROUTE IS Depends(require_admin). Not get_current_user with a role check in the handler -
require_admin is the project's single admin chokepoint and also applies the admin rate limit, so
using anything else here would quietly opt these routes out of it.

THERE IS NO DELETE ROUTE, deliberately and not as an oversight. A Minor Inspection equipment is
referenced by checksheet_templates and by every checksheet_header ever raised against it; deleting
one would either fail on a foreign key or, worse, succeed against unreferenced rows and leave the
directory inconsistent with the historical record. Deactivation (`is_active = false`) is the
operation on offer: it stops FUTURE requirements being generated and leaves history intact.
GET /{id}/references exists so the UI can show exactly what a delete would have had to destroy.

SECTION CHANGE IS A SEPARATE ROUTE from the general update, because it is the only edit here that
changes which section owes future work and because it must re-home display_order. Giving it its own
verb keeps it out of casual "rename and save" traffic and gives it its own audit action.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.models.user import User
from app.schemas.minor_inspection_equipment import (
    ChangeMinorEquipmentSectionRequest,
    CreateMinorEquipmentRequest,
    MinorEquipmentResponse,
    MinorEquipmentTemplateItem,
    ReorderMinorEquipmentRequest,
    UpdateMinorEquipmentRequest,
)
from app.security.dependencies import require_admin
from app.services import minor_inspection_equipment_service as service

router = APIRouter(
    prefix="/admin/minor-inspection/equipment", tags=["Minor Inspection Equipment Admin"]
)


@router.get("", response_model=list[MinorEquipmentResponse])
def list_minor_equipment(
    section_id: int | None = Query(default=None),
    technology: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=100),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """The whole directory, ordered section -> technology -> display_order.

    Returns INACTIVE equipment too unless asked otherwise: this is the administration page, and
    hiding deactivated rows by default is how they become impossible to reactivate.
    """
    return service.list_equipment(
        db, section_id=section_id, technology=technology, is_active=is_active, search=search
    )


@router.get("/{equipment_id}", response_model=MinorEquipmentResponse)
def get_minor_equipment(
    equipment_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    return service.get_equipment(db, equipment_id)


@router.get("/{equipment_id}/templates", response_model=list[MinorEquipmentTemplateItem])
def get_minor_equipment_templates(
    equipment_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Which performas use this equipment - shown before deactivating or moving it."""
    return service.list_templates_for_equipment(db, equipment_id)


@router.get("/{equipment_id}/references")
def get_minor_equipment_references(
    equipment_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """What a hard delete would destroy. Explains why Deactivate, not Delete, is offered."""
    return service.reference_counts(db, equipment_id)


@router.post("", response_model=MinorEquipmentResponse, status_code=201)
def create_minor_equipment(
    payload: CreateMinorEquipmentRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return service.create_equipment(
        db,
        section_id=payload.section_id,
        technology=payload.technology,
        source_code=payload.source_code,
        name=payload.name,
        display_order=payload.display_order,
        source_code_is_printed=payload.source_code_is_printed,
        loco_models=payload.loco_models,
        current_user=admin,
    )


@router.patch("/{equipment_id}", response_model=MinorEquipmentResponse)
def update_minor_equipment(
    equipment_id: int,
    payload: UpdateMinorEquipmentRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Rename, activate/deactivate, and adjust the model scope.

    `loco_models` is forwarded with an explicit "was it provided" flag taken from
    model_fields_set, because null and omitted mean different things here: an explicit null clears
    the restriction so the equipment applies to every model, while omitting the key must leave the
    existing restriction exactly as it is. Pydantic cannot express that difference in the value
    alone.
    """
    return service.update_equipment(
        db,
        equipment_id,
        name=payload.name,
        is_active=payload.is_active,
        loco_models=payload.loco_models,
        loco_models_provided="loco_models" in payload.model_fields_set,
        current_user=admin,
    )


@router.patch("/{equipment_id}/section", response_model=MinorEquipmentResponse)
def change_minor_equipment_section(
    equipment_id: int,
    payload: ChangeMinorEquipmentSectionRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Move an equipment to another section. FUTURE work only.

    Existing frozen visits keep the section snapshotted on their checksheet rows, and signed
    section sign-offs never move - enforced in minor_inspection_signoff_service, not here.
    """
    return service.change_section(
        db, equipment_id, section_id=payload.section_id, current_user=admin
    )


@router.put("/order", response_model=list[MinorEquipmentResponse])
def reorder_minor_equipment(
    payload: ReorderMinorEquipmentRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Renumber one (section, technology) group from a complete ordered list of its ids."""
    return service.reorder_equipment(
        db,
        section_id=payload.section_id,
        technology=payload.technology,
        ordered_ids=payload.ordered_ids,
        current_user=admin,
    )
