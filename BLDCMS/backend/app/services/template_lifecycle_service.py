"""Template lifecycle: DRAFT -> PUBLISHED -> ARCHIVED, duplicates and versions.

WHY A DRAFT IS SAFE BY CONSTRUCTION. Every resolver that offers work to a technician - Major
equipment/section resolution (major_checksheet_work_service), Minor applicability
(resolve_applicable_templates) and the frozen-package fallback - already ignores templates whose
is_active is false. A DRAFT is never active (CHECK chk_template_unpublished_is_inactive), so it can be
authored, previewed and validated with its fields and applicability rows in place without reaching a
device by any existing path. Publishing is the single step that makes it live.

STATUSES the Admin sees:
  DRAFT      being authored; never active.
  PUBLISHED  live (is_active true).
  INACTIVE   published but switched off (is_active false) - the existing toggle.
  ARCHIVED   retired; never active. A superseded version is archived when its successor publishes.

VERSIONS. POST /templates/{id}/versions copies a template into a DRAFT with the same code and the next
version number (previous_version_id set). Publishing it, in ONE transaction: archives the predecessor
and deactivates its applicability rows, then activates the new version and its copied rows - so there
is never a moment with two active versions (no duplicate required checksheet), and Major resolution
never sees an ambiguous pair. Open visits are untouched: a frozen work package pins the template id it
was generated with and keeps offering that (now archived) version to that visit only
(frozen_work_package.scoped_rows' pinned fallback), while new visits get the new version. Every
historical checksheet keeps pointing at the template and field rows it was filled against, which are
never edited by any of this.
"""

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
    MinorInspectionInstanceField,
)
from app.models.template_field import TemplateField
from app.services import minor_template_authoring as authoring
from app.services import template_field_revision as revision
from app.services.section_equipment_map_service import normalize_technology

DRAFT, PUBLISHED, ARCHIVED, INACTIVE = "DRAFT", "PUBLISHED", "ARCHIVED", "INACTIVE"
OPEN_STATUSES = ("DRAFT", "SUBMITTED", "REJECTED", "UNDER_REVIEW")
# Compared field by field between two versions (keyed by field_key).
COMPARED_ATTRIBUTES = (
    "field_label", "field_type", "required", "unit", "options", "retired_options", "default_value",
    "help_text", "min_value", "max_value", "min_inclusive", "max_inclusive", "decimal_precision",
    "standard_value", "authority_reference", "page_number", "display_order", "loco_models",
    "required_for_loco_models", "validation_message", "is_active",
)


def _error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def display_status(template: ChecksheetTemplate) -> str:
    lifecycle = template.lifecycle_status or PUBLISHED
    if lifecycle == PUBLISHED and not template.is_active:
        return INACTIVE
    return lifecycle


def _get(db: Session, template_id: int) -> ChecksheetTemplate:
    template = db.get(ChecksheetTemplate, template_id)
    if template is None:
        raise _error(status.HTTP_404_NOT_FOUND, "TEMPLATE_NOT_FOUND", "Template not found")
    return template


def _live_fields(template: ChecksheetTemplate) -> list[TemplateField]:
    return sorted((f for f in template.fields if not f.is_deleted),
                  key=lambda f: (f.page_number or 1, f.display_order or 0, f.id))


# ------------------------------------------------------------------------------- copy (dup/ver) ==

def _next_version(db: Session, template_code: str) -> int:
    top = db.query(func.max(ChecksheetTemplate.version)).filter(
        ChecksheetTemplate.template_code == template_code).scalar()
    return (top or 0) + 1


