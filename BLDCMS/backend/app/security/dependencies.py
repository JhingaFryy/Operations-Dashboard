from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.rate_limit import check_rate_limit
from app.core.request_context import set_authenticated_user
from app.database.database import get_db
from app.domain import section_capability
from app.models.user import User
from app.models.user_session import UserSession
from app.security.jwt import decode_access_token
from app.security.mcp_reader import enforce_mcp_reader_access
from app.services.session_service import validate_session

security = HTTPBearer()
logger = get_logger("app.auth")
security_logger = get_logger("app.security")




def _mark_authenticated(user: User) -> None:
    """Populates the current request's logging context with the resolved identity, so
    ApiLoggingMiddleware's end-of-request log line (and anything else logged for the rest of this
    request) automatically carries Username/Employee ID/Role/Section - see
    app.core.request_context."""
    set_authenticated_user(
        employee_id=user.employee_id,
        user_name=user.name,
        role=user.role,
        section=user.section.name if user.section else None,
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
    request: Request = None,
):
    token = credentials.credentials

    payload = decode_access_token(token)

    if payload is None:
        # decode_access_token() already logged the specific JWT_INVALID/JWT_EXPIRED security
        # event (see app/security/jwt.py) - this is the "unauthorized endpoint access" outcome
        # that resulted from it.
        security_logger.warning(
            "Unauthorized access attempt: invalid or expired token",
            extra={"action": "UNAUTHORIZED_ACCESS", "success": False},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token"
        )

    employee_id = payload.get("sub")

    if employee_id is None:
        security_logger.warning(
            "Unauthorized access attempt: token missing subject claim",
            extra={"action": "UNAUTHORIZED_ACCESS", "success": False},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token"
        )

    user = (
        db.query(User)
        .filter(User.employee_id == employee_id)
        .first()
    )

    if user is None:
        security_logger.warning(
            "Unauthorized access attempt: user not found",
            extra={"action": "UNAUTHORIZED_ACCESS", "success": False, "employee_id": employee_id},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found"
        )

    session = validate_session(db, payload)
    if session is None:
        security_logger.warning(
            "Unauthorized access attempt: invalid or revoked session",
            extra={"action": "UNAUTHORIZED_ACCESS", "success": False, "employee_id": employee_id},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked session"
        )

    enforce_mcp_reader_access(user, request)
    _mark_authenticated(user)
    return user


def get_current_user_and_session(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
    request: Request = None,
) -> tuple[User, UserSession]:
    """Module 44: identical authentication logic to get_current_user() above, duplicated rather
    than refactored so that function - used by every other protected endpoint in the app - is
    left completely untouched. Only /auth/me (to surface a device's pending admin command, see
    app/api/auth.py) needs the UserSession alongside the User, since device_id lives on the
    session, not the user."""
    token = credentials.credentials

    payload = decode_access_token(token)

    if payload is None:
        # decode_access_token() already logged the specific JWT_INVALID/JWT_EXPIRED security
        # event (see app/security/jwt.py) - this is the "unauthorized endpoint access" outcome
        # that resulted from it.
        security_logger.warning(
            "Unauthorized access attempt: invalid or expired token",
            extra={"action": "UNAUTHORIZED_ACCESS", "success": False},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token"
        )

    employee_id = payload.get("sub")

    if employee_id is None:
        security_logger.warning(
            "Unauthorized access attempt: token missing subject claim",
            extra={"action": "UNAUTHORIZED_ACCESS", "success": False},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token"
        )

    user = (
        db.query(User)
        .filter(User.employee_id == employee_id)
        .first()
    )

    if user is None:
        security_logger.warning(
            "Unauthorized access attempt: user not found",
            extra={"action": "UNAUTHORIZED_ACCESS", "success": False, "employee_id": employee_id},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found"
        )

    session = validate_session(db, payload)
    if session is None:
        security_logger.warning(
            "Unauthorized access attempt: invalid or revoked session",
            extra={"action": "UNAUTHORIZED_ACCESS", "success": False, "employee_id": employee_id},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked session"
        )

    enforce_mcp_reader_access(user, request)
    _mark_authenticated(user)
    return user, session


