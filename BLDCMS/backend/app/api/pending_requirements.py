"""Operational Control phase: BL-DCMS's entry point to the Pending Checksheets panel.

The per-visit requirement snapshot is owned by Operations Dashboard (it owns shed visits and
their work packages), so this module is a thin authenticated proxy rather than a second
implementation - deliberately, to avoid a duplicate requirement concept across the two services.

What it adds over a raw passthrough:
  * BL-DCMS authentication/authorization. The Dashboard user's own session is what gates access;
    the internal API key is never exposed to the browser.
  * Section scoping of the READ. Admin sees every section. A Supervisor sees every locomotive in
    shed but only their OWN section's requirements: the scope is taken from the authenticated user
    and sent to Operations Dashboard, which applies it before counting - the browser never chooses
    it, and a section_id filter cannot widen it.
  * Maintenance Supervisor access for the per-visit toggles (Mark Optional/Required,
    Deactivate/Reactivate), checked HERE, while PPIO is refused. Operations Dashboard's internal
    routes trust the API key as "a trusted service", not as a particular end user, so this is the
    layer that must decide whether this user may alter a visit's requirements. Dashboard still owns
    and enforces the workflow rules themselves (Test Before / Test After rows are never
    configurable, closed visits are immutable, the skip actor must be an active Admin) and those
    refusals are relayed with their own status.
"""
import uuid
from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.models.user import User
from app.domain.checksheet_tabs import planning_reader
from app.security.dependencies import (
    can_skip_test_before,
    require_admin,
    require_supervisor,
    require_supervisor_checksheet_work,
    require_test_before_skip,
)
from app.services import operations_dashboard_client
from app.services.operations_dashboard_client import (
    OperationsDashboardIntegrationError,
    OperationsDashboardRequestRejected,
)

router = APIRouter(prefix="/admin/pending-checksheet-requirements", tags=["Pending Checksheets"])


def _unavailable(exc: OperationsDashboardIntegrationError) -> HTTPException:
    # 502, never an empty 200: an operational queue that silently renders a transport failure as
    # "nothing is pending" would tell the shed there is no work to do.
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"Could not load pending checksheet requirements: {exc}",
    )


def _refused(exc: OperationsDashboardRequestRejected) -> HTTPException:
    """Operations Dashboard refused on a workflow rule (409/422): pass its status and structured
    detail ({code, message}) through unchanged, so the user sees the real reason."""
    return HTTPException(status_code=exc.status_code, detail=exc.detail or str(exc))


@router.get("/")
def list_pending_checksheet_requirements(
    loco_number: str | None = Query(default=None),
    schedule_variant: str | None = Query(default=None, description="IA/IA0/IB/IC/IC0/IOH/TOH (exact match)"),
    section_id: int | None = Query(default=None),
    equipment_id: int | None = Query(default=None),
    display_status: str | None = Query(
        default=None, description="Pending / Draft / Needs Correction / Skipped / Awaiting Inspection"
    ),
    technology: str | None = Query(default=None),
    include_deactivated: bool = Query(default=False),
    # Admin or Supervisor (a Technician is refused). Scope is decided below, never by the client.
    current_user: User = Depends(require_supervisor),
):
    """Every actionable checksheet requirement across all locomotives currently in shed,
    grouped by locomotive and schedule.

    One call returns the whole panel. Requirements come from each visit's frozen snapshot and are
    left-joined to their checksheet instance, so work nobody has started yet - which has no
    checksheet_header row anywhere - still appears, as Pending.
    """
    scope_section_id = None
    # Admin and (PPIO centralized planning) a planning reader see every section; read only - every
    # override route below keeps require_supervisor_checksheet_work, which refuses PPIO.
    if current_user.role != "Admin" and not planning_reader(current_user):
        if current_user.section_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your account has no section assigned, so pending checksheets cannot be scoped.",
            )
        if section_id is not None and section_id != current_user.section_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Supervisors can only view their own section's pending checksheets.",
            )
        scope_section_id = current_user.section_id

    try:
        return operations_dashboard_client.fetch_pending_checksheet_requirements(
            loco_number=loco_number,
            schedule_variant=schedule_variant,
            section_id=section_id,
            equipment_id=equipment_id,
            display_status=display_status,
            technology=technology,
            include_deactivated=include_deactivated,
            scope_section_id=scope_section_id,
            # A scoped viewer who may skip Test Before (an active SHIFT Supervisor) needs the visit's
            # Test Before block for the Skip control. Operations Dashboard re-checks this user itself.
            test_before_viewer_id=(
                current_user.id if scope_section_id is not None and can_skip_test_before(current_user) else None
            ),
        )
    except OperationsDashboardRequestRejected as exc:
        raise _refused(exc)
    except OperationsDashboardIntegrationError as exc:
        raise _unavailable(exc)


