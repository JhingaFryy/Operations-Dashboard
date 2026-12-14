"""M4-HR CONVENTIONAL (WAP-4) Minor Inspection (migration 051), source 'WAP-4 Checksheet M4 HR.pdf' (9 pages).

User decisions of 2026-09-21:

  * D1  16 derived codes (code_is_printed=false); the exact printed block titles are kept.
  * D2  Brake '1.17', CBC PLATE THICKNESS and the Screw Coupling D Shackle table print no schedule at all:
        the opt-in rule 'approved_no_schedule_printed_rule' makes them all five variants. Printed schedule
        stays null; this is never described as inheritance from the surrounding block.
  * D3  TM row 4, Gear Case row 3, Wheel Profile rows 2 / 3 / 4 and Rail Guard row 6 become non-editable
        headings carrying their full printed text; their readings inherit the row.
  * D4  Screw Coupling: exactly 3 readings (CAB-1, CAB-2, Spare Coupling), never the 3_PHASE six-field split.
  * D5  Wheel Distance: the column prints '(IC)', so the 6 readings are IC-only; the row-3 heading keeps its
        printed IA/IB/IC as provenance and renders only where its readings do.
  * D6  Root / Flange / Tread: 36 readings on all five variants, limits kept as text.
  * D7  Wheel Distance 6 + Lateral 6 (merged wheel pairs), Longitudinal 12 (per wheel); no axle mapping.
  * D8  the two unlabelled BUFFERS columns are ignored.  D9 printed duplicates are kept.
  * D10 every result is text, no dropdowns.  D11 printed numbering is kept exactly.

CONVENTIONAL: 36 / 37 / 30 / 37 / 37 -> 51 / 53 / 45 / 53 / 53 (IA / IA0 / IB / IC / IC0); no Test Before / After.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker

from app.api import checksheet_template as template_api
from app.api import checksheet_template_applicability as applicability_api
from app.api import template_field as field_api
from app.api.integration import resolve_applicability
from app.database.base import Base
from app.database.database import get_db
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
    MinorInspectionCheckpointSchedule,
    MinorInspectionEquipment,
    MinorInspectionStageConfiguration,
)
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import (
    ChecksheetFieldValue,
    ChecksheetHeaderCreate,
    ChecksheetStatus,
    ChecksheetStatusUpdate,
)
from app.security.dependencies import get_current_user, require_admin
from app.services import minor_inspection_service
from app.services.checksheet_service import change_checksheet_status, create_checksheet
from app.services.source_controlled_templates import SOURCE_CONTROLLED_MINOR_TEMPLATE
from tests.minor_inspection_fixtures import DATA, generator, seed_section
from tests.pantograph_fixtures import apply_revision

BACKEND = Path(__file__).resolve().parents[1]
SOURCE = DATA / "m4hr_conventional_v1.json"
AUDIT = DATA / "m4hr_conventional_v1.audit.json"
MIGRATION = BACKEND / "migrations" / "051_seed_m4hr_conventional_minor_inspection.sql"
PREFIX = "MINSP-M4HR-CONV"
RULE = "approved_no_schedule_printed_rule"
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
IC_ONLY = ("IA0", "IC", "IC0")
CODES = ["BOGIE_FRAME", "BRAKE_RIGGING", "TM_BOGIE", "HORN_STAY", "HELICAL_SPRING", "BUFFERS",
         "RAIL_GUARD_AND_CATTLE_GUARD", "HAND_BREAK", "CBC", "SCREW_COUPLING", "DRAFT_GEAR_AND_YOKE", "AXLE_BOX_UST",
         "MSU", "SANDER", "GEAR_CASE_CCF", "WHEEL_PROFILE_MEASUREMENT"]
TITLES = {"BOGIE_FRAME": "BOGIE FRAME", "BRAKE_RIGGING": "BRAKE RIGGING", "TM_BOGIE": "TM (BOGIE)",
          "HORN_STAY": "HORN STAY", "HELICAL_SPRING": "HELICAL SPRING", "BUFFERS": "BUFFERS",
          "RAIL_GUARD_AND_CATTLE_GUARD": "RAIL GUARD AND CATTLE GUARD", "HAND_BREAK": "HAND BREAK", "CBC": "CBC",
          "SCREW_COUPLING": "SCREW COUPLING", "DRAFT_GEAR_AND_YOKE": "DRAFT GEAR AND YOKE",
          "AXLE_BOX_UST": "AXLE BOX (UST)", "MSU": "MSU", "SANDER": "SANDER", "GEAR_CASE_CCF": "GEAR CASE - (CCF)",
          "WHEEL_PROFILE_MEASUREMENT": "Wheel Profile Measurement"}
# code -> (ordinary checkpoints, headings, readings)
SHAPE = {"BOGIE_FRAME": (4, 0, 0), "BRAKE_RIGGING": (7, 1, 12), "TM_BOGIE": (2, 1, 6), "HORN_STAY": (2, 0, 0),
         "HELICAL_SPRING": (1, 0, 0), "BUFFERS": (5, 1, 4), "RAIL_GUARD_AND_CATTLE_GUARD": (5, 1, 4),
         "HAND_BREAK": (3, 0, 0), "CBC": (11, 1, 6), "SCREW_COUPLING": (5, 1, 3), "DRAFT_GEAR_AND_YOKE": (5, 0, 0),
         "AXLE_BOX_UST": (5, 0, 0), "MSU": (2, 0, 0), "SANDER": (4, 0, 0), "GEAR_CASE_CCF": (2, 1, 12),
         "WHEEL_PROFILE_MEASUREMENT": (1, 3, 60)}
BEFORE = {"IA": 36, "IA0": 37, "IB": 30, "IC": 37, "IC0": 37}
AFTER = {"IA": 51, "IA0": 53, "IB": 45, "IC": 53, "IC0": 53}
THREE_PHASE = [("M1-HR", "m1hr_3phase", "MINSP-M1HR-3PH"), ("M2-HR", "m2hr_3phase", "MINSP-M2HR-3PH"),
               ("M35-Aux", "m35aux_3phase", "MINSP-M35AUX-3PH"), ("M35-CP", "m35cp_3phase", "MINSP-M35CP-3PH"),
               ("M35-TM", "m35tm_3phase", "MINSP-M35TM-3PH"), ("M4-HR", "m4hr_3phase", "MINSP-M4HR-3PH")]


def _source():
    return json.loads(SOURCE.read_text())


def _rows(code):
    """Materialized rows (headings included) of one equipment, as the generator seeds them."""
    e = next(e for e in generator.load(SOURCE)["equipment"] if e["code"] == code)
    return e["performas"][0]["checkpoints"]


def _group(code, key):
    return next(c for c in _rows(code) if c["is_group"] and c["key"] == key)


def _readings(code, key):
    group = _group(code, key)
    return [c for c in _rows(code) if c["parent_order"] == group["display_order"]]


def _serials(code):
    return [c.get("sr") for c in _rows(code) if c["parent_order"] is None]


# =========================================================================== D1: identity ==

def test_01_exactly_16_conventional_m4hr_equipment():
    assert len(_source()["equipment"]) == 16
    assert "16 minor_inspection_equipment rows, 16 checksheet_templates" in MIGRATION.read_text()


def test_02_exact_derived_codes_in_printed_order():
    assert [e["code"] for e in _source()["equipment"]] == CODES


def test_03_no_code_is_printed():
    assert all(e["code_is_printed"] is False for e in _source()["equipment"])


def test_04_exact_printed_titles_are_kept_separately():
    for e in _source()["equipment"]:
        assert e["printed_title"] == TITLES[e["code"]] == e["name"], e["code"]
    body = MIGRATION.read_text()
    for title in TITLES.values():
        assert f"'M4-HR Minor Inspection - {title}'" in body


def test_05_printed_numbering_quirks_are_kept():
    assert _serials("BRAKE_RIGGING") == ["1", "2", "3", "4", "5", "6", "7", "1.17"]
    assert _serials("TM_BOGIE") == ["1", "2", "4"]
    assert _serials("AXLE_BOX_UST") == ["1", "3", None, "4", "5"]         # no serial invented
    assert _serials("SANDER") == ["1", "2", "4", "5"]
    assert _serials("SCREW_COUPLING") == ["1", "2", "3", "4", "5", None]   # the D Shackle caption prints none
    assert _serials("WHEEL_PROFILE_MEASUREMENT") == ["1", "2", "3", "4"]


def test_field_count_is_exactly_181():
    total = {"cp": 0, "group": 0, "reading": 0}
    for code, (cps, groups, readings) in SHAPE.items():
        rows = _rows(code)
        assert sum(1 for c in rows if not c["is_group"] and c["parent_order"] is None) == cps, code
        assert sum(1 for c in rows if c["is_group"]) == groups, code
        assert sum(1 for c in rows if c["parent_order"] is not None) == readings, code
        total["cp"] += cps
        total["group"] += groups
        total["reading"] += readings
    assert total == {"cp": 64, "group": 10, "reading": 107}
    assert "181 template_fields (171 required text results" in MIGRATION.read_text()


# ======================================================= D2: tables with no printed schedule ==

def _assert_no_schedule_rule(code, key):
    group = _group(code, key)
    for row in [group, *_readings(code, key)]:
        assert row["sch"] is None, row                                 # printed_schedule stays null
        assert row["sch_derived"] == "IA/IB/IC"
        assert row["applicability_source"] == RULE
        assert row["variants"] == MINOR
        assert "NOT inherited from the surrounding block" in row["derived_rule"]


def test_06_brake_1_17_has_exactly_12_bc_readings():
    group = _group("BRAKE_RIGGING", "BR_STROKE")
    assert group["sr"] == "1.17"
    assert group["activity"] == "Adjust the brake rigging or Piston stroke (68 - 78 mm), BC = Break Cylinder"
    assert [r["activity"] for r in _readings("BRAKE_RIGGING", "BR_STROKE")] == [f"BC-{n}" for n in range(1, 13)]


def test_07_brake_1_17_readings_are_all_five_variants_by_the_approved_rule():
    _assert_no_schedule_rule("BRAKE_RIGGING", "BR_STROKE")


def test_the_new_rule_is_opt_in_and_used_by_no_other_source():
    assert RULE in generator.DERIVED_SCHEDULE_RULES
    for path in DATA.glob("*_v1.json"):
        if path != SOURCE:
            assert RULE not in path.read_text(), path.name
    derived = {d["rule"] for e in json.loads(AUDIT.read_text())["equipment"]
               for p in e["performas"] for d in p["derived_applicability"]}
    assert derived and all("NOT inherited" in r for r in derived)


# ============================================================== D3: row-attached tables ==

def test_08_tm_row_4_has_exactly_6_gap_readings():
    group = _group("TM_BOGIE", "TM_NOSE_GAP")
    assert (group["sr"], group["sch"]) == ("4", "IA/IB/IC")
    assert group["activity"] == ("Nose pad gap at top and bottom side to be checked by filler gauge (GO- 4mm, "
                                 "NO-GO- 6mm) gauge.")
    readings = _readings("TM_BOGIE", "TM_NOSE_GAP")
    assert [r["activity"] for r in readings] == [f"TM {n} - Gap" for n in range(1, 7)]
    assert all(r["variants"] == MINOR and r["applicability_source"] == "inherited_from_parent_row"
               and r["reading_of_serial"] == "4" for r in readings)


def test_09_no_top_or_bottom_fields_are_invented():
    labels = [r["activity"].lower() for r in _readings("TM_BOGIE", "TM_NOSE_GAP")]
    assert not any("top" in s or "bottom" in s for s in labels)


def test_10_buffer_length_has_exactly_4_readings():
    group = _group("BUFFERS", "BUF_LEN")
    assert group["sr"] is None and group["applicability_source"] == "printed_on_caption"
    assert [r["activity"] for r in _readings("BUFFERS", "BUF_LEN")] == [
        "CAB -1 - LP Side", "CAB -1 - ALP Side", "CAB-2 - LP Side", "CAB-2 - ALP Side"]


def test_11_rail_guard_row_6_has_exactly_4_readings():
    group = _group("RAIL_GUARD_AND_CATTLE_GUARD", "RG_HEIGHT")
    assert (group["sr"], group["sch"]) == ("6", "IA/IB/IC")
    readings = _readings("RAIL_GUARD_AND_CATTLE_GUARD", "RG_HEIGHT")
    assert [r["activity"] for r in readings] == ["CAB-1 - LP Side", "CAB-1 - ALP Side", "CAB-2 - LP Side",
                                                 "CAB-2 - ALP Side"]
    assert all(r["variants"] == MINOR for r in readings)


def test_12_cbc_plate_thickness_has_exactly_6_readings():
    assert _group("CBC", "CBC_PLATE")["activity"] == "PLATE THICKNESS (Ref: - As per G-76 manual for CBC)"
    assert [r["activity"] for r in _readings("CBC", "CBC_PLATE")] == [
        "SHANK WEAR PLATE (New 6mm, Condemn- 1mm) - CAB 1", "SHANK WEAR PLATE (New 6mm, Condemn- 1mm) - CAB 2",
        "STRIKER WEAR PLATE (New 8mm, Condemn- 2mm) - CAB 1", "STRIKER WEAR PLATE (New 8mm, Condemn- 2mm) - CAB 2",
        "LOCKING PIN DIAMETER (New 16mm) - CAB 1", "LOCKING PIN DIAMETER (New 16mm) - CAB 2"]


def test_13_cbc_plate_thickness_uses_the_all_five_approved_rule():
    _assert_no_schedule_rule("CBC", "CBC_PLATE")


# ========================================================================= D4: screw coupling ==

def test_14_screw_coupling_has_exactly_3_readings():
    group = _group("SCREW_COUPLING", "SC_DSHACKLE")
    assert group["activity"] == "Measure D Shackle & Note Coupling Number: - (Condemn- 39.5)mm"
    assert [r["activity"] for r in _readings("SCREW_COUPLING", "SC_DSHACKLE")] == ["CAB-1", "CAB-2",
                                                                                     "Spare Coupling"]


def test_15_no_six_field_d_shackle_coupling_number_split():
    labels = [r["activity"] for r in _readings("SCREW_COUPLING", "SC_DSHACKLE")]
    assert len(labels) == 3
    assert not any("D Shackle" in s or "Coupling Number" in s for s in labels)


def test_16_screw_coupling_table_uses_the_all_five_approved_rule():
    _assert_no_schedule_rule("SCREW_COUPLING", "SC_DSHACKLE")
    assert next(c for c in _rows("SCREW_COUPLING") if c.get("sr") == "3")["variants"] == IC_ONLY


# ======================================================================= gear case / wheels ==

def test_17_gear_case_row_3_has_12_ccf_readings():
    group = _group("GEAR_CASE_CCF", "GC_CCF")
    assert (group["sr"], group["sch"]) == ("3", "IA/IB/IC")
    assert group["activity"] == ("Check the CCF level and top up if required. Ensure proper tightness of cover "
                                 "After fill up. (8 KG).")
    assert [r["activity"] for r in _readings("GEAR_CASE_CCF", "GC_CCF")] == [
        f"TM {n} - {col}" for n in range(1, 7) for col in ("CCF FOUND", "CCF TOP UP")]


def test_18_root_flange_tread_are_36_all_variant_readings():
    group = _group("WHEEL_PROFILE_MEASUREMENT", "WP_WEAR")
    assert (group["sr"], group["sch"], group["variants"]) == ("2", "IA/IB/IC", MINOR)
    readings = _readings("WHEEL_PROFILE_MEASUREMENT", "WP_WEAR")
    assert len(readings) == 36
    assert [r["activity"] for r in readings[:3]] == ["Wheel No. 1 - Root Wear (6mm) Max.",
                                                     "Wheel No. 1 - Flange wear (3mm) Max.",
                                                     "Wheel No. 1 - Tread Wear (6.5mm) Max."]
    assert all(r["variants"] == MINOR and r["reading_of_serial"] == "2" for r in readings)


def test_19_wheel_distance_is_exactly_6_ic_only_readings_under_a_provenance_heading():
    group = _group("WHEEL_PROFILE_MEASUREMENT", "WP_DIST")
    assert (group["sr"], group["sch"]) == ("3", "IA/IB/IC")               # printed schedule kept as provenance
    assert group["variants"] == IC_ONLY                                    # but it never renders empty on IA / IB
    readings = _readings("WHEEL_PROFILE_MEASUREMENT", "WP_DIST")
    assert [r["activity"] for r in readings] == [
        f"Wheel No. {a}-{a + 1} - Wheel Distance (IC) (1595.5 – 1599.0)mm" for a in range(1, 13, 2)]
    assert all(r["sch"] == "IC" and r["variants"] == IC_ONLY
               and r["applicability_source"] == "printed_on_column_heading" for r in readings)
    audit = json.loads(AUDIT.read_text())
    assert "M4HRC-WHEEL-DIST-SCHEDULE-CONFLICT" in {a["id"] for a in audit["ambiguities"]}
    wheel = next(e for e in audit["equipment"] if e["source_code"] == "WHEEL_PROFILE_MEASUREMENT")["performas"][0]
    assert wheel["headings_rendered_from_readings"] == [{
        "source_serial_no": "3", "printed_sch": "IA/IB/IC", "runtime_variants": list(IC_ONLY),
        "activity": "Measure and record the wheel distance."}]


def test_20_lateral_clearance_is_exactly_6_ic_only_readings():
    readings = [r for r in _readings("WHEEL_PROFILE_MEASUREMENT", "WP_CLEAR") if "Lateral" in r["activity"]]
    assert [r["activity"] for r in readings] == [f"Wheel No. {a}-{a + 1} - Lateral Clearance (IC)"
                                                 for a in range(1, 13, 2)]
    assert all(r["variants"] == IC_ONLY for r in readings)


def test_21_longitudinal_clearance_is_exactly_12_ic_only_readings():
    group = _group("WHEEL_PROFILE_MEASUREMENT", "WP_CLEAR")
    assert (group["sr"], group["sch"]) == ("4", "IC")
    readings = [r for r in _readings("WHEEL_PROFILE_MEASUREMENT", "WP_CLEAR") if "Longitudinal" in r["activity"]]
    assert [r["activity"] for r in readings] == [f"Wheel No. {n} - Longitudinal clearance (IC)" for n in range(1, 13)]
    assert all(r["variants"] == IC_ONLY for r in readings)
    assert len(_readings("WHEEL_PROFILE_MEASUREMENT", "WP_CLEAR")) == 18


def test_22_no_middle_or_end_axle_mapping_is_invented():
    labels = " ".join(c["activity"] for code in CODES for c in _rows(code))
    assert "Middle" not in labels and "End Axle" not in labels
    refs = [r["text"] for r in _source()["source"]["reference_text"]]
    assert "Lateral clearance – Middle Axle Box –12.0 mm, End Axle Box – 24.0 mm" in refs
    assert "Longitudinal clearance – All Axle Box – 4.0 mm" in refs
    assert "Middle Axle Box" not in MIGRATION.read_text()                  # reference text seeds nothing


def test_23_printed_limits_are_kept_as_source_text():
    text = " ".join(c["activity"] for code in CODES for c in _rows(code))
    for limit in ("(New: 50 mm, Reject/Condemning limit: 20 mm)", "(68 - 78 mm)", "(GO- 4mm, NO-GO- 6mm)",
                  "(Inner side: 21.5 mm, Outer side: 31.5 mm)", "(1100 +05/-70)mm", "(615 to 635mm)",
                  "(115-118 mm)", "(130-135 mm, GO- NO GO gauge)", "New 6mm, Condemn- 1mm", "New 8mm, Condemn- 2mm",
                  "New 16mm", "(Condemn- 39.5)mm", "(Limit- 2500 ppm)", "(8 KG)", "Root Wear (6mm) Max.",
                  "Flange wear (3mm) Max.", "Tread Wear (6.5mm) Max.", "(1595.5 – 1599.0)mm"):
        assert limit in text, limit
    assert all(c["standard"] is None for code in CODES for c in _rows(code))   # no Standard column is printed


def test_24_no_dropdowns():
    assert all("ui" not in c for e in _source()["equipment"] for c in e["checkpoints"])
    body = MIGRATION.read_text()
    assert "'select'" not in body
    assert re.search(r"INSERT INTO template_fields[^;]*", body).group(0).count("options") == 0


def test_26_duplicate_checks_across_equipment_are_kept():
    cbc5 = next(c for c in _rows("CBC") if c.get("sr") == "5")["activity"]
    draft5 = next(c for c in _rows("DRAFT_GEAR_AND_YOKE") if c.get("sr") == "5")["activity"]
    assert "striker and coupler horn" in cbc5 and "striker and the coupler horn" in draft5
    axle = next(c for c in _rows("AXLE_BOX_UST") if c.get("sr") is None)
    msu2 = next(c for c in _rows("MSU") if c.get("sr") == "2")
    assert axle["activity"] == "Grease the PE & CE sides of the MSU." and axle["variants"] == IC_ONLY
    assert msu2["activity"].startswith("To ensure MSU PE & CE side greasing") and msu2["variants"] == IC_ONLY


def test_27_buffers_unlabelled_columns_are_ignored():
    rows = _rows("BUFFERS")
    assert len(rows) == 10                                                  # 5 rows + caption + 4 readings
    assert [c["activity"] for c in rows if c["parent_order"] is not None] == [
        "CAB -1 - LP Side", "CAB -1 - ALP Side", "CAB-2 - LP Side", "CAB-2 - ALP Side"]
    assert "M4HRC-BUFFER-UNLABELLED-COLUMNS" in {a["id"] for a in _source()["ambiguities"]}


# ================================================================================ migration ==

def test_migration_regenerates_byte_identically():
    with_tmp = BACKEND / ".pytest_cache" / "m4hrc"
    with_tmp.mkdir(parents=True, exist_ok=True)
    out = with_tmp / MIGRATION.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(SOURCE),
                    "--section-code", "M4-HR", "--template-prefix", PREFIX, "--verify-technology-scoped",
                    "--no-stage-configuration-row", "--variant-aware-applicability",
                    "--migration", str(out), "--audit", str(with_tmp / "a.json")], check=True, cwd=BACKEND)
    assert out.read_text() == MIGRATION.read_text()
    assert (with_tmp / "a.json").read_text() == AUDIT.read_text()


def test_migration_is_scoped_guarded_and_creates_no_stage_configuration_row():
    body = MIGRATION.read_text()
    assert "minor inspection equipment already exists for M4-HR/CONVENTIONAL" in body
    assert f"templates with prefix {PREFIX} already exist" in body
    assert "e.technology = 'CONVENTIONAL'" in body
    assert "INSERT INTO minor_inspection_stage_configuration" not in body
    assert "'3_PHASE'" not in body and "MINSP-M4HR-3PH" not in body
    assert "78 SCHEDULE_INSPECTION applicability rows" in body and "839 schedule rows" in body
    assert body.count("BEGIN;") == 1 and body.rstrip().endswith("COMMIT;")


def test_3_phase_m4hr_source_and_migration_038_still_regenerate_identically(tmp_path):
    migration = next((BACKEND / "migrations").glob("038_*.sql"))
    out = tmp_path / migration.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                    str(DATA / "m4hr_3phase_v1.json"), "--section-code", "M4-HR", "--template-prefix",
                    "MINSP-M4HR-3PH", "--migration", str(out), "--audit", str(tmp_path / "a.json")],
                   check=True, cwd=BACKEND)
    assert out.read_text() == migration.read_text()
    assert (tmp_path / "a.json").read_text() == (DATA / "m4hr_3phase_v1.audit.json").read_text()


def test_runtime_variants_from_readings_is_rejected_on_an_ordinary_row(tmp_path):
    data = _source()
    data["equipment"][0]["checkpoints"][0]["runtime_variants_from_readings"] = True
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data))
    with pytest.raises(SystemExit, match="belongs on a group heading only"):
        generator.load(bad)


# ============================================================================== database ==

@pytest.fixture()
def w():
    """Every live 3_PHASE Minor section (with the 044 Pantograph revision) plus a TB / TA pair, a Major M4-HR
    template, CONVENTIONAL as production has it after 049 - then 051 seeded exactly as generated."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    names = ("M1-HR", "M2-HR", "M35-Aux", "M35-CP", "M35-TM", "M4-HR", "TB-TA")
    sections = {name: Section(name=name) for name in names}
    db.add_all(sections.values())
    db.commit()
    major_eq = Equipment(equipment_code="BOGIE-MAJ", equipment_name="Bogie", is_active=True)
    db.add(major_eq)
    db.flush()
    db.add(SectionEquipmentMap(section_id=sections["M4-HR"].id, equipment_id=major_eq.id, technology="Conventional",
                               is_active=True))
    major = ChecksheetTemplate(template_code="M4-MAJOR-BOGIE", version=1, equipment_id=major_eq.id,
                               section_id=sections["M4-HR"].id, technology="CONVENTIONAL",
                               template_name="Checksheet for Bogie", is_active=True)
    db.add(major)
    db.flush()
    db.add(TemplateField(template_id=major.id, field_key="m1", field_label="Major bogie row", field_type="text",
                         display_order=1, required=True, page_number=1, is_active=True))
    for stage in ("TEST_BEFORE", "TEST_AFTER"):
        tpl = ChecksheetTemplate(template_code=f"3PH-{stage}", version=1, section_id=sections["TB-TA"].id,
                                 technology="3_PHASE", template_name=stage, is_active=True)
        db.add(tpl)
        db.flush()
        for v in MINOR:
            db.add(ChecksheetTemplateApplicability(template_id=tpl.id, schedule_family="MINOR", schedule_variant=v,
                                                   workflow_stage_type=stage, is_required=True, is_active=True))
    user = User(employee_id="T4", name="M4 Tech", mobile="9000005401", email="t4@x.com", password_hash="x",
                role="Technician", is_active=True, section_id=sections["M4-HR"].id)
    admin = User(employee_id="ADM4", name="Admin", mobile="9000005499", email="a4@x.com", password_hash="x",
                 role="Admin", is_active=True)
    conv = Locomotive(loco_number="22324", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True)
    db.add_all([user, admin, conv])
    db.commit()
    for name, stem, prefix in THREE_PHASE:
        seed_section(db, DATA / f"{stem}_v1.json", sections[name].id, name, prefix)
    apply_revision(db, sections["M1-HR"].id, technologies=("3_PHASE",))
    for name, stem, prefix, aware in (("M1-HR", "m1hr_conventional", "MINSP-M1HR-CONV", False),
                                      ("M2-HR", "m2hr_conventional", "MINSP-M2HR-CONV", True),     # 045 + 049
                                      ("M35-Aux", "m35aux_conventional", "MINSP-M35AUX-CONV", True),
                                      ("M35-CP", "m35cp_conventional", "MINSP-M35CP-CONV", False),
                                      ("M35-TM", "m35tm_conventional", "MINSP-M35TM-CONV", True)):
        seed_section(db, DATA / f"{stem}_v1.json", sections[name].id, name, prefix, technology="CONVENTIONAL",
                     stage_configuration_row=False, variant_aware_applicability=aware)
        if name == "M1-HR":
            apply_revision(db, sections["M1-HR"].id, technologies=("CONVENTIONAL",))

    def snapshot():
        return {t.id: (t.template_code, t.is_active, t.technology,
                       tuple(sorted((f.id, f.field_label, f.field_type, f.options) for f in t.fields)),
                       tuple(sorted((a.schedule_variant, a.workflow_stage_type, a.is_active, a.is_required)
                                    for a in db.query(ChecksheetTemplateApplicability).filter_by(template_id=t.id))))
                for t in db.query(ChecksheetTemplate).all()}

    before = snapshot()
    totals_before = {tech: {v: _package_total(db, loco, v) for v in MINOR}
                     for tech, loco in (("CONVENTIONAL", "WAP-4"), ("3_PHASE", "WAP-7"))}
    seeded = seed_section(db, SOURCE, sections["M4-HR"].id, "M4-HR", PREFIX, technology="CONVENTIONAL",
                          stage_configuration_row=False, variant_aware_applicability=True)
    yield {"db": db, "sections": sections, "user": user, "admin": admin, "conv": conv, "major": major,
           "seeded": seeded, "before": before, "snapshot": snapshot, "totals_before": totals_before}
    db.close()


