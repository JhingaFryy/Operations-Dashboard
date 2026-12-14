from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, contains_eager

from app.domain.answer_display import display_answer
from app.core.ist_time import ist_date_of, ist_day_bounds, ist_today
from app.core.logging import get_logger
from app.domain.checksheet_tabs import require_tab, planning_reader
from app.domain import section_capability
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_value import ChecksheetValue
from app.models.checksheet_template import ChecksheetTemplate
from app.models.locomotive import Locomotive
from app.models.equipment import Equipment
from app.models.section import Section
from app.schemas.checksheet_header import (
    ChecksheetHeaderCreate,
    ChecksheetHeaderUpdate,
    ChecksheetStatusUpdate,
    ChecksheetStatus
)
from app.models.user import User
from app.models.template_field import TemplateField
from app.models.minor_inspection import canonical_loco_model
from app.models.section_equipment_map import SectionEquipmentMap
from app.security.section_scope import supervisor_section_id
from app.services.notification_service import create_notification
from app.services.operations_dashboard_client import reconcile_shed_visit, record_stage_started
from app.services.shed_visit_service import list_active_shed_visits
from app.services.section_equipment_map_service import equipment_code_matches_locomotive_model, normalize_technology
from app.services.validation_service import validate_checksheet_values
from app.services import visit_schedule_scope
from app.services import (
    checksheet_eligibility_service,
    checksheet_visibility_service,
    frozen_work_package,
    minor_inspection_service,
    signed_document_service,
    test_after_recheck_service,
)

logger = get_logger("app.checksheet")
security_logger = get_logger("app.security")

VALID_STATUS_TRANSITIONS = {
    ChecksheetStatus.DRAFT: [ChecksheetStatus.SUBMITTED],
    ChecksheetStatus.SUBMITTED: [ChecksheetStatus.UNDER_REVIEW],
    ChecksheetStatus.UNDER_REVIEW: [ChecksheetStatus.APPROVED, ChecksheetStatus.REJECTED],
    ChecksheetStatus.APPROVED: [],
    # Resubmission after correction: a Supervisor's rejection must let the technician fix the
    # checksheet and resubmit it through the same row (see update_checksheet's status gate below,
    # which also allows edits while REJECTED) rather than being a dead end. UNDER_REVIEW is
    # deliberately NOT made a valid source for SUBMITTED - only a rejection reopens the checksheet
    # for editing/resubmission.
    ChecksheetStatus.REJECTED: [ChecksheetStatus.SUBMITTED]
}

# Minor Inspection section sign-off (migrations/076): on a visit governed by the new workflow, a
# Supervisor reviews a SUBMITTED Minor equipment checksheet and approves or rejects it directly.
# UNDER_REVIEW remains available (nothing removes it), but it is no longer a required intermediate
# step, because there is no per-checksheet signing ceremony to stage for any more - the one
# signature happens later, over the whole section.
#
# This applies ONLY to Minor Inspection equipment instances on a SECTION_SIGNOFF visit. Major, TB,
# TA and standalone performas keep the table above exactly as it is, and so does every Minor
# checksheet on a visit that predates the cutover.
MINOR_SIGNOFF_STATUS_TRANSITIONS = {
    ChecksheetStatus.DRAFT: [ChecksheetStatus.SUBMITTED],
    ChecksheetStatus.SUBMITTED: [
        ChecksheetStatus.UNDER_REVIEW,
        ChecksheetStatus.APPROVED,
        ChecksheetStatus.REJECTED,
    ],
    ChecksheetStatus.UNDER_REVIEW: [ChecksheetStatus.APPROVED, ChecksheetStatus.REJECTED],
    ChecksheetStatus.APPROVED: [],
    ChecksheetStatus.REJECTED: [ChecksheetStatus.SUBMITTED],
}


def is_section_signoff_minor(db: Session, header: ChecksheetHeader) -> bool:
    """Whether this checksheet is reviewed under the section sign-off workflow.

    Includes Minor equipment inspections and stageless TOH/IOH work. Test Before/Test After
    remain outside section signing. The immutable visit marker preserves legacy workflows.
    The function name is retained for existing callers of this shared approval/signing gate.
    """
    from app.services import minor_inspection_signoff_service

    major = header.schedule_family == 'MAJOR' and header.schedule_variant in ('TOH', 'IOH') and header.workflow_stage_type is None
    # A Minor Schedule Inspection checksheet is section equipment work whether its equipment was configured as Minor
    # Inspection equipment or added to the section through template applicability (e.g. M2-HR Marker Light, template
    # 322): it is approved plainly and covered by the section's collective sign-off. Test Before / Test After keep
    # their own signing, and a visit without the section sign-off marker keeps per-checksheet DSC (below).
    minor_inspection = header.schedule_family == 'MINOR' and header.workflow_stage_type == 'SCHEDULE_INSPECTION'
    if header.minor_inspection_equipment_id is None and not major and not minor_inspection:
        return False
    return minor_inspection_signoff_service.is_section_signoff_visit(db, header.shed_visit_id)


def _notify_dashboard_of_lifecycle_change(header: ChecksheetHeader) -> None:
    """BL-DCMS Integration Phase 5B.4B (extended): notify Operations Dashboard that this shed
    visit's checksheet stages should be re-evaluated, now that header.status is durably committed.

    Dashboard now treats SUBMITTED/UNDER_REVIEW/APPROVED as "satisfying" and DRAFT/REJECTED as
    "not satisfying" (a REJECTED after a prior SUBMITTED/UNDER_REVIEW is a regression Dashboard
    must be able to recompute) - so every status-changing transition of a visit-aware checksheet
    is a candidate to change that visit's satisfaction, not just APPROVED. Reconciliation on
    Dashboard's side is a full recompute from freshly re-fetched evidence (see
    app/services/operations_dashboard_client.py's own docstring and
    tests/test_dashboard_reconciliation_callback.py), so calling this on every relevant transition
    - including ones that turn out not to change the visit's satisfaction - is a harmless,
    idempotent no-op/re-confirmation from BL-DCMS's side, not a bug.

    Only for visit-aware checksheets - legacy rows (shed_visit_id NULL) skip this cleanly, exactly
    like the APPROVED-only callback always has. Call this strictly after the transition's own
    db.commit(), never before and never inside that transaction - a callback failure (Dashboard
    down, timeout, wrong key, 5xx; all swallowed inside reconcile_shed_visit itself) must never
    affect the already-successful, already-committed lifecycle transition that triggered it."""
    if header.shed_visit_id is None:
        logger.info(
            "Skipping Operations Dashboard reconciliation callback for checksheet #%s (status=%s): "
            "legacy checksheet, shed_visit_id is NULL.",
            header.id, header.status,
        )
        return

    logger.info(
        "Checksheet #%s transitioned to %s for shed_visit_id=%s (workflow_stage_type=%s) - "
        "notifying Operations Dashboard.",
        header.id, header.status, header.shed_visit_id, header.workflow_stage_type,
    )
    reconcile_shed_visit(header.shed_visit_id)


def _serialize_header(header: ChecksheetHeader):
    return {
        "id": header.id,
        "locomotive_id": header.locomotive_id,
        "section_id": header.section_id,
        "equipment_id": header.equipment_id,
        "template_id": header.template_id,
        "template_name": header.template.template_name if header.template else None,
        "technician_mobile": header.technician_mobile,
        "technician_name": header.technician.name if header.technician else None,
        "technician_employee_id": header.technician.employee_id if header.technician else None,
        "work_type": header.work_type,
        "traction_motor_number": header.traction_motor_number,
        "maintenance_type": header.maintenance_type,
        "locomotive_number": header.locomotive.loco_number if header.locomotive else None,
        "locomotive_type": header.locomotive.loco_model if header.locomotive else None,
        "technology": header.locomotive.technology if header.locomotive else None,
        "equipment_name": header.equipment.equipment_name if header.equipment else None,
        # Minor Inspection equipment (new directory, migrations/028) - never the legacy equipment.
        "minor_inspection_equipment_id": header.minor_inspection_equipment_id,
        "minor_inspection_equipment_code": (
            header.minor_inspection_equipment.source_code if header.minor_inspection_equipment else None
        ),
        "minor_inspection_equipment_name": (
            header.minor_inspection_equipment.name if header.minor_inspection_equipment else None
        ),
        "minor_inspection_equipment_label": (
            header.minor_inspection_equipment.display_label if header.minor_inspection_equipment else None
        ),
        "section_name": header.section.name if header.section else None,
        # BL-DCMS Integration Phase 3: all four None for a legacy checksheet, all four populated
        # for an integrated one - see ChecksheetHeaderCreate's model_validator and migrations/021.
        "shed_visit_id": header.shed_visit_id,
        "schedule_family": header.schedule_family,
        "schedule_variant": header.schedule_variant,
        "workflow_stage_type": header.workflow_stage_type,
        "status": header.status,
        "submitted_at": header.submitted_at,
        "submitted_by": header.submitted_by,
        "approved_at": header.approved_at,
        "approved_by": header.approved_by,
        "rejected_at": header.rejected_at,
        "rejected_by": header.rejected_by,
        "rejection_reason": header.rejection_reason,
        "last_modified_at": header.last_modified_at,
        "last_modified_by": header.last_modified_by,
        # Never the server's filesystem path: the authenticated API route that serves the
        # document, non-null exactly when a document was recorded (clients use it as a flag).
        "pdf_path": signed_document_service.public_pdf_reference(header),
        "created_at": header.created_at,
        # Module 39: present only once a checksheet has actually been digitally signed - None for
        # every checksheet approved before this module existed, and for every non-APPROVED status.
        "digital_signature": _serialize_digital_signature(getattr(header, "digital_signature", None)),
        # Migration 091 (parallel Test After): provisional readings and their post-inspection recheck.
        "ta_provisional_at": getattr(header, "ta_provisional_at", None),
        "ta_recheck_confirmed_at": getattr(header, "ta_recheck_confirmed_at", None),
        "ta_recheck_confirmed_by": getattr(header, "ta_recheck_confirmed_by", None),
        # Stored view (readings never stamped under complete maintenance); the work list and the gates
        # compare against Operations Dashboard's CURRENT digest (gate B3).
        "ta_recheck_required": test_after_recheck_service.recheck_required(header),
        "ta_values_basis": getattr(header, "ta_values_basis", None),
        "ta_evidence_basis": getattr(header, "ta_evidence_basis", None),
        # 2026-11-24: submitted before maintenance was complete - not final until a SHIFT revalidation.
        "ta_submission_provisional": test_after_recheck_service.is_provisional_submission(header),
    }


def _serialize_digital_signature(signature: Any) -> dict | None:
    if signature is None:
        return None
    return {
        "id": signature.id,
        "checksheet_id": signature.checksheet_id,
        "supervisor_id": signature.supervisor_id,
        "supervisor_name": signature.supervisor_name,
        "supervisor_employee_id": signature.supervisor_employee_id,
        "certificate_subject": signature.certificate_subject,
        "certificate_issuer": signature.certificate_issuer,
        "certificate_serial_number": signature.certificate_serial_number,
        "certificate_thumbprint": signature.certificate_thumbprint,
        "certificate_valid_from": signature.certificate_valid_from,
        "certificate_valid_to": signature.certificate_valid_to,
        "signing_timestamp": signature.signing_timestamp,
        "signature_hash": signature.signature_hash,
        "verification_status": signature.verification_status,
        "provider": signature.provider,
        "created_at": signature.created_at,
    }