@router.get("/summary.pdf")
def download_pending_summary(current_user: User = Depends(require_supervisor)):
    """All current visits and authorized sections; page filters never hide exemptions."""
    from fastapi.responses import Response
    from app.services.pending_summary_pdf import build_pending_summary_pdf
    scope_section_id = None
    if current_user.role != "Admin" and not planning_reader(current_user):
        if current_user.section_id is None:
            raise HTTPException(403, "Your account has no section assigned.")
        scope_section_id = current_user.section_id
    try:
        payload = operations_dashboard_client.fetch_pending_checksheet_requirements(
            scope_section_id=scope_section_id, include_satisfied=True)
    except OperationsDashboardRequestRejected as exc:
        raise _refused(exc)
    except OperationsDashboardIntegrationError as exc:
        raise _unavailable(exc)
    if not payload.get("bldcms_available"):
        raise HTTPException(503, "Checksheet status is unavailable. Refresh and try the summary again.")
    pdf = build_pending_summary_pdf(payload)
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="pending-checksheet-summary.pdf"',
        "Cache-Control": "no-store",
    })


@router.patch("/{requirement_id}/required")
def set_requirement_required(
    requirement_id: int,
    is_required: bool = Query(...),
    payload: dict | None = Body(default=None),
    current_user: User = Depends(require_supervisor_checksheet_work),
):
    """Mark Optional / Mark Required, for THIS shed visit only. Normal Inspection equipment only -
    Operations Dashboard refuses it for Test Before / Test After (409).

    Any active maintenance Supervisor may do this for their section's work, but a planning-section
    account is refused. Never touches BL-DCMS's global checksheet_template_applicability, which is
    the master configuration governing every future locomotive.
    """
    try:
        return operations_dashboard_client.set_requirement_required(requirement_id, is_required, remark=(payload or {}).get("remark"), actor_user_id=current_user.id)
    except OperationsDashboardRequestRejected as exc:
        raise _refused(exc)
    except OperationsDashboardIntegrationError as exc:
        raise _unavailable(exc)


@router.patch("/{requirement_id}/active")
def set_requirement_active(
    requirement_id: int,
    is_active: bool = Query(...),
    current_user: User = Depends(require_admin),
):
    """Deactivate / Re-enable, for THIS shed visit only. Normal Inspection equipment only -
    Operations Dashboard refuses it for Test Before / Test After (409).

    Admin-only. The row is never deleted and stays reachable via include_deactivated=true
    so an Admin can re-enable it. Global applicability is untouched.
    """
    try:
        return operations_dashboard_client.set_requirement_active(requirement_id, is_active, actor_user_id=current_user.id)
    except OperationsDashboardRequestRejected as exc:
        raise _refused(exc)
    except OperationsDashboardIntegrationError as exc:
        raise _unavailable(exc)


class UnderAmcRequest(BaseModel):
    """Body for the AMC toggle. Carries ONLY the new state.

    No requirement identity, no section, no actor: the requirement comes from the path, and the acting
    user comes from the verified token. There is deliberately no field through which a client could
    nominate a different actor or a different section.
    """

    under_amc: bool


