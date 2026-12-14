"""Shared-checksheet visibility: one checksheet per requirement per shed visit, for everyone.

Once any technician submits a required checksheet for a shed visit, that requirement stops being
work for every technician - it leaves the work list and a second instance cannot be created. A
Supervisor rejection brings it back, resuming the SAME row.

The boundary is the SHED VISIT, never the locomotive: the same loco arriving again, or the same
loco on a different schedule, gets its own independent work.

See app/services/checksheet_visibility_service.py for the rule these tests pin down.
"""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionEquipment, MinorInspectionStageConfiguration
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField  # noqa: F401
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetHeaderCreate
from app.services import checksheet_service, operations_dashboard_client as client_module
from app.services.checksheet_visibility_service import CHECKSHEET_ALREADY_SUBMITTED
from app.services.checksheet_work_service import get_checksheet_work

VISIT = 700
OTHER_VISIT = 701          # the SAME locomotive's next visit
SATISFYING = ("SUBMITTED", "UNDER_REVIEW", "APPROVED")


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    Base.metadata.create_all(bind=engine)
    try:
        yield session
    finally:
        session.close()


def _visit(visit_id=VISIT, variant="IA", family="MINOR", loco="39126"):
    return {
        "shed_visit_id": visit_id, "loco_number": loco, "schedule_family": family,
        "schedule_variant": variant, "status": "IN_SHED",
        "arrival_at": "2026-09-04T10:00:00+00:00",
    }


def _active(monkeypatch, visits):
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: visits)


def _section(db, name):
    row = Section(name=name)
    db.add(row); db.commit(); db.refresh(row)
    return row


def _user(db, section_id, employee_id):
    row = User(employee_id=employee_id, name=employee_id, mobile=f"9{employee_id[-9:].zfill(9)}",
               email=f"{employee_id.lower()}@example.com", password_hash="x", role="Technician",
               is_active=True, section_id=section_id)
    db.add(row); db.commit(); db.refresh(row)
    return row


def _loco(db, loco_number="39126"):
    row = Locomotive(loco_number=loco_number, loco_model="WAG9HC", technology="3_PHASE", is_active=True)
    db.add(row); db.commit(); db.refresh(row)
    return row


def _template(db, section_id, code, equipment_id=None, technology="3_PHASE", maintenance_type=None,
              minor_equipment_id=None, performa_variant=None):
    row = ChecksheetTemplate(
        template_code=code, version=1, equipment_id=equipment_id, section_id=section_id,
        technology=technology, template_name=f"{code} template", is_active=True,
        maintenance_type=maintenance_type, minor_inspection_equipment_id=minor_equipment_id,
        minor_inspection_performa_variant=performa_variant,
    )
    db.add(row); db.commit(); db.refresh(row)
    return row


def _applicability(db, template_id, stage, variant="IA", is_required=True):
    row = ChecksheetTemplateApplicability(
        template_id=template_id, schedule_family="MINOR", schedule_variant=variant,
        workflow_stage_type=stage, is_required=is_required, is_active=True)
    db.add(row); db.commit(); db.refresh(row)
    return row


def _header(db, loco_id, section_id, template_id, stage, status, visit_id=VISIT, variant="IA",
            family="MINOR", equipment_id=None, minor_equipment_id=None, maintenance_type=None):
    row = ChecksheetHeader(
        locomotive_id=loco_id, section_id=section_id, equipment_id=equipment_id,
        template_id=template_id, technician_mobile="9000000001", status=status,
        shed_visit_id=visit_id, schedule_family=family, schedule_variant=variant,
        workflow_stage_type=stage, minor_inspection_equipment_id=minor_equipment_id,
        maintenance_type=maintenance_type,
    )
    db.add(row); db.commit(); db.refresh(row)
    return row


# ---------------------------------------------------------------- MINOR INSPECTION world --

