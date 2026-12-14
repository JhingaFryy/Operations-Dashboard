"""M4-HR Major (IOH/TOH) work is resolved per LOCOMOTIVE MODEL, not only per technology.

Production defect (2026-09-17, visit 15, loco 39066 WAP-7, TOH): M4-HR keeps separate equipment
records per model inside the 3-Phase group - bare codes (BF-1 ...) are WAG9HC's, "_P7" codes
(BF-1_P7 ...) are WAP-7's. The Major resolver filtered by technology only, so a WAP-7 visit was
offered BOTH sets (46 items instead of 22) and its work package required both. Picking a WAG9HC
record (BF-1, equipment 60, template 61) was then refused by the create check:
POST /checksheet/ -> 400 "Selected equipment does not match the locomotive's model."

These tests rebuild that shape and pin: the work list and the requirement snapshot offer only the
locomotive's own model; create/save/submit of the right record works; duplicates, DRAFT resume and
REJECTED resume follow the shared rules; a field of another template is refused; every other
section resolves exactly as before.
"""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.notification import Notification  # noqa: F401
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import (
    ChecksheetFieldValue,
    ChecksheetHeaderCreate,
    ChecksheetHeaderUpdate,
    ChecksheetStatus,
    ChecksheetStatusUpdate,
)
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.services import checksheet_service as service_module
from app.services import checksheet_work_service as work_module
from app.services import major_checksheet_work_service as major
from app.services.checksheet_service import change_checksheet_status, create_checksheet, update_checksheet
from app.services.checksheet_work_service import get_checksheet_work
from app.services.major_requirement_resolver import resolve_major_requirements_for_shed

pytestmark = pytest.mark.real_visit_ownership

VISIT_WAP7, VISIT_WAG9 = 15, 16
M4, M1 = 10, 9
# M4-HR 3-Phase group, exactly as live: (equipment id, code, name, template id)
M4HR = [
    (60, "BF-1", "Bogie Frame-1", 61),
    (84, "BF-1_P7", "Bogie Frame-1", 85),
    (65, "WC", "Wheel Checking", 66),                 # WAG9HC-only, no _P7 sibling
    (77, "SIHS", "Secondary Inner Helical Spring", 78),  # WAG9HC-only
    (66, "WM", "Wheel Measurement", 67),
    (89, "WM_P7", "Wheel Measurement", 90),
]
WAP7_EQUIPMENT = {84, 89}
WAG9_EQUIPMENT = {60, 65, 77, 66}


def _visit(vid, loco, variant, model):
    return ActiveShedVisitResponse(
        shed_visit_id=vid, loco_number=loco, schedule_family="MAJOR", schedule_variant=variant,
        status="IN_SHED", arrival_at=datetime(2026, 8, 28, tzinfo=timezone.utc),
        locomotive_type=model, technology="3_PHASE",
    )


