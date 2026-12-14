"""The BL-DCMS half of shed visit history: what Operations Dashboard reads over the internal
channel to show a visit's checksheets and each locomotive's model.

Everything here is read-only, visit-scoped and batched: one query per page, never per row.
"""

from datetime import datetime

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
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
from app.services import integration_service


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    session.add(Section(id=1, name="M1-HR"))
    session.add_all([
        Locomotive(id=1, loco_number="39015", loco_model="WAP-7", technology="3_PHASE", is_active=True),
        Locomotive(id=2, loco_number="30476", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Locomotive(id=3, loco_number="22560", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True),
        Locomotive(id=4, loco_number="30999", loco_model="WAP 7", technology="3_PHASE", is_active=True),
    ])
    session.add(ChecksheetTemplate(id=1, template_code="T1", version=1, section_id=1, technology="3_PHASE",
                                   template_name="M1-HR Checksheet", is_active=True))
    for uid, name, mobile, role in ((1, "Tech Ravi", "9000000001", "Technician"),
                                    (2, "Sup Anil", "9000000002", "Supervisor")):
        session.add(User(id=uid, employee_id=f"E{uid}", name=name, mobile=mobile, email=f"u{uid}@x.test",
                         password_hash="x", role=role, is_active=True, section_id=1))
    session.commit()
    yield session
    session.close()


def _header(db, id, visit, **over):
    data = dict(id=id, locomotive_id=1, section_id=1, template_id=1, technician_mobile="9000000001",
                status="DRAFT", shed_visit_id=visit, schedule_family="MINOR", schedule_variant="IA",
                workflow_stage_type="SCHEDULE_INSPECTION")
    data.update(over)
    db.add(ChecksheetHeader(**data))
    db.commit()


def test_items_carry_actor_names_as_recorded(db):
    _header(db, 1, 100, status="APPROVED", submitted_by=1, approved_by=2,
            submitted_at=datetime(2026, 9, 1, 9), approved_at=datetime(2026, 9, 1, 11))
    _header(db, 2, 100, status="REJECTED", submitted_by=1, rejected_by=2,
            rejection_reason="Readings missing for bearing 2")
    _header(db, 3, 100, status="DRAFT", technician_mobile="0000000000")   # creator not a known user

    items = {i.checksheet_id: i for i in integration_service.get_checksheets_for_visit(db, 100)}

    assert (items[1].created_by_name, items[1].submitted_by_name, items[1].approved_by_name) == (
        "Tech Ravi", "Tech Ravi", "Sup Anil")
    assert items[2].rejected_by_name == "Sup Anil"
    assert items[2].rejection_reason == "Readings missing for bearing 2"
    # Nothing recorded -> None, never a guessed name.
    assert items[3].created_by_name is None
    assert items[3].submitted_by_name is None and items[3].approved_by_name is None


def test_signed_document_availability_is_reported_without_a_path(db, tmp_path, monkeypatch):
    from app.services import signed_document_service

    monkeypatch.setattr(signed_document_service, "_storage_root", lambda: tmp_path.resolve())
    signed = tmp_path / "checksheet_1_signed.pdf"
    signed.write_bytes(b"%PDF-1.7")
    _header(db, 1, 100, status="APPROVED", pdf_path=str(signed))
    _header(db, 2, 100, status="APPROVED", pdf_path=str(tmp_path / "missing.pdf"))
    for cid in (1, 2):
        db.add(DigitalSignature(
            checksheet_id=cid, supervisor_id=2, supervisor_name="Sup Anil", supervisor_employee_id="E2",
            certificate_subject="CN=S", certificate_issuer="CN=CA", certificate_serial_number="1",
            certificate_thumbprint="t", certificate_valid_from=datetime(2026, 1, 1),
            certificate_valid_to=datetime(2027, 1, 1), signing_timestamp=datetime(2026, 9, 1),
            signature_hash="h", verification_status="VALID", provider="embridge"))
    db.commit()

    items = {i.checksheet_id: i for i in integration_service.get_checksheets_for_visit(db, 100)}

    assert items[1].signed_document_available is True
    assert items[1].signed_by_name == "Sup Anil"
    assert items[2].signed_document_available is False        # signed, but the file is gone
    assert str(tmp_path) not in items[1].model_dump_json()


def test_items_are_strictly_the_named_visits(db):
    _header(db, 1, 100)
    _header(db, 2, 101)
    _header(db, 3, None, schedule_family=None, schedule_variant=None, workflow_stage_type=None)   # legacy

    assert [i.checksheet_id for i in integration_service.get_checksheets_for_visit(db, 100)] == [1]


def test_checksheet_counts_for_a_page_come_from_one_query(db):
    _header(db, 1, 100)
    _header(db, 2, 100)
    _header(db, 3, 101)
    statements = []
    event.listen(db.bind, "before_cursor_execute", lambda *a: statements.append(a[2]))

    counts = integration_service.count_checksheets_for_visits(db, [100, 101, 102])

    assert [(c.shed_visit_id, c.checksheets) for c in counts] == [(100, 2), (101, 1), (102, 0)]
    assert len(statements) == 1


def test_locomotive_briefs_by_number_and_by_normalized_model(db):
    by_number = integration_service.list_locomotive_briefs(db, ["39015", "22560"], None)
    assert [(b.loco_number, b.loco_model, b.technology) for b in by_number] == [
        ("22560", "WAP-4", "CONVENTIONAL"), ("39015", "WAP-7", "3_PHASE")]

    # "WAP7" finds both "WAP-7" and "WAP 7" - the same normalization BL-DCMS applies elsewhere.
    by_model = integration_service.list_locomotive_briefs(db, None, "wap7")
    assert sorted(b.loco_number for b in by_model) == ["30999", "39015"]

    assert integration_service.list_locomotive_models(db) == ["WAG9HC", "WAP 7", "WAP-4", "WAP-7"]
