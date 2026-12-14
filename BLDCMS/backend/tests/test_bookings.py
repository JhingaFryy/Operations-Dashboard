"""Technician booking dispatch - POST /bookings and GET /booking-defect-types (app/api/booking.py).

Follows this suite's established pattern (see tests/test_shed_visit_active.py): in-memory SQLite
via Base.metadata.create_all, route/service functions called directly rather than through
FastAPI's TestClient, and httpx monkeypatched - never called for real.

The booking target is the Loco Master node the technician selected (equipment_node_id on the
request), relayed unchanged - never derived from the checksheet's BL-DCMS equipment.
"""

from datetime import datetime, timezone

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.booking import create_booking as create_booking_route
from app.api.booking import list_booking_defect_types as list_defect_types_route
from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate  # noqa: F401 - registers table
from app.models.checksheet_template_applicability import (  # noqa: F401
    ChecksheetTemplateApplicability,
)
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section  # noqa: F401
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.booking import BookingCreateRequest
from app.services import booking_service
from app.services import operations_dashboard_client as client_module

BASE_URL = "http://127.0.0.1:8321"
API_KEY = "test-operations-internal-key-not-for-production"
CLIENT_BOOKING_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"
PATCHED_NODE_ID = 1843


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
    if base_url is None:
        monkeypatch.delenv("OPERATIONS_DASHBOARD_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", base_url)
    if api_key is None:
        monkeypatch.delenv("OPERATIONS_INTERNAL_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", api_key)
    monkeypatch.delenv("OPERATIONS_DASHBOARD_TIMEOUT_SECONDS", raising=False)


class _FakeResponse:
    def __init__(self, status_code, json_body=None):
        self.status_code = status_code
        self._json_body = json_body
        self.text = "not-json"

    def json(self):
        if self._json_body is None:
            raise ValueError("no JSON body")
        return self._json_body


def _make_user(db_session, employee_id="TEC1", mobile="9000000001", user_id=None):
    user = User(
        id=user_id,
        employee_id=employee_id,
        name="Technician One",
        mobile=mobile,
        email=f"{employee_id.lower()}@example.com",
        password_hash="x",
        role="Technician",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_checksheet(
    db_session,
    technician_mobile="9000000001",
    status="SUBMITTED",
    shed_visit_id=55,
    workflow_stage_type="TEST_BEFORE",
    equipment_id=7,
    submitted_by=None,
):
    checksheet = ChecksheetHeader(
        locomotive_id=1,
        section_id=1,
        equipment_id=equipment_id,
        template_id=1,
        technician_mobile=technician_mobile,
        shed_visit_id=shed_visit_id,
        schedule_family="MINOR" if shed_visit_id is not None else None,
        schedule_variant="IA" if shed_visit_id is not None else None,
        workflow_stage_type=workflow_stage_type if shed_visit_id is not None else None,
        status=status,
        submitted_by=submitted_by,
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(checksheet)
    db_session.commit()
    db_session.refresh(checksheet)
    return checksheet


def _request(checksheet_id, **overrides):
    body = {
        "client_booking_id": CLIENT_BOOKING_ID,
        "checksheet_id": checksheet_id,
        "remarks": "Blower bearing noisy",
        "defect_type_id": 3,
        "equipment_node_id": PATCHED_NODE_ID,
    }
    body.update(overrides)
    return BookingCreateRequest(**body)


def _detail(exc_info):
    return exc_info.value.detail


# ============================================================== the booking target ==========


def test_booking_target_is_the_technicians_loco_master_node(db_session, monkeypatch):
    """The node the technician chose from the Loco Master hierarchy is relayed unchanged; the
    checksheet's own BL-DCMS equipment id (7 here) is never used in its place."""
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, equipment_id=7)
    captured = {}
    _stub_dashboard_ok(monkeypatch, captured)

    create_booking_route(_request(checksheet.id, equipment_node_id=4321), db=db_session, current_user=user)

    assert captured["json"]["equipment_node_id"] == 4321
    assert "bldcms_equipment_id" not in captured["json"]


@pytest.mark.parametrize("bad", [None, 0, -5])
def test_a_booking_target_is_required(bad):
    body = {"client_booking_id": "abc", "checksheet_id": 1, "remarks": "x", "defect_type_id": 1}
    if bad is not None:
        body["equipment_node_id"] = bad
    with pytest.raises(Exception):
        BookingCreateRequest(**body)


# ============================================================ checksheet status gating =========


@pytest.mark.parametrize("status_value", ["SUBMITTED", "UNDER_REVIEW", "APPROVED"])
def test_dispatchable_statuses_pass_the_status_gate(db_session, monkeypatch, status_value):
    """A successful relay proves the status gate let the request through."""
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, status=status_value)

    _stub_dashboard_ok(monkeypatch, {})
    result = create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert result.booking_id == 12


