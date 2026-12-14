"""Admin management of Minor Inspection equipment.

SCOPE. This is the Minor Inspection directory only - `minor_inspection_equipment`, the table
migration 028 introduced. It is deliberately NOT the generic BL `equipment` table, not Operations
Dashboard's equipment master, and not Loco Master's equipment_nodes. Minor Inspection carries its
own equipment identity because its requirements are per (section, technology) performa slots, and
nothing here reaches across that boundary.

WHAT THE SCHEMA ALLOWS, AND WHAT IT THEREFORE OFFERS. `section_id` is a single NOT NULL column, so
an equipment belongs to exactly ONE section - there is no junction table and this module does not
invent one. There is no `description` column, so the admin form has no description field. The
columns that exist are the columns that are editable.

TWO UNIQUE CONSTRAINTS SHAPE EVERYTHING HERE, both scoped by section AND technology:

    uq_minor_inspection_equipment_code  (section_id, technology, source_code)
    uq_minor_inspection_equipment_order (section_id, technology, display_order)

The second is why a section change is never just an UPDATE of section_id: the equipment's
position almost always collides with whatever already occupies it in the destination. And why
reordering within a section is two-phase.

HISTORICAL OWNERSHIP IS NOT THIS TABLE'S JOB. A visit's section ownership is snapshotted on
checksheet_header.section_id when the checksheet is created, and
minor_inspection_signoff_service._requirement_section_id reads that snapshot in preference to
this row. So moving an equipment affects FUTURE work packages and unstarted requirements only;
frozen visits and signed sign-offs keep what they had.
"""

import logging
import re

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.minor_inspection import (
    MINOR_INSPECTION_TECHNOLOGIES,
    SOURCE_CODE_PATTERN,
    MinorInspectionEquipment,
    canonical_loco_model,
)
from app.models.section import Section
from app.models.user import User
from app.services.activity_log_service import Action, log_activity

logger = logging.getLogger(__name__)

#: Reordering moves rows through here first. The offset exceeds any real display_order by orders
#: of magnitude, so the staging UPDATE can never collide with the values it is leaving behind -
#: which matters because uq_minor_inspection_equipment_order is checked per row, not deferred.
_STAGING_OFFSET = 1_000_000


def _get_or_404(db: Session, equipment_id: int) -> MinorInspectionEquipment:
    equipment = db.get(MinorInspectionEquipment, equipment_id)
    if equipment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Minor Inspection equipment not found"
        )
    return equipment


def _bad_request(code: str, message: str, http_status: int = 400) -> HTTPException:
    return HTTPException(status_code=http_status, detail={"code": code, "message": message})


def _validate_section(db: Session, section_id: int) -> Section:
    section = db.get(Section, section_id)
    if section is None:
        raise _bad_request("SECTION_NOT_FOUND", "That section does not exist.")
    return section


def _validate_technology(technology: str) -> str:
    if technology not in MINOR_INSPECTION_TECHNOLOGIES:
        raise _bad_request(
            "INVALID_TECHNOLOGY",
            f"Technology must be one of {', '.join(MINOR_INSPECTION_TECHNOLOGIES)}.",
        )
    return technology


def _clean_name(name: str | None) -> str:
    cleaned = " ".join((name or "").split())
    if not cleaned:
        raise _bad_request("NAME_REQUIRED", "Equipment name must not be blank.")
    return cleaned


def _clean_code(code: str | None) -> str:
    cleaned = (code or "").strip().upper()
    if not cleaned:
        raise _bad_request("CODE_REQUIRED", "Equipment code must not be blank.")
    if not re.match(SOURCE_CODE_PATTERN, cleaned):
        raise _bad_request(
            "INVALID_CODE",
            "Equipment code must start with a letter and use only A-Z, 0-9 and underscore "
            "(up to 40 characters).",
        )
    return cleaned