def _copy(db: Session, source: ChecksheetTemplate, *, template_code: str, version: int, template_name: str,
          previous_version_id: int | None, copy_provenance: bool, copy_applicability: bool,
          minor_equipment_id: int | None, id_map_out: dict[int, int] | None = None) -> ChecksheetTemplate:
    if db.query(ChecksheetTemplate.id).filter(ChecksheetTemplate.template_code == template_code,
                                              ChecksheetTemplate.version == version).first():
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_CODE_VERSION_EXISTS",
                     f"Template code '{template_code}' with version {version} already exists.")
    target_minor = minor_equipment_id if minor_equipment_id is not None else source.minor_inspection_equipment_id
    section_id = source.section_id
    if target_minor is not None and target_minor != source.minor_inspection_equipment_id:
        slot = db.get(MinorInspectionEquipment, target_minor)
        if slot is None:
            raise _error(status.HTTP_400_BAD_REQUEST, "MINOR_EQUIPMENT_NOT_FOUND", "Minor inspection equipment not found")
        if normalize_technology(slot.technology) != normalize_technology(source.technology):
            raise _error(status.HTTP_400_BAD_REQUEST, "MINOR_TEMPLATE_RELATIONSHIP",
                         "The target inspection slot has a different technology.")
        section_id = slot.section_id

    copy = ChecksheetTemplate(
        template_code=template_code, version=version, equipment_id=source.equipment_id, section_id=section_id,
        technology=source.technology, maintenance_type=source.maintenance_type,
        minor_inspection_equipment_id=target_minor,
        minor_inspection_performa_variant=source.minor_inspection_performa_variant if target_minor else None,
        template_name=template_name, description=source.description, is_active=False,
        lifecycle_status=DRAFT, previous_version_id=previous_version_id)
    db.add(copy)
    db.flush()

    id_map: dict[int, int] = {}
    fields = _live_fields(source)
    for old in fields:
        new = TemplateField(template_id=copy.id, is_active=old.is_active, is_deleted=False)
        for attr in revision._COPIED_ATTRIBUTES:
            setattr(new, attr, getattr(old, attr))
        new.parent_field_id = None
        db.add(new)
        db.flush()
        id_map[old.id] = new.id
    for old in fields:
        if old.parent_field_id in id_map:
            db.get(TemplateField, id_map[old.id]).parent_field_id = id_map[old.parent_field_id]

    if source.minor_inspection_equipment_id is not None and target_minor is not None:
        order = 0
        for cp in (db.query(MinorInspectionCheckpoint)
                   .filter(MinorInspectionCheckpoint.template_id == source.id,
                           MinorInspectionCheckpoint.is_active.is_(True))
                   .order_by(MinorInspectionCheckpoint.display_order)):
            if cp.template_field_id not in id_map:
                continue
            order += 1
            new_cp = MinorInspectionCheckpoint(
                minor_inspection_equipment_id=target_minor, template_field_id=id_map[cp.template_field_id],
                template_id=copy.id, display_order=order, is_active=True,
                # A new version of the same performa keeps its printed provenance; an independent
                # duplicate was not printed, so it carries none (it is a manual checkpoint).
                source_serial_no=cp.source_serial_no if copy_provenance else None,
                source_schedule_label=cp.source_schedule_label if copy_provenance else None,
                source_page=cp.source_page if copy_provenance else None)
            db.add(new_cp)
            db.flush()
            for s in cp.schedules:
                db.add(MinorInspectionCheckpointSchedule(checkpoint_id=new_cp.id, schedule_variant=s.schedule_variant))
        for meta in db.query(MinorInspectionInstanceField).filter(MinorInspectionInstanceField.template_id == source.id):
            if meta.template_field_id in id_map:
                db.add(MinorInspectionInstanceField(
                    template_id=copy.id, template_field_id=id_map[meta.template_field_id],
                    source_group_label=meta.source_group_label, source_prompt=meta.source_prompt,
                    source_page=meta.source_page if copy_provenance else None, display_order=meta.display_order))

    if copy_applicability:
        for row in db.query(ChecksheetTemplateApplicability).filter(
                ChecksheetTemplateApplicability.template_id == source.id,
                ChecksheetTemplateApplicability.is_active.is_(True)):
            db.add(ChecksheetTemplateApplicability(
                template_id=copy.id, schedule_family=row.schedule_family, schedule_variant=row.schedule_variant,
                workflow_stage_type=row.workflow_stage_type, is_required=row.is_required, is_active=True))
    db.flush()
    if id_map_out is not None:  # source field id -> copied field id (Checksheet Builder versions)
        id_map_out.update(id_map)
    return copy


