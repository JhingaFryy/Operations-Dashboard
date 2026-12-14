"""M1-HR 3_PHASE Minor Schedule Inspection on the section-generic architecture (migrations 028/030):
synthetic codes, unnumbered rows, group headings, optional HLC, required pantograph slots satisfied
by either alternative performa, schedule resolution, one instance per visit/equipment, TA gating,
work queue, integration and PDF.
"""

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.api.integration import resolve_applicability
from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionEquipment, MinorInspectionInstanceField, MinorInspectionStageConfiguration
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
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
from app.services import minor_inspection_service
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_service import change_checksheet_status, create_checksheet, update_checksheet
from app.services.checksheet_template_service import get_template_detail
from app.services.checksheet_work_service import TA_INSPECTION_CONFIGURATION_INCOMPLETE_REASON, get_checksheet_work
from app.services.pdf_service import PdfService
from tests.minor_inspection_fixtures import M1HR_JSON, load_source, seed_m1hr, seed_m2hr

BACKEND = Path(__file__).resolve().parents[1]
VISIT = 11
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
FTRTIL, SCHUNK = "FTRTIL_LX3600", "SCHUNK_WBL85HR"
MANIFEST = [
    ("FB_PANEL_CUBICLE", "FB PANEL/ CUBICLE", True), ("HB_CUBICLE_1", "HB CUBICLE-1", True),
    ("HB_CUBICLE_2", "HB CUBICLE-2", True), ("SB_CUBICLE_1", "SB CUBICLE-1", True), ("SB_CUBICLE_2", "SB CUBICLE-2", True),
    ("DRIVER_DESK_PANELS_CAB_1", "DRIVER DESK PANELS: CAB-1", True), ("DRIVER_DESK_PANELS_CAB_2", "DRIVER DESK PANELS: CAB-2", True),
    ("SIGNAL_LIGHT_FOR_EXCHANGE_SYSTEM", "SIGNAL LIGHT FOR EXCHANGE SYSTEM", True),
    ("CAB_HEATER_CREW_FAN_CAB_1", "CAB HEATER & CREW FAN: CAB-1", True), ("CAB_HEATER_CREW_FAN_CAB_2", "CAB HEATER & CREW FAN: CAB-2", True),
    ("HLC_1", "HLC-1", False), ("HLC_2", "HLC-2", False), ("TRACTION_CONVERTER", "TRACTION CONVERTER", True),
    ("AUXILIARY_CONVERTER", "Auxiliary Converter", True), ("HRPT_PT_1", "HR Pantograph PT-1", True),
    ("HRPT_PT_2", "HR Pantograph PT-2", True),
]
# performa key (None = single) -> (result checkpoints, common, IC-only)
COUNTS = {
    ("FB_PANEL_CUBICLE", None): (5, 4, 1), ("HB_CUBICLE_1", None): (7, 7, 0), ("HB_CUBICLE_2", None): (6, 6, 0),
    ("SB_CUBICLE_1", None): (8, 7, 1), ("SB_CUBICLE_2", None): (6, 5, 1), ("DRIVER_DESK_PANELS_CAB_1", None): (7, 7, 0),
    ("DRIVER_DESK_PANELS_CAB_2", None): (7, 7, 0), ("SIGNAL_LIGHT_FOR_EXCHANGE_SYSTEM", None): (3, 3, 0),
    ("CAB_HEATER_CREW_FAN_CAB_1", None): (4, 4, 0), ("CAB_HEATER_CREW_FAN_CAB_2", None): (4, 4, 0),
    ("HLC_1", None): (2, 2, 0), ("HLC_2", None): (2, 2, 0), ("TRACTION_CONVERTER", None): (1, 1, 0),
    ("AUXILIARY_CONVERTER", None): (3, 3, 0),
    ("HRPT_PT_1", FTRTIL): (32, 21, 11), ("HRPT_PT_1", SCHUNK): (32, 29, 3),
    ("HRPT_PT_2", FTRTIL): (32, 21, 11), ("HRPT_PT_2", SCHUNK): (32, 29, 3),
}


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def w(db):
    shift, m1, m2, m4 = Section(name="SHIFT"), Section(name="M1-HR"), Section(name="M2-HR"), Section(name="M4-HR")
    db.add_all([shift, m1, m2, m4])
    db.commit()
    users = {
        "m1": User(employee_id="M1TECH", name="M1", mobile="9000000101", email="m1@x.com", password_hash="x",
                   role="Technician", is_active=True, section_id=m1.id),
        "m2": User(employee_id="M2TECH", name="M2", mobile="9000000102", email="m2@x.com", password_hash="x",
                   role="Technician", is_active=True, section_id=m2.id),
        "shift": User(employee_id="SHIFT1", name="S", mobile="9000000103", email="s@x.com", password_hash="x",
                      role="Technician", is_active=True, section_id=shift.id),
        "admin": User(employee_id="ADMIN1", name="A", mobile="9000000109", email="a@x.com", password_hash="x",
                      role="Admin", is_active=True, section_id=None),
    }
    locos = {"3PH": Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True),
             "CONV": Locomotive(loco_number="22560", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True)}
    tbta = ChecksheetTemplate(template_code="3PH-TBTA", version=1, section_id=shift.id, technology="3_PHASE",
                              template_name="3 Phase Loco Test Before / Test After", is_active=True)
    db.add_all([*users.values(), *locos.values(), tbta])
    db.commit()
    for v in MINOR:
        for stage in ("TEST_BEFORE", "TEST_AFTER"):
            db.add(ChecksheetTemplateApplicability(template_id=tbta.id, schedule_family="MINOR", schedule_variant=v,
                                                   workflow_stage_type=stage, is_required=True, is_active=True))
    db.commit()
    seeded = seed_m1hr(db, m1.id)
    return {"db": db, "shift": shift, "m1": m1, "m2": m2, "m4": m4, "users": users, "locos": locos, "tbta": tbta, **seeded}


