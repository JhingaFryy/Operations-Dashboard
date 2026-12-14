from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.domain.schedule_matrix import SCHEDULE_MATRIX
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import (
    VALID_SCHEDULE_FAMILIES,
    VALID_SCHEDULE_VARIANTS,
    VALID_WORKFLOW_STAGE_TYPES,
    ChecksheetTemplateApplicability,
)
from app.schemas.checksheet_template_applicability import (
    ChecksheetTemplateApplicabilityCreate,
    ChecksheetTemplateApplicabilityUpdate,
)
from app.services import minor_template_authoring as authoring


def _validate_vocabulary(
    schedule_family: str,
    schedule_variant: str,
    workflow_stage_type: str,
    allowed_variants=VALID_SCHEDULE_VARIANTS,
) -> None:
    """Defense in depth ahead of the DB's own CHECK constraints - gives a clear 400 with the
    offending value and the allowed set, rather than a raw IntegrityError surfacing to the
    caller."""
    if schedule_family not in VALID_SCHEDULE_FAMILIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid schedule_family {schedule_family!r}; expected one of {list(VALID_SCHEDULE_FAMILIES)}.",
        )
    if schedule_variant not in allowed_variants:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid schedule_variant {schedule_variant!r}; expected one of {sorted(allowed_variants)}.",
        )
    if workflow_stage_type not in VALID_WORKFLOW_STAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Invalid workflow_stage_type {workflow_stage_type!r}; expected one of "
                f"{list(VALID_WORKFLOW_STAGE_TYPES)}."
            ),
        )


def _get_template_or_404(db: Session, template_id: int) -> ChecksheetTemplate:
    template = db.query(ChecksheetTemplate).filter(ChecksheetTemplate.id == template_id).first()
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    return template