def _items(db, loco_type, variant, stage="SCHEDULE_INSPECTION"):
    return resolve_applicability(loco_type=loco_type, schedule_family="MINOR", schedule_variant=variant,
                                 workflow_stage_type=stage, db=db)


def _package_total(db, loco_type, variant):
    """The Operations Dashboard requirement count: one per Minor equipment (alternative performas collapse),
    one per template otherwise, across the three Minor stages."""
    keys = set()
    for stage in ("SCHEDULE_INSPECTION", "TEST_BEFORE", "TEST_AFTER"):
        keys |= {(stage, i.minor_inspection_equipment_id or f"t{i.template_id}")
                 for i in _items(db, loco_type, variant, stage)}
    return len(keys)


def _m4_conv_codes(w, variant):
    return sorted({i.minor_inspection_equipment_code for i in _items(w["db"], "WAP-4", variant)
                   if i.section_name == "M4-HR" and i.minor_inspection_equipment_id})


def _new_templates(w):
    return list(w["seeded"]["templates"].values())


def test_25_every_editable_result_is_text_and_headings_are_not_editable(w):
    fields = [f for tpl in _new_templates(w) for f in tpl.fields]
    assert len(fields) == 181
    assert sum(1 for f in fields if f.field_type == "text" and f.required) == 171
    assert sum(1 for f in fields if f.field_type == "group" and not f.required) == 10
    assert all(f.options is None and f.default_value is None for f in fields)