def _tpl(w, code, perf=None):
    return w["templates_by_performa"][code][perf]


def _active_visit(monkeypatch, variant, loco="30476"):
    visit = {"shed_visit_id": VISIT, "loco_number": loco, "schedule_family": "MINOR", "schedule_variant": variant,
             "status": "IN_SHED", "arrival_at": "2026-09-14T07:30:00+05:30"}
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: [visit])


def _values(w, tpl, variant, text="Done"):
    return [ChecksheetFieldValue(field_id=cp.template_field_id, value=text)
            for cp in minor_inspection_service.applicable_checkpoints(w["db"], tpl.id, variant)
            if cp.field.field_type != "group"]


def _payload(w, tpl, variant, values=None, visit=VISIT, loco="3PH", section=None):
    return ChecksheetHeaderCreate(locomotive_id=w["locos"][loco].id, section_id=section or tpl.section_id,
                                  template_id=tpl.id, work_type=variant, values=values or [], shed_visit_id=visit,
                                  schedule_family="MINOR", schedule_variant=variant, workflow_stage_type="SCHEDULE_INSPECTION")


def _open_and_submit(w, tpl, variant, user="m1"):
    created = create_checksheet(w["db"], _payload(w, tpl, variant, _values(w, tpl, variant)), w["users"][user])
    change_checksheet_status(w["db"], created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), w["users"][user])
    return created


# ======================================================================= TRANSCRIPTION ==

def test_manifest_counts_and_required_flags():
    data = load_source(M1HR_JSON)
    assert [(e["code"], e["name"], e["required"]) for e in data["equipment"]] == MANIFEST
    assert not any(e["code_is_printed"] for e in data["equipment"])
    for e in data["equipment"]:
        for p in e["performas"]:
            results = [c for c in p["checkpoints"] if not c["is_group"]]
            common = sum(1 for c in results if len(c["variants"]) == 5)
            assert (len(results), common, len(results) - common) == COUNTS[(e["code"], p["key"])], (e["code"], p["key"])
    non_panto = [c for e in data["equipment"] if len(e["performas"]) == 1 for c in e["performas"][0]["checkpoints"]]
    assert len(non_panto) == 65 and sum(1 for c in non_panto if c["sch"] == "IC") == 3


