"""M2-HR CONVENTIONAL (WAP-4) Minor Schedule Inspection (migration 045).

Source: 'Inspection Checksheet Conv M2 HR.pdf' (2 pages, printed title "Inspection performa of M2HR"),
transcribed in scripts/data/minor_inspection/m2hr_conventional_v1.json. User decisions (2026-09-21):

  * D1  one slot per printed lettered block A-P; the printed letters ARE the source codes
        (code_is_printed = true), exactly as M2-HR 3_PHASE does - codes are unique per technology.
  * D2  Gauges row 4 starts page 2 with a blank Sch. cell and inherits the page-1 IA/IB/IC block
        ('inherited_from_previous_page_schedule'); row 5 prints IC.
  * D3/D4 Speedometer row 4 and Gauges row 5 are printed cut off and are kept exactly so.
  * D5  SIV prints serials 1, 3-10 - there is no serial 2 and none is invented.
  * D6  printed wording, spelling and capitalisation are source truth ('Checked ok' / 'Checked OK').
  * D7  the page never prints WAP-4 or Conventional: CONVENTIONAL is an approved business mapping.
  * D8  M2-HR already holds 3_PHASE content: technology-scoped self-checks, no stage-configuration row.
  * D9  no select controls: all 58 results are text; the Standard classification is review-only.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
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
    MinorInspectionEquipment,
    MinorInspectionInstanceField,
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
from app.services.checksheet_template_service import get_template_detail
from app.services.source_controlled_templates import SOURCE_CONTROLLED_MINOR_TEMPLATE
from tests.minor_inspection_fixtures import DATA, generator, seed_m2hr, seed_section
from tests.pantograph_fixtures import apply_revision

BACKEND = Path(__file__).resolve().parents[1]
SOURCE = DATA / "m2hr_conventional_v1.json"
AUDIT = DATA / "m2hr_conventional_v1.audit.json"
MIGRATION = BACKEND / "migrations" / "045_seed_m2hr_conventional_minor_inspection.sql"
PREFIX = "MINSP-M2HR-CONV"
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
IC_ONLY = ("IA0", "IC", "IC0")

# printed order: (code, printed heading, serials, IA/IB/IC count, IC count)
BLOCKS = [
    ("A", "TK-2 Resistance", ["1", "2"], 2, 0),
    ("B", "PC-8 Relay", ["1", "2", "3"], 3, 0),
    ("C", "DC-DC Converter", ["1", "2", "3"], 3, 0),
    ("D", "Flasher Light", ["1", "2", "3"], 3, 0),
    ("E", "CVVRS", ["1", "2"], 2, 0),
    ("F", "Speedometer", ["1", "2", "3", "4", "5", "6", "7"], 4, 3),
    ("G", "TMDDS", ["1"], 1, 0),
    ("H", "Pressure Relays, Pressure Switches", ["1", "2", "3", "4", "5"], 5, 0),
    ("I", "Air Flow Relays", ["1"], 0, 1),
    ("J", "Gauges", ["1", "2", "3", "4", "5"], 4, 1),
    ("K", "Marker Lights", ["1", "2", "3"], 3, 0),
    ("L", "UA ,U Meter & Ammeter", ["1", "2", "3"], 3, 0),
    ("M", "MPCS", ["1", "2", "3", "4", "5", "6", "7"], 7, 0),
    ("N", "Signalling Lamp / Panel", ["1", "2", "3"], 3, 0),
    ("O", "Target Relays", ["1"], 1, 0),
    ("P", "SIV", ["1", "3", "4", "5", "6", "7", "8", "9", "10"], 8, 1),
]
CODES = [b[0] for b in BLOCKS]


def _source():
    return json.loads(SOURCE.read_text())


def _rows(code):
    return next(e for e in _source()["equipment"] if e["code"] == code)["checkpoints"]


def _row(code, sr):
    return next(c for c in _rows(code) if c["sr"] == sr)


# ================================================================== source transcription ==

def test_1_to_4_sixteen_printed_letter_slots_in_printed_order():
    equipment = _source()["equipment"]

    assert len(equipment) == 16
    assert [(e["code"], e["name"]) for e in equipment] == [(b[0], b[1]) for b in BLOCKS]
    assert CODES == [chr(ord("A") + i) for i in range(16)]
    assert all(e["code_is_printed"] is True for e in equipment)


def test_the_technology_is_an_approved_mapping_not_a_printed_claim():
    source = _source()["source"]

    assert source["technology"] == "CONVENTIONAL"
    assert source["printed_title"] == "Inspection performa of M2HR"
    assert source["technology_assignment_source"] == "approved_business_mapping"
    assert source["standard_column_printed"] is True
    assert "does not print WAP-4 or Conventional" in " ".join(source["notes"])


@pytest.mark.parametrize("code,name,serials,ia,ic", BLOCKS)
def test_serials_and_schedule_split_per_block(code, name, serials, ia, ic):
    rows = _rows(code)

    assert [c["sr"] for c in rows] == serials
    assert sum(1 for c in rows if c["sch"] == "IA/IB/IC") == ia
    assert sum(1 for c in rows if c["sch"] == "IC") == ic


def test_5_and_6_fifty_eight_checkpoints_and_no_group_rows():
    data = generator.load(SOURCE)
    rows = [c for e in data["equipment"] for p in e["performas"] for c in p["checkpoints"]]

    assert len(rows) == 58
    assert not any(c["is_group"] for c in rows)
    assert sum(1 for c in rows if c["sch"] == "IA/IB/IC") == 52
    assert sum(1 for c in rows if c["sch"] == "IC") == 6
    assert sum(len(c["variants"]) for c in rows) == 278          # 52 x 5 + 6 x 3


def test_7_and_8_speedometer_rows_1_to_4_are_ia_ib_ic_and_5_to_7_ic():
    assert [_row("F", s)["sch"] for s in "1234"] == ["IA/IB/IC"] * 4
    assert [_row("F", s)["sch"] for s in "567"] == ["IC"] * 3
    assert "applicability_source" not in _row("F", "5")             # IC printed on row 5 itself


def test_9_to_11_gauges_split_and_the_page_break_row():
    assert [_row("J", s)["sch"] for s in "1234"] == ["IA/IB/IC"] * 4
    assert _row("J", "5")["sch"] == "IC" and "applicability_source" not in _row("J", "5")
    j4 = _row("J", "4")
    assert j4["activity"] == "Ensure no leakage" and j4["page"] == 2
    assert j4["applicability_source"] == "inherited_from_previous_page_schedule"
    page_break = [(e["code"], c["sr"]) for e in _source()["equipment"] for c in e["checkpoints"]
                  if c.get("applicability_source") == "inherited_from_previous_page_schedule"]
    assert page_break == [("J", "4")]                              # the only one


def test_12_and_13_siv_serials_are_1_and_3_to_10_with_no_serial_2():
    serials = [c["sr"] for c in _rows("P")]

    assert serials == ["1", "3", "4", "5", "6", "7", "8", "9", "10"]
    assert "2" not in serials
    flag = next(a for a in _source()["ambiguities"] if a["id"] == "M2HRC-SIV-NO-SERIAL-2")
    assert "none is synthesised" in flag["text"]


def test_14_speedometer_row_4_is_kept_cut_off_as_one_checkpoint():
    row = _row("F", "4")

    assert row["activity"].startswith('Turn on the battery; if "Format OFF Card" appears on the screen')
    assert row["activity"].endswith("overspeed limit setting, wheel diameter etc")
    assert row["activity"].count("(") == 1 and ")" not in row["activity"]
    assert row["standard"] == "All checked ok"
    assert len([c for c in _rows("F") if c["sr"] == "4"]) == 1


def test_15_gauges_row_5_is_kept_cut_off():
    assert _row("J", "5")["activity"] == "Calibrate both BP gauges during"
    ids = {a["id"] for a in _source()["ambiguities"]}
    assert {"M2HRC-F4-TRUNCATED", "M2HRC-J5-TRUNCATED"} <= ids


def test_16_printed_spelling_and_capitalisation_are_preserved():
    text = {c["activity"] for e in _source()["equipment"] for c in e["checkpoints"]}
    for printed in ("check & ensure intactnes of all relays",
                    "Visually check & clean the SPM units, PG & junction box for any abnormality and send the "
                    "memory card to section for data retriving",
                    "Check the tightness flasher unit & its hood",
                    "Visually check the all items of CVVRS like CAMS, NVR etc"):
        assert printed in text, printed
    assert any("Buzzer,etc." in t for t in text)
    assert any("MOVs,PTs" in t for t in text)
    assert any("Q20,RSV )" in t for t in text)
    assert next(e["name"] for e in _source()["equipment"] if e["code"] == "L") == "UA ,U Meter & Ammeter"


def test_17_every_printed_standard_is_kept_exactly():
    expected = {
        "A": ["Ensured", "Checked ok"],
        "B": ["Checked ok", "Checked ok", "Ensured & sealed"],
        "C": ["Intact", "Checked ok", "All intact"],
        "D": ["Ensured", "Checked ok", "Ensured"],
        "E": ["Proper", "Ensured"],
        "F": ["Checked ok", "Good", "No damages", "All checked ok", "Proper/adjusted", "All intact", "Calibrated"],
        "G": ["Ensured"],
        "H": ["Ensured", "Ensured", "Ensured", "Intact", "Intact"],
        "I": ["Ensured"],
        "J": ["Ensured", "Ensured", "Ensured", "Ensured", "Calibrated"],
        "K": ["Proper", "Cleaned", "Ensured"],
        "L": ["Intact", "Intact", "Ensured/ Calibrated"],
        "M": ["Proper", "Cleaned", "Proper", "Proper", "Intact", "Proper", "Ensured and setting done"],
        "N": ["Intact", "Cleaned", "Ensured"],
        "O": ["Found proper & Tight"],
        "P": ["Checked OK", "Cleaned", "Intact", "Intact", "Checked OK", "Checked OK", "Intact", "Checked OK",
              "Checked OK"],
    }
    assert {code: [c["standard"] for c in _rows(code)] for code in CODES} == expected


def test_the_standard_classification_is_recorded_for_review_only():
    classification = _source()["source"]["standard_classification"]
    assert classification["row_counts"] == {"A_condition": 33, "B_ensured_or_performed": 23,
                                            "C_measurement_numeric": 0, "D_compound_either_or": 2, "E_ambiguous": 0}
    assert json.loads(AUDIT.read_text())["source"]["standard_classification"] == classification


def test_18_19_20_no_select_no_numeric_control_no_remarks_no_instance_fields():
    rows = [c for e in _source()["equipment"] for c in e["checkpoints"]]
    assert not any("ui" in c for c in rows)
    assert not any(any(ch.isdigit() for ch in c["standard"]) for c in rows)   # nothing to measure
    assert "instance_fields" not in json.dumps(_source())
    assert not any("remark" in c["activity"].lower() for c in rows)
    totals = json.loads(AUDIT.read_text())["totals"]
    assert (totals["ui_select_controls"], totals["template_instance_metadata_fields"]) == (0, 0)


# =========================================================================== migration ==

def test_migration_045_is_exactly_the_generator_output_and_only_inserts(tmp_path):
    out = tmp_path / MIGRATION.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(SOURCE),
                    "--section-code", "M2-HR", "--template-prefix", PREFIX, "--verify-technology-scoped",
                    "--no-stage-configuration-row",
                    # 045 predates variant-aware applicability; the source now declares it (049 reconciled
                    # production), so the applied history is reproduced with the explicit legacy flag.
                    "--all-variant-applicability",
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")],
                   check=True, cwd=BACKEND)

    assert out.read_text() == MIGRATION.read_text()
    assert (tmp_path / "a.json").read_text() == AUDIT.read_text()
    body = MIGRATION.read_text()
    assert not re.search(r"\bDELETE\s+FROM\b", body) and not re.search(r"\bTRUNCATE\b", body)
    assert "setval" not in body
    assert len(re.findall(r"\bUPDATE\b", body)) == 1               # the parent_field_id re-point only
    assert "INSERT INTO minor_inspection_stage_configuration" not in body
    assert "e.technology = 'CONVENTIONAL'" in body                   # technology-scoped self-checks
    assert "MINSP-M2HR-3PH" not in body and "'3_PHASE'" not in body
    assert "minor inspection equipment already exists for M2-HR/CONVENTIONAL" in body


def test_the_other_conventional_seed_still_regenerates_identically(tmp_path):
    """M2-HR 3_PHASE (029) predates this generator and is pinned by its own tests; 042 is regenerated here."""
    migration = next((BACKEND / "migrations").glob("042_*.sql"))
    out = tmp_path / migration.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                    str(DATA / "m1hr_conventional_v1.json"), "--section-code", "M1-HR", "--template-prefix",
                    "MINSP-M1HR-CONV", "--no-stage-configuration-row", "--verify-technology-scoped",
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")], check=True, cwd=BACKEND)
    assert out.read_text() == migration.read_text()


# ============================================================================== database ==

@pytest.fixture()
def w():
    """Production shape: M2-HR 3_PHASE Minor + Major M2-HR, M1-HR CONVENTIONAL (042 + 044 Pantograph), then
    the new M2-HR CONVENTIONAL seed. Pre-045 snapshots are kept for regression comparison."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    m1, m2 = Section(name="M1-HR"), Section(name="M2-HR")
    db.add_all([m1, m2])
    db.commit()
    major_eq = Equipment(equipment_code="M2-MAJ", equipment_name="M2 Major equipment", is_active=True)
    db.add(major_eq)
    db.flush()
    db.add(SectionEquipmentMap(section_id=m2.id, equipment_id=major_eq.id, technology="Conventional", is_active=True))
    major = ChecksheetTemplate(template_code="M2-MAJOR-1", version=1, equipment_id=major_eq.id, section_id=m2.id,
                               technology="CONVENTIONAL", template_name="M2 Major checksheet", is_active=True)
    db.add(major)
    db.flush()
    db.add(TemplateField(template_id=major.id, field_key="major_1", field_label="Major M2 row", field_type="text",
                         display_order=1, required=True, page_number=1, is_active=True))
    tech = User(employee_id="M2CONV", name="M2 Tech", mobile="9000004201", email="m2c@x.com", password_hash="x",
                role="Technician", is_active=True, section_id=m2.id)
    admin = User(employee_id="ADM2", name="Admin", mobile="9000004202", email="a2@x.com", password_hash="x",
                 role="Admin", is_active=True)
    conv = Locomotive(loco_number="22560", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True)
    three = Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    db.add_all([tech, admin, conv, three])
    db.commit()
    seed_m2hr(db, m2.id)                                             # live 3_PHASE M2-HR (migration 029)
    seed_section(db, DATA / "m1hr_conventional_v1.json", m1.id, "M1-HR", "MINSP-M1HR-CONV",
                 technology="CONVENTIONAL", stage_configuration_row=False)
    apply_revision(db, m1.id, technologies=("CONVENTIONAL",))        # 044: + PT-1 / PT-2

    def snapshot():
        return {t.id: (t.template_code, t.is_active, tuple(sorted((f.id, f.field_label, f.field_type, f.options)
                                                                  for f in t.fields)))
                for t in db.query(ChecksheetTemplate).all()}

    before = snapshot()
    resolved_before = {v: resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant=v,
                                                workflow_stage_type="SCHEDULE_INSPECTION", db=db) for v in MINOR}
    three_before = {v: resolve_applicability(loco_type="WAP-7", schedule_family="MINOR", schedule_variant=v,
                                             workflow_stage_type="SCHEDULE_INSPECTION", db=db) for v in MINOR}
    seeded = seed_section(db, SOURCE, m2.id, "M2-HR", PREFIX, technology="CONVENTIONAL", stage_configuration_row=False)
    yield {"db": db, "m2": m2, "tech": tech, "admin": admin, "conv": conv, "major": major, "seeded": seeded,
           "before": before, "snapshot": snapshot, "resolved_before": resolved_before, "three_before": three_before}
    db.close()