def _serialize_detail(header: ChecksheetHeader, db: Session):
    """`db` is required, not optional: the response now carries the visit's sign-off mode, and a
    default of None would make a caller that forgot it silently report the permissive legacy
    answer. Every call site already holds the session it loaded `header` with."""
    result = _serialize_header(header)

    # Deferred like every other reference to this module in here - it imports checksheet_service.
    from app.services import minor_inspection_signoff_service

    # Minor Inspection section sign-off (migration 076). Derived from the SAME helper the status
    # and signing guards use, so what the Dashboard is told and what the backend will actually
    # permit can never disagree.
    section_signoff = is_section_signoff_minor(db, header)
    from app.services.tbta_signing_service import is_tbta
    tb_approval_only = is_tbta(header) and header.workflow_stage_type == 'TEST_BEFORE'
    if header.minor_inspection_equipment_id is None and not section_signoff:
        result["signoff_mode"] = None
        result["individual_dsc_allowed"] = True
    else:
        result["signoff_mode"] = (
            minor_inspection_signoff_service.MODE_SECTION_SIGNOFF
            if section_signoff
            else minor_inspection_signoff_service.MODE_PER_CHECKSHEET_DSC
        )
        result["individual_dsc_allowed"] = not section_signoff
    if tb_approval_only:
        result["signoff_mode"] = 'TBTA_PAIRED'
        result["individual_dsc_allowed"] = False

    # Module 29.9: validated once per request, against the FULL set of the equipment template's
    # own fields (via header.template.fields, not just header.values) plus whatever else the
    # checksheet has a value row for (e.g. a section common page, which is a separate template).
    # Deriving this purely from header.values would silently drop a GROUP field's own
    # validation_rule/validation_threshold metadata (Rules 3/4) whenever that group happens to have
    # no submitted value row of its own for any reason - the group carries the rule, not its leaves,
    # so the cross-field check must always be able to see it regardless of submission completeness.
    # Same engine output pdf_service uses to color FAILed observations, so the API response and the
    # PDF are always in agreement.
    fields = list(header.template.fields) if header.template else []
    seen_field_ids = {f.id for f in fields}
    for value in header.values:
        if value.field and value.field.id not in seen_field_ids:
            fields.append(value.field)
            seen_field_ids.add(value.field.id)
    values_by_field_id = {value.field_id: value.field_value for value in header.values}
    validation_results = validate_checksheet_values(fields, values_by_field_id)

    result["values"] = [
        {
            "field_id": value.field_id,
            # Breadcrumb-flattened (e.g. "Bearing Seat Dia. of Rotor Shaft (for 6313) > DE") so a
            # grouped field's bare leaf label is never ambiguous in the Dashboard/Android Supervisor
            # Review screens or checksheet history - same helper the PDF uses (TemplateField.breadcrumb_label).
            "field_label": value.field.breadcrumb_label() if value.field else None,
            "field_key": value.field.field_key if value.field else None,
            "field_type": value.field.field_type if value.field else None,
            "display_order": value.field.display_order if value.field else None,
            "required": value.field.required if value.field else None,
            "unit": value.field.unit if value.field else None,
            "default_value": value.field.default_value if value.field else None,
            "options": value.field.options if value.field else None,
            "help_text": value.field.help_text if value.field else None,
            # Storage is never rewritten; a value a boolean control wrote ("true") is READ as its
            # OK / Not OK equivalent so history stays understandable after migration 069.
            "field_value": display_answer(value.field_value, value.field),
            # Inherited from the nearest ancestor group if this specific leaf has none of its own
            # (e.g. "Winding Resistance for Comparison > RY" inherits the group's "Difference not
            # more than 10%" / "TC-142") - see TemplateField.effective_standard_value/_authority_reference.
            "standard_value": value.field.effective_standard_value() if value.field else None,
            "authority_reference": value.field.effective_authority_reference() if value.field else None,
            "validation_status": validation_results[value.field_id].status if value.field_id in validation_results else None,
        }
        for value in header.values
    ]
    return result


SORT_COLUMNS = {
    "created_at": ChecksheetHeader.created_at,
    "submitted_at": ChecksheetHeader.submitted_at,
    "loco_number": Locomotive.loco_number,
    "equipment_name": Equipment.equipment_name,
}


def get_checksheet_list(
    db: Session,
    skip: int = 0,
    limit: int = 10,
    search: str | None = None,
    section_id: int | None = None,
    equipment_id: int | None = None,
    locomotive_id: int | None = None,
    locomotive_type: str | None = None,
    technology: str | None = None,
    work_type: str | None = None,
    status: ChecksheetStatus | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    # Supervisor Checksheet Filtering (technician_mobile, not technician_id - ChecksheetHeader
    # has no technician FK, only technician_mobile, matched against User.mobile - see
    # ChecksheetHeader.technician's primaryjoin). loco_number filters on the same Locomotive join
    # already used by search/locomotive_type/technology above, distinct from the existing
    # locomotive_id filter (which some other callers pass by id, not by number).
    technician_mobile: str | None = None,
    loco_number: str | None = None,
    # BL-DCMS Integration Phase 3: optional, all None by default - an existing caller that never
    # passes these filters sees exactly the same results as before (legacy rows have
    # shed_visit_id/schedule_family/schedule_variant/workflow_stage_type = NULL, which these
    # filters simply don't touch unless explicitly asked for).
    shed_visit_id: int | None = None,
    schedule_family: str | None = None,
    schedule_variant: str | None = None,
    workflow_stage_type: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    current_user: User | None = None,
    # Production-reset phase: "show me what is happening in the shed right now". Restricts the
    # list to checksheets whose shed_visit_id is one of the currently-active visits reported by
    # Operations Dashboard. Default False keeps every existing caller's behaviour identical.
    active_only: bool = False,
    template_id: int | None = None,
    dashboard_view: str | None = None,
    group_by_visit: bool = False,
):
    # locomotive_id/section_id are non-nullable FKs, so joining them (rather than joinedload)
    # never drops rows and lets search/filter/sort reference Locomotive columns directly;
    # contains_eager reuses that same join for serialization instead of issuing a second
    # redundant join. equipment_id is nullable as of Module 36 (M6-HR has no equipment) - an
    # inner join there would silently drop every M6-HR checksheet from this list, so it must be
    # an outer join; contains_eager still works with it (populates None on the outer-join side).
    query = (
        db.query(ChecksheetHeader)
        .join(ChecksheetHeader.locomotive)
        .outerjoin(ChecksheetHeader.equipment)
        .join(ChecksheetHeader.section)
        .options(
            joinedload(ChecksheetHeader.template),
            joinedload(ChecksheetHeader.technician),
            # Module 39: MUST stay a LEFT OUTER JOIN (joinedload's default - do not add
            # innerjoin=True here or switch to .join()). Checksheets approved before Module 39
            # have no digital_signatures row at all; an inner join here would silently drop every
            # one of them from this list for both Admins and Supervisors. See
            # _serialize_header/digital_signature below, which already treats a null
            # header.digital_signature as the normal "legacy approval" case, not an error.
            joinedload(ChecksheetHeader.digital_signature),
            contains_eager(ChecksheetHeader.locomotive),
            contains_eager(ChecksheetHeader.equipment),
            contains_eager(ChecksheetHeader.section)
        )
    )

    if current_user and current_user.role == "Technician" and not planning_reader(current_user):
        query = query.filter(ChecksheetHeader.technician_mobile == current_user.mobile)

    if current_user and not planning_reader(current_user):
        scoped_section_id = supervisor_section_id(current_user)
        if scoped_section_id is not None:
            # Unconditional - ANDed with whatever section_id filter (if any) the client also
            # sent, so a Supervisor can never widen results beyond their own section by passing
            # a different value. This is the server-side enforcement Module 27.5 requires; the
            # `section_id` query param below remains purely a convenience filter within it.
            query = query.filter(ChecksheetHeader.section_id == scoped_section_id)

    if dashboard_view is not None:
        if dashboard_view not in ("all", "tbta"):
            raise HTTPException(status_code=422, detail="Use the grouped review endpoint for inspection tabs.")
        require_tab(current_user, dashboard_view)
        if dashboard_view == "tbta":
            query = query.filter(ChecksheetHeader.workflow_stage_type.in_(("TEST_BEFORE", "TEST_AFTER")))

    if search:
        search_term = f"%{search}%"
        search_conditions = [
            ChecksheetHeader.technician_mobile.ilike(search_term),
            ChecksheetHeader.work_type.ilike(search_term),
            Locomotive.loco_number.ilike(search_term),
            Equipment.equipment_name.ilike(search_term)
        ]
        stripped_search = search.strip()
        if stripped_search.isdigit():
            search_conditions.append(ChecksheetHeader.id == int(stripped_search))
        query = query.join(ChecksheetHeader.template).filter(or_(
            *search_conditions,
            ChecksheetTemplate.template_name.ilike(search_term)
        ))
    if section_id is not None:
        query = query.filter(ChecksheetHeader.section_id == section_id)
    if equipment_id is not None:
        query = query.filter(ChecksheetHeader.equipment_id == equipment_id)
    if locomotive_id is not None:
        query = query.filter(ChecksheetHeader.locomotive_id == locomotive_id)
    if technician_mobile is not None:
        query = query.filter(ChecksheetHeader.technician_mobile == technician_mobile)
    if shed_visit_id is not None:
        query = query.filter(ChecksheetHeader.shed_visit_id == shed_visit_id)
    if schedule_family is not None:
        query = query.filter(ChecksheetHeader.schedule_family == schedule_family)
    if schedule_variant is not None:
        query = query.filter(ChecksheetHeader.schedule_variant == schedule_variant)
    if workflow_stage_type is not None:
        query = query.filter(ChecksheetHeader.workflow_stage_type == workflow_stage_type)
    if template_id is not None:
        query = query.filter(ChecksheetHeader.template_id == template_id)
    if active_only:
        # An unreachable Dashboard must not silently widen the result set to everything, so a
        # failure here yields an empty active-visit list and therefore zero rows - the same
        # outcome as "nothing is in shed", which is the safe reading for an operational view.
        try:
            active_ids = [v.shed_visit_id for v in list_active_shed_visits(db)]
        except Exception:  # noqa: BLE001 - see comment above
            logger.warning("Active shed visits unavailable; active-only checksheet list is empty")
            active_ids = []
        query = query.filter(ChecksheetHeader.shed_visit_id.in_(active_ids))
    if loco_number is not None:
        query = query.filter(Locomotive.loco_number == loco_number)
    if locomotive_type is not None:
        query = query.filter(Locomotive.loco_model == locomotive_type)
    if technology is not None:
        query = query.filter(Locomotive.technology == technology)
    if work_type is not None:
        query = query.filter(ChecksheetHeader.work_type == work_type)
    if status is not None:
        query = query.filter(ChecksheetHeader.status == status.value)
    if date_from is not None:
        query = query.filter(ChecksheetHeader.created_at >= date_from)
    if date_to is not None:
        query = query.filter(ChecksheetHeader.created_at <= date_to)

    if group_by_visit:
        if dashboard_view != "tbta":
            raise HTTPException(status_code=422, detail="Visit grouping is available only for TA/TB.")
        # Page whole visits, never individual checksheets: TB and TA stay together.
        # Legacy records without a visit remain separate instead of merging histories.
        visit_key = func.coalesce(ChecksheetHeader.shed_visit_id, -ChecksheetHeader.id)
        groups = query.with_entities(visit_key).group_by(visit_key)
        total = groups.count()
        keys = [row[0] for row in groups.order_by(
            func.max(ChecksheetHeader.created_at).desc(), visit_key.desc()
        ).offset(skip).limit(limit).all()]
        items = query.filter(visit_key.in_(keys)).order_by(
            ChecksheetHeader.created_at.desc(), ChecksheetHeader.id.desc()
        ).all()
        order = {key: index for index, key in enumerate(keys)}
        items.sort(key=lambda item: order[item.shed_visit_id if item.shed_visit_id is not None else -item.id])
    else:
        total = query.count()
        sort_column = SORT_COLUMNS.get(sort_by, ChecksheetHeader.created_at)
        query = query.order_by(sort_column.asc() if sort_order.lower() == "asc" else sort_column.desc())
        items = query.offset(skip).limit(limit).all()
    return {"items": [_serialize_header(item) for item in items], "total": total}


def get_checksheet_filter_options(db: Session, current_user: User | None = None, dashboard_view: str | None = None,
                                  active_only: bool = False) -> dict[str, Any]:
    """Distinct Technician/Loco Number/Equipment values actually present among the checksheets
    `current_user` is allowed to see - reuses the exact same scoping as get_checksheet_list
    (Technician -> own checksheets only, Supervisor -> own section only, Admin -> unrestricted)
    so the filter dropdowns on the Checksheets page never expose an option that would filter to
    a checksheet the user couldn't otherwise view."""
    base = db.query(ChecksheetHeader)
    if current_user and current_user.role == "Technician" and not planning_reader(current_user):
        base = base.filter(ChecksheetHeader.technician_mobile == current_user.mobile)
    if current_user and not planning_reader(current_user):
        scoped_section_id = supervisor_section_id(current_user)
        if scoped_section_id is not None:
            base = base.filter(ChecksheetHeader.section_id == scoped_section_id)

    # Context (tab + "In shed now"), same rules as get_checksheet_list. Callers that pass neither get the
    # historical, context-free options unchanged.
    if dashboard_view is not None:
        if dashboard_view not in ("all", "tbta"):
            raise HTTPException(status_code=422, detail="Use the grouped review endpoint for inspection tabs.")
        require_tab(current_user, dashboard_view)
        if dashboard_view == "tbta":
            base = base.filter(ChecksheetHeader.workflow_stage_type.in_(("TEST_BEFORE", "TEST_AFTER")))
    active_visits: list = []
    if active_only:
        try:  # unreachable Dashboard -> nothing in shed (never widens), as in get_checksheet_list
            active_visits = list(list_active_shed_visits(db))
        except Exception:  # noqa: BLE001
            logger.warning("Active shed visits unavailable; active-only filter options are empty")
        base = base.filter(ChecksheetHeader.shed_visit_id.in_([v.shed_visit_id for v in active_visits]))

    technician_rows = (
        base.join(User, User.mobile == ChecksheetHeader.technician_mobile, isouter=True)
        .with_entities(ChecksheetHeader.technician_mobile, User.name)
        .distinct()
        .order_by(ChecksheetHeader.technician_mobile)
        .all()
    )
    loco_number_rows = (
        base.join(ChecksheetHeader.locomotive)
        .with_entities(Locomotive.loco_number)
        .distinct()
        .order_by(Locomotive.loco_number)
        .all()
    )
    loco_numbers = {row[0] for row in loco_number_rows}
    if dashboard_view == "tbta" and active_only:
        # TA/TB in shed: also every active visit whose TB/TA work is offered (planned Minor or unplanned),
        # before any checksheet exists - the SHIFT work list's own resolver. The tab itself is authorised
        # above (require_tab); Major-only visits resolve no TB/TA and are not added.
        from app.services.checksheet_work_service import visit_offers_tbta
        for visit in active_visits:
            if visit.loco_number and visit.loco_number not in loco_numbers and visit_offers_tbta(db, visit):
                loco_numbers.add(visit.loco_number)
    equipment_rows = (
        base.join(ChecksheetHeader.equipment)
        .filter(ChecksheetHeader.equipment_id.isnot(None))
        .with_entities(Equipment.id, Equipment.equipment_name)
        .distinct()
        .order_by(Equipment.equipment_name)
        .all()
    )

    return {
        "technicians": [
            {"technician_mobile": mobile, "technician_name": name} for mobile, name in technician_rows
        ],
        "loco_numbers": sorted(loco_numbers),
        "equipment": [
            {"equipment_id": eid, "equipment_name": name} for eid, name in equipment_rows
        ],
    }