@router.patch("/{requirement_id}/under-amc")
def set_requirement_under_amc(
    requirement_id: int,
    payload: UnderAmcRequest,
    # Admin OR a MAINTENANCE Supervisor - unlike Mark Optional and Deactivate above, which stay
    # Admin-only. A Technician has no override authority and is refused by the role half of this
    # dependency.
    #
    # The section half matters as much: marking a requirement Under AMC decides that no workshop
    # technician owes a checksheet, which is checksheet workflow authority. A PLANNING section
    # (PPIO) has Pending Checksheets as a VIEW-ONLY page, so it is refused here - this was the one
    # mutation still reachable by any Supervisor, and therefore the one place a planner could have
    # changed checksheet workflow through a page they are only meant to read.
    current_user: User = Depends(require_supervisor_checksheet_work),
):
    """Mark / clear "Under AMC" for THIS shed visit only.

    Under AMC means the equipment is maintained by outside Firm Staff under contract, so no workshop
    technician owes this checksheet. It stops blocking completion and leaves the technician work list,
    while staying visible here with an UNDER AMC badge. Nothing is deleted: an existing checksheet,
    its values, its PDF and its signature are all preserved.

    SECTION SCOPE IS NOT DECIDED HERE. This route forwards the authenticated user's id, and Operations
    Dashboard - which owns the requirement row and its section snapshot - re-reads that user and
    refuses a Supervisor acting outside their own section. Deciding it here instead would make the
    proxy the only check, and a proxy is not an authorization boundary.
    """
    try:
        return operations_dashboard_client.set_requirement_under_amc(
            requirement_id, payload.under_amc, actor_user_id=current_user.id
        )
    except OperationsDashboardRequestRejected as exc:
        raise _refused(exc)
    except OperationsDashboardIntegrationError as exc:
        raise _unavailable(exc)


@router.post("/visits/{shed_visit_id}/work-package")
def generate_work_package(
    shed_visit_id: int,
    current_user: User = Depends(require_admin),
):
    """Generate this visit's checksheet work package - Admin only.

    Shed In already does this automatically for every new visit; this is the retry for the
    fail-closed case the Pending Checksheets panel reports as "no requirements generated yet"
    (Operations Dashboard could not reach a resolver at Shed In time, or the locomotive's model was
    not yet recognised). Operations Dashboard remains authoritative: it re-verifies the Admin,
    chooses the Minor or Major generator from the visit's own schedule family, and is idempotent -
    a visit that already has a package keeps exactly the snapshot it has, and this never rewrites,
    refreshes or reopens one.
    """
    try:
        return operations_dashboard_client.generate_checksheet_work_package(
            shed_visit_id, current_user.id
        )
    except OperationsDashboardRequestRejected as exc:
        raise _refused(exc)
    except OperationsDashboardIntegrationError as exc:
        raise _unavailable(exc)


class SkipTestBeforeBody(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


@router.post("/visits/{shed_visit_id}/skip-test-before")
def skip_test_before(
    shed_visit_id: int,
    body: SkipTestBeforeBody | None = Body(default=None),
    current_user: User = Depends(require_test_before_skip),
):
    """Skip THIS shed visit's Test Before - an Admin, or a Supervisor of the SHIFT section (by
    section code). A reason is required. The Dashboard UI asks for a deliberate confirmation first;
    that is user-consent UX - this check (require_test_before_skip) plus Operations Dashboard
    re-verifying the named actor against the shared users table is the security boundary.

    Audited by Operations Dashboard as a distinct TEST_BEFORE_SKIPPED event - never as Optional and
    never as a completed Test Before. Test After is unaffected and stays required.
    """
    reason = ((body.reason or "").strip() or None) if body is not None else None
    if not reason:
        raise HTTPException(status_code=422, detail="A reason is required to skip Test Before.")
    try:
        return operations_dashboard_client.skip_test_before(
            shed_visit_id, current_user.id, reason, request_id=f"bl-{uuid.uuid4()}"
        )
    except OperationsDashboardRequestRejected as exc:
        raise _refused(exc)
    except OperationsDashboardIntegrationError as exc:
        raise _unavailable(exc)
