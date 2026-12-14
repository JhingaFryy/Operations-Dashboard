"""BL-DCMS Major (IOH/TOH) checksheet-work P2 authorization audit: GET .../checksheet-work
(app/services/checksheet_work_service.py) derives the technician's section entirely server-side
and was already safe by construction, but the write paths (create/update/submit) accepted a
client-supplied section_id/checksheet_id with no check that it matched the calling Technician's
own section/ownership. These tests cover the three narrow fixes in
app/services/checksheet_service.py: create_checksheet, update_checksheet, and
change_checksheet_status's SUBMITTED transition.

Uses the same in-memory SQLite fixture pattern as the rest of this suite.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetHeaderCreate, ChecksheetHeaderUpdate, ChecksheetStatus
from app.schemas.checksheet_header import ChecksheetStatusUpdate
from app.services.checksheet_service import change_checksheet_status, create_checksheet, update_checksheet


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


def _make_section(db, name, id=None):
    section = Section(id=id, name=name) if id else Section(name=name)
    db.add(section)
    db.commit()
    db.refresh(section)
    return section


def _make_user(db, section_id, role="Technician", employee_id="TEC1"):
    user = User(
        employee_id=employee_id,
        name="Test User",
        mobile=f"9{employee_id[-9:].zfill(9)}",
        email=f"{employee_id.lower()}@example.com",
        password_hash="x",
        role=role,
        is_active=True,
        section_id=section_id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_locomotive(db, technology="3_PHASE"):
    loco = Locomotive(loco_number="39126", loco_model="WAG9HC", technology=technology, is_active=True)
    db.add(loco)
    db.commit()
    db.refresh(loco)
    return loco


def _make_template(db, section_id, technology="3_PHASE", code="TPL"):
    template = ChecksheetTemplate(
        template_code=code, version=1, equipment_id=None, section_id=section_id,
        technology=technology, template_name=f"{code} template", is_active=True,
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    return template


# ------------------------------------------------------------------------------- create_checksheet --


def test_technician_cannot_create_checksheet_in_another_section(db_session):
    own_section = _make_section(db_session, "M2-HR")
    other_section = _make_section(db_session, "M1-HR")
    user = _make_user(db_session, own_section.id)
    _make_locomotive(db_session)
    other_template = _make_template(db_session, section_id=other_section.id)

    payload = ChecksheetHeaderCreate(
        locomotive_id=1, section_id=other_section.id, template_id=other_template.id,
        work_type="TOH", values=[],
    )

    with pytest.raises(HTTPException) as exc_info:
        create_checksheet(db_session, payload, user)
    assert exc_info.value.status_code == 403


def test_technician_can_still_create_checksheet_in_own_section(db_session):
    own_section = _make_section(db_session, "M2-HR")
    user = _make_user(db_session, own_section.id)
    _make_locomotive(db_session)
    template = _make_template(db_session, section_id=own_section.id)

    payload = ChecksheetHeaderCreate(
        locomotive_id=1, section_id=own_section.id, template_id=template.id,
        work_type="TOH", values=[],
    )

    result = create_checksheet(db_session, payload, user)
    assert result["section_id"] == own_section.id


def test_sectionless_technician_create_is_unaffected(db_session):
    """A Technician with no section assigned at all is out of this check's scope entirely -
    matches the pre-existing behavior for accounts this endpoint never section-scoped before."""
    section = _make_section(db_session, "M2-HR")
    user = _make_user(db_session, section_id=None)
    _make_locomotive(db_session)
    template = _make_template(db_session, section_id=section.id)

    payload = ChecksheetHeaderCreate(
        locomotive_id=1, section_id=section.id, template_id=template.id,
        work_type="TOH", values=[],
    )

    result = create_checksheet(db_session, payload, user)
    assert result["section_id"] == section.id


def test_admin_create_in_any_section_unaffected(db_session):
    section = _make_section(db_session, "M2-HR")
    admin = _make_user(db_session, section_id=None, role="Admin", employee_id="ADM1")
    _make_locomotive(db_session)
    template = _make_template(db_session, section_id=section.id)

    payload = ChecksheetHeaderCreate(
        locomotive_id=1, section_id=section.id, template_id=template.id,
        work_type="TOH", values=[],
    )

    result = create_checksheet(db_session, payload, admin)
    assert result["section_id"] == section.id


# ------------------------------------------------------------------------------- update_checksheet --


def test_technician_cannot_repoint_own_draft_to_another_section(db_session):
    own_section = _make_section(db_session, "M2-HR")
    other_section = _make_section(db_session, "M1-HR")
    user = _make_user(db_session, own_section.id)
    _make_locomotive(db_session)
    template = _make_template(db_session, section_id=own_section.id)

    created = create_checksheet(
        db_session,
        ChecksheetHeaderCreate(locomotive_id=1, section_id=own_section.id, template_id=template.id, work_type="TOH", values=[]),
        user,
    )

    with pytest.raises(HTTPException) as exc_info:
        update_checksheet(db_session, created["id"], ChecksheetHeaderUpdate(section_id=other_section.id), user)
    assert exc_info.value.status_code == 403


# --------------------------------------------------------------------------- change_checksheet_status --


def test_technician_cannot_submit_another_technicians_checksheet(db_session):
    section = _make_section(db_session, "M2-HR")
    owner = _make_user(db_session, section.id, employee_id="OWNER1")
    intruder = _make_user(db_session, section.id, employee_id="INTRUD1")
    _make_locomotive(db_session)
    template = _make_template(db_session, section_id=section.id)

    created = create_checksheet(
        db_session,
        ChecksheetHeaderCreate(locomotive_id=1, section_id=section.id, template_id=template.id, work_type="TOH", values=[]),
        owner,
    )

    with pytest.raises(HTTPException) as exc_info:
        change_checksheet_status(db_session, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), intruder)
    assert exc_info.value.status_code == 403


def test_owner_can_still_submit_own_checksheet(db_session):
    section = _make_section(db_session, "M2-HR")
    owner = _make_user(db_session, section.id, employee_id="OWNER1")
    _make_locomotive(db_session)
    template = _make_template(db_session, section_id=section.id)

    created = create_checksheet(
        db_session,
        ChecksheetHeaderCreate(locomotive_id=1, section_id=section.id, template_id=template.id, work_type="TOH", values=[]),
        owner,
    )

    result = change_checksheet_status(db_session, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), owner)
    assert result["status"] == "SUBMITTED"
