from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.database import get_db

from app.schemas.equipment import (
    EquipmentClone,
    EquipmentCreate,
    EquipmentResponse,
    EquipmentRestore,
    EquipmentUpdate
)
from app.services import equipment_service

from app.services.equipment_service import (
    create_equipment,
    delete_equipment,
    get_all_equipment,
    get_equipment,
    update_equipment
)
from app.security.dependencies import get_current_user, require_admin
from app.models.user import User
from app.services.activity_log_service import Action, log_activity

router = APIRouter(
    prefix="/equipment",
    tags=["Equipment"]
)


@router.post("/", response_model=EquipmentResponse)
def add_equipment(
    equipment: EquipmentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    new_equipment = create_equipment(db, equipment)
    log_activity(
        db,
        Action.EQUIPMENT_ADDED,
        user=current_user,
        entity_type="equipment",
        entity_id=new_equipment.id,
        description=f"{current_user.employee_id} added equipment {new_equipment.equipment_name} ({new_equipment.equipment_code})",
        new_value={"equipment_code": new_equipment.equipment_code, "equipment_name": new_equipment.equipment_name,
                   "description": new_equipment.description},
    )
    return new_equipment


@router.get("/", response_model=list[EquipmentResponse])
def list_equipment(
    section_id: int | None = None,
    technology: str | None = None,
    locomotive_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return get_all_equipment(db, current_user, section_id=section_id, technology=technology,
                              locomotive_id=locomotive_id)


@router.put("/{equipment_id}", response_model=EquipmentResponse)
def edit_equipment(
    equipment_id: int,
    equipment: EquipmentUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    updated_equipment = update_equipment(db, equipment_id, equipment)
    log_activity(
        db,
        Action.EQUIPMENT_UPDATED,
        user=current_user,
        entity_type="equipment",
        entity_id=updated_equipment.id,
        description=f"{current_user.employee_id} updated equipment {updated_equipment.equipment_name} ({updated_equipment.equipment_code})",
        new_value={"equipment_code": updated_equipment.equipment_code, "equipment_name": updated_equipment.equipment_name,
                   "description": updated_equipment.description, "is_active": updated_equipment.is_active},
    )
    return updated_equipment


@router.delete("/{equipment_id}")
def remove_equipment(
    equipment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    result = delete_equipment(db, equipment_id)
    log_activity(
        db,
        Action.EQUIPMENT_REMOVED,
        user=current_user,
        entity_type="equipment",
        entity_id=equipment_id,
        description=f"{current_user.employee_id} removed equipment {equipment_id}",
    )
    return result


@router.get("/admin/directory")
def equipment_directory(
    q: str | None = None,
    status: str | None = None,
    section_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Admin directory: search/filter every equipment (active or not) with its mapping, template and
    checksheet counts. status: 'active' | 'inactive' | omitted for all."""
    return equipment_service.search_equipment(db, q=q, status_filter=status, section_id=section_id)


@router.get("/admin/{equipment_id}/dependencies")
def equipment_dependencies(equipment_id: int, db: Session = Depends(get_db),
                           current_user: User = Depends(require_admin)):
    """Everything that refers to this equipment - shown before deactivating or deleting it."""
    return equipment_service.dependencies(db, equipment_id)


@router.post("/admin/{equipment_id}/deactivate")
def deactivate_equipment(equipment_id: int, db: Session = Depends(get_db),
                         current_user: User = Depends(require_admin)):
    result = equipment_service.deactivate_equipment(db, equipment_id)
    equipment = result["equipment"]
    log_activity(
        db, Action.EQUIPMENT_DEACTIVATED, user=current_user, entity_type="equipment", entity_id=equipment.id,
        description=f"{current_user.employee_id} deactivated equipment {equipment.equipment_name} ({equipment.equipment_code})",
        new_value={"deactivated_mapping_ids": result["deactivated_mapping_ids"]},
    )
    return {"equipment": EquipmentResponse.model_validate(equipment),
            "deactivated_mapping_ids": result["deactivated_mapping_ids"]}


@router.post("/admin/{equipment_id}/restore")
def restore_equipment(equipment_id: int, payload: EquipmentRestore, db: Session = Depends(get_db),
                      current_user: User = Depends(require_admin)):
    result = equipment_service.restore_equipment(db, equipment_id, payload.reactivate_mapping_ids)
    equipment = result["equipment"]
    log_activity(
        db, Action.EQUIPMENT_RESTORED, user=current_user, entity_type="equipment", entity_id=equipment.id,
        description=f"{current_user.employee_id} restored equipment {equipment.equipment_name} ({equipment.equipment_code})",
        new_value={"reactivated_mapping_ids": result["reactivated_mapping_ids"]},
    )
    return {"equipment": EquipmentResponse.model_validate(equipment),
            "reactivated_mapping_ids": result["reactivated_mapping_ids"]}


@router.post("/admin/{equipment_id}/clone", response_model=EquipmentResponse)
def clone_equipment(equipment_id: int, payload: EquipmentClone, db: Session = Depends(get_db),
                    current_user: User = Depends(require_admin)):
    clone = equipment_service.clone_equipment(db, equipment_id, payload.equipment_code, payload.equipment_name,
                                              payload.copy_mappings)
    log_activity(
        db, Action.EQUIPMENT_CLONED, user=current_user, entity_type="equipment", entity_id=clone.id,
        description=f"{current_user.employee_id} cloned equipment {equipment_id} as {clone.equipment_name} ({clone.equipment_code})",
        new_value={"source_equipment_id": equipment_id, "copy_mappings": payload.copy_mappings},
    )
    return clone


@router.get("/{equipment_code}", response_model=EquipmentResponse)
def get_one_equipment(
    equipment_code: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return get_equipment(db, equipment_code, current_user)

