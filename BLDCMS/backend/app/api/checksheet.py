import os
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.api._date_filters import filter_bounds
from app.core.ist_time import format_ist
from app.core.logging import get_logger
from app.database.database import get_db
from app.models.user import User
from app.security.dependencies import get_current_active_user, get_current_user, require_supervisor
from app.services import test_after_recheck_service
from app.schemas.checksheet_header import (
    ChecksheetFilterOptionsResponse,
    ChecksheetHeaderCreate,
    ChecksheetHeaderDetailResponse,
    ChecksheetHeaderUpdate,
    ChecksheetStatus,
    ChecksheetStatusUpdate,
    PaginatedChecksheetResponse
)
from app.schemas.analytics import ChecksheetAnalyticsSummary
from app.services.checksheet_service import (
    authorize_checksheet_access,
    create_checksheet,
    delete_checksheet,
    get_checksheet_analytics,
    get_checksheet_detail,
    get_checksheet_filter_options,
    get_checksheet_list,
    update_checksheet,
    change_checksheet_status
)
from app.models.checksheet_header import ChecksheetHeader
from app.services.activity_log_service import Action, log_activity
from app.services import signed_document_service
from app.services.pdf_service import PdfService
from app.services.tb_ta_report_service import get_tb_ta_pair

logger = get_logger("app.checksheet")

router = APIRouter(
    prefix="/checksheet",
    tags=["Checksheet"]
)

pdf_service = PdfService()


def _checksheet_description(result: dict, verb: str) -> str:
    loco = result.get("locomotive_number") or "-"
    equipment = result.get("equipment_name") or "-"
    return f"Checksheet #{result.get('id')} ({loco} - {equipment}) {verb}"


def _regenerate_pdf(db: Session, header: ChecksheetHeader, current_user: User | None = None) -> str:
    # Always regenerates rather than reusing header.pdf_path, even if a file already exists - the
    # PDF's Standard/Authority/labels are derived from the *current* TemplateField metadata (e.g.
    # TemplateField.effective_standard_value's parent-chain inheritance), which can legitimately
    # change after a checksheet was submitted/approved (a template correction, or - as happened
    # here - a backend fix). A "only generate if missing" cache silently kept serving stale PDFs
    # after such a change; regenerating on every view/download guarantees the document a
    # Supervisor is looking at always matches the live data, at the cost of a cheap re-render.
    #
    # Module 39 exception: once a checksheet has been digitally signed, its PDF carries a
    # cryptographic signature over its exact bytes - regenerating it here would silently produce
    # a fresh, unsigned file and overwrite the signed one on disk, destroying the very signature
    # this module exists to create. A signed checksheet's PDF is served as-is, unregenerated,
    # exactly matching its immutability (view/download only, no edits of any kind).
    if getattr(header, "digital_signature", None) is not None:
        return str(signed_document_service.resolve_signed_document(header))

    old_path = header.pdf_path
    from app.services import tbta_signing_service
    if tbta_signing_service.is_tbta(header):
        tb, ta = get_tb_ta_pair(db, header.shed_visit_id, current_user, template_id=header.template_id)
        from pathlib import Path
        if ta is not None and ta.digital_signature and Path(ta.pdf_path or '').name.startswith('tbta_'):
            return str(signed_document_service.resolve_signed_document(ta))
        exception = None
        if tb is None:
            _, exception = tbta_signing_service.resolve_pair(db, ta, require_approval=False)
        header.pdf_path = pdf_service.save_pdf_bytes(
            pdf_service.generate_tb_ta_pdf_bytes(tb, ta, tb_exception=exception),
            file_name_hint=f'tbta_preview_{header.shed_visit_id}_{header.template_id}_{header.id}')
    else:
        header.pdf_path = pdf_service.generate_checksheet_pdf(header)
    db.commit()
    if old_path and old_path != header.pdf_path and os.path.exists(old_path):
        os.remove(old_path)
    return header.pdf_path


def _rejection_code(detail) -> str:
    """The stable error code of a refusal, for logs and for clients. Structured refusals carry
    their own `code`; the rest are recorded as UNSPECIFIED rather than by their prose, which
    changes."""
    if isinstance(detail, dict) and isinstance(detail.get("code"), str):
        return detail["code"]
    return "UNSPECIFIED"