def _build_analytics_base_query(
    db: Session,
    section_id: int | None = None,
    equipment_id: int | None = None,
    locomotive_id: int | None = None,
    locomotive_type: str | None = None,
    technology: str | None = None,
    work_type: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    supervisor_id: int | None = None,
    # Production-reset phase: operational dimensions. All optional and all no-ops when omitted,
    # so every existing caller behaves exactly as before.
    shed_visit_id: int | None = None,
    schedule_family: str | None = None,
    schedule_variant: str | None = None,
    status_value: str | None = None,
    technician_mobile: str | None = None,
    active_only: bool = False,
    active_visit_ids: list[int] | None = None,
):
    # equipment_id is nullable as of Module 36 (M6-HR) - outer join so those checksheets aren't
    # silently excluded from analytics/counts, matching the same fix in get_checksheet_list above.
    query = (
        db.query(ChecksheetHeader)
        .join(ChecksheetHeader.locomotive)
        .outerjoin(ChecksheetHeader.equipment)
        .join(ChecksheetHeader.section)
    )
    if section_id is not None:
        query = query.filter(ChecksheetHeader.section_id == section_id)
    if equipment_id is not None:
        query = query.filter(ChecksheetHeader.equipment_id == equipment_id)
    if locomotive_id is not None:
        query = query.filter(ChecksheetHeader.locomotive_id == locomotive_id)
    if locomotive_type is not None:
        query = query.filter(Locomotive.loco_model == locomotive_type)
    if technology is not None:
        query = query.filter(Locomotive.technology == technology)
    if work_type is not None:
        query = query.filter(ChecksheetHeader.work_type == work_type)
    if date_from is not None:
        query = query.filter(ChecksheetHeader.created_at >= date_from)
    if date_to is not None:
        query = query.filter(ChecksheetHeader.created_at <= date_to)
    if supervisor_id is not None:
        # A checksheet's last_modified_by becomes the supervisor's id the moment they act on it
        # (move to review / approve / reject) - the simplest single-column proxy for "checksheets
        # this supervisor is handling or most recently decided on", since there is no dedicated
        # assigned-supervisor column on ChecksheetHeader.
        query = query.filter(ChecksheetHeader.last_modified_by == supervisor_id)
    if shed_visit_id is not None:
        query = query.filter(ChecksheetHeader.shed_visit_id == shed_visit_id)
    if schedule_family is not None:
        query = query.filter(ChecksheetHeader.schedule_family == schedule_family)
    if schedule_variant is not None:
        query = query.filter(ChecksheetHeader.schedule_variant == schedule_variant)
    if status_value is not None:
        query = query.filter(ChecksheetHeader.status == status_value)
    if technician_mobile is not None:
        query = query.filter(ChecksheetHeader.technician_mobile == technician_mobile)
    if active_only:
        # "Work happening in the shed right now". An empty active_visit_ids list must yield zero
        # rows, not "no filter" - hence the explicit in_([]) rather than a falsy short-circuit.
        query = query.filter(ChecksheetHeader.shed_visit_id.in_(active_visit_ids or []))
    return query


def get_checksheet_analytics(
    db: Session,
    section_id: int | None = None,
    equipment_id: int | None = None,
    locomotive_id: int | None = None,
    locomotive_type: str | None = None,
    technology: str | None = None,
    work_type: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    supervisor_id: int | None = None,
    current_user: User | None = None,
    # Production-reset phase: operational dimensions (see _build_analytics_base_query).
    shed_visit_id: int | None = None,
    schedule_family: str | None = None,
    schedule_variant: str | None = None,
    status_value: str | None = None,
    technician_mobile: str | None = None,
    active_only: bool = False,
):
    # Active shed visits come from Operations Dashboard over the integration boundary. A failure
    # there must degrade the shed-visit section of this response, never fail the whole analytics
    # page - active_visits_available tells the UI which of the two happened, so an unreachable
    # Dashboard is never rendered as "no locomotives in shed".
    active_visits: list = []
    active_visits_available = True
    try:
        active_visits = list_active_shed_visits(db)
    except Exception:  # noqa: BLE001 - deliberately broad; see comment above
        logger.warning("Active shed visits unavailable; analytics rendered without visit context")
        active_visits_available = False

    active_visit_ids = [v.shed_visit_id for v in active_visits]

    _operational_filters = dict(
        shed_visit_id=shed_visit_id,
        schedule_family=schedule_family,
        schedule_variant=schedule_variant,
        status_value=status_value,
        technician_mobile=technician_mobile,
        active_only=active_only,
        active_visit_ids=active_visit_ids,
    )

    base_query = _build_analytics_base_query(
        db,
        section_id=section_id,
        equipment_id=equipment_id,
        locomotive_id=locomotive_id,
        locomotive_type=locomotive_type,
        technology=technology,
        work_type=work_type,
        date_from=date_from,
        date_to=date_to,
        supervisor_id=supervisor_id,
        **_operational_filters,
    )
    if current_user and current_user.role == "Technician" and not planning_reader(current_user):
        base_query = base_query.filter(ChecksheetHeader.technician_mobile == current_user.mobile)

    scoped_section_id = supervisor_section_id(current_user) if current_user and not planning_reader(current_user) else None
    if scoped_section_id is not None:
        # Unconditional, same reasoning as get_checksheet_list - narrows regardless of whatever
        # section_id filter param was also passed.
        base_query = base_query.filter(ChecksheetHeader.section_id == scoped_section_id)

    if scoped_section_id is not None:
        # "Dashboard statistics must display statistics only for the supervisor's section" - the
        # locomotive/equipment/technician/supervisor totals below are otherwise global counts,
        # unrelated to base_query's own checksheet-level filtering, so each needs its own
        # section-scoped query. Locomotive has no section_id column - a locomotive "belongs" to a
        # section if it has at least one checksheet against that section.
        total_locomotives = (
            db.query(Locomotive)
            .join(ChecksheetHeader, ChecksheetHeader.locomotive_id == Locomotive.id)
            .filter(ChecksheetHeader.section_id == scoped_section_id)
            .distinct()
            .count()
        )
        total_equipment = (
            db.query(Equipment)
            .join(SectionEquipmentMap, SectionEquipmentMap.equipment_id == Equipment.id)
            .filter(SectionEquipmentMap.section_id == scoped_section_id)
            .distinct()
            .count()
        )
        total_technicians = db.query(User).filter(User.role == "Technician", User.section_id == scoped_section_id).count()
        total_supervisors = db.query(User).filter(User.role == "Supervisor", User.section_id == scoped_section_id).count()
    else:
        total_locomotives = db.query(Locomotive).count()
        total_equipment = db.query(Equipment).count()
        total_technicians = db.query(User).filter(User.role == "Technician").count()
        total_supervisors = db.query(User).filter(User.role == "Supervisor").count()

    # "Today" is the Asia/Kolkata calendar day, expressed as the NAIVE UTC range the columns are
    # stored in: an 00:30 IST submission belongs to that IST day, not to the UTC day that is still
    # running. Storage stays UTC - only the boundary is derived (app/core/ist_time.py).
    today_ist = ist_today()
    today_start, today_end = ist_day_bounds(today_ist)

    today_submitted = base_query.filter(
        ChecksheetHeader.submitted_at >= today_start,
        ChecksheetHeader.submitted_at < today_end
    ).count()

    pending_review = base_query.filter(
        ChecksheetHeader.status.in_([ChecksheetStatus.SUBMITTED.value, ChecksheetStatus.UNDER_REVIEW.value])
    ).count()
    signed = base_query.filter(ChecksheetHeader.status == ChecksheetStatus.APPROVED.value).count()
    rejected = base_query.filter(ChecksheetHeader.status == ChecksheetStatus.REJECTED.value).count()
    # No backend status exists for "needs correction" separately from REJECTED - always 0, matching
    # the same forward-compatible-but-currently-dead-slot precedent used on the Android app.
    needs_correction = 0

    status_rows = (
        base_query.with_entities(ChecksheetHeader.status, func.count(ChecksheetHeader.id))
        .group_by(ChecksheetHeader.status)
        .all()
    )
    status_distribution = {s.value: 0 for s in ChecksheetStatus}
    for status_value, count in status_rows:
        if status_value in status_distribution:
            status_distribution[status_value] = count

    section_rows = (
        base_query.with_entities(ChecksheetHeader.section_id, Section.name, func.count(ChecksheetHeader.id))
        .group_by(ChecksheetHeader.section_id, Section.name)
        .all()
    )
    by_section = [
        {"section_id": row_section_id, "section_name": section_name, "count": count}
        for row_section_id, section_name, count in section_rows
    ]

    equipment_rows = (
        base_query.with_entities(ChecksheetHeader.equipment_id, Equipment.equipment_name, func.count(ChecksheetHeader.id))
        .group_by(ChecksheetHeader.equipment_id, Equipment.equipment_name)
        .all()
    )
    by_equipment = [
        {"equipment_id": row_equipment_id, "equipment_name": equipment_name, "count": count}
        for row_equipment_id, equipment_name, count in equipment_rows
    ]

    # Daily trend is always the trailing 30 days regardless of date_from/date_to (it is a fixed,
    # named chart - "last 30 days" - not a dynamically resized range), but still respects every
    # other filter (section/equipment/technology/work_type/supervisor).
    trend_start_ist = today_ist - timedelta(days=29)
    trend_start, _ = ist_day_bounds(trend_start_ist)
    trend_query = _build_analytics_base_query(
        db,
        section_id=section_id,
        equipment_id=equipment_id,
        locomotive_id=locomotive_id,
        locomotive_type=locomotive_type,
        technology=technology,
        work_type=work_type,
        supervisor_id=supervisor_id,
        **_operational_filters,
    )
    if current_user and current_user.role == "Technician" and not planning_reader(current_user):
        trend_query = trend_query.filter(ChecksheetHeader.technician_mobile == current_user.mobile)
    if scoped_section_id is not None:
        trend_query = trend_query.filter(ChecksheetHeader.section_id == scoped_section_id)

    # Bucketed in Python by IST calendar day rather than with SQL date(): date() would bucket by
    # the UTC day and push every 00:00-05:30 IST submission into the previous day. The range is
    # bounded to 30 IST days, so this reads at most those rows' submitted_at values.
    trend_rows = (
        trend_query.filter(
            ChecksheetHeader.submitted_at >= trend_start,
            ChecksheetHeader.submitted_at < today_end
        )
        .with_entities(ChecksheetHeader.submitted_at)
        .all()
    )
    trend_map: dict[str, int] = {}
    for (submitted_at,) in trend_rows:
        day = ist_date_of(submitted_at)
        if day is not None:
            key = day.isoformat()
            trend_map[key] = trend_map.get(key, 0) + 1
    daily_trend = []
    for offset in range(30):
        day_str = (trend_start_ist + timedelta(days=offset)).isoformat()
        daily_trend.append({"date": day_str, "count": trend_map.get(day_str, 0)})

    # Recent activity - one event per checksheet, picking whichever of submitted/approved/rejected
    # is the most recent non-null timestamp on that row (there is no dedicated audit-log table).
    candidates = (
        base_query.options(
            joinedload(ChecksheetHeader.submitted_by_user),
            joinedload(ChecksheetHeader.approved_by_user),
            joinedload(ChecksheetHeader.rejected_by_user)
        )
        .order_by(ChecksheetHeader.last_modified_at.desc().nullslast(), ChecksheetHeader.created_at.desc())
        .limit(50)
        .all()
    )

    def pick_event(header: ChecksheetHeader):
        options = [
            ("REJECTED", header.rejected_at, header.rejected_by_user),
            ("APPROVED", header.approved_at, header.approved_by_user),
            ("SUBMITTED", header.submitted_at, header.submitted_by_user),
        ]
        valid = [option for option in options if option[1] is not None]
        if valid:
            return max(valid, key=lambda option: option[1])
        return ("CREATED", header.created_at, None)

    activity_events = []
    for header in candidates:
        event, at, actor_user = pick_event(header)
        activity_events.append({
            "checksheet_id": header.id,
            "event": event,
            "at": at,
            "actor_name": actor_user.name if actor_user else None,
            "actor_role": actor_user.role if actor_user else None,
            "locomotive_number": header.locomotive.loco_number if header.locomotive else None,
            "equipment_name": header.equipment.equipment_name if header.equipment else None,
            "section_name": header.section.name if header.section else None
        })
    activity_events.sort(key=lambda event: event["at"], reverse=True)

    # -----------------------------------------------------------------------------------
    # Production-reset phase: operational dimensions.
    # Every one of these reads schedule/visit straight off checksheet_header, whose values were
    # copied from the owning shed visit at creation time and validated against it
    # (_ensure_active_shed_visit_ownership). Nothing here parses a template name.
    # -----------------------------------------------------------------------------------
    schedule_rows = (
        base_query.with_entities(
            ChecksheetHeader.schedule_family,
            ChecksheetHeader.schedule_variant,
            func.count(ChecksheetHeader.id),
        )
        .group_by(ChecksheetHeader.schedule_family, ChecksheetHeader.schedule_variant)
        .all()
    )
    by_schedule = [
        {"schedule_family": family, "schedule_variant": variant, "count": count}
        for family, variant, count in schedule_rows
    ]

    locomotive_rows = (
        base_query.with_entities(
            ChecksheetHeader.locomotive_id, Locomotive.loco_number, func.count(ChecksheetHeader.id)
        )
        .group_by(ChecksheetHeader.locomotive_id, Locomotive.loco_number)
        .order_by(func.count(ChecksheetHeader.id).desc())
        .all()
    )
    by_locomotive = [
        {"locomotive_id": loco_id, "loco_number": loco_number, "count": count}
        for loco_id, loco_number, count in locomotive_rows
    ]

    # Technician identity lives on checksheet_header.technician_mobile (the submitting user's
    # mobile); resolve to a display name via users rather than denormalising a name column.
    technician_rows = (
        base_query.with_entities(
            ChecksheetHeader.technician_mobile, func.count(ChecksheetHeader.id)
        )
        .group_by(ChecksheetHeader.technician_mobile)
        .order_by(func.count(ChecksheetHeader.id).desc())
        .all()
    )
    technician_names: dict[str, str] = {}
    mobiles = [m for m, _ in technician_rows if m]
    if mobiles:
        technician_names = {
            mobile: name
            for mobile, name in db.query(User.mobile, User.name).filter(User.mobile.in_(mobiles)).all()
        }
    by_technician = [
        {
            "technician_mobile": mobile,
            "technician_name": technician_names.get(mobile),
            "count": count,
        }
        for mobile, count in technician_rows
    ]

    # Per-active-visit workload. Built from the visits Operations Dashboard reports as in shed,
    # left-joined against whatever checksheets exist for each - so a locomotive that has just
    # arrived correctly shows up with a zero row rather than being invisible.
    workload_rows = (
        base_query.with_entities(
            ChecksheetHeader.shed_visit_id, ChecksheetHeader.status, func.count(ChecksheetHeader.id)
        )
        .filter(ChecksheetHeader.shed_visit_id.isnot(None))
        .group_by(ChecksheetHeader.shed_visit_id, ChecksheetHeader.status)
        .all()
    )
    counts_by_visit: dict[int, dict[str, int]] = {}
    for visit_id, status_value_row, count in workload_rows:
        counts_by_visit.setdefault(visit_id, {})[status_value_row] = count

    locos_by_number = {
        loco_number: loco_id
        for loco_id, loco_number in db.query(Locomotive.id, Locomotive.loco_number).all()
    }
    active_visit_workload = []
    for visit in active_visits:
        per_status = counts_by_visit.get(visit.shed_visit_id, {})
        active_visit_workload.append({
            "shed_visit_id": visit.shed_visit_id,
            "loco_number": visit.loco_number,
            "locomotive_id": locos_by_number.get(visit.loco_number),
            "schedule_family": visit.schedule_family,
            "schedule_variant": visit.schedule_variant,
            "arrival_at": visit.arrival_at,
            "total": sum(per_status.values()),
            "draft": per_status.get(ChecksheetStatus.DRAFT.value, 0),
            "submitted": per_status.get(ChecksheetStatus.SUBMITTED.value, 0),
            "under_review": per_status.get(ChecksheetStatus.UNDER_REVIEW.value, 0),
            "approved": per_status.get(ChecksheetStatus.APPROVED.value, 0),
            "rejected": per_status.get(ChecksheetStatus.REJECTED.value, 0),
        })

    return {
        "total_locomotives": total_locomotives,
        "total_equipment": total_equipment,
        "total_technicians": total_technicians,
        "total_supervisors": total_supervisors,
        "today_submitted": today_submitted,
        "pending_review": pending_review,
        "signed": signed,
        "rejected": rejected,
        "needs_correction": needs_correction,
        "daily_trend": daily_trend,
        "by_section": by_section,
        "by_equipment": by_equipment,
        "status_distribution": status_distribution,
        "recent_activity": activity_events[:20],
        "by_schedule": by_schedule,
        "by_locomotive": by_locomotive,
        "by_technician": by_technician,
        "active_visit_workload": active_visit_workload,
        "active_visits_available": active_visits_available,
    }