def test_seeded_rows_carry_printed_provenance(w):
    db = w["db"]
    eqs = (db.query(MinorInspectionEquipment)
           .filter_by(section_id=w["sections"]["M4-HR"].id, technology="CONVENTIONAL").order_by("display_order").all())
    assert [(e.source_code, e.name, e.source_code_is_printed) for e in eqs] == [(c, TITLES[c], False) for c in CODES]
    derived = (db.query(MinorInspectionCheckpoint)
               .join(ChecksheetTemplate, ChecksheetTemplate.id == MinorInspectionCheckpoint.template_id)
               .filter(ChecksheetTemplate.template_code.like(f"{PREFIX}%"),
                       MinorInspectionCheckpoint.source_schedule_label.is_(None)).count())
    assert derived == 13 + 7 + 4                                           # the three D2 tables, headings included
    dist = (db.query(MinorInspectionCheckpoint)
            .join(TemplateField, TemplateField.id == MinorInspectionCheckpoint.template_field_id)
            .filter(TemplateField.field_label == "Measure and record the wheel distance.").one())
    assert (dist.source_serial_no, dist.source_schedule_label) == ("3", "IA/IB/IC")
    assert sorted(s.schedule_variant for s in db.query(MinorInspectionCheckpointSchedule)
                  .filter_by(checkpoint_id=dist.id)) == sorted(IC_ONLY)


