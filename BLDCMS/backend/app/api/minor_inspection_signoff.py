"""Minor Inspection section review and sign-off routes.

AUTHORIZATION IS ENFORCED HERE AND IN THE SERVICE LAYER, never in the Dashboard. Every route
derives the caller's section from their authenticated User row (see
minor_inspection_signoff_service.authorize_section) and ignores any section the browser names
beyond using it to say which section is being acted on - a Supervisor naming another section's id
is refused, not silently re-scoped.

Approve and Reject deliberately reuse the existing PATCH /checksheet/{id}/status endpoint rather
than adding parallel ones: that endpoint already owns the status state machine, the section check,
the rejection-reason requirement and the technician notification, and duplicating it here would
mean two places that could disagree about what an approval is.
"""

import base64

from fastapi import Query, APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_by_employee
from app.database.database import get_db
from app.models.minor_inspection_signoff import MinorInspectionSectionSignoff
from app.domain.checksheet_tabs import require_tab, planning_reader
from app.domain import section_capability
from app.models.user import User
from app.schemas.minor_inspection_signoff import (
    CompleteSectionSignatureRequest,
    MinorReviewResponse,
    MinorSectionSignoffResponse,
    PrepareSectionSignatureRequest,
    PrepareSectionSignatureResponse,
)
from app.security.dependencies import get_current_user
from app.services import (
    minor_inspection_review_service,
    minor_inspection_signoff_service,
    minor_section_signature_service,
)

router = APIRouter(prefix="/minor-inspection", tags=["Minor Inspection Sign-off"])


def _require_reviewer(current_user: User) -> None:
    """Technicians never review. They fill checksheets and resubmit rejected ones; approval,
    rejection and signing are all Supervisor/Admin actions.

    A PLANNING section is refused too. PPIO users are Supervisors, so the role test alone would
    admit them to the whole Minor Inspection surface - review, section signature prepare and
    complete, and the signed document. One check here covers all four routes, because every one
    of them calls this function first.
    """
    if current_user.role not in ("Supervisor", "Admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only supervisors or admins can review Minor Inspection checksheets.",
        )
    if not section_capability.can_perform_checksheet_work(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=section_capability.planning_denied_message("Minor Inspection review"),
        )