def test_source_numbering_irregularities_preserved_not_renumbered():
    eq = {e["code"]: e for e in load_source(M1HR_JSON)["equipment"]}
    rows = lambda code, i=0: [c.get("sr") for c in eq[code]["performas"][i]["checkpoints"]]  # noqa: E731
    assert rows("HB_CUBICLE_1") == ["2", "3", "4", "5", "6", "7", "8"]
    assert rows("HB_CUBICLE_2") == ["1", "2", "3", "4", None, "5"]
    assert rows("SB_CUBICLE_1") == ["1", "2", "3", "4", "5", None, "6", "7"]
    assert rows("CAB_HEATER_CREW_FAN_CAB_1") == ["1", None, "2", "3"]
    assert rows("HLC_1") == ["1", "2"] and rows("HLC_2") == ["3", "4"]
    schunk = rows("HRPT_PT_1", 1)
    assert schunk.count("22") == 2
    ftrtil = eq["HRPT_PT_1"]["performas"][0]["checkpoints"]
    assert [c.get("sr") for c in ftrtil[:6]] == ["1", "2", "3", "4", None, "5"]


def test_group_headings_are_structural_and_scheduled_correctly():
    eq = {e["code"]: e for e in load_source(M1HR_JSON)["equipment"]}
    ftrtil = eq["HRPT_PT_1"]["performas"][0]["checkpoints"]
    groups = {c["key"]: c for c in ftrtil if c["is_group"]}
    assert groups["lubrication"]["sr"] == "13" and groups["lubrication"]["variants"] == ("IA0", "IC", "IC0")
    assert groups["roof"]["sch"] is None and groups["roof"]["variants"] == MINOR
    lub_children = [c["sr"] for c in ftrtil if c["parent_order"] == groups["lubrication"]["display_order"]]
    assert lub_children == ["14", "15", "16", "17", "18", "19", "20", "21"]
    row22 = next(c for c in ftrtil if c.get("sr") == "22")
    assert row22["parent_order"] is None and row22["variants"] == ("IA0", "IC", "IC0")


def test_handwriting_never_seeded():
    handwritten = {"N/A", "NIL", "Isolate", "Tighlened", "Nomal", "Ensrd", "U/W", "Clead Tight", "working", "No Crack",
                   "Checked OK", "Not Available", "5.0 Kg/Cm2", "7 Sec"}
    data = load_source(M1HR_JSON)
    for e in data["equipment"]:
        for p in e["performas"]:
            for c in p["checkpoints"]:
                assert c.get("standard") not in handwritten
                assert set(c) >= {"activity"}
                assert "work_done" not in c and "remarks" not in c


def test_migration_032_is_exactly_the_generator_output(tmp_path):
    out = tmp_path / "032_seed_m1hr_3phase_minor_inspection.sql"
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(M1HR_JSON),
                    "--section-code", "M1-HR", "--template-prefix", "MINSP-M1HR-3PH",
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")], check=True)
    assert out.read_text() == (BACKEND / "migrations" / "032_seed_m1hr_3phase_minor_inspection.sql").read_text()


# ========================================================================== DIRECTORY ==

def test_directory_order_codes_labels_and_no_legacy_rows(w):
    rows = (w["db"].query(MinorInspectionEquipment).filter_by(section_id=w["m1"].id)
            .order_by(MinorInspectionEquipment.display_order).all())
    assert [(r.source_code, r.name) for r in rows] == [(c, n) for c, n, _ in MANIFEST]
    assert [r.display_label for r in rows] == [n for _, n, _ in MANIFEST]     # synthetic codes never shown
    assert w["db"].query(Equipment).count() == 0
    assert w["db"].query(ChecksheetTemplate).filter(ChecksheetTemplate.minor_inspection_equipment_id.isnot(None)).count() == 18