@pytest.fixture()
def world(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    db.add_all([Section(id=M4, name="M4-HR"), Section(id=M1, name="M1-HR")])
    users = {
        "tech": User(id=1, employee_id="M4TECH", name="Vinay", mobile="9000000001", email=None,
                     password_hash="x", role="Technician", is_active=True, section_id=M4),
        "tech2": User(id=2, employee_id="M4TECH2", name="Other", mobile="9000000002", email=None,
                      password_hash="x", role="Technician", is_active=True, section_id=M4),
        "m1": User(id=3, employee_id="M1TECH", name="M1", mobile="9000000003", email=None,
                   password_hash="x", role="Technician", is_active=True, section_id=M1),
        "sup": User(id=4, employee_id="M4SUP", name="Sup", mobile="9000000004", email=None,
                    password_hash="x", role="Supervisor", is_active=True, section_id=M4),
    }
    db.add_all(users.values())
    db.add_all([
        Locomotive(id=115, loco_number="39066", loco_model="WAP-7", technology="3_PHASE", is_active=True),
        Locomotive(id=116, loco_number="31001", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
    ])
    db.commit()
    for eq_id, code, name, tpl_id in M4HR:
        db.add(Equipment(id=eq_id, equipment_code=code, equipment_name=name, is_active=True))
        db.flush()
        db.add(SectionEquipmentMap(section_id=M4, equipment_id=eq_id, technology="3-Phase", is_active=True))
        db.add(ChecksheetTemplate(id=tpl_id, template_code=str(tpl_id), version=1, equipment_id=eq_id,
                                  technology="3_PHASE", template_name=f"Checksheet for {name}", is_active=True))
        db.flush()
        for n in range(2):
            db.add(TemplateField(id=tpl_id * 10 + n, template_id=tpl_id, field_key=f"f{n}", field_label=f"{code} point {n}",
                                 field_type="text", display_order=n + 1, required=True, is_active=True, page_number=1))
    # A working Pattern A section with no model convention (like M1-HR): bare code, every model.
    db.add(Equipment(id=130, equipment_code="HRPT", equipment_name="HR Pantograph", is_active=True))
    db.flush()
    db.add(SectionEquipmentMap(section_id=M1, equipment_id=130, technology="3-Phase", is_active=True))
    db.add(ChecksheetTemplate(id=131, template_code="131", version=1, equipment_id=130, technology="3_PHASE",
                              template_name="Checksheet for HR Pantograph", is_active=True))
    db.flush()
    db.add(TemplateField(id=1310, template_id=131, field_key="f0", field_label="HRPT point", field_type="text",
                         display_order=1, required=True, is_active=True, page_number=1))
    db.commit()

    visits = [_visit(VISIT_WAP7, "39066", "TOH", "WAP-7"), _visit(VISIT_WAG9, "31001", "IOH", "WAG9HC")]
    monkeypatch.setattr(service_module, "list_active_shed_visits", lambda db, schedule_family=None: list(visits))
    monkeypatch.setattr(work_module, "list_active_shed_visits", lambda db, schedule_family=None: list(visits))
    yield {"db": db, "users": users, "visits": visits}
    db.close()


def _payload(tpl, eq, *, visit=VISIT_WAP7, loco=115, section=M4, variant="TOH", values=None):
    return ChecksheetHeaderCreate(
        locomotive_id=loco, section_id=section, template_id=tpl, equipment_id=eq, work_type=variant,
        values=values or [], shed_visit_id=visit, schedule_family="MAJOR", schedule_variant=variant,
        workflow_stage_type=None,
    )


def _values(tpl, text="OK"):
    return [ChecksheetFieldValue(field_id=tpl * 10 + n, value=text) for n in range(2)]


def _submit(w, header_id, user="tech"):
    return change_checksheet_status(w["db"], header_id, ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), w["users"][user])


# ======================================================================== resolution ==

def test_m4hr_toh_work_for_a_wap7_offers_only_the_wap7_records(world):
    work = get_checksheet_work(world["db"], VISIT_WAP7, world["users"]["tech"])
    assert work.major_status == "OK"
    assert {(i.equipment_id, i.template_id) for i in work.major_equipment_items} == {(84, 85), (89, 90)}
    # Before the fix the list also held 60/65/77/66 - two identical-looking "Bogie Frame-1" rows.
    assert [i.equipment_name for i in work.major_equipment_items].count("Bogie Frame-1") == 1


def test_m4hr_ioh_work_for_a_wag9hc_offers_only_the_wag9hc_records(world):
    work = get_checksheet_work(world["db"], VISIT_WAG9, world["users"]["tech"])
    assert {i.equipment_id for i in work.major_equipment_items} == WAG9_EQUIPMENT


def test_requirement_snapshot_is_per_model_and_other_sections_are_unchanged(world):
    db = world["db"]
    for loco_type, expected in (("WAP7", WAP7_EQUIPMENT), ("WAP-7", WAP7_EQUIPMENT), ("WAG9HC", WAG9_EQUIPMENT)):
        reqs = resolve_major_requirements_for_shed(db, loco_type=loco_type, technology="3_PHASE").requirements
        assert {r.equipment_id for r in reqs if r.section_name == "M4-HR"} == expected, loco_type
        assert [(r.equipment_id, r.template_id) for r in reqs if r.section_name == "M1-HR"] == [(130, 131)], loco_type
    # A caller that names no model keeps the previous, unfiltered answer.
    unfiltered = major.resolve_major_checksheet_work(db, M4, "M4-HR", "3_PHASE")
    assert {i.equipment_id for i in unfiltered.equipment_items} == WAP7_EQUIPMENT | WAG9_EQUIPMENT


# ============================================================================ lifecycle ==

def test_the_exact_production_request_is_still_refused(world):
    """equipment 60 / template 61 is WAG9HC's Bogie Frame-1: never valid for loco 39066. It is now
    refused one step earlier - it is no longer Major work for this locomotive at all - and the
    model check behind it still holds for any path that bypasses the resolver."""
    with pytest.raises(HTTPException) as exc:
        create_checksheet(world["db"], _payload(61, 60, values=_values(61)), world["users"]["tech"])
    assert exc.value.status_code == 400
    assert "not Major work resolved for section M4-HR" in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        service_module._ensure_equipment_technology_matches_locomotive(world["db"], 60, 115)
    assert exc.value.detail == "Selected equipment does not match the locomotive's model."
    assert world["db"].query(ChecksheetHeader).count() == 0


def test_create_save_and_submit_the_wap7_record(world):
    db, tech = world["db"], world["users"]["tech"]
    created = create_checksheet(db, _payload(85, 84), tech)
    assert (created["status"], created["equipment_id"], created["template_id"]) == ("DRAFT", 84, 85)
    update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=_values(85)), tech)
    submitted = _submit(world, created["id"])
    assert submitted["status"] == "SUBMITTED"
    assert {v["field_id"] for v in submitted["values"]} == {850, 851}
    # The submitted requirement leaves the work list for everyone in the section.
    work = get_checksheet_work(db, VISIT_WAP7, world["users"]["tech2"])
    assert {i.equipment_id for i in work.major_equipment_items} == {89}