def _tpl(w, code):
    return w["seeded"]["templates"][code]


def _resolve(w, loco_type, variant):
    return resolve_applicability(loco_type=loco_type, schedule_family="MINOR", schedule_variant=variant,
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])


def test_db_slots_are_printed_letters_with_letter_labels(w):
    rows = (w["db"].query(MinorInspectionEquipment)
            .filter_by(section_id=w["m2"].id, technology="CONVENTIONAL")
            .order_by(MinorInspectionEquipment.display_order).all())

    assert [r.source_code for r in rows] == CODES
    assert all(r.source_code_is_printed for r in rows)
    assert [r.display_label for r in rows] == [f"{c} - {n}" for c, n, *_ in BLOCKS]


@pytest.mark.parametrize("variant", MINOR)
def test_21_all_sixteen_requirements_appear_on_every_variant(w, variant):
    items = [i for i in _resolve(w, "WAP-4", variant) if i.section_name == "M2-HR"]

    assert [i.minor_inspection_equipment_code for i in items] == CODES
    assert all(i.is_required for i in items)


@pytest.mark.parametrize("variant", MINOR)
def test_22_and_23_rendered_checkpoint_counts(w, variant):
    total = sum(minor_inspection_service.result_checkpoint_count(w["db"], _tpl(w, code).id, variant)
                for code in CODES)
    assert total == (58 if variant in IC_ONLY else 52)
    for code, _name, serials, ia, ic in BLOCKS:
        fields = get_template_detail(w["db"], _tpl(w, code).id, schedule_variant=variant)["fields"]
        assert len(fields) == (ia + ic if variant in IC_ONLY else ia), (code, variant)