def test_the_wheel_distance_heading_never_renders_empty_on_ia_or_ib(w):
    db = w["db"]
    tpl = w["seeded"]["templates"]["WHEEL_PROFILE_MEASUREMENT"]
    for v in MINOR:
        labels = [cp.field.field_label for cp in minor_inspection_service.applicable_checkpoints(db, tpl.id, v)]
        shown = "Measure and record the wheel distance." in labels
        assert shown is (v in IC_ONLY), v
        assert ("Measure and record Lateral and Longitudinal Clearance" in labels) is (v in IC_ONLY), v
        assert minor_inspection_service.result_checkpoint_count(db, tpl.id, v) == (61 if v in IC_ONLY else 37)


@pytest.mark.parametrize("variant", ["IA", "IB"])
def test_28_axle_box_ust_is_absent_on_ia_and_ib(w, variant):
    codes = _m4_conv_codes(w, variant)
    assert "AXLE_BOX_UST" not in codes and len(codes) == 15


@pytest.mark.parametrize("variant", IC_ONLY)
def test_29_axle_box_ust_is_present_on_ia0_ic_ic0(w, variant):
    assert _m4_conv_codes(w, variant) == sorted(CODES)


@pytest.mark.parametrize("variant,added", [("IA", 15), ("IA0", 16), ("IB", 15), ("IC", 16), ("IC0", 16)])
def test_30_package_contribution(w, variant, added):
    assert _package_total(w["db"], "WAP-4", variant) - w["totals_before"]["CONVENTIONAL"][variant] == added
    assert len(_m4_conv_codes(w, variant)) == added


