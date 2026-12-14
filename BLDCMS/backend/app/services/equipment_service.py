from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader

from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.checksheet_template import ChecksheetTemplate
from app.models.user import User
from app.schemas.equipment import EquipmentCreate, EquipmentUpdate
from app.security.section_scope import supervisor_section_id
from app.services.section_equipment_map_service import equipment_code_matches_locomotive_model, normalize_technology


EQUIPMENT_CODE_MAX = 20


def _clean_code(code: str | None) -> str:
    cleaned = (code or "").strip()
    if not cleaned:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail={"code": "EQUIPMENT_CODE_REQUIRED", "message": "Equipment code is required."})
    if len(cleaned) > EQUIPMENT_CODE_MAX:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail={"code": "EQUIPMENT_CODE_TOO_LONG",
                                    "message": f"Equipment code must be at most {EQUIPMENT_CODE_MAX} characters."})
    return cleaned


def _clean_name(name: str | None) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail={"code": "EQUIPMENT_NAME_REQUIRED", "message": "Equipment name is required."})
    return cleaned[:100]


def _assert_code_free(db: Session, code: str, exclude_id: int | None = None) -> None:
    """Codes are unique case-insensitively: 'tmb' and 'TMB' are the same equipment to a person."""
    query = db.query(Equipment).filter(func.lower(Equipment.equipment_code) == code.lower())
    if exclude_id is not None:
        query = query.filter(Equipment.id != exclude_id)
    duplicate = query.first()
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "DUPLICATE_EQUIPMENT_CODE",
                    "message": f"Equipment code '{code}' is already used by {duplicate.equipment_name}."},
        )


def create_equipment(db: Session, equipment: EquipmentCreate):
    code = _clean_code(equipment.equipment_code)
    _assert_code_free(db, code)

    new_equipment = Equipment(
        equipment_code=code,
        equipment_name=_clean_name(equipment.equipment_name),
        description=(equipment.description or "").strip() or None,
    )

    db.add(new_equipment)
    db.commit()
    db.refresh(new_equipment)

    return new_equipment


def get_all_equipment(
    db: Session,
    current_user: User | None = None,
    section_id: int | None = None,
    technology: str | None = None,
    locomotive_id: int | None = None,
):
    query = db.query(Equipment)

    # A Supervisor's own section always wins over any client-supplied section_id (Module 27.5's
    # rule: section scoping is derived from the authenticated user, never trusted from a client
    # param). Technicians/Admins have no server-enforced section, so a caller-supplied section_id
    # (e.g. the Android app's own section, per its profile) is honored as a plain filter.
    scoped_section_id = supervisor_section_id(current_user) if current_user else None
    effective_section_id = scoped_section_id if scoped_section_id is not None else section_id
    normalized_technology = normalize_technology(technology)

    # Module 40: some sections (M4-HR) map more than one equipment record to the same
    # section+technology, distinguished only by Locomotive Model (e.g. "Bogie Frame-1" exists as
    # both a WAG9HC and a WAP-7 equipment record, both technology='3-Phase') - passing
    # locomotive_id resolves which one actually applies via the equipment_code suffix convention.
    # Optional and additive: callers that don't pass it (every existing call site, every other
    # section) see no change in behavior at all.
    loco_model = None
    if locomotive_id is not None:
        locomotive = db.query(Locomotive).filter(Locomotive.id == locomotive_id).first()
        loco_model = locomotive.loco_model if locomotive else None

    if effective_section_id is not None or normalized_technology is not None:
        # Equipment has no section_id/technology of its own - both live on SectionEquipmentMap
        # (see Module 27.5 for section, Module 29.12 for technology). Filtering happens against
        # the database mapping, never a hardcoded equipment list (Module 29.12's requirement).
        mapping_query = db.query(SectionEquipmentMap.equipment_id, SectionEquipmentMap.technology).filter(
            SectionEquipmentMap.is_active == True
        )
        if effective_section_id is not None:
            mapping_query = mapping_query.filter(SectionEquipmentMap.section_id == effective_section_id)

        matching_ids = {
            equipment_id
            for equipment_id, mapped_technology in mapping_query.all()
            if normalized_technology is None or normalize_technology(mapped_technology) == normalized_technology
        }
        query = query.filter(Equipment.id.in_(matching_ids))

    if locomotive_id is not None:
        candidate_equipment = query.all()
        matching_ids = {
            equipment.id for equipment in candidate_equipment
            if equipment_code_matches_locomotive_model(db, equipment, loco_model)
        }
        query = db.query(Equipment).filter(Equipment.id.in_(matching_ids))

    equipment_list = query.all()
    if not equipment_list:
        return []

    technology_map: dict[int, set[str]] = {}

    mapping_rows = db.query(
        SectionEquipmentMap.equipment_id,
        SectionEquipmentMap.technology
    ).distinct().all()

    for equipment_id, technology in mapping_rows:
        if equipment_id is None or technology is None:
            continue
        technology_map.setdefault(equipment_id, set()).add(technology)

    for equipment in equipment_list:
        technologies = technology_map.get(equipment.id, set())
        equipment.used_in = ', '.join(sorted(technologies)) if technologies else 'Not Mapped'

    return equipment_list