@pytest.mark.parametrize("status_value", ["DRAFT", "REJECTED"])
def test_draft_and_rejected_are_refused(db_session, monkeypatch, status_value):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, status=status_value)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert exc_info.value.status_code == 409
    assert _detail(exc_info)["code"] == "CHECKSHEET_NOT_SUBMITTED"


def test_status_gate_is_enforced_even_if_the_client_dispatches_out_of_order(
    db_session, monkeypatch
):
    """The backend never trusts the Android app's own ordering: a DRAFT checksheet is refused even
    when the client sends a fully-formed, otherwise-valid request."""
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, status="DRAFT")

    def _explode(*args, **kwargs):  # pragma: no cover
        raise AssertionError("nothing may be dispatched for a DRAFT checksheet")

    monkeypatch.setattr(httpx, "post", _explode)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(
            _request(checksheet.id, shed_visit_id=55, booking_source="TEST_BEFORE"),
            db=db_session,
            current_user=user,
        )

    assert _detail(exc_info)["code"] == "CHECKSHEET_NOT_SUBMITTED"


# ================================================================ ownership and context ========


def test_unknown_checksheet_404(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(999999), db=db_session, current_user=user)

    assert exc_info.value.status_code == 404
    assert _detail(exc_info)["code"] == "CHECKSHEET_NOT_FOUND"


def test_another_technicians_checksheet_is_refused(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session, employee_id="TEC1", mobile="9000000001")
    checksheet = _make_checksheet(db_session, technician_mobile="9999999999")

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert exc_info.value.status_code == 403
    assert _detail(exc_info)["code"] == "CHECKSHEET_NOT_OWNED"


def test_submitter_may_dispatch_even_without_a_mobile_match(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session, employee_id="TEC1", mobile="9000000001")
    checksheet = _make_checksheet(
        db_session, technician_mobile="9999999999", submitted_by=user.id
    )

    _stub_dashboard_ok(monkeypatch, {})
    result = create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert result.booking_id == 12


def test_mismatched_shed_visit_id_is_refused(db_session, monkeypatch):
    """The client's claimed shed_visit_id is never allowed to override the checksheet's own."""
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, shed_visit_id=55)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(
            _request(checksheet.id, shed_visit_id=999), db=db_session, current_user=user
        )

    assert exc_info.value.status_code == 409
    assert _detail(exc_info)["code"] == "CHECKSHEET_CONTEXT_MISMATCH"


def test_matching_shed_visit_id_is_accepted(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, shed_visit_id=55)

    _stub_dashboard_ok(monkeypatch, {})
    result = create_booking_route(
        _request(checksheet.id, shed_visit_id=55), db=db_session, current_user=user
    )

    assert result.booking_id == 12


def test_non_integrated_checksheet_is_refused(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, shed_visit_id=None)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert _detail(exc_info)["code"] == "CHECKSHEET_NOT_INTEGRATED"


def test_mismatched_equipment_context_is_refused(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, equipment_id=7)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(
            _request(checksheet.id, bldcms_equipment_id=99), db=db_session, current_user=user
        )

    assert _detail(exc_info)["code"] == "CHECKSHEET_CONTEXT_MISMATCH"


# ==================================================================== booking source ===========