def test_the_same_visit_template_and_equipment_cannot_be_duplicated(world):
    db, tech = world["db"], world["users"]["tech"]
    created = create_checksheet(db, _payload(85, 84, values=_values(85)), tech)
    _submit(world, created["id"])
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(85, 84, values=_values(85)), world["users"]["tech2"])
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_SUBMITTED"
    assert db.query(ChecksheetHeader).count() == 1


def test_an_open_draft_is_resumed_not_duplicated(world):
    db, tech = world["db"], world["users"]["tech"]
    draft = create_checksheet(db, _payload(85, 84), tech)
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(85, 84), tech)
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_EXISTS"
    assert exc.value.detail["existing_checksheet_id"] == draft["id"]
    work = get_checksheet_work(db, VISIT_WAP7, tech)
    item = next(i for i in work.major_equipment_items if i.equipment_id == 84)
    assert item.existing_checksheet_id == draft["id"]


def test_a_rejected_checksheet_is_corrected_and_resubmitted_on_the_same_row(world):
    db, tech, sup = world["db"], world["users"]["tech"], world["users"]["sup"]
    created = create_checksheet(db, _payload(85, 84, values=_values(85)), tech)
    _submit(world, created["id"])
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.UNDER_REVIEW), sup)
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.REJECTED,
                                                                        rejection_reason="Recheck"), sup)
    work = get_checksheet_work(db, VISIT_WAP7, tech)
    assert next(i for i in work.major_equipment_items if i.equipment_id == 84).existing_checksheet_id == created["id"]
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(85, 84, values=_values(85)), tech)
    assert exc.value.detail["code"] == "CHECKSHEET_ALREADY_EXISTS"
    update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=_values(85, "Rechecked")), tech)
    again = _submit(world, created["id"])
    assert (again["id"], again["status"]) == (created["id"], "SUBMITTED")
    assert db.query(ChecksheetHeader).count() == 1


# ======================================================================= field ownership ==

def test_a_field_of_another_template_is_refused_on_create_and_on_update(world):
    db, tech = world["db"], world["users"]["tech"]
    foreign = [ChecksheetFieldValue(field_id=850, value="OK"), ChecksheetFieldValue(field_id=610, value="WAG9 field")]
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(85, 84, values=foreign), tech)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "FIELD_NOT_IN_TEMPLATE" and exc.value.detail["field_ids"] == [610]
    assert db.query(ChecksheetHeader).count() == 0

    created = create_checksheet(db, _payload(85, 84, values=_values(85)), tech)
    with pytest.raises(HTTPException) as exc:
        update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=foreign), tech)
    assert exc.value.detail["field_ids"] == [610]
    db.rollback()
    stored = {v.field_id for v in db.query(ChecksheetValue).filter_by(checksheet_id=created["id"])}
    assert stored == {850, 851}


# ================================================================ other sections untouched ==

def test_a_working_pattern_a_section_is_unaffected(world):
    db, m1 = world["db"], world["users"]["m1"]
    for visit in (VISIT_WAP7, VISIT_WAG9):
        work = get_checksheet_work(db, visit, m1)
        assert [(i.equipment_id, i.template_id) for i in work.major_equipment_items] == [(130, 131)]
    created = create_checksheet(db, _payload(131, 130, section=M1,
                                             values=[ChecksheetFieldValue(field_id=1310, value="OK")]), m1)
    assert _submit(world, created["id"], user="m1")["status"] == "SUBMITTED"