def _clean_loco_models(models: list[str] | None) -> list[str] | None:
    """Canonicalize a model scope, or None for "every model of this technology".

    Must go through canonical_loco_model, the same normalization the matching side uses
    (MinorInspectionEquipment.applies_to_loco_model): a row scoped to the literal "WAP-7" would
    match NOTHING, because a locomotive's model is canonicalized to "WAP7" before comparison.
    Storing an uncanonicalized value therefore silently produces equipment that never applies.

    An empty list is None, not []: chk_minor_inspection_equipment_loco_models rejects an empty
    array, and "no models" has no sensible meaning anyway.
    """
    if models is None:
        return None
    canonical = []
    for raw in models:
        model = canonical_loco_model(raw)
        if model is None:
            raise _bad_request("INVALID_LOCO_MODEL", "A locomotive model must not be blank.")
        if model not in canonical:
            canonical.append(model)
    return canonical or None


def _assert_code_free(
    db: Session, section_id: int, technology: str, code: str, exclude_id: int | None = None
) -> None:
    query = db.query(MinorInspectionEquipment).filter(
        MinorInspectionEquipment.section_id == section_id,
        MinorInspectionEquipment.technology == technology,
        func.upper(MinorInspectionEquipment.source_code) == code,
    )
    if exclude_id is not None:
        query = query.filter(MinorInspectionEquipment.id != exclude_id)
    clash = query.first()
    if clash is not None:
        raise _bad_request(
            "DUPLICATE_CODE",
            f"Code '{clash.source_code}' is already used by '{clash.name}' in this section "
            f"and technology.",
            http_status=status.HTTP_409_CONFLICT,
        )


def _next_display_order(db: Session, section_id: int, technology: str) -> int:
    highest = (
        db.query(func.max(MinorInspectionEquipment.display_order))
        .filter(
            MinorInspectionEquipment.section_id == section_id,
            MinorInspectionEquipment.technology == technology,
        )
        .scalar()
    )
    return (highest or 0) + 1


# ================================================================================ reads ==


def list_equipment(
    db: Session,
    *,
    section_id: int | None = None,
    technology: str | None = None,
    is_active: bool | None = None,
    search: str | None = None,
) -> list[dict]:
    """The admin list, with template usage counted in ONE query rather than one per row."""
    usage = (
        db.query(
            ChecksheetTemplate.minor_inspection_equipment_id.label("equipment_id"),
            func.count(ChecksheetTemplate.id).label("templates"),
            func.count(ChecksheetTemplate.id)
            .filter(ChecksheetTemplate.is_active.is_(True))
            .label("active_templates"),
        )
        .filter(ChecksheetTemplate.minor_inspection_equipment_id.isnot(None))
        .group_by(ChecksheetTemplate.minor_inspection_equipment_id)
        .subquery()
    )

    query = (
        db.query(MinorInspectionEquipment, Section.name, usage.c.templates, usage.c.active_templates)
        .join(Section, Section.id == MinorInspectionEquipment.section_id)
        .outerjoin(usage, usage.c.equipment_id == MinorInspectionEquipment.id)
    )
    if section_id is not None:
        query = query.filter(MinorInspectionEquipment.section_id == section_id)
    if technology is not None:
        query = query.filter(MinorInspectionEquipment.technology == technology)
    if is_active is not None:
        query = query.filter(MinorInspectionEquipment.is_active.is_(is_active))
    if search and search.strip():
        like = f"%{search.strip()}%"
        query = query.filter(
            (MinorInspectionEquipment.name.ilike(like))
            | (MinorInspectionEquipment.source_code.ilike(like))
        )

    rows = query.order_by(
        Section.name, MinorInspectionEquipment.technology, MinorInspectionEquipment.display_order
    ).all()
    return [
        _to_dict(equipment, section_name, templates or 0, active_templates or 0)
        for equipment, section_name, templates, active_templates in rows
    ]


def _to_dict(
    equipment: MinorInspectionEquipment,
    section_name: str,
    templates: int = 0,
    active_templates: int = 0,
) -> dict:
    return {
        "id": equipment.id,
        "name": equipment.name,
        "source_code": equipment.source_code,
        "source_code_is_printed": equipment.source_code_is_printed,
        "display_label": equipment.display_label,
        "section_id": equipment.section_id,
        "section_name": section_name,
        "technology": equipment.technology,
        "display_order": equipment.display_order,
        "is_active": equipment.is_active,
        "loco_models": equipment.loco_models,
        "template_count": templates,
        "active_template_count": active_templates,
    }


