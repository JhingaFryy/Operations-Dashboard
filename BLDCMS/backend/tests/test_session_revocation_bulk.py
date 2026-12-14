"""Deployment-time force logout: revoke every active session, or only one device type's.

Sessions issued while `expires_at` was written as IST wall clock are replaced wholesale at the
timezone-correction deployment rather than reasoned about. This must go through the same `revoked`
flag every request already checks, and must not touch users, credentials or device identity rows.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.base import Base
from app.models.device_info import DeviceInfo
from app.models.user import User
from app.models.user_session import UserSession
from app.services import session_service


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def world(db):
    users = [User(employee_id=f"E{i}", name=f"User {i}", mobile=f"90000000{i:02d}", email=None,
                  password_hash="x", role="Technician", is_active=True) for i in (1, 2)]
    db.add_all(users)
    db.commit()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = [
        UserSession(user_id=users[0].id, jti="web-1", device_type="WEB",
                    created_at=now, expires_at=now + timedelta(hours=8), revoked=False),
        UserSession(user_id=users[1].id, jti="web-2", device_type="WEB",
                    created_at=now, expires_at=now + timedelta(hours=8), revoked=False),
        UserSession(user_id=users[0].id, jti="android-1", device_type="ANDROID", device_id="dev-a",
                    created_at=now, expires_at=now + timedelta(days=365), revoked=False),
        UserSession(user_id=users[1].id, jti="already-gone", device_type="WEB",
                    created_at=now - timedelta(days=1), expires_at=now, revoked=True,
                    revoked_at=now, revoked_reason="logout"),
    ]
    db.add_all(rows)
    db.add(DeviceInfo(device_id="dev-a", user_id=users[0].id, device_model="Tab A9"))
    db.commit()
    return users


def test_revoking_only_web_leaves_android_sessions_alone(db, world):
    revoked = session_service.revoke_all_sessions(db, device_type="WEB", reason="deploy")

    assert {s.jti for s in revoked} == {"web-1", "web-2"}
    assert all(s.revoked and s.revoked_at is not None and s.revoked_reason == "deploy" for s in revoked)
    android = db.query(UserSession).filter(UserSession.jti == "android-1").one()
    assert android.revoked is False, "Android identity/session state is untouched"


def test_revoking_everything_covers_every_active_session(db, world):
    revoked = session_service.revoke_all_sessions(db, reason="deploy")

    assert {s.jti for s in revoked} == {"web-1", "web-2", "android-1"}
    assert db.query(UserSession).filter(UserSession.revoked == False).count() == 0  # noqa: E712


def test_an_already_revoked_session_is_not_touched_again(db, world):
    before = db.query(UserSession).filter(UserSession.jti == "already-gone").one()
    original_reason, original_at = before.revoked_reason, before.revoked_at

    session_service.revoke_all_sessions(db, reason="deploy")

    after = db.query(UserSession).filter(UserSession.jti == "already-gone").one()
    assert (after.revoked_reason, after.revoked_at) == (original_reason, original_at)


def test_nothing_but_sessions_changes(db, world):
    users_before = {(u.employee_id, u.password_hash, u.is_active, u.role)
                    for u in db.query(User).all()}
    devices_before = {(d.device_id, d.user_id, d.device_model) for d in db.query(DeviceInfo).all()}

    session_service.revoke_all_sessions(db, reason="deploy")

    assert {(u.employee_id, u.password_hash, u.is_active, u.role) for u in db.query(User).all()} == users_before
    assert {(d.device_id, d.user_id, d.device_model) for d in db.query(DeviceInfo).all()} == devices_before


def test_a_revoked_session_fails_validation_like_a_normal_logout(db, world):
    session_service.revoke_all_sessions(db, device_type="WEB", reason="deploy")

    assert session_service.validate_session(db, {"jti": "web-1"}) is None
    assert session_service.validate_session(db, {"jti": "android-1"}) is not None


def test_the_cli_exposes_it_with_an_explicit_scope():
    from app.admin_cli.commands import sessions as cli

    assert hasattr(cli, "revoke_all")
    import inspect

    assert "device_type" in inspect.signature(cli.revoke_all).parameters
