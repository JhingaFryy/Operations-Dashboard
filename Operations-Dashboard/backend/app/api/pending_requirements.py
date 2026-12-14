"""Operational Control phase: the Pending Checksheets panel and its per-visit overrides.

One read endpoint for the whole panel (every active visit and all its requirement rows in a
single call) plus two narrow mutations that write ONLY to this visit's requirement snapshot.

Nothing here can reach BL-DCMS's global checksheet_template_applicability: that is master
configuration governing every future locomotive, and is edited through BL-DCMS's own admin
routes. The whole point of this phase is that Mark Optional / Deactivate are visit-scoped.
"""
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.clients.bldcms import BLDCMSClient
from app.core.authz import can_access_all_sections, can_read_operations_org_wide, is_planning_user, require_operations_user
from app.core.dependencies import require_admin
from app.core.roles import canonical_role
from app.db.models import User
from app.db.session import get_db
from app.schemas.pending_requirements import PendingRequirementOut, PendingRequirementsResponse
from app.services.bldcms_client import get_bldcms_client
from app.services.pending_requirement_service import (
    apply_requirement_override,
    get_pending_requirements,
)

router = APIRouter(prefix="/api/admin", tags=["Pending Checksheets"])


@router.get("/pending-checksheet-requirements", response_model=PendingRequirementsResponse)
def list_pending_checksheet_requirements(
    loco_number: str | None = Query(default=None),
    schedule_variant: str | None = Query(default=None, description="IA/IA0/IB/IC/IC0/IOH/TOH (exact match)"),
    section_id: int | None = Query(default=None),
    equipment_id: int | None = Query(default=None),
    display_status: str | None = Query(default=None, description="Pending / Draft / Needs Correction"),
    technology: str | None = Query(default=None),
    include_deactivated: bool = Query(default=False, description="The 'Deactivated' view."),
    include_satisfied: bool = Query(default=False, description="Diagnostics only."),
    db: Session = Depends(get_db),
    client: BLDCMSClient | None = Depends(get_bldcms_client),
    current_user: User = Depends(require_operations_user),
):
    """Every actionable checksheet requirement across all locomotives currently in shed.

    Grouped by visit (locomotive + schedule). Requirements come from the frozen per-visit
    snapshot and are left-joined to their checksheet instance, so work that has not been started
    - and therefore has no checksheet_header row at all - still appears, as Pending.

    Admin sees every section. A Supervisor sees every locomotive in shed but only their OWN
    section's requirements (and counts) - scoped here, server-side, whatever filter they send.
    """
    # PPIO centralized planning: a PPIO member (either role) READS every section, like an Admin.
    org_wide = can_read_operations_org_wide(current_user)
    scope_section_id = None if org_wide else current_user.section_id
    if scope_section_id is None and not org_wide:
        from app.services.workflow_common import error

        raise error(403, "NO_SECTION", "Your account has no section assigned; pending checksheets cannot be scoped.")
    return get_pending_requirements(
        db,
        client,
        loco_number=loco_number,
        schedule_variant=schedule_variant,
        section_id=section_id,
        equipment_id=equipment_id,
        display_status=display_status,
        technology=technology,
        include_deactivated=include_deactivated,
        include_satisfied=include_satisfied,
        scope_section_id=scope_section_id,
        test_before_viewer=current_user,
    )


def _require_optional_override_access(current_user: User) -> None:
    """Only Admins, or maintenance Supervisors whose section owns the row, may mark a requirement Optional.

    PPIO is always refused even if the section ID would otherwise match a real maintenance section.
    """
    if can_access_all_sections(current_user):
        return
    if canonical_role(current_user) != "Supervisor":
        raise HTTPException(status_code=403, detail="This action requires an Admin or a maintenance Supervisor.")
    if is_planning_user(current_user):
        raise HTTPException(status_code=403, detail="Planning sections may not mark checksheet requirements optional or required.")
    if current_user.section_id is None:
        raise HTTPException(status_code=403, detail="Maintenance Supervisors must belong to a section to change checksheet requirements.")


@router.patch(
    "/pending-checksheet-requirements/{requirement_id}/required",
    response_model=PendingRequirementOut,
)
def set_requirement_required(
    requirement_id: int,
    is_required: bool = Query(...),
    payload: dict | None = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operations_user),
):
    """Mark Optional / Mark Required, for THIS shed visit only.

    is_required=False means the requirement no longer blocks visit or checksheet completion, but
    stays visible on the panel with an Optional badge - staff may still choose to perform it. It
    leaves the panel only once a checksheet for it has been submitted, exactly like a required
    row. BL-DCMS's global applicability is untouched.
    """
    _require_optional_override_access(current_user)
    return apply_requirement_override(
        db, requirement_id, is_required=is_required, remark=(payload or {}).get("remark"), actor_id=current_user.id
    )


@router.patch(
    "/pending-checksheet-requirements/{requirement_id}/active",
    response_model=PendingRequirementOut,
)
def set_requirement_active(
    requirement_id: int,
    is_active: bool = Query(...),
    db: Session = Depends(get_db),
    # Requirement configuration is Admin-only (was: any movement Supervisor).
    current_user: User = Depends(require_admin),
):
    """Deactivate / Re-enable, for THIS shed visit only.

    is_active=False means the requirement is not expected for this visit: it stops blocking
    completion and drops out of the default pending list, but the row is never deleted and stays
    reachable through include_deactivated=true so an Admin can re-enable it. BL-DCMS's global
    applicability is untouched - deactivating 39018/IA/Test Before does not deactivate the
    template for every future IA visit.
    """
    return apply_requirement_override(
        db, requirement_id, is_active=is_active, actor_id=current_user.id
    )