def get_equipment(db: Session, equipment_id: int) -> dict:
    equipment = _get_or_404(db, equipment_id)
    section = db.get(Section, equipment.section_id)
    counts = (
        db.query(
            func.count(ChecksheetTemplate.id),
            func.count(ChecksheetTemplate.id).filter(ChecksheetTemplate.is_active.is_(True)),
        )
        .filter(ChecksheetTemplate.minor_inspection_equipment_id == equipment.id)
        .one()
    )
    return _to_dict(equipment, section.name if section else "", counts[0], counts[1])


def list_templates_for_equipment(db: Session, equipment_id: int) -> list[dict]:
    """Which Minor Inspection templates use this equipment - what an Admin needs before
    deactivating it or moving it to another section."""
    _get_or_404(db, equipment_id)
    templates = (
        db.query(ChecksheetTemplate, Section.name)
        .outerjoin(Section, Section.id == ChecksheetTemplate.section_id)
        .filter(ChecksheetTemplate.minor_inspection_equipment_id == equipment_id)
        .order_by(ChecksheetTemplate.template_code)
        .all()
    )
    return [
        {
            "id": template.id,
            "template_code": template.template_code,
            "template_name": template.template_name,
            "section_name": section_name,
            "technology": template.technology,
            "performa_variant": template.minor_inspection_performa_variant,
            "is_active": template.is_active,
        }
        for template, section_name in templates
    ]


# =============================================================================== writes ==


def create_equipment(
    db: Session,
    *,
    section_id: int,
    technology: str,
    source_code: str,
    name: str,
    display_order: int | None,
    source_code_is_printed: bool,
    loco_models: list[str] | None,
    current_user: User,
) -> dict:
    """Create one Minor Inspection equipment. Creates NO template - authoring a template is a
    separate, deliberate action."""
    section = _validate_section(db, section_id)
    technology = _validate_technology(technology)
    name = _clean_name(name)
    code = _clean_code(source_code)
    _assert_code_free(db, section_id, technology, code)

    if display_order is None:
        display_order = _next_display_order(db, section_id, technology)
    elif display_order < 1:
        raise _bad_request("INVALID_DISPLAY_ORDER", "Display order must be 1 or greater.")
    elif (
        db.query(MinorInspectionEquipment)
        .filter(
            MinorInspectionEquipment.section_id == section_id,
            MinorInspectionEquipment.technology == technology,
            MinorInspectionEquipment.display_order == display_order,
        )
        .first()
        is not None
    ):
        raise _bad_request(
            "DISPLAY_ORDER_TAKEN",
            f"Display order {display_order} is already used in this section and technology. "
            f"Leave it blank to append at the end, or reorder afterwards.",
            http_status=status.HTTP_409_CONFLICT,
        )

    equipment = MinorInspectionEquipment(
        section_id=section_id,
        technology=technology,
        source_code=code,
        source_code_is_printed=bool(source_code_is_printed),
        name=name,
        display_order=display_order,
        is_active=True,
        loco_models=_clean_loco_models(loco_models),
    )
    db.add(equipment)
    try:
        db.commit()
    except IntegrityError:
        # The unique indexes caught what the checks above raced past.
        db.rollback()
        raise _bad_request(
            "DUPLICATE_EQUIPMENT",
            "That code or display order was taken while this was being saved. Try again.",
            http_status=status.HTTP_409_CONFLICT,
        ) from None
    db.refresh(equipment)

    log_activity(
        db, Action.MINOR_EQUIPMENT_CREATED, user=current_user,
        entity_type="minor_inspection_equipment", entity_id=equipment.id,
        section_id=section_id,
        description=f"{current_user.employee_id} created Minor Inspection equipment "
                    f"'{equipment.name}' ({code}) in {section.name} / {technology}",
        new_value={"name": equipment.name, "source_code": code, "section_id": section_id,
                   "technology": technology, "display_order": display_order},
    )
    # Via get_equipment, not _to_dict: the response must carry the same template counts a
    # subsequent list or get would report, so the page never shows two different numbers for the
    # row it just saved.
    return get_equipment(db, equipment.id)