def duplicate_template(db: Session, template_id: int, *, template_code: str, template_name: str | None = None,
                       minor_inspection_equipment_id: int | None = None) -> ChecksheetTemplate:
    """An independent DRAFT copy under a new code (fields, headings, order, standards, schedules;
    never answers, never applicability - a duplicate decides its own)."""
    source = _get(db, template_id)
    code = (template_code or "").strip()
    if not code:
        raise _error(status.HTTP_400_BAD_REQUEST, "TEMPLATE_CODE_REQUIRED", "A new template code is required.")
    copy = _copy(db, source, template_code=code, version=1,
                 template_name=(template_name or f"{source.template_name} (copy)").strip(),
                 previous_version_id=None, copy_provenance=False, copy_applicability=False,
                 minor_equipment_id=minor_inspection_equipment_id)
    db.commit()
    db.refresh(copy)
    return copy


def create_version(db: Session, template_id: int, template_name: str | None = None) -> ChecksheetTemplate:
    """A DRAFT next version of the same template (same code, version + 1), carrying its applicability
    so that publishing it is a like-for-like replacement."""
    source = _get(db, template_id)
    if display_status(source) == DRAFT:
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_IS_DRAFT",
                     "This template is still a draft; edit it directly instead of versioning it.")
    pending = db.query(ChecksheetTemplate.id).filter(
        ChecksheetTemplate.previous_version_id == source.id, ChecksheetTemplate.lifecycle_status == DRAFT).first()
    if pending is not None:
        raise _error(status.HTTP_409_CONFLICT, "VERSION_DRAFT_EXISTS",
                     "A draft of the next version already exists.", draft_template_id=pending[0])
    copy = _copy(db, source, template_code=source.template_code, version=_next_version(db, source.template_code),
                 template_name=(template_name or source.template_name).strip(), previous_version_id=source.id,
                 copy_provenance=True, copy_applicability=True, minor_equipment_id=None)
    db.commit()
    db.refresh(copy)
    return copy


# ------------------------------------------------------------------------------------ validate ==

def _conflicting_active_templates(db: Session, template: ChecksheetTemplate, ignore_ids: set[int]) -> list[ChecksheetTemplate]:
    """Active templates that would resolve for the same work as `template`, making resolution
    ambiguous (Major) or breaking the one-active-performa-per-slot rule (Minor)."""
    query = db.query(ChecksheetTemplate).filter(ChecksheetTemplate.is_active.is_(True),
                                                ChecksheetTemplate.id != template.id)
    if ignore_ids:
        query = query.filter(~ChecksheetTemplate.id.in_(ignore_ids))
    if template.minor_inspection_equipment_id is not None:
        query = query.filter(ChecksheetTemplate.minor_inspection_equipment_id == template.minor_inspection_equipment_id)
        return [t for t in query if (t.minor_inspection_performa_variant or "") == (template.minor_inspection_performa_variant or "")]
    if template.equipment_id is not None:
        query = query.filter(ChecksheetTemplate.equipment_id == template.equipment_id)
        return [t for t in query
                if normalize_technology(t.technology) == normalize_technology(template.technology)
                and (t.maintenance_type or None) == (template.maintenance_type or None)]
    if template.section_id is not None:
        candidates = query.filter(ChecksheetTemplate.section_id == template.section_id,
                                  ChecksheetTemplate.equipment_id.is_(None),
                                  ChecksheetTemplate.minor_inspection_equipment_id.is_(None)).all()
        # Section templates with applicability rows (TB/TA, ad hoc) resolve through those rows, not
        # section+technology; only compare like with like.
        has_rows = lambda t: db.query(ChecksheetTemplateApplicability.id).filter(  # noqa: E731
            ChecksheetTemplateApplicability.template_id == t.id).first() is not None
        mine = has_rows(template)
        return [t for t in candidates
                if normalize_technology(t.technology) == normalize_technology(template.technology)
                and not mine and not has_rows(t)]
    return []


