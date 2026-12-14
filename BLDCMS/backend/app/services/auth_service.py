from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.user import User
from app.schemas.otp_log import ChangePasswordRequest, LoginRequest
from app.security.password import hash_password, verify_password
from app.security.jwt import create_access_token
from app.services import device_info_service
from app.services.activity_log_service import Action, log_activity
from app.services.session_service import create_session, revoke_sessions_for_user

logger = get_logger("app.auth")
security_logger = get_logger("app.security")


def _get_user(db: Session, employee_id: str) -> User | None:
    return db.query(User).filter(User.employee_id == employee_id).first()


def _verify_user_credentials(user: User | None, password: str) -> bool:
    if not user or not user.is_active:
        return False
    return verify_password(password, user.password_hash)


def dashboard_login(db: Session, login_data: LoginRequest):
    logger.info("Dashboard authentication attempt for employee_id=%s", login_data.employee_id)

    user = _get_user(db, login_data.employee_id)
    if not user:
        logger.info("Dashboard authentication rejected: reason=User not found")
        security_logger.warning(
            "Login failed: user not found",
            extra={"action": "LOGIN_FAILED", "success": False, "employee_id": login_data.employee_id},
        )
        return None

    if not user.is_active:
        logger.info("Dashboard authentication rejected: reason=User inactive")
        security_logger.warning(
            "Login failed: user inactive",
            extra={"action": "LOGIN_FAILED", "success": False, "employee_id": login_data.employee_id},
        )
        return None

    if not verify_password(login_data.password, user.password_hash):
        logger.info("Dashboard authentication rejected: reason=Invalid password")
        security_logger.warning(
            "Login failed: invalid password",
            extra={"action": "LOGIN_FAILED", "success": False, "employee_id": login_data.employee_id},
        )
        return None

    # LoginRequest extends DeviceMetadata, so Android already sends these on every password
    # login - they were simply being dropped here. getattr() with a None default (rather than
    # direct attribute access) keeps this working for the callers that hand dashboard_login a
    # minimal duck-typed login object carrying only the credential/session fields.
    device_id = getattr(login_data, "device_id", None)
    app_version = getattr(login_data, "app_version", None)

    session = create_session(
        db,
        user_id=user.id,
        device_type=(login_data.device_type or "WEB").upper(),
        device_name=login_data.device_name,
        device_id=device_id,
        app_version=app_version,
        ip_address=login_data.ip_address,
        user_agent=login_data.user_agent,
    )

    # Module 44: best-effort device registry upsert.
    # upsert_from_login is documented never to raise and to no-op when device_id is missing, so a
    # Dashboard/web login (no device metadata) and an older Android build both behave exactly as
    # before. It is keyed on device_id, so repeated logins from the same device update the one
    # existing row rather than creating duplicates. No password or credential material is passed
    # or logged here.
    device_info_service.upsert_from_login(
        db,
        user_id=user.id,
        device_id=device_id,
        manufacturer=getattr(login_data, "manufacturer", None),
        device_model=getattr(login_data, "device_model", None),
        os_version=getattr(login_data, "os_version", None),
        app_version=app_version,
        battery_level=getattr(login_data, "battery_level", None),
        network_type=getattr(login_data, "network_type", None),
        storage_free_mb=getattr(login_data, "storage_free_mb", None),
        storage_total_mb=getattr(login_data, "storage_total_mb", None),
        disclosure_acknowledged=getattr(login_data, "disclosure_acknowledged", None),
    )

    token = create_access_token(
        {
            "sub": user.employee_id,
            "role": user.role,
            "user_id": user.id,
            "jti": str(session.jti),
            "iat": int(session.created_at.timestamp()) if session.created_at else None,
        }
    )

    logger.info("Dashboard authentication accepted for employee_id=%s", login_data.employee_id)
    return {"access_token": token, "token_type": "bearer"}


def change_own_password(db: Session, current_user: User, payload: ChangePasswordRequest) -> None:
    """Self-service password change for the authenticated caller only - `current_user` always
    comes from the resolved access token (see app.security.dependencies.
    get_current_user_and_session), never a client-supplied user_id/employee_id, so this can never
    be used to change a different account's password.

    On success, every session belonging to this user is revoked (see revoke_sessions_for_user) -
    including the one making this very request - so the old access token stops working
    immediately and the user must log in again with the new password. This is the same
    bulk-revoke mechanism already used by the System Administration CLI's force-logout command;
    no new session-invalidation architecture was introduced for this.
    """
    if not verify_password(payload.current_password, current_user.password_hash):
        security_logger.warning(
            "Password change failed: incorrect current password",
            extra={
                "action": Action.PASSWORD_CHANGE_FAILED,
                "success": False,
                "employee_id": current_user.employee_id,
                "reason": "invalid_current_password",
            },
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")

    if payload.new_password != payload.confirm_new_password:
        security_logger.warning(
            "Password change failed: new password confirmation mismatch",
            extra={
                "action": Action.PASSWORD_CHANGE_FAILED,
                "success": False,
                "employee_id": current_user.employee_id,
                "reason": "confirmation_mismatch",
            },
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New passwords do not match.")

    if verify_password(payload.new_password, current_user.password_hash):
        security_logger.warning(
            "Password change failed: new password same as current",
            extra={
                "action": Action.PASSWORD_CHANGE_FAILED,
                "success": False,
                "employee_id": current_user.employee_id,
                "reason": "same_as_current",
            },
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from the current password.",
        )

    # payload.new_password's minimum length is already enforced by ChangePasswordRequest's own
    # Field(min_length=6) - a 422 for that happens before this function is ever called, matching
    # how FastAPI/Pydantic already validates every other request body in this codebase.

    current_user.password_hash = hash_password(payload.new_password)
    db.commit()

    revoke_sessions_for_user(db, current_user.id, reason="password_changed")

    log_activity(
        db,
        Action.PASSWORD_CHANGED,
        user=current_user,
        entity_type="user",
        entity_id=current_user.id,
        description=f"{current_user.employee_id} changed their own password",
    )
    security_logger.info(
        "Password changed successfully",
        extra={
            "action": Action.PASSWORD_CHANGED,
            "success": True,
            "employee_id": current_user.employee_id,
        },
    )
