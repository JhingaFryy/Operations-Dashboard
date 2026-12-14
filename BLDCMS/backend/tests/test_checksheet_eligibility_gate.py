"""The work list and the create path must agree, for BOTH families.

A checksheet the technician's work list shows as actionable must be creatable, and anything the
work list never offers must be refused - the invariant the M4-HR locomotive-model defect broke.
app/services/checksheet_eligibility_service.py is the single place that decides it: MAJOR through
the same resolve_major_checksheet_work() the Major work list renders from, MINOR TEST_BEFORE /
TEST_AFTER through the same resolve_applicable_templates() the Minor work list renders from.

The MINOR half is new here: create used to check only that the stage template's SECTION and
TECHNOLOGY matched, never that the template was applicable to this visit's variant and stage - so
retiring (or never configuring) an applicability row removed the item from every work list while
create still accepted it.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user_session import UserSession  # noqa: F401
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.notification import Notification  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.user import User
from app.schemas.checksheet_header import ChecksheetHeaderCreate
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.services import checksheet_service as service_module
from app.services import checksheet_work_service as work_module

pytestmark = pytest.mark.real_visit_ownership

SHIFT, M2 = 1, 2
TB_TEMPLATE, TA_TEMPLATE, MAJOR_TEMPLATE = 10, 11, 20
VISIT = 700


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield db
    finally:
        db.close()


def _fixtures(db, *, configured_variants=("IA",)):
    db.add_all([
        Locomotive(id=1, loco_number="39126", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
        Section(id=SHIFT, name="SHIFT"),
        Section(id=M2, name="M2-HR"),
        User(id=1, employee_id="T1", name="Tech", mobile="9000000001", password_hash="x",
             role="Technician", section_id=SHIFT, is_active=True),
        ChecksheetTemplate(id=TB_TEMPLATE, template_code="TBTA", version=1, equipment_id=None,
                           section_id=SHIFT, technology="3_PHASE", template_name="Test Before / After",
                           is_active=True),
        Equipment(id=5, equipment_code="EFR", equipment_name="Earth Fault Relay", is_active=True),
        SectionEquipmentMap(id=1, section_id=M2, equipment_id=5, technology="3-Phase", is_active=True),
        ChecksheetTemplate(id=MAJOR_TEMPLATE, template_code="M2-EFR", version=1, equipment_id=5,
                           section_id=M2, technology="3_PHASE", template_name="EFR", is_active=True),
    ])
    for variant in configured_variants:
        for stage in ("TEST_BEFORE", "TEST_AFTER"):
            db.add(ChecksheetTemplateApplicability(
                template_id=TB_TEMPLATE, schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type=stage, is_required=True, is_active=True))
    db.commit()
    return db.get(User, 1)


def _visit(db, monkeypatch, *, family="MINOR", variant="IA"):
    visit = ActiveShedVisitResponse(
        shed_visit_id=VISIT, loco_number="39126", schedule_family=family, schedule_variant=variant,
        status="IN_PROGRESS", arrival_at="2026-09-18T06:00:00+00:00", test_before_skipped=False,
        inspection_completed=False, locomotive_type="WAG9HC", technology="3_PHASE")
    monkeypatch.setattr(service_module, "list_active_shed_visits", lambda db: [visit])
    monkeypatch.setattr(work_module, "list_active_shed_visits", lambda db: [visit])
    return visit


def _payload(**kw):
    base = dict(locomotive_id=1, section_id=SHIFT, equipment_id=None, template_id=TB_TEMPLATE,
                work_type="IA", shed_visit_id=VISIT, schedule_family="MINOR",
                schedule_variant="IA", workflow_stage_type="TEST_BEFORE", values=[])
    base.update(kw)
    return ChecksheetHeaderCreate(**base)


def _create(db, payload, user):
    return service_module.create_checksheet(db, payload, user)


# ------------------------------------------------------------------ MINOR: offered == creatable --

def test_configured_test_before_is_offered_and_created(db_session, monkeypatch):
    user = _fixtures(db_session)
    _visit(db_session, monkeypatch)

    offered = work_module.get_checksheet_work(db_session, VISIT, user).test_before

    assert offered.available and offered.template_id == TB_TEMPLATE
    assert _create(db_session, _payload(), user)["status"] == "DRAFT"


def test_unconfigured_variant_is_neither_offered_nor_creatable(db_session, monkeypatch):
    """IB has no applicability row: the work list says "not configured", and create agrees."""
    user = _fixtures(db_session, configured_variants=("IA",))
    _visit(db_session, monkeypatch, variant="IB")

    offered = work_module.get_checksheet_work(db_session, VISIT, user).test_before
    with pytest.raises(HTTPException) as exc:
        _create(db_session, _payload(work_type="IB", schedule_variant="IB"), user)

    assert not offered.available and offered.template_id is None
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "TEMPLATE_NOT_APPLICABLE"


def test_retiring_the_applicability_row_stops_create_at_the_same_moment(db_session, monkeypatch):
    user = _fixtures(db_session)
    _visit(db_session, monkeypatch)
    row = db_session.query(ChecksheetTemplateApplicability).filter_by(
        workflow_stage_type="TEST_BEFORE").one()
    row.is_active = False
    db_session.commit()

    offered = work_module.get_checksheet_work(db_session, VISIT, user).test_before
    with pytest.raises(HTTPException) as exc:
        _create(db_session, _payload(), user)

    assert not offered.available
    assert exc.value.detail["code"] == "TEMPLATE_NOT_APPLICABLE"


def test_test_after_of_another_stage_is_not_creatable_as_test_before(db_session, monkeypatch):
    """A template applicable only to TEST_AFTER is refused when filed as TEST_BEFORE."""
    user = _fixtures(db_session, configured_variants=())
    _visit(db_session, monkeypatch)
    db_session.add(ChecksheetTemplateApplicability(
        template_id=TB_TEMPLATE, schedule_family="MINOR", schedule_variant="IA",
        workflow_stage_type="TEST_AFTER", is_required=True, is_active=True))
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        _create(db_session, _payload(), user)

    assert exc.value.detail["code"] == "TEMPLATE_NOT_APPLICABLE"


def test_inactive_stage_template_is_refused(db_session, monkeypatch):
    user = _fixtures(db_session)
    _visit(db_session, monkeypatch)
    db_session.get(ChecksheetTemplate, TB_TEMPLATE).is_active = False
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        _create(db_session, _payload(), user)

    assert exc.value.detail["code"] == "TEMPLATE_NOT_APPLICABLE"


def test_schedule_inspection_is_not_routed_through_the_stage_gate(db_session, monkeypatch):
    """SCHEDULE_INSPECTION keeps its own resolver (minor_inspection_service.validate_new_instance);
    the stage gate must not double-judge it."""
    from app.services import checksheet_eligibility_service

    user = _fixtures(db_session)
    _visit(db_session, monkeypatch)
    checksheet_eligibility_service.assert_minor_stage_template_is_applicable(
        db_session, _payload(workflow_stage_type="SCHEDULE_INSPECTION"))


# ------------------------------------------------------------------------- MAJOR: unchanged ----

def test_major_resolved_work_is_created(db_session, monkeypatch):
    user = _fixtures(db_session)
    user.section_id = M2
    db_session.commit()
    _visit(db_session, monkeypatch, family="MAJOR", variant="TOH")

    created = _create(db_session, ChecksheetHeaderCreate(
        locomotive_id=1, section_id=M2, equipment_id=5, template_id=MAJOR_TEMPLATE,
        work_type="TOH", shed_visit_id=VISIT, schedule_family="MAJOR", schedule_variant="TOH",
        workflow_stage_type=None, values=[]), user)

    assert created["status"] == "DRAFT"


def test_major_unresolved_work_is_refused(db_session, monkeypatch):
    user = _fixtures(db_session)
    user.section_id = M2
    db_session.commit()
    _visit(db_session, monkeypatch, family="MAJOR", variant="TOH")
    db_session.query(SectionEquipmentMap).filter_by(id=1).one().is_active = False
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        _create(db_session, ChecksheetHeaderCreate(
            locomotive_id=1, section_id=M2, equipment_id=5, template_id=MAJOR_TEMPLATE,
            work_type="TOH", shed_visit_id=VISIT, schedule_family="MAJOR", schedule_variant="TOH",
            workflow_stage_type=None, values=[]), user)

    assert exc.value.status_code == 400
    assert "no major checksheet work is configured" in str(exc.value.detail).lower()