def update_equipment(
    db: Session,
    equipment_id: int,
    *,
    name: str | None,
    is_active: bool | None,
    loco_models: list[str] | None,
    loco_models_provided: bool,
    current_user: User,
) -> dict:
    """Edit the safely mutable fields.

    source_code and technology are NOT parameters. source_code is the section-local stable
    business identifier the seed migrations resolve equipment by, and technology scopes both
    unique constraints and decides which visits resolve this equipment at all. Both are fixed at
    creation. Section change is its own operation (change_section) because it has to re-home
    display_order.
    """
    equipment = _get_or_404(db, equipment_id)
    changes: dict[str, tuple] = {}

    if name is not None:
        cleaned = _clean_name(name)
        if cleaned != equipment.name:
            changes["name"] = (equipment.name, cleaned)
            equipment.name = cleaned

    if is_active is not None and bool(is_active) != bool(equipment.is_active):
        changes["is_active"] = (equipment.is_active, bool(is_active))
        equipment.is_active = bool(is_active)

    if loco_models_provided:
        new_models = _clean_loco_models(loco_models)
        if new_models != equipment.loco_models:
            changes["loco_models"] = (equipment.loco_models, new_models)
            equipment.loco_models = new_models

    if not changes:
        return get_equipment(db, equipment.id)

    equipment.updated_at = func.now()
    db.commit()
    db.refresh(equipment)

    if "is_active" in changes:
        activated = changes["is_active"][1]
        log_activity(
            db,
            Action.MINOR_EQUIPMENT_ACTIVATED if activated else Action.MINOR_EQUIPMENT_DEACTIVATED,
            user=current_user, entity_type="minor_inspection_equipment", entity_id=equipment.id,
            section_id=equipment.section_id,
            description=f"{current_user.employee_id} "
                        f"{'activated' if activated else 'deactivated'} Minor Inspection "
                        f"equipment '{equipment.name}'",
            old_value={"is_active": changes["is_active"][0]},
            new_value={"is_active": activated},
        )
    other = {k: v for k, v in changes.items() if k != "is_active"}
    if other:
        log_activity(
            db, Action.MINOR_EQUIPMENT_UPDATED, user=current_user,
            entity_type="minor_inspection_equipment", entity_id=equipment.id,
            section_id=equipment.section_id,
            description=f"{current_user.employee_id} updated Minor Inspection equipment "
                        f"'{equipment.name}' ({', '.join(sorted(other))})",
            old_value={k: v[0] for k, v in other.items()},
            new_value={k: v[1] for k, v in other.items()},
        )
    return get_equipment(db, equipment.id)


