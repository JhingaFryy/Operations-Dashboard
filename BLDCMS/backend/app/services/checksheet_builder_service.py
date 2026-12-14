"""Checksheet Builder: one page, one document, one publish transaction.

WHAT IT REPLACES. Configuring one checksheet used to take up to six screens, each committing on its own:
Equipment, Section-Equipment Mapping, Minor Inspection Equipment (slot), Templates, Template Fields and
Template Applicability. A half-finished sequence left live rows behind (an unmapped equipment, a template
with no fields, applicability with no checkpoint). The builder holds the whole configuration as ONE draft
document (checksheet_builder_drafts, migrations/108) and applies it in ONE transaction.

IT CREATES NOTHING NEW FOR THE DEVICE. Publishing writes exactly the rows the existing screens write and
the existing resolvers and Android app already consume:
  MAJOR, equipment   equipment (+ section_equipment_map row) + checksheet_templates.equipment_id/technology
                     (+ maintenance_type) + template_fields. Resolved by major_checksheet_work_service.
  MAJOR, section     checksheet_templates.section_id (equipment NULL) + template_fields.
  MINOR TB / TA      section template + template_fields + checksheet_template_applicability rows
                     (MINOR, variant, TEST_BEFORE / TEST_AFTER).
  MINOR inspection   minor_inspection_equipment slot + template (minor_inspection_equipment_id) + fields +
                     manual checkpoints with their runtime schedules + applicability (SCHEDULE_INSPECTION).

REUSE, NOT COPIES. Field rules come from template_field_service.create_field_in_transaction (schedule,
parent, unique key, options, configuration, installed-client support, Minor checkpoint). Versions come
from template_lifecycle_service._copy; validation and the publish transition from
template_lifecycle_service.validate_template / publish_in_transaction. Equipment and slot rules reuse
those services' own validators.

SAFETY RULES.
  * Nothing existing is overwritten: equipment, mappings and templates are only ever ADDED; a NEW_VERSION
    archives its predecessor exactly as the existing lifecycle does (history keeps pointing at it).
  * An existing mapping is never changed. Equipment already mapped to another section is added to this
    section only with an explicit Admin acknowledgement (allow_shared_mapping); an inactive mapping is
    never silently re-activated.
  * Publish is Admin-only. A Supervisor authors drafts for their own section only (enforced here, from the
    authenticated user row - never from the request).
  * Publish locks the draft row (and a global advisory lock on PostgreSQL), requires the revision the
    Admin reviewed, and returns the existing result for a repeated click - never a second template.
  * Audit rows are written INSIDE the transaction, so a configuration change and its audit record commit
    or roll back together.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.core.request_context import get_request_context
from app.domain.minor_inspection_schedule import UnrecognizedScheduleLabel, materialize_runtime_variants
from app.models.activity_log import ActivityLog
from app.models.checksheet_builder_draft import ChecksheetBuilderDraft
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import (
    VALID_SCHEDULE_VARIANTS,
    ChecksheetTemplateApplicability,
)
from app.models.equipment import Equipment
from app.models.minor_inspection import (
    SOURCE_CODE_PATTERN,
    MinorInspectionEquipment,
    MinorInspectionInstanceField,
    canonical_loco_model,
)
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField
from app.models.user import User
from app.schemas.checksheet_builder import BuilderDocument, BuilderField
from app.schemas.template_field import TemplateFieldCreate, TemplateFieldType
from app.security.section_scope import supervisor_section_id
from app.services import minor_template_authoring as authoring
from app.services import template_field_revision as revision
from app.services import template_lifecycle_service as lifecycle
from app.services.template_field_service import create_field_in_transaction

DRAFT, PUBLISHED, DISCARDED = "DRAFT", "PUBLISHED", "DISCARDED"
SUBMITTED, RETURNED = "SUBMITTED", "RETURNED"
# Open (still editable) states. Review cycle: DRAFT -> SUBMITTED -> (RETURNED -> SUBMITTED)* -> PUBLISHED.
OPEN_STATES = (DRAFT, SUBMITTED, RETURNED)
PUBLISHABLE_STATES = (DRAFT, SUBMITTED)
REVIEW_NOTE_MAX = 1000
MINOR_STAGES = {"INSPECTION": ("SCHEDULE_INSPECTION",), "TEST_BEFORE": ("TEST_BEFORE",), "TEST_AFTER": ("TEST_AFTER",),
                "TEST_BEFORE_AND_AFTER": ("TEST_BEFORE", "TEST_AFTER")}
KIND_LABEL = {"INSPECTION": "Minor Inspection", "TEST_BEFORE": "Test Before", "TEST_AFTER": "Test After",
              "TEST_BEFORE_AND_AFTER": "Test Before and Test After"}
MAPPING_TECHNOLOGY = {"3_PHASE": "3-Phase", "CONVENTIONAL": "Conventional"}
TECHNOLOGY_LABEL = {"3_PHASE": "3-Phase", "CONVENTIONAL": "Conventional"}
TEMPLATE_CODE_MAX = 50
PUBLISH_LOCK_KEY = 108_000_108  # pg_advisory_xact_lock key: one builder publish at a time, shed-wide

# Every type the backend accepts is rendered by the installed Android app (renderer/FieldType.kt
# fromBackendValue maps each to a component; anything else would render as "unsupported").
ANDROID_FIELD_TYPES = tuple(t.value for t in TemplateFieldType)
ANSWERLESS_TYPES = ("group",)


def _error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


# ===================================================================================== scope ==

def assert_section_in_scope(user: User, section_id: int | None) -> None:
    """A Supervisor works only inside their own section (derived from their user row)."""
    own = supervisor_section_id(user)
    if own is not None and section_id != own:
        raise _error(status.HTTP_403_FORBIDDEN, "SECTION_OUT_OF_SCOPE",
                     "You can configure checksheets only for your own section.")


def _visible_drafts(db: Session, user: User):
    query = db.query(ChecksheetBuilderDraft)
    own = supervisor_section_id(user)
    if own is not None:
        query = query.filter(ChecksheetBuilderDraft.section_id == own)
    return query


def get_draft_for(db: Session, user: User, draft_id: int, lock: bool = False) -> ChecksheetBuilderDraft:
    query = _visible_drafts(db, user).filter(ChecksheetBuilderDraft.id == draft_id)
    if lock:
        query = query.with_for_update()
    draft = query.first()
    if draft is None:
        raise _error(status.HTTP_404_NOT_FOUND, "DRAFT_NOT_FOUND", "Checksheet Builder draft not found.")
    return draft


# ================================================================================ lookups ==

def options(db: Session, user: User) -> dict:
    own = supervisor_section_id(user)
    sections = db.query(Section).order_by(Section.name)
    if own is not None:
        sections = sections.filter(Section.id == own)
    from app.models.locomotive import Locomotive
    models = sorted({(canonical_loco_model(m), t) for m, t in
                     db.query(Locomotive.loco_model, Locomotive.technology).distinct() if canonical_loco_model(m)})
    return {
        "sections": [{"id": s.id, "name": s.name} for s in sections],
        "technologies": [{"value": k, "label": v} for k, v in TECHNOLOGY_LABEL.items()],
        "schedule_variants": list(VALID_SCHEDULE_VARIANTS),
        "minor_kinds": [{"value": k, "label": v} for k, v in KIND_LABEL.items()],
        "loco_models": [{"value": m, "technology": t} for m, t in models],
        "field_types": list(ANDROID_FIELD_TYPES),
        "can_publish": user.role == "Admin",
        "can_create_equipment": user.role == "Admin",
        "own_section_id": own,
    }


def search_equipment(db: Session, user: User, q: str | None, technology: str | None) -> list[dict]:
    """Existing equipment with every section it is mapped to (so sharing is visible before choosing)."""
    query = db.query(Equipment).filter(Equipment.is_active.is_(True))
    if q:
        like = f"%{q.strip().lower()}%"
        query = query.filter(func.lower(Equipment.equipment_name).like(like)
                             | func.lower(Equipment.equipment_code).like(like))
    rows = query.order_by(Equipment.equipment_name).limit(50).all()
    result = []
    for eq in rows:
        maps = db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id == eq.id).all()
        mappings = [{"section_id": m.section_id, "section_name": m.section.name if m.section else None,
                     "technology": m.technology, "is_active": bool(m.is_active)} for m in maps
                    if technology is None or m.technology == MAPPING_TECHNOLOGY.get(technology, technology)]
        result.append({"id": eq.id, "code": eq.equipment_code, "name": eq.equipment_name, "mappings": mappings})
    return result


def list_slots(db: Session, user: User, section_id: int, technology: str) -> list[dict]:
    assert_section_in_scope(user, section_id)
    rows = (db.query(MinorInspectionEquipment)
            .filter(MinorInspectionEquipment.section_id == section_id,
                    MinorInspectionEquipment.technology == technology,
                    MinorInspectionEquipment.is_active.is_(True))
            .order_by(MinorInspectionEquipment.display_order).all())
    return [{"id": s.id, "name": s.name, "code": s.source_code, "loco_models": s.loco_models} for s in rows]


def list_source_templates(db: Session, user: User, q: str | None) -> list[dict]:
    """Templates that can be cloned or versioned (published or archived; never another draft)."""
    query = db.query(ChecksheetTemplate).filter(ChecksheetTemplate.lifecycle_status != lifecycle.DRAFT)
    own = supervisor_section_id(user)
    if own is not None:
        mapped = db.query(SectionEquipmentMap.equipment_id).filter(SectionEquipmentMap.section_id == own)
        query = query.filter((ChecksheetTemplate.section_id == own) | ChecksheetTemplate.equipment_id.in_(mapped))
    if q:
        like = f"%{q.strip().lower()}%"
        query = query.filter(func.lower(ChecksheetTemplate.template_name).like(like)
                             | func.lower(ChecksheetTemplate.template_code).like(like))
    rows = query.order_by(ChecksheetTemplate.template_name, ChecksheetTemplate.version.desc()).limit(60).all()
    return [{"id": t.id, "code": t.template_code, "version": t.version, "name": t.template_name,
             "status": lifecycle.display_status(t), "technology": t.technology,
             "section_name": t.section.name if t.section else None,
             "equipment_name": t.equipment.equipment_name if t.equipment else None,
             "minor_slot_name": t.minor_inspection_equipment.name if t.minor_inspection_equipment else None}
            for t in rows]


def _field_to_builder(db: Session, f: TemplateField, schedule: str | None, metadata: bool) -> dict:
    return {
        "client_id": f"f{f.id}", "source_field_id": f.id, "field_key": f.field_key, "field_label": f.field_label,
        "field_type": authoring._type_value(f.field_type), "required": bool(f.required), "unit": f.unit,
        "default_value": f.default_value, "options": revision.split_options(f.options), "help_text": f.help_text,
        "min_value": f.min_value, "max_value": f.max_value, "decimal_precision": f.decimal_precision,
        "standard_value": f.standard_value, "authority_reference": f.authority_reference,
        "validation_message": f.validation_message,
        "parent_client_id": f"f{f.parent_field_id}" if f.parent_field_id else None,
        "page_number": f.page_number or 1, "schedule_label": schedule, "loco_models": f.loco_models,
        "instance_metadata": metadata,
    }


def template_as_document(db: Session, user: User, template_id: int, mode: str) -> dict:
    """A builder document pre-filled from an existing template, for CLONE or NEW_VERSION."""
    t = db.get(ChecksheetTemplate, template_id)
    if t is None:
        raise _error(status.HTTP_404_NOT_FOUND, "TEMPLATE_NOT_FOUND", "Template not found.")
    section_id = t.section_id
    if section_id is None and t.equipment_id is not None:
        own = supervisor_section_id(user)
        maps = db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id == t.equipment_id,
                                                    SectionEquipmentMap.is_active.is_(True)).all()
        section_id = own if own in {m.section_id for m in maps} else (maps[0].section_id if len(maps) == 1 else None)
    assert_section_in_scope(user, section_id)
    rows = (db.query(ChecksheetTemplateApplicability)
            .filter(ChecksheetTemplateApplicability.template_id == t.id,
                    ChecksheetTemplateApplicability.is_active.is_(True)).all())
    is_minor = bool(rows) or t.minor_inspection_equipment_id is not None
    all_rows = (db.query(ChecksheetTemplateApplicability)
                .filter(ChecksheetTemplateApplicability.template_id == t.id).all())
    stages = tuple(sorted({r.workflow_stage_type for r in all_rows})) or (
        ("SCHEDULE_INSPECTION",) if t.minor_inspection_equipment_id else ())
    kind = next((k for k, v in MINOR_STAGES.items() if tuple(sorted(v)) == stages), None) if is_minor else None
    per_stage = {st: sorted(r.schedule_variant for r in rows if r.workflow_stage_type == st) for st in stages}
    if is_minor and (kind is None or len({tuple(v) for v in per_stage.values()}) > 1
                     or (stages == ("SCHEDULE_INSPECTION",) and t.minor_inspection_equipment_id is None)):
        raise _error(status.HTTP_409_CONFLICT, "UNSUPPORTED_TEMPLATE_SHAPE",
                     "This template has a configuration the Checksheet Builder does not model (for example a Minor "
                     "Inspection template attached to Major equipment instead of a Minor Inspection slot, or different "
                     "schedules per stage). Manage it on the Templates, Template Fields and Applicability pages.")
    fields = []
    for f in lifecycle._live_fields(t):
        cp = authoring.checkpoint_for_field(db, f.id)
        schedule = authoring.runtime_schedule_label([s.schedule_variant for s in cp.schedules]) if cp else None
        meta = db.query(MinorInspectionInstanceField.id).filter(
            MinorInspectionInstanceField.template_field_id == f.id).first() is not None
        fields.append(_field_to_builder(db, f, schedule, meta))
    if mode == "CLONE":
        # A clone is a new template: no provenance, no link to the source rows.
        for f in fields:
            f["source_field_id"] = None
            f["instance_metadata"] = False
    technology = lifecycle.normalize_technology(t.technology)
    return {
        "basic": {"name": t.template_name if mode == "NEW_VERSION" else f"{t.template_name} (copy)"[:100],
                  "description": t.description, "schedule_family": "MINOR" if is_minor else "MAJOR",
                  "minor_kind": kind, "schedule_variants": sorted({r.schedule_variant for r in rows}),
                  "required": all(r.is_required for r in rows) if rows else True,
                  "maintenance_type": t.maintenance_type, "section_id": section_id,
                  "technology": technology if technology in TECHNOLOGY_LABEL else None,
                  "loco_models": list(t.minor_inspection_equipment.loco_models or [])
                  if t.minor_inspection_equipment else []},
        "equipment": {"mode": "EXISTING" if t.equipment_id else "NONE", "equipment_id": t.equipment_id,
                      "slot_mode": "EXISTING", "slot_id": t.minor_inspection_equipment_id,
                      "performa_variant": t.minor_inspection_performa_variant},
        "template": {"mode": mode, "source_template_id": t.id,
                     "template_code": t.template_code if mode == "NEW_VERSION" else None},
        "fields": fields,
    }


# ================================================================================== drafts ==

def list_drafts(db: Session, user: User, include_closed: bool = False, section_id: int | None = None,
                status_filter: str | None = None) -> list[dict]:
    """Admin: every section (optionally one). Supervisor: own section only (the filter cannot widen it)."""
    query = _visible_drafts(db, user)
    if section_id is not None:
        query = query.filter(ChecksheetBuilderDraft.section_id == section_id)
    if status_filter:
        query = query.filter(ChecksheetBuilderDraft.status == status_filter.upper())
    elif not include_closed:
        query = query.filter(ChecksheetBuilderDraft.status.in_(OPEN_STATES))
    rows = query.order_by(ChecksheetBuilderDraft.updated_at.desc()).limit(200).all()
    names = _user_names(db, rows)
    return [draft_summary(d, names) for d in rows]


def _user_names(db: Session, drafts: list[ChecksheetBuilderDraft]) -> dict[int, str]:
    ids = {i for d in drafts for i in (d.created_by, d.updated_by, d.submitted_by, d.reviewed_by, d.published_by) if i}
    if not ids:
        return {}
    return {u.id: f"{u.name} ({u.role})" for u in db.query(User).filter(User.id.in_(ids))}


def draft_summary(d: ChecksheetBuilderDraft, names: dict[int, str] | None = None) -> dict:
    names = names or {}
    return {"id": d.id, "name": d.name, "schedule_family": d.schedule_family, "section_id": d.section_id,
            "status": d.status, "revision": d.revision, "created_at": d.created_at, "updated_at": d.updated_at,
            "created_by_name": names.get(d.created_by), "updated_by_name": names.get(d.updated_by),
            "submitted_by_name": names.get(d.submitted_by), "submitted_at": d.submitted_at,
            "review_note": d.review_note, "reviewed_by_name": names.get(d.reviewed_by), "reviewed_at": d.reviewed_at,
            "published_template_id": d.published_template_id, "published_by_name": names.get(d.published_by),
            "published_at": d.published_at}


def draft_detail(db: Session, d: ChecksheetBuilderDraft) -> dict:
    return {**draft_summary(d, _user_names(db, [d])), "document": d.payload}


def _audit(db: Session, user: User, action: str, *, entity_type: str, entity_id: int | None,
           section_id: int | None, description: str, new_value: dict | None = None,
           old_value: dict | None = None, metadata: dict | None = None) -> None:
    """An activity_logs row added to the CURRENT transaction (unlike log_activity, which commits)."""
    ctx = get_request_context()
    db.add(ActivityLog(
        action=action, entity_type=entity_type, entity_id=entity_id, user_id=user.id,
        section_id=section_id if section_id is not None else user.section_id, description=description,
        old_value=old_value, new_value=new_value, activity_metadata=metadata,
        ip_address=ctx.client_ip if ctx.client_ip not in (None, "-", "unknown") else None,
        user_agent=ctx.user_agent if ctx.user_agent not in (None, "-", "unknown") else None))


def save_draft(db: Session, user: User, document: BuilderDocument, draft_id: int | None,
               expected_revision: int | None) -> ChecksheetBuilderDraft:
    """Incomplete documents are allowed (that is what a draft is for); only scope is enforced."""
    basic = document.basic
    assert_section_in_scope(user, basic.section_id)
    payload = document.model_dump(mode="json")
    name = (basic.name or "").strip()[:100] or "Untitled checksheet"
    now = datetime.now(timezone.utc)
    if draft_id is None:
        draft = ChecksheetBuilderDraft(name=name, schedule_family=basic.schedule_family, section_id=basic.section_id,
                                       payload=payload, status=DRAFT, revision=1, created_by=user.id,
                                       updated_by=user.id, created_at=now, updated_at=now)
        db.add(draft)
        db.flush()
        _audit(db, user, "BUILDER_DRAFT_CREATED", entity_type="checksheet_builder_draft", entity_id=draft.id,
               section_id=basic.section_id, description=f"{user.employee_id} created Checksheet Builder draft '{name}'")
    else:
        draft = _open_draft_at_revision(db, user, draft_id, expected_revision)
        # A Supervisor who edits a submitted or returned draft takes it back to DRAFT (it must be submitted
        # again, so an Admin never publishes something they did not review). An Admin's edit keeps the state.
        if user.role != "Admin" and draft.status in (SUBMITTED, RETURNED):
            draft.status = DRAFT
        draft.name, draft.schedule_family, draft.section_id = name, basic.schedule_family, basic.section_id
        draft.payload, draft.revision, draft.updated_by, draft.updated_at = payload, draft.revision + 1, user.id, now
        _audit(db, user, "BUILDER_DRAFT_UPDATED", entity_type="checksheet_builder_draft", entity_id=draft.id,
               section_id=basic.section_id, description=f"{user.employee_id} saved Checksheet Builder draft '{name}'",
               metadata={"revision": draft.revision})
    db.commit()
    db.refresh(draft)
    return draft


def _open_draft_at_revision(db: Session, user: User, draft_id: int, expected_revision: int | None,
                            allowed: tuple[str, ...] = OPEN_STATES) -> ChecksheetBuilderDraft:
    draft = get_draft_for(db, user, draft_id, lock=True)
    if draft.status not in allowed:
        raise _error(status.HTTP_409_CONFLICT, "DRAFT_CLOSED", f"This draft is {draft.status.lower()}.")
    if expected_revision is None or expected_revision != draft.revision:
        raise _error(status.HTTP_409_CONFLICT, "DRAFT_CHANGED",
                     "This draft was changed elsewhere. Reload it first.", revision=draft.revision)
    return draft


def submit_draft(db: Session, user: User, draft_id: int, expected_revision: int) -> ChecksheetBuilderDraft:
    """The author asks an Admin to review (DRAFT or RETURNED -> SUBMITTED). Writes no configuration."""
    draft = _open_draft_at_revision(db, user, draft_id, expected_revision, allowed=(DRAFT, RETURNED))
    now = datetime.now(timezone.utc)
    draft.status, draft.submitted_by, draft.submitted_at = SUBMITTED, user.id, now
    draft.revision, draft.updated_by, draft.updated_at = draft.revision + 1, user.id, now
    _audit(db, user, "BUILDER_DRAFT_SUBMITTED", entity_type="checksheet_builder_draft", entity_id=draft.id,
           section_id=draft.section_id, description=f"{user.employee_id} submitted draft '{draft.name}' for Admin review",
           metadata={"revision": draft.revision})
    db.commit()
    db.refresh(draft)
    return draft


def return_draft(db: Session, user: User, draft_id: int, expected_revision: int, note: str) -> ChecksheetBuilderDraft:
    """Admin only: send a draft back to its section for correction, with a note (-> RETURNED)."""
    if user.role != "Admin":
        raise _error(status.HTTP_403_FORBIDDEN, "ADMIN_REQUIRED", "Only an Admin can return a draft.")
    note = (note or "").strip()
    if not note:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "REVIEW_NOTE_REQUIRED", "Say what needs correcting.")
    if len(note) > REVIEW_NOTE_MAX:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "REVIEW_NOTE_TOO_LONG",
                     f"The note must be at most {REVIEW_NOTE_MAX} characters.")
    draft = _open_draft_at_revision(db, user, draft_id, expected_revision, allowed=(DRAFT, SUBMITTED))
    now = datetime.now(timezone.utc)
    draft.status, draft.review_note, draft.reviewed_by, draft.reviewed_at = RETURNED, note, user.id, now
    draft.revision, draft.updated_by, draft.updated_at = draft.revision + 1, user.id, now
    _audit(db, user, "BUILDER_DRAFT_RETURNED", entity_type="checksheet_builder_draft", entity_id=draft.id,
           section_id=draft.section_id, description=f"{user.employee_id} returned draft '{draft.name}' for correction",
           new_value={"review_note": note}, metadata={"revision": draft.revision})
    db.commit()
    db.refresh(draft)
    return draft


def discard_draft(db: Session, user: User, draft_id: int) -> ChecksheetBuilderDraft:
    draft = get_draft_for(db, user, draft_id, lock=True)
    if draft.status not in OPEN_STATES:
        raise _error(status.HTTP_409_CONFLICT, "DRAFT_CLOSED", f"This draft is {draft.status.lower()}.")
    draft.status, draft.updated_by, draft.updated_at = DISCARDED, user.id, datetime.now(timezone.utc)
    _audit(db, user, "BUILDER_DRAFT_DISCARDED", entity_type="checksheet_builder_draft", entity_id=draft.id,
           section_id=draft.section_id, description=f"{user.employee_id} discarded draft '{draft.name}'")
    db.commit()
    db.refresh(draft)
    return draft


# ==================================================================================== plan ==

def _slug_key(label: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", (label or "").lower()).strip("_")
    return (key or "field")[:90]


def _normalized_name(name: str | None) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split())


def _generated_code(db: Session, section: Section | None, name: str) -> str:
    stem = re.sub(r"[^A-Z0-9]+", "_", f"CB_{section.code if section else 'GEN'}_{name}".upper()).strip("_")[:44]
    code, n = stem, 1
    while db.query(ChecksheetTemplate.id).filter(func.upper(ChecksheetTemplate.template_code) == code).first():
        n += 1
        code = f"{stem}_{n}"
    return code


def ordered_fields(fields: list[BuilderField]) -> list[BuilderField]:
    """Document order with every heading's children placed directly after it (the contiguity the
    existing ordering service requires)."""
    by_parent: dict[str | None, list[BuilderField]] = {}
    ids = {f.client_id for f in fields}
    for f in fields:
        parent = f.parent_client_id if f.parent_client_id in ids else None
        by_parent.setdefault(parent, []).append(f)
    out: list[BuilderField] = []
    seen: set[str] = set()

    def walk(parent):
        for f in by_parent.get(parent, []):
            if f.client_id in seen:
                continue
            seen.add(f.client_id)
            out.append(f)
            walk(f.client_id)
    walk(None)
    out.extend(f for f in fields if f.client_id not in seen)  # cycles: reported by plan()
    return out


def plan(db: Session, user: User, document: BuilderDocument) -> dict:
    """Validates the whole document and lists exactly what publishing would write. Writes nothing."""
    errors: list[str] = []
    warnings: list[str] = []
    compatibility: list[str] = []
    changes: list[dict] = []
    needs_admin: list[str] = []
    b, e, t = document.basic, document.equipment, document.template
    family = b.schedule_family
    is_admin = user.role == "Admin"

    # ---- A. basic information
    name = (b.name or "").strip()
    if not name:
        errors.append("Enter a checksheet name.")
    elif len(name) > 100:
        errors.append("The checksheet name must be at most 100 characters.")
    section = db.get(Section, b.section_id) if b.section_id is not None else None
    if section is None:
        errors.append("Choose a section.")
    if supervisor_section_id(user) is not None and b.section_id != supervisor_section_id(user):
        errors.append("You can configure checksheets only for your own section.")
    if b.technology not in TECHNOLOGY_LABEL:
        errors.append("Choose the locomotive technology.")
    models = []
    for m in b.loco_models or []:
        c = canonical_loco_model(m)
        if c and c not in models:
            models.append(c)
    stage = None
    stages: tuple[str, ...] = ()
    variants = sorted(set(b.schedule_variants or []), key=VALID_SCHEDULE_VARIANTS.index
                      if all(v in VALID_SCHEDULE_VARIANTS for v in b.schedule_variants or []) else None)
    if family == "MINOR":
        stages = MINOR_STAGES.get(b.minor_kind or "", ())
        stage = stages[0] if stages else None
        if stage is None:
            errors.append("Choose Minor Inspection, Test Before, Test After, or Test Before and Test After.")
        bad = [v for v in b.schedule_variants or [] if v not in VALID_SCHEDULE_VARIANTS]
        if bad:
            errors.append(f"Unknown schedule type(s): {', '.join(bad)}.")
        if not variants:
            errors.append("Choose at least one schedule type (IA, IA0, IB, IC, IC0).")
        if b.maintenance_type:
            warnings.append("Maintenance type applies to Major checksheets only and is ignored.")
    else:
        if b.schedule_variants:
            warnings.append("Schedule types apply to Minor checksheets; Major checksheets serve every IOH/TOH visit.")
        if b.maintenance_type and len(b.maintenance_type.strip()) > 20:
            errors.append("Maintenance type must be at most 20 characters.")
    tech_map = MAPPING_TECHNOLOGY.get(b.technology or "")

    # ---- C. template mode (checked before equipment: a version inherits its identity)
    source = None
    if t.mode in ("CLONE", "NEW_VERSION"):
        source = db.get(ChecksheetTemplate, t.source_template_id) if t.source_template_id else None
        if source is None:
            errors.append("Choose the template to clone or to version.")
    if t.mode == "NEW_VERSION" and source is not None:
        status_now = lifecycle.display_status(source)
        if status_now not in (lifecycle.PUBLISHED, lifecycle.INACTIVE):
            errors.append(f"Only a published template can get a new version (this one is {status_now.lower()}).")
        pending = db.query(ChecksheetTemplate.id).filter(ChecksheetTemplate.previous_version_id == source.id,
                                                          ChecksheetTemplate.lifecycle_status == lifecycle.DRAFT).first()
        if pending:
            errors.append(f"A draft of the next version already exists (template #{pending[0]}); finish or archive it "
                          "on the Templates page first.")
        if lifecycle.normalize_technology(source.technology) != b.technology:
            errors.append("A new version keeps its template's technology.")
        if (source.equipment_id or None) != (e.equipment_id if e.mode == "EXISTING" else None) \
                or (source.minor_inspection_equipment_id or None) != (e.slot_id if family == "MINOR" and stage ==
                                                                       "SCHEDULE_INSPECTION" else None):
            errors.append("A new version keeps its template's equipment. To configure other equipment, clone instead.")
        if source.section_id is not None and source.section_id != b.section_id:
            errors.append("A new version keeps its template's section.")
        src_stages = tuple(sorted({r.workflow_stage_type for r in db.query(ChecksheetTemplateApplicability).filter(
            ChecksheetTemplateApplicability.template_id == source.id)}))
        if src_stages and src_stages != tuple(sorted(stages)):
            errors.append("A new version keeps its template's Minor stage(s) (Inspection / Test Before / Test After).")
        if not src_stages and family == "MINOR" and source.minor_inspection_equipment_id is None:
            errors.append("A new version keeps its template's schedule family (this template is a Major checksheet).")
        open_count = db.query(func.count(ChecksheetHeader.id)).filter(
            ChecksheetHeader.template_id == source.id, ChecksheetHeader.status.in_(lifecycle.OPEN_STATUSES)).scalar()
        changes.append({"kind": "archive_template", "text": f"Archive {source.template_code} v{source.version} when "
                        f"v{lifecycle._next_version(db, source.template_code)} is published (its history is kept)."})
        if open_count:
            warnings.append(f"{open_count} open checksheet(s) use version {source.version}; they finish on it. New work "
                            "uses the new version.")
        code = source.template_code
    else:
        code = (t.template_code or "").strip().upper() or (_generated_code(db, section, name) if name else "")
        if len(code) > TEMPLATE_CODE_MAX:
            errors.append(f"The template code must be at most {TEMPLATE_CODE_MAX} characters.")
        if code and db.query(ChecksheetTemplate.id).filter(func.upper(ChecksheetTemplate.template_code) == code).first():
            errors.append(f"Template code {code} is already used. Choose another, or create a new version of it.")

    # ---- B. equipment
    equipment_label = None
    if family == "MAJOR":
        if e.mode == "EXISTING":
            eq = db.get(Equipment, e.equipment_id) if e.equipment_id else None
            if eq is None or not eq.is_active:
                errors.append("Choose active equipment.")
            else:
                equipment_label = eq.equipment_name
                maps = db.query(SectionEquipmentMap).filter(SectionEquipmentMap.equipment_id == eq.id,
                                                            SectionEquipmentMap.technology == tech_map).all()
                here = [m for m in maps if m.section_id == b.section_id]
                elsewhere = [m for m in maps if m.section_id != b.section_id and m.is_active]
                if here and here[0].is_active:
                    changes.append({"kind": "use_mapping", "text": f"Use the existing mapping of {eq.equipment_name} "
                                    f"to {section.name if section else 'this section'} ({tech_map})."})
                elif here:
                    errors.append(f"{eq.equipment_name} has an INACTIVE mapping to this section ({tech_map}). It is not "
                                  "re-activated automatically: re-activate it on Section-Equipment Mapping first.")
                else:
                    if elsewhere:
                        names = ", ".join(sorted({m.section.name for m in elsewhere if m.section}))
                        if not e.allow_shared_mapping:
                            errors.append(f"{eq.equipment_name} is already mapped to {names} ({tech_map}). Adding it to "
                                          "this section shares it; confirm 'share this equipment' to continue. The "
                                          "existing mapping is never changed.")
                        needs_admin.append(f"Share {eq.equipment_name}, already used by {names}")
                    needs_admin.append(f"Map {eq.equipment_name} to {section.name if section else 'the section'}")
                    changes.append({"kind": "create_mapping", "text": f"Map {eq.equipment_name} to "
                                    f"{section.name if section else '?'} ({tech_map})."})
        elif e.mode == "NEW":
            code_e = (e.new_code or "").strip()
            name_e = " ".join((e.new_name or "").split())
            if not code_e or not name_e:
                errors.append("Enter the new equipment's code and name.")
            elif len(code_e) > 20:
                errors.append("Equipment code must be at most 20 characters.")
            else:
                dup = db.query(Equipment).filter(func.lower(Equipment.equipment_code) == code_e.lower()).first()
                if dup:
                    errors.append(f"Equipment code {code_e} is already used by {dup.equipment_name}. Select that "
                                  "equipment instead.")
                same = [x for x in db.query(Equipment).filter(Equipment.is_active.is_(True))
                        if _normalized_name(x.equipment_name) == _normalized_name(name_e)]
                if same:
                    errors.append(f"Equipment named '{same[0].equipment_name}' ({same[0].equipment_code}) already exists. "
                                  "Select it instead of creating a duplicate.")
                equipment_label = name_e
            needs_admin.append("Create new equipment")
            changes.append({"kind": "create_equipment", "text": f"Create equipment {name_e or '?'} ({code_e or '?'})."})
            changes.append({"kind": "create_mapping", "text": f"Map it to {section.name if section else '?'} ({tech_map})."})
        else:
            changes.append({"kind": "section_template", "text": "Section-level checksheet (no equipment)."})
        if e.mode != "NONE" and b.maintenance_type:
            changes.append({"kind": "maintenance_type", "text": f"Maintenance type {b.maintenance_type.strip().upper()}."})
    elif stage == "SCHEDULE_INSPECTION":
        if e.slot_mode == "EXISTING":
            slot = db.get(MinorInspectionEquipment, e.slot_id) if e.slot_id else None
            if slot is None:
                errors.append("Choose the Minor Inspection equipment.")
            elif not slot.is_active:
                errors.append(f"Minor Inspection equipment '{slot.name}' is inactive. Re-activate it on the Minor "
                              "Inspection Equipment page first.")
            else:
                equipment_label = slot.name
                if slot.section_id != b.section_id or slot.technology != b.technology:
                    errors.append("That Minor Inspection equipment belongs to another section or technology.")
                if t.mode != "NEW_VERSION":
                    clash = db.query(ChecksheetTemplate).filter(
                        ChecksheetTemplate.minor_inspection_equipment_id == slot.id,
                        ChecksheetTemplate.is_active.is_(True)).all()
                    clash = [x for x in clash if (x.minor_inspection_performa_variant or "") ==
                             ((e.performa_variant or "").strip())]
                    if clash:
                        errors.append(f"{slot.name} already has an active checksheet ({clash[0].template_code}). "
                                      "Create a new version of it, or give this one a performa variant.")
        else:
            nm = " ".join((e.new_slot_name or "").split())
            cd = (e.new_slot_code or "").strip().upper()
            if not nm or not re.match(SOURCE_CODE_PATTERN, cd or "-"):
                errors.append("Enter the new Minor Inspection equipment's name and a code (A-Z, 0-9, _; starts with a letter).")
            elif db.query(MinorInspectionEquipment.id).filter(
                    MinorInspectionEquipment.section_id == b.section_id,
                    MinorInspectionEquipment.technology == b.technology,
                    func.upper(MinorInspectionEquipment.source_code) == cd).first():
                errors.append(f"Code {cd} is already used by Minor Inspection equipment in this section.")
            elif any(_normalized_name(s.name) == _normalized_name(nm) for s in db.query(MinorInspectionEquipment).filter(
                    MinorInspectionEquipment.section_id == b.section_id,
                    MinorInspectionEquipment.technology == b.technology)):
                errors.append(f"Minor Inspection equipment named '{nm}' already exists in this section. Select it.")
            equipment_label = nm
            needs_admin.append("Create Minor Inspection equipment")
            changes.append({"kind": "create_slot", "text": f"Create Minor Inspection equipment {nm or '?'} ({cd or '?'})"
                            + (f" for {', '.join(models)}" if models else "") + "."})
    elif family == "MINOR" and e.mode != "NONE":
        errors.append("Test Before / Test After checksheets belong to the section, not to equipment.")

    # ---- locomotive types: say plainly when the choice is NOT a filter (it is stored in the draft only).
    if models:
        tech_label = TECHNOLOGY_LABEL.get(b.technology or "", "the chosen technology")
        if family == "MINOR" and stage == "SCHEDULE_INSPECTION" and e.slot_mode == "NEW":
            pass  # applied: the new Minor Inspection equipment is created for these types (see create_slot)
        else:
            if family == "MAJOR":
                why = (f"a Major checksheet is offered to every {tech_label} locomotive whose section has this "
                       "equipment; there is no locomotive-type filter at checksheet level")
            elif stage == "SCHEDULE_INSPECTION":
                slot_row = db.get(MinorInspectionEquipment, e.slot_id) if e.slot_id else None
                own = ", ".join(slot_row.loco_models) if slot_row is not None and slot_row.loco_models else "all types"
                why = f"the existing Minor Inspection equipment's own locomotive types apply ({own})"
            else:
                why = (f"a {KIND_LABEL.get(b.minor_kind or '', 'Minor')} checksheet is offered on every {tech_label} "
                       "locomotive on the chosen schedules")
            warnings.append(f"Locomotive types ({', '.join(models)}) are for information only and are NOT applied: "
                            f"{why}. To limit individual checkpoints, set locomotive types on those checkpoints.")
    if any(f.loco_models and f.field_type != "group" for f in document.fields):
        compatibility.append("Checkpoints limited to locomotive types: Android 1.13 still shows them on every "
                             "locomotive. When the checksheet is submitted, answers from other locomotive types are "
                             "discarded and the checkpoint is not required for them.")

    # ---- D. fields
    fields = document.fields
    by_id = {f.client_id: f for f in fields}
    # A NEW_VERSION carries rows that are live in production today. What the existing editor accepts for an
    # UNCHANGED row (duplicate keys, required + model-scoped rows) must not block the version; new rows and
    # changed scopes get the strict rules (template_field_revision.assert_supported_by_installed_clients).
    src_rows = {f.id: f for f in source.fields} if (t.mode == "NEW_VERSION" and source is not None) else {}
    key_owners: dict[str, list[BuilderField]] = {}
    if len(by_id) != len(fields):
        errors.append("Two fields share an internal id; reload the page.")
    keys: dict[str, int] = {}
    answerable = 0
    for f in fields:
        label = (f.field_label or "").strip() or "(unnamed field)"
        ftype = (f.field_type or "").strip().lower()
        key = (f.field_key or "").strip() or _slug_key(f.field_label)
        keys[key] = keys.get(key, 0) + 1
        key_owners.setdefault(key, []).append(f)
        if ftype not in ANDROID_FIELD_TYPES:
            errors.append(f"{label}: type '{f.field_type}' is not supported by the Android app.")
            continue
        if ftype not in ANSWERLESS_TYPES and not f.instance_metadata:
            answerable += 1
        if not (f.field_label or "").strip():
            errors.append("A field has no label.")
        if f.parent_client_id:
            parent = by_id.get(f.parent_client_id)
            if parent is None or (parent.field_type or "").lower() != "group":
                errors.append(f"{label}: it is placed under something that is not a heading.")
            seen, cur = set(), f
            while cur is not None and cur.parent_client_id:
                if cur.client_id in seen:
                    errors.append(f"{label}: headings are nested in a loop.")
                    break
                seen.add(cur.client_id)
                cur = by_id.get(cur.parent_client_id)
        opts = [o.strip() for o in f.options or [] if o.strip()]
        if ftype in authoring.OPTION_TYPES:
            if len(opts) < 2 or len(set(opts)) != len(opts):
                errors.append(f"{label}: a dropdown needs at least two different options.")
            if any("," in o for o in opts):
                errors.append(f"{label}: an option cannot contain a comma (the app splits options on commas).")
        if f.min_value is not None and f.max_value is not None and f.min_value > f.max_value:
            errors.append(f"{label}: the minimum is above the maximum.")
        if f.decimal_precision is not None and not 0 <= f.decimal_precision <= 6:
            errors.append(f"{label}: decimal places must be 0-6.")
        src = src_rows.get(f.source_field_id) if f.source_field_id is not None else None
        unchanged_scope = src is not None and (bool(src.required), src.loco_models or None) == (
            bool(f.required), [canonical_loco_model(m) for m in f.loco_models] if f.loco_models else None)
        if f.required and f.loco_models and not unchanged_scope:
            errors.append(f"{label}: a REQUIRED field cannot be limited to some locomotive types (the installed "
                          "Android app shows it to every type). Make it optional.")
        if stage == "SCHEDULE_INSPECTION" and ftype not in ANSWERLESS_TYPES and not f.instance_metadata:
            try:
                fv = set(materialize_runtime_variants(f.schedule_label or ""))
            except UnrecognizedScheduleLabel:
                errors.append(f"{label}: choose the Minor schedule it applies to (e.g. IA/IB/IC or IC).")
            else:
                if variants and not fv & set(variants):
                    warnings.append(f"{label}: its schedule ({f.schedule_label}) matches none of the selected schedule types.")
        elif f.schedule_label and stage != "SCHEDULE_INSPECTION":
            warnings.append(f"{label}: a per-checkpoint schedule applies only to Minor Inspection and is ignored.")
        # Android 1.13 semantics (renderer/*, data/model/TemplateField.kt)
        if f.default_value and ftype not in ANSWERLESS_TYPES:
            compatibility.append(f"{label}: Android 1.13 does not pre-fill a default value (it is shown on the PDF "
                                 "and dashboard only).")
        if ftype == "radio":
            compatibility.append(f"{label}: Android shows radio options as a dropdown.")
        if ftype == "datetime":
            compatibility.append(f"{label}: Android captures a date only (no time) for date-time fields.")
        if f.validation_message:
            compatibility.append(f"{label}: the failure message is shown on the dashboard/PDF, not on Android 1.13.")
        # NumberFieldComponent (1.13) has no range check; only NumericRangeComponent asks the technician to
        # confirm an out-of-range reading. The server stores either way, so the limits would be decorative.
        if ftype == "number" and (f.min_value is not None or f.max_value is not None):
            compatibility.append(f"{label}: Android 1.13 does not check the limits of a plain Number; choose "
                                 "'Number with limits' so technicians must confirm an out-of-range reading.")
    if answerable == 0:
        errors.append("Add at least one field to fill (a heading alone is not a checkpoint).")
    dup_keys = [k for k, n in keys.items() if n > 1]
    new_dups = [k for k in dup_keys if any(f.source_field_id not in src_rows for f in key_owners[k])]
    old_dups = [k for k in dup_keys if k not in new_dups]
    if new_dups:
        errors.append(f"Field keys must be unique; repeated: {', '.join(new_dups[:5])}. Rename one of each.")
    if old_dups:
        warnings.append(f"Existing fields share keys ({', '.join(old_dups[:5])}); kept as they are (TB/TA reports "
                        "pair answers by key).")
    if stage == "SCHEDULE_INSPECTION" and variants:
        uncovered = []
        for v in variants:
            hit = False
            for f in fields:
                if (f.field_type or "").lower() in ANSWERLESS_TYPES or f.instance_metadata:
                    continue
                try:
                    if v in materialize_runtime_variants(f.schedule_label or ""):
                        hit = True
                        break
                except UnrecognizedScheduleLabel:
                    pass
            if not hit:
                uncovered.append(v)
        if uncovered:
            errors.append(f"No checkpoint applies to {', '.join(uncovered)}, but the checksheet would be offered there.")

    # ---- summary of writes
    tech_label = TECHNOLOGY_LABEL.get(b.technology or "", "?")
    if t.mode == "NEW_VERSION" and source is not None:
        changes.append({"kind": "create_version", "text": f"Create {code} v{lifecycle._next_version(db, code)} "
                        f"'{name}' ({tech_label}) from v{source.version}."})
    else:
        changes.append({"kind": "create_template", "text": f"Create template {code or '?'} v1 '{name or '?'}' "
                        f"({tech_label})" + (f" for {equipment_label}" if equipment_label else "")
                        + (f", cloned from {source.template_code} v{source.version}" if t.mode == "CLONE" and source else "")
                        + "."})
    groups = sum(1 for f in fields if (f.field_type or "").lower() == "group")
    changes.append({"kind": "fields", "text": f"{answerable} field(s) to fill" + (f" under {groups} heading(s)" if groups else "")
                    + "."})
    if family == "MINOR" and stage:
        changes.append({"kind": "applicability", "text": f"Offer it as {'required' if b.required else 'optional'} "
                        f"{KIND_LABEL[b.minor_kind]} on {', '.join(variants) or '?'}."})
    changes.append({"kind": "publish", "text": "Publish: technicians receive it on their next work-list refresh."})
    if not is_admin:
        needs_admin.insert(0, "Publishing (Admin only)")
    return {"valid": not errors, "errors": errors, "warnings": warnings, "compatibility": sorted(set(compatibility)),
            "changes": changes, "requires_admin": needs_admin, "template_code": code}


# ================================================================================= publish ==

def _heading_schedule(f: BuilderField, fields: list[BuilderField]) -> str:
    """A Minor Inspection heading carries a checkpoint too (as when added on the field editor): it is
    scheduled wherever any checkpoint under it is, so it is never shown empty or hidden above them."""
    variants: set[str] = set()
    stack = [f.client_id]
    while stack:
        cid = stack.pop()
        for c in fields:
            if c.parent_client_id == cid:
                stack.append(c.client_id)
                try:
                    variants.update(materialize_runtime_variants(c.schedule_label or ""))
                except UnrecognizedScheduleLabel:
                    pass
    return authoring.runtime_schedule_label(variants) or "IA/IB/IC"


def _builder_field_create(template_id: int, f: BuilderField, parent_id: int | None, order: int,
                          minor_inspection: bool, fields: list[BuilderField] | None = None) -> TemplateFieldCreate:
    ftype = f.field_type.strip().lower()
    is_group = ftype in ANSWERLESS_TYPES
    schedule = None
    if minor_inspection:
        schedule = _heading_schedule(f, fields or []) if is_group else f.schedule_label
    return TemplateFieldCreate(
        template_id=template_id, field_key=(f.field_key or "").strip() or _slug_key(f.field_label),
        field_label=f.field_label.strip(), field_type=ftype, display_order=order,
        required=False if is_group else bool(f.required), unit=(f.unit or None) and f.unit.strip(),
        default_value=f.default_value or None,
        options=", ".join(o.strip() for o in f.options if o.strip()) if ftype in authoring.OPTION_TYPES else None,
        help_text=f.help_text or None, min_value=f.min_value, max_value=f.max_value,
        decimal_precision=f.decimal_precision, standard_value=f.standard_value or None,
        authority_reference=f.authority_reference or None, parent_field_id=parent_id,
        page_number=f.page_number or 1, validation_message=f.validation_message or None,
        loco_models=f.loco_models or None,
        schedule_label=schedule)


def _apply_version_edit(db: Session, row: TemplateField, f: BuilderField, parent_id: int | None, order: int,
                        minor_inspection: bool, fields: list[BuilderField]) -> None:
    """Edits a field row of the NEW version's fresh copy (it has no answers: history stays on the old
    version's rows, which are never touched)."""
    spec = _builder_field_create(row.template_id, f, parent_id, order, minor_inspection, fields)
    before = (bool(row.required), row.loco_models)
    new_key = spec.field_key
    if new_key != row.field_key:
        revision.assert_unique_live_key(db, row.template_id, new_key, exclude_ids={row.id})
    row.field_key, row.field_label, row.display_order = new_key, spec.field_label, order
    row.required, row.unit, row.default_value, row.help_text = spec.required, spec.unit, spec.default_value, spec.help_text
    row.min_value, row.max_value, row.decimal_precision = spec.min_value, spec.max_value, spec.decimal_precision
    row.standard_value, row.authority_reference = spec.standard_value, spec.authority_reference
    row.parent_field_id, row.page_number, row.validation_message = parent_id, spec.page_number, spec.validation_message
    from app.services.template_field_service import _clean_loco_models
    row.loco_models = _clean_loco_models(spec.loco_models)
    authoring.apply_type_and_options(row, spec.field_type.value, spec.options)
    revision.normalize_for_type(row)
    revision.assert_valid_configuration(row)
    revision.assert_supported_by_installed_clients(row, spec.model_dump(exclude_none=True), before=before)
    if minor_inspection and spec.schedule_label and authoring.checkpoint_for_field(db, row.id) is not None:
        authoring.set_runtime_schedule(db, row, spec.schedule_label)
    db.flush()