def _log_checksheet_rejected(operation: str, exc: HTTPException, checksheet, current_user) -> None:
    if exc.status_code >= 500:
        return
    detail = exc.detail
    reason = detail.get("message") if isinstance(detail, dict) else detail
    # The identity goes in the MESSAGE, not only in `extra`: this logger writes to
    # application.log, whose formatter renders the message alone, and a rejection nobody can
    # attribute to a visit and a template is what made this defect expensive to find.
    logger.warning(
        "CHECKSHEET_%s_REJECTED visit=%s template=%s section=%s variant=%s stage=%s status=%s code=%s reason=%s",
        operation.upper(),
        getattr(checksheet, "shed_visit_id", None),
        getattr(checksheet, "template_id", None),
        getattr(checksheet, "section_id", None),
        getattr(checksheet, "schedule_variant", None),
        getattr(checksheet, "workflow_stage_type", None),
        exc.status_code,
        _rejection_code(detail),
        str(reason)[:200] if reason is not None else None,
        extra={
            "action": f"CHECKSHEET_{operation.upper()}_REJECTED",
            "status_code": exc.status_code,
            "error_code": _rejection_code(detail),
            # Safe reason: these messages are written for the technician and never contain field
            # values, credentials or personal data.
            "reason": str(reason)[:300] if reason is not None else None,
            "shed_visit_id": getattr(checksheet, "shed_visit_id", None),
            "template_id": getattr(checksheet, "template_id", None),
            "section_id": getattr(checksheet, "section_id", None),
            "schedule_family": getattr(checksheet, "schedule_family", None),
            "schedule_variant": getattr(checksheet, "schedule_variant", None),
            "workflow_stage_type": getattr(checksheet, "workflow_stage_type", None),
            "locomotive_id": getattr(checksheet, "locomotive_id", None),
            "value_count": len(getattr(checksheet, "values", []) or []),
        },
    )