def get_equipment(db: Session, equipment_code: str, current_user: User | None = None):

    equipment = db.query(Equipment).filter(
        Equipment.equipment_code == equipment_code
    ).first()

    if not equipment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Equipment not found"
        )

    scoped_section_id = supervisor_section_id(current_user) if current_user else None
    if scoped_section_id is not None:
        mapped = (
            db.query(SectionEquipmentMap)
            .filter(
                SectionEquipmentMap.equipment_id == equipment.id,
                SectionEquipmentMap.section_id == scoped_section_id
            )
            .first()
        )
        if mapped is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    return equipment


def update_equipment(db: Session, equipment_id: int, equipment_update: EquipmentUpdate):
    equipment = db.query(Equipment).filter(Equipment.id == equipment_id).first()

    if not equipment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Equipment not found"
        )

    if equipment_update.equipment_code is not None:
        code = _clean_code(equipment_update.equipment_code)
        if code != equipment.equipment_code:
            _assert_code_free(db, code, exclude_id=equipment_id)
            # The code is not just a label: its model suffix decides which locomotive model a
            # section's equipment resolves for (equipment_code_matches_locomotive_model), and it is
            # printed on every checksheet of that equipment. Once anything refers to it, renaming it
            # would change resolution and history - give it a new display name instead.
            deps = dependencies(db, equipment_id)
            if deps["checksheet_count"] or deps["template_count"] or deps["mapping_count"]:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "EQUIPMENT_CODE_IN_USE",
                            "message": "This equipment is already mapped, templated or used by checksheets, so its "
                                       "code can no longer change. Edit its display name instead.",
                            "dependencies": deps},
                )
            equipment.equipment_code = code
    if equipment_update.equipment_name is not None:
        equipment.equipment_name = _clean_name(equipment_update.equipment_name)
    if equipment_update.description is not None:
        equipment.description = equipment_update.description.strip() or None
    if equipment_update.is_active is not None:
        equipment.is_active = equipment_update.is_active

    db.commit()
    db.refresh(equipment)
    return equipment


def delete_equipment(db: Session, equipment_id: int):
    equipment = db.query(Equipment).filter(Equipment.id == equipment_id).first()

    if not equipment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Equipment not found"
        )

    deps = dependencies(db, equipment_id)
    if deps["checksheet_count"] or deps["template_count"] or deps["mapping_count"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "EQUIPMENT_IN_USE",
                    "message": "Cannot delete this equipment: it is mapped to a section, referenced by a "
                               "template or has checksheets. Deactivate it instead.",
                    "dependencies": deps},
        )
    db.delete(equipment)
    try:
        db.commit()
    except IntegrityError:
        # Equipment referenced by a section-equipment mapping, a checksheet template, or an
        # existing checksheet is genuinely still in use - surface that clearly instead of letting
        # the ForeignKeyViolation propagate as an unhandled 500.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete this equipment: it is still in use (mapped to a section, "
                   "referenced by a template, or has existing checksheets).",
        )
    return {"message": "Equipment deleted successfully"}


# ------------------------------------------------------------------------- Admin management ==

def _get_or_404(db: Session, equipment_id: int) -> Equipment:
    equipment = db.get(Equipment, equipment_id)
    if equipment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Equipment not found")
    return equipment


def dependencies(db: Session, equipment_id: int) -> dict:
    """Everything that refers to an equipment row - shown before it is deactivated or deleted."""
    _get_or_404(db, equipment_id)
    mappings = db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id == equipment_id).all()
    templates = db.query(ChecksheetTemplate).filter(ChecksheetTemplate.equipment_id == equipment_id).all()
    by_status = dict(db.query(ChecksheetHeader.status, func.count(ChecksheetHeader.id))
                     .filter(ChecksheetHeader.equipment_id == equipment_id)
                     .group_by(ChecksheetHeader.status).all())
    open_count = sum(n for st, n in by_status.items() if str(st) in ("DRAFT", "SUBMITTED", "REJECTED", "UNDER_REVIEW"))
    return {
        "equipment_id": equipment_id,
        "mapping_count": len(mappings),
        "active_mapping_count": sum(1 for m in mappings if m.is_active),
        "mappings": [{"id": m.id, "section_id": m.section_id,
                      "section_name": m.section.name if getattr(m, "section", None) else None,
                      "technology": m.technology, "is_active": bool(m.is_active)} for m in mappings],
        "template_count": len(templates),
        "active_template_count": sum(1 for t in templates if t.is_active),
        "templates": [{"id": t.id, "template_code": t.template_code, "version": t.version,
                       "template_name": t.template_name, "is_active": bool(t.is_active)} for t in templates],
        "checksheet_count": sum(by_status.values()),
        "open_checksheet_count": open_count,
        "deletable": not (mappings or templates or by_status),
    }


