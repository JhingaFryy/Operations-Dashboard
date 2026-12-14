"""A checksheet renders ONLY its own template's fields.

Production defect (Major TOH, loco 39066): GET /templates/{id}?section_id=... prepended a "section
common page" chosen as ANY active equipment-less template of the section. In M1-HR and M2-HR that
was a Minor Inspection checksheet, so every Major equipment checksheet there opened with another
checksheet's content on page 1 and its own content on page 2. These tests rebuild those shapes.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import checksheet_template as template_api
from app.database.base import Base
from app.database.database import get_db
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.security.dependencies import get_current_user

M1, M6, AUX = 9, 11, 5


def _template(db, id, section_id, equipment_id=None, technology="3_PHASE", maintenance_type=None, fields=3, pages=1):
    db.add(ChecksheetTemplate(id=id, template_code=f"T{id}", version=1, section_id=section_id,
                              equipment_id=equipment_id, technology=technology,
                              maintenance_type=maintenance_type, template_name=f"Template {id}", is_active=True))
    db.flush()
    for n in range(fields):
        db.add(TemplateField(id=id * 100 + n, template_id=id, field_key=f"f{id}_{n}", field_label=f"T{id} field {n}",
                             field_type="text", display_order=n + 1, page_number=1 + (n % pages), is_active=True))
    db.commit()


@pytest.fixture()
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([Section(id=M1, name="M1-HR"), Section(id=M6, name="M6-HR"), Section(id=AUX, name="M35-Aux")])
    db.add_all([Equipment(id=1, equipment_code="HRPT", equipment_name="HR Pantograph"),
                Equipment(id=2, equipment_code="EMC", equipment_name="EM Contactor"),
                Equipment(id=3, equipment_code="TM", equipment_name="Traction Motor"),
                Equipment(id=4, equipment_code="TMB", equipment_name="Traction Motor Blower")])
    admin = User(employee_id="ADM", name="Admin", mobile="9000000001", email="a@x.test", password_hash="x",
                 role="Admin", is_active=True)
    db.add(admin)
    db.commit()

    # M1-HR: an equipment-less Minor Inspection-style template (live: 296) next to Major equipment
    # templates (live: 131 HR Pantograph, 133 EM Contactor).
    _template(db, 296, M1, fields=5)
    _template(db, 131, M1, equipment_id=1, fields=4, pages=2)
    _template(db, 133, M1, equipment_id=2, fields=2)
    # M6-HR Pattern B: equipment-less direct templates, one per technology (live: 41, 42).
    _template(db, 41, M6, technology="CONVENTIONAL", fields=6)
    _template(db, 42, M6, fields=7)
    # Pattern C: one equipment, two maintenance types.
    _template(db, 70, M1, equipment_id=3, maintenance_type="GC", fields=3)
    _template(db, 71, M1, equipment_id=3, maintenance_type="OVERHAUL", fields=5)
    # M35-Aux: the section "common page" (live: 6) and an equipment template (live: 5).
    _template(db, 6, AUX, technology="COMMON", fields=6)
    _template(db, 5, AUX, equipment_id=4, fields=3)

    app = FastAPI()
    app.include_router(template_api.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: admin
    yield TestClient(app)
    db.close()


def _fields(client, template_id, **params):
    resp = client.get(f"/templates/{template_id}", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()["fields"]


def _assert_only_own(fields, template_id, count):
    assert [f["template_id"] for f in fields] == [template_id] * count
    assert all(f["id"] // 100 == template_id for f in fields)


@pytest.mark.parametrize("variant", ["TOH", "IOH", None])
def test_pattern_a_equipment_template_never_gets_a_neighbour_prepended(client, variant):
    fields = _fields(client, 131, section_id=M1, schedule_variant=variant)
    _assert_only_own(fields, 131, 4)
    assert fields[0]["field_label"] == "T131 field 0"
    # The template's own pages keep their own numbering - page 1 is its own page 1.
    assert sorted({f["page_number"] for f in fields}) == [1, 2]
    assert [f["page_number"] for f in fields] == [1, 1, 2, 2]


def test_same_section_different_equipment_do_not_leak(client):
    _assert_only_own(_fields(client, 131, section_id=M1), 131, 4)
    _assert_only_own(_fields(client, 133, section_id=M1), 133, 2)


def test_pattern_b_direct_template_is_exactly_itself(client):
    _assert_only_own(_fields(client, 42, section_id=M6, schedule_variant="TOH"), 42, 7)
    # The other technology's direct template of the same section is never mixed in.
    _assert_only_own(_fields(client, 41, section_id=M6, schedule_variant="TOH"), 41, 6)


def test_pattern_c_same_equipment_different_maintenance_type_do_not_leak(client):
    _assert_only_own(_fields(client, 70, section_id=M1, schedule_variant="TOH"), 70, 3)
    _assert_only_own(_fields(client, 71, section_id=M1, schedule_variant="TOH"), 71, 5)


def test_no_section_common_page_is_prepended_either(client):
    _assert_only_own(_fields(client, 5, section_id=AUX, schedule_variant="TOH"), 5, 3)


def test_ioh_and_toh_fetch_the_identical_single_template(client):
    assert _fields(client, 131, section_id=M1, schedule_variant="IOH") == \
        _fields(client, 131, section_id=M1, schedule_variant="TOH") == _fields(client, 131)


def test_inactive_fields_are_still_excluded(client):
    from app.database.database import get_db as dep

    db = client.app.dependency_overrides[dep]()
    db.get(TemplateField, 13101).is_active = False
    db.commit()
    assert [f["id"] for f in _fields(client, 131, section_id=M1)] == [13100, 13102, 13103]
