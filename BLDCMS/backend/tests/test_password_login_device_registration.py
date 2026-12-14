"""Module 44 gap fix: password login (`dashboard_login`) now records device metadata.

Before this change `dashboard_login` dropped `device_id`/`app_version` when creating the session
and never called `device_info_service.upsert_from_login` (the OTP-verify path was that function's
only call site in the whole backend). The consequences were that `UserSession.device_id` was always
NULL for password logins, so `GET /auth/me`'s `pending_admin_command` was always null,
`CLEAR_APP_DATA` could never be delivered, and `POST /auth/acknowledge-device-notice` always
returned 400 for Android sessions.

Follows this suite's established pattern (see tests/test_shed_visit_active.py): in-memory SQLite
via Base.metadata.create_all, with route/service functions called directly rather than through
FastAPI's TestClient.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.auth import acknowledge_device_notice, get_me
from app.database.base import Base
from app.models.device_info import DeviceInfo
from app.models.section import Section  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.otp_log import LoginRequest
from app.security.jwt import decode_access_token
from app.security.password import hash_password
from app.services import device_info_service
from app.services.auth_service import dashboard_login


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_user(db_session, employee_id="EMP900"):
    user = User(
        employee_id=employee_id,
        name="Device User",
        mobile="9000000009",
        email="device@example.com",
        password_hash=hash_password("secret123"),
        role="Technician",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def login_payload(**overrides):
    payload = {
        "employee_id": "EMP900",
        "password": "secret123",
        "device_type": "ANDROID",
        "device_name": "Pixel 7",
        "device_id": "android-id-abc123",
        "manufacturer": "Google",
        "device_model": "Pixel 7",
        "os_version": "14",
        "app_version": "1.4.0",
        "battery_level": 88,
        "network_type": "WIFI",
        "storage_free_mb": 20480,
        "storage_total_mb": 128000,
    }
    payload.update(overrides)
    return LoginRequest(**payload)


def session_for_token(db_session, token):
    jti = decode_access_token(token)["jti"]
    return db_session.query(UserSession).filter(UserSession.jti == jti).first()


# --- device_id is now carried into the session and the device registry ---


def test_password_login_with_device_id_registers_a_device_row(db_session):
    user = create_user(db_session)

    result = dashboard_login(db_session, login_data=login_payload())

    assert result is not None
    session = session_for_token(db_session, result["access_token"])
    assert session.device_id == "android-id-abc123"
    assert session.app_version == "1.4.0"

    device = db_session.query(DeviceInfo).filter(DeviceInfo.device_id == "android-id-abc123").one()
    assert device.user_id == user.id
    assert device.manufacturer == "Google"
    assert device.device_model == "Pixel 7"
    assert device.os_version == "14"
    assert device.app_version == "1.4.0"
    assert device.battery_level == 88
    assert device.network_type == "WIFI"
    assert device.storage_free_mb == 20480
    assert device.storage_total_mb == 128000
    assert device.last_seen_at is not None


def test_second_login_from_same_device_updates_the_same_row(db_session):
    create_user(db_session)

    dashboard_login(db_session, login_data=login_payload())
    dashboard_login(
        db_session,
        login_data=login_payload(app_version="1.5.0", battery_level=41, network_type="MOBILE"),
    )

    devices = db_session.query(DeviceInfo).all()
    assert len(devices) == 1
    assert devices[0].app_version == "1.5.0"
    assert devices[0].battery_level == 41
    assert devices[0].network_type == "MOBILE"
    # Two sessions, one device row - the dedup key is device_id, by construction.
    assert db_session.query(UserSession).count() == 2


def test_login_without_device_id_still_succeeds_and_registers_nothing(db_session):
    """Mirrors upsert_from_login's own documented None-handling (and the OTP path's): a missing
    device_id is normal for a web/Dashboard login and for Android builds older than Module 44, and
    must never fail the login."""
    create_user(db_session)

    result = dashboard_login(
        db_session,
        login_data=login_payload(device_id=None, device_type="WEB", app_version=None),
    )

    assert result is not None
    assert result["access_token"]
    assert result["token_type"] == "bearer"
    assert db_session.query(DeviceInfo).count() == 0
    assert session_for_token(db_session, result["access_token"]).device_id is None


def test_older_android_build_sending_only_device_id_does_not_blank_richer_data(db_session):
    create_user(db_session)
    dashboard_login(db_session, login_data=login_payload())

    dashboard_login(
        db_session,
        login_data=LoginRequest(
            employee_id="EMP900",
            password="secret123",
            device_type="ANDROID",
            device_id="android-id-abc123",
        ),
    )

    device = db_session.query(DeviceInfo).one()
    assert device.manufacturer == "Google"
    assert device.device_model == "Pixel 7"


# --- GET /auth/me pending_admin_command ---


def test_auth_me_returns_pending_admin_command_for_a_password_login_session(db_session):
    user = create_user(db_session)
    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])

    # Seeded through the existing System Administration CLI mechanism, unchanged.
    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")

    profile = get_me(current_user_and_session=(user, session), db=db_session)

    assert profile["pending_admin_command"] == "CLEAR_APP_DATA"


def test_auth_me_pending_admin_command_is_null_when_nothing_is_queued(db_session):
    user = create_user(db_session)
    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])

    assert get_me(current_user_and_session=(user, session), db=db_session)["pending_admin_command"] is None


def test_auth_me_response_keys_are_unchanged(db_session):
    """No device-management internals were added to the profile contract.

    An EXACT key set on purpose: /auth/me is consumed by the Dashboard AND by Android, so a new
    key should fail this test until someone has stated what it is for. `section_code` and
    `capabilities` were added deliberately for the PPIO planning section - the Dashboard reflects
    a server-computed capability rather than re-deriving the rule from a section name (see
    app/domain/section_capability). Both are ADDITIVE: no existing key changed name, type or
    meaning, so no Android build is affected.
    """
    user = create_user(db_session)
    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])

    body = get_me(current_user_and_session=(user, session), db=db_session)
    assert set(body.keys()) == {
        "id", "employee_id", "name", "mobile", "email", "role",
        "section_id", "section_name", "section_code", "capabilities",
        "pending_admin_command",
    }
    # The capability block is itself a contract, so its shape is pinned too.
    # can_manage_locomotives / can_administer_locomotives (2026-11-19): the Dashboard's locomotive
    # page shows Add/Edit to Admin + SHIFT/PPIO Supervisors and Deactivate/Delete to Admin only.
    # Additive - Android parses /auth/me with ignoreUnknownKeys, so no build is affected.
    # can_skip_test_before (Skip Test Before for Admin + SHIFT-code Supervisors): additive likewise.
    assert set(body["capabilities"]) == {
        "can_perform_checksheet_work", "is_planning_section",
        "can_manage_locomotives", "can_administer_locomotives",
        "can_skip_test_before", "can_recheck_test_after",
        # PPIO centralized planning (2026-11-26): additive, presentation only.
        "is_ppio_member", "can_use_web_dashboard", "can_read_operations_org_wide",
        "can_open_operations_dashboard", "can_plan_schedules",
    }


# --- pending_admin_command delivery lifecycle ---
#
# Contract-hardening fix. The previous implementation
# (device_info_service._clear_pending_command_if_stale) compared the command's issue time against
# the timestamp of the login *currently in progress*, which is later than the issue time for every
# login after the command was queued - including the first one. A command queued while the device
# was offline was therefore wiped during the very login that was supposed to deliver it, before
# /auth/me was ever called, so it could never be delivered at all.
#
# The comparison is now against the device's *previous* contact time
# (_clear_pending_command_if_already_delivered): a command clears only once the device has
# demonstrably already had a post-issue session in which /auth/me could hand it over.


def test_a_pending_command_survives_the_next_login_from_the_same_device(db_session):
    """Core regression test for the bug: queue a command (device offline), then log in again."""
    user = create_user(db_session)
    dashboard_login(db_session, login_data=login_payload())
    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")

    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])

    assert db_session.query(DeviceInfo).one().pending_command == "CLEAR_APP_DATA"
    assert device_info_service.get_pending_command(db_session, session.device_id) == "CLEAR_APP_DATA"
    # ...and the /auth/me that follows that login actually delivers it.
    assert get_me(current_user_and_session=(user, session), db=db_session)["pending_admin_command"] == "CLEAR_APP_DATA"


def test_the_delivering_login_leaves_the_command_intact_for_its_own_auth_me(db_session):
    """The precise failure the old implementation had: the command must still be readable *after*
    the login that is meant to deliver it has completed its device upsert, not before it."""
    user = create_user(db_session)
    dashboard_login(db_session, login_data=login_payload())
    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")

    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])

    # Straight after the login's upsert_from_login ran - this is where it used to be gone.
    assert db_session.query(DeviceInfo).one().pending_command == "CLEAR_APP_DATA"
    assert get_me(current_user_and_session=(user, session), db=db_session)["pending_admin_command"] == "CLEAR_APP_DATA"


def test_repeated_auth_me_calls_keep_returning_a_still_pending_command(db_session):
    """/auth/me is a read - it does not itself acknowledge or clear the command."""
    user = create_user(db_session)
    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])
    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")

    for _ in range(3):
        assert get_me(current_user_and_session=(user, session), db=db_session)["pending_admin_command"] == "CLEAR_APP_DATA"


def test_the_login_after_a_delivering_session_clears_the_command(db_session):
    """The clearing mechanism, now correct: login A delivers the command via /auth/me; the *next*
    login (B) is the point at which the device has demonstrably already had it, so it clears."""
    user = create_user(db_session)
    device_info_service_seed_login = dashboard_login(db_session, login_data=login_payload())
    assert device_info_service_seed_login is not None

    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")

    # Login A: still pending, and delivered here.
    result_a = dashboard_login(db_session, login_data=login_payload())
    session_a = session_for_token(db_session, result_a["access_token"])
    assert get_me(current_user_and_session=(user, session_a), db=db_session)["pending_admin_command"] == "CLEAR_APP_DATA"

    # Login B: the device's previous contact (login A) post-dates the command, so it is spent.
    result_b = dashboard_login(db_session, login_data=login_payload())
    session_b = session_for_token(db_session, result_b["access_token"])

    device = db_session.query(DeviceInfo).one()
    assert device.pending_command is None
    assert device.pending_command_issued_at is None
    assert get_me(current_user_and_session=(user, session_b), db=db_session)["pending_admin_command"] is None


def test_a_command_requeued_after_being_cleared_is_delivered_again(db_session):
    """CLEAR_APP_DATA is the only command in VALID_PENDING_COMMANDS and carries no special-casing
    of its own - re-issuing it starts a fresh, independent lifecycle."""
    user = create_user(db_session)
    dashboard_login(db_session, login_data=login_payload())
    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")
    dashboard_login(db_session, login_data=login_payload())  # delivering login
    dashboard_login(db_session, login_data=login_payload())  # clears it
    assert db_session.query(DeviceInfo).one().pending_command is None

    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")
    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])
    assert get_me(current_user_and_session=(user, session), db=db_session)["pending_admin_command"] == "CLEAR_APP_DATA"


def test_acknowledging_the_disclosure_does_not_clear_a_pending_command(db_session):
    """Pre-existing, deliberate separation of concerns (unchanged by this fix): the device-notice
    endpoint acknowledges the device-management *disclosure*, not a queued command."""
    user = create_user(db_session)
    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])
    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")

    acknowledge_device_notice(current_user_and_session=(user, session), db=db_session)

    device = db_session.query(DeviceInfo).one()
    assert device.disclosure_acknowledged_at is not None
    assert device.pending_command == "CLEAR_APP_DATA"


def test_metadata_refresh_and_command_delivery_are_independent(db_session):
    """Repeated logins still refresh device metadata in place (one row, updated values) while a
    genuinely pending command is left untouched."""
    create_user(db_session)
    dashboard_login(db_session, login_data=login_payload())
    device_info_service.set_pending_command(db_session, "android-id-abc123", "CLEAR_APP_DATA")

    dashboard_login(
        db_session,
        login_data=login_payload(app_version="2.0.0", battery_level=17, network_type="MOBILE"),
    )

    devices = db_session.query(DeviceInfo).all()
    assert len(devices) == 1
    assert devices[0].app_version == "2.0.0"
    assert devices[0].battery_level == 17
    assert devices[0].network_type == "MOBILE"
    assert devices[0].pending_command == "CLEAR_APP_DATA"


def test_login_with_no_pending_command_is_unaffected(db_session):
    user = create_user(db_session)
    dashboard_login(db_session, login_data=login_payload())
    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])

    device = db_session.query(DeviceInfo).one()
    assert device.pending_command is None
    assert device.pending_command_issued_at is None
    assert get_me(current_user_and_session=(user, session), db=db_session)["pending_admin_command"] is None


# --- POST /auth/acknowledge-device-notice ---


def test_acknowledge_device_notice_succeeds_on_a_password_login_session(db_session):
    user = create_user(db_session)
    result = dashboard_login(db_session, login_data=login_payload())
    session = session_for_token(db_session, result["access_token"])

    response = acknowledge_device_notice(current_user_and_session=(user, session), db=db_session)

    assert response["acknowledged_at"] is not None
    assert db_session.query(DeviceInfo).one().disclosure_acknowledged_at is not None


def test_acknowledge_device_notice_still_400s_without_a_device_id(db_session):
    user = create_user(db_session)
    result = dashboard_login(db_session, login_data=login_payload(device_id=None, device_type="WEB"))
    session = session_for_token(db_session, result["access_token"])

    with pytest.raises(HTTPException) as exc:
        acknowledge_device_notice(current_user_and_session=(user, session), db=db_session)

    assert exc.value.status_code == 400


# --- Regressions: login contract and OTP isolation ---


def test_login_success_and_failure_contract_is_unchanged(db_session):
    create_user(db_session)

    ok = dashboard_login(db_session, login_data=login_payload())
    assert set(ok.keys()) == {"access_token", "token_type"}
    assert ok["token_type"] == "bearer"

    claims = decode_access_token(ok["access_token"])
    assert set(claims.keys()) >= {"sub", "role", "user_id", "jti", "iat"}
    assert claims["sub"] == "EMP900"
    assert claims["role"] == "Technician"

    assert dashboard_login(db_session, login_data=login_payload(password="wrong")) is None
    assert dashboard_login(db_session, login_data=login_payload(employee_id="NOPE")) is None


def test_inactive_user_is_still_rejected_and_registers_no_device(db_session):
    user = create_user(db_session)
    user.is_active = False
    db_session.commit()

    assert dashboard_login(db_session, login_data=login_payload()) is None
    assert db_session.query(DeviceInfo).count() == 0
    assert db_session.query(UserSession).count() == 0


def test_password_login_does_not_touch_the_otp_path(db_session):
    """Static assertion: dashboard_login references no OTP function - the OTP implementation
    (otp_service, OTPLog, /mobile-auth, /auth/request-otp, /auth/verify-otp) has been removed from
    the backend entirely, and password login never depended on any of it."""
    import inspect

    from app.services import auth_service

    # Comments are stripped first - some remaining prose in this codebase may still mention OTP
    # historically; what matters is that dashboard_login's actual code calls none of it.
    code_lines = [
        line.split("#", 1)[0]
        for line in inspect.getsource(auth_service.dashboard_login).splitlines()
    ]
    assert "otp" not in "\n".join(code_lines).lower()

    create_user(db_session)
    dashboard_login(db_session, login_data=login_payload())


def test_password_is_never_included_in_the_device_row(db_session):
    create_user(db_session)
    dashboard_login(db_session, login_data=login_payload())

    device = db_session.query(DeviceInfo).one()
    values = {str(v) for v in device.__dict__.values()}
    assert "secret123" not in values