def change_section(
    db: Session, equipment_id: int, *, section_id: int, current_user: User
) -> dict:
    """Move an equipment to another section.

    SAFE FOR HISTORY, BY CONSTRUCTION ELSEWHERE. A visit's section ownership is snapshotted on
    checksheet_header.section_id at creation, and section readiness reads that snapshot in
    preference to this row (minor_inspection_signoff_service._requirement_section_id). So this
    changes FUTURE work packages and requirements nobody has started; it cannot re-section a
    frozen visit or disturb a signed sign-off. That is enforced there, not by a UI warning.

    DISPLAY ORDER IS RE-HOMED. uq_minor_inspection_equipment_order is
    UNIQUE (section_id, technology, display_order), so carrying the old position into the
    destination collides with whatever already holds it. The equipment is appended to the end of
    its new section instead; an Admin can reorder afterwards.
    """
    equipment = _get_or_404(db, equipment_id)
    destination = _validate_section(db, section_id)
    if equipment.section_id == section_id:
        return get_equipment(db, equipment_id)

    previous_section = db.get(Section, equipment.section_id)
    previous_id, previous_order = equipment.section_id, equipment.display_order

    # The code must still be unique in the DESTINATION - both unique constraints are scoped by
    # section, so a code that was free here may be taken there.
    _assert_code_free(db, section_id, equipment.technology, equipment.source_code.upper(),
                      exclude_id=equipment.id)

    equipment.section_id = section_id
    equipment.display_order = _next_display_order(db, section_id, equipment.technology)
    equipment.updated_at = func.now()
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise _bad_request(
            "SECTION_CHANGE_CONFLICT",
            "The destination section changed while this was being saved. Try again.",
            http_status=status.HTTP_409_CONFLICT,
        ) from None
    db.refresh(equipment)

    log_activity(
        db, Action.MINOR_EQUIPMENT_SECTION_CHANGED, user=current_user,
        entity_type="minor_inspection_equipment", entity_id=equipment.id,
        section_id=section_id,
        description=(
            f"{current_user.employee_id} moved Minor Inspection equipment '{equipment.name}' "
            f"from {previous_section.name if previous_section else previous_id} to "
            f"{destination.name}. Existing frozen visits keep their original section."
        ),
        old_value={"section_id": previous_id,
                   "section_name": previous_section.name if previous_section else None,
                   "display_order": previous_order},
        new_value={"section_id": section_id, "section_name": destination.name,
                   "display_order": equipment.display_order},
    )
    return get_equipment(db, equipment.id)


def reorder_equipment(
    db: Session, *, section_id: int, technology: str, ordered_ids: list[int], current_user: User
) -> list[dict]:
    """Renumber one (section, technology) group, collision-free.

    TWO PHASE, for the same reason migration 077 needed it: uq_minor_inspection_equipment_order
    is a non-deferrable UNIQUE (section_id, technology, display_order), so assigning final
    positions one row at a time walks into rows that have not moved yet. Everything is first
    pushed past _STAGING_OFFSET - which exceeds any real display_order, so the staging UPDATE
    itself cannot collide - and only then given its final position.
    """
    _validate_section(db, section_id)
    technology = _validate_technology(technology)

    current = (
        db.query(MinorInspectionEquipment)
        .filter(
            MinorInspectionEquipment.section_id == section_id,
            MinorInspectionEquipment.technology == technology,
        )
        .all()
    )
    by_id = {e.id: e for e in current}
    if set(ordered_ids) != set(by_id) or len(ordered_ids) != len(by_id):
        raise _bad_request(
            "INCOMPLETE_ORDER",
            "The new order must list every equipment in this section and technology exactly "
            "once.",
        )

    # Phase 1 - vacate.
    for equipment in current:
        equipment.display_order = equipment.display_order + _STAGING_OFFSET
    db.flush()

    # Phase 2 - final, contiguous from 1.
    for position, equipment_id in enumerate(ordered_ids, start=1):
        by_id[equipment_id].display_order = position
    db.commit()

    log_activity(
        db, Action.MINOR_EQUIPMENT_REORDERED, user=current_user,
        entity_type="minor_inspection_equipment", entity_id=None, section_id=section_id,
        description=f"{current_user.employee_id} reordered Minor Inspection equipment in "
                    f"section {section_id} / {technology}",
        new_value={"ordered_ids": ordered_ids},
    )
    section = db.get(Section, section_id)
    return [
        _to_dict(by_id[equipment_id], section.name if section else "")
        for equipment_id in ordered_ids
    ]


def reference_counts(db: Session, equipment_id: int) -> dict[str, int]:
    """Everything that would be orphaned by a hard delete. There is deliberately no delete
    endpoint in this release - this exists so the UI can explain WHY deactivation is the
    operation on offer."""
    _get_or_404(db, equipment_id)
    return {
        "templates": db.query(ChecksheetTemplate)
        .filter(ChecksheetTemplate.minor_inspection_equipment_id == equipment_id)
        .count(),
        "checksheets": db.query(ChecksheetHeader)
        .filter(ChecksheetHeader.minor_inspection_equipment_id == equipment_id)
        .count(),
    }