@pytest.mark.parametrize(
    "stage_type,expected_source", [("TEST_BEFORE", "TEST_BEFORE"), ("TEST_AFTER", "TEST_AFTER")]
)
def test_source_is_derived_from_the_checksheet(
    db_session, monkeypatch, stage_type, expected_source
):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, workflow_stage_type=stage_type)

    captured = {}

    def _fake_post(url, headers=None, json=None, timeout=None):
        captured["json"] = json
        return _FakeResponse(
            200,
            {
                "booking_id": 12,
                "client_booking_id": CLIENT_BOOKING_ID,
                "status": "OPEN",
                "booking_source": expected_source,
                "equipment_node_id": PATCHED_NODE_ID,
                "section_codes": ["M4-HR"],
                "created": True,
                "section_assignments_created": 1,
            },
        )

    monkeypatch.setattr(httpx, "post", _fake_post)

    result = create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert captured["json"]["booking_source"] == expected_source
    assert result.booking_source == expected_source


def test_schedule_inspection_checksheets_cannot_raise_a_booking(db_session, monkeypatch):
    """SCHEDULE_INSPECTION is the Minor workflow's own inspection stage, NOT a Trip Inspection."""
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, workflow_stage_type="SCHEDULE_INSPECTION")

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert _detail(exc_info)["code"] == "CHECKSHEET_NOT_BOOKABLE"


def test_client_supplied_source_that_disagrees_is_refused(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, workflow_stage_type="TEST_BEFORE")

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(
            _request(checksheet.id, booking_source="TEST_AFTER"),
            db=db_session,
            current_user=user,
        )

    assert _detail(exc_info)["code"] == "INVALID_BOOKING_SOURCE"


# ============================================================ the outbound call itself ==========


def _stub_dashboard_ok(monkeypatch, captured, body=None):
    def _fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return _FakeResponse(
            200,
            body
            or {
                "booking_id": 12,
                "client_booking_id": CLIENT_BOOKING_ID,
                "status": "OPEN",
                "booking_source": "TEST_BEFORE",
                "equipment_node_id": PATCHED_NODE_ID,
                "section_codes": ["M4-HR"],
                "created": True,
                "section_assignments_created": 1,
            },
        )

    monkeypatch.setattr(httpx, "post", _fake_post)


def test_internal_key_is_attached_server_side(db_session, monkeypatch):
    """The single most important security property of this endpoint: the internal API key is read
    from THIS process's environment and attached to the outbound call. It is never accepted from,
    nor echoed back to, the Android client."""
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    captured = {}
    _stub_dashboard_ok(monkeypatch, captured)

    result = create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert captured["headers"]["X-Internal-API-Key"] == API_KEY
    assert captured["url"] == f"{BASE_URL}/api/internal/bookings"
    # And nothing key-shaped comes back out to the client.
    assert API_KEY not in result.model_dump_json()