def validate_template(db: Session, template_id: int) -> dict:
    """Errors block publishing; warnings are shown to the Admin. Nothing is written."""
    template = _get(db, template_id)
    errors: list[str] = []
    warnings: list[str] = []
    fields = _live_fields(template)
    active = [f for f in fields if f.is_active]
    answerable = [f for f in active if authoring._type_value(f.field_type) != "group"]
    if not answerable:
        errors.append("The template has no active checkpoint to fill.")
    for f in active:
        errors.extend(revision.validate_configuration(f))
    # Duplicate keys and limit-less number ranges exist in production templates and work today, so they
    # are reported, never blocking (a new version of such a template must remain publishable).
    keys: dict[str, int] = {}
    for f in fields:
        keys[f.field_key] = keys.get(f.field_key, 0) + 1
    warnings.extend(f"Key '{k}' is used by {n} fields (TB/TA reports pair answers by key)." for k, n in keys.items() if n > 1)
    unbounded = [f.field_label for f in active if authoring._type_value(f.field_type) == "numeric_range"
                 and f.min_value is None and f.max_value is None]
    if unbounded:
        warnings.append(f"{len(unbounded)} 'number with limits' field(s) have no limits and work as plain numbers: "
                        + ", ".join(unbounded[:3]) + ("..." if len(unbounded) > 3 else ""))
    by_id = {f.id: f for f in fields}
    for f in active:
        if f.parent_field_id is not None:
            parent = by_id.get(f.parent_field_id)
            if parent is None or authoring._type_value(parent.field_type) != "group":
                errors.append(f"{f.field_label}: its parent is not a heading of this template.")
            elif not parent.is_active:
                warnings.append(f"{f.field_label}: its heading '{parent.field_label}' is inactive.")
    for f in active:
        if authoring._type_value(f.field_type) == "group" and not any(c.is_active and not c.is_deleted for c in f.children):
            warnings.append(f"Heading '{f.field_label}' has no active checkpoint under it.")

    if authoring.is_minor_template(template):
        variants = sorted({r.schedule_variant for r in db.query(ChecksheetTemplateApplicability).filter(
            ChecksheetTemplateApplicability.template_id == template.id,
            ChecksheetTemplateApplicability.is_active.is_(True),
            ChecksheetTemplateApplicability.schedule_family == "MINOR")})
        from app.services import minor_inspection_service
        empty = [v for v in variants if minor_inspection_service.result_checkpoint_count(db, template.id, v) == 0]
        if empty:
            errors.append(f"No active checkpoint applies to {', '.join(empty)}, where this template is required.")
        if not variants:
            warnings.append("No Minor schedule applicability is configured: once published it is offered nowhere.")
        unscheduled = [f.field_label for f in answerable if authoring.checkpoint_for_field(db, f.id) is None
                       and db.query(MinorInspectionInstanceField.id).filter(
                           MinorInspectionInstanceField.template_field_id == f.id).first() is None]
        if unscheduled:
            errors.append(f"{len(unscheduled)} checkpoint(s) have no Minor schedule: {', '.join(unscheduled[:5])}")

    ignore = {template.previous_version_id} if template.previous_version_id else set()
    conflicts = _conflicting_active_templates(db, template, ignore)
    if conflicts:
        errors.append("Another active template already covers the same work: "
                      + ", ".join(f"{t.template_code} v{t.version} (#{t.id})" for t in conflicts)
                      + ". Deactivate it first, or publish this as its next version.")
    if template.previous_version_id:
        predecessor = db.get(ChecksheetTemplate, template.previous_version_id)
        if predecessor is not None:
            open_count = db.query(func.count(ChecksheetHeader.id)).filter(
                ChecksheetHeader.template_id == predecessor.id,
                ChecksheetHeader.status.in_(OPEN_STATUSES)).scalar() or 0
            if open_count:
                warnings.append(f"{open_count} open checksheet(s) use version {predecessor.version}; they keep it "
                                f"and finish on it. New work uses this version.")
    return {"template_id": template.id, "status": display_status(template), "valid": not errors,
            "errors": errors, "warnings": warnings}


# ------------------------------------------------------------------------------- transitions ==