@pytest.mark.parametrize("variant", MINOR)
def test_31_final_conventional_totals(w, variant):
    assert w["totals_before"]["CONVENTIONAL"][variant] == BEFORE[variant]
    assert _package_total(w["db"], "WAP-4", variant) == AFTER[variant]
    for stage in ("TEST_BEFORE", "TEST_AFTER"):
        assert _items(w["db"], "WAP-4", variant, stage) == []
    assert w["db"].query(MinorInspectionStageConfiguration).filter_by(technology="CONVENTIONAL").one_or_none() is None


def test_32_no_empty_requirement_on_any_variant(w):
    db = w["db"]
    rows = (db.query(ChecksheetTemplateApplicability)
            .join(ChecksheetTemplate, ChecksheetTemplate.id == ChecksheetTemplateApplicability.template_id)
            .filter(ChecksheetTemplate.technology == "CONVENTIONAL",
                    ChecksheetTemplate.minor_inspection_equipment_id.isnot(None),
                    ChecksheetTemplateApplicability.is_active.is_(True)).all())
    assert rows
    for row in rows:
        assert minor_inspection_service.result_checkpoint_count(db, row.template_id, row.schedule_variant) > 0, \
            (row.template.template_code, row.schedule_variant)


def test_33_3_phase_m4hr_is_unchanged(w):
    db, sid = w["db"], w["sections"]["M4-HR"].id
    eqs = db.query(MinorInspectionEquipment).filter_by(section_id=sid, technology="3_PHASE").all()
    tpls = db.query(ChecksheetTemplate).filter(ChecksheetTemplate.minor_inspection_equipment_id.in_([e.id for e in eqs])).all()
    tids = [t.id for t in tpls]
    fields = db.query(TemplateField).filter(TemplateField.template_id.in_(tids)).count()
    sched = (db.query(func.count(MinorInspectionCheckpointSchedule.checkpoint_id))
             .join(MinorInspectionCheckpoint, MinorInspectionCheckpoint.id == MinorInspectionCheckpointSchedule.checkpoint_id)
             .filter(MinorInspectionCheckpoint.template_id.in_(tids)).scalar())
    appl = db.query(ChecksheetTemplateApplicability).filter(ChecksheetTemplateApplicability.template_id.in_(tids)).count()
    assert (len(eqs), len(tpls), fields, sched, appl) == (17, 17, 248, 1222, 85)
    after = w["snapshot"]()
    for tid, row in w["before"].items():
        assert after[tid] == row, tid