def test_db_fields_are_text_with_the_printed_standard_and_nothing_else(w):
    fields = [f for code in CODES for f in _tpl(w, code).fields]

    assert len(fields) == 58
    assert {f.field_type for f in fields} == {"text"}
    assert all(f.options is None and f.default_value is None and f.required for f in fields)
    assert all(f.standard_value for f in fields)
    rows = (w["db"].query(MinorInspectionInstanceField)
            .join(ChecksheetTemplate, ChecksheetTemplate.id == MinorInspectionInstanceField.template_id)
            .filter(ChecksheetTemplate.template_code.like(f"{PREFIX}-%")).all())
    assert rows == []


@pytest.mark.parametrize("variant", MINOR)
def test_24_and_25_the_conventional_package_rises_from_14_to_30_with_no_tb_ta(w, variant):
    before = w["resolved_before"][variant]
    after = _resolve(w, "WAP-4", variant)

    assert len({i.minor_inspection_equipment_id for i in before}) == 14
    assert len({i.minor_inspection_equipment_id for i in after}) == 30
    for stage in ("TEST_BEFORE", "TEST_AFTER"):
        assert resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant=variant,
                                     workflow_stage_type=stage, db=w["db"]) == []
    assert w["db"].query(MinorInspectionStageConfiguration).filter_by(technology="CONVENTIONAL").one_or_none() is None


