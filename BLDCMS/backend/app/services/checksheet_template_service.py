from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_template import ChecksheetTemplate
from app.models.equipment import Equipment
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField
from app.models.user import User
from app.schemas.checksheet_template import (
    ChecksheetTemplateCreate,
    ChecksheetTemplateUpdate
)
from app.security.section_scope import supervisor_section_id
from app.services import minor_inspection_service
from app.services import template_lifecycle_service


def _get_common_section_template(db: Session, section_id: int):
    """The section-wide 'common page' template for a section (Module 29.5) - equipment_id NULL,
    section_id set. At most one may exist per section (enforced in create_template)."""
    return (
        db.query(ChecksheetTemplate)
        .options(joinedload(ChecksheetTemplate.fields))
        .filter(
            ChecksheetTemplate.section_id == section_id,
            ChecksheetTemplate.equipment_id.is_(None),
            ChecksheetTemplate.is_active == True,  # noqa: E712
        )
        .first()
    )


def create_template(db: Session, template: ChecksheetTemplateCreate):
    version = template.version or 1
    if template.minor_inspection_equipment_id is not None:
        return _create_minor_template(db, template, version)

    if template.equipment_id is None and template.section_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either equipment_id (equipment-specific template) or section_id (section-wide common page) is required."
        )

    if template.equipment_id is None and template.section_id is not None:
        # A section-wide common page template - "Every equipment belonging to Section X shall
        # automatically begin with A common first page" (singular), so only one may exist per
        # section at a time.
        existing_common = _get_common_section_template(db, template.section_id)
        if existing_common is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This section already has an active common-page template."
            )

    existing = db.query(ChecksheetTemplate).filter(
        ChecksheetTemplate.template_code == template.template_code,
        ChecksheetTemplate.version == version
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Template code '{template.template_code}' with version {version} already exists."
        )

    new_template = ChecksheetTemplate(
        template_code=template.template_code,
        version=version,
        equipment_id=template.equipment_id,
        section_id=template.section_id,
        technology=template.technology,
        maintenance_type=template.maintenance_type,
        template_name=template.template_name,
        description=template.description,
        is_active=not template.as_draft,
        lifecycle_status="DRAFT" if template.as_draft else "PUBLISHED",
    )

    db.add(new_template)
    db.commit()
    db.refresh(new_template)

    return new_template


def _create_minor_template(db: Session, template: ChecksheetTemplateCreate, version: int):
    """A new Minor Inspection performa for an existing inspection slot, always as a DRAFT: its
    checkpoints need runtime schedules and its applicability rows need adding before it can be
    published, and only publishing can make it the slot's active performa."""
    from app.models.minor_inspection import MinorInspectionEquipment

    slot = db.get(MinorInspectionEquipment, template.minor_inspection_equipment_id)
    if slot is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Minor inspection equipment not found")
    if template.equipment_id is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="A Minor Inspection template belongs to an inspection slot, not Major equipment.")
    if db.query(ChecksheetTemplate.id).filter(ChecksheetTemplate.template_code == template.template_code,
                                              ChecksheetTemplate.version == version).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"Template code '{template.template_code}' with version {version} already exists.")
    variant = (template.minor_inspection_performa_variant or "").strip() or None
    new_template = ChecksheetTemplate(
        template_code=template.template_code, version=version, section_id=slot.section_id,
        technology=slot.technology, minor_inspection_equipment_id=slot.id,
        minor_inspection_performa_variant=variant, template_name=template.template_name,
        description=template.description, is_active=False, lifecycle_status="DRAFT")
    db.add(new_template)
    db.commit()
    db.refresh(new_template)
    return new_template


def _scope_to_section(query, section_id: int):
    # ChecksheetTemplate has no section_id of its own for equipment-specific templates -
    # "available for a section" means its equipment is mapped to that section via
    # SectionEquipmentMap (see Module 27.5). Common-page templates (equipment_id NULL) are scoped
    # directly by their own section_id instead - a Supervisor must still see their own section's
    # common page in the plain template list.
    from sqlalchemy import or_

    return (
        query.outerjoin(Equipment, ChecksheetTemplate.equipment_id == Equipment.id)
        .outerjoin(SectionEquipmentMap, SectionEquipmentMap.equipment_id == Equipment.id)
        .filter(
            or_(
                SectionEquipmentMap.section_id == section_id,
                ChecksheetTemplate.section_id == section_id,
            )
        )
        .distinct()
    )