@pytest.mark.parametrize("variant", MINOR)
def test_34_3_phase_total_remains_63(w, variant):
    assert w["totals_before"]["3_PHASE"][variant] == 63
    assert _package_total(w["db"], "WAP-7", variant) == 63


def test_35_major_m4hr_is_unchanged(w):
    major = w["db"].get(ChecksheetTemplate, w["major"].id)
    assert major.minor_inspection_equipment_id is None and not major.is_source_controlled
    assert [f.field_label for f in major.fields] == ["Major bogie row"]
    assert w["snapshot"]()[major.id] == w["before"][major.id]


def test_36_every_new_template_is_source_generated_and_admin_editable(w):
    """Superseded rule: source-generated is provenance, not a lock (see
    test_source_generated_template_authoring.py). Admins edit these templates live; other roles cannot."""
    from tests.minor_inspection_fixtures import assert_source_generated_and_admin_managed
    assert assert_source_generated_and_admin_managed(w["db"], _new_templates(w)) == 16


def test_37_applicability_edits_keep_every_new_requirement_fillable(w):
    """Admins may manage applicability; the invariant refuses an active variant with nothing to fill."""
    from app.services.minor_template_authoring import EMPTY_MINOR_REQUIREMENT, assert_no_empty_minor_requirement
    from fastapi import HTTPException
    db = w["db"]
    axle = w["seeded"]["templates"]["AXLE_BOX_UST"]
    db.add(ChecksheetTemplateApplicability(template_id=axle.id, schedule_family="MINOR", schedule_variant="IA",
                                           workflow_stage_type="SCHEDULE_INSPECTION", is_required=True, is_active=True))
    with pytest.raises(HTTPException) as refused:
        assert_no_empty_minor_requirement(db, axle.id)                   # IC-only rows: IA would be empty
    assert refused.value.detail["code"] == EMPTY_MINOR_REQUIREMENT and refused.value.detail["variants"] == ["IA"]
    for tpl in _new_templates(w):
        assert_no_empty_minor_requirement(db, tpl.id)


