"""BL-DCMS Integration Phase 5B.4C: tests for GET /shed-visits/active - the human-authenticated
counterpart of Operations Dashboard's internal GET /api/internal/shed-visits/active.

Follows this suite's established pattern (see tests/test_checksheet_visit_integration.py and
tests/test_integration_applicability.py): in-memory SQLite via Base.metadata.create_all, route/
dependency/service functions called directly rather than through FastAPI's TestClient. httpx is
monkeypatched, never called for real - see tests/test_operations_dashboard_client.py.
"""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.shed_visit import get_active_shed_visits
from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401 - registers table
from app.models.checksheet_template import ChecksheetTemplate  # noqa: F401
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section  # noqa: F401
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession
from app.security.dependencies import get_current_active_user, get_current_user
from app.security.jwt import create_access_token
from app.services import operations_dashboard_client as client_module
from app.services.operations_dashboard_client import OperationsDashboardIntegrationError
from app.services.shed_visit_service import list_active_shed_visits

BASE_URL = "http://127.0.0.1:8321"
API_KEY = "test-operations-internal-key-not-for-production"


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


def _configure(monkeypatch, base_url=BASE_URL, api_key=API_KEY):
    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", base_url) if base_url is not None else monkeypatch.delenv(
        "OPERATIONS_DASHBOARD_BASE_URL", raising=False
    )
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", api_key) if api_key is not None else monkeypatch.delenv(
        "OPERATIONS_INTERNAL_API_KEY", raising=False
    )
    monkeypatch.delenv("OPERATIONS_DASHBOARD_TIMEOUT_SECONDS", raising=False)


class _FakeResponse:
    def __init__(self, status_code, json_body=None, text="not-json"):
        self.status_code = status_code
        self._json_body = json_body
        self.text = text

    def json(self):
        if self._json_body is None:
            raise ValueError("no JSON body")
        return self._json_body


def _make_user(db_session, employee_id="TEC1", is_active=True):
    user = User(
        employee_id=employee_id,
        name="Test User",
        mobile=f"9{employee_id[-9:].zfill(9)}",
        email=f"{employee_id.lower()}@example.com",
        password_hash="x",
        role="Technician",
        is_active=is_active,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_session_and_token(db_session, user):
    session = UserSession(
        user_id=user.id,
        jti="jti-1",
        device_type="WEB",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db_session.add(session)
    db_session.commit()
    token = create_access_token({"sub": user.employee_id, "jti": "jti-1"})
    return token


def _make_locomotive(db_session, loco_number="39126", loco_model="WAG9HC", technology="3_PHASE"):
    loco = Locomotive(loco_number=loco_number, loco_model=loco_model, technology=technology, is_active=True)
    db_session.add(loco)
    db_session.commit()
    return loco


def _sample_visit(**overrides):
    visit = {
        "shed_visit_id": 501,
        "loco_number": "39126",
        "schedule_family": "MINOR",
        "schedule_variant": "IA",
        "status": "IN_PROGRESS",
        "arrival_at": "2026-09-04T10:00:00+00:00",
    }
    visit.update(overrides)
    return visit


# --------------------------------------------------------------------- auth: get_current_active_user --


def test_missing_or_invalid_jwt_is_rejected_with_401(db_session):
    bad_credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="not-a-real-token")

    with pytest.raises(HTTPException) as exc_info:
        get_current_user(credentials=bad_credentials, db=db_session)

    assert exc_info.value.status_code == 401


def test_inactive_user_is_rejected_with_401(db_session):
    user = _make_user(db_session, is_active=False)
    token = _make_session_and_token(db_session, user)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

    active_user = get_current_user(credentials=credentials, db=db_session)  # session/token itself is valid
    with pytest.raises(HTTPException) as exc_info:
        get_current_active_user(current_user=active_user)

    assert exc_info.value.status_code == 401


def test_active_user_passes_through(db_session):
    user = _make_user(db_session, is_active=True)
    result = get_current_active_user(current_user=user)
    assert result is user


# --------------------------------------------------------------------------- service: enrichment --


def test_active_visits_enriched_with_local_locomotive(monkeypatch, db_session):
    _make_locomotive(db_session, loco_number="39126", loco_model="WAG9HC", technology="3_PHASE")
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits", lambda schedule_family=None: [_sample_visit()]
    )

    results = list_active_shed_visits(db_session)

    assert len(results) == 1
    item = results[0]
    assert item.shed_visit_id == 501
    assert item.loco_number == "39126"
    assert item.schedule_family == "MINOR"
    assert item.schedule_variant == "IA"
    assert item.status == "IN_PROGRESS"
    assert item.locomotive_type == "WAG9HC"
    assert item.technology == "3_PHASE"