def get_templates(db: Session, current_user: User | None = None):
    """Every template the caller may see, each carrying the derived metadata the admin
    Template Fields page filters on.

    WHY THE ENRICHMENT IS HERE AND NOT IN THE CLIENT. The page has to narrow hundreds of
    templates down to one before an Admin can edit its fields. Doing that on section name,
    equipment name and schedule family means either three more round trips and a client-side
    join, or guessing from template names - and guessing is exactly what a template code like
    "1" or "M35-AUX-COMMON" defeats. The joins below are the server's own, answered once.

    READ-ONLY AND ADDITIVE. Nothing here changes what a template IS, how it resolves, or what
    the page may edit. schedule_families/workflow_stage_types are a literal readback of
    checksheet_template_applicability; an EMPTY list is meaningful rather than missing - it is
    how a MAJOR template looks, because Major resolves through section_equipment_map and has
    no applicability rows at all.

    Two aggregate queries, not one per template: this list is ~378 rows in production and a
    per-row lookup would be that many round trips.
    """
    query = db.query(ChecksheetTemplate).options(
        joinedload(ChecksheetTemplate.section),
        joinedload(ChecksheetTemplate.equipment),
        joinedload(ChecksheetTemplate.minor_inspection_equipment),
    )

    scoped_section_id = supervisor_section_id(current_user) if current_user else None
    if scoped_section_id is not None:
        query = _scope_to_section(query, scoped_section_id)

    # Drafts are an Admin's work in progress: nobody else lists them.
    if current_user is not None and getattr(current_user, "role", None) != "Admin":
        query = query.filter(ChecksheetTemplate.lifecycle_status != "DRAFT")

    templates = query.all()
    if not templates:
        return templates

    template_ids = [t.id for t in templates]
    families: dict[int, set[str]] = {}
    stages: dict[int, set[str]] = {}
    rows = (
        db.query(
            ChecksheetTemplateApplicability.template_id,
            ChecksheetTemplateApplicability.schedule_family,
            ChecksheetTemplateApplicability.workflow_stage_type,
        )
        .filter(ChecksheetTemplateApplicability.template_id.in_(template_ids))
        .distinct()
        .all()
    )
    for template_id, family, stage in rows:
        if family:
            families.setdefault(template_id, set()).add(family)
        if stage:
            stages.setdefault(template_id, set()).add(stage)

    for template in templates:
        # Set on the ORM instance so Pydantic's from_attributes picks them up; these are
        # response-only attributes and are never persisted.
        template.section_name = template.section.name if template.section else None
        template.equipment_name = template.equipment.equipment_name if template.equipment else None
        # Directory edits affect the live picker, never stored template names, flags, fields,
        # or the snapshots used by existing visits. Keep the template's own active flag so
        # reactivating equipment cannot accidentally reactivate a retired performa.
        minor_equipment = template.minor_inspection_equipment
        template.display_name = template.template_name
        template.effective_is_active = bool(template.is_active)
        if minor_equipment is not None:
            template.equipment_name = minor_equipment.name
            label = minor_equipment.display_label
            if template.minor_inspection_performa_variant:
                label += f" - {template.minor_inspection_performa_variant}"
            template.display_name = (
                f"{template.section_name} Minor Inspection - {label}"
                if template.section_name else label
            )
            template.effective_is_active = bool(template.is_active and minor_equipment.is_active)
        template.schedule_families = sorted(families.get(template.id, ()))
        template.workflow_stage_types = sorted(stages.get(template.id, ()))
        template.status = template_lifecycle_service.display_status(template)

    return templates


def get_template_by_id(db: Session, template_id: int):
    return db.query(ChecksheetTemplate).filter(
        ChecksheetTemplate.id == template_id
    ).first()