def test_same_source_code_allowed_in_another_section_not_twice_in_m1hr(w):
    db = w["db"]
    db.add(MinorInspectionEquipment(section_id=w["m4"].id, technology="3_PHASE", source_code="HB_CUBICLE_1", name="x", display_order=1))
    db.commit()
    db.add(MinorInspectionEquipment(section_id=w["m1"].id, technology="3_PHASE", source_code="HB_CUBICLE_1", name="dup", display_order=99))
    with pytest.raises(IntegrityError):
        db.commit()


def test_hlc_optional_everything_else_required(w):
    db = w["db"]
    for code, _name, required in MANIFEST:
        for tpl in w["templates_by_performa"][code].values():
            flags = {a.is_required for a in db.query(ChecksheetTemplateApplicability).filter_by(template_id=tpl.id)}
            assert flags == {required}, code


def test_group_fields_carry_no_result_and_children_are_linked(w):
    tpl = _tpl(w, "HRPT_PT_1", FTRTIL)
    fields = {f.display_order: f for f in w["fields_by_template"][tpl.id]}
    lub = next(f for f in fields.values() if f.field_label == "Perform the cleaning and Lubrication.")
    assert lub.field_type == "group" and lub.required is False and lub.standard_value is None
    assert sorted(f.field_label for f in fields.values() if f.parent_field_id == lub.id)[0] == "Bearings through the lubricating Nipple."
    assert sum(1 for f in fields.values() if f.parent_field_id == lub.id) == 8


# ========================================================================== SCHEDULES ==

@pytest.mark.parametrize("variant", MINOR)
def test_resolved_result_counts_per_variant(w, variant):
    for (code, perf), (total, common, _ic) in COUNTS.items():
        n = minor_inspection_service.result_checkpoint_count(w["db"], _tpl(w, code, perf).id, variant)
        assert n == (common if variant in ("IA", "IB") else total), (code, perf, variant)


def test_template_detail_hides_ic_rows_and_their_heading_for_ia(w):
    tpl = _tpl(w, "HRPT_PT_1", FTRTIL)
    ia = get_template_detail(w["db"], tpl.id, schedule_variant="IA")
    ia0 = get_template_detail(w["db"], tpl.id, schedule_variant="IA0")
    assert "Perform the cleaning and Lubrication." not in [f["field_label"] for f in ia["fields"]]
    assert "Perform the cleaning and Lubrication." in [f["field_label"] for f in ia0["fields"]]
    assert "Roof & Roof Bar" in [f["field_label"] for f in ia["fields"]]
    assert ia0["minor_inspection_equipment"]["display_label"] == "HR Pantograph PT-1"
    assert ia0["minor_inspection_equipment"]["performa_variant"] == "FTRTIL LX3600 make HRPT"


# ============================================================ INSTANCES / ALTERNATIVES ==

def test_one_instance_per_visit_and_equipment_across_alternative_performas(w, monkeypatch):
    db, tech = w["db"], w["users"]["m1"]
    create_checksheet(db, _payload(w, _tpl(w, "HRPT_PT_1", FTRTIL), "IB"), tech)
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, _payload(w, _tpl(w, "HRPT_PT_1", SCHUNK), "IB"), tech)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "CHECKSHEET_ALREADY_EXISTS"
    with pytest.raises(HTTPException):
        create_checksheet(db, _payload(w, _tpl(w, "HRPT_PT_1", FTRTIL), "IB"), tech)
    create_checksheet(db, _payload(w, _tpl(w, "HRPT_PT_2", SCHUNK), "IB"), tech)       # other slot: allowed
    create_checksheet(db, _payload(w, _tpl(w, "HRPT_PT_1", SCHUNK), "IB", visit=35), tech)  # future visit: allowed
    assert db.query(ChecksheetHeader).count() == 3


