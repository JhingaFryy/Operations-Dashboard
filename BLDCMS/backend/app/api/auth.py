from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.domain import section_capability
from app.core.rate_limit import rate_limit_by_employee, rate_limit_by_ip
from app.database.database import get_db
from app.schemas.otp_log import ChangePasswordRequest, LoginRequest
from app.services import device_info_service, operations_handoff_service
from app.services.activity_log_service import Action, log_activity
from app.services.auth_service import change_own_password, dashboard_login
from app.services.session_service import revoke_session
from app.services import test_after_recheck_service
from app.security.dependencies import get_current_user, get_current_user_and_session, security, can_skip_test_before
from app.security.jwt import decode_access_token
from app.models.user import User
from app.models.user_session import UserSession

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"]
)


@router.post("/login", dependencies=[Depends(rate_limit_by_ip(10, 300, "RATE_LIMIT_LOGIN"))])
def login(
    login_data: LoginRequest,
    db: Session = Depends(get_db)
):
    token = dashboard_login(db, login_data)
    if token is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid Employee ID or Password"
        )
    log_activity(
        db,
        Action.USER_LOGIN,
        employee_id=login_data.employee_id,
        description=f"{login_data.employee_id} logged in via Dashboard",
    )
    return token


@router.get("/me")
def get_me(
    current_user_and_session: tuple[User, UserSession] = Depends(get_current_user_and_session),
    db: Session = Depends(get_db),
):
    current_user, session = current_user_and_session
    # Module 44: surfaces a System-Administration-CLI-issued pending command (e.g.
    # "CLEAR_APP_DATA") to the device on its next profile fetch after login, without a dedicated
    # polling endpoint - Android already calls /auth/me right after authenticating. Read-only
    # here: this endpoint keeps returning the command for as long as it is genuinely pending. It is
    # cleared at the login *after* the one that delivered it (see
    # device_info_service._clear_pending_command_if_already_delivered), never by the login that is
    # supposed to deliver it, and never by POST /auth/acknowledge-device-notice - that endpoint
    # acknowledges the device-management *disclosure*, which is a separate concept.
    pending_admin_command = device_info_service.get_pending_command(db, session.device_id)
    return {
        "id": current_user.id,
        "employee_id": current_user.employee_id,
        "name": current_user.name,
        "mobile": current_user.mobile,
        "email": current_user.email,
        "role": current_user.role,
        "section_id": getattr(current_user, 'section_id', None),
        "section_name": getattr(current_user, 'section_name', None),
        # The canonical cross-system section identity, now that the model maps it. Sent so a
        # client never has to guess it from the display name.
        "section_code": getattr(getattr(current_user, 'section', None), 'code', None),
        # SERVER-COMPUTED CAPABILITIES. The Dashboard reflects these; it must never re-derive the
        # rule from a section name, or the two copies would drift and the UI would start showing
        # actions the backend refuses (or hiding ones it allows). Same principle the Operations
        # Dashboard already follows with its `capabilities` payload.
        #
        # These describe what the SECTION permits. Role remains a separate, unchanged
        # requirement, so a true here is necessary but not sufficient for any action.
        "capabilities": {
            "can_perform_checksheet_work": section_capability.can_perform_checksheet_work(
                current_user
            ),
            "is_planning_section": section_capability.is_planning_user(current_user),
            # Locomotive master (2026-11-19): add/edit for Admin + SHIFT/PPIO Supervisors;
            # deactivate/reactivate/delete for Admin only. Role IS part of these two.
            "can_manage_locomotives": section_capability.can_manage_locomotives(current_user),
            "can_administer_locomotives": section_capability.can_administer_locomotives(current_user),
            # Skip Test Before for one shed visit: Admin, or SHIFT-code Supervisor. Role IS part of
            # it. Presentation only - the skip route re-checks (require_test_before_skip).
            "can_skip_test_before": can_skip_test_before(current_user),
            # Authorise the post-inspection recheck of provisional Test After readings (migration 091):
            # active SHIFT-code Supervisor only. Presentation only - the recheck route re-checks it.
            "can_recheck_test_after": test_after_recheck_service.may_recheck_any(current_user),
            # PPIO centralized planning (2026-11-26, D1). Presentation only; each is re-enforced
            # server-side. A PPIO Technician keeps role "Technician" - these, not the role, are
            # what admit them to the web Dashboard and the Operations Dashboard.
            "is_ppio_member": section_capability.is_ppio_member(current_user),
            "can_use_web_dashboard": section_capability.can_use_web_dashboard(current_user),
            "can_read_operations_org_wide": section_capability.can_read_operations_org_wide(current_user),
            "can_open_operations_dashboard": section_capability.can_open_operations_dashboard(current_user),
            # Schedule Planning lives in the Operations Dashboard; BL-DCMS only links to it.
            "can_plan_schedules": section_capability.is_ppio_member(current_user)
            or current_user.role == "Admin",
        },
        "pending_admin_command": pending_admin_command,
    }


