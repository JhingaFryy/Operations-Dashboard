"""Read-only service functions backing the Operations Dashboard integration API
(app/api/integration.py) - BL-DCMS Integration Phase 3.

Both functions filter on ChecksheetHeader.shed_visit_id == <value>. SQL's own NULL semantics
(NULL = <anything> is never true, never false - it's unknown) already exclude every legacy
checksheet (shed_visit_id IS NULL) from these queries with no extra WHERE clause needed - there
is no separate "is this an integrated row" flag to remember to check.
"""

from app.models.checksheet_header import ChecksheetHeader
from app.schemas.checksheet_header import ChecksheetStatus, VALID_WORKFLOW_STAGE_TYPES
from app.schemas.integration import (
    IntegrationChecksheetItem,
    IntegrationLocomotiveBrief,
    IntegrationVisitChecksheetCount,
    IntegrationSignatureInfo,
    IntegrationStageSummary,
    IntegrationVisitSummaryResponse,
)
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models.locomotive import Locomotive
from app.services import signed_document_service


def _to_signature_info(header: ChecksheetHeader) -> IntegrationSignatureInfo | None:
    signature = getattr(header, "digital_signature", None)
    if signature is None:
        return None
    return IntegrationSignatureInfo(
        signed=True,
        signing_timestamp=signature.signing_timestamp,
        verification_status=signature.verification_status,
    )


def _to_item(header: ChecksheetHeader) -> IntegrationChecksheetItem:
    return IntegrationChecksheetItem(
        checksheet_id=header.id,
        template_id=header.template_id,
        template_name=header.template.template_name if header.template else None,
        section_id=header.section_id,
        section_name=header.section.name if header.section else None,
        equipment_id=header.equipment_id,
        equipment_name=header.equipment.equipment_name if header.equipment else None,
        locomotive_id=header.locomotive_id,
        locomotive_number=header.locomotive.loco_number if header.locomotive else None,
        schedule_family=header.schedule_family,
        schedule_variant=header.schedule_variant,
        workflow_stage_type=header.workflow_stage_type,
        maintenance_type=header.maintenance_type,
        minor_inspection_equipment_id=header.minor_inspection_equipment_id,
        minor_inspection_equipment_code=(
            header.minor_inspection_equipment.source_code if header.minor_inspection_equipment else None
        ),
        minor_inspection_equipment_name=(
            header.minor_inspection_equipment.name if header.minor_inspection_equipment else None
        ),
        minor_inspection_equipment_label=(
            header.minor_inspection_equipment.display_label if header.minor_inspection_equipment else None
        ),
        minor_inspection_performa_variant=header.template.minor_inspection_performa_variant if header.template else None,
        status=header.status,
        superseded_at=header.superseded_at,
        created_at=header.created_at,
        submitted_at=header.submitted_at,
        approved_at=header.approved_at,
        rejected_at=header.rejected_at,
        is_final=header.status == ChecksheetStatus.APPROVED.value,
        digital_signature=_to_signature_info(header),
        created_by_name=_name(getattr(header, "technician", None)),
        submitted_by_name=_name(header.submitted_by_user),
        approved_by_name=_name(header.approved_by_user),
        rejected_by_name=_name(header.rejected_by_user),
        rejection_reason=header.rejection_reason,
        signed_by_name=(
            header.digital_signature.supervisor_name
            if getattr(header, "digital_signature", None) is not None
            else None
        ),
        signed_document_available=signed_document_service.has_signed_document(header),
        # Migration 091 / gate B3: the maintenance-state digest a Test After was submitted under (None for
        # every other stage and for Test After submitted before 091). Operations Dashboard compares it with
        # the current digest and treats a mismatch as "evidence invalidated".
        ta_evidence_basis=getattr(header, "ta_evidence_basis", None) if header.workflow_stage_type == "TEST_AFTER" else None,
    )


def _name(user) -> str | None:
    return user.name if user is not None else None


def _base_visit_query(db: Session, shed_visit_id: int):
    return (
        db.query(ChecksheetHeader)
        .filter(ChecksheetHeader.shed_visit_id == shed_visit_id)
        .options(
            joinedload(ChecksheetHeader.template),
            joinedload(ChecksheetHeader.section),
            joinedload(ChecksheetHeader.equipment),
            joinedload(ChecksheetHeader.locomotive),
            # Must stay a LEFT OUTER JOIN (joinedload's default) - most integrated checksheets
            # will have no digital_signatures row (not yet APPROVED), and an inner join here
            # would silently drop every one of them. Same caution as
            # checksheet_service.get_checksheet_list's identical comment.
            joinedload(ChecksheetHeader.digital_signature),
            # Actor names for visit history - loaded with the rows, never one query per row.
            joinedload(ChecksheetHeader.technician),
            joinedload(ChecksheetHeader.submitted_by_user),
            joinedload(ChecksheetHeader.approved_by_user),
            joinedload(ChecksheetHeader.rejected_by_user),
            joinedload(ChecksheetHeader.minor_inspection_equipment),
        )
    )