@pytest.fixture()
def minor(db, monkeypatch):
    """One M2-HR section with one Minor Inspection equipment (A) that has TWO alternative
    performas, plus SHIFT's TB/TA template - the realistic shape of a Minor visit."""
    db.add(MinorInspectionStageConfiguration(technology="3_PHASE", all_required_sections_configured=True))
    shift = _section(db, "SHIFT")
    m2 = _section(db, "M2-HR")
    loco = _loco(db)
    equipment_a = MinorInspectionEquipment(section_id=m2.id, technology="3_PHASE", source_code="A",
                                           name="VCD", display_order=1, is_active=True)
    db.add(equipment_a); db.commit(); db.refresh(equipment_a)

    tbta = _template(db, shift.id, "TBTA")
    _applicability(db, tbta.id, "TEST_BEFORE")
    _applicability(db, tbta.id, "TEST_AFTER")

    make_x = _template(db, m2.id, "A_X", minor_equipment_id=equipment_a.id, performa_variant="MAKE-X")
    make_y = _template(db, m2.id, "A_Y", minor_equipment_id=equipment_a.id, performa_variant="MAKE-Y")
    _applicability(db, make_x.id, "SCHEDULE_INSPECTION")
    _applicability(db, make_y.id, "SCHEDULE_INSPECTION")

    _active(monkeypatch, [_visit()])
    return {
        "db": db, "monkeypatch": monkeypatch, "loco": loco, "shift": shift, "m2": m2,
        "equipment_a": equipment_a, "tbta": tbta, "make_x": make_x, "make_y": make_y,
        "tech_a": _user(db, m2.id, "TECA"), "tech_b": _user(db, m2.id, "TECB"),
        "shift_tech": _user(db, shift.id, "SHIFT1"),
    }


def _inspection_codes(work):
    return [item.template_id for item in work.inspection_items]


def _work(world, user_key="tech_b", visit_id=VISIT):
    return get_checksheet_work(world["db"], visit_id, world[user_key])


# ============================================== 1-8: the core shared lifecycle, Minor Inspection ==

def test_1_2_a_submitted_requirement_disappears_for_every_other_technician(minor):
    """A submits; B reloads and the requirement is gone - and so is its alternative make."""
    before = _work(minor, "tech_b")
    assert sorted(_inspection_codes(before)) == sorted([minor["make_x"].id, minor["make_y"].id])

    _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
            "SCHEDULE_INSPECTION", "SUBMITTED", minor_equipment_id=minor["equipment_a"].id)

    assert _inspection_codes(_work(minor, "tech_b")) == []
    # ...including for the technician who submitted it.
    assert _inspection_codes(_work(minor, "tech_a")) == []


def test_3_a_stale_client_is_refused_a_duplicate(minor):
    """B's screen is stale and B taps the same work. The backend refuses rather than writing a
    second instance - this is the half that cannot be done in the UI."""
    _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
            "SCHEDULE_INSPECTION", "SUBMITTED", minor_equipment_id=minor["equipment_a"].id)

    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(minor["db"], ChecksheetHeaderCreate(
            locomotive_id=minor["loco"].id, section_id=minor["m2"].id, template_id=minor["make_x"].id,
            work_type="IA", values=[], shed_visit_id=VISIT, schedule_family="MINOR",
            schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION"), minor["tech_b"])

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] in (CHECKSHEET_ALREADY_SUBMITTED, "CHECKSHEET_ALREADY_EXISTS")
    assert exc.value.detail["existing_status"] == "SUBMITTED"
    assert minor["db"].query(ChecksheetHeader).count() == 1


@pytest.mark.parametrize("status", SATISFYING)
def test_4_5_submitted_under_review_and_approved_all_stay_hidden(minor, status):
    _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
            "SCHEDULE_INSPECTION", status, minor_equipment_id=minor["equipment_a"].id)

    assert _inspection_codes(_work(minor, "tech_b")) == []


def test_6_7_8_rejection_brings_it_back_on_the_same_row_and_resubmission_hides_it_again(minor):
    header = _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
                     "SCHEDULE_INSPECTION", "SUBMITTED", minor_equipment_id=minor["equipment_a"].id)
    assert _inspection_codes(_work(minor, "tech_b")) == []

    header.status = "REJECTED"                       # the Supervisor rejects it
    minor["db"].commit()

    work = _work(minor, "tech_b")
    item = next(i for i in work.inspection_items if i.template_id == minor["make_x"].id)
    assert item.existing_checksheet_id == header.id  # the SAME row resumes
    assert item.existing_status == "REJECTED"
    assert len(work.inspection_items) == 1           # and only that make, not its alternative

    header.status = "SUBMITTED"                      # corrected and resubmitted
    minor["db"].commit()
    assert _inspection_codes(_work(minor, "tech_b")) == []
    assert minor["db"].query(ChecksheetHeader).count() == 1   # still one row, start to finish