def _validate_na_answers(db: Session, template_id: int, provided_values: list[dict],
                         loco_model: str | None) -> None:
    """Refuses "N/A" where the row is genuinely applicable to this locomotive's model.

    Generic by construction: it names no section, no template and no locomotive model. The rule
    lives entirely in template_fields.required_for_loco_models (migration 064), so a future performa
    expresses the same thing by populating that column - never by adding a branch here.

    Fields with no restriction (every existing field) are untouched: "N/A" is just a value to them.
    """
    answered = {v.get("field_id"): v.get("value") for v in provided_values}
    if not answered:
        return
    restricted = (
        db.query(TemplateField)
        .filter(TemplateField.template_id == template_id,
                TemplateField.id.in_([f for f in answered if f is not None]),
                TemplateField.required_for_loco_models.isnot(None))
        .all()
    )
    offending = sorted(
        field.id for field in restricted
        if str(answered.get(field.id) or "").strip().upper() == TemplateField.NOT_APPLICABLE
        and not field.na_is_allowed_for(loco_model)
    )
    if offending:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "N_A_NOT_ALLOWED_FOR_LOCO_MODEL",
                "message": ("Some checking points apply to this locomotive and cannot be answered "
                            "'N/A'. Record the actual result for them."),
                "field_ids": offending,
                "loco_model": loco_model,
            },
        )


def _loco_model_for_checksheet(db: Session, locomotive_id: int | None) -> str | None:
    """The locomotive's model, for per-field model scope (migrations/060)."""
    if locomotive_id is None:
        return None
    return db.query(Locomotive.loco_model).filter(Locomotive.id == locomotive_id).scalar()


def legacy_scope_exempt_field_ids(db: Session, header) -> set[int]:
    """Migration 101 legacy exception: a checksheet listed in minor_checkpoint_schedule_fix_101_exempt was
    submitted BEFORE 101 scheduled previously-unscheduled checkpoints, so those checkpoints are not required of it
    (its original scope). Every other checksheet is validated as before. Empty when 101 is not applied."""
    from sqlalchemy import text as _text
    try:
        with db.begin_nested():
            rows = db.execute(_text(
                "SELECT f.template_field_id FROM minor_checkpoint_schedule_fix_101 f "
                "JOIN minor_inspection_checkpoint cp ON cp.id = f.checkpoint_id "
                "WHERE cp.template_id = :t AND EXISTS (SELECT 1 FROM minor_checkpoint_schedule_fix_101_exempt e "
                "WHERE e.checksheet_id = :h)"), {"t": header.template_id, "h": header.id}).all()
    except Exception:
        return set()
    return {r[0] for r in rows}


def _validate_required_values_for_template(
    db: Session, template_id: int, provided_values: list[dict], schedule_variant: str | None = None,
    loco_model: str | None = None, exempt_field_ids: set[int] | None = None,
):
    # build a map of provided values by field_id
    provided_map = {v.get('field_id'): v.get('value') for v in provided_values}

    # fetch required active fields for the template
    required_fields = db.query(TemplateField).filter(TemplateField.template_id == template_id, TemplateField.required == True, TemplateField.is_active == True).all()
    # Minor Inspection equipment checksheet: only the checkpoints that apply to the visit's own
    # schedule are required (an IA visit is never asked for an IC-only checkpoint).
    applicable = minor_inspection_service.applicable_field_ids(db, template_id, schedule_variant)
    if applicable is not None:
        required_fields = [f for f in required_fields if f.id in applicable]
    # migrations/060: a field scoped to other locomotive models is not rendered for this
    # locomotive, so it can never be filled in - requiring it would make the checksheet
    # permanently unsubmittable. Out-of-scope fields are dropped from the required set for exactly
    # the same reason an out-of-variant Minor checkpoint is, just above.
    required_fields = [f for f in required_fields if f.applies_to_loco_model(loco_model)
                       and f.id not in (exempt_field_ids or ())]
    missing = []
    for f in required_fields:
        # Hotfix: a GROUP field is a container, not an observation - it carries no value of its
        # own (see validate_checksheet_values's identical "groups never receive a result of their
        # own" skip, and TemplateField.breadcrumb_label's parent-walk, which both already treat
        # groups this way). A template that marks a group required=True (meaning "this checking
        # point must be filled in", i.e. its children) was being read here as "the group itself
        # must carry a non-empty value" - something no client ever sends for a group, since none
        # of them render an input for a container. That made submission permanently
        # unsubmittable for any such checksheet, no matter what the technician entered, because
        # the missing "value" could never be produced. Every other consumer of required/group
        # semantics already skips groups; this was the one place that didn't.
        if f.field_type == 'group':
            continue
        val = provided_map.get(f.id)
        # consider provided if not None and not empty string
        if val is None:
            missing.append(f.field_label or f.field_key)
            continue
        if isinstance(val, str) and val.strip() == "":
            missing.append(f.field_label or f.field_key)
            continue
        # number fields: allow numeric strings
        if f.field_type == 'number':
            try:
                if val == '':
                    missing.append(f.field_label or f.field_key)
                else:
                    float(val)
            except Exception:
                missing.append(f.field_label or f.field_key)
    return missing


def _ensure_equipment_technology_matches_locomotive(db: Session, equipment_id: int | None, locomotive_id: int) -> None:
    """Module 29.12: a checksheet's equipment must belong to the same Technology as its
    locomotive (e.g. a Conventional locomotive must never be paired with a 3-Phase-only
    equipment such as TMB). The Android app already only offers technology-compatible equipment
    in its dropdown, but the backend must reject a mismatch even if a request is crafted by hand -
    this is the single enforcement point for both create and update.

    Module 36: equipment_id is None for M6-HR (no equipment at all) - the query below then
    matches zero SectionEquipmentMap rows (equipment_id is NOT NULL there), so mapped_technologies
    is empty and this returns via the existing "nothing to enforce against" branch. The real
    technology check for M6-HR happens in _ensure_template_matches_selection instead, since there
    the check is against the template actually chosen rather than an equipment mapping that
    doesn't exist."""
    locomotive = db.query(Locomotive).filter(Locomotive.id == locomotive_id).first()
    if locomotive is None or locomotive.technology is None:
        return

    loco_technology = normalize_technology(locomotive.technology)
    mapped_technologies = {
        normalize_technology(technology)
        for (technology,) in db.query(SectionEquipmentMap.technology)
        .filter(SectionEquipmentMap.equipment_id == equipment_id, SectionEquipmentMap.is_active == True)
        .distinct()
        .all()
    }
    if not mapped_technologies:
        # Equipment with no recorded technology mapping at all (e.g. legacy data) - nothing to
        # enforce against, so it is not rejected.
        return

    if loco_technology not in mapped_technologies:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected equipment's technology does not match the locomotive's technology.",
        )

    # Module 40: Technology alone isn't enough for sections (M4-HR) where the same equipment_name
    # exists as separate equipment records per Locomotive Model (WAG9HC vs WAP-7, both 3-Phase) -
    # the Android/Dashboard equipment list is already filtered by locomotive_id (see
    # equipment_service.get_all_equipment), but a hand-crafted request must be rejected here too,
    # the same defense-in-depth this function already applies to technology.
    equipment = db.query(Equipment).filter(Equipment.id == equipment_id).first()
    if equipment is not None and not equipment_code_matches_locomotive_model(db, equipment, locomotive.loco_model):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected equipment does not match the locomotive's model.",
        )


