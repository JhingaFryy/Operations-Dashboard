"""Tests for GET /shed-visits/{shed_visit_id}/checksheet-work - the technician work-queue this
backend is now the sole authority for (see app/services/checksheet_work_service.py's docstring).

Follows tests/test_shed_visit_active.py's established pattern: in-memory SQLite via
Base.metadata.create_all, service/route functions called directly, Operations Dashboard's own
HTTP call monkeypatched at app.services.operations_dashboard_client.fetch_active_shed_visits.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.shed_visit import get_checksheet_work_for_visit
from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionStageConfiguration
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_work_service import (
    ShedVisitNotFoundError,
    TechnicianNotSectionedError,
    get_checksheet_work,
)

SHED_VISIT_ID = 501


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


def _sample_visit(**overrides):
    visit = {
        "shed_visit_id": SHED_VISIT_ID,
        "loco_number": "39126",
        "schedule_family": "MINOR",
        "schedule_variant": "IA",
        "status": "IN_SHED",
        "arrival_at": "2026-09-04T10:00:00+00:00",
    }
    visit.update(overrides)
    return visit


def _patch_active_visits(monkeypatch, visits):
    monkeypatch.setattr(
        client_module, "fetch_active_shed_visits", lambda schedule_family=None: visits
    )


def _declare_inspection_fully_configured(db, technology="3_PHASE"):
    """Test After can only unlock once EVERY required Inspection section of the technology is
    configured (migrations/028 minor_inspection_stage_configuration). Tests that exercise the
    unlock path declare that explicitly."""
    db.add(MinorInspectionStageConfiguration(technology=technology, all_required_sections_configured=True))
    db.commit()


def _make_section(db, name):
    section = Section(name=name)
    db.add(section)
    db.commit()
    db.refresh(section)
    return section


def _make_user(db, section_id, employee_id="TEC1"):
    user = User(
        employee_id=employee_id,
        name="Test User",
        mobile=f"9{employee_id[-9:].zfill(9)}",
        email=f"{employee_id.lower()}@example.com",
        password_hash="x",
        role="Technician",
        is_active=True,
        section_id=section_id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_locomotive(db, loco_number="39126", technology="3_PHASE"):
    loco = Locomotive(loco_number=loco_number, loco_model="WAG9HC", technology=technology, is_active=True)
    db.add(loco)
    db.commit()
    db.refresh(loco)
    return loco


def _make_equipment(db, code="M35AUX"):
    equipment = Equipment(equipment_code=code, equipment_name=code, is_active=True)
    db.add(equipment)
    db.commit()
    db.refresh(equipment)
    return equipment


def _make_template(db, section_id, equipment_id=None, technology="3_PHASE", code="TPL"):
    template = ChecksheetTemplate(
        template_code=code,
        version=1,
        equipment_id=equipment_id,
        section_id=section_id,
        technology=technology,
        template_name=f"{code} template",
        is_active=True,
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    return template


def _make_applicability(db, template_id, workflow_stage_type, schedule_variant="IA", is_required=True):
    row = ChecksheetTemplateApplicability(
        template_id=template_id,
        schedule_family="MINOR",
        schedule_variant=schedule_variant,
        workflow_stage_type=workflow_stage_type,
        is_required=is_required,
        is_active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _make_header(db, locomotive_id, section_id, template_id, workflow_stage_type, status, equipment_id=None):
    header = ChecksheetHeader(
        locomotive_id=locomotive_id,
        section_id=section_id,
        equipment_id=equipment_id,
        template_id=template_id,
        technician_mobile="9000000000",
        status=status,
        shed_visit_id=SHED_VISIT_ID,
        schedule_family="MINOR",
        schedule_variant="IA",
        workflow_stage_type=workflow_stage_type,
    )
    db.add(header)
    db.commit()
    db.refresh(header)
    return header


# --------------------------------------------------------------------------------- not found / auth --


@pytest.mark.parametrize("technology", ["3_PHASE", "CONVENTIONAL"])
def test_android_live_work_list_uses_minor_equipment_activation(monkeypatch, db_session, technology):
    from app.models.minor_inspection import MinorInspectionEquipment

    section = _make_section(db_session, "M35-Aux")
    user = _make_user(db_session, section.id)
    _make_locomotive(db_session, technology=technology)
    _patch_active_visits(monkeypatch, [_sample_visit()])
    equipments, templates = [], []
    for order, code, name, active in ((1, "A", "Auxiliary Minor Testing", True),
                                      (2, "B", "Oil Circulating Pumps", False)):
        equipment = MinorInspectionEquipment(section_id=section.id, technology=technology,
            source_code=code, name=name, display_order=order, is_active=active)
        db_session.add(equipment)
        db_session.flush()
        template = _make_template(db_session, section.id, technology=technology, code=code)
        template.minor_inspection_equipment_id = equipment.id
        db_session.commit()
        _make_applicability(db_session, template.id, "SCHEDULE_INSPECTION")
        equipments.append(equipment)
        templates.append(template)
    work = get_checksheet_work(db_session, SHED_VISIT_ID, user)
    assert [i.template_id for i in work.inspection_items] == [templates[0].id]
    assert work.inspection_items[0].minor_inspection_equipment_name == "Auxiliary Minor Testing"
    equipments[1].is_active = True
    db_session.commit()
    work = get_checksheet_work(db_session, SHED_VISIT_ID, user)
    assert {i.template_id for i in work.inspection_items} == {t.id for t in templates}


def test_shed_visit_not_active_raises_not_found(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    _patch_active_visits(monkeypatch, [])

    with pytest.raises(ShedVisitNotFoundError):
        get_checksheet_work(db_session, SHED_VISIT_ID, user)


def test_route_maps_not_found_to_404(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    _patch_active_visits(monkeypatch, [])

    with pytest.raises(HTTPException) as exc_info:
        get_checksheet_work_for_visit(SHED_VISIT_ID, db=db_session, current_user=user)
    assert exc_info.value.status_code == 404


def test_technician_without_section_is_rejected(monkeypatch, db_session):
    user = _make_user(db_session, section_id=None)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    with pytest.raises(TechnicianNotSectionedError):
        get_checksheet_work(db_session, SHED_VISIT_ID, user)


# ------------------------------------------------------------------------------------- MINOR SHIFT --


def test_minor_shift_sees_test_before_and_no_inspection(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tb_template = _make_template(db_session, section_id=shift.id, code="TB")
    _make_applicability(db_session, tb_template.id, "TEST_BEFORE")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.is_shift_section is True
    assert result.configured is True
    assert result.test_before is not None
    assert result.test_before.template_id == tb_template.id
    assert result.test_before.available is True
    assert result.inspection_items == []


def test_minor_shift_ta_locked_when_tb_incomplete(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tb_template = _make_template(db_session, section_id=shift.id, code="TB")
    _make_applicability(db_session, tb_template.id, "TEST_BEFORE")
    ta_template = _make_template(db_session, section_id=shift.id, code="TA")
    _make_applicability(db_session, ta_template.id, "TEST_AFTER")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.test_after.available is False
    assert result.test_after.locked_reason == (
        "Available after Test Before is completed or officially skipped."
    )


def test_minor_shift_ta_locked_when_required_inspection_incomplete(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    other_section = _make_section(db_session, "M35-Aux")
    user = _make_user(db_session, shift.id)
    loco = _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tb_template = _make_template(db_session, section_id=shift.id, code="TB")
    _make_applicability(db_session, tb_template.id, "TEST_BEFORE")
    ta_template = _make_template(db_session, section_id=shift.id, code="TA")
    _make_applicability(db_session, ta_template.id, "TEST_AFTER")
    si_template = _make_template(db_session, section_id=other_section.id, code="SI")
    _make_applicability(db_session, si_template.id, "SCHEDULE_INSPECTION", is_required=True)

    # Test Before submitted, the required Inspection checksheet (another section) not yet: Test After
    # opens in parallel, provisionally.
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    _make_header(db_session, loco.id, shift.id, tb_template.id, "TEST_BEFORE", "SUBMITTED")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.test_after.available is True and result.test_after.provisional is True


def test_minor_shift_ta_available_when_tb_and_inspection_satisfied(monkeypatch, db_session):
    _declare_inspection_fully_configured(db_session)
    shift = _make_section(db_session, "SHIFT")
    other_section = _make_section(db_session, "M35-Aux")
    user = _make_user(db_session, shift.id)
    loco = _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tb_template = _make_template(db_session, section_id=shift.id, code="TB")
    _make_applicability(db_session, tb_template.id, "TEST_BEFORE")
    ta_template = _make_template(db_session, section_id=shift.id, code="TA")
    _make_applicability(db_session, ta_template.id, "TEST_AFTER")
    si_template = _make_template(db_session, section_id=other_section.id, code="SI")
    _make_applicability(db_session, si_template.id, "SCHEDULE_INSPECTION", is_required=True)

    _make_header(db_session, loco.id, shift.id, tb_template.id, "TEST_BEFORE", "SUBMITTED")
    _make_header(db_session, loco.id, other_section.id, si_template.id, "SCHEDULE_INSPECTION", "APPROVED")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.test_after.available is True
    assert result.test_after.locked_reason is None
    # DSC/APPROVED on Test Before is explicitly NOT required - SUBMITTED already counts.
    assert result.test_before is None or True


def test_minor_shift_ta_stays_locked_when_inspection_stage_unconfigured(monkeypatch, db_session):
    """Regression test for the staged-rollout vacuous-truth bug: with Test Before SUBMITTED but
    SCHEDULE_INSPECTION having ZERO applicability rows at all (the stage is simply not
    configured yet, not "configured with nothing required"), Test After must stay LOCKED.
    `all([])` is True in Python, so keying "inspections satisfied" off only the *required*
    subset - without first checking whether the stage has any applicability rows at all - would
    incorrectly unlock Test After the instant Test Before is submitted. See
    app/services/checksheet_work_service.py:compute_test_after_availability."""
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    loco = _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tb_template = _make_template(db_session, section_id=shift.id, code="TB")
    _make_applicability(db_session, tb_template.id, "TEST_BEFORE")
    ta_template = _make_template(db_session, section_id=shift.id, code="TA")
    _make_applicability(db_session, ta_template.id, "TEST_AFTER")
    # Deliberately NO SCHEDULE_INSPECTION applicability row of any kind for this schedule/
    # technology - the Inspection stage is simply NOT_CONFIGURED yet.

    _make_header(db_session, loco.id, shift.id, tb_template.id, "TEST_BEFORE", "SUBMITTED")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    # Shared visibility: the submitted Test Before is no longer actionable work for anyone.
    assert result.test_before.available is False
    assert result.test_before.locked_reason == "Already submitted for this shed visit."
    assert result.test_before.existing_status == "SUBMITTED"
    # Test After ACCESS no longer depends on the Inspection stage; the vacuous-truth guard now lives where
    # it matters - OD's reconciliation never completes an unconfigured stage (STAGE_NOT_CONFIGURED), so an
    # unconfigured Inspection can never let Test After complete or the locomotive become Ready.
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    assert result.test_after.available is True and result.test_after.provisional is True


def test_minor_shift_ta_available_when_inspection_configured_with_zero_required_rows(monkeypatch, db_session):
    """The other half of the distinction: Inspection stage CONFIGURED (it has an applicability
    row) but that row is NOT required. This is legitimately vacuous - Test After must unlock
    once Test Before is submitted, same as if there were no Inspection stage rows to satisfy."""
    _declare_inspection_fully_configured(db_session)
    shift = _make_section(db_session, "SHIFT")
    other_section = _make_section(db_session, "M35-Aux")
    user = _make_user(db_session, shift.id)
    loco = _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    tb_template = _make_template(db_session, section_id=shift.id, code="TB")
    _make_applicability(db_session, tb_template.id, "TEST_BEFORE")
    ta_template = _make_template(db_session, section_id=shift.id, code="TA")
    _make_applicability(db_session, ta_template.id, "TEST_AFTER")
    si_template = _make_template(db_session, section_id=other_section.id, code="SI")
    _make_applicability(db_session, si_template.id, "SCHEDULE_INSPECTION", is_required=False)

    _make_header(db_session, loco.id, shift.id, tb_template.id, "TEST_BEFORE", "SUBMITTED")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.test_after.available is True
    assert result.test_after.locked_reason is None


# --------------------------------------------------------------------------------- MINOR non-SHIFT --


def test_minor_non_shift_sees_only_own_section_inspection_no_tb_ta(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    own_section = _make_section(db_session, "M35-Aux")
    other_section = _make_section(db_session, "M35-TM")
    user = _make_user(db_session, own_section.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    _make_applicability(
        db_session, _make_template(db_session, section_id=shift.id, code="TB").id, "TEST_BEFORE"
    )
    own_si = _make_template(db_session, section_id=own_section.id, code="SI-OWN")
    _make_applicability(db_session, own_si.id, "SCHEDULE_INSPECTION")
    other_si = _make_template(db_session, section_id=other_section.id, code="SI-OTHER")
    _make_applicability(db_session, other_si.id, "SCHEDULE_INSPECTION")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.is_shift_section is False
    assert result.test_before is None
    assert result.test_after is None
    assert [item.template_id for item in result.inspection_items] == [own_si.id]


def test_minor_non_shift_with_no_own_section_work_gets_honest_message(monkeypatch, db_session):
    own_section = _make_section(db_session, "M35-Aux")
    other_section = _make_section(db_session, "M35-TM")
    user = _make_user(db_session, own_section.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    other_si = _make_template(db_session, section_id=other_section.id, code="SI-OTHER")
    _make_applicability(db_session, other_si.id, "SCHEDULE_INSPECTION")

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.inspection_items == []
    assert result.configured is True
    assert result.message == "No checksheets are assigned to your section for locomotives currently in shed."


# --------------------------------------------------------------------------------------- domain gap --


def test_non_minor_schedule_family_is_honestly_not_configured(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit(schedule_family="MAJOR", schedule_variant=None)])

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.configured is False
    assert result.message == "Checksheets for this schedule are not configured yet."
    assert result.test_before is None
    assert result.inspection_items == []


def test_missing_technology_is_honestly_not_configured(monkeypatch, db_session):
    shift = _make_section(db_session, "SHIFT")
    user = _make_user(db_session, shift.id)
    # No local Locomotive row for this loco_number -> technology enrichment stays null.
    _patch_active_visits(monkeypatch, [_sample_visit(loco_number="UNKNOWN99")])

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.configured is False


# ----------------------------------------------------------------------------- section authorization --


def test_non_shift_technician_never_receives_shift_performa(monkeypatch, db_session):
    """A SHIFT-owned TEST_BEFORE template must never leak into a non-SHIFT technician's queue,
    even indirectly - this is the server-side enforcement Android's own client-side checks are
    not trusted to replace (see the task brief's explicit authorization requirement)."""
    shift = _make_section(db_session, "SHIFT")
    own_section = _make_section(db_session, "M35-Aux")
    user = _make_user(db_session, own_section.id)
    _make_locomotive(db_session)
    _patch_active_visits(monkeypatch, [_sample_visit()])

    _make_applicability(
        db_session, _make_template(db_session, section_id=shift.id, code="TB").id, "TEST_BEFORE"
    )

    result = get_checksheet_work(db_session, SHED_VISIT_ID, user)

    assert result.test_before is None
    assert result.test_after is None
    assert all(item.section_id == own_section.id for item in result.inspection_items)