# ======================================================== 9-10: the boundary is the shed visit ==

def test_9_the_same_locomotive_next_visit_gets_fresh_work(minor):
    _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
            "SCHEDULE_INSPECTION", "SUBMITTED", minor_equipment_id=minor["equipment_a"].id)
    _active(minor["monkeypatch"], [_visit(), _visit(OTHER_VISIT)])   # same loco, same IA, new visit

    assert _inspection_codes(_work(minor, "tech_b", visit_id=VISIT)) == []
    fresh = _inspection_codes(_work(minor, "tech_b", visit_id=OTHER_VISIT))
    assert sorted(fresh) == sorted([minor["make_x"].id, minor["make_y"].id])


def test_10_the_same_locomotive_on_a_different_schedule_is_independent(minor):
    """An IA checksheet never settles an IB requirement: different visit, different package."""
    _applicability(minor["db"], minor["make_x"].id, "SCHEDULE_INSPECTION", variant="IB")
    _applicability(minor["db"], minor["make_y"].id, "SCHEDULE_INSPECTION", variant="IB")
    _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
            "SCHEDULE_INSPECTION", "SUBMITTED", minor_equipment_id=minor["equipment_a"].id)
    _active(minor["monkeypatch"], [_visit(), _visit(OTHER_VISIT, variant="IB")])

    assert _inspection_codes(_work(minor, "tech_b", visit_id=VISIT)) == []
    assert len(_work(minor, "tech_b", visit_id=OTHER_VISIT).inspection_items) == 2


# ============================================================================ 11: DRAFT stays put ==

def test_11_a_draft_stays_visible_and_is_resumed_never_duplicated(minor):
    """Unchanged behaviour, re-asserted: a DRAFT is still actionable work, it comes back with its
    own id to resume, and a second create for it is refused."""
    draft = _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
                    "SCHEDULE_INSPECTION", "DRAFT", minor_equipment_id=minor["equipment_a"].id)

    work = _work(minor, "tech_b")
    item = next(i for i in work.inspection_items if i.template_id == minor["make_x"].id)
    assert item.existing_checksheet_id == draft.id and item.existing_status == "DRAFT"

    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(minor["db"], ChecksheetHeaderCreate(
            locomotive_id=minor["loco"].id, section_id=minor["m2"].id, template_id=minor["make_x"].id,
            work_type="IA", values=[], shed_visit_id=VISIT, schedule_family="MINOR",
            schedule_variant="IA", workflow_stage_type="SCHEDULE_INSPECTION"), minor["tech_b"])
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_EXISTS"
    assert minor["db"].query(ChecksheetHeader).count() == 1


# ================================================================= 12-14: Minor TB / Inspection / TA ==

def test_12_a_submitted_test_before_is_no_longer_actionable_for_anyone(minor):
    tb = _header(minor["db"], minor["loco"].id, minor["shift"].id, minor["tbta"].id,
                 "TEST_BEFORE", "SUBMITTED")

    work = _work(minor, "shift_tech")
    assert work.test_before.available is False
    assert work.test_before.locked_reason == "Already submitted for this shed visit."
    assert work.test_before.existing_checksheet_id == tb.id

    tb.status = "REJECTED"                            # rejected -> back to the floor, same row
    minor["db"].commit()
    work = _work(minor, "shift_tech")
    assert work.test_before.available is True
    assert work.test_before.existing_checksheet_id == tb.id


def test_12b_a_second_test_before_cannot_be_created_for_the_visit(minor):
    _header(minor["db"], minor["loco"].id, minor["shift"].id, minor["tbta"].id, "TEST_BEFORE", "SUBMITTED")

    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(minor["db"], ChecksheetHeaderCreate(
            locomotive_id=minor["loco"].id, section_id=minor["shift"].id, template_id=minor["tbta"].id,
            work_type="IA", values=[], shed_visit_id=VISIT, schedule_family="MINOR",
            schedule_variant="IA", workflow_stage_type="TEST_BEFORE"), minor["shift_tech"])

    assert exc.value.detail["code"] == CHECKSHEET_ALREADY_SUBMITTED
    assert minor["db"].query(ChecksheetHeader).filter_by(workflow_stage_type="TEST_BEFORE").count() == 1