@router.post("/", response_model=ChecksheetHeaderDetailResponse)
def save_checksheet(
    checksheet: ChecksheetHeaderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    try:
        result = create_checksheet(db, checksheet, current_user)
    except HTTPException as exc:
        # A refused creation used to leave nothing behind but "POST /checksheet/ -> 400" in the
        # access log, which says a business rule fired but never which one - the whole reason the
        # out-of-schedule defect took a production investigation to find. This records the identity
        # and the stable reason, and no field values, no token and nothing about the technician
        # beyond what the request already names.
        _log_checksheet_rejected("create", exc, checksheet, current_user)
        raise
    log_activity(
        db,
        Action.CHECKSHEET_CREATED,
        user=current_user,
        entity_type="checksheet",
        entity_id=result.get("id"),
        section_id=result.get("section_id"),
        description=_checksheet_description(result, "was created"),
        new_value={"status": result.get("status")},
    )
    return result


@router.get("/", response_model=PaginatedChecksheetResponse)
def list_checksheets(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=10, ge=1, le=500),
    search: str | None = None,
    section_id: int | None = None,
    equipment_id: int | None = None,
    locomotive_id: int | None = None,
    locomotive_type: str | None = None,
    technology: str | None = None,
    work_type: str | None = None,
    status: ChecksheetStatus | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    technician_mobile: str | None = None,
    loco_number: str | None = None,
    # BL-DCMS Integration Phase 3: optional, no default filter applied - see
    # checksheet_service.get_checksheet_list's identical comment.
    shed_visit_id: int | None = None,
    schedule_family: str | None = None,
    schedule_variant: str | None = None,
    workflow_stage_type: str | None = None,
    dashboard_view: str | None = None,
    group_by_visit: bool = False,
    template_id: int | None = None,
    # Production-reset phase: restricts the list to locomotives currently in shed.
    active_only: bool = False,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    date_from, date_to = filter_bounds(date_from, date_to)
    return get_checksheet_list(
        db=db,
        skip=skip,
        limit=limit,
        search=search,
        section_id=section_id,
        equipment_id=equipment_id,
        locomotive_id=locomotive_id,
        locomotive_type=locomotive_type,
        technology=technology,
        work_type=work_type,
        status=status,
        date_from=date_from,
        date_to=date_to,
        technician_mobile=technician_mobile,
        loco_number=loco_number,
        shed_visit_id=shed_visit_id,
        schedule_family=schedule_family,
        schedule_variant=schedule_variant,
        workflow_stage_type=workflow_stage_type,
        dashboard_view=dashboard_view,
        group_by_visit=group_by_visit,
        template_id=template_id,
        active_only=active_only,
        sort_by=sort_by,
        sort_order=sort_order,
        current_user=current_user
    )


@router.get("/filter-options", response_model=ChecksheetFilterOptionsResponse)
def checksheet_filter_options(
    # Optional page context (tab + "In shed now"); omitted -> the historical context-free options.
    dashboard_view: str | None = None,
    active_only: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    # Same authorization dependency as GET /checksheet/ (get_current_user) - the service function
    # applies identical Technician/Supervisor section scoping, so this can never be used to
    # enumerate technicians/locomotives/equipment outside what the caller could already see via
    # the list endpoint itself.
    return get_checksheet_filter_options(db=db, current_user=current_user, dashboard_view=dashboard_view,
                                         active_only=active_only)


@router.get("/{checksheet_id}", response_model=ChecksheetHeaderDetailResponse)
def get_checksheet(
    checksheet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return get_checksheet_detail(db, checksheet_id, current_user)


@router.post("/{checksheet_id}/pdf/generate")
def generate_checksheet_pdf(
    checksheet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    if not header:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found")

    authorize_checksheet_access(header, current_user)

    _start = time.monotonic()
    pdf_path = _regenerate_pdf(db, header, current_user)
    _duration_ms = (time.monotonic() - _start) * 1000
    log_activity(
        db,
        Action.CHECKSHEET_PDF_GENERATED,
        user=current_user,
        entity_type="checksheet",
        entity_id=header.id,
        section_id=header.section_id,
        description=f"Checksheet #{header.id} PDF generated by {current_user.employee_id}",
        new_value={"pdf_path": pdf_path},
        duration_ms=_duration_ms,
    )
    # The stored path stays server-side (it is kept in the Admin-only activity log above for
    # audit); the client is told where to fetch the document through the authenticated API.
    return {"message": "PDF generated", "pdf_path": signed_document_service.public_pdf_reference(header)}


@router.get("/{checksheet_id}/pdf/download")
def download_checksheet_pdf(
    checksheet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    if not header:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found")

    authorize_checksheet_access(header, current_user, read_only=True)

    # Every checksheet row offers View/Download regardless of status, not just APPROVED ones (a
    # Supervisor should be able to preview a still-pending checksheet before deciding) - generated
    # fresh on every request (see _regenerate_pdf) rather than requiring the separate
    # /pdf/generate call first, reusing the same generate_checksheet_pdf used on approval.
    pdf_path = _regenerate_pdf(db, header, current_user)

    return FileResponse(path=pdf_path, media_type="application/pdf", filename=f"checksheet_{checksheet_id}.pdf")


@router.get("/{checksheet_id}/signed-document")
def get_signed_checksheet_document(
    checksheet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The digitally signed checksheet PDF, streamed only after authentication and authorization.

    Same access rule as every other checksheet document route (authorize_checksheet_access):
    Admin - any; Supervisor - own section only; Technician - own checksheets only. Never
    regenerates and never falls back to an unsigned rendering: an unsigned checksheet answers
    404 SIGNED_DOCUMENT_NOT_AVAILABLE. The response carries the PDF bytes, never a path, and no
    token is ever accepted in the query string - the caller's normal Authorization header is the
    only credential."""
    header = signed_document_service.get_checksheet_or_404(db, checksheet_id)
    authorize_checksheet_access(header, current_user, read_only=True)
    return signed_document_service.signed_document_response(header)


@router.get("/{checksheet_id}/pdf/preview")
def preview_checksheet_pdf(
    checksheet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    if not header:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checksheet not found")

    authorize_checksheet_access(header, current_user, read_only=True)

    pdf_path = _regenerate_pdf(db, header, current_user)

    return FileResponse(path=pdf_path, media_type="application/pdf")


@router.get("/minor/{shed_visit_id}/tb-ta/pdf")
def download_tb_ta_pdf(
    shed_visit_id: int,
    template_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Combined Test Before / Test After report for one Minor shed visit - additive, dedicated
    endpoint (not an overload of the single-checksheet /{checksheet_id}/pdf/* routes above, which
    stay exactly as they are and keep serving as the interim Test-Before-only preview). Strictly
    scoped by shed_visit_id: get_tb_ta_pair looks up the Test Before and Test After checksheets
    independently, each filtered on this same shed_visit_id, so a Test Before from one visit can
    never be paired with a Test After from another. Read-only - never writes/regenerates any
    checksheet row's own pdf_path, unlike _regenerate_pdf above."""
    # template_id names WHICH performa's report this is - a visit's Test Before stage now carries
    # more than one (Electrical/Pneumatic and Bogie & Underframe), and each pairs only with its own
    # Test After. Omitted, the visit's first Test Before performa is reported.
    tb_header, ta_header = get_tb_ta_pair(db, shed_visit_id, current_user, template_id=template_id)

    from pathlib import Path
    if (ta_header is not None and ta_header.digital_signature
            and Path(ta_header.pdf_path or '').name.startswith('tbta_')):
        return signed_document_service.signed_document_response(ta_header)
    exception = None
    if tb_header is None:
        from app.services.tbta_signing_service import resolve_pair
        _, exception = resolve_pair(db, ta_header, require_approval=False)
    pdf_bytes = pdf_service.generate_tb_ta_pdf_bytes(tb_header, ta_header, tb_exception=exception)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=tb_ta_{shed_visit_id}_{(tb_header or ta_header).template_id}.pdf"},
    )


@router.get("/report/pdf")
def export_report_pdf(
    skip: int = 0,
    limit: int = 1000,
    search: str | None = None,
    section_id: int | None = None,
    equipment_id: int | None = None,
    locomotive_id: int | None = None,
    locomotive_type: str | None = None,
    technology: str | None = None,
    work_type: str | None = None,
    status: ChecksheetStatus | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    date_from, date_to = filter_bounds(date_from, date_to)
    items = get_checksheet_list(
        db=db,
        skip=skip,
        limit=limit,
        search=search,
        section_id=section_id,
        equipment_id=equipment_id,
        locomotive_id=locomotive_id,
        locomotive_type=locomotive_type,
        technology=technology,
        work_type=work_type,
        status=status,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort_by,
        sort_order=sort_order,
        current_user=current_user
    )["items"]
    pdf_path = pdf_service.generate_pdf(
        title="Checksheets Report",
        metadata={"Generated": format_ist(datetime.now(timezone.utc))},
        sections=[{"title": "Filtered Checksheets", "headers": ["ID", "Status", "Technician", "Section", "Equipment", "Created"], "rows": [(item.get("id"), item.get("status"), item.get("technician_mobile"), item.get("section_id"), item.get("equipment_id"), item.get("created_at")) for item in items]}]
    )
    return FileResponse(path=pdf_path, media_type="application/pdf", filename="checksheets_report.pdf")


@router.get("/analytics/summary", response_model=ChecksheetAnalyticsSummary)
def checksheet_analytics_summary(
    section_id: int | None = None,
    equipment_id: int | None = None,
    locomotive_id: int | None = None,
    locomotive_type: str | None = None,
    technology: str | None = None,
    work_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    supervisor_id: int | None = None,
    # Production-reset phase: operational dimensions. All optional - omitting every one of them
    # reproduces the pre-existing response exactly, plus the new (additive) aggregate fields.
    shed_visit_id: int | None = None,
    schedule_family: str | None = None,
    schedule_variant: str | None = None,
    status: ChecksheetStatus | None = None,
    technician_mobile: str | None = None,
    active_only: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_supervisor)
):
    date_from, date_to = filter_bounds(date_from, date_to)
    return get_checksheet_analytics(
        db=db,
        section_id=section_id,
        equipment_id=equipment_id,
        locomotive_id=locomotive_id,
        locomotive_type=locomotive_type,
        technology=technology,
        work_type=work_type,
        date_from=date_from,
        date_to=date_to,
        supervisor_id=supervisor_id,
        current_user=current_user,
        shed_visit_id=shed_visit_id,
        schedule_family=schedule_family,
        schedule_variant=schedule_variant,
        status_value=status.value if status else None,
        technician_mobile=technician_mobile,
        active_only=active_only,
    )


@router.put("/{checksheet_id}", response_model=ChecksheetHeaderDetailResponse)
def edit_checksheet(
    checksheet_id: int,
    payload: ChecksheetHeaderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    try:
        result = update_checksheet(db, checksheet_id, payload, current_user)
    except HTTPException as exc:
        _log_checksheet_rejected("update", exc, payload, current_user)
        raise
    log_activity(
        db,
        Action.CHECKSHEET_UPDATED,
        user=current_user,
        entity_type="checksheet",
        entity_id=result.get("id"),
        section_id=result.get("section_id"),
        description=_checksheet_description(result, "was updated"),
    )
    return result


@router.delete("/{checksheet_id}")
def remove_checksheet(
    checksheet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    result = delete_checksheet(db, checksheet_id, current_user)
    log_activity(
        db,
        Action.CHECKSHEET_DELETED,
        user=current_user,
        entity_type="checksheet",
        entity_id=checksheet_id,
        description=f"Checksheet #{checksheet_id} deleted by {current_user.employee_id}",
    )
    return result


_STATUS_ACTIONS = {
    "SUBMITTED": (Action.CHECKSHEET_SUBMITTED, "was submitted"),
    "APPROVED": (Action.CHECKSHEET_APPROVED, "was approved"),
    "REJECTED": (Action.CHECKSHEET_REJECTED, "was rejected"),
}


@router.post("/{checksheet_id}/test-after-recheck", response_model=ChecksheetHeaderDetailResponse)
def recheck_test_after(
    checksheet_id: int,
    payload: test_after_recheck_service.TestAfterRecheckRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Migration 091 - post-inspection SHIFT recheck of provisional Test After readings.

    Every provisional reading must be reviewed individually (CONFIRMED unchanged, or UPDATED to a new
    measurement); the reviewed set is validated exactly like a normal save, applied atomically with
    the confirmation, and the original readings plus every change are kept in activity_logs. Only an
    active SHIFT section Supervisor may authorise it (SHIFT Technicians enter the draft readings), and only while
    Operations Dashboard reports the physical maintenance complete (gate B3: Schedule Inspection stage COMPLETED
    and every blocking defect booking attended). A retry of a successful recheck returns the checksheet unchanged."""
    return test_after_recheck_service.recheck_test_after(db, checksheet_id, payload, current_user)


@router.post("/{checksheet_id}/test-after-revalidate", response_model=ChecksheetHeaderDetailResponse)
def revalidate_test_after(
    checksheet_id: int,
    payload: test_after_recheck_service.TestAfterRecheckRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Migration 091 / gate B3 - confirm-only revalidation of a SUBMITTED / UNDER_REVIEW / APPROVED Test After
    whose evidence was invalidated by a later maintenance change. Every reading must be re-confirmed unchanged;
    no reading, signature or document is rewritten; the decision is audited (TEST_AFTER_REVALIDATED). Active
    SHIFT Supervisors only, and only while maintenance is complete again."""
    return test_after_recheck_service.revalidate_test_after(db, checksheet_id, payload, current_user)


@router.patch("/{checksheet_id}/status", response_model=ChecksheetHeaderDetailResponse)
def update_checksheet_status(
    checksheet_id: int,
    payload: ChecksheetStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    old_header = db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    old_status = old_header.status if old_header else None

    result = change_checksheet_status(db, checksheet_id, payload, current_user)

    action_info = _STATUS_ACTIONS.get(payload.status.value if hasattr(payload.status, "value") else payload.status)
    if action_info is not None:
        action, verb = action_info
        log_activity(
            db,
            action,
            user=current_user,
            entity_type="checksheet",
            entity_id=result.get("id"),
            section_id=result.get("section_id"),
            description=_checksheet_description(result, verb),
            old_value={"status": old_status},
            new_value={"status": result.get("status")},
        )
    return result