def test_active_visit_with_no_local_locomotive_is_returned_with_null_enrichment(monkeypatch, db_session):
    monkeypatch.setattr(
        client_module,
        "fetch_active_shed_visits",
        lambda schedule_family=None: [_sample_visit(loco_number="UNKNOWN99")],
    )

    results = list_active_shed_visits(db_session)

    assert len(results) == 1
    assert results[0].loco_number == "UNKNOWN99"
    assert results[0].locomotive_type is None
    assert results[0].technology is None


def test_schedule_family_filter_applied_locally_as_backstop(monkeypatch, db_session):
    # Simulate a Dashboard response that ignored the filter (returns both families) to prove
    # BL-DCMS's own local backstop filter (app/services/shed_visit_service.py) still narrows it.
    monkeypatch.setattr(
        client_module,
        "fetch_active_shed_visits",
        lambda schedule_family=None: [
            _sample_visit(shed_visit_id=501, schedule_family="MINOR"),
            _sample_visit(shed_visit_id=502, schedule_family="MAJOR"),
        ],
    )

    results = list_active_shed_visits(db_session, schedule_family="MINOR")

    assert [r.shed_visit_id for r in results] == [501]


def test_dashboard_integration_error_propagates_not_swallowed(monkeypatch, db_session):
    def _raise(**kwargs):
        raise OperationsDashboardIntegrationError("boom")

    monkeypatch.setattr(client_module, "fetch_active_shed_visits", _raise)

    with pytest.raises(OperationsDashboardIntegrationError):
        list_active_shed_visits(db_session)


# --------------------------------------------------------------------------------- route handler --


def test_endpoint_returns_active_visits_for_authenticated_user(monkeypatch, db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits", lambda schedule_family=None: [_sample_visit()]
    )

    result = get_active_shed_visits(schedule_family=None, db=db_session, current_user=user)

    assert len(result) == 1
    assert result[0].shed_visit_id == 501
    assert result[0].loco_number == "39126"
    assert result[0].schedule_family == "MINOR"
    assert result[0].schedule_variant == "IA"
    assert result[0].status == "IN_PROGRESS"
    assert result[0].arrival_at is not None


def test_endpoint_raises_502_when_dashboard_unreachable(monkeypatch, db_session):
    user = _make_user(db_session)

    def _raise(**kwargs):
        raise OperationsDashboardIntegrationError("Could not reach Operations Dashboard")

    monkeypatch.setattr(client_module, "fetch_active_shed_visits", _raise)

    with pytest.raises(HTTPException) as exc_info:
        get_active_shed_visits(schedule_family=None, db=db_session, current_user=user)

    assert exc_info.value.status_code == 502
    # Never surface the raw upstream failure/API key - a generic, safe detail only.
    assert API_KEY not in str(exc_info.value.detail)


def test_endpoint_error_response_never_contains_the_internal_api_key(monkeypatch, db_session):
    user = _make_user(db_session)
    _configure(monkeypatch)

    monkeypatch.setattr(httpx, "get", lambda *a, **kw: _FakeResponse(500))

    with pytest.raises(HTTPException) as exc_info:
        get_active_shed_visits(schedule_family=None, db=db_session, current_user=user)

    assert exc_info.value.status_code == 502
    assert API_KEY not in str(exc_info.value.detail)


def test_endpoint_success_response_never_contains_the_internal_api_key(monkeypatch, db_session):
    user = _make_user(db_session)
    _make_locomotive(db_session)
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits", lambda schedule_family=None: [_sample_visit()]
    )

    result = get_active_shed_visits(schedule_family=None, db=db_session, current_user=user)
    serialized = "".join(item.model_dump_json() for item in result)
    assert API_KEY not in serialized