def test_14_a_submitted_test_after_is_no_longer_actionable(minor):
    _header(minor["db"], minor["loco"].id, minor["shift"].id, minor["tbta"].id, "TEST_BEFORE", "SUBMITTED")
    _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
            "SCHEDULE_INSPECTION", "SUBMITTED", minor_equipment_id=minor["equipment_a"].id)
    ta = _header(minor["db"], minor["loco"].id, minor["shift"].id, minor["tbta"].id, "TEST_AFTER", "SUBMITTED")

    work = _work(minor, "shift_tech")
    assert work.test_after.available is False
    assert work.test_after.locked_reason == "Already submitted for this shed visit."
    assert work.test_after.existing_checksheet_id == ta.id


def test_20_an_admin_skipped_test_before_shows_no_actionable_work(minor):
    """A skipped Test Before has no checksheet to fill and never gains one - the skip reason is
    what the technician sees, not an 'already submitted' one."""
    _active(minor["monkeypatch"], [dict(_visit(), test_before_skipped=True)])

    work = _work(minor, "shift_tech")
    assert work.test_before.available is False
    assert work.test_before.locked_reason == "Test Before was skipped for this shed visit."
    assert work.test_before.existing_checksheet_id is None


# ================================================== 18-19: alternative performas (pantograph make) ==

def test_18_submitting_one_make_hides_the_alternative_make(minor):
    """Both makes are offered until one is opened; then only that one is the requirement, and once
    it is submitted neither make is offered."""
    assert len(_work(minor, "tech_b").inspection_items) == 2

    _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_y"].id,
            "SCHEDULE_INSPECTION", "SUBMITTED", minor_equipment_id=minor["equipment_a"].id)

    assert _work(minor, "tech_b").inspection_items == []


def test_19_a_rejected_make_resumes_that_same_make_not_the_other(minor):
    header = _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_y"].id,
                     "SCHEDULE_INSPECTION", "REJECTED", minor_equipment_id=minor["equipment_a"].id)

    work = _work(minor, "tech_b")

    assert [i.template_id for i in work.inspection_items] == [minor["make_y"].id]
    assert work.inspection_items[0].existing_checksheet_id == header.id
    # Switching make after the fact is not offered: MAKE-X is simply not in the list.
    assert minor["make_x"].id not in [i.template_id for i in work.inspection_items]


# ==================================================================== 15-17: MAJOR patterns A/B/C ==

@pytest.fixture()
def major(db, monkeypatch):
    """A Major (IOH) visit with all three patterns configured for one section:
    A - equipment with one template; B - the section's equipment-less direct template is tested in
    its own section; C - equipment with GC + OVERHAUL templates."""
    section = _section(db, "M35-TM")
    loco = _loco(db, "39160")
    equipment_a = Equipment(equipment_code="AUX", equipment_name="Aux", is_active=True)
    equipment_c = Equipment(equipment_code="TM", equipment_name="Traction Motor", is_active=True)
    db.add_all([equipment_a, equipment_c]); db.commit()
    db.refresh(equipment_a); db.refresh(equipment_c)
    for equipment in (equipment_a, equipment_c):
        db.add(SectionEquipmentMap(section_id=section.id, equipment_id=equipment.id,
                                   technology="3-Phase", is_active=True))
    db.commit()

    pattern_a = _template(db, section.id, "AUX_T", equipment_id=equipment_a.id)
    gc = _template(db, section.id, "TM_GC", equipment_id=equipment_c.id, maintenance_type="GC")
    overhaul = _template(db, section.id, "TM_OH", equipment_id=equipment_c.id, maintenance_type="OVERHAUL")

    _active(monkeypatch, [_visit(visit_id=VISIT, variant="IOH", family="MAJOR", loco="39160")])
    return {"db": db, "monkeypatch": monkeypatch, "loco": loco, "section": section,
            "equipment_a": equipment_a, "equipment_c": equipment_c,
            "pattern_a": pattern_a, "gc": gc, "overhaul": overhaul,
            "tech": _user(db, section.id, "MAJ1")}


