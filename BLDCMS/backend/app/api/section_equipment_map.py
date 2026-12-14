from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database.database import get_db

from app.models.user import User
from app.schemas.section_equipment_map import (
    SectionEquipmentMapCreate,
    SectionEquipmentMapResponse
)
from app.security.dependencies import get_current_user, require_configuration_admin
from app.services.activity_log_service import Action, log_activity

from app.services.section_equipment_map_service import (
    set_mapping_active_state,
    create_mapping,
    get_all_mappings,
    delete_mapping
)

router = APIRouter(
    prefix="/section-equipment-map",
    tags=["Section Equipment Mapping"]
)


@router.post("/", response_model=SectionEquipmentMapResponse)
def add_mapping(
    mapping: SectionEquipmentMapCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin)
):
    new_mapping = create_mapping(db, mapping)
    log_activity(
        db,
        Action.SECTION_EQUIPMENT_MAPPING_ADDED,
        user=current_user,
        entity_type="section_equipment_map",
        entity_id=new_mapping.id,
        description=f"{current_user.employee_id} mapped equipment {new_mapping.equipment_id} to section {new_mapping.section_id}",
        new_value={"section_id": new_mapping.section_id, "equipment_id": new_mapping.equipment_id},
    )
    return new_mapping


@router.get("/", response_model=list[SectionEquipmentMapResponse])
def list_mappings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return get_all_mappings(db)


@router.delete("/{mapping_id}")
def remove_mapping(
    mapping_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin)
):
    mapping = delete_mapping(db, mapping_id)

    if mapping:
        log_activity(
            db,
            Action.SECTION_EQUIPMENT_MAPPING_REMOVED,
            user=current_user,
            entity_type="section_equipment_map",
            entity_id=mapping_id,
            description=f"{current_user.employee_id} removed section-equipment mapping {mapping_id}",
        )
        return {
            "message": "Mapping deleted successfully"
        }

    return {
        "message": "Mapping not found"
    }



class MappingActiveRequest(BaseModel):
    is_active: bool


@router.patch("/{mapping_id}/active", response_model=SectionEquipmentMapResponse)
def set_mapping_active(
    mapping_id: int,
    payload: MappingActiveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_configuration_admin),
):
    """Switch a section-equipment mapping off (or back on) without deleting it: the equipment leaves
    (or rejoins) that section's NEW Major work list; open visits with a frozen package are unaffected."""
    mapping = set_mapping_active_state(db, mapping_id, payload.is_active)
    log_activity(
        db, Action.SECTION_EQUIPMENT_MAPPING_REMOVED if not payload.is_active else Action.SECTION_EQUIPMENT_MAPPING_ADDED,
        user=current_user, entity_type="section_equipment_map", entity_id=mapping.id,
        description=f"{current_user.employee_id} {'deactivated' if not payload.is_active else 'reactivated'} "
                    f"section-equipment mapping {mapping.id}",
        new_value={"section_id": mapping.section_id, "equipment_id": mapping.equipment_id,
                   "technology": mapping.technology, "is_active": mapping.is_active},
    )
    return mapping