def deactivate_equipment(db: Session, equipment_id: int) -> dict:
    """Takes the equipment out of NEW work: it is marked inactive and its active section mappings -
    which are what Major resolution actually reads - are switched off. Nothing is deleted; open
    visits whose frozen work package pinned it still finish it, and its checksheets and templates are
    untouched. Returns the mapping ids that were switched off, so a restore can bring back exactly
    those."""
    equipment = _get_or_404(db, equipment_id)
    switched = (db.query(SectionEquipmentMap)
                .filter(SectionEquipmentMap.equipment_id == equipment_id, SectionEquipmentMap.is_active.is_(True))
                .all())
    for mapping in switched:
        mapping.is_active = False
    equipment.is_active = False
    db.commit()
    db.refresh(equipment)
    return {"equipment": equipment, "deactivated_mapping_ids": [m.id for m in switched]}


def restore_equipment(db: Session, equipment_id: int, reactivate_mapping_ids: list[int]) -> dict:
    equipment = _get_or_404(db, equipment_id)
    reactivated = []
    if reactivate_mapping_ids:
        rows = (db.query(SectionEquipmentMap)
                .filter(SectionEquipmentMap.id.in_(reactivate_mapping_ids)).all())
        foreign = sorted({r.id for r in rows if r.equipment_id != equipment_id}
                         | (set(reactivate_mapping_ids) - {r.id for r in rows}))
        if foreign:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail={"code": "MAPPING_NOT_OF_EQUIPMENT",
                                        "message": "Some mappings do not belong to this equipment.",
                                        "mapping_ids": foreign})
        for row in rows:
            row.is_active = True
            reactivated.append(row.id)
    equipment.is_active = True
    db.commit()
    db.refresh(equipment)
    return {"equipment": equipment, "reactivated_mapping_ids": reactivated}


def clone_equipment(db: Session, equipment_id: int, equipment_code: str, equipment_name: str,
                    copy_mappings: bool = True) -> Equipment:
    """A new equipment record with the source's description and (optionally) its section/technology
    mappings, created INACTIVE so it reaches no work list until its own templates exist and an Admin
    switches it on. Templates are not copied: duplicate them explicitly (POST /templates/{id}/duplicate)."""
    source = _get_or_404(db, equipment_id)
    code = _clean_code(equipment_code)
    _assert_code_free(db, code)
    clone = Equipment(equipment_code=code, equipment_name=_clean_name(equipment_name),
                      description=source.description, is_active=False)
    db.add(clone)
    db.flush()
    if copy_mappings:
        for m in db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id == source.id):
            db.add(SectionEquipmentMap(section_id=m.section_id, equipment_id=clone.id, technology=m.technology,
                                       is_active=False))
    db.commit()
    db.refresh(clone)
    return clone


def search_equipment(db: Session, q: str | None = None, status_filter: str | None = None,
                     section_id: int | None = None) -> list[dict]:
    """Admin directory: every equipment (active or not) with its mapping/template/checksheet counts."""
    query = db.query(Equipment)
    if q:
        like = f"%{q.strip().lower()}%"
        query = query.filter(or_(func.lower(Equipment.equipment_code).like(like),
                                 func.lower(Equipment.equipment_name).like(like),
                                 func.lower(func.coalesce(Equipment.description, "")).like(like)))
    if status_filter == "active":
        query = query.filter(Equipment.is_active.is_(True))
    elif status_filter == "inactive":
        query = query.filter(Equipment.is_active.isnot(True))
    if section_id is not None:
        query = query.filter(Equipment.id.in_(db.query(SectionEquipmentMap.equipment_id)
                                              .filter(SectionEquipmentMap.section_id == section_id)))
    rows = query.order_by(Equipment.equipment_name, Equipment.id).all()
    ids = [r.id for r in rows]
    if not ids:
        return []
    maps = dict(db.query(SectionEquipmentMap.equipment_id, func.count(SectionEquipmentMap.id))
                .filter(SectionEquipmentMap.equipment_id.in_(ids), SectionEquipmentMap.is_active.is_(True))
                .group_by(SectionEquipmentMap.equipment_id).all())
    techs: dict[int, set] = {}
    for eid, tech in db.query(SectionEquipmentMap.equipment_id, SectionEquipmentMap.technology).filter(
            SectionEquipmentMap.equipment_id.in_(ids)).distinct():
        if tech:
            techs.setdefault(eid, set()).add(tech)
    tmpls = dict(db.query(ChecksheetTemplate.equipment_id, func.count(ChecksheetTemplate.id))
                 .filter(ChecksheetTemplate.equipment_id.in_(ids)).group_by(ChecksheetTemplate.equipment_id).all())
    sheets = dict(db.query(ChecksheetHeader.equipment_id, func.count(ChecksheetHeader.id))
                  .filter(ChecksheetHeader.equipment_id.in_(ids)).group_by(ChecksheetHeader.equipment_id).all())
    return [{"id": r.id, "equipment_code": r.equipment_code, "equipment_name": r.equipment_name,
             "description": r.description, "is_active": bool(r.is_active),
             "used_in": ", ".join(sorted(techs.get(r.id, ()))) or "Not Mapped",
             "active_mapping_count": maps.get(r.id, 0), "template_count": tmpls.get(r.id, 0),
             "checksheet_count": sheets.get(r.id, 0)} for r in rows]
