"""BL-DCMS's Shed Visit History proxy.

  * Scope is decided from the authenticated BL-DCMS user and sent to Operations Dashboard; the
    browser cannot widen it. Technicians are refused.
  * Checksheets are composed from BL-DCMS's own tables, scoped the same way, annotated with the
    work package flags - which are never forwarded to the browser.
  * Operations Dashboard refusals are relayed with their status; transport failures are 502.
In-memory SQLite and monkeypatched Operations Dashboard calls only - no network.
"""

from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import shed_visit_history as proxy
from app.database.base import Base
from app.database.database import get_db
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.security.dependencies import get_current_user
from app.services import operations_dashboard_client, signed_document_service
from app.services.operations_dashboard_client import (
    OperationsDashboardIntegrationError,
    OperationsDashboardRequestRejected,
)

VISIT = 101
BASE = "/admin/shed-visit-history"


def _od_detail():
    return {
        "visit": {"shed_visit_id": VISIT, "loco_number": "39015", "checksheet_count": None},
        "timings": {"milestones": [], "spans": []},
        "bookings": [],
        "booking_scope": "ALL_SECTIONS",
        "checksheets": {"available": False, "message": "Checksheets are provided by BL-DCMS directly.", "items": []},
        "events": [],
        "event_log_filter": {"shed_visit_id": VISIT},
        "requirement_flags": [
            {"template_id": 2, "workflow_stage_type": "SCHEDULE_INSPECTION", "section_id": 2, "equipment_id": None,
             "maintenance_type": None, "minor_inspection_equipment_id": None, "is_required": False, "is_active": True},
            {"template_id": 1, "workflow_stage_type": "TEST_BEFORE", "section_id": 1, "equipment_id": None,
             "maintenance_type": None, "minor_inspection_equipment_id": None, "is_required": True, "is_active": True},
        ],
    }