def _major_header(world, template, status, equipment_id=None, maintenance_type=None):
    return _header(world["db"], world["loco"].id, world["section"].id, template.id, None, status,
                   visit_id=VISIT, variant="IOH", family="MAJOR",
                   equipment_id=equipment_id, maintenance_type=maintenance_type)


def test_15_major_pattern_a_submitted_equipment_checksheet_disappears(major):
    work = get_checksheet_work(major["db"], VISIT, major["tech"])
    assert major["pattern_a"].id in [i.template_id for i in work.major_equipment_items]

    header = _major_header(major, major["pattern_a"], "SUBMITTED", equipment_id=major["equipment_a"].id)

    work = get_checksheet_work(major["db"], VISIT, major["tech"])
    assert major["pattern_a"].id not in [i.template_id for i in work.major_equipment_items]

    header.status = "REJECTED"
    major["db"].commit()
    work = get_checksheet_work(major["db"], VISIT, major["tech"])
    item = next(i for i in work.major_equipment_items if i.template_id == major["pattern_a"].id)
    assert item.existing_checksheet_id == header.id and item.existing_status == "REJECTED"


def test_16_major_pattern_b_direct_checksheet_disappears(db, monkeypatch):
    """Pattern B: a section with no equipment model at all, resolving straight to one template."""
    section = _section(db, "M6-HR")
    loco = _loco(db, "39160")
    direct = _template(db, section.id, "M6_DIRECT")
    tech = _user(db, section.id, "M6TECH")
    _active(monkeypatch, [_visit(visit_id=VISIT, variant="IOH", family="MAJOR", loco="39160")])

    work = get_checksheet_work(db, VISIT, tech)
    assert work.major_direct_item is not None and work.major_direct_item.template_id == direct.id

    header = _header(db, loco.id, section.id, direct.id, None, "SUBMITTED",
                     visit_id=VISIT, variant="IOH", family="MAJOR")

    assert get_checksheet_work(db, VISIT, tech).major_direct_item is None

    header.status = "REJECTED"
    db.commit()
    resumed = get_checksheet_work(db, VISIT, tech).major_direct_item
    assert resumed is not None and resumed.existing_checksheet_id == header.id


def test_17_major_pattern_c_maintenance_type_settles_only_its_own_choice(major):
    """A submitted GC checksheet must not settle the Overhaul requirement for the same equipment."""
    work = get_checksheet_work(major["db"], VISIT, major["tech"])
    choice = next(c for c in work.major_choice_items if c.equipment_id == major["equipment_c"].id)
    assert sorted(o.maintenance_type for o in choice.choices) == ["GC", "OVERHAUL"]

    _major_header(major, major["gc"], "SUBMITTED",
                  equipment_id=major["equipment_c"].id, maintenance_type="GC")

    work = get_checksheet_work(major["db"], VISIT, major["tech"])
    choice = next(c for c in work.major_choice_items if c.equipment_id == major["equipment_c"].id)
    assert [o.maintenance_type for o in choice.choices] == ["OVERHAUL"]

    overhaul_header = _major_header(major, major["overhaul"], "SUBMITTED",
                                    equipment_id=major["equipment_c"].id, maintenance_type="OVERHAUL")

    work = get_checksheet_work(major["db"], VISIT, major["tech"])
    assert [c for c in work.major_choice_items if c.equipment_id == major["equipment_c"].id] == []

    overhaul_header.status = "REJECTED"
    major["db"].commit()
    work = get_checksheet_work(major["db"], VISIT, major["tech"])
    choice = next(c for c in work.major_choice_items if c.equipment_id == major["equipment_c"].id)
    assert [o.maintenance_type for o in choice.choices] == ["OVERHAUL"]
    assert choice.choices[0].existing_checksheet_id == overhaul_header.id


def test_major_a_stale_client_cannot_create_a_duplicate(major):
    _major_header(major, major["pattern_a"], "SUBMITTED", equipment_id=major["equipment_a"].id)

    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(major["db"], ChecksheetHeaderCreate(
            locomotive_id=major["loco"].id, section_id=major["section"].id,
            template_id=major["pattern_a"].id, equipment_id=major["equipment_a"].id,
            work_type="IOH", values=[], shed_visit_id=VISIT, schedule_family="MAJOR",
            schedule_variant="IOH"), major["tech"])

    assert exc.value.detail["code"] == CHECKSHEET_ALREADY_SUBMITTED
    assert major["db"].query(ChecksheetHeader).count() == 1