def _field_to_dict(field: TemplateField) -> dict:
    return {
        "id": field.id,
        "template_id": field.template_id,
        "field_key": field.field_key,
        "field_label": field.field_label,
        "field_type": field.field_type,
        "display_order": field.display_order,
        "required": field.required,
        "unit": field.unit,
        "default_value": field.default_value,
        "options": field.options,
        "help_text": field.help_text,
        "is_active": field.is_active,
        "min_value": field.min_value,
        "max_value": field.max_value,
        "decimal_precision": field.decimal_precision,
        "standard_value": field.standard_value,
        "authority_reference": field.authority_reference,
        "parent_field_id": field.parent_field_id,
        "page_number": field.page_number,
        # migrations/060: NULL for every field that is not model-scoped, which is every field
        # outside the 3_PHASE Bogie & Underframe performa's model-specific subsection.
        "loco_models": field.loco_models,
        # migrations/064: the models this row genuinely applies to, for which "N/A" is refused at
        # submit. NULL for every unrestricted field. It never hides the row - the client renders it
        # for everyone and uses this only to decide whether to offer N/A.
        "required_for_loco_models": field.required_for_loco_models,
    }


def _own_fields(template: ChecksheetTemplate) -> list[dict]:
    """The template's OWN active fields, in page/display order - nothing else.

    A checksheet instance renders fields only from its own template. This used to prepend a
    "section common page" whenever the caller passed section_id, choosing it as ANY active
    equipment-less template of that section. In production that picked real checksheets - Minor
    Inspection templates in M1-HR/M2-HR, the Major direct template in M6-HR, TB/TA in SHIFT - and
    rendered them as page 1 of unrelated Major equipment checksheets (the Android "page 1 is some
    other checksheet" defect). No neighbouring template's fields are ever composed in now.
    """
    return [
        _field_to_dict(f)
        for f in sorted(
            (f for f in template.fields if f.is_active and f.template_id == template.id),
            key=lambda f: (f.page_number, f.display_order, f.id),
        )
    ]


def get_template_detail(
    db: Session,
    template_id: int,
    current_user: User | None = None,
    section_id: int | None = None,
    schedule_variant: str | None = None,
    loco_model: str | None = None,
):
    template = db.query(ChecksheetTemplate).options(
        joinedload(ChecksheetTemplate.fields)
    ).filter(ChecksheetTemplate.id == template_id).first()

    if template is None:
        return None

    scoped_section_id = supervisor_section_id(current_user) if current_user else None
    if scoped_section_id is not None:
        allowed = _scope_to_section(
            db.query(ChecksheetTemplate).filter(ChecksheetTemplate.id == template_id),
            scoped_section_id
        ).first()
        if allowed is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # section_id is still accepted (older Android builds send it) but never composes another
    # template's fields in - see _own_fields.
    composed_fields = _own_fields(template)

    # migrations/060: per-field locomotive-model scope. When the caller names the locomotive being
    # worked on, fields scoped to other models are not returned at all - the 3_PHASE Bogie &
    # Underframe performa's "WAP7 / WAG9 / WAG9H LOCOS" subsection must not be rendered for a
    # WAP-5. Fail closed: a locomotive with no resolvable model gets the unscoped fields only.
    # Without a loco_model (the admin template view) every field is returned, each carrying its own
    # loco_models so nothing is hidden from an administrator.
    if loco_model is not None:
        in_scope = {
            f.id for f in template.fields
            if f.is_active and f.template_id == template.id and f.applies_to_loco_model(loco_model)
        }
        composed_fields = [f for f in composed_fields if f["id"] in in_scope]

    # Minor Inspection equipment checksheet (migrations/028): annotate each checkpoint with its
    # printed provenance and, when the caller names the visit's schedule_variant, return ONLY the
    # checkpoints that apply to it (IA: common; IC/IC0/IA0: common + IC). Without a variant (admin
    # view) every checkpoint is returned with its schedule_variants so nothing is hidden.
    minor_equipment = minor_inspection_service.get_equipment_for_template(db, template)
    minor_block = None
    if minor_equipment is not None:
        checkpoints = (
            minor_inspection_service.applicable_checkpoints(db, template.id, schedule_variant)
            if schedule_variant is not None
            else minor_inspection_service.all_checkpoints(db, template.id)
        )
        by_field = {cp.template_field_id: cp for cp in checkpoints}
        meta = {mf.template_field_id: mf for mf in minor_inspection_service.instance_fields(db, template.id)}
        # Instance metadata (e.g. PT S.N.) first - their fields sort before every checkpoint - then the
        # checkpoints that apply to the requested variant.
        # A served checkpoint's heading(s) are served with it, even when the heading's own schedule is narrower:
        # every client nests a field under its parent and cannot render a child whose parent is missing.
        parent_of = {f["id"]: f.get("parent_field_id") for f in composed_fields}
        ancestors: set[int] = set()
        for fid in by_field:
            p = parent_of.get(fid)
            while p is not None and p not in ancestors:
                ancestors.add(p)
                p = parent_of.get(p)
        composed_fields = [f for f in composed_fields if f["id"] in meta or f["id"] in by_field or f["id"] in ancestors]
        for f in composed_fields:
            if f["id"] in meta:
                f["instance_metadata"] = True
                f["source_group_label"] = meta[f["id"]].source_group_label
                continue
            cp = by_field.get(f["id"])
            if cp is None:                      # a heading served only for its children
                continue
            f["source_serial_no"] = cp.source_serial_no
            f["source_schedule_label"] = cp.source_schedule_label
            f["schedule_variants"] = cp.schedule_variants
        minor_block = {
            "id": minor_equipment.id,
            "source_code": minor_equipment.source_code,
            "source_code_is_printed": minor_equipment.source_code_is_printed,
            "name": minor_equipment.name,
            "display_label": minor_equipment.display_label,
            "performa_variant": template.minor_inspection_performa_variant,
            "section_id": minor_equipment.section_id,
            "technology": minor_equipment.technology,
        }

    return {
        "id": template.id,
        "template_code": template.template_code,
        "version": template.version,
        "equipment_id": template.equipment_id,
        "section_id": template.section_id,
        "technology": template.technology,
        "maintenance_type": template.maintenance_type,
        "template_name": template.template_name,
        "description": template.description,
        "is_active": template.is_active,
        "lifecycle_status": template.lifecycle_status or "PUBLISHED",
        "status": template_lifecycle_service.display_status(template),
        "previous_version_id": template.previous_version_id,
        "published_at": template.published_at,
        "fields": composed_fields,
        "minor_inspection_equipment": minor_block,
        "schedule_variant": schedule_variant if minor_block else None,
    }