def _get_applicability_or_404(db: Session, applicability_id: int) -> ChecksheetTemplateApplicability:
    row = (
        db.query(ChecksheetTemplateApplicability)
        .filter(ChecksheetTemplateApplicability.id == applicability_id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Applicability mapping not found")
    return row


def create_applicability(
    db: Session, payload: ChecksheetTemplateApplicabilityCreate
) -> ChecksheetTemplateApplicability:
    _validate_vocabulary(payload.schedule_family, payload.schedule_variant, payload.workflow_stage_type)
    _get_template_or_404(db, payload.template_id)
    authoring.assert_minor_applicability_is_valid(db, payload.template_id, payload.schedule_family)

    existing = (
        db.query(ChecksheetTemplateApplicability)
        .filter(
            ChecksheetTemplateApplicability.template_id == payload.template_id,
            ChecksheetTemplateApplicability.schedule_family == payload.schedule_family,
            ChecksheetTemplateApplicability.schedule_variant == payload.schedule_variant,
            ChecksheetTemplateApplicability.workflow_stage_type == payload.workflow_stage_type,
        )
        .first()
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Template {payload.template_id} is already mapped to "
                f"{payload.schedule_family}/{payload.schedule_variant}/{payload.workflow_stage_type} "
                f"(applicability id {existing.id}, active={existing.is_active}). "
                "Update or reactivate that mapping instead of creating a duplicate."
            ),
        )

    row = ChecksheetTemplateApplicability(
        template_id=payload.template_id,
        schedule_family=payload.schedule_family,
        schedule_variant=payload.schedule_variant,
        workflow_stage_type=payload.workflow_stage_type,
        is_required=payload.is_required,
    )
    db.add(row)
    # Never map a Minor template onto a variant where it has nothing to fill (the 049 defect).
    authoring.assert_no_empty_minor_requirement(db, payload.template_id)
    db.commit()
    db.refresh(row)
    return row


def list_applicability(
    db: Session,
    template_id: Optional[int] = None,
    schedule_family: Optional[str] = None,
    schedule_variant: Optional[str] = None,
    workflow_stage_type: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> list[ChecksheetTemplateApplicability]:
    query = db.query(ChecksheetTemplateApplicability)
    if template_id is not None:
        query = query.filter(ChecksheetTemplateApplicability.template_id == template_id)
    if schedule_family is not None:
        query = query.filter(ChecksheetTemplateApplicability.schedule_family == schedule_family)
    if schedule_variant is not None:
        query = query.filter(ChecksheetTemplateApplicability.schedule_variant == schedule_variant)
    if workflow_stage_type is not None:
        query = query.filter(ChecksheetTemplateApplicability.workflow_stage_type == workflow_stage_type)
    if is_active is not None:
        query = query.filter(ChecksheetTemplateApplicability.is_active == is_active)
    return query.order_by(ChecksheetTemplateApplicability.id).all()


def update_applicability(
    db: Session, applicability_id: int, payload: ChecksheetTemplateApplicabilityUpdate
) -> ChecksheetTemplateApplicability:
    row = _get_applicability_or_404(db, applicability_id)

    if payload.is_required is not None:
        row.is_required = payload.is_required
    if payload.is_active is not None:
        row.is_active = payload.is_active

    authoring.assert_no_empty_minor_requirement(db, row.template_id)
    db.commit()
    db.refresh(row)
    return row


def deactivate_applicability(db: Session, applicability_id: int) -> ChecksheetTemplateApplicability:
    """Soft-deactivate, not a hard delete - consistent with checksheet_templates.is_active /
    template_fields.is_active elsewhere in this codebase. A retired mapping stays visible in
    history (e.g. to explain why a past checksheet was once required) rather than disappearing."""
    row = _get_applicability_or_404(db, applicability_id)
    row.is_active = False
    db.commit()
    db.refresh(row)
    return row


def resolve_applicable_templates(
    db: Session,
    technology: str,
    schedule_family: str,
    schedule_variant: str,
    workflow_stage_type: str,
    loco_model: str | None = None,
) -> list[ChecksheetTemplateApplicability]:
    """The deterministic resolver: given a locomotive's technology and the target
    (schedule_family, schedule_variant, workflow_stage_type), returns every active applicability
    mapping whose template is itself active, for active templates of that technology. Ordered by
    template_id then id so repeated calls with the same inputs always return rows in the same
    order - "deterministic" per the brief, not just "correct".

    Deliberately joins to checksheet_templates for technology/is_active rather than storing them
    a second time on this table (see the model's docstring) - a template being retired
    (is_active=False) or its technology changing takes effect here automatically, with nothing to
    keep in sync.
    """
    # Reads accept every recognised MINOR variant (the schedule matrix); writes use the table's own
    # vocabulary. Both are IA/IA0/IB/IC/IC0 since migration 026. Exact-match filter below - an
    # unconfigured variant resolves to [], never to another variant's rows.
    _validate_vocabulary(
        schedule_family, schedule_variant, workflow_stage_type,
        allowed_variants=SCHEDULE_MATRIX["MINOR"],
    )

    rows = (
        db.query(ChecksheetTemplateApplicability)
        .join(ChecksheetTemplate, ChecksheetTemplateApplicability.template_id == ChecksheetTemplate.id)
        .options(
            # BL-DCMS Integration Phase 5A: the new internal /integration/applicability/resolve
            # route (app/api/integration.py) needs section_name/equipment_name alongside the
            # template itself, to let Operations Dashboard snapshot enough context for a
            # work-package row without a second round-trip. Purely additive eager-loading - the
            # existing human-authenticated /checksheet-applicability/resolve route (which never
            # reads these two relationships) is unaffected either way.
            joinedload(ChecksheetTemplateApplicability.template).joinedload(ChecksheetTemplate.section),
            joinedload(ChecksheetTemplateApplicability.template).joinedload(ChecksheetTemplate.equipment),
            joinedload(ChecksheetTemplateApplicability.template).joinedload(ChecksheetTemplate.minor_inspection_equipment),
        )
        .filter(
            ChecksheetTemplateApplicability.is_active.is_(True),
            ChecksheetTemplateApplicability.schedule_family == schedule_family,
            ChecksheetTemplateApplicability.schedule_variant == schedule_variant,
            ChecksheetTemplateApplicability.workflow_stage_type == workflow_stage_type,
            ChecksheetTemplate.technology == technology,
            ChecksheetTemplate.is_active.is_(True),
        )
        .order_by(ChecksheetTemplateApplicability.template_id, ChecksheetTemplateApplicability.id)
        .all()
    )
    # Live resolution must respect the Minor equipment directory's activation flag as well as
    # the template's flag. Frozen visit requirements are handled separately by frozen_work_package.
    # Migration 053 model scope: a Minor equipment slot with loco_models set applies only to those
    # locomotive models; an unknown model (loco_model None) never matches it - fail closed. Every
    # slot with loco_models NULL (all content seeded before 053) resolves exactly as before.
    return [
        row for row in rows
        if row.template.minor_inspection_equipment is None
        or (
            row.template.minor_inspection_equipment.is_active
            and row.template.minor_inspection_equipment.applies_to_loco_model(loco_model)
        )
    ]


# ------------------------------------------------------- one configuration per template / stage ----
#
# The Dashboard configures every Minor schedule variant of a (template, schedule family, workflow
# stage) in one screen. Storage stays one row per variant - the existing unique identity that every
# resolver, frozen work package (which records applicability_id) and history depends on - so a bulk
# save CREATES missing rows, REACTIVATES / UPDATES existing ones in place (ids preserved) and
# DEACTIVATES removed ones (never deletes). All of it happens in one transaction, against rows locked
# for the duration, guarded by an optimistic signature of what the editor loaded.

import hashlib  # noqa: E402
import uuid  # noqa: E402

from sqlalchemy import bindparam, inspect as _sa_inspect, text as _sql_text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.schemas.checksheet_template_applicability import (  # noqa: E402
    ApplicabilityBulkRequest,
    ApplicabilityOpenVisitImpact,
    ApplicabilityVariantChange,
)

_VARIANT_ORDER = {v: i for i, v in enumerate(VALID_SCHEDULE_VARIANTS)}
OPEN_VISIT_STATUSES = ("IN_SHED", "READY")


def _bulk_error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def _group_rows(db: Session, template_id: int, schedule_family: str, workflow_stage_type: str, lock: bool = False):
    query = db.query(ChecksheetTemplateApplicability).filter(
        ChecksheetTemplateApplicability.template_id == template_id,
        ChecksheetTemplateApplicability.schedule_family == schedule_family,
        ChecksheetTemplateApplicability.workflow_stage_type == workflow_stage_type,
    )
    if lock:
        query = query.with_for_update()
    return sorted(query.all(), key=lambda r: _VARIANT_ORDER.get(r.schedule_variant, 99))


def group_signature(rows) -> str:
    """Fingerprint of a group's rows (id, variant, required, active). Any change by anyone alters it."""
    canonical = "|".join(
        f"{r.id}:{r.schedule_variant}:{int(bool(r.is_required))}:{int(bool(r.is_active))}"
        for r in sorted(rows, key=lambda r: (r.schedule_variant, r.id))
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:24]


def get_applicability_config(db: Session, template_id: int, schedule_family: str, workflow_stage_type: str):
    _get_template_or_404(db, template_id)
    if schedule_family not in VALID_SCHEDULE_FAMILIES or workflow_stage_type not in VALID_WORKFLOW_STAGE_TYPES:
        raise _bulk_error(400, "INVALID_APPLICABILITY_GROUP", "Unknown schedule family or workflow stage.")
    rows = _group_rows(db, template_id, schedule_family, workflow_stage_type)
    return rows, group_signature(rows)


def _snapshot(row) -> dict:
    return {"is_required": bool(row.is_required), "is_active": bool(row.is_active)}


def _has_table(db: Session, name: str) -> bool:
    return _sa_inspect(db.get_bind()).has_table(name)


def _open_visit_impact(db: Session, template: ChecksheetTemplate, schedule_family: str, variants: list[str]) -> ApplicabilityOpenVisitImpact:
    """Open Operations Dashboard visits on the affected variants, split by whether their work package is
    frozen. Visits live in the shared rdcms database but are not BL models, so they are read with plain
    SQL (and skipped where the tables do not exist, e.g. BL's own test database). Technology narrows to
    locomotives the template can apply to."""
    impact = ApplicabilityOpenVisitImpact(affected_variants=variants, frozen_open_visits=0, unfrozen_open_visits=0)
    if not variants or not _has_table(db, "shed_visits"):
        return impact
    has_packages = _has_table(db, "shed_visit_checksheet_packages")
    has_locos = _has_table(db, "locomotives")
    sql = (
        "SELECT " + ("CASE WHEN EXISTS (SELECT 1 FROM shed_visit_checksheet_packages p WHERE p.shed_visit_id = v.id) "
                     "THEN 1 ELSE 0 END" if has_packages else "0") + " AS frozen, count(*) "
        "FROM shed_visits v "
        + ("JOIN locomotives l ON l.loco_number = v.loco_number AND l.technology = :tech " if has_locos and template.technology else "")
        + "WHERE v.status IN ('IN_SHED', 'READY') AND v.schedule_family = :fam AND v.schedule_variant IN :variants "
        "GROUP BY 1"
    )
    stmt = _sql_text(sql).bindparams(bindparam("variants", expanding=True))
    for frozen, count in db.execute(stmt, {"tech": template.technology, "fam": schedule_family, "variants": list(variants)}):
        if frozen:
            impact.frozen_open_visits += int(count)
        else:
            impact.unfrozen_open_visits += int(count)
    return impact


def bulk_update_applicability(db: Session, payload: ApplicabilityBulkRequest):
    """Make `payload.schedule_variants` the active set for one (template, family, stage). Returns
    (rows, changes, removals_needing_confirmation, open_visit_impact, applied, batch_id, problems)."""
    family, stage = payload.schedule_family, payload.workflow_stage_type
    variants = list(dict.fromkeys(payload.schedule_variants))
    # Family, stage and every variant against the same vocabulary (and DB CHECKs) as single rows. With
    # an empty selection the family/stage are still checked ("IA" is only a placeholder variant).
    for v in variants or ["IA"]:
        _validate_vocabulary(family, v, stage)

    template = (db.query(ChecksheetTemplate).filter(ChecksheetTemplate.id == payload.template_id).with_for_update().first())
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    if getattr(template, "lifecycle_status", "PUBLISHED") == "ARCHIVED":
        raise _bulk_error(409, "TEMPLATE_ARCHIVED", "This template is archived; restore it before changing its applicability.")
    authoring.assert_minor_applicability_is_valid(db, template.id, family)
    if authoring.is_minor_template(template) and stage != "SCHEDULE_INSPECTION":
        raise _bulk_error(400, "INVALID_MINOR_APPLICABILITY",
                          "A Minor Inspection performa applies only to the Schedule Inspection stage.")

    rows = _group_rows(db, template.id, family, stage, lock=True)
    if payload.expected_signature is not None and payload.expected_signature != group_signature(rows):
        raise _bulk_error(409, "APPLICABILITY_CHANGED",
                          "This applicability was changed by someone else since you opened it. Reload and review it again.",
                          signature=group_signature(rows))
    by_variant = {r.schedule_variant: r for r in rows}
    if not variants and not any(r.is_active for r in rows):
        raise _bulk_error(400, "NO_VARIANT_SELECTED", "Select at least one schedule variant.")

    changes: list[ApplicabilityVariantChange] = []
    for v in sorted(set(VALID_SCHEDULE_VARIANTS) | set(by_variant), key=lambda x: _VARIANT_ORDER.get(x, 99)):
        row = by_variant.get(v)
        if v in variants:
            if row is None:
                changes.append(ApplicabilityVariantChange(schedule_variant=v, action="CREATE", before=None,
                                                          after={"is_required": payload.is_required, "is_active": True}))
            elif not row.is_active:
                changes.append(ApplicabilityVariantChange(schedule_variant=v, action="REACTIVATE", applicability_id=row.id,
                                                          before=_snapshot(row), after={"is_required": payload.is_required, "is_active": True}))
            elif bool(row.is_required) != payload.is_required:
                changes.append(ApplicabilityVariantChange(schedule_variant=v, action="UPDATE", applicability_id=row.id,
                                                          before=_snapshot(row), after={"is_required": payload.is_required, "is_active": True}))
            else:
                changes.append(ApplicabilityVariantChange(schedule_variant=v, action="UNCHANGED", applicability_id=row.id,
                                                          before=_snapshot(row), after=_snapshot(row)))
        elif row is not None:
            if row.is_active:
                changes.append(ApplicabilityVariantChange(schedule_variant=v, action="DEACTIVATE", applicability_id=row.id,
                                                          before=_snapshot(row), after={"is_required": bool(row.is_required), "is_active": False}))
            else:
                changes.append(ApplicabilityVariantChange(schedule_variant=v, action="UNCHANGED", applicability_id=row.id,
                                                          before=_snapshot(row), after=_snapshot(row)))

    removals = [c.schedule_variant for c in changes if c.action == "DEACTIVATE"]
    affected = [c.schedule_variant for c in changes if c.action != "UNCHANGED"]
    impact = _open_visit_impact(db, template, family, affected) if template.is_active else \
        ApplicabilityOpenVisitImpact(affected_variants=affected, frozen_open_visits=0, unfrozen_open_visits=0)

    if payload.dry_run:
        # Apply the plan inside the transaction and evaluate the same safety rule the real save enforces,
        # then roll back - so Review can say "this cannot be saved" instead of only the Save failing.
        _apply_changes(db, template, family, stage, payload.is_required, changes, by_variant)
        db.flush()
        empty = authoring.empty_minor_requirements(db, template.id)
        db.rollback()
        problems = [
            f"{', '.join(empty)}: this template has no active checkpoint scheduled for "
            f"{'this variant' if len(empty) == 1 else 'these variants'}, so it cannot be required there. "
            "Add checkpoints for it first, or leave it unticked."
        ] if empty else []
        return _group_rows(db, template.id, family, stage), changes, removals, impact, False, None, problems
    if removals and not payload.confirm_deactivate_removed:
        db.rollback()
        raise _bulk_error(409, "REMOVAL_NOT_CONFIRMED",
                          f"Saving would switch off {', '.join(removals)} for this template. Confirm the removal to continue.",
                          variants=removals)
    if impact.unfrozen_open_visits and not payload.acknowledge_open_visits:
        db.rollback()
        raise _bulk_error(409, "OPEN_VISITS_AFFECTED",
                          f"{impact.unfrozen_open_visits} open visit(s) without a frozen work package would see this change. "
                          "Acknowledge to continue.", unfrozen_open_visits=impact.unfrozen_open_visits)

    _apply_changes(db, template, family, stage, payload.is_required, changes, by_variant)
    # Same safety net as the single-row routes: an ACTIVE Minor template may never be required on a
    # variant where it has nothing to fill (rolls back and raises).
    authoring.assert_no_empty_minor_requirement(db, template.id)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise _bulk_error(409, "APPLICABILITY_CHANGED",
                          "Another change to this applicability was saved at the same moment. Reload and try again.")
    rows = _group_rows(db, template.id, family, stage)
    ids = {r.schedule_variant: r.id for r in rows}
    for c in changes:
        if c.applicability_id is None:
            c.applicability_id = ids.get(c.schedule_variant)
    return rows, changes, removals, impact, True, uuid.uuid4().hex[:12], []


def _apply_changes(db: Session, template, family: str, stage: str, is_required: bool, changes, by_variant) -> None:
    for c in changes:
        if c.action == "CREATE":
            db.add(ChecksheetTemplateApplicability(template_id=template.id, schedule_family=family, schedule_variant=c.schedule_variant,
                                                   workflow_stage_type=stage, is_required=is_required, is_active=True))
        elif c.action in ("REACTIVATE", "UPDATE"):
            row = by_variant[c.schedule_variant]
            row.is_active, row.is_required = True, is_required
        elif c.action == "DEACTIVATE":
            by_variant[c.schedule_variant].is_active = False