def test_major_a_previous_visits_checksheet_never_hides_this_visits_work(major):
    """Legacy Major rows carry no shed_visit_id and older visits carry a different one - neither
    may settle this visit's requirement."""
    legacy = ChecksheetHeader(
        locomotive_id=major["loco"].id, section_id=major["section"].id,
        equipment_id=major["equipment_a"].id, template_id=major["pattern_a"].id,
        technician_mobile="9000000009", status="APPROVED", shed_visit_id=None,
        schedule_family=None, schedule_variant=None, workflow_stage_type=None)
    major["db"].add(legacy)
    _header(major["db"], major["loco"].id, major["section"].id, major["pattern_a"].id, None,
            "APPROVED", visit_id=OTHER_VISIT, variant="IOH", family="MAJOR",
            equipment_id=major["equipment_a"].id)

    work = get_checksheet_work(major["db"], VISIT, major["tech"])

    assert major["pattern_a"].id in [i.template_id for i in work.major_equipment_items]


# ============================================== history is hidden from work lists, never deleted ==

def test_hidden_checksheets_are_still_readable_for_review_and_reporting(minor):
    """Nothing is deleted or altered: the integration view every downstream consumer reads -
    Supervisor review, PDFs, readiness, Shed Out, analytics - still sees the submitted row."""
    from app.services.integration_service import get_checksheets_for_visit

    header = _header(minor["db"], minor["loco"].id, minor["m2"].id, minor["make_x"].id,
                     "SCHEDULE_INSPECTION", "SUBMITTED", minor_equipment_id=minor["equipment_a"].id)

    assert _work(minor, "tech_b").inspection_items == []          # gone from the work list

    integration = get_checksheets_for_visit(minor["db"], VISIT)
    assert [item.checksheet_id for item in integration] == [header.id]
    assert integration[0].status == "SUBMITTED"
    assert minor["db"].query(ChecksheetHeader).count() == 1


def test_the_requirement_resolver_still_reports_settled_requirements(major):
    """The READY gate and Operations Dashboard's work-package snapshot must keep seeing a
    requirement after its checksheet is submitted - otherwise "satisfied" would look like "not
    required" and the gate would pass on an empty set. Hiding work must never shrink requirements.
    """
    from app.services.major_requirement_resolver import resolve_major_requirements_for_shed

    _major_header(major, major["pattern_a"], "APPROVED", equipment_id=major["equipment_a"].id)

    # Not returned as actionable work any more...
    work = get_checksheet_work(major["db"], VISIT, major["tech"])
    assert major["pattern_a"].id not in [i.template_id for i in work.major_equipment_items]

    # ...but still a requirement of the visit.
    resolved = resolve_major_requirements_for_shed(major["db"], loco_type="WAG9HC", technology="3-Phase")
    assert major["pattern_a"].id in [r.template_id for r in resolved.requirements]


def test_a_rejected_major_checksheet_can_still_be_resubmitted_through_the_create_path(major):
    """The create path validates a Major selection against full applicability, not against the
    work list - so a rejected checksheet's own template is still a valid selection to correct."""
    header = _major_header(major, major["pattern_a"], "REJECTED", equipment_id=major["equipment_a"].id)

    with pytest.raises(HTTPException) as exc:
        checksheet_service.create_checksheet(major["db"], ChecksheetHeaderCreate(
            locomotive_id=major["loco"].id, section_id=major["section"].id,
            template_id=major["pattern_a"].id, equipment_id=major["equipment_a"].id,
            work_type="IOH", values=[], shed_visit_id=VISIT, schedule_family="MAJOR",
            schedule_variant="IOH"), major["tech"])

    # Refused as a duplicate of a row that is still open - pointing at the row to correct, which
    # is the resume path, not the "already submitted" dead end.
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_EXISTS"
    assert exc.value.detail["existing_checksheet_id"] == header.id
    assert exc.value.detail["existing_status"] == "REJECTED"