@pytest.fixture()
def world(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    monkeypatch.setattr(signed_document_service, "_storage_root", lambda: tmp_path.resolve())

    db.add_all([Section(id=1, name="M1-HR"), Section(id=2, name="M2-HR")])
    db.add_all([
        Locomotive(id=1, loco_number="39015", loco_model="WAP-7", technology="3_PHASE", is_active=True),
        Locomotive(id=2, loco_number="30476", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
    ])
    for tid, section in ((1, 1), (2, 2), (3, 1)):
        db.add(ChecksheetTemplate(id=tid, template_code=f"T{tid}", version=1, section_id=section,
                                  technology="3_PHASE", template_name=f"Template {tid}", is_active=True))
    users = {}
    for key, role, section, mobile in (
        ("admin", "Admin", None, "9000000001"),
        ("sup_m1", "Supervisor", 1, "9000000002"),
        ("sup_none", "Supervisor", None, "9000000003"),
        ("tech", "Technician", 1, "9000000004"),
    ):
        users[key] = User(employee_id=key.upper(), name=key, mobile=mobile, email=f"{key}@x.test",
                          password_hash="x", role=role, is_active=True, section_id=section)
        db.add(users[key])
    db.commit()

    signed = tmp_path / "checksheet_1_signed.pdf"
    signed.write_bytes(b"%PDF-1.7")
    db.add_all([
        ChecksheetHeader(id=1, locomotive_id=1, section_id=1, template_id=1, technician_mobile="9000000004",
                         status="APPROVED", pdf_path=str(signed), shed_visit_id=VISIT, schedule_family="MINOR",
                         schedule_variant="IA", workflow_stage_type="TEST_BEFORE", approved_by=users["sup_m1"].id,
                         approved_at=datetime(2026, 9, 10, 11)),
        ChecksheetHeader(id=2, locomotive_id=1, section_id=2, template_id=2, technician_mobile="9000000004",
                         status="SUBMITTED", shed_visit_id=VISIT, schedule_family="MINOR", schedule_variant="IA",
                         workflow_stage_type="SCHEDULE_INSPECTION"),
        ChecksheetHeader(id=3, locomotive_id=1, section_id=1, template_id=3, technician_mobile="9000000004",
                         status="DRAFT", shed_visit_id=VISIT, schedule_family="MINOR", schedule_variant="IA",
                         workflow_stage_type="SCHEDULE_INSPECTION"),
        ChecksheetHeader(id=4, locomotive_id=2, section_id=1, template_id=1, technician_mobile="9000000004",
                         status="APPROVED", shed_visit_id=VISIT + 1, schedule_family="MAJOR",
                         schedule_variant="TOH", workflow_stage_type=None),
    ])
    db.commit()
    db.add(DigitalSignature(
        checksheet_id=1, supervisor_id=users["sup_m1"].id, supervisor_name="sup_m1", supervisor_employee_id="SUP_M1",
        certificate_subject="CN=S", certificate_issuer="CN=CA", certificate_serial_number="1",
        certificate_thumbprint="t", certificate_valid_from=datetime(2026, 1, 1),
        certificate_valid_to=datetime(2027, 1, 1), signing_timestamp=datetime(2026, 9, 10, 11, 5),
        signature_hash="h", verification_status="VALID", provider="embridge"))
    db.commit()

    calls = {"list": [], "detail": []}

    def fake_list(params):
        calls["list"].append(params)
        return {"items": [], "total": 0, "page": params["page"], "page_size": params["page_size"],
                "locomotive_details_available": True, "checksheet_counts_available": True}

    def fake_detail(visit_id, scope_section_id, include_raw):
        calls["detail"].append((visit_id, scope_section_id, include_raw))
        return _od_detail()

    monkeypatch.setattr(operations_dashboard_client, "fetch_shed_visit_history", fake_list)
    monkeypatch.setattr(operations_dashboard_client, "fetch_shed_visit_history_detail", fake_detail)

    app = FastAPI()
    app.include_router(proxy.router)
    app.dependency_overrides[get_db] = lambda: db

    def as_user(key):
        app.dependency_overrides[get_current_user] = lambda: users[key]

    yield {"client": TestClient(app), "as_user": as_user, "calls": calls, "tmp": tmp_path, "db": db}
    db.close()


def _get(world, path="", who="admin", **params):
    world["as_user"](who)
    return world["client"].get(BASE + path, params=params, headers={"Authorization": "Bearer x"})


# ------------------------------------------------------------------------------ the list --

def test_admin_lists_every_section_and_filters_are_passed_through(world):
    resp = _get(world, loco_number="390", status="CLOSED", active="false", arrived_from="2026-09-01",
                page=2, page_size=10, section_id=2)
    assert resp.status_code == 200, resp.text
    params = world["calls"]["list"][0]
    assert params["scope_section_id"] is None
    assert (params["loco_number"], params["status"], params["active"]) == ("390", "CLOSED", "false")
    assert params["arrived_from"] == "2026-09-01"
    assert (params["page"], params["page_size"], params["section_id"]) == (2, 10, 2)


def test_a_supervisor_is_scoped_to_their_section_and_cannot_widen_it(world):
    assert _get(world, who="sup_m1").status_code == 200
    assert world["calls"]["list"][0]["scope_section_id"] == 1
    assert _get(world, who="sup_m1", section_id=1).status_code == 200
    assert _get(world, who="sup_m1", section_id=2).status_code == 403
    assert _get(world, who="sup_none").status_code == 403
    assert len(world["calls"]["list"]) == 2


def test_a_technician_is_refused_and_unauthenticated_is_401(world):
    assert _get(world, who="tech").status_code == 403
    assert _get(world, "/101", who="tech").status_code == 403
    world["client"].app.dependency_overrides.pop(get_current_user)
    assert world["client"].get(BASE).status_code in (401, 403)
    assert world["calls"] == {"list": [], "detail": []}


def test_invalid_filters_are_rejected_before_anything_is_asked(world):
    assert _get(world, status="DELETED").status_code == 422
    assert _get(world, page_size=101).status_code == 422
    assert world["calls"]["list"] == []


def test_loco_models_come_from_bldcms_itself(world):
    resp = _get(world, "/loco-models", who="sup_m1")
    assert resp.status_code == 200
    assert resp.json() == ["WAG9HC", "WAP-7"]


# ---------------------------------------------------------------------------- the detail --

def test_admin_detail_composes_every_sections_checksheets_and_asks_for_raw(world):
    body = _get(world, f"/{VISIT}").json()
    assert world["calls"]["detail"] == [(VISIT, None, True)]
    items = {i["checksheet_id"]: i for i in body["checksheets"]["items"]}
    assert sorted(items) == [1, 2, 3]                     # checksheet 4 belongs to another visit
    assert body["checksheets"]["available"] is True
    assert body["visit"]["checksheet_count"] == 3
    assert "requirement_flags" not in body

    signed = items[1]
    assert signed["workflow_group"] == "TEST_BEFORE"
    assert signed["signed"] is True and signed["signed_by_name"] == "sup_m1"
    assert signed["approved_by_name"] == "sup_m1"
    assert signed["signed_document_available"] is True
    assert signed["signed_document_url"] == "/checksheet/1/signed-document"
    assert signed["requirement"] == {"is_required": True, "is_active": True}
    assert items[2]["requirement"] == {"is_required": False, "is_active": True}
    assert items[2]["signed_document_url"] is None
    assert items[3]["workflow_group"] == "SCHEDULE_INSPECTION"
    assert items[3]["requirement"] is None
    assert str(world["tmp"]) not in resp_text(body)


def resp_text(body):
    import json

    return json.dumps(body, default=str)


def test_supervisor_detail_is_scoped_and_never_gets_raw_data_or_other_sections_flags(world):
    body = _get(world, f"/{VISIT}", who="sup_m1").json()
    assert world["calls"]["detail"] == [(VISIT, 1, False)]
    assert sorted(i["checksheet_id"] for i in body["checksheets"]["items"]) == [1, 3]
    assert body["visit"]["checksheet_count"] == 2
    assert "requirement_flags" not in body
    assert "M2-HR" not in resp_text(body)


def test_an_unknown_visit_is_relayed_as_404(world, monkeypatch):
    def missing(*a, **k):
        raise OperationsDashboardRequestRejected(404, "Shed visit not found")

    monkeypatch.setattr(operations_dashboard_client, "fetch_shed_visit_history_detail", missing)
    resp = _get(world, "/999")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Shed visit not found"


def test_operations_dashboard_down_is_a_502_never_an_empty_history(world, monkeypatch):
    def down(*a, **k):
        raise OperationsDashboardIntegrationError("Could not reach Operations Dashboard.")

    monkeypatch.setattr(operations_dashboard_client, "fetch_shed_visit_history", down)
    monkeypatch.setattr(operations_dashboard_client, "fetch_shed_visit_history_detail", down)
    for path in ("", f"/{VISIT}"):
        resp = _get(world, path)
        assert resp.status_code == 502
        assert resp.json()["detail"]["code"] == "OPERATIONS_DASHBOARD_UNAVAILABLE"


def test_the_workflow_grouping_and_identity_mirror_operations_dashboard():
    assert proxy.workflow_group("MINOR", "TEST_AFTER") == "TEST_AFTER"
    assert proxy.workflow_group("MAJOR", None) == "MAJOR"
    assert proxy.workflow_group("GC", None) == "GC"          # a future family is kept, not dropped
    assert proxy.workflow_group("TI", "TRIP") == "TI"
    assert proxy.workflow_group(None, None) == "UNCLASSIFIED"
    assert proxy._identity(5, "SCHEDULE_INSPECTION", 1, None, None, 7) == (
        "MINOR_INSPECTION_EQUIPMENT", "SCHEDULE_INSPECTION", 7)
    assert proxy._identity(5, None, 1, 9, "", None) == (5, None, 1, 9, None, None)


# ----------------------------------------------------------------------- the real client --

@pytest.fixture()
def od(monkeypatch):
    monkeypatch.setenv("OPERATIONS_DASHBOARD_BASE_URL", "http://od.invalid")
    monkeypatch.setenv("OPERATIONS_INTERNAL_API_KEY", "k")
    seen = []

    def install(handler):
        def fake_request(method, url, **kwargs):
            request = httpx.Request(method, url, params=kwargs.get("params"), headers=kwargs.get("headers"))
            seen.append(request)
            return handler(request)

        monkeypatch.setattr(operations_dashboard_client.httpx, "request", fake_request)

    return install, seen


def test_client_sends_scope_and_raw_flag_and_relays_a_real_404(od):
    install, seen = od
    install(lambda r: httpx.Response(404, json={"detail": "Shed visit not found"}, request=r))
    with pytest.raises(OperationsDashboardRequestRejected) as exc:
        operations_dashboard_client.fetch_shed_visit_history_detail(7, 3, include_raw=False)
    assert exc.value.status_code == 404
    assert seen[0].url.path == "/api/internal/shed-visit-history/7"
    assert dict(seen[0].url.params) == {"include_raw": "false", "scope_section_id": "3"}
    assert seen[0].headers["X-Internal-API-Key"] == "k"


def test_client_treats_a_missing_route_as_an_integration_error(od):
    install, _ = od
    install(lambda r: httpx.Response(404, json={"detail": "Not Found"}, request=r))
    with pytest.raises(OperationsDashboardIntegrationError):
        operations_dashboard_client.fetch_shed_visit_history_detail(7, None, include_raw=True)


def test_client_list_drops_empty_filters(od):
    install, seen = od
    install(lambda r: httpx.Response(200, json={"items": []}, request=r))
    operations_dashboard_client.fetch_shed_visit_history(
        {"loco_number": "", "status": None, "page": 1, "scope_section_id": None, "loco_model": "WAP-7"})
    assert dict(seen[0].url.params) == {"page": "1", "loco_model": "WAP-7"}
