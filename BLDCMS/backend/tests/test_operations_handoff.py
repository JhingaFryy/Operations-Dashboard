"""BL-DCMS's half of the Operations Dashboard sign-in handoff.

WHY IT EXISTS. The two applications sign JWTs with DIFFERENT secrets, put different claims in
them, and are served from different origins, so a BL-DCMS session cannot be carried across.
Rather than teach either one to accept the other's signing key, BL mints an opaque single-use
code; the Operations Dashboard redeems it server-to-server and then issues its own session
under its own rules.

WHAT BL DOES AND DOES NOT ASSERT. It answers "this code was minted for employee X" and nothing
more. Whether X may use the Operations Dashboard is that application's decision, against its own
entitlement table - deliberately not duplicated here, where a second copy of the rule could
drift. These tests pin both halves of that: the code is unforgeable and single-use, and the
answer carries identity only.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.operations_handoff import OperationsHandoffCode
from app.models.section import Section  # noqa: F401 - mapper registration for users.section_id
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401 - mapper registration
from app.services import operations_handoff_service as handoff


@pytest.fixture()
def db_session():
    """In-memory SQLite, same pattern as tests/test_auth_and_section_services.py. The TTL CHECK
    constraints are PostgreSQL-side and are asserted by migration 075 rather than here; what
    this file tests is the service's own single-use, expiry and hashing behaviour."""
    engine = create_engine("sqlite:///:memory:")
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def _user(db, employee_id="SUP1", role="Supervisor", active=True):
    """A minimal user row. mobile is unique-constrained, so it is derived from employee_id."""
    user = User(
        employee_id=employee_id, name="A Person",
        mobile=str(abs(hash(employee_id)) % 10**10).zfill(10),
        role=role, is_active=active, password_hash="x",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# --------------------------------------------------------------------- minting --


def test_a_code_is_opaque_and_carries_nothing_about_the_user(db_session):
    # A distinctive employee_id, so "not a substring" means something. A short numeric id would
    # appear inside a 43-character base64 string by chance and prove nothing.
    user = _user(db_session, employee_id="ZQXJV7")

    code, expires_at = handoff.issue_handoff_code(db_session, user)

    assert len(code) >= 32
    # Nothing identifying is encoded in it - it is random bytes, and that is the whole point.
    assert user.employee_id not in code
    assert user.role not in code
    assert expires_at > datetime.now(timezone.utc)


def test_a_code_is_random_not_derived_from_the_user(db_session):
    """Two codes for the SAME user must differ - if a code were a function of the identity,
    knowing the identity would let anyone mint one."""
    user = _user(db_session, employee_id="ZQXJV7")

    first, _ = handoff.issue_handoff_code(db_session, user)
    second, _ = handoff.issue_handoff_code(db_session, user)

    assert first != second


def test_the_code_itself_is_never_stored(db_session):
    """A leaked database row must not be replayable, so only a digest is kept."""
    user = _user(db_session)

    code, _ = handoff.issue_handoff_code(db_session, user)

    rows = db_session.query(OperationsHandoffCode).all()
    assert len(rows) == 1
    assert rows[0].code_hash != code
    assert len(rows[0].code_hash) == 64
    assert code not in rows[0].code_hash


def test_the_ttl_is_short(db_session):
    user = _user(db_session)

    _, expires_at = handoff.issue_handoff_code(db_session, user)

    assert handoff.HANDOFF_TTL_SECONDS <= 60
    assert expires_at - datetime.now(timezone.utc) <= timedelta(seconds=handoff.HANDOFF_TTL_SECONDS + 2)


def test_who_minted_it_and_from_where_is_recorded(db_session):
    user = _user(db_session)

    handoff.issue_handoff_code(db_session, user, client_ip="10.94.36.50", user_agent="Firefox")

    row = db_session.query(OperationsHandoffCode).one()
    assert row.employee_id == user.employee_id
    assert row.user_id == user.id
    assert row.created_ip == "10.94.36.50"
    assert row.created_user_agent == "Firefox"
    assert row.redeemed_at is None


def test_two_codes_are_never_the_same(db_session):
    user = _user(db_session)

    codes = {handoff.issue_handoff_code(db_session, user)[0] for _ in range(20)}

    assert len(codes) == 20


# ------------------------------------------------------------------ redeeming --


def test_a_valid_code_returns_its_user(db_session):
    user = _user(db_session)
    code, _ = handoff.issue_handoff_code(db_session, user)

    redeemed = handoff.redeem_handoff_code(db_session, code)

    assert redeemed is not None
    assert redeemed.employee_id == user.employee_id


def test_a_code_is_single_use(db_session):
    user = _user(db_session)
    code, _ = handoff.issue_handoff_code(db_session, user)

    assert handoff.redeem_handoff_code(db_session, code) is not None
    assert handoff.redeem_handoff_code(db_session, code) is None


def test_redemption_is_recorded_rather_than_deleted(db_session):
    """A handoff is an authentication event; deleting the evidence on use leaves no trail."""
    user = _user(db_session)
    code, _ = handoff.issue_handoff_code(db_session, user)

    handoff.redeem_handoff_code(db_session, code)

    row = db_session.query(OperationsHandoffCode).one()
    assert row.redeemed_at is not None


def test_an_expired_code_is_refused(db_session):
    user = _user(db_session)
    code, _ = handoff.issue_handoff_code(db_session, user)
    # Age the whole row rather than only its expiry: expires_at must stay after created_at
    # (chk_operations_handoff_ttl), so a row that expired in the past was also created in the
    # past. Pushing only expires_at backwards would describe a record that cannot exist.
    row = db_session.query(OperationsHandoffCode).one()
    row.created_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()

    assert handoff.redeem_handoff_code(db_session, code) is None


def test_an_unknown_code_is_refused(db_session):
    _user(db_session)

    assert handoff.redeem_handoff_code(db_session, "not-a-real-code") is None


def test_a_code_for_a_deactivated_account_is_refused_and_still_spent(db_session):
    user = _user(db_session)
    code, _ = handoff.issue_handoff_code(db_session, user)
    user.is_active = False
    db_session.commit()

    assert handoff.redeem_handoff_code(db_session, code) is None
    # Spent either way - it is not handed back for another attempt.
    assert db_session.query(OperationsHandoffCode).one().redeemed_at is not None


def test_guessing_a_near_miss_does_not_work(db_session):
    user = _user(db_session)
    code, _ = handoff.issue_handoff_code(db_session, user)

    assert handoff.redeem_handoff_code(db_session, code[:-1]) is None
    assert handoff.redeem_handoff_code(db_session, code + "x") is None
    assert handoff.redeem_handoff_code(db_session, code.upper()) is None or code.upper() == code


# ------------------------------------------------------------------ housekeeping --


def test_old_rows_can_be_purged_without_touching_recent_ones(db_session):
    user = _user(db_session)
    handoff.issue_handoff_code(db_session, user)
    old = db_session.query(OperationsHandoffCode).one()
    old.created_at = datetime.now(timezone.utc) - timedelta(days=40)
    db_session.commit()
    handoff.issue_handoff_code(db_session, user)

    removed = handoff.purge_expired(db_session, older_than_days=30)

    assert removed == 1
    assert db_session.query(OperationsHandoffCode).count() == 1