def test_client_booking_id_is_relayed_unchanged(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    captured = {}
    _stub_dashboard_ok(monkeypatch, captured)

    result = create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert captured["json"]["client_booking_id"] == CLIENT_BOOKING_ID
    assert result.client_booking_id == CLIENT_BOOKING_ID


def test_identity_and_context_are_taken_from_the_server_not_the_body(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session, employee_id="TEC1", mobile="9000000001")
    checksheet = _make_checksheet(db_session, shed_visit_id=55)
    captured = {}
    _stub_dashboard_ok(monkeypatch, captured)

    create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert captured["json"]["technician_employee_id"] == "TEC1"
    assert captured["json"]["shed_visit_id"] == 55
    assert captured["json"]["checksheet_id"] == checksheet.id
    # BL-DCMS never sends a section, a routing hint, or its own equipment id as the node id.
    assert "section_codes" not in captured["json"]
    assert "section_id" not in captured["json"]
    assert captured["json"]["equipment_node_id"] == PATCHED_NODE_ID


def test_successful_creation_is_reported(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    _stub_dashboard_ok(monkeypatch, {})

    result = create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert result.booking_id == 12
    assert result.status == "OPEN"
    assert result.section_codes == ["M4-HR"]
    assert result.created is True


def test_idempotent_retry_is_reported_as_success(db_session, monkeypatch):
    """Dashboard matching an existing booking is a SUCCESS for the client, never an error - the
    earlier attempt did land, whatever the device observed."""
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    _stub_dashboard_ok(
        monkeypatch,
        {},
        body={
            "booking_id": 12,
            "client_booking_id": CLIENT_BOOKING_ID,
            "status": "IN_PROGRESS",
            "booking_source": "TEST_BEFORE",
            "equipment_node_id": PATCHED_NODE_ID,
            "section_codes": ["M4-HR"],
            "created": False,
            "section_assignments_created": 0,
        },
    )

    result = create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert result.created is False
    assert result.booking_id == 12


# ============================================================== upstream error translation =====


def _stub_dashboard_error(monkeypatch, status_code, code=None):
    body = {"detail": {"code": code, "message": "upstream internals"}} if code else {"detail": "x"}

    def _fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse(status_code, body)

    monkeypatch.setattr(httpx, "post", _fake_post)


def test_no_section_mapping_is_translated_cleanly(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    _stub_dashboard_error(monkeypatch, 422, "NO_SECTION_MAPPING")

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    detail = _detail(exc_info)
    assert detail["code"] == "NO_SECTION_MAPPING"
    assert "not mapped to any section" in detail["message"]
    assert "upstream internals" not in detail["message"]


def test_idempotency_conflict_is_translated_cleanly(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    _stub_dashboard_error(monkeypatch, 409, "IDEMPOTENCY_CONFLICT")

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert exc_info.value.status_code == 409
    assert _detail(exc_info)["code"] == "IDEMPOTENCY_CONFLICT"


def test_visit_closed_is_translated_cleanly(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    _stub_dashboard_error(monkeypatch, 409, "VISIT_CLOSED")

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert _detail(exc_info)["code"] == "VISIT_CLOSED"


def test_unrecognised_refusal_is_reported_as_a_refusal(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    _stub_dashboard_error(monkeypatch, 400, "SOMETHING_NEW")

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert _detail(exc_info)["code"] == "OPERATIONS_DASHBOARD_REJECTED"


def test_dashboard_unreachable_is_a_controlled_502(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)

    def _fake_post(url, headers=None, json=None, timeout=None):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "post", _fake_post)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert exc_info.value.status_code == 502
    assert _detail(exc_info)["code"] == "OPERATIONS_DASHBOARD_UNAVAILABLE"
    assert "can be sent again" in _detail(exc_info)["message"]


def test_dashboard_500_is_a_controlled_502(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    _stub_dashboard_error(monkeypatch, 500)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert _detail(exc_info)["code"] == "OPERATIONS_DASHBOARD_UNAVAILABLE"


def test_integration_not_configured_is_a_controlled_502(db_session, monkeypatch):
    _configure(monkeypatch, api_key=None)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert _detail(exc_info)["code"] == "OPERATIONS_DASHBOARD_UNAVAILABLE"


def test_malformed_dashboard_response_is_a_controlled_502(db_session, monkeypatch):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)

    def _fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse(200, {"unexpected": "shape"})

    monkeypatch.setattr(httpx, "post", _fake_post)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert _detail(exc_info)["code"] == "OPERATIONS_DASHBOARD_UNAVAILABLE"


# ================================================================= request validation ==========


def test_blank_client_booking_id_is_rejected():
    with pytest.raises(Exception):
        BookingCreateRequest(
            client_booking_id="   ", checksheet_id=1, remarks="x", defect_type_id=1, equipment_node_id=1
        )


def test_blank_remarks_are_rejected():
    with pytest.raises(Exception):
        BookingCreateRequest(
            client_booking_id="abc", checksheet_id=1, remarks="   ", defect_type_id=1, equipment_node_id=1
        )


def test_over_long_client_booking_id_is_rejected():
    with pytest.raises(Exception):
        BookingCreateRequest(
            client_booking_id="x" * 65, checksheet_id=1, remarks="y", defect_type_id=1, equipment_node_id=1
        )


def test_request_schema_has_no_credential_field():
    """The Android app must never be asked for, and must never be able to supply, an internal key
    or any other service credential."""
    fields = set(BookingCreateRequest.model_fields)
    for forbidden in ("api_key", "internal_api_key", "x_internal_api_key", "token", "secret"):
        assert forbidden not in fields


# ============================================================ defect-type read proxy ===========


def test_defect_types_are_fetched_with_the_internal_key(monkeypatch):
    _configure(monkeypatch)
    captured = {}

    def _fake_get(url, headers=None, params=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        return _FakeResponse(
            200,
            [
                {"id": 1, "code": "MECHANICAL", "name": "Mechanical"},
                {"id": 2, "code": "ELECTRICAL", "name": "Electrical"},
            ],
        )

    monkeypatch.setattr(httpx, "get", _fake_get)

    result = list_defect_types_route(current_user=None)

    assert captured["url"] == f"{BASE_URL}/api/internal/booking-defect-types"
    assert captured["headers"]["X-Internal-API-Key"] == API_KEY
    assert [d.code for d in result] == ["MECHANICAL", "ELECTRICAL"]


def test_defect_types_expose_only_id_code_name(monkeypatch):
    _configure(monkeypatch)

    def _fake_get(url, headers=None, params=None, timeout=None):
        return _FakeResponse(
            200,
            [{"id": 1, "code": "MECHANICAL", "name": "Mechanical", "is_active": True, "sort_order": 3}],
        )

    monkeypatch.setattr(httpx, "get", _fake_get)

    item = list_defect_types_route(current_user=None)[0]

    assert set(item.model_dump()) == {"id", "code", "name"}


def test_defect_types_unavailable_is_a_502_never_an_empty_list(monkeypatch):
    _configure(monkeypatch)

    def _fake_get(url, headers=None, params=None, timeout=None):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "get", _fake_get)

    with pytest.raises(HTTPException) as exc_info:
        list_defect_types_route(current_user=None)

    assert exc_info.value.status_code == 502
    assert _detail(exc_info)["code"] == "OPERATIONS_DASHBOARD_UNAVAILABLE"


def test_empty_defect_type_list_is_a_legitimate_answer(monkeypatch):
    _configure(monkeypatch)

    def _fake_get(url, headers=None, params=None, timeout=None):
        return _FakeResponse(200, [])

    monkeypatch.setattr(httpx, "get", _fake_get)

    assert list_defect_types_route(current_user=None) == []


def test_client_module_never_logs_or_returns_the_key(monkeypatch):
    """Regression guard on the client helper itself: whatever happens, the key must not appear in
    the exception surfaced upward."""
    _configure(monkeypatch)

    def _fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse(403, {"detail": "nope"})

    monkeypatch.setattr(httpx, "post", _fake_post)

    with pytest.raises(client_module.OperationsDashboardRejectedError) as exc_info:
        client_module.create_booking({"client_booking_id": "x"})

    assert API_KEY not in str(exc_info.value)


# =========================================== Android never holds an internal key (HTTP level) ==


def _http_client(db_session):
    """A real TestClient over the whole app, with only the DB dependency overridden - so the
    genuine JWT dependency chain runs. Used for the auth-boundary assertions below, where calling
    the route function directly would bypass the very thing under test."""
    from fastapi.testclient import TestClient

    from app.database.database import get_db
    from main import app

    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture()
def http_client(db_session):
    yield from _http_client(db_session)


def test_no_jwt_is_rejected(http_client, db_session):
    resp = http_client.post("/bookings", json={
        "client_booking_id": CLIENT_BOOKING_ID, "checksheet_id": 1,
        "remarks": "x", "defect_type_id": 1,
    })
    assert resp.status_code in (401, 403)


def test_an_internal_key_header_is_not_a_substitute_for_a_jwt(http_client, db_session, monkeypatch):
    """The Android app is never given an internal key, and presenting one here must buy nothing:
    these routes are gated on the technician JWT alone. A caller sending a (real or fabricated)
    X-Internal-API-Key instead of a token is rejected exactly like any other anonymous caller."""
    _configure(monkeypatch)

    resp = http_client.post(
        "/bookings",
        headers={"X-Internal-API-Key": API_KEY},
        json={
            "client_booking_id": CLIENT_BOOKING_ID, "checksheet_id": 1,
            "remarks": "x", "defect_type_id": 1,
        },
    )

    assert resp.status_code in (401, 403)


def test_defect_types_also_require_a_jwt_not_an_internal_key(http_client, db_session, monkeypatch):
    _configure(monkeypatch)

    resp = http_client.get("/booking-defect-types", headers={"X-Internal-API-Key": API_KEY})

    assert resp.status_code in (401, 403)


# ======================================== booking ownership + booking-target selection ==========


@pytest.mark.parametrize("code", ["BOOKING_ORIGIN_NOT_ALLOWED", "CHECKSHEET_LINK_REQUIRED", "STAGE_NOT_ON_VISIT"])
def test_dashboard_origin_refusals_are_translated_cleanly(db_session, monkeypatch, code):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session)
    _stub_dashboard_error(monkeypatch, 409 if code != "CHECKSHEET_LINK_REQUIRED" else 422, code)

    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)

    assert exc_info.value.status_code == 409
    assert _detail(exc_info)["code"] == code
    assert "upstream internals" not in _detail(exc_info)["message"]


@pytest.mark.parametrize("stage", ["SCHEDULE_INSPECTION"])
def test_minor_inspection_checksheet_booking_never_reaches_the_dashboard(db_session, monkeypatch, stage):
    _configure(monkeypatch)
    user = _make_user(db_session)
    checksheet = _make_checksheet(db_session, workflow_stage_type=stage)

    def _explode(*args, **kwargs):  # pragma: no cover
        raise AssertionError("a Minor Inspection booking must never be relayed")

    monkeypatch.setattr(httpx, "post", _explode)
    with pytest.raises(HTTPException) as exc_info:
        create_booking_route(_request(checksheet.id), db=db_session, current_user=user)
    assert _detail(exc_info)["code"] == "CHECKSHEET_NOT_BOOKABLE"


def _loco(db_session, loco_id=1, loco_number="30476", technology="3_PHASE", loco_model="WAP-7"):
    loco = Locomotive(id=loco_id, loco_number=loco_number, loco_model=loco_model,
                      technology=technology, is_active=True)
    db_session.add(loco)
    db_session.commit()
    return loco


@pytest.mark.parametrize("technology,family", [("3_PHASE", "3PHASE"), ("CONVENTIONAL", "CONVENTIONAL")])
def test_the_equipment_family_is_derived_from_the_locomotives_technology(
    db_session, monkeypatch, technology, family
):
    """The technician never chooses a technology: the locomotive on the checksheet decides which Loco
    Master family may be browsed, at the root AND at every deeper level."""
    from app.api import booking as booking_api

    _configure(monkeypatch)
    loco = _loco(db_session, technology=technology)
    calls = []

    def _fake_get(url, headers=None, params=None, timeout=None):
        calls.append((url, params))
        return _FakeResponse(200, [])

    monkeypatch.setattr(httpx, "get", _fake_get)
    user = User(id=5, employee_id="TEC1", role="Technician", is_active=True)

    booking_api.list_booking_equipment_nodes(locomotive_id=loco.id, parent_id=None, db=db_session, current_user=user)
    booking_api.list_booking_equipment_nodes(locomotive_id=loco.id, parent_id=207, db=db_session, current_user=user)
    booking_api.search_booking_equipment_nodes(q="conv", locomotive_id=loco.id, db=db_session, current_user=user)

    assert [c[0] for c in calls] == [
        f"{BASE_URL}/api/internal/equipment/nodes",
        f"{BASE_URL}/api/internal/equipment/nodes",
        f"{BASE_URL}/api/internal/equipment/nodes/search",
    ]
    assert calls[0][1] == {"family": family}                       # roots of the allowed family
    assert calls[1][1] == {"family": family, "parent_id": 207}     # the filter follows the cascade down
    assert calls[2][1] == {"q": "conv", "family": family}          # and search cannot leave it


def test_the_client_cannot_choose_the_equipment_family(db_session):
    """There is no `family` (or technology) parameter to send: an outdated or malicious client has no
    way to ask for the other technology's equipment."""
    import inspect

    from app.api import booking as booking_api

    for endpoint in (booking_api.list_booking_equipment_nodes, booking_api.search_booking_equipment_nodes):
        params = set(inspect.signature(endpoint).parameters)
        assert "family" not in params and "technology" not in params
        assert "locomotive_id" in params


def test_an_unknown_locomotive_or_unmapped_technology_is_refused_without_calling_dashboard(
    db_session, monkeypatch
):
    from app.api import booking as booking_api

    _configure(monkeypatch)

    def _explode(*args, **kwargs):  # pragma: no cover
        raise AssertionError("no equipment may be listed without a resolved family")

    monkeypatch.setattr(httpx, "get", _explode)
    user = User(id=5, employee_id="TEC1", role="Technician", is_active=True)

    with pytest.raises(HTTPException) as exc_info:
        booking_api.list_booking_equipment_nodes(locomotive_id=4242, parent_id=None, db=db_session, current_user=user)
    assert exc_info.value.status_code == 404
    assert _detail(exc_info)["code"] == "LOCOMOTIVE_NOT_FOUND"

    odd = _loco(db_session, loco_id=9, loco_number="99999", technology="DUAL_MODE")
    with pytest.raises(HTTPException) as exc_info:
        booking_api.list_booking_equipment_nodes(locomotive_id=odd.id, parent_id=None, db=db_session, current_user=user)
    assert exc_info.value.status_code == 422
    assert _detail(exc_info)["code"] == "EQUIPMENT_FAMILY_UNRESOLVED"


def test_a_parent_from_another_family_is_reported_as_a_family_mismatch(db_session, monkeypatch):
    """Loco Master itself refuses `parent_id does not belong to family_id`; the technician is told so
    in their own words rather than seeing a generic failure."""
    from app.api import booking as booking_api

    _configure(monkeypatch)
    loco = _loco(db_session, technology="3_PHASE")
    monkeypatch.setattr(
        httpx, "get",
        lambda *a, **kw: _FakeResponse(422, {"detail": {"code": "VALIDATION", "message": "parent_id does not belong to family_id"}}),
    )
    user = User(id=5, employee_id="TEC1", role="Technician", is_active=True)

    with pytest.raises(HTTPException) as exc_info:
        booking_api.list_booking_equipment_nodes(locomotive_id=loco.id, parent_id=3958, db=db_session, current_user=user)

    assert exc_info.value.status_code == 422
    assert _detail(exc_info)["code"] == "EQUIPMENT_FAMILY_MISMATCH"


def test_booking_equipment_unavailable_is_a_502_never_an_empty_tree(db_session, monkeypatch):
    from app.api import booking as booking_api

    _configure(monkeypatch)
    loco = _loco(db_session)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectError("refused")))
    with pytest.raises(HTTPException) as exc_info:
        booking_api.list_booking_equipment_nodes(
            locomotive_id=loco.id, parent_id=None, db=db_session,
            current_user=User(id=5, employee_id="TEC1", role="Technician"),
        )
    assert exc_info.value.status_code == 502


def test_operations_dashboard_can_read_a_locomotives_authoritative_technology(db_session):
    """The one new internal read: Dashboard asks BL-DCMS for technology instead of re-deriving it."""
    from app.api.integration import get_locomotive_identity

    _loco(db_session, loco_number="30476", technology="3_PHASE", loco_model="WAP-7")

    body = get_locomotive_identity(loco_number="30476", db=db_session)
    assert (body.loco_number, body.technology, body.loco_model) == ("30476", "3_PHASE", "WAP-7")

    with pytest.raises(HTTPException) as exc_info:
        get_locomotive_identity(loco_number="00000", db=db_session)
    assert exc_info.value.status_code == 404