def _ensure_values_belong_to_template(
    db: Session, template_id: int, field_ids, loco_model: str | None = None, strict_scope: bool = False
) -> set[int]:
    """Every submitted value must be for a field of the checksheet's OWN template. A checksheet
    renders only its own template's fields (checksheet_template_service._own_fields), so a field of
    any other template can only come from a stale or hand-crafted request - it is refused
    (400 FIELD_NOT_IN_TEMPLATE), never stored against this checksheet.

    Returns the ids of the checksheet's OWN fields that do not apply to this locomotive's model
    (migrations/060 per-field loco_models scope). Those are NOT refused any more: the caller must
    drop them from the values it persists (_without_field_ids) and record the drop
    (_log_dropped_out_of_model_scope_values).

    WHY DROP RATHER THAN REFUSE. Refusing them made whole checksheets permanently unsubmittable in
    production: the Android app requests a template without naming the locomotive's model, so it
    receives every field, and FormStateManager seeds every field it receives with "" - every
    create therefore carried the out-of-scope ids whatever the technician did. Template 511
    (CONV-ELEC-TBTA) has 8 WAG5-only fields and the whole Conventional fleet is WAP-4, so no
    Conventional Test Before could ever be created (71 rejections, 2026-10-18 .. 2026-11-06), and
    3PH-BOGIE-TBTA (474) would have done the same to the first WAP-5. A field that does not apply to
    this locomotive is not part of this locomotive's checksheet, so a value for it is discarded -
    recorded with ids and a count, never the value - and the rest of the checksheet is kept.

    This is deliberately broader than the schedule-scope rule (minor_inspection_service.
    ensure_values_within_scope drops only EMPTY out-of-schedule values and still refuses real
    data): an older client RENDERS these model-scoped rows, so a technician may type into them, and
    refusing those values would keep that technician blocked with no way forward on the device.

    The model is the server's own record (the locomotive row, which create_checksheet has already
    proven is the active shed visit's locomotive); no client-supplied model is ever consulted.

    A MISSING model is never guessed at. When the locomotive row carries no model, nothing can be
    said about which scoped fields apply, so values for scoped fields are neither dropped nor stored:
    the request is refused (400 FIELD_NOT_IN_LOCO_MODEL_SCOPE, the pre-fix contract) and the gap
    is logged so the locomotive's record can be corrected.
    """
    wanted = {field_id for field_id in field_ids if field_id is not None}
    if not wanted:
        return set()
    own_fields = (
        db.query(TemplateField)
        .filter(TemplateField.id.in_(wanted), TemplateField.template_id == template_id)
        .all()
    )
    owned = {f.id for f in own_fields}
    foreign = sorted(wanted - owned)
    if foreign:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "FIELD_NOT_IN_TEMPLATE",
                "message": "Values were supplied for fields that do not belong to this checksheet's template.",
                "field_ids": foreign,
            },
        )
    if not strict_scope:
        return set()
    out_of_scope = {f.id for f in own_fields if not f.applies_to_loco_model(loco_model)}
    if out_of_scope and canonical_loco_model(loco_model) is None:
        from app.core.request_context import get_request_context

        logger.warning(
            "CHECKSHEET_LOCO_MODEL_UNKNOWN request_id=%s template=%s scoped_fields=%s field_ids=%s",
            get_request_context().request_id, template_id, len(out_of_scope), sorted(out_of_scope),
            extra={
                "action": "CHECKSHEET_LOCO_MODEL_UNKNOWN",
                "template_id": template_id,
                "scoped_field_ids": sorted(out_of_scope),
                "scoped_count": len(out_of_scope),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "FIELD_NOT_IN_LOCO_MODEL_SCOPE",
                "message": "This locomotive has no model recorded, so its model-specific fields cannot be "
                           "checked. Ask an Administrator to set the locomotive's model.",
                "field_ids": sorted(out_of_scope),
            },
        )
    return out_of_scope


def _without_field_ids(values, field_ids: set[int]):
    """The submitted values minus `field_ids` - the ONE place a create or update removes values it
    must not persist, so every later check (required-field, N/A, schedule scope) and the
    persistence loop all see exactly the same filtered collection."""
    if values is None or not field_ids:
        return values
    return [v for v in values if v.field_id not in field_ids]


def _log_dropped_out_of_model_scope_values(
    *, operation: str, field_ids: set[int], template_id, loco_model, shed_visit_id, checksheet_id=None,
) -> None:
    """Audit trail for values discarded because their field does not apply to this locomotive's
    model. Ids, count, template, model and request id only - never a field value."""
    if not field_ids:
        return
    from app.core.request_context import get_request_context

    request_id = get_request_context().request_id
    logger.warning(
        "CHECKSHEET_VALUES_OUT_OF_MODEL_SCOPE_DROPPED operation=%s request_id=%s visit=%s template=%s "
        "checksheet=%s loco_model=%s dropped=%s field_ids=%s",
        operation, request_id, shed_visit_id, template_id, checksheet_id, loco_model,
        len(field_ids), sorted(field_ids),
        extra={
            "action": "CHECKSHEET_VALUES_OUT_OF_MODEL_SCOPE_DROPPED",
            "operation": operation,
            "shed_visit_id": shed_visit_id,
            "template_id": template_id,
            "checksheet_id": checksheet_id,
            "loco_model": loco_model,
            "dropped_field_ids": sorted(field_ids),
            "dropped_count": len(field_ids),
        },
    )


def _ensure_template_matches_selection(
    db: Session, template_id: int, equipment_id: int | None, maintenance_type: str | None,
    section_id: int | None = None, locomotive_id: int | None = None,
) -> None:
    """Module 32: mirrors _ensure_equipment_technology_matches_locomotive's enforcement pattern.
    Some equipment (e.g. Traction Motor) has more than one active template for the same
    equipment+technology, disambiguated only by maintenance_type (GC vs Overhaul) - the Android
    app already only lets a Technician resolve one specific template_id via that selection, but the
    backend must reject a checksheet whose template_id doesn't actually belong to its own
    equipment_id, or whose maintenance_type doesn't match the template actually chosen, even if a
    request is crafted by hand.

    Module 36: a template with equipment_id NULL is either a section-wide common page (Module
    29.5, e.g. M35-Aux's shared front page - never submitted against on its own) or a fully
    equipment-less section's entire checksheet (M6-HR - submitted against directly). The two are
    indistinguishable by equipment_id alone, but only the latter is ever the target of a real
    create_checksheet/update_checksheet call, so the check below (section_id + locomotive
    technology match) only fires when the caller actually supplied those - the M35-Aux common-page
    template is never itself a checksheet's template_id, so it never reaches this call at all in
    practice."""
    template = db.query(ChecksheetTemplate).filter(ChecksheetTemplate.id == template_id).first()
    if template is None:
        return

    if template.equipment_id is None:
        if section_id is not None and template.section_id != section_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected template does not belong to the selected section.",
            )
        if locomotive_id is not None and template.technology is not None:
            locomotive = db.query(Locomotive).filter(Locomotive.id == locomotive_id).first()
            if locomotive is not None and locomotive.technology is not None:
                if normalize_technology(locomotive.technology) != normalize_technology(template.technology):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Selected template does not match the locomotive's technology.",
                    )
        return

    if template.equipment_id != equipment_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected template does not belong to the selected equipment.",
        )

    if template.maintenance_type is not None and template.maintenance_type != maintenance_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected template does not match the selected maintenance type.",
        )


def authorize_checksheet_access(header: ChecksheetHeader, current_user: User, *, read_only=False) -> None:
    """Shared access check reused by the PDF generate/download/preview endpoints (previously each
    only checked the Technician case, leaving Supervisors able to fetch any section's PDF) -
    matches the same rule already enforced in get_checksheet_detail/update_checksheet/
    delete_checksheet: a Technician may only access their own checksheets, a Supervisor only
    their assigned section's, and Admin is unrestricted. A planning reader (PPIO, either role) may
    READ any checksheet; it never passes this check for anything else (read_only=False)."""
    if read_only and planning_reader(current_user):
        return
    if current_user.role == "Technician" and header.technician_mobile != current_user.mobile:
        security_logger.warning(
            "Permission denied: checksheet belongs to a different technician",
            extra={"action": "PERMISSION_DENIED", "success": False, "checksheet_id": header.id},
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    scoped_section_id = supervisor_section_id(current_user)
    if scoped_section_id is not None and header.section_id != scoped_section_id:
        security_logger.warning(
            "Permission denied: checksheet outside supervisor's assigned section",
            extra={"action": "PERMISSION_DENIED", "success": False, "checksheet_id": header.id, "checksheet_section_id": header.section_id},
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def get_checksheet_detail(db: Session, checksheet_id: int, current_user: User | None = None):
    header = (
        db.query(ChecksheetHeader)
        .options(
            joinedload(ChecksheetHeader.template),
            joinedload(ChecksheetHeader.technician),
            joinedload(ChecksheetHeader.locomotive),
            joinedload(ChecksheetHeader.equipment),
            joinedload(ChecksheetHeader.section),
            # Module 39: LEFT OUTER JOIN, same reasoning as get_checksheet_list above - a
            # pre-Module-39 approved checksheet has no digital_signatures row and must still load.
            joinedload(ChecksheetHeader.digital_signature),
            joinedload(ChecksheetHeader.values).joinedload(ChecksheetValue.field)
        )
        .filter(ChecksheetHeader.id == checksheet_id)
        .first()
    )
    if not header:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found")

    if current_user and current_user.role == "Technician" and not planning_reader(current_user) and header.technician_mobile != current_user.mobile:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    scoped_section_id = supervisor_section_id(current_user) if current_user and not planning_reader(current_user) else None
    if scoped_section_id is not None and header.section_id != scoped_section_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    detail = _serialize_detail(header, db)
    # Gate B3, advisory for the UI only (every gate re-checks): is a submitted Test After's evidence stale?
    # One Operations Dashboard call, made only for a stamped, submitted Test After, or an open one that needs its
    # recheck; None when unknown. The same state yields ta_review_token, which a recheck / revalidation must echo
    # so a confirmation made from a stale page is refused.
    submitted = (header.ta_evidence_basis is not None
                 and header.status in test_after_recheck_service.SUBMITTED_STATES)
    open_recheck = (header.status in test_after_recheck_service.EDITABLE
                    and test_after_recheck_service.recheck_required(header))
    if test_after_recheck_service.is_test_after(header) and (submitted or open_recheck):
        state = test_after_recheck_service.maintenance_state_or_none(header.shed_visit_id)
        if submitted:
            detail["ta_evidence_invalidated"] = (
                None if state is None else test_after_recheck_service.evidence_invalidated(header, state))
        detail["ta_supervisor_correctable"] = test_after_recheck_service.supervisor_may_correct(header)
        if state is not None:
            detail["ta_review_token"] = test_after_recheck_service.review_token(
                header, test_after_recheck_service.current_values(db, header.id), state)
    return detail


# ---------------------------------------------------------------------------
# Production reset phase: active-shed-visit ownership
# ---------------------------------------------------------------------------
# Authoritative operational rule from this phase onward: a NEW checksheet must belong to a
# locomotive that is currently in shed under an ACTIVE shed visit. Before the reset, every
# checksheet was created "legacy style" keyed only on loco/section/template (verified: 80/80
# pre-reset rows had shed_visit_id IS NULL), which is precisely the disconnected data this phase
# exists to stop producing - such a row cannot be attributed to a visit, a schedule or a stage,
# so it can never appear correctly in visit/schedule analytics.
#
# The active-visit list comes from list_active_shed_visits() - the SAME accessor
# checksheet_work_service already uses to resolve a visit by id - and NOT from a local
# `shed_visits` query: that table belongs to Operations Dashboard, and BL-DCMS reads it strictly
# over the integration boundary (app/services/operations_dashboard_client). A visit that is not in
# that list is, by construction, not currently active.
#
# The shed visit - never the template name - is the authoritative source of
# schedule_family/schedule_variant, so those are cross-checked against the visit rather than
# trusted from the request body.


def _ensure_active_shed_visit_ownership(db: Session, checksheet: ChecksheetHeaderCreate):
    """Reject any new checksheet that is not owned by a current active shed visit. Returns that
    active visit (ActiveShedVisitResponse) so the caller can apply visit-state gates without a
    second Operations Dashboard call.

    Deliberately raises 400 rather than silently downgrading to a legacy (NULL shed_visit_id)
    row: creating an uncorrelated checksheet is exactly the failure mode this phase removes, so
    it must be visible to the caller instead of quietly producing unattributable history.
    """
    if checksheet.shed_visit_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "A checksheet must belong to an active shed visit. shed_visit_id, "
                "schedule_family, schedule_variant and workflow_stage_type are required; "
                "legacy checksheets keyed only on locomotive/template are no longer accepted."
            ),
        )

    # Propagates OperationsDashboardIntegrationError when Dashboard is unreachable. That is
    # intentional: if we cannot confirm the visit is active we must not persist the checksheet,
    # because an unverified row is exactly the ambiguous history this phase eliminates.
    active_visits = list_active_shed_visits(db)
    visit = next(
        (v for v in active_visits if v.shed_visit_id == checksheet.shed_visit_id), None
    )
    if visit is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Shed visit {checksheet.shed_visit_id} is not an active shed visit. "
                "Checksheets may only be created for a locomotive currently in shed."
            ),
        )

    # PPIO centralized planning: an unplanned visit (shed in, schedule not yet assigned by PPIO) has
    # no checksheet scope at all. Refused before the schedule comparison below, which a request
    # declaring no schedule would otherwise pass (NULL == NULL).
    if visit_schedule_scope.is_unplanned(visit):
        # Test Before / Test After are independent of PPIO's planning (variant-independent performas): they
        # may be recorded before planning, with NO schedule. Everything else still waits for PPIO.
        if (checksheet.workflow_stage_type in visit_schedule_scope.STAGE_EVIDENCE_TYPES
                and checksheet.schedule_variant is None and checksheet.schedule_family in (None, "MINOR")):
            checksheet.schedule_family = None
        else:
            visit_schedule_scope.refuse_if_unplanned(visit)

    # The visit owns the locomotive. Operations Dashboard identifies it by loco_number, so
    # resolve this header's locomotive_id locally and compare numbers - this is what stops a
    # checksheet being filed against visit X while naming locomotive Y.
    loco_number = db.query(Locomotive.loco_number).filter(
        Locomotive.id == checksheet.locomotive_id
    ).scalar()
    if loco_number is None or str(loco_number).strip() != str(visit.loco_number).strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Locomotive mismatch: shed visit {checksheet.shed_visit_id} is for loco "
                f"{visit.loco_number}, but this checksheet names a different locomotive."
            ),
        )

    # Schedule comes from the visit, never inferred from the template name. A client declaring a
    # different family/variant than the visit records is rejected, not silently accepted.
    if (checksheet.schedule_family or None) != (visit.schedule_family or None) or (
        checksheet.schedule_variant or None
    ) != (visit.schedule_variant or None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Schedule mismatch: shed visit {checksheet.shed_visit_id} is recorded as "
                f"{visit.schedule_family}/{visit.schedule_variant}, but this checksheet declares "
                f"{checksheet.schedule_family}/{checksheet.schedule_variant}. "
                "The shed visit is authoritative."
            ),
        )

    # The shared eligibility gate (checksheet_eligibility_service): the combination must be work
    # the SAME resolver the Android work list renders from actually produces. MINOR's stage
    # performas go through their own half of that gate at the TB/TA branch of create_checksheet,
    # and Minor Inspection equipment through minor_inspection_service.validate_new_instance.
    if visit.schedule_family == "MAJOR":
        checksheet_eligibility_service.assert_major_selection_is_resolved_work(db, checksheet)
    return visit