def _write_fields(db: Session, template: ChecksheetTemplate, fields: list[BuilderField], minor_inspection: bool,
                  id_map: dict[int, int]) -> dict[str, int]:
    """Creates (or, for a version, edits / retires) the template's fields in display order 1..N."""
    created: dict[str, int] = {}
    kept_copies: set[int] = set()
    # Staging offset: copied rows keep their old display_order until re-numbered; park them out of the way.
    for row in db.query(TemplateField).filter(TemplateField.template_id == template.id):
        row.display_order = row.display_order + 1_000_000
    db.flush()
    for order, f in enumerate(ordered_fields(fields), start=1):
        parent_id = created.get(f.parent_client_id) if f.parent_client_id else None
        copied_id = id_map.get(f.source_field_id) if f.source_field_id is not None else None
        if copied_id is not None:
            row = db.get(TemplateField, copied_id)
            _apply_version_edit(db, row, f, parent_id, order, minor_inspection, fields)
            created[f.client_id] = row.id
            kept_copies.add(row.id)
        else:
            row = create_field_in_transaction(db, _builder_field_create(template.id, f, parent_id, order, minor_inspection,
                                                                        fields))
            created[f.client_id] = row.id
    # Copied rows the document dropped: never answered (fresh copy), so a manual one is deleted and a
    # printed-provenance one is retired (its evidence is kept), exactly like the field editor.
    for copied in set(id_map.values()) - kept_copies:
        row = db.get(TemplateField, copied)
        if row is None:
            continue
        if authoring.remove_manual_provenance(db, row.id):
            db.query(TemplateField).filter(TemplateField.parent_field_id == row.id).update(
                {TemplateField.parent_field_id: None}, synchronize_session=False)
            db.delete(row)
        else:
            row.is_active = False
            row.display_order = len(created) + 1 + len(kept_copies)
            kept_copies.add(row.id)
    db.flush()
    return created