def test_38_every_applicable_equipment_and_variant_creates_saves_and_submits(w):
    db, visit, done = w["db"], 9500, 0
    for tpl in _new_templates(w):
        for row in db.query(ChecksheetTemplateApplicability).filter_by(template_id=tpl.id):
            visit += 1
            v = row.schedule_variant
            values = [ChecksheetFieldValue(field_id=cp.template_field_id, value="Done")
                      for cp in minor_inspection_service.applicable_checkpoints(db, tpl.id, v)
                      if cp.field.field_type != "group"]
            assert values, (tpl.template_code, v)
            created = create_checksheet(db, ChecksheetHeaderCreate(
                locomotive_id=w["conv"].id, section_id=w["sections"]["M4-HR"].id, template_id=tpl.id, work_type=v,
                values=values, shed_visit_id=visit, schedule_family="MINOR", schedule_variant=v,
                workflow_stage_type="SCHEDULE_INSPECTION"), w["user"])
            change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED),
                                     w["user"])
            done += 1
    assert done == 15 * 5 + 3                                              # AXLE_BOX_UST on IA0 / IC / IC0 only


def test_39_seeding_creates_no_visit_or_checksheet(w):
    assert w["db"].query(ChecksheetHeader).count() == 0
    body = MIGRATION.read_text()
    for table in ("checksheet_header", "checksheet_value", "shed_visit"):
        assert f"INSERT INTO {table}" not in body