# Structured conflict codes for the MINOR stage gates, sent as detail={"code", "message"} so the
# Android app can show the technician the real reason instead of a generic failure.
TEST_BEFORE_SKIPPED = "TEST_BEFORE_SKIPPED"
TEST_AFTER_LOCKED = "TEST_AFTER_LOCKED"


def _ensure_test_before_not_skipped(visit) -> None:
    """Operations Dashboard migration 012: an Admin skipped this visit's Test Before. A skipped Test
    Before stays distinguishable from a completed one forever, so no new Test Before checksheet may
    be started for the visit. `visit` None (ownership gate bypassed) or an older Dashboard that does
    not report the flag applies no gate."""
    if visit is not None and visit.test_before_skipped:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": TEST_BEFORE_SKIPPED,
                "message": "Test Before was skipped for this shed visit.",
            },
        )


def _ensure_test_after_unlocked(
    db: Session, checksheet: ChecksheetHeaderCreate, locomotive_technology: str | None, visit=None, package=None,
    loco_model: str | None = None,
) -> None:
    """Server-side Test After gate for every MINOR variant - the same rule the technician work
    queue displays (checksheet_work_service.compute_test_after_availability): Test Before satisfied
    AND the whole Inspection stage configured AND every required Inspection checksheet satisfied.
    Creating a new TEST_AFTER checksheet before that is a 409 and writes nothing. Correcting/
    resubmitting an existing (e.g. REJECTED) Test After goes through update/status, not here."""
    from app.services.checksheet_work_service import compute_test_after_availability

    available, locked_reason, _ = compute_test_after_availability(
        db, checksheet.shed_visit_id, locomotive_technology, checksheet.schedule_variant,
        test_before_skipped=bool(visit is not None and (visit.test_before_skipped or visit.test_before_legacy_waived)),
        inspection_completed=visit.inspection_completed if visit is not None else None,
        package=package,
        loco_model=loco_model,
        test_before_status=getattr(visit, "test_before_status", None) if visit is not None else None,
    )
    if not available:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": TEST_AFTER_LOCKED,
                "message": locked_reason or "Test After is not available yet for this shed visit.",
            },
        )


def _log_dropped_out_of_schedule_values(
    *, operation: str, field_ids: set[int], shed_visit_id, template_id, minor_equipment_id,
    section_id, schedule_variant, checksheet_id=None,
) -> None:
    """Records that values for checkpoints outside this visit's schedule were dropped.

    The drop itself is correct (see minor_inspection_service.ensure_values_within_scope), but it
    must never be invisible: this is the audit trail that says which checkpoints were discarded,
    for which visit and template. Ids and counts only - no field values, and nothing about the
    technician beyond the section already on the row.
    """
    if not field_ids:
        return
    logger.warning(
        "CHECKSHEET_VALUES_OUT_OF_SCHEDULE_DROPPED operation=%s visit=%s template=%s slot=%s "
        "section=%s variant=%s checksheet=%s dropped=%s field_ids=%s",
        operation, shed_visit_id, template_id, minor_equipment_id, section_id, schedule_variant,
        checksheet_id, len(field_ids), sorted(field_ids),
        extra={
            "action": "CHECKSHEET_VALUES_OUT_OF_SCHEDULE_DROPPED",
            "operation": operation,
            "shed_visit_id": shed_visit_id,
            "template_id": template_id,
            "minor_inspection_equipment_id": minor_equipment_id,
            "section_id": section_id,
            "schedule_variant": schedule_variant,
            "checksheet_id": checksheet_id,
            "dropped_field_ids": sorted(field_ids),
            "dropped_count": len(field_ids),
        },
    )


def _adopt_section_signoff_workflow(db: Session, shed_visit_id: int) -> None:
    """Decide ONCE, at the moment a visit's FIRST Minor Inspection checksheet is created, which
    workflow governs that visit.

    The decision itself lives in minor_inspection_signoff_service.assign_signoff_mode, which fails
    closed: a visit that already holds ANY Minor Inspection checksheet is recorded as
    PER_CHECKSHEET_DSC and can never become SECTION_SIGNOFF. That matters because the production
    audit found visits that are PARTLY individually signed (visit 25, IC, M2-HR: 17 required, 9
    already carrying their own DSC) - those must finish under the rules they started with.

    Called inside create_checksheet's transaction, so the marker and the first checksheet commit
    together or not at all.
    """
    from app.services import minor_inspection_signoff_service

    minor_inspection_signoff_service.assign_signoff_mode(db, shed_visit_id)