def test_work_queue_offers_both_performas_until_one_is_opened(w, monkeypatch):
    _active_visit(monkeypatch, "IB")
    items = get_checksheet_work(w["db"], VISIT, w["users"]["m1"]).inspection_items
    assert len(items) == 18
    pt1 = [i for i in items if i.minor_inspection_equipment_label == "HR Pantograph PT-1"]
    assert sorted(i.minor_inspection_performa_variant for i in pt1) == ["FTRTIL LX3600 make HRPT", "Schunk - WBL 85 HR Make HRPT"]
    assert [i.minor_inspection_equipment_label for i in items][:3] == ["FB PANEL/ CUBICLE", "HB CUBICLE-1", "HB CUBICLE-2"]

    created = create_checksheet(w["db"], _payload(w, _tpl(w, "HRPT_PT_1", SCHUNK), "IB"), w["users"]["m1"])
    items = get_checksheet_work(w["db"], VISIT, w["users"]["m1"]).inspection_items
    pt1 = [i for i in items if i.minor_inspection_equipment_label == "HR Pantograph PT-1"]
    assert len(pt1) == 1 and pt1[0].minor_inspection_performa_variant == "Schunk - WBL 85 HR Make HRPT"
    assert pt1[0].existing_checksheet_id == created["id"]
    assert len([i for i in items if i.minor_inspection_equipment_label == "HR Pantograph PT-2"]) == 2