def get_checksheets_for_visit(
    db: Session, shed_visit_id: int, workflow_stage_type: str | None = None, include_superseded: bool = False
) -> list[IntegrationChecksheetItem]:
    query = _base_visit_query(db, shed_visit_id)
    if not include_superseded:
        query = query.filter(ChecksheetHeader.superseded_at.is_(None))
    if workflow_stage_type is not None:
        query = query.filter(ChecksheetHeader.workflow_stage_type == workflow_stage_type)

    headers = query.order_by(ChecksheetHeader.created_at).all()
    return [_to_item(h) for h in headers]


def get_visit_summary(db: Session, shed_visit_id: int) -> IntegrationVisitSummaryResponse:
    headers = _base_visit_query(db, shed_visit_id).filter(ChecksheetHeader.superseded_at.is_(None)).all()

    by_stage: dict[str, list[ChecksheetHeader]] = {}
    for header in headers:
        by_stage.setdefault(header.workflow_stage_type, []).append(header)

    stages = []
    # Canonical order, not insertion/alphabetical order - stable, predictable output for a
    # consumer that wants to render TEST_BEFORE -> SCHEDULE_INSPECTION -> TEST_AFTER left to
    # right. Only stages with at least one checksheet actually appear - a visit with none at all
    # (or a stage with none) legitimately has nothing to summarize yet; this is a summary of
    # existing rows, not a materialized required-checksheet plan (see the module docstring above
    # and the Phase 3 report).
    for stage_type in VALID_WORKFLOW_STAGE_TYPES:
        stage_headers = by_stage.get(stage_type)
        if not stage_headers:
            continue
        total = len(stage_headers)
        approved = sum(1 for h in stage_headers if h.status == ChecksheetStatus.APPROVED.value)
        stages.append(
            IntegrationStageSummary(
                workflow_stage_type=stage_type,
                total_checksheets=total,
                approved_checksheets=approved,
                pending_checksheets=total - approved,
            )
        )

    return IntegrationVisitSummaryResponse(shed_visit_id=shed_visit_id, stages=stages)


def get_visit_checksheet_for_document(db: Session, shed_visit_id: int, checksheet_id: int) -> ChecksheetHeader:
    """The checksheet, only if it belongs to the named shed visit - so a caller authorized for
    one visit can never fetch another visit's document by guessing an id."""
    header = (
        db.query(ChecksheetHeader)
        .options(joinedload(ChecksheetHeader.digital_signature))
        .filter(ChecksheetHeader.id == checksheet_id, ChecksheetHeader.shed_visit_id == shed_visit_id)
        .first()
    )
    if header is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found for this shed visit")
    return header


def count_checksheets_for_visits(
    db: Session, shed_visit_ids: list[int], section_id: int | None = None
) -> list[IntegrationVisitChecksheetCount]:
    """One GROUP BY for a whole page of visits - never a call per visit. `section_id` scopes the
    count to one section, so a Supervisor's history rows never reveal other sections' work."""
    if not shed_visit_ids:
        return []
    query = db.query(ChecksheetHeader.shed_visit_id, func.count(ChecksheetHeader.id)).filter(
        ChecksheetHeader.shed_visit_id.in_(shed_visit_ids)
    )
    if section_id is not None:
        query = query.filter(ChecksheetHeader.section_id == section_id)
    rows = query.group_by(ChecksheetHeader.shed_visit_id).all()
    counts = {visit_id: count for visit_id, count in rows}
    return [IntegrationVisitChecksheetCount(shed_visit_id=v, checksheets=counts.get(v, 0)) for v in shed_visit_ids]


def list_locomotive_briefs(
    db: Session, loco_numbers: list[str] | None, loco_model: str | None
) -> list[IntegrationLocomotiveBrief]:
    """Master identity for a set of locomotives, or every locomotive of one model.

    The model filter normalizes case, spaces and hyphens ("WAP7" matches "WAP-7"), the same
    normalization BL-DCMS already applies to loco models elsewhere."""
    query = db.query(Locomotive.loco_number, Locomotive.loco_model, Locomotive.technology)
    if loco_numbers:
        query = query.filter(Locomotive.loco_number.in_(loco_numbers))
    if loco_model:
        wanted = _normalize_model(loco_model)
        normalized = func.upper(func.replace(func.replace(Locomotive.loco_model, "-", ""), " ", ""))
        query = query.filter(normalized == wanted)
    return [
        IntegrationLocomotiveBrief(loco_number=n, loco_model=m, technology=t)
        for n, m, t in query.order_by(Locomotive.loco_number).all()
    ]


def list_locomotive_models(db: Session) -> list[str]:
    return [
        m for (m,) in db.query(Locomotive.loco_model).filter(Locomotive.loco_model.isnot(None))
        .distinct().order_by(Locomotive.loco_model).all()
    ]


def _normalize_model(value: str) -> str:
    return value.replace("-", "").replace(" ", "").upper()