def update_template(db: Session, template_id: int, template: ChecksheetTemplateUpdate):
    existing_template = get_template_by_id(db, template_id)
    if not existing_template:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template not found"
        )
    # Source-generated Minor templates: metadata is editable; re-homing the slot is not.
    from app.services.minor_template_authoring import assert_minor_template_relationships
    assert_minor_template_relationships(existing_template, template)

    if template.template_code is not None:
        existing_template.template_code = template.template_code

    if template.version is not None:
        existing_template.version = template.version

    if template.template_code is not None or template.version is not None:
        duplicate = db.query(ChecksheetTemplate).filter(
            ChecksheetTemplate.template_code == existing_template.template_code,
            ChecksheetTemplate.version == existing_template.version,
            ChecksheetTemplate.id != template_id
        ).first()
        if duplicate:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Template code '{existing_template.template_code}' with version {existing_template.version} already exists."
            )

    if template.equipment_id is not None:
        existing_template.equipment_id = template.equipment_id

    if template.section_id is not None:
        existing_template.section_id = template.section_id

    if template.technology is not None:
        existing_template.technology = template.technology

    if template.maintenance_type is not None:
        existing_template.maintenance_type = template.maintenance_type

    if template.template_name is not None:
        existing_template.template_name = template.template_name

    if template.description is not None:
        existing_template.description = template.description

    if template.is_active is not None:
        if template.is_active and not existing_template.is_active:
            # Switching a template on must not create a second active template for the same work
            # (Major resolution would turn ambiguous) and never bypasses publishing a draft.
            template_lifecycle_service.assert_activation_allowed(db, existing_template)
        existing_template.is_active = template.is_active

    db.commit()
    db.refresh(existing_template)
    return existing_template


def delete_template(db: Session, template_id: int):
    template = get_template_by_id(db, template_id)

    if template:
        # Only a template nothing refers to is deleted (an unused draft, a mistake); anything with
        # checksheets, applicability or later versions is archived instead.
        template_lifecycle_service.assert_deletable(db, template)
        db.delete(template)
        db.commit()

    return template