def publish(db: Session, template_id: int) -> ChecksheetTemplate:
    template = publish_in_transaction(db, template_id)
    db.commit()
    db.refresh(template)
    return template


def publish_in_transaction(db: Session, template_id: int) -> ChecksheetTemplate:
    """publish() without the commit, so the Checksheet Builder can publish a template together with its
    equipment, mapping, fields and applicability in ONE transaction. Same checks, same order."""
    template = _get(db, template_id)
    if display_status(template) != DRAFT:
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_NOT_DRAFT", "Only a draft can be published.")
    report = validate_template(db, template_id)
    if not report["valid"]:
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_INVALID", "This template cannot be published yet.",
                     errors=report["errors"], warnings=report["warnings"])
    if template.previous_version_id:
        predecessor = db.get(ChecksheetTemplate, template.previous_version_id)
        if predecessor is not None and display_status(predecessor) != ARCHIVED:
            predecessor.is_active = False
            predecessor.lifecycle_status = ARCHIVED
            db.query(ChecksheetTemplateApplicability).filter(
                ChecksheetTemplateApplicability.template_id == predecessor.id,
                ChecksheetTemplateApplicability.is_active.is_(True)).update(
                {ChecksheetTemplateApplicability.is_active: False}, synchronize_session=False)
            db.flush()  # the one-active-performa index sees the predecessor inactive first
    template.lifecycle_status = PUBLISHED
    template.is_active = True
    template.published_at = datetime.now(timezone.utc)
    db.flush()
    if authoring.is_minor_template(template):
        authoring.assert_no_empty_minor_requirement(db, template.id)
    return template


def archive(db: Session, template_id: int) -> ChecksheetTemplate:
    """Retires a template (or discards a draft). Never deletes anything; its checksheets, answers and
    PDFs keep pointing at it, and a visit whose frozen package pinned it still finishes on it."""
    template = _get(db, template_id)
    if display_status(template) == ARCHIVED:
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_ALREADY_ARCHIVED", "This template is already archived.")
    template.is_active = False
    template.lifecycle_status = ARCHIVED
    db.commit()
    db.refresh(template)
    return template


def restore(db: Session, template_id: int) -> ChecksheetTemplate:
    """ARCHIVED -> INACTIVE (published, switched off). Switching it on is a separate, checked step, so
    restoring can never create two active templates for the same work."""
    template = _get(db, template_id)
    if display_status(template) != ARCHIVED:
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_NOT_ARCHIVED", "Only an archived template can be restored.")
    template.lifecycle_status = PUBLISHED
    template.is_active = False
    db.commit()
    db.refresh(template)
    return template


def assert_activation_allowed(db: Session, template: ChecksheetTemplate) -> None:
    """Guards the existing is_active toggle (PUT /templates/{id})."""
    if display_status(template) in (DRAFT, ARCHIVED):
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_NOT_PUBLISHED",
                     "A draft is made live by publishing it, and an archived template must be restored first.")
    conflicts = _conflicting_active_templates(db, template, set())
    if conflicts:
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_ACTIVATION_CONFLICT",
                     "Another active template already covers the same work: "
                     + ", ".join(f"{t.template_code} v{t.version} (#{t.id})" for t in conflicts)
                     + ". Deactivate it first.", conflicting_template_ids=[t.id for t in conflicts])


def assert_deletable(db: Session, template: ChecksheetTemplate) -> None:
    """Hard delete only for a template nothing refers to; otherwise archive it."""
    used = db.query(ChecksheetHeader.id).filter(ChecksheetHeader.template_id == template.id).first() is not None
    answered = (db.query(ChecksheetValue.id).join(TemplateField, ChecksheetValue.field_id == TemplateField.id)
                .filter(TemplateField.template_id == template.id).first() is not None)
    rows = db.query(ChecksheetTemplateApplicability.id).filter(
        ChecksheetTemplateApplicability.template_id == template.id).first() is not None
    versions = db.query(ChecksheetTemplate.id).filter(ChecksheetTemplate.previous_version_id == template.id).first() is not None
    if used or answered or rows or versions:
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_IN_USE",
                     "This template has checksheets, applicability or later versions. Archive it instead "
                     "of deleting it.", template_id=template.id)