def create_checksheet(db: Session, checksheet: ChecksheetHeaderCreate, current_user: User):
    # PPIO centralized planning (2026-11-26): a planning-section account of ANY role - a PPIO
    # Technician now holds a web session - takes no part in checksheet work. Explicit here, ahead of
    # every role test below, so the refusal never depends on which of them happens to fire first.
    if not section_capability.can_perform_checksheet_work(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=section_capability.planning_denied_message("creating a checksheet"),
        )
    # BL-DCMS Major (IOH/TOH) checksheet-work P2 authorization audit: GET .../checksheet-work
    # (app/services/checksheet_work_service.py) derives section_id server-side from current_user
    # and never trusts a client-supplied value, but this create endpoint accepted
    # checksheet.section_id from the request body with no matching check at all - a Technician
    # who otherwise can only ever see their OWN section's work (Pattern A/B/C, or Minor's own
    # own-section Inspection scoping) could still hand-craft a request naming a DIFFERENT
    # section's section_id/equipment_id/template_id and have it accepted (the existing
    # _ensure_template_matches_selection/_ensure_equipment_technology_matches_locomotive checks
    # below only verify internal consistency of the payload, never that it belongs to the
    # CALLER). Narrow, additive fix: a Technician who has a section assigned may only create a
    # checksheet in that section - mirrors the ownership check update_checksheet/delete_checksheet
    # already apply (technician_mobile == current_user.mobile) for existing rows, extended to the
    # one field those never needed to check because it already existed on the row. Technicians
    # with no section assigned are unaffected (TechnicianNotSectionedError's domain - this
    # endpoint never had a NOT NULL requirement on section_id per se, and Admin/Supervisor
    # behaviour is untouched: this only ever fires for role == "Technician").
    if (
        current_user.role == "Technician"
        and current_user.section_id is not None
        and checksheet.section_id != current_user.section_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Technicians may only create checksheets for their own section.",
        )

    # PPIO Phase 2B: the visit's SHARED scope lock, before any scope check (including the remote ones
    # below) and held to commit - a schedule revision cannot commit in between.
    from app.services import visit_scope_lock
    visit_scope_lock.guard_visit_write(db, checksheet.shed_visit_id)
    visit_scope_lock.refuse_closed_visit_write(db, checksheet.shed_visit_id)

    # Production reset phase: enforced before every other check so an uncorrelated checksheet can
    # never be persisted, regardless of which other validation would have passed.
    active_visit = _ensure_active_shed_visit_ownership(db, checksheet)

    # Explicit existence checks for the 3 required foreign keys - without these, a bad ID (e.g. a
    # stale/typo'd value from a client) would sail through every check above (several of which
    # intentionally no-op when the referenced row is missing, for other reasons) and only fail at
    # db.flush() with a raw, unhandled ForeignKeyViolation -> 500.
    if not db.query(Locomotive.id).filter(Locomotive.id == checksheet.locomotive_id).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Locomotive not found")
    if not db.query(Section.id).filter(Section.id == checksheet.section_id).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Section not found")
    if not db.query(ChecksheetTemplate.id).filter(ChecksheetTemplate.id == checksheet.template_id).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Template not found")

    _ensure_equipment_technology_matches_locomotive(db, checksheet.equipment_id, checksheet.locomotive_id)
    _ensure_template_matches_selection(
        db, checksheet.template_id, checksheet.equipment_id, checksheet.maintenance_type,
        section_id=checksheet.section_id, locomotive_id=checksheet.locomotive_id,
    )
    out_of_schedule_field_ids: set[int] = set()
    scope_loco_model = _loco_model_for_checksheet(db, checksheet.locomotive_id)
    out_of_model_scope_field_ids = _ensure_values_belong_to_template(
        db, checksheet.template_id, [v.field_id for v in checksheet.values],
        loco_model=scope_loco_model, strict_scope=True,
    )
    # Removed from the request's own collection HERE, before anything else reads it, so the
    # required-field, N/A and schedule checks below and the persistence loop all agree.
    checksheet.values = _without_field_ids(checksheet.values, out_of_model_scope_field_ids)

    template = db.get(ChecksheetTemplate, checksheet.template_id)
    locomotive_technology = db.query(Locomotive.technology).filter(Locomotive.id == checksheet.locomotive_id).scalar()
    # Migration 053: model-scoped Minor slots (e.g. M9-HR's WAP-7-only HLC) match this locomotive's model.
    locomotive_model = db.query(Locomotive.loco_model).filter(Locomotive.id == checksheet.locomotive_id).scalar()
    minor_inspection_equipment = None
    # A MINOR visit's frozen work package is its scope (app/services/frozen_work_package.py): work
    # outside it is refused, and a pinned requirement stays creatable even if its template or
    # applicability was deactivated after Shed In. No package yet -> live configuration.
    package = (
        frozen_work_package.fetch(checksheet.shed_visit_id)
        if checksheet.schedule_family == "MINOR" and checksheet.shed_visit_id is not None
        else frozen_work_package.UNFROZEN
    )
    stage_evidence = visit_schedule_scope.is_stage_evidence(checksheet)
    if template.minor_inspection_equipment_id is not None:
        # One equipment = one instance per (visit, stage, equipment); also section/technology/
        # applicability checks. 409 CHECKSHEET_ALREADY_EXISTS for DRAFT, SUBMITTED, UNDER_REVIEW,
        # APPROVED and REJECTED alike - the existing row is resumed/corrected, never duplicated.
        minor_inspection_equipment = minor_inspection_service.validate_new_instance(
            db, checksheet, template, locomotive_technology, package=package, loco_model=locomotive_model
        )
        # Empty values for checkpoints outside this visit's schedule are dropped rather than
        # refused - an older client renders every checkpoint and seeds each with "" (see
        # ensure_values_within_scope). A value carrying real data is still refused there.
        out_of_schedule_field_ids = minor_inspection_service.ensure_values_within_scope(
            db, template.id, checksheet.schedule_variant, checksheet.values
        )
    elif stage_evidence and checksheet.workflow_stage_type == "TEST_AFTER":
        # Same applicability resolver the work list renders TB/TA from - see
        # checksheet_eligibility_service for why the rule lives in one place for both families.
        checksheet_eligibility_service.assert_minor_stage_template_is_applicable(db, checksheet, package=package)
        _ensure_test_after_unlocked(db, checksheet, locomotive_technology, active_visit, package=package,
                                    loco_model=locomotive_model)
        # Migration 091 / gate B3 + the 2026-11-24 rule: Test After may be filled AND submitted in parallel
        # with the Schedule Inspection. A submission is FINAL only against Operations Dashboard's current,
        # complete maintenance state; otherwise it is PROVISIONAL (see stamp_submission below).
        ta_state = test_after_recheck_service.maintenance_state_or_none(checksheet.shed_visit_id)
    elif stage_evidence and checksheet.workflow_stage_type == "TEST_BEFORE":
        checksheet_eligibility_service.assert_minor_stage_template_is_applicable(db, checksheet, package=package)
        _ensure_test_before_not_skipped(active_visit)
        # PPIO Phase 2C: a revised scope whose maintenance already began cannot take a "pre-maintenance" test.
        visit_scope_lock.refuse_test_before_after_maintenance_began(db, checksheet.shed_visit_id, package)

    # Shared visibility: one checksheet per requirement per shed visit, across ALL technicians. A
    # second technician working from a stale work list is refused here (409
    # CHECKSHEET_ALREADY_SUBMITTED) rather than writing a duplicate instance. Minor Inspection
    # equipment already has its own equivalent guard above, plus a DB unique index.
    checksheet_visibility_service.assert_requirement_actionable(db, checksheet)

    # If attempting to create and submit immediately, validate required business fields
    if checksheet.status == ChecksheetStatus.SUBMITTED:
        # ensure work_type present
        if not checksheet.work_type or (isinstance(checksheet.work_type, str) and not checksheet.work_type.strip()):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="work_type is required to submit a checksheet")
        # validate required template fields are provided
        create_loco_model = _loco_model_for_checksheet(db, checksheet.locomotive_id)
        missing = _validate_required_values_for_template(
            db, checksheet.template_id, [v.dict() for v in checksheet.values], checksheet.schedule_variant,
            loco_model=create_loco_model,
        )
        _validate_na_answers(db, checksheet.template_id, [v.dict() for v in checksheet.values],
                             create_loco_model)
        if missing:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Missing required field values: {', '.join(missing)}")

    created_instant = datetime.now(timezone.utc)
    header = ChecksheetHeader(
        locomotive_id=checksheet.locomotive_id,
        section_id=checksheet.section_id,
        equipment_id=checksheet.equipment_id,
        template_id=checksheet.template_id,
        technician_mobile=current_user.mobile,
        work_type=checksheet.work_type,
        traction_motor_number=checksheet.traction_motor_number,
        maintenance_type=checksheet.maintenance_type,
        # BL-DCMS Integration Phase 3: stored exactly as given - ChecksheetHeaderCreate's own
        # model_validator already guarantees these are either all None (legacy) or all populated
        # (integrated) by the time we get here; no remote validation against Operations
        # Dashboard, no applicability lookup, no workflow-stage enforcement this phase.
        shed_visit_id=checksheet.shed_visit_id,
        schedule_family=checksheet.schedule_family,
        schedule_variant=checksheet.schedule_variant,
        workflow_stage_type=checksheet.workflow_stage_type,
        minor_inspection_equipment_id=minor_inspection_equipment.id if minor_inspection_equipment else None,
        status=checksheet.status.value if checksheet.status else ChecksheetStatus.DRAFT.value,
        submitted_at=datetime.now(timezone.utc) if checksheet.status == ChecksheetStatus.SUBMITTED else None,
        submitted_by=current_user.id if checksheet.status == ChecksheetStatus.SUBMITTED else None,
        last_modified_at=datetime.now(timezone.utc),
        last_modified_by=current_user.id
    )

    if test_after_recheck_service.is_test_after(header):
        test_after_recheck_service.on_values_saved(
            header, ta_state, unverifiable=ta_state is None, had_values=False,
            has_readings=any((v.value or "").strip() for v in checksheet.values))
        ta_provisional = None
        if header.status == ChecksheetStatus.SUBMITTED.value:
            ta_provisional = test_after_recheck_service.stamp_submission(header, ta_state)

    if (minor_inspection_equipment is not None or checksheet.schedule_family == 'MAJOR') and checksheet.shed_visit_id is not None:
        _adopt_section_signoff_workflow(db, checksheet.shed_visit_id)

    db.add(header)
    db.flush()

    _log_dropped_out_of_model_scope_values(
        operation="create", field_ids=out_of_model_scope_field_ids, template_id=checksheet.template_id,
        loco_model=scope_loco_model, shed_visit_id=checksheet.shed_visit_id, checksheet_id=header.id,
    )
    _log_dropped_out_of_schedule_values(
        operation="create", field_ids=out_of_schedule_field_ids,
        shed_visit_id=checksheet.shed_visit_id, template_id=checksheet.template_id,
        minor_equipment_id=minor_inspection_equipment.id if minor_inspection_equipment else None,
        section_id=checksheet.section_id, schedule_variant=checksheet.schedule_variant,
        checksheet_id=header.id,
    )
    for value in checksheet.values:
        if value.field_id in out_of_schedule_field_ids:
            continue  # a checkpoint this visit's schedule does not include
        field = ChecksheetValue(
            checksheet_id=header.id,
            field_id=value.field_id,
            field_value=value.value
        )
        db.add(field)
    if test_after_recheck_service.is_test_after(header) and ta_provisional is not None:
        db.flush()
        test_after_recheck_service.log_provisional_submission(db, header, current_user, ta_provisional)

    try:
        db.commit()
    except IntegrityError:
        # uq_checksheet_minor_inspection_instance: a concurrent request created the same
        # (visit, stage, equipment) instance first. Report it exactly like the pre-check does.
        db.rollback()
        if minor_inspection_equipment is not None:
            existing = minor_inspection_service.find_instance(db, checksheet.shed_visit_id, minor_inspection_equipment.id)
            if existing is not None:
                raise minor_inspection_service.already_exists_error(existing)
        raise
    db.refresh(header)

    # BL-DCMS Integration Phase 5B.4B (extended): a checksheet can also be created already-
    # SUBMITTED (see the "attempting to create and submit immediately" branch above) - that is a
    # DRAFT->SUBMITTED transition just like change_checksheet_status's, so it must notify
    # Operations Dashboard the same way. No-op for the (far more common) DRAFT-created path, and
    # for legacy shed_visit_id-NULL rows either way.
    # Operations Dashboard migration 012: the first real start of a MINOR Test Before / Test After is
    # the creation of the visit's first checksheet for that stage. Sent BEFORE any reconciliation
    # callback so a created-and-submitted checksheet still records its start. Best-effort, after
    # commit; Dashboard keeps the first recorded start, so repeats are harmless.
    if (
        header.shed_visit_id is not None
        and header.schedule_family == "MINOR"
        and header.workflow_stage_type in ("TEST_BEFORE", "TEST_AFTER")
    ):
        record_stage_started(header.shed_visit_id, header.workflow_stage_type, created_instant, header.id)

    if header.status == ChecksheetStatus.SUBMITTED.value:
        _notify_dashboard_of_lifecycle_change(header)

    return _serialize_detail(
        db.query(ChecksheetHeader)
        .options(joinedload(ChecksheetHeader.template), joinedload(ChecksheetHeader.values).joinedload(ChecksheetValue.field))
        .filter(ChecksheetHeader.id == header.id)
        .first(),
        db,
    )


def update_checksheet(db: Session, checksheet_id: int, payload: ChecksheetHeaderUpdate, current_user: User,
                      _maintenance_state: dict | None = None):
    # PPIO centralized planning (2026-11-26): a planning-section account of ANY role - a PPIO
    # Technician now holds a web session - takes no part in checksheet work. Explicit here, ahead of
    # every role test below, so the refusal never depends on which of them happens to fire first.
    if not section_capability.can_perform_checksheet_work(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=section_capability.planning_denied_message("editing a checksheet"),
        )
    header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    if not header:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found")
    # PPIO Phase 2B: shared scope lock BEFORE any row lock; a superseded form is history (read-only).
    from app.services import visit_scope_lock
    visit_scope_lock.guard_checksheet_write(db, header)
    visit_scope_lock.refuse_closed_visit_write(db, header.shed_visit_id if header is not None else None)
    if test_after_recheck_service.is_test_after(header):
        # Serialise edits of a Test After checksheet with its recheck and its submission.
        header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).with_for_update().first()

    # A REJECTED checksheet must remain editable so the technician can correct it before
    # resubmitting (REJECTED -> SUBMITTED, see VALID_STATUS_TRANSITIONS and the submit branch of
    # change_checksheet_status). Any other non-draft status is still immutable here.
    if header.status not in (ChecksheetStatus.DRAFT.value, ChecksheetStatus.REJECTED.value):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only draft or rejected checksheets can be updated")

    if current_user.role == "Technician" and header.technician_mobile != current_user.mobile:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Same cross-section fix as create_checksheet, extended to update: owning your own draft
    # (checked above by mobile) does not license re-pointing it at another section via
    # payload.section_id.
    if (
        current_user.role == "Technician"
        and current_user.section_id is not None
        and payload.section_id is not None
        and payload.section_id != current_user.section_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Technicians may only update checksheets to their own section.",
        )

    scoped_section_id = supervisor_section_id(current_user)
    if scoped_section_id is not None and header.section_id != scoped_section_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    final_locomotive_id = payload.locomotive_id if payload.locomotive_id is not None else header.locomotive_id
    final_equipment_id = payload.equipment_id if payload.equipment_id is not None else header.equipment_id
    final_section_id = payload.section_id if payload.section_id is not None else header.section_id
    final_template_id = payload.template_id if payload.template_id is not None else header.template_id
    final_maintenance_type = payload.maintenance_type if payload.maintenance_type is not None else header.maintenance_type
    _ensure_equipment_technology_matches_locomotive(db, final_equipment_id, final_locomotive_id)
    _ensure_template_matches_selection(
        db, final_template_id, final_equipment_id, final_maintenance_type,
        section_id=final_section_id, locomotive_id=final_locomotive_id,
    )

    if payload.locomotive_id is not None:
        header.locomotive_id = payload.locomotive_id
    if payload.section_id is not None:
        header.section_id = payload.section_id
    if payload.equipment_id is not None:
        header.equipment_id = payload.equipment_id
    if payload.template_id is not None:
        header.template_id = payload.template_id
    if payload.technician_mobile is not None:
        header.technician_mobile = payload.technician_mobile
    if payload.work_type is not None:
        header.work_type = payload.work_type
    if payload.traction_motor_number is not None:
        header.traction_motor_number = payload.traction_motor_number
    if payload.maintenance_type is not None:
        header.maintenance_type = payload.maintenance_type

    out_of_schedule_field_ids: set[int] = set()
    if header.minor_inspection_equipment_id is not None:
        # A Minor Inspection instance's identity (template/equipment/section/locomotive) is fixed
        # at creation - it is corrected in place, never re-pointed at other equipment.
        if (
            (payload.template_id is not None and payload.template_id != header.template_id)
            or (payload.section_id is not None and payload.section_id != header.section_id)
            or (payload.locomotive_id is not None and payload.locomotive_id != header.locomotive_id)
            or payload.equipment_id is not None
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A Minor Inspection equipment checksheet cannot be moved to another template, section, locomotive or equipment.",
            )
        if payload.values is not None:
            out_of_schedule_field_ids = minor_inspection_service.ensure_values_within_scope(
                db, header.template_id, header.schedule_variant, payload.values
            )

    if payload.values is not None:
        update_loco_model = _loco_model_for_checksheet(db, header.locomotive_id)
        out_of_model_scope_field_ids = _ensure_values_belong_to_template(
            db, header.template_id, [v.field_id for v in payload.values],
            loco_model=update_loco_model, strict_scope=True,
        )
        payload.values = _without_field_ids(payload.values, out_of_model_scope_field_ids)
        _log_dropped_out_of_model_scope_values(
            operation="update", field_ids=out_of_model_scope_field_ids, template_id=header.template_id,
            loco_model=update_loco_model, shed_visit_id=header.shed_visit_id, checksheet_id=header.id,
        )
        _log_dropped_out_of_schedule_values(
            operation="update", field_ids=out_of_schedule_field_ids,
            shed_visit_id=header.shed_visit_id, template_id=header.template_id,
            minor_equipment_id=header.minor_inspection_equipment_id, section_id=header.section_id,
            schedule_variant=header.schedule_variant, checksheet_id=header.id,
        )
        if test_after_recheck_service.is_test_after(header):
            # Gate B3: stamp the readings with the maintenance state they are taken under. A save while
            # maintenance is incomplete (or unverifiable) makes them provisional; a save once it is
            # complete makes them final for exactly that state. The recheck passes the state it already
            # verified, so its stamp and this one are the same digest within one transaction.
            _state = _maintenance_state if _maintenance_state is not None else \
                test_after_recheck_service.maintenance_state_or_none(header.shed_visit_id)
            _old = test_after_recheck_service.current_values(db, header.id)
            if _old and not test_after_recheck_service.values_are_final(header, _state):
                _new = {v.field_id: v.value for v in payload.values if v.field_id not in out_of_schedule_field_ids}
                if _old != _new and _maintenance_state is None:
                    # Readings that were never final are about to be overwritten: keep them.
                    test_after_recheck_service.log_provisional_values_replaced(db, header, current_user, _old, _new)
            test_after_recheck_service.on_values_saved(
                header, _state, unverifiable=_state is None,
                had_values=any(v not in (None, "") for v in _old.values()),
                has_readings=any((v.value or "").strip() for v in payload.values
                                 if v.field_id not in out_of_schedule_field_ids))
        db.query(ChecksheetValue).filter(ChecksheetValue.checksheet_id == header.id).delete()
        for value in payload.values:
            if value.field_id in out_of_schedule_field_ids:
                continue  # a checkpoint this visit's schedule does not include
            field = ChecksheetValue(
                checksheet_id=header.id,
                field_id=value.field_id,
                field_value=value.value
            )
            db.add(field)

    header.last_modified_at = datetime.now(timezone.utc)
    header.last_modified_by = current_user.id

    db.commit()
    db.refresh(header)

    return _serialize_detail(
        db.query(ChecksheetHeader)
        .options(joinedload(ChecksheetHeader.template), joinedload(ChecksheetHeader.values).joinedload(ChecksheetValue.field))
        .filter(ChecksheetHeader.id == header.id)
        .first(),
        db,
    )