def test_rejected_resubmission_same_row_and_optional_hlc_follows_normal_lifecycle(w):
    db, tech, admin = w["db"], w["users"]["m1"], w["users"]["admin"]
    hlc = _open_and_submit(w, _tpl(w, "HLC_1"), "IC0")
    change_checksheet_status(db, hlc["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.UNDER_REVIEW), admin)
    change_checksheet_status(db, hlc["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.REJECTED, rejection_reason="redo"), admin)
    update_checksheet(db, hlc["id"], ChecksheetHeaderUpdate(values=_values(w, _tpl(w, "HLC_1"), "IC0", "Found Proper")), tech)
    again = change_checksheet_status(db, hlc["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)
    assert again["status"] == "SUBMITTED" and again["id"] == hlc["id"]
    assert db.query(ChecksheetHeader).count() == 1


# ============================================================================ TA GATE ==

def _submit_tb(w, variant):
    w["db"].add(ChecksheetHeader(locomotive_id=w["locos"]["3PH"].id, section_id=w["shift"].id, template_id=w["tbta"].id,
                                 technician_mobile="9000000103", status="SUBMITTED", shed_visit_id=VISIT,
                                 schedule_family="MINOR", schedule_variant=variant, workflow_stage_type="TEST_BEFORE"))
    w["db"].commit()


def _ta_payload(w, variant):
    return ChecksheetHeaderCreate(locomotive_id=w["locos"]["3PH"].id, section_id=w["shift"].id, template_id=w["tbta"].id,
                                  work_type=variant, values=[], shed_visit_id=VISIT, schedule_family="MINOR",
                                  schedule_variant=variant, workflow_stage_type="TEST_AFTER")


def _submit_required_m1hr(w, variant, pt1=FTRTIL, pt2=SCHUNK, skip=()):
    for code, _name, required in MANIFEST:
        if not required or code in skip:
            continue
        perf = {"HRPT_PT_1": pt1, "HRPT_PT_2": pt2}.get(code)
        _open_and_submit(w, _tpl(w, code, perf), variant)


def _declare_complete(w):
    w["db"].get(MinorInspectionStageConfiguration, "3_PHASE").all_required_sections_configured = True
    w["db"].commit()


@pytest.mark.parametrize("variant", ["IB", "IA0", "IC0"])
def test_optional_hlc_never_blocks_ta_once_configuration_is_complete(w, variant):
    _submit_tb(w, variant)
    _submit_required_m1hr(w, variant)
    create_checksheet(w["db"], _payload(w, _tpl(w, "HLC_1"), variant), w["users"]["m1"])   # HLC-1 left DRAFT
    _declare_complete(w)                                                                     # HLC-2 never opened
    created = create_checksheet(w["db"], _ta_payload(w, variant), w["users"]["shift"])
    assert created["workflow_stage_type"] == "TEST_AFTER"


def test_either_pantograph_performa_satisfies_its_slot(w):
    _submit_tb(w, "IC")
    _submit_required_m1hr(w, "IC", pt1=SCHUNK, pt2=FTRTIL)
    _declare_complete(w)
    assert create_checksheet(w["db"], _ta_payload(w, "IC"), w["users"]["shift"])["workflow_stage_type"] == "TEST_AFTER"


@pytest.mark.parametrize("skip", ["HRPT_PT_2", "HB_CUBICLE_1"])
def test_a_missing_required_equipment_keeps_ta_locked(w, skip):
    _submit_tb(w, "IB")
    _submit_required_m1hr(w, "IB", skip=(skip,))
    _declare_complete(w)
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    created = create_checksheet(w["db"], _ta_payload(w, "IB"), w["users"]["shift"])
    assert created["workflow_stage_type"] == "TEST_AFTER" and created["status"] == "DRAFT"


def test_with_m2hr_also_configured_both_sections_must_be_satisfied_hlc_still_optional(w, monkeypatch):
    seed_m2hr(w["db"], w["m2"].id)
    _submit_tb(w, "IA")
    _submit_required_m1hr(w, "IA")
    _declare_complete(w)
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    # Opens even though M2-HR is not done yet; the M2-HR work then still proceeds independently.
    assert create_checksheet(w["db"], _ta_payload(w, "IA"), w["users"]["shift"])["workflow_stage_type"] == "TEST_AFTER"
    for code, tpl in w["db"].query(MinorInspectionEquipment.source_code, ChecksheetTemplate).join(
            ChecksheetTemplate, ChecksheetTemplate.minor_inspection_equipment_id == MinorInspectionEquipment.id).filter(
            MinorInspectionEquipment.section_id == w["m2"].id).all():
        _open_and_submit(w, tpl, "IA", user="m2")


def test_configuration_incomplete_keeps_ta_locked_even_with_everything_done(w, monkeypatch):
    _submit_tb(w, "IA0")
    _submit_required_m1hr(w, "IA0")
    _active_visit(monkeypatch, "IA0")
    work = get_checksheet_work(w["db"], VISIT, w["users"]["shift"])
    # Migration 091 (approved Option 2): Test After ACCESS no longer waits for the inspection; readings saved
    # now are provisional, cannot be submitted, and OD still refuses to complete Test After / mark Ready without
    # a COMPLETED (and configured) Schedule Inspection.
    assert work.test_after.available is True and work.test_after.provisional is True


# ===================================================================== INTEGRATION / PDF ==

def test_integration_resolves_all_m1hr_performas_with_optional_hlc_only_for_3_phase(w):
    rows = resolve_applicability(loco_type="WAP-7", schedule_family="MINOR", schedule_variant="IA0",
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])
    assert len(rows) == 18
    assert {r.minor_inspection_equipment_label for r in rows if not r.is_required} == {"HLC-1", "HLC-2"}
    assert all(r.equipment_id is None for r in rows)
    assert resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant="IA0",
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"]) == []


def test_pdf_shows_real_variant_label_performa_headings_and_printed_serials(w, tmp_path):
    tpl = _tpl(w, "HRPT_PT_1", FTRTIL)
    created = create_checksheet(w["db"], _payload(w, tpl, "IA0", _values(w, tpl, "IA0", "OK")), w["users"]["m1"])
    header = w["db"].get(ChecksheetHeader, created["id"])
    assert header.schedule_variant == "IA0"
    _t, metadata, sections, _b, _s = PdfService(output_dir=str(tmp_path))._build_checksheet_document(header)
    assert metadata["Schedule"] == "IA0" and metadata["Equipment"] == "HR Pantograph PT-1"
    assert metadata["Performa"] == "FTRTIL LX3600 make HRPT"
    rows = sections[0]["rows"]
    assert ("13", "Perform the cleaning and Lubrication.", "", "") in rows
    assert ("", "Roof & Roof Bar", "", "") in rows
    assert rows[4][0] == "" and rows[4][1] == "Functional inspection of ORD."
    ia_tpl = _tpl(w, "HB_CUBICLE_2")
    ia = create_checksheet(w["db"], _payload(w, ia_tpl, "IA"), w["users"]["m1"])
    _t, md, secs, _b, _s = PdfService(output_dir=str(tmp_path))._build_checksheet_document(w["db"].get(ChecksheetHeader, ia["id"]))
    assert md["Equipment"] == "HB CUBICLE-2" and "Performa" not in md
    assert [r[0] for r in secs[0]["rows"]] == ["1", "2", "3", "4", "", "5"]


# ================================================================ PANTOGRAPH METADATA ==

def _meta_fields(w, tpl):
    return {mf.source_group_label + " " + mf.source_prompt: mf for mf in minor_inspection_service.instance_fields(w["db"], tpl.id)}


def test_pantograph_metadata_prompts_match_the_printed_performas(w):
    for slot in ("HRPT_PT_1", "HRPT_PT_2"):
        assert list(_meta_fields(w, _tpl(w, slot, FTRTIL))) == ["PT Details S.N.", "PT Details Mfg."]
        assert list(_meta_fields(w, _tpl(w, slot, SCHUNK))) == ["PT Details S.N.", "PT Details Mfg.", "PCU Details S.N."]
    for code, _n, _r in MANIFEST[:14]:
        assert minor_inspection_service.instance_fields(w["db"], _tpl(w, code).id) == []


def test_metadata_fields_are_optional_not_checkpoints_and_not_schedule_filtered(w):
    tpl = _tpl(w, "HRPT_PT_1", SCHUNK)
    meta_ids = {mf.template_field_id for mf in minor_inspection_service.instance_fields(w["db"], tpl.id)}
    fields = {f.id: f for f in w["db"].query(TemplateField).filter(TemplateField.id.in_(meta_ids))}
    assert all(not f.required and f.standard_value is None and f.default_value is None and f.display_order < 0 for f in fields.values())
    assert not meta_ids & {cp.template_field_id for cp in minor_inspection_service.all_checkpoints(w["db"], tpl.id)}
    for variant in MINOR:
        assert minor_inspection_service.result_checkpoint_count(w["db"], tpl.id, variant) == (29 if variant in ("IA", "IB") else 32)
        detail = get_template_detail(w["db"], tpl.id, schedule_variant=variant)
        assert [f["field_label"] for f in detail["fields"][:3]] == ["PT S.N.", "PT Mfg.", "PCU S.N."]
        assert all(f["instance_metadata"] and f.get("schedule_variants") is None for f in detail["fields"][:3])
        assert not any(f.get("instance_metadata") for f in detail["fields"][3:])


def test_metadata_is_stored_on_the_instance_optional_on_submit_and_editable_after_rejection(w):
    db, tech, admin = w["db"], w["users"]["m1"], w["users"]["admin"]
    tpl = _tpl(w, "HRPT_PT_2", SCHUNK)
    meta = _meta_fields(w, tpl)
    # Submitted WITHOUT any metadata: still valid (optional).
    created = create_checksheet(db, _payload(w, tpl, "IA", _values(w, tpl, "IA")), tech)
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.UNDER_REVIEW), admin)
    change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.REJECTED, rejection_reason="add PT S.N."), admin)
    values = _values(w, tpl, "IA") + [
        ChecksheetFieldValue(field_id=meta["PT Details S.N."].template_field_id, value="H22059"),
        ChecksheetFieldValue(field_id=meta["PT Details Mfg."].template_field_id, value="AUG-22"),
        ChecksheetFieldValue(field_id=meta["PCU Details S.N."].template_field_id, value="106"),
    ]
    update_checksheet(db, created["id"], ChecksheetHeaderUpdate(values=values), tech)    # IA visit: metadata still accepted
    assert change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), tech)["status"] == "SUBMITTED"
    stored = {v.field_id: v.field_value for v in db.query(ChecksheetValue).filter_by(checksheet_id=created["id"])}
    assert stored[meta["PT Details S.N."].template_field_id] == "H22059"
    assert stored[meta["PCU Details S.N."].template_field_id] == "106"


