"""Signed checksheet documents are released only to an authenticated, authorized caller.

Covers both doors:
  * GET /checksheet/{id}/signed-document - the human route (BL-DCMS Dashboard, Android);
  * GET /integration/checksheets/visit/{visit}/checksheet/{id}/signed-document - the internal
    route Operations Dashboard relays through after authorizing its own user.
Neither ever discloses where the file lives, neither accepts a token in the query string, and a
file outside the private storage directory is never opened whatever the database says.
"""

from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import checksheet as checksheet_api
from app.api import integration as integration_api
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
from app.services import signed_document_service
from app.services import operations_dashboard_client

INTERNAL_KEY = "test-internal-key"
VISIT = 77
PDF_BYTES = b"%PDF-1.7\n% signed test document\n%%EOF\n"


@pytest.fixture()
def world(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()

    storage = tmp_path / "storage" / "pdfs"
    storage.mkdir(parents=True)
    monkeypatch.setattr(signed_document_service, "_storage_root", lambda: storage.resolve())
    monkeypatch.setenv("BLDCMS_INTERNAL_API_KEY", INTERNAL_KEY)
    # A signed document of a CLOSED visit must stay reachable: nothing here may consult the
    # active-visit list at all.
    monkeypatch.setattr(operations_dashboard_client, "fetch_active_shed_visits",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("active visits consulted")))

    db.add_all([Section(id=1, name="M1-HR"), Section(id=2, name="M2-HR")])
    db.add(Locomotive(id=1, loco_number="39015", loco_model="WAP-7", technology="3_PHASE", is_active=True))
    db.add(ChecksheetTemplate(id=1, template_code="T1", version=1, section_id=1, technology="3_PHASE",
                              template_name="M1-HR Checksheet", is_active=True))
    users = {}
    for key, role, section, mobile in (
        ("admin", "Admin", None, "9000000001"),
        ("sup_m1", "Supervisor", 1, "9000000002"),
        ("sup_m2", "Supervisor", 2, "9000000003"),
        ("tech_owner", "Technician", 1, "9000000004"),
        ("tech_other", "Technician", 1, "9000000005"),
    ):
        user = User(employee_id=key.upper(), name=key, mobile=mobile, email=f"{key}@x.test",
                    password_hash="x", role=role, is_active=True, section_id=section)
        db.add(user)
        users[key] = user
    db.commit()

    signed_file = storage / "checksheet_1_signed_20260917.pdf"
    signed_file.write_bytes(PDF_BYTES)

    def header(id, *, path=None, signed=False, visit=VISIT, status="APPROVED"):
        row = ChecksheetHeader(
            id=id, locomotive_id=1, section_id=1, template_id=1, technician_mobile="9000000004",
            status=status, pdf_path=path, shed_visit_id=visit, schedule_family="MINOR",
            schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION",
        )
        db.add(row)
        db.commit()
        if signed:
            db.add(DigitalSignature(
                checksheet_id=id, supervisor_id=users["sup_m1"].id, supervisor_name="sup_m1",
                supervisor_employee_id="SUP_M1", certificate_subject="CN=S", certificate_issuer="CN=CA",
                certificate_serial_number="1", certificate_thumbprint="t",
                certificate_valid_from=datetime(2026, 1, 1), certificate_valid_to=datetime(2027, 1, 1),
                signing_timestamp=datetime(2026, 9, 1), signature_hash="h", verification_status="VALID",
                provider="embridge"))
            db.commit()
        return row

    header(1, path=str(signed_file), signed=True)          # signed, file present
    header(2, path=None, signed=False, status="SUBMITTED")  # never signed
    header(3, path=str(storage / "gone.pdf"), signed=True)  # signed, file missing
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(PDF_BYTES)
    header(4, path=str(outside), signed=True)               # path escapes the storage directory
    header(5, path=str(signed_file), signed=True, visit=VISIT + 1)   # another visit

    app = FastAPI()
    app.include_router(checksheet_api.router)
    app.include_router(integration_api.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    def as_user(key):
        app.dependency_overrides[get_current_user] = lambda: users[key]

    yield {"db": db, "app": app, "client": client, "as_user": as_user,
           "users": users, "storage": storage, "signed_file": signed_file}
    db.close()


def _doc(world, checksheet_id):
    return world["client"].get(f"/checksheet/{checksheet_id}/signed-document",
                               headers={"Authorization": "Bearer ignored-by-override"})


def _assert_pdf(resp, world):
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content == PDF_BYTES
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("inline")
    assert 'filename="checksheet_1_signed.pdf"' in disposition
    assert resp.headers["cache-control"] == "private, no-store"
    _assert_no_path(resp, world)


def _assert_no_path(resp, world):
    """Neither the body nor any header may reveal where documents are stored."""
    blob = resp.text if resp.headers.get("content-type", "").startswith("application/json") else ""
    blob += " ".join(f"{k}:{v}" for k, v in resp.headers.items())
    for secret in (str(world["storage"]), "storage/pdfs", "checksheet_1_signed_20260917"):
        assert secret not in blob


# ------------------------------------------------------------------------- the human door --

def test_an_unauthenticated_request_is_refused_401(world):
    resp = world["client"].get("/checksheet/1/signed-document")
    assert resp.status_code == 401


def test_a_token_in_the_query_string_is_not_a_credential(world):
    resp = world["client"].get("/checksheet/1/signed-document?token=abc&access_token=abc")
    assert resp.status_code == 401


def test_admin_may_view_any_signed_checksheet(world):
    world["as_user"]("admin")
    _assert_pdf(_doc(world, 1), world)


def test_a_supervisor_of_the_checksheets_own_section_may_view_it(world):
    world["as_user"]("sup_m1")
    _assert_pdf(_doc(world, 1), world)


def test_a_supervisor_of_another_section_is_refused_403(world):
    world["as_user"]("sup_m2")
    resp = _doc(world, 1)
    assert resp.status_code == 403
    _assert_no_path(resp, world)


def test_the_owning_technician_may_view_it_and_another_technician_may_not(world):
    world["as_user"]("tech_owner")
    _assert_pdf(_doc(world, 1), world)
    world["as_user"]("tech_other")
    assert _doc(world, 1).status_code == 403


def test_a_nonexistent_checksheet_is_404(world):
    world["as_user"]("admin")
    assert _doc(world, 999).status_code == 404


def test_an_unsigned_checksheet_has_no_signed_document(world):
    world["as_user"]("admin")
    resp = _doc(world, 2)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "SIGNED_DOCUMENT_NOT_AVAILABLE"
    # And it is never rendered on the fly as a stand-in.
    assert list(world["storage"].iterdir()) == [world["signed_file"]]


def test_a_signed_checksheet_whose_file_is_missing_is_a_clear_404(world):
    world["as_user"]("admin")
    resp = _doc(world, 3)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "SIGNED_DOCUMENT_NOT_AVAILABLE"
    _assert_no_path(resp, world)


def test_a_stored_path_outside_the_private_storage_is_never_opened(world):
    world["as_user"]("admin")
    resp = _doc(world, 4)
    assert resp.status_code == 404
    assert b"%PDF" not in resp.content


def test_authorization_is_checked_before_the_document_is_even_resolved(world, monkeypatch):
    calls = []
    monkeypatch.setattr(signed_document_service, "resolve_signed_document",
                        lambda header: calls.append(header.id) or world["signed_file"])
    world["as_user"]("sup_m2")
    assert _doc(world, 1).status_code == 403
    assert calls == []


def test_a_closed_visits_signed_document_stays_available(world):
    """History is readable after the loco has gone: the route never asks whether the visit is
    still active (the fixture fails the test if it does)."""
    world["as_user"]("sup_m1")
    _assert_pdf(_doc(world, 1), world)


# ---------------------------------------------------------------------- the internal door --

def _internal(world, visit, checksheet_id, key=INTERNAL_KEY):
    headers = {"X-Internal-API-Key": key} if key else {}
    return world["client"].get(
        f"/integration/checksheets/visit/{visit}/checksheet/{checksheet_id}/signed-document", headers=headers)


def test_the_internal_route_requires_the_service_key(world):
    assert _internal(world, VISIT, 1, key=None).status_code == 401
    assert _internal(world, VISIT, 1, key="wrong").status_code == 401


def test_the_internal_route_serves_a_checksheet_of_that_visit(world):
    _assert_pdf(_internal(world, VISIT, 1), world)


def test_the_internal_route_refuses_a_checksheet_of_another_visit(world):
    """Checksheet 5 exists and is signed - but it belongs to a different visit."""
    assert _internal(world, VISIT, 5).status_code == 404


def test_the_internal_route_reports_an_unsigned_checksheet(world):
    resp = _internal(world, VISIT, 2)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "SIGNED_DOCUMENT_NOT_AVAILABLE"


# ------------------------------------------------------ no filesystem path in API responses --

def test_checksheet_payloads_never_disclose_the_storage_location(world):
    from app.services import checksheet_service

    db = world["db"]
    signed = db.get(ChecksheetHeader, 1)
    unsigned_with_pdf = db.get(ChecksheetHeader, 2)
    unsigned_with_pdf.pdf_path = str(world["storage"] / "checksheet_2_20260917.pdf")
    db.commit()

    assert signed_document_service.public_pdf_reference(signed) == "/checksheet/1/signed-document"
    assert signed_document_service.public_pdf_reference(unsigned_with_pdf) == "/checksheet/2/pdf/download"
    assert signed_document_service.public_pdf_reference(db.get(ChecksheetHeader, 5)) is not None
    no_pdf = ChecksheetHeader(id=6, pdf_path=None)
    assert signed_document_service.public_pdf_reference(no_pdf) is None   # presence semantics kept

    world["as_user"]("admin")
    detail = checksheet_service.get_checksheet_detail(db, 1, world["users"]["admin"])
    assert detail["pdf_path"] == "/checksheet/1/signed-document"
    assert str(world["storage"]) not in str(detail)