def _write_applicability(db: Session, template: ChecksheetTemplate, stage: str, variants: list[str],
                         required: bool) -> int:
    rows = {r.schedule_variant: r for r in db.query(ChecksheetTemplateApplicability).filter(
        ChecksheetTemplateApplicability.template_id == template.id,
        ChecksheetTemplateApplicability.schedule_family == "MINOR",
        ChecksheetTemplateApplicability.workflow_stage_type == stage)}
    for v, r in rows.items():  # rows copied by a version: kept, adjusted or switched off - never deleted
        r.is_active = v in variants
        r.is_required = required
    for v in variants:
        if v not in rows:
            db.add(ChecksheetTemplateApplicability(template_id=template.id, schedule_family="MINOR", schedule_variant=v,
                                                   workflow_stage_type=stage, is_required=required, is_active=True))
    db.flush()
    return len(variants)


def publish(db: Session, user: User, draft_id: int, expected_revision: int) -> dict:
    if user.role != "Admin":
        raise _error(status.HTTP_403_FORBIDDEN, "ADMIN_REQUIRED", "Only an Admin can publish.")
    try:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": PUBLISH_LOCK_KEY})
        draft = get_draft_for(db, user, draft_id, lock=True)
        if draft.status == PUBLISHED:
            # A repeated click / concurrent request: report the publication that already happened.
            result = {"draft_id": draft.id, "template_id": draft.published_template_id, "already_published": True}
            db.rollback()
            return result
        if draft.status == RETURNED:
            raise _error(status.HTTP_409_CONFLICT, "DRAFT_RETURNED",
                         "This draft was returned for correction. It must be submitted again before publishing.")
        if draft.status not in PUBLISHABLE_STATES:
            raise _error(status.HTTP_409_CONFLICT, "DRAFT_CLOSED", f"This draft is {draft.status.lower()}.")
        if expected_revision != draft.revision:
            raise _error(status.HTTP_409_CONFLICT, "DRAFT_CHANGED",
                         "The draft changed after you reviewed it. Review the changes again.", revision=draft.revision)
        document = BuilderDocument.model_validate(draft.payload)
        report = plan(db, user, document)
        if not report["valid"]:
            raise _error(status.HTTP_409_CONFLICT, "BUILDER_INVALID", "This configuration cannot be published yet.",
                         errors=report["errors"], warnings=report["warnings"])
        result = _apply(db, user, draft, document, report)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def _apply(db: Session, user: User, draft: ChecksheetBuilderDraft, document: BuilderDocument, report: dict) -> dict:
    b, e, t = document.basic, document.equipment, document.template
    section = db.get(Section, b.section_id)
    stages = MINOR_STAGES.get(b.minor_kind or "", ()) if b.schedule_family == "MINOR" else ()
    stage = stages[0] if stages else None
    minor_inspection = stage == "SCHEDULE_INSPECTION"
    tech_map = MAPPING_TECHNOLOGY[b.technology]
    variants = sorted(set(b.schedule_variants), key=VALID_SCHEDULE_VARIANTS.index)
    written: dict = {"draft_id": draft.id, "already_published": False}
    audit_section = b.section_id

    # ---- equipment and mapping (MAJOR)
    equipment_id = None
    if b.schedule_family == "MAJOR" and e.mode != "NONE":
        if e.mode == "NEW":
            from app.services.equipment_service import _assert_code_free, _clean_code, _clean_name
            code = _clean_code(e.new_code)
            _assert_code_free(db, code)
            eq = Equipment(equipment_code=code, equipment_name=_clean_name(" ".join((e.new_name or "").split())),
                           description=(e.new_description or "").strip() or None, is_active=True)
            db.add(eq)
            db.flush()
            written["equipment_created"] = eq.id
            _audit(db, user, "EQUIPMENT_CREATED", entity_type="equipment", entity_id=eq.id, section_id=audit_section,
                   description=f"{user.employee_id} created equipment {eq.equipment_name} ({code}) via Checksheet Builder",
                   new_value={"equipment_code": code, "equipment_name": eq.equipment_name}, metadata={"builder_draft": draft.id})
        else:
            eq = db.get(Equipment, e.equipment_id)
        equipment_id = eq.id
        existing = db.query(SectionEquipmentMap).filter(SectionEquipmentMap.section_id == b.section_id,
                                                        SectionEquipmentMap.equipment_id == eq.id,
                                                        SectionEquipmentMap.technology == tech_map).first()
        if existing is None:
            m = SectionEquipmentMap(section_id=b.section_id, equipment_id=eq.id, technology=tech_map, is_active=True)
            db.add(m)
            db.flush()
            written["mapping_created"] = m.id
            _audit(db, user, "SECTION_EQUIPMENT_MAPPED", entity_type="section_equipment_map", entity_id=m.id,
                   section_id=audit_section,
                   description=f"{user.employee_id} mapped {eq.equipment_name} to {section.name} ({tech_map}) via "
                               f"Checksheet Builder" + (" (shared equipment, Admin-confirmed)" if e.allow_shared_mapping else ""),
                   new_value={"section_id": b.section_id, "equipment_id": eq.id, "technology": tech_map},
                   metadata={"builder_draft": draft.id, "shared": bool(e.allow_shared_mapping)})

    # ---- Minor Inspection slot
    slot_id = None
    if minor_inspection:
        if e.slot_mode == "NEW":
            from app.services import minor_inspection_equipment_service as slots
            name = slots._clean_name(e.new_slot_name)
            code = slots._clean_code(e.new_slot_code)
            slots._assert_code_free(db, b.section_id, b.technology, code)
            slot = MinorInspectionEquipment(section_id=b.section_id, technology=b.technology, source_code=code,
                                            source_code_is_printed=False, name=name,
                                            display_order=slots._next_display_order(db, b.section_id, b.technology),
                                            is_active=True, loco_models=slots._clean_loco_models(b.loco_models or None))
            db.add(slot)
            db.flush()
            written["minor_slot_created"] = slot.id
            _audit(db, user, "MINOR_EQUIPMENT_CREATED", entity_type="minor_inspection_equipment", entity_id=slot.id,
                   section_id=audit_section,
                   description=f"{user.employee_id} created Minor Inspection equipment '{name}' ({code}) via Checksheet Builder",
                   new_value={"name": name, "source_code": code, "technology": b.technology,
                              "loco_models": slot.loco_models}, metadata={"builder_draft": draft.id})
        else:
            slot = db.get(MinorInspectionEquipment, e.slot_id)
        slot_id = slot.id

    # ---- template
    id_map: dict[int, int] = {}
    if t.mode == "NEW_VERSION":
        source = db.get(ChecksheetTemplate, t.source_template_id)
        template = lifecycle._copy(db, source, template_code=source.template_code,
                                   version=lifecycle._next_version(db, source.template_code),
                                   template_name=b.name.strip(), previous_version_id=source.id, copy_provenance=True,
                                   copy_applicability=True, minor_equipment_id=None, id_map_out=id_map)
        template.description = (b.description or "").strip() or None
        if b.schedule_family == "MAJOR":
            template.maintenance_type = (b.maintenance_type or "").strip().upper() or None
    else:
        template = ChecksheetTemplate(
            template_code=report["template_code"], version=1,
            equipment_id=equipment_id if b.schedule_family == "MAJOR" else None,
            section_id=None if (b.schedule_family == "MAJOR" and equipment_id) else b.section_id,
            technology=b.technology,
            maintenance_type=((b.maintenance_type or "").strip().upper() or None) if b.schedule_family == "MAJOR" else None,
            minor_inspection_equipment_id=slot_id,
            minor_inspection_performa_variant=((e.performa_variant or "").strip() or None) if slot_id else None,
            template_name=b.name.strip(), description=(b.description or "").strip() or None,
            is_active=False, lifecycle_status=lifecycle.DRAFT)
        if slot_id:
            template.section_id = b.section_id
        db.add(template)
        db.flush()
    created = _write_fields(db, template, document.fields, minor_inspection, id_map)
    for st in stages:
        _write_applicability(db, template, st, variants, b.required)

    # ---- validate exactly as the Templates page does, then publish in this transaction
    report_t = lifecycle.validate_template(db, template.id)
    if not report_t["valid"]:
        raise _error(status.HTTP_409_CONFLICT, "TEMPLATE_INVALID", "The generated template failed validation.",
                     errors=report_t["errors"], warnings=report_t["warnings"])
    lifecycle.publish_in_transaction(db, template.id)

    now = datetime.now(timezone.utc)
    draft.status, draft.published_template_id, draft.published_by, draft.published_at = PUBLISHED, template.id, user.id, now
    draft.updated_at, draft.updated_by = now, user.id
    _audit(db, user, "TEMPLATE_PUBLISHED", entity_type="template", entity_id=template.id, section_id=audit_section,
           description=f"{user.employee_id} published {template.template_code} v{template.version} "
                       f"'{template.template_name}' via Checksheet Builder",
           new_value={"template_code": template.template_code, "version": template.version,
                      "field_count": len(created), "schedule_family": b.schedule_family,
                      "workflow_stage_types": list(stages) or None, "schedule_variants": variants if stages else None,
                      "previous_version_id": template.previous_version_id,
                      "cloned_from": t.source_template_id if t.mode == "CLONE" else None},
           metadata={"builder_draft": draft.id, "draft_revision": draft.revision, "changes": report["changes"],
                     "draft_author_id": draft.created_by, "submitted_by_id": draft.submitted_by,
                     "submitted_at": draft.submitted_at.isoformat() if draft.submitted_at else None})
    db.flush()
    written.update({"template_id": template.id, "template_code": template.template_code, "version": template.version,
                    "field_count": len(created), "changes": report["changes"]})
    return written