def test_metadata_of_another_performa_is_rejected(w):
    ftrtil = _tpl(w, "HRPT_PT_1", FTRTIL)
    schunk_pcu = _meta_fields(w, _tpl(w, "HRPT_PT_1", SCHUNK))["PCU Details S.N."].template_field_id
    with pytest.raises(HTTPException) as exc:
        create_checksheet(w["db"], _payload(w, ftrtil, "IC", [ChecksheetFieldValue(field_id=schunk_pcu, value="106")]), w["users"]["m1"])
    assert exc.value.status_code == 400


def test_metadata_shown_in_pdf_header_never_as_checkpoint_rows(w, tmp_path):
    tpl = _tpl(w, "HRPT_PT_1", SCHUNK)
    meta = _meta_fields(w, tpl)
    values = _values(w, tpl, "IA0") + [ChecksheetFieldValue(field_id=meta["PT Details S.N."].template_field_id, value="H22059")]
    created = create_checksheet(w["db"], _payload(w, tpl, "IA0", values), w["users"]["m1"])
    header = w["db"].get(ChecksheetHeader, created["id"])
    _t, metadata, sections, _b, _s = PdfService(output_dir=str(tmp_path))._build_checksheet_document(header)
    keys = list(metadata)
    assert metadata["PT Details S.N."] == "H22059" and metadata["PT Details Mfg."] is None and metadata["PCU Details S.N."] is None
    assert keys.index("PT Details S.N.") < keys.index("Schedule")
    assert not any(r[1] in ("PT S.N.", "PT Mfg.", "PCU S.N.") for r in sections[0]["rows"])
    assert metadata["Schedule"] == "IA0"