# ================================================== model vocabulary and the set sizes ==
# Loco Master names the same machines differently from BL-DCMS ("WAG9H" for WAG9HC, "WAP5AB" for
# WAP-5) and forwards its own spelling on every work-package resolution. These pin that the
# spelling never changes WHICH equipment a locomotive gets - and that the two WAG9HC-only
# checkpoints stay WAG9HC-only.
#
# Why the counts differ at all (audited 2026-09-18 against the source performas): WC "Wheel
# Checking" is page 6 of the WAG-9HC sheet and has no page on the WAP-7 sheet at all, and SIHS
# "Secondary Inner Helical Spring" is page 23 of the WAG-9HC sheet - the WAP-7 sheet carries only
# the secondary OUTER spring (see scripts/seed_secondary_outer_helical_spring_p7_template.py's own
# note). A future "normalisation" of the two package sizes would delete real inspection work.

WAG9HC_ONLY = {65, 77}  # WC, SIHS - no _P7 sibling exists, by source


@pytest.mark.parametrize("spelling", ["WAG9HC", "WAG9H", "wag9-h", " WAG9H "])
def test_every_wag9hc_spelling_resolves_the_same_m4hr_set(world, spelling):
    resolution = major.resolve_major_checksheet_work(
        world["db"], M4, "M4-HR", "3_PHASE", loco_model=spelling)

    assert {i.equipment_id for i in resolution.equipment_items} == WAG9_EQUIPMENT


@pytest.mark.parametrize("spelling", ["WAP-7", "WAP7", "wap7"])
def test_every_wap7_spelling_resolves_the_same_m4hr_set(world, spelling):
    resolution = major.resolve_major_checksheet_work(
        world["db"], M4, "M4-HR", "3_PHASE", loco_model=spelling)

    assert {i.equipment_id for i in resolution.equipment_items} == WAP7_EQUIPMENT


def test_the_two_wag9hc_only_checkpoints_are_never_offered_to_a_wap7(world):
    wap7 = major.resolve_major_checksheet_work(world["db"], M4, "M4-HR", "3_PHASE", loco_model="WAP7")
    wag9h = major.resolve_major_checksheet_work(world["db"], M4, "M4-HR", "3_PHASE", loco_model="WAG9H")

    assert WAG9HC_ONLY & {i.equipment_id for i in wap7.equipment_items} == set()
    assert WAG9HC_ONLY <= {i.equipment_id for i in wag9h.equipment_items}
    assert len(wag9h.equipment_items) == len(wap7.equipment_items) + len(WAG9HC_ONLY)


def test_no_model_ever_receives_another_models_equipment(world):
    wap7 = {i.equipment_id for i in major.resolve_major_checksheet_work(
        world["db"], M4, "M4-HR", "3_PHASE", loco_model="WAP7").equipment_items}
    wag9h = {i.equipment_id for i in major.resolve_major_checksheet_work(
        world["db"], M4, "M4-HR", "3_PHASE", loco_model="WAG9H").equipment_items}

    assert wap7 & wag9h == set()


@pytest.mark.parametrize("variant", ["IOH", "TOH"])
@pytest.mark.parametrize("loco_type,expected", [("WAG9H", WAG9_EQUIPMENT), ("WAP7", WAP7_EQUIPMENT)])
def test_ioh_and_toh_snapshot_the_same_per_model_set(world, variant, loco_type, expected):
    """work_type is header metadata: IOH and TOH resolve identically for the same locomotive."""
    reqs = resolve_major_requirements_for_shed(
        world["db"], loco_type=loco_type, technology="3_PHASE").requirements

    assert {r.equipment_id for r in reqs if r.section_name == "M4-HR"} == expected


@pytest.mark.parametrize("spelling", ["WAP-5", "WAP5AB"])
def test_wap5_currently_falls_back_to_the_bare_equipment_set(world, spelling):
    """Documents today's policy, not an endorsement of it: WAP-5 carries no suffix of its own, so
    it receives the bare (WAG9HC) set including WC and SIHS. Flagged for separate review - if WAP-5
    is given its own equipment set, this test changes with it."""
    resolution = major.resolve_major_checksheet_work(
        world["db"], M4, "M4-HR", "3_PHASE", loco_model=spelling)

    assert {i.equipment_id for i in resolution.equipment_items} == WAG9_EQUIPMENT