def delete_checksheet(db: Session, checksheet_id: int, current_user: User):
    # PPIO Phase 2B: guarded below once the header is loaded (superseded history is never deleted).
    # PPIO centralized planning (2026-11-26): a planning-section account of ANY role - a PPIO
    # Technician now holds a web session - takes no part in checksheet work. Explicit here, ahead of
    # every role test below, so the refusal never depends on which of them happens to fire first.
    if not section_capability.can_perform_checksheet_work(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=section_capability.planning_denied_message("deleting a checksheet"),
        )
    header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    if not header:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found")
    from app.services import visit_scope_lock
    visit_scope_lock.guard_checksheet_write(db, header)
    visit_scope_lock.refuse_closed_visit_write(db, header.shed_visit_id if header is not None else None)

    # Admins may also delete "pending" checksheets (submitted or under review, i.e. not yet
    # finalized) - everyone else keeps the original draft-only restriction. Approved/rejected
    # checksheets are never deletable by anyone, regardless of role.
    if current_user.role == "Admin":
        deletable_statuses = [
            ChecksheetStatus.DRAFT.value,
            ChecksheetStatus.SUBMITTED.value,
            ChecksheetStatus.UNDER_REVIEW.value
        ]
        error_detail = "Only draft, submitted, or under-review checksheets can be deleted"
    else:
        deletable_statuses = [ChecksheetStatus.DRAFT.value]
        error_detail = "Only drafts can be deleted"

    if header.status not in deletable_statuses:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error_detail)

    if current_user.role == "Technician" and header.technician_mobile != current_user.mobile:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    scoped_section_id = supervisor_section_id(current_user)
    if scoped_section_id is not None and header.section_id != scoped_section_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    db.delete(header)
    db.commit()
    return {"message": "Checksheet deleted successfully"}


def change_checksheet_status(db: Session, checksheet_id: int, payload: ChecksheetStatusUpdate, current_user: User):
    # BEFORE anything else, including the header lookup: this depends only on WHO is asking.
    # A PLANNING section takes no part in the checksheet lifecycle - PPIO users are Supervisors,
    # so the "Supervisor or Admin" tests further down would otherwise admit them to approve,
    # reject and resubmit. Placed ahead of the section-scoping check below so the refusal states
    # the real reason, and so the rule is still enforced for a checksheet that somehow carried a
    # planning section's own id (which scoping would wave through).
    if not section_capability.can_perform_checksheet_work(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=section_capability.planning_denied_message("changing a checksheet's status"),
        )

    header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    if not header:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found")

    scoped_section_id = supervisor_section_id(current_user)
    if scoped_section_id is not None and header.section_id != scoped_section_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # PPIO Phase 2B: every status change - submit, review, approve, reject - holds the visit's shared
    # scope lock to commit, and never acts on a form a schedule revision superseded.
    from app.services import visit_scope_lock
    visit_scope_lock.guard_checksheet_write(db, header)
    # Shed-Out (CLOSED) visit: read-only, EXCEPT a Supervisor's review of a checksheet submitted before Shed Out
    # (SHIFT workflow correction, 2026-12-10). SUBMITTED -> UNDER_REVIEW -> APPROVED only - and approval still goes
    # through every rule below (section scope above, signed-section lock, completeness, and the Digital Signature
    # requirement, whose own endpoint performs the signing). Submission, rejection, resubmission and every edit stay
    # refused: nothing is reopened, nothing new is recorded against the visit, and the record's identity, readings,
    # template and Shed IN/OUT times are untouched. The approver and approval time are the real ones (now).
    if not (current_user.role in ("Supervisor", "Admin")
            and visit_scope_lock.closed_visit_review_allowed(header.status, payload.status)):
        visit_scope_lock.refuse_closed_visit_write(db, header.shed_visit_id if header is not None else None)

    section_signoff_minor = is_section_signoff_minor(db, header)

    # A signed section is a cryptographic commitment to its constituent checksheets exactly as
    # they stood. Refuse any further status change to one of them - approval, rejection and
    # resubmission alike - rather than silently invalidating the signature. Checked before the
    # transition table so the caller gets the real reason (409 already signed), not a generic
    # "invalid transition".
    if section_signoff_minor:
        from app.services import minor_inspection_signoff_service

        minor_inspection_signoff_service.ensure_checksheet_not_signed_off(db, header.id)

    current_status = ChecksheetStatus(header.status)
    next_status = payload.status

    if next_status == current_status:
        return _serialize_detail(
            db.query(ChecksheetHeader)
            .options(joinedload(ChecksheetHeader.template), joinedload(ChecksheetHeader.values).joinedload(ChecksheetValue.field))
            .filter(ChecksheetHeader.id == header.id)
            .first(),
            db,
        )

    transitions = (
        MINOR_SIGNOFF_STATUS_TRANSITIONS if section_signoff_minor else VALID_STATUS_TRANSITIONS
    )
    if next_status not in transitions[current_status]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid status transition from {current_status} to {next_status}")

    if next_status == ChecksheetStatus.SUBMITTED:
        if current_user.role not in ["Technician", "Admin"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only technicians or admins can submit drafts")
        # BL-DCMS Major (IOH/TOH) checksheet-work P2 authorization audit: unlike
        # update_checksheet/delete_checksheet (which both already check
        # header.technician_mobile == current_user.mobile for a Technician), this branch checked
        # only the ROLE, never OWNERSHIP - any Technician who knew/guessed another technician's
        # (any section's) checksheet_id could submit it. Same narrow ownership check as those two
        # functions, applied here for the same reason.
        if current_user.role == "Technician" and header.technician_mobile != current_user.mobile:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
        if current_status not in (ChecksheetStatus.DRAFT, ChecksheetStatus.REJECTED):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only draft or rejected checksheets can be submitted")
        # PPIO centralized planning: the submission must still fall inside the visit's planned scope
        # (planned, same schedule, an active requirement of its frozen package). Read-only; fails
        # closed; the draft is never touched by a refusal. See app/services/visit_schedule_scope.py.
        visit_schedule_scope.ensure_submission_in_scope(db, header)
        # Validate business rules before submission
        if not header.work_type or (isinstance(header.work_type, str) and not header.work_type.strip()):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="work_type is required to submit a checksheet")
        # validate required template fields
        provided_values = [ { 'field_id': v.field_id, 'value': v.field_value } for v in header.values ]
        submit_loco_model = _loco_model_for_checksheet(db, header.locomotive_id)
        missing = _validate_required_values_for_template(
            db, header.template_id, provided_values, header.schedule_variant,
            loco_model=submit_loco_model,
        )
        _validate_na_answers(db, header.template_id, provided_values, submit_loco_model)
        if missing:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Missing required field values: {', '.join(missing)}")

        if test_after_recheck_service.is_test_after(header):
            # Migration 091 / gate B3 + the 2026-11-24 rule: the one Test After submission gate (also
            # REJECTED -> SUBMITTED), under the row lock shared with edits, the recheck and revalidation.
            # FINAL when Operations Dashboard's current state is complete and equals the state the readings
            # were taken / rechecked under (stamped with that digest); otherwise PROVISIONAL (stamped with a
            # sentinel no digest equals, so Dashboard never counts it towards Test After completion, Ready or
            # Shed Out, and signing refuses it) until a SHIFT Supervisor revalidates it after maintenance.
            header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == header.id).with_for_update().first()
            ta_provisional = test_after_recheck_service.stamp_submission(
                header, test_after_recheck_service.maintenance_state_or_none(header.shed_visit_id))
            if ta_provisional is not None:
                test_after_recheck_service.log_provisional_submission(db, header, current_user, ta_provisional)

        header.status = ChecksheetStatus.SUBMITTED.value
        header.submitted_at = datetime.now(timezone.utc)
        header.submitted_by = current_user.id

    elif next_status == ChecksheetStatus.UNDER_REVIEW:
        if current_user.role not in ["Supervisor", "Admin"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only supervisors or admins can move checksheets to under review")
        header.status = ChecksheetStatus.UNDER_REVIEW.value

    elif next_status == ChecksheetStatus.APPROVED:
        from app.services.tbta_signing_service import is_tbta
        tb_approval_only = is_tbta(header) and header.workflow_stage_type == 'TEST_BEFORE'
        if not section_signoff_minor and not tb_approval_only:
            # Module 39: approval requires a Digital Signature - this generic status endpoint does
            # not perform it. The Dashboard's "Approve & Sign" action calls the signature-v2
            # prepare/complete endpoints instead (see digital_signature_v2_service), which perform
            # the same completeness checks plus the signing workflow before setting this exact
            # status. Unchanged for TA and standalone performas, and for every Minor
            # checksheet on a visit that predates the section sign-off cutover.
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Approval requires a Digital Signature. Use POST /checksheet/{id}/approve-and-sign.",
            )

        # Minor Inspection section sign-off (migrations/076): approving ONE equipment checksheet
        # is a review decision and carries NO signature. It is deliberately not accompanied by a
        # digital_signatures row - nothing here fabricates a signature for an individual
        # checksheet. The single real DSC happens later, over the whole section's combined
        # document (see minor_inspection_signoff_service.complete_section_signature).
        if current_user.role not in ["Supervisor", "Admin"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only supervisors or admins can approve checksheets")

        # Same completeness bar the signing path applies - an incomplete checksheet must not be
        # able to enter a section sign-off through the cheaper route.
        approval_values = [{"field_id": v.field_id, "value": v.field_value} for v in header.values]
        approval_missing = _validate_required_values_for_template(
            db, header.template_id, approval_values, header.schedule_variant,
            loco_model=_loco_model_for_checksheet(db, header.locomotive_id),
            exempt_field_ids=legacy_scope_exempt_field_ids(db, header),
        )
        if approval_missing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Checksheet is incomplete - missing required field values: {', '.join(approval_missing)}",
            )

        header.status = ChecksheetStatus.APPROVED.value
        header.approved_at = datetime.now(timezone.utc)
        header.approved_by = current_user.id
        header.rejection_reason = None

    elif next_status == ChecksheetStatus.REJECTED:
        if current_user.role not in ["Supervisor", "Admin"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only supervisors or admins can reject checksheets")
        if not payload.rejection_reason or not payload.rejection_reason.strip():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Rejection reason is required")
        header.status = ChecksheetStatus.REJECTED.value
        header.rejected_at = datetime.now(timezone.utc)
        header.rejected_by = current_user.id
        header.rejection_reason = payload.rejection_reason.strip()
        if header.technician:
            create_notification(
                db,
                user_id=header.technician.id,
                title="Checksheet Rejected",
                message=f"Your checksheet #{header.id} ({header.work_type or 'checksheet'}) was rejected by {current_user.name}: {header.rejection_reason}",
                notification_type="CHECKSHEET_REJECTED",
                checksheet_id=header.id,
            )

    header.last_modified_at = datetime.now(timezone.utc)
    header.last_modified_by = current_user.id

    db.commit()
    db.refresh(header)

    # BL-DCMS Integration Phase 5B.4B (extended): every status-changing transition reachable from
    # this function (SUBMITTED, UNDER_REVIEW, REJECTED - APPROVED is refused above and instead
    # goes through digital_signature_v2_service.complete_signature, which fires this same
    # notification itself after its own commit) can change whether this checksheet's shed visit is
    # operationally "satisfied" on the Dashboard side, so all of them notify here, after the
    # transition is durably committed. See _notify_dashboard_of_lifecycle_change's own docstring
    # for why firing on every transition (including UNDER_REVIEW, which alone never flips
    # satisfied/unsatisfied) is intentional and harmless rather than over-triggering.
    _notify_dashboard_of_lifecycle_change(header)

    return _serialize_detail(
        db.query(ChecksheetHeader)
        .options(joinedload(ChecksheetHeader.template), joinedload(ChecksheetHeader.values).joinedload(ChecksheetValue.field))
        .filter(ChecksheetHeader.id == header.id)
        .first(),
        db,
    )