@router.get("/review", response_model=MinorReviewResponse)
def get_minor_inspection_review(
    schedule_family: str = 'MINOR',
    history: bool = False,
    loco_number: str | None = Query(default=None, max_length=20),
    shed_visit_id: int | None = Query(default=None, gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=25),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Every active Minor visit, with the sections and checksheets this user may see.

    Server-filtered: a Supervisor's response contains only their own section.
    """
    require_tab(current_user, schedule_family.lower())
    if schedule_family not in ('MINOR', 'MAJOR'):
        raise HTTPException(status_code=422, detail='Schedule family must be MINOR or MAJOR')
    if history:
        return minor_inspection_review_service.build_history_review(
            db, current_user, schedule_family, loco_number=loco_number, shed_visit_id=shed_visit_id,
            page=page, page_size=page_size)
    return minor_inspection_review_service.build_review(db, current_user, schedule_family)


@router.post(
    "/visits/{shed_visit_id}/sections/{section_id}/signature/prepare",
    response_model=PrepareSectionSignatureResponse,
    dependencies=[Depends(rate_limit_by_employee(20, 300, "RATE_LIMIT_DIGITAL_SIGNATURE"))],
)
def prepare_section_signature(
    shed_visit_id: int,
    section_id: int,
    payload: PrepareSectionSignatureRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Render the combined section document and return the digest emBridge must sign."""
    _require_reviewer(current_user)
    prepared_pdf_bytes, document_digest, region, checksheet_ids = (
        minor_section_signature_service.prepare_section_document(
            db, shed_visit_id, section_id, payload, current_user,
        )
    )
    return PrepareSectionSignatureResponse(
        prepared_pdf_base64=base64.b64encode(prepared_pdf_bytes).decode("ascii"),
        document_digest_base64=base64.b64encode(document_digest).decode("ascii"),
        reserved_region_start=region.reserved_region_start,
        reserved_region_end=region.reserved_region_end,
        checksheet_ids=checksheet_ids,
    )


@router.post(
    "/visits/{shed_visit_id}/sections/{section_id}/signature/complete",
    response_model=MinorSectionSignoffResponse,
    dependencies=[Depends(rate_limit_by_employee(20, 300, "RATE_LIMIT_DIGITAL_SIGNATURE"))],
)
def complete_section_signature(
    shed_visit_id: int,
    section_id: int,
    payload: CompleteSectionSignatureRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Verify the signature, pin the exact checksheets, and store the signed combined PDF."""
    _require_reviewer(current_user)
    ip_address = request.client.host if request.client else None
    signoff = minor_section_signature_service.complete_section_signature(
        db, shed_visit_id, section_id, payload, current_user, ip_address,
    )
    return _to_response(db, signoff)


@router.get(
    "/visits/{shed_visit_id}/sections/{section_id}/signed-document",
)
def download_signed_section_document(
    shed_visit_id: int,
    section_id: int,
    signoff_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The signed combined PDF, released only to someone authorized for that section.

    PPIO Phase 2D: `signoff_id` selects a HISTORICAL (superseded) sign-off of the same visit and section -
    its original signed bytes, never re-rendered. Without it, the current sign-off.

    Resolved through the same confinement the per-checksheet signed document uses: the stored path
    must be inside the backend's private storage directory or it is refused, never opened.
    """
    if not planning_reader(current_user):
        _require_reviewer(current_user)
        minor_inspection_signoff_service.authorize_section(current_user, section_id)

    signoff = _load_signoff(db, shed_visit_id, section_id) if signoff_id is None else _load_historical_signoff(
        db, shed_visit_id, section_id, signoff_id)
    from app.services import minor_section_document_service

    return minor_section_document_service.resolve_signed_section_document(signoff)


def _load_historical_signoff(db: Session, shed_visit_id: int, section_id: int, signoff_id: int) -> MinorInspectionSectionSignoff:
    signoff = db.get(MinorInspectionSectionSignoff, signoff_id)
    if signoff is None or signoff.shed_visit_id != shed_visit_id or signoff.section_id != section_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such sign-off for this section.")
    return signoff


def _load_signoff(db: Session, shed_visit_id: int, section_id: int) -> MinorInspectionSectionSignoff:
    signoff = (
        db.query(MinorInspectionSectionSignoff)
        .filter(
            MinorInspectionSectionSignoff.shed_visit_id == shed_visit_id,
            MinorInspectionSectionSignoff.section_id == section_id,
            MinorInspectionSectionSignoff.superseded_at.is_(None),  # migration 094: current scope only
        )
        .first()
    )
    if signoff is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This section has no Minor Inspection sign-off.",
        )
    return signoff


def _to_response(db: Session, signoff: MinorInspectionSectionSignoff) -> MinorSectionSignoffResponse:
    from app.models.minor_inspection_signoff import MinorInspectionSectionSignoffChecksheet

    count = (
        db.query(MinorInspectionSectionSignoffChecksheet)
        .filter(MinorInspectionSectionSignoffChecksheet.signoff_id == signoff.id)
        .count()
    )
    return MinorSectionSignoffResponse(
        id=signoff.id,
        shed_visit_id=signoff.shed_visit_id,
        section_id=signoff.section_id,
        section_name=signoff.section_name_snapshot,
        locomotive_number=signoff.locomotive_number_snapshot,
        schedule_variant=signoff.schedule_variant,
        status=signoff.status,
        signed_by_name=signoff.signed_by_name,
        signed_by_employee_id=signoff.signed_by_employee_id,
        signed_at=signoff.signed_at,
        certificate_subject=signoff.certificate_subject,
        certificate_serial_number=signoff.certificate_serial_number,
        signature_hash=signoff.signature_hash,
        checksheet_count=count,
    )