def get_current_active_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """BL-DCMS Integration Phase 5B.4C: identical to get_current_user() above, plus the same
    is_active rejection every login path already enforces (see
    app/services/auth_service.py:21/38 - `if not
    user.is_active`). get_current_user() itself is deliberately left untouched (same reasoning as
    get_current_user_and_session()'s own docstring above: it is used by every other protected
    endpoint in the app, and a session created while a user was active must not suddenly start
    behaving differently for routes that don't need this check). Only routes that specifically
    need to keep rejecting an already-authenticated user the moment they're deactivated - e.g.
    GET /shed-visits/active, app/api/shed_visit.py - depend on this instead."""
    if not current_user.is_active:
        security_logger.warning(
            "Unauthorized access attempt: user account inactive",
            extra={
                "action": "UNAUTHORIZED_ACCESS",
                "success": False,
                "employee_id": current_user.employee_id,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive",
        )
    return current_user


TEST_BEFORE_SKIP_SECTION_CODE = "SHIFT"


def can_skip_test_before(user) -> bool:
    """An ACTIVE Admin (any section), or an ACTIVE Supervisor whose section CODE is SHIFT.

    The section CODE only - never its display name - so renaming a section neither grants nor
    withdraws this, and a section merely named "SHIFT" under another code grants nothing. Role and
    section are read from the authenticated user's database row, never from the request. Operations
    Dashboard applies the same rule again to the actor BL-DCMS names (app.core.authz there)."""
    if user is None or not getattr(user, "is_active", False):
        return False
    if user.role == "Admin":
        return True
    if user.role != "Supervisor":
        return False
    section = getattr(user, "section", None)
    return (getattr(section, "code", None) or "").strip().upper() == TEST_BEFORE_SKIP_SECTION_CODE


def require_test_before_skip(current_user: User = Depends(get_current_active_user)):
    if can_skip_test_before(current_user):
        return current_user
    raise HTTPException(status_code=403, detail="Only an Admin or a SHIFT section Supervisor can skip Test Before.")


def require_admin(
    current_user: User = Depends(get_current_user)
):
    if current_user.role != "Admin":
        security_logger.warning(
            "Permission denied: Admin access required",
            extra={"action": "PERMISSION_DENIED", "success": False, "required_role": "Admin"},
        )
        raise HTTPException(
            status_code=403,
            detail="Admin access required"
        )
    # Module 42: rate-limits every admin-only endpoint from this single chokepoint, rather than
    # adding Depends(rate_limit_by_employee(...)) to each one individually - inserted after the
    # role check so PERMISSION_DENIED (wrong role) and RATE_LIMIT_EXCEEDED (right role, too many
    # requests) stay distinguishable signals in security.log.
    check_rate_limit(current_user.employee_id, 120, 60, "RATE_LIMIT_ADMIN_API")
    return current_user


def require_locomotive_manager(current_user: User = Depends(get_current_active_user)) -> User:
    """Create / edit locomotive master records - see section_capability.can_manage_locomotives
    (Admin, or a SHIFT/PPIO Supervisor by authoritative section code). Inactive users are already
    refused by get_current_active_user."""
    if not section_capability.can_manage_locomotives(current_user):
        security_logger.warning(
            "Permission denied: locomotive management",
            extra={"action": "PERMISSION_DENIED", "success": False, "required_role": "Admin or SHIFT/PPIO Supervisor"},
        )
        raise HTTPException(
            status_code=403,
            detail="Locomotive management is limited to Admin and SHIFT/PPIO Supervisors.",
        )
    return current_user


def require_locomotive_admin(current_user: User = Depends(get_current_active_user)) -> User:
    """Deactivate / reactivate / delete a locomotive - an active Admin only."""
    if not section_capability.can_administer_locomotives(current_user):
        security_logger.warning(
            "Permission denied: locomotive administration",
            extra={"action": "PERMISSION_DENIED", "success": False, "required_role": "Admin"},
        )
        raise HTTPException(status_code=403, detail="Only an Admin can deactivate, reactivate or delete a locomotive.")
    check_rate_limit(current_user.employee_id, 120, 60, "RATE_LIMIT_ADMIN_API")
    return current_user


def require_supervisor(
    current_user: User = Depends(get_current_user)
):
    """Admin or Supervisor - plus (PPIO centralized planning, 2026-11-26, D1) an active PPIO member
    of either role, who holds a Supervisor's READ access. Every route behind this dependency is a
    GET (audited 2026-11-26: search, visit history x3, pending requirements x2, checksheet analytics);
    a future write must not use it without revisiting that. Mutations have their own guards, which
    refuse every planning-section account (require_checksheet_work and friends)."""
    if section_capability.is_ppio_member(current_user):
        return current_user
    if current_user.role not in ["Admin", "Supervisor"]:
        security_logger.warning(
            "Permission denied: Supervisor access required",
            extra={"action": "PERMISSION_DENIED", "success": False, "required_role": "Admin or Supervisor"},
        )
        raise HTTPException(
            status_code=403,
            detail="Supervisor access required"
        )
    return current_user


def require_technician(
    current_user: User = Depends(get_current_user)
):
    return current_user


# =================================================================================================
# PLANNING-SECTION GUARDS (PPIO)
#
# BL-DCMS authorization has always been role-only: "Admin or Supervisor" admits EVERY Supervisor.
# PPIO users are Supervisors by design - no new global role was created - so without these guards
# a PPIO planner would inherit the full maintenance Supervisor surface: approve, reject, DSC-sign,
# section-sign, author templates.
#
# The section question is answered in exactly one place (app/domain/section_capability); these are
# thin FastAPI adapters over it. They RESTRICT and never widen: each one is layered on top of the
# role requirement that was already there, so Admin and maintenance Supervisor behaviour is
# untouched.
# =================================================================================================


def require_checksheet_work(
    current_user: User = Depends(get_current_user)
):
    """Refuses an account that belongs to a planning section.

    Used on the checksheet/maintenance surface. Note what this does NOT do: it does not grant
    anything, and it does not replace the route's existing role requirement - a route that was
    Admin-only stays Admin-only. It only removes planning sections from whatever set the route
    already admitted.
    """
    if not section_capability.can_perform_checksheet_work(current_user):
        security_logger.warning(
            "Permission denied: planning section may not perform checksheet work",
            extra={
                "action": "PERMISSION_DENIED",
                "success": False,
                "reason": "PLANNING_SECTION",
            },
        )
        raise HTTPException(
            status_code=403,
            detail=section_capability.planning_denied_message(),
        )
    return current_user


def require_supervisor_checksheet_work(
    current_user: User = Depends(get_current_user)
):
    """`require_supervisor` AND a maintenance section - the pairing for maintenance mutations.

    BOTH CHECKS RUN IN THIS BODY, deliberately. The obvious construction is to chain them -
    `current_user: User = Depends(require_checksheet_work)` - and that resolves correctly under
    FastAPI. But a `Depends` default is only resolved BY FastAPI: called directly, as a test or
    another service would, the parameter is simply the user that was passed and the chained check
    never runs at all. A security guard whose guarantee evaporates when it is called as a plain
    function is the wrong shape, so it performs both checks itself and holds under either.
    """
    if current_user.role not in ["Admin", "Supervisor"]:
        security_logger.warning(
            "Permission denied: Supervisor access required",
            extra={"action": "PERMISSION_DENIED", "success": False, "required_role": "Admin or Supervisor"},
        )
        raise HTTPException(status_code=403, detail="Supervisor access required")
    if not section_capability.can_perform_checksheet_work(current_user):
        security_logger.warning(
            "Permission denied: planning section may not perform checksheet work",
            extra={
                "action": "PERMISSION_DENIED",
                "success": False,
                "reason": "PLANNING_SECTION",
            },
        )
        raise HTTPException(
            status_code=403,
            detail=section_capability.planning_denied_message(),
        )
    return current_user


def require_settings_view(
    current_user: User = Depends(get_current_user)
):
    """Read access to system settings.

    Admin as before, PLUS a planning-section account, which needs Settings visibility and nothing
    more. Deliberately not widened to every Supervisor: a maintenance Supervisor could not read
    settings before this change and still cannot, so this adds exactly one audience. Every
    settings WRITE route keeps require_admin and is therefore still closed to PPIO.
    """
    if current_user.role == "Admin":
        return current_user
    if section_capability.is_planning_user(current_user):
        return current_user
    security_logger.warning(
        "Permission denied: settings view requires Admin or a planning section",
        extra={"action": "PERMISSION_DENIED", "success": False},
    )
    raise HTTPException(status_code=403, detail="Admin access required")


def require_users_view(
    current_user: User = Depends(get_current_user)
):
    """Read access to the user directory.

    Admin, plus a planning-section account (PPIO), which needs Users visibility for planning and
    nothing more.

    THIS NARROWS PRE-EXISTING ACCESS, and that is the point. GET /users/ was guarded by
    require_supervisor, so the whole user directory - every employee id, name, mobile, email,
    role and section - was readable by EVERY maintenance Supervisor. That was not introduced by
    the PPIO work (app/api/user.py was not touched by it); it is simply what the route has been.
    Granting PPIO the access it needs through that same door would have left the directory open to
    an audience that never had a stated reason for it, so the door is narrowed instead.

    CONSEQUENCE, STATED PLAINLY: a maintenance Supervisor who uses the Users page today will lose
    it. That is a deliberate reduction, not a restoration of some earlier state.

    Every user MUTATION keeps require_admin and is therefore still closed to PPIO - view only.
    """
    if current_user.role == "Admin":
        return current_user
    if section_capability.is_planning_user(current_user):
        return current_user
    security_logger.warning(
        "Permission denied: user directory requires Admin or a planning section",
        extra={"action": "PERMISSION_DENIED", "success": False},
    )
    raise HTTPException(status_code=403, detail="Admin access required")


def require_configuration_admin(current_user: User = Depends(require_admin)):
    """Template, field, equipment and mapping CONFIGURATION writes (migrations/090 Admin
    customization). Admin only, and - like every checksheet-surface route - never a planning-section
    account. Before this, the field editor and section-equipment mapping routes admitted any
    non-planning account (Technicians and Supervisors included) for non-Minor templates, although the
    Dashboard only ever offered those screens to Admins."""
    return require_checksheet_work(current_user)


def require_template_editor(current_user: User = Depends(get_current_user)):
    """Template METADATA writes (POST/PUT/DELETE /templates): Admins, and Supervisors - who have
    always been able to manage non-source templates from the Dashboard's Templates page. A Technician
    never configures templates."""
    if current_user.role not in ("Admin", "Supervisor"):
        security_logger.warning(
            "Permission denied: template configuration requires Admin or Supervisor",
            extra={"action": "PERMISSION_DENIED", "success": False, "required_role": "Admin or Supervisor"},
        )
        raise HTTPException(status_code=403, detail="Admin or Supervisor access required")
    return require_checksheet_work(current_user)