@pytest.mark.parametrize("variant", MINOR)
def test_26_and_27_the_3_phase_package_and_m2hr_3_phase_are_unchanged(w, variant):
    before = w["three_before"][variant]
    after = _resolve(w, "WAP-7", variant)

    assert [(i.template_id, i.minor_inspection_equipment_id) for i in after] == \
        [(i.template_id, i.minor_inspection_equipment_id) for i in before]
    assert not {i.minor_inspection_equipment_code for i in after if i.section_name == "M2-HR"} - \
        {chr(ord("A") + n) for n in range(20)}


def test_27_and_28_every_pre_existing_template_is_byte_identical(w):
    after = w["snapshot"]()
    for tid, row in w["before"].items():
        assert after[tid] == row, tid
    major = w["db"].get(ChecksheetTemplate, w["major"].id)
    assert major.minor_inspection_equipment_id is None and [f.field_label for f in major.fields] == ["Major M2 row"]
    assert major.id not in {i.template_id for i in _resolve(w, "WAP-4", "IB")}


def test_every_slot_creates_and_submits_on_every_variant(w):
    db, visit = w["db"], 7000
    for code in CODES:
        tpl = _tpl(w, code)
        for variant in MINOR:
            visit += 1
            values = [ChecksheetFieldValue(field_id=cp.template_field_id, value="Done")
                      for cp in minor_inspection_service.applicable_checkpoints(db, tpl.id, variant)]
            created = create_checksheet(db, ChecksheetHeaderCreate(
                locomotive_id=w["conv"].id, section_id=w["m2"].id, template_id=tpl.id, work_type=variant,
                values=values, shed_visit_id=visit, schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type="SCHEDULE_INSPECTION"), w["tech"])
            change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED), w["tech"])
    assert db.query(ChecksheetHeader).count() == 16 * 5


def test_29_seeding_creates_no_visit_and_no_checksheet(w):
    assert w["db"].query(ChecksheetHeader).count() == 0
    body = MIGRATION.read_text()
    assert "INSERT INTO checksheet_header" not in body and "shed_visit" not in body


def test_30_the_new_templates_are_source_generated_and_admin_editable(w):
    """Source-generated is provenance, not a lock: Admins edit these live; other roles cannot.
    The HTTP behaviour is covered in test_source_generated_template_authoring.py."""
    from tests.minor_inspection_fixtures import assert_source_generated_and_admin_managed
    tpl = _tpl(w, "F")
    assert assert_source_generated_and_admin_managed(w["db"], [tpl]) == 1