# ---------------------------------------------------------------------------------- read views ==

def usage(db: Session, template_id: int) -> dict:
    template = _get(db, template_id)
    by_status = dict(db.query(ChecksheetHeader.status, func.count(ChecksheetHeader.id))
                     .filter(ChecksheetHeader.template_id == template.id).group_by(ChecksheetHeader.status).all())
    open_visits = db.query(func.count(func.distinct(ChecksheetHeader.shed_visit_id))).filter(
        ChecksheetHeader.template_id == template.id, ChecksheetHeader.status.in_(OPEN_STATUSES),
        ChecksheetHeader.shed_visit_id.isnot(None)).scalar() or 0
    rows = db.query(ChecksheetTemplateApplicability).filter(
        ChecksheetTemplateApplicability.template_id == template.id).all()
    revised = db.query(func.count(TemplateField.id)).filter(
        TemplateField.template_id == template.id, TemplateField.revision_of_field_id.isnot(None)).scalar() or 0
    versions = (db.query(ChecksheetTemplate).filter(ChecksheetTemplate.template_code == template.template_code)
                .order_by(ChecksheetTemplate.version).all())
    return {
        "template_id": template.id,
        "status": display_status(template),
        "checksheets_by_status": {str(k): v for k, v in by_status.items()},
        "checksheet_count": sum(by_status.values()),
        "open_visit_count": open_visits,
        "applicability": {"active": sum(1 for r in rows if r.is_active), "inactive": sum(1 for r in rows if not r.is_active)},
        "revised_field_count": revised,
        "versions": [{"id": v.id, "version": v.version, "status": display_status(v), "template_name": v.template_name,
                      "previous_version_id": v.previous_version_id, "published_at": v.published_at}
                     for v in versions],
    }


def _comparable(field: TemplateField) -> dict:
    out = {}
    for attr in COMPARED_ATTRIBUTES:
        value = getattr(field, attr)
        out[attr] = getattr(value, "value", value)
    out["parent_key"] = field.parent.field_key if field.parent is not None else None
    return out


def compare(db: Session, template_id: int, other_template_id: int) -> dict:
    """Field-by-field difference between two templates (normally two versions), keyed by field_key."""
    left, right = _get(db, template_id), _get(db, other_template_id)
    a = {f.field_key: _comparable(f) for f in _live_fields(left)}
    b = {f.field_key: _comparable(f) for f in _live_fields(right)}
    changed = []
    for key in sorted(a.keys() & b.keys()):
        diffs = {attr: {"from": a[key][attr], "to": b[key][attr]} for attr in a[key] if a[key][attr] != b[key][attr]}
        if diffs:
            changed.append({"field_key": key, "field_label": b[key]["field_label"], "changes": diffs})
    return {
        "from_template_id": left.id, "to_template_id": right.id,
        "added": [{"field_key": k, "field_label": b[k]["field_label"]} for k in sorted(b.keys() - a.keys())],
        "removed": [{"field_key": k, "field_label": a[k]["field_label"]} for k in sorted(a.keys() - b.keys())],
        "changed": changed,
    }


def preview(db: Session, template_id: int, schedule_variant: str | None = None, loco_model: str | None = None) -> dict:
    """Exactly what a technician's device would receive for this template (whatever its status), split
    into pages, plus the validation report."""
    from app.services.checksheet_template_service import get_template_detail

    detail = get_template_detail(db, template_id, None, schedule_variant=schedule_variant, loco_model=loco_model)
    if detail is None:
        raise _error(status.HTTP_404_NOT_FOUND, "TEMPLATE_NOT_FOUND", "Template not found")
    pages: dict[int, list] = {}
    for f in detail["fields"]:
        pages.setdefault(f.get("page_number") or 1, []).append(f)
    return {
        "template": {k: v for k, v in detail.items() if k != "fields"},
        "pages": [{"page_number": n, "fields": pages[n]} for n in sorted(pages)],
        "field_count": len(detail["fields"]),
        "validation": validate_template(db, template_id),
    }