def test_metadata_never_affects_ta_gating(w):
    _submit_tb(w, "IB")
    _submit_required_m1hr(w, "IB")          # no pantograph metadata entered anywhere
    _declare_complete(w)
    assert create_checksheet(w["db"], _ta_payload(w, "IB"), w["users"]["shift"])["workflow_stage_type"] == "TEST_AFTER"


def test_a_checkpoint_is_served_with_its_heading_even_when_the_headings_schedule_is_narrower(w):
    """A heading scheduled IC-only with a child scheduled for every variant: on an IA visit the child is served AND
    its heading (clients nest a field under its parent and drop a child whose parent is missing). The heading
    carries no checkpoint data of its own and is not added on a variant where nothing beneath it applies."""
    from app.models.minor_inspection import MinorInspectionCheckpoint, MinorInspectionCheckpointSchedule
    from app.models.template_field import TemplateField
    db = w["db"]
    tpl = _tpl(w, "HRPT_PT_1", FTRTIL)
    eq = tpl.minor_inspection_equipment_id
    head = TemplateField(template_id=tpl.id, field_key="zz_head", field_label="ZZ heading", field_type="group",
                         display_order=900, page_number=1, is_active=True, required=False)
    db.add(head)
    db.flush()
    child = TemplateField(template_id=tpl.id, field_key="zz_child", field_label="ZZ child", field_type="text",
                          display_order=901, page_number=1, is_active=True, required=False, parent_field_id=head.id)
    lone = TemplateField(template_id=tpl.id, field_key="zz_lone", field_label="ZZ lone heading", field_type="group",
                         display_order=902, page_number=1, is_active=True, required=False)
    db.add_all([child, lone])
    db.flush()
    for f, variants, order in ((head, ("IA0", "IC", "IC0"), 900), (child, ("IA", "IA0", "IB", "IC", "IC0"), 901),
                               (lone, ("IA0", "IC", "IC0"), 902)):
        cp = MinorInspectionCheckpoint(minor_inspection_equipment_id=eq, template_field_id=f.id, template_id=tpl.id,
                                       display_order=order, is_active=True)
        db.add(cp)
        db.flush()
        for v in variants:
            db.add(MinorInspectionCheckpointSchedule(checkpoint_id=cp.id, schedule_variant=v))
    db.commit()
    ia = {f["field_label"]: f for f in get_template_detail(db, tpl.id, schedule_variant="IA")["fields"]}
    assert "ZZ child" in ia and ia["ZZ child"]["parent_field_id"] == head.id
    assert "ZZ heading" in ia                      # served for its child
    assert "ZZ lone heading" not in ia             # nothing beneath it applies on IA