@router.post("/change-password", dependencies=[Depends(rate_limit_by_employee(5, 300, "RATE_LIMIT_PASSWORD_CHANGE"))])
def change_password(
    payload: ChangePasswordRequest,
    current_user_and_session: tuple[User, UserSession] = Depends(get_current_user_and_session),
    db: Session = Depends(get_db),
):
    # Self-service only: the account being changed is always current_user, resolved from the
    # caller's own access token - see change_own_password's docstring. There is no user_id/
    # employee_id field on ChangePasswordRequest, so a client cannot even attempt to target a
    # different account through this endpoint.
    current_user, _ = current_user_and_session
    change_own_password(db, current_user, payload)
    return {"message": "Password changed successfully. Please log in again."}


@router.post("/acknowledge-device-notice")
def acknowledge_device_notice(
    current_user_and_session: tuple[User, UserSession] = Depends(get_current_user_and_session),
    db: Session = Depends(get_db),
):
    """Module 44: called once by Android when the technician dismisses the in-app notice
    explaining what the organization's IT administrators can see/manage on this device (device
    inventory metadata, BL-DCMS app storage/data, sessions) via the System Administration CLI.
    Records a real, disclosed acknowledgment - never inferred or defaulted."""
    _, session = current_user_and_session
    if not session.device_id:
        raise HTTPException(status_code=400, detail="No device_id associated with this session")
    device = device_info_service.acknowledge_disclosure(db, session.device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not registered yet - log in again first")
    return {"acknowledged_at": device.disclosure_acknowledged_at}


@router.post("/operations-handoff")
def create_operations_handoff(
    request: Request,
    current_user_and_session: tuple[User, UserSession] = Depends(get_current_user_and_session),
    db: Session = Depends(get_db),
):
    """Mint a single-use code so this already-authenticated user can open the Operations
    Dashboard without logging in again.

    WHY A CODE RATHER THAN A SHARED TOKEN. The two applications sign JWTs with different
    secrets, carry different claims, and are served from different origins, so neither the
    token nor browser storage crosses between them. Teaching one to accept the other's
    signing key would merge two separately-scoped auth systems for a convenience feature.
    See app/services/operations_handoff_service.py.

    WHAT THIS ENDPOINT DOES NOT DECIDE. Whether the user may actually USE the Operations
    Dashboard is Operations Dashboard's own question - it owns the dashboard_access
    entitlement and its own role rules, and it re-checks them when the code is redeemed. The
    only thing refused here is a Technician, who can never use that application under any
    entitlement, so minting them a code would be a pointless round trip ending in a refusal.

    The response carries no token and no secret beyond the opaque code, and the code is
    delivered in the RESPONSE BODY - the caller decides how to use it. Nothing here puts it in
    a URL, a log line or browser history.
    """
    current_user, _ = current_user_and_session
    # A PPIO Technician (PPIO centralized planning, D1) is the one Technician the Operations
    # Dashboard admits, so they are the one Technician a code is minted for.
    if not section_capability.can_open_operations_dashboard(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The Operations Dashboard is not available to Technicians.",
        )

    code, expires_at = operations_handoff_service.issue_handoff_code(
        db,
        current_user,
        client_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    return {
        "handoff_code": code,
        "expires_at": expires_at,
        "expires_in_seconds": operations_handoff_service.HANDOFF_TTL_SECONDS,
    }


@router.post("/logout")
def logout(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    payload = decode_access_token(credentials.credentials)
    jti = payload.get("jti") if payload else None

    if jti:
        revoke_session(db, jti, reason="user_logout")

    log_activity(
        db,
        Action.USER_LOGOUT,
        user=current_user,
        description=f"{current_user.employee_id} logged out",
    )

    return {"message": "Logged out successfully"}
