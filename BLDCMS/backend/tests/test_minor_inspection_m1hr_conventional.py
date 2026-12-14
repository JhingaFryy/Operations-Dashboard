"""M1-HR CONVENTIONAL (WAP-4) Minor Schedule Inspection (migration 042).

Source: M1HR_Conventional.pdf, six scanned pages, printed title
"ELS/BL/M1HR - Check sheet for WAP4 for Inspection schedule", transcribed in
scripts/data/minor_inspection/m1hr_conventional_v1.json. User decisions (2026-09-19):

  * D1/D2: HT-1 / HT-2 and Driving Desk-1 / Desk-2 print word-for-word identical activity text under
    DIFFERENT headings (Reverser-1 vs Reverser-2, BL-1/MP-1 vs BL-2/MP-2). They are kept as two
    separate checkpoint lists, never one shared definition, so each slot keeps its printed identity.
  * D3: page 4 prints BL-2, not BL-1 - "PDF source accepted as authoritative: BL-2."
  * D4: TK PANEL rows 3 and 4 print the same sentence; BOTH are kept, no deduplication.
  * D5: C118 prints serials 9 and 10, so serial 9 appears twice on page 6 (TK PANEL and C118).
    Printed serials are preserved; the merged IA/IB/IC cell applies to both C118 rows.
  * D7: the page image reads "CAB AC" and leaves the opening parenthesis unclosed; preserved.
  * D9: Remarks, staff / SSE-JE names and signatures, Loco No., Sch. and Date are printed on the
    paper but belong to the application, and are not seeded.
  * The performa prints no Standard column, so every checkpoint is free text with no Standard and
    no dropdown - the M4-HR blank-cell rule is NOT used here, because every blank Sch. cell in this
    document sits inside a merged block and takes the label printed at the top of it.

This is CONFIGURATION STAGING ONLY (D6): CONVENTIONAL has no Test Before / Test After performa, no
stage-configuration row, and no WAP-4 Minor visit may be created from it.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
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
from app.models.minor_inspection import (
    MinorInspectionCheckpoint,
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
from app.services import minor_inspection_service
from app.services.checksheet_service import change_checksheet_status, create_checksheet
from app.services.checksheet_template_service import get_template_detail
from tests.minor_inspection_fixtures import DATA, generator, load_source, seed_m1hr, seed_section

BACKEND = Path(__file__).resolve().parents[1]
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
IC_ONLY = ("IA0", "IC", "IC0")
SOURCE = DATA / "m1hr_conventional_v1.json"
AUDIT = DATA / "m1hr_conventional_v1.audit.json"
MIGRATION = BACKEND / "migrations" / "042_seed_m1hr_conventional_minor_inspection.sql"
PREFIX = "MINSP-M1HR-CONV"
VISIT = 21

# printed display order -> (code, printed name, result checkpoints, group headings, IA/IB, IC-only)
SLOTS = [
    ("HT_1", "HT-1 : Reverser & EPC", 21, 2, 15, 6),
    ("HT_2", "HT-2 : Reverser & EPC", 21, 2, 15, 6),
    ("DRIVING_DESK_1", "Driving Desk-1", 12, 6, 12, 0),
    ("DRIVING_DESK_2", "Driving Desk-2", 13, 7, 13, 0),
    ("SWITCH_BOARD", "Switch board", 4, 0, 4, 0),
    ("HVSI_1_AND_2", "HVSI-1 & 2", 4, 0, 4, 0),
    ("ZCPA", "ZCPA", 4, 0, 4, 0),
    ("ZPT", "ZPT", 2, 0, 2, 0),
    ("TMDDS", "TMDDS", 2, 0, 2, 0),
    ("OTHER_PROGRAMME_SWITCHES", "Other programme Switches", 1, 0, 1, 0),
    ("TK_PANEL", "TK PANEL", 9, 0, 6, 3),
    ("C118", "C118", 2, 0, 2, 0),
]
CODES = [s[0] for s in SLOTS]


def _source():
    return json.loads(SOURCE.read_text())


def _rows(code):
    """Printed rows of one slot, straight from the source JSON (groups included, in order)."""
    return next(e for e in _source()["equipment"] if e["code"] == code)["checkpoints"]


def _results(code):
    return [c for c in _rows(code) if c.get("kind") != "group"]


def _groups(code):
    return [c for c in _rows(code) if c.get("kind") == "group"]


# ======================================================================= TRANSCRIPTION ==

def test_1_exactly_twelve_conventional_equipment():
    data = _source()

    assert len(data["equipment"]) == 12
    assert data["source"]["technology"] == "CONVENTIONAL"
    assert data["source"]["standard_column_printed"] is False


def test_2_exact_equipment_order_codes_and_printed_names():
    data = _source()

    assert [(e["code"], e["name"]) for e in data["equipment"]] == [(c, n) for c, n, *_ in SLOTS]
    # D8: every code is synthetic - the sheet prints headings, never codes.
    assert not any(e["code_is_printed"] for e in data["equipment"])


@pytest.mark.parametrize("code,name,n_cp,n_group,ia,ic", SLOTS)
def test_checkpoint_and_group_counts_per_equipment(code, name, n_cp, n_group, ia, ic):
    results, groups = _results(code), _groups(code)

    assert (len(results), len(groups)) == (n_cp, n_group)
    assert sum(1 for c in results if c["sch"] == "IA/IB/IC") == ia
    assert sum(1 for c in results if c["sch"] == "IC") == ic


def test_the_approved_totals_are_exactly_what_the_source_carries():
    data = load_source(SOURCE)
    rows = [c for e in data["equipment"] for p in e["performas"] for c in p["checkpoints"]]
    results = [c for c in rows if not c["is_group"]]

    assert len(data["equipment"]) == 12
    assert (len(results), len(rows) - len(results), len(rows)) == (95, 17, 112)
    assert sum(1 for c in results if c["sch"] == "IA/IB/IC") == 80
    assert sum(1 for c in results if c["sch"] == "IC") == 15
    # 80 x 5 + 15 x 3 + 17 group headings x 5 = 530
    assert sum(len(c["variants"]) for c in rows) == 530


def test_4_ht1_keeps_the_printed_reverser_1_heading():
    assert [g["activity"] for g in _groups("HT_1")] == ["Reverser-1", "EP Contactor"]


def test_5_ht2_keeps_the_printed_reverser_2_heading():
    assert [g["activity"] for g in _groups("HT_2")] == ["Reverser-2", "EP Contactor"]


def test_6_ht_activity_text_is_identical_where_the_source_is_identical():
    """D1: the two slots print the same 21 activities - only the heading differs."""
    ht1, ht2 = _results("HT_1"), _results("HT_2")

    assert [(c["sr"], c["sch"], c["activity"]) for c in ht1] == [(c["sr"], c["sch"], c["activity"]) for c in ht2]
    assert [g["activity"] for g in _groups("HT_1")] != [g["activity"] for g in _groups("HT_2")]
    # ...and they are two independent lists in the JSON, never one shared definition (D1).
    assert "shared_checkpoints" not in _source()
    assert all("checkpoints" in e and "checkpoints_ref" not in e for e in _source()["equipment"])


def test_8_desk_1_uses_bl_1_and_mp_1():
    assert [g["activity"] for g in _groups("DRIVING_DESK_1")] == [
        "BL-1", "MP-1", "Pedal switch", "Cab Fan:", "Cab Heater:", "Signal Exchange LED Unit:"]


def test_9_desk_2_uses_bl_2_and_mp_2():
    """D3: the brief said BL-1; page 4 prints BL-2, and the PDF is authoritative."""
    assert [g["activity"] for g in _groups("DRIVING_DESK_2")] == [
        "BL-2", "MP-2", "Pedal switch", "Cab Fan:", "Cab Heater:", "Signal Exchange LED Unit:", "TFVT"]
    assert "BL-1" not in [g["activity"] for g in _groups("DRIVING_DESK_2")]


def test_the_bl2_resolution_is_recorded_in_the_audit_provenance():
    audit = json.loads(AUDIT.read_text())
    flag = next(a for a in audit["ambiguities"] if a["id"] == "M1HRC-BL2-VS-BL1")

    assert flag["equipment"] == "DRIVING_DESK_2"
    assert "PDF source accepted as authoritative: BL-2." in flag["text"]
    assert "DRIVING_DESK_2" in [e["source_code"] for e in audit["equipment"]]
    assert "M1HRC-BL2-VS-BL1" in next(
        e for e in audit["equipment"] if e["source_code"] == "DRIVING_DESK_2")["ambiguity_flags"]


def test_10_only_desk_2_carries_tfvt():
    assert "TFVT" in [g["activity"] for g in _groups("DRIVING_DESK_2")]
    assert "TFVT" not in [g["activity"] for g in _groups("DRIVING_DESK_1")]
    # Desk-2's rows 1-12 repeat Desk-1's exactly; row 13 is the only extra.
    d1, d2 = _results("DRIVING_DESK_1"), _results("DRIVING_DESK_2")
    assert [c["activity"] for c in d2][:12] == [c["activity"] for c in d1]
    assert d2[12]["sr"] == "13"


def test_12_page_five_serials_run_one_to_seventeen_across_independent_equipment():
    """The sheet numbers page 5 continuously, so each slot starts at a non-1 serial. Never renumbered."""
    page5 = [(code, [c["sr"] for c in _results(code)]) for code, *_ in SLOTS
             if all(c["page"] == 5 for c in _rows(code))]

    assert page5 == [("SWITCH_BOARD", ["1", "2", "3", "4"]), ("HVSI_1_AND_2", ["5", "6", "7", "8"]),
                     ("ZCPA", ["9", "10", "11", "12"]), ("ZPT", ["13", "14"]),
                     ("TMDDS", ["15", "16"]), ("OTHER_PROGRAMME_SWITCHES", ["17"])]
    assert [s for _, srs in page5 for s in srs] == [str(n) for n in range(1, 18)]


def test_11_hvsi_1_and_2_is_one_slot_not_two():
    assert [c for c, *_ in SLOTS].count("HVSI_1_AND_2") == 1
    assert not any(c.startswith("HVSI_1") and c != "HVSI_1_AND_2" for c, *_ in SLOTS)
    assert next(n for c, n, *_ in SLOTS if c == "HVSI_1_AND_2") == "HVSI-1 & 2"


def test_13_tk_panel_keeps_both_identical_rows_three_and_four():
    """D4: no authoritative evidence that either is a printing mistake, so both stay."""
    rows = _results("TK_PANEL")

    assert [c["sr"] for c in rows] == [str(n) for n in range(1, 10)]
    assert rows[2]["activity"] == rows[3]["activity"] == "Check the coil and shunts."
    flag = next(a for a in json.loads(AUDIT.read_text())["ambiguities"]
                if a["id"] == "M1HRC-TKPANEL-DUPLICATE-ROW")
    assert flag["equipment"] == "TK_PANEL" and flag["severity"] == "warning"


def test_14_c118_keeps_printed_serials_nine_and_ten():
    """D5: not renumbered to 1/2 - and serial 9 therefore appears twice on page 6."""
    c118 = _results("C118")

    assert [c["sr"] for c in c118] == ["9", "10"]
    assert [c["activity"] for c in c118] == ["Check the time delay I/L.", "Check the delay time 0.5 sec."]
    page6 = [c["sr"] for code in ("TK_PANEL", "C118") for c in _results(code)]
    assert page6.count("9") == 2
    assert all(c["page"] == 6 for c in c118)


def test_15_merged_schedule_cells_are_inherited_with_their_own_provenance():
    """Every blank printed cell sits in a merged block: the first row carries the printed label and
    the rows under it inherit it, marked so a merged label is never read back as printed on the row."""
    merged, printed = [], []
    for code, *_ in SLOTS:
        for c in _results(code):
            (merged if c.get("applicability_source") == "printed_on_merged_cell_above" else printed).append(c)

    assert len(merged) == 65 and len(printed) == 30
    assert all(c["sch"] in ("IA/IB/IC", "IC") for c in merged)          # never blank in the DB
    assert all("applicability_source" not in c for c in printed)       # default: printed_on_row
    # The M4-HR independent blank-cell rule is NOT used anywhere in this source.
    assert not any("sch_derived" in c or "derived_rule" in c for code, *_ in SLOTS for c in _rows(code))
    assert json.loads(AUDIT.read_text())["totals"]["derived_blank_cell_rows"] == 0


def test_the_merged_spans_match_the_printed_blocks():
    """HT Reverser IA/IB/IC over 1-8 then IC over 9-12; EP Contactor IA/IB/IC 13-19 then IC 20-21;
    TK PANEL IA/IB/IC 1-6 then IC 7-9; C118 IA/IB/IC over both rows."""
    for code in ("HT_1", "HT_2"):
        by_sr = {c["sr"]: c["sch"] for c in _results(code)}
        assert [by_sr[str(n)] for n in range(1, 22)] == ["IA/IB/IC"] * 8 + ["IC"] * 4 + ["IA/IB/IC"] * 7 + ["IC"] * 2
    assert [c["sch"] for c in _results("TK_PANEL")] == ["IA/IB/IC"] * 6 + ["IC"] * 3
    assert [c["sch"] for c in _results("C118")] == ["IA/IB/IC", "IA/IB/IC"]


def test_18_no_standard_value_is_invented_anywhere():
    assert all(c["standard"] is None for code, *_ in SLOTS for c in _rows(code))
    assert json.loads(AUDIT.read_text())["source"]["standard_column_printed"] is False


def test_19_no_select_control_is_proposed_on_any_row():
    assert not any("ui" in c for code, *_ in SLOTS for c in _rows(code))
    assert json.loads(AUDIT.read_text())["totals"]["ui_select_controls"] == 0


def test_20_no_remarks_staff_or_signature_prompt_is_seeded():
    """D9: printed on every page, owned by the application, never a checkpoint or metadata field."""
    data = _source()
    text = " ".join(c["activity"] for code, *_ in SLOTS for c in _rows(code)).lower()

    assert "instance_fields" not in json.dumps(data)
    assert json.loads(AUDIT.read_text())["totals"]["template_instance_metadata_fields"] == 0
    for banned in ("remark", "staff name", "designation", "sse/je", "loco no", "signature"):
        assert banned not in text, banned


def test_d7_other_programme_switches_heading_is_recorded_exactly_as_printed():
    printed = ("Other programme Switches (HAD, HSM, HQOP-1, HQOP-2, HOBA, RTIS MCB, "
               "CAB AC Selection switch")
    notes = " ".join(_source()["source"]["notes"])
    flag = next(a for a in json.loads(AUDIT.read_text())["ambiguities"]
                if a["id"] == "M1HRC-OTHER-SWITCHES-HEADING")

    assert printed in notes and printed in flag["text"]
    assert printed.count("(") == 1 and ")" not in printed      # never silently closed
    assert "CAB AC" in printed and "CAB.AC" not in printed
    # The note and the flag name the rejected spelling only to record that it was rejected.
    assert "(not 'CAB.AC')" in notes and "not 'CAB.AC'" in flag["text"]


def test_no_pantograph_is_configured_by_this_source():
    assert not any("PANTOGRAPH" in e["code"] or "PT_" in e["code"] for e in _source()["equipment"])
    assert "pantograph" not in " ".join(c["activity"] for code, *_ in SLOTS for c in _rows(code)).lower()


# ========================================================================= MIGRATION ==

def test_migration_is_exactly_the_generator_output_and_only_inserts(tmp_path):
    out = tmp_path / MIGRATION.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(SOURCE),
                    "--section-code", "M1-HR", "--template-prefix", PREFIX, "--no-stage-configuration-row",
                    "--verify-technology-scoped",
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")], check=True, cwd=BACKEND)

    assert out.read_text() == MIGRATION.read_text()
    assert (tmp_path / "a.json").read_text() == AUDIT.read_text()
    body = MIGRATION.read_text()
    assert not re.search(r"\bDELETE\s+FROM\b", body) and not re.search(r"\bTRUNCATE\b", body)
    assert re.findall(r"\bDROP\b(?! TABLE| COLUMN| CONSTRAINT| INDEX)", body) == re.findall(r"\bDROP\b", body)
    assert all("ON COMMIT DROP" in line for line in body.splitlines() if "DROP" in line)
    assert "setval" not in body
    assert len(re.findall(r"\bUPDATE\b", body)) == 1     # the parent_field_id re-point, nothing else


def test_24_the_migration_never_creates_or_flips_a_completeness_flag():
    """D6: configuration staging only. CONVENTIONAL gains no stage-configuration row at all, and a
    missing row reads as FALSE, so the stage stays incomplete either way."""
    body = MIGRATION.read_text()

    assert "INSERT INTO minor_inspection_stage_configuration" not in body
    assert "UPDATE minor_inspection_stage_configuration" not in body
    assert "No minor_inspection_stage_configuration row is created for CONVENTIONAL" in body
    # ...and it refuses outright to run if anything has already declared a technology complete.
    assert ("IF EXISTS (SELECT 1 FROM minor_inspection_stage_configuration "
            "WHERE all_required_sections_configured) THEN") in body


def test_the_migration_is_guarded_second_run_refusing_and_scoped_to_conventional():
    body = MIGRATION.read_text()

    assert "minor inspection equipment already exists for M1-HR/CONVENTIONAL" in body
    assert "templates with prefix MINSP-M1HR-CONV already exist" in body
    # Post-seed self-checks are scoped to this technology, so 3_PHASE M1-HR rows never count.
    assert "e.technology = 'CONVENTIONAL'" in body
    assert body.count("BEGIN;") == 1 and body.rstrip().endswith("COMMIT;")


def test_the_migration_touches_no_other_section_and_no_ui_metadata():
    body = MIGRATION.read_text()

    assert "MINSP-M1HR-3PH" not in body                       # 3_PHASE M1-HR is never named
    # No dropdown is written: "options" appears only in the self-check that asserts there are none.
    assert "'select'" not in body
    assert re.search(r"INSERT INTO template_fields[^;]*", body).group(0).count("options") == 0
    assert body.count("f.options IS NULL") == 1
    assert "'CONVENTIONAL'" in body and "'3_PHASE'" not in body
    for guard in ("legacy equipment changed", "section_equipment_map changed",
                  "TB/TA applicability changed", "checksheet_header changed"):
        assert guard in body


def test_existing_seeds_still_regenerate_byte_identically(tmp_path):
    """The two new generator flags are opt-in: every already-applied seed is unchanged."""
    for name, code, prefix, num in (("m1hr_3phase", "M1-HR", "MINSP-M1HR-3PH", "032"),
                                    ("m35cp_3phase", "M35-CP", "MINSP-M35CP-3PH", "034"),
                                    ("m35tm_3phase", "M35-TM", "MINSP-M35TM-3PH", "035"),
                                    ("m4hr_3phase", "M4-HR", "MINSP-M4HR-3PH", "038")):
        migration = next((BACKEND / "migrations").glob(f"{num}_*.sql"))
        out = tmp_path / migration.name
        subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                        str(DATA / f"{name}_v1.json"), "--section-code", code, "--template-prefix", prefix,
                        "--migration", str(out), "--audit", str(tmp_path / f"{name}.json")], check=True, cwd=BACKEND)
        assert out.read_text() == migration.read_text(), name
        assert (tmp_path / f"{name}.json").read_text() == (DATA / f"{name}_v1.audit.json").read_text(), name


# ========================================================================== DATABASE ==

@pytest.fixture()
def w():
    """One section holding all three kinds of M1-HR content at once: Major, 3_PHASE Minor and the
    new CONVENTIONAL Minor. Only the last is new; the other two must come through untouched."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    section = Section(name="M1-HR")
    db.add(section)
    db.commit()
    major_eq = Equipment(equipment_code="HT-1", equipment_name="HT Panel-1", is_active=True)
    db.add(major_eq)
    db.flush()
    db.add(SectionEquipmentMap(section_id=section.id, equipment_id=major_eq.id, technology="Conventional",
                               is_active=True))
    major_tpl = ChecksheetTemplate(template_code="M1-MAJOR-HT1", version=1, equipment_id=major_eq.id,
                                   section_id=section.id, technology="CONVENTIONAL",
                                   template_name="Checksheet for HT Panel-1 Overhauling", is_active=True)
    db.add(major_tpl)
    db.flush()
    db.add(TemplateField(template_id=major_tpl.id, field_key="major_1", field_label="Major HT panel row",
                         field_type="text", display_order=1, required=True, page_number=1, is_active=True))
    user = User(employee_id="M1CONV", name="M1 Tech", mobile="9000004101", email="m1c@x.com",
                password_hash="x", role="Technician", is_active=True, section_id=section.id)
    loco = Locomotive(loco_number="22560", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True)
    db.add_all([user, loco])
    db.commit()
    three_phase = seed_m1hr(db, section.id)                       # the live 3_PHASE configuration
    seeded = seed_section(db, SOURCE, section.id, "M1-HR", PREFIX, technology="CONVENTIONAL",
                          stage_configuration_row=False)      # as migration 042 does: no row at all
    yield {"db": db, "section": section, "seeded": seeded, "three_phase": three_phase,
           "major_tpl": major_tpl, "major_eq": major_eq, "user": user, "loco": loco}
    db.close()


def _tpl(w, code):
    return w["seeded"]["templates"][code]


def _conventional(db):
    return (db.query(MinorInspectionEquipment)
            .filter(MinorInspectionEquipment.technology == "CONVENTIONAL")
            .order_by(MinorInspectionEquipment.display_order).all())


def test_1_db_exactly_twelve_conventional_equipment_rows(w):
    rows = _conventional(w["db"])

    assert len(rows) == 12
    assert all(r.technology == "CONVENTIONAL" and r.is_active for r in rows)


def test_2_db_equipment_order_codes_and_labels(w):
    rows = _conventional(w["db"])

    assert [r.source_code for r in rows] == CODES
    assert [r.display_label for r in rows] == [n for _, n, *_ in SLOTS]
    assert [r.display_order for r in rows] == list(range(1, 13))
    assert not any(r.source_code_is_printed for r in rows)


@pytest.mark.parametrize("variant", MINOR)
def test_23_a_fresh_conventional_visit_resolves_exactly_twelve_requirements(w, variant):
    items = resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant=variant,
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])

    assert len(items) == 12
    assert [i.minor_inspection_equipment_code for i in items] == CODES
    assert all(i.section_name == "M1-HR" and i.is_required for i in items)


def test_3_ht1_and_ht2_are_two_requirements_never_one(w):
    items = resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant="IB",
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])
    ht = [i for i in items if i.minor_inspection_equipment_code in ("HT_1", "HT_2")]

    assert len(ht) == 2
    assert len({i.minor_inspection_equipment_id for i in ht}) == 2
    assert len({i.template_id for i in ht}) == 2
    assert {i.minor_inspection_equipment_label for i in ht} == {"HT-1 : Reverser & EPC", "HT-2 : Reverser & EPC"}


def test_7_the_two_driving_desks_are_two_requirements_never_one(w):
    items = resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant="IB",
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])
    desks = [i for i in items if i.minor_inspection_equipment_code.startswith("DRIVING_DESK")]

    assert len(desks) == 2
    assert len({i.minor_inspection_equipment_id for i in desks}) == 2
    assert len({i.template_id for i in desks}) == 2
    assert {i.minor_inspection_equipment_label for i in desks} == {"Driving Desk-1", "Driving Desk-2"}


def test_4_and_5_each_ht_slot_renders_its_own_reverser_heading(w):
    def headings(code):
        return [f.field_label for f in
                sorted(_tpl(w, code).fields, key=lambda f: f.display_order) if f.field_type == "group"]

    assert headings("HT_1") == ["Reverser-1", "EP Contactor"]
    assert headings("HT_2") == ["Reverser-2", "EP Contactor"]


def test_the_two_ht_slots_hold_separate_rows_that_happen_to_read_the_same(w):
    """Identical text, two independent sets of fields - editing one can never move the other."""
    def rows(code):
        return [(f.display_order, f.field_label, f.field_type) for f in
                sorted(_tpl(w, code).fields, key=lambda f: f.display_order) if f.field_type != "group"]

    assert rows("HT_1") == rows("HT_2")
    ids1 = {f.id for f in _tpl(w, "HT_1").fields}
    ids2 = {f.id for f in _tpl(w, "HT_2").fields}
    assert not ids1 & ids2
    assert _tpl(w, "HT_1").id != _tpl(w, "HT_2").id


@pytest.mark.parametrize("variant", MINOR)
def test_16_and_17_rendered_checkpoint_counts_per_variant(w, variant):
    db, ic = w["db"], variant in IC_ONLY
    total = 0
    for code, _, n_cp, _, ia, ic_only in SLOTS:
        expected = n_cp if ic else ia
        assert minor_inspection_service.result_checkpoint_count(db, _tpl(w, code).id, variant) == expected, code
        total += expected

    assert total == (95 if ic else 80)


@pytest.mark.parametrize("variant", MINOR)
def test_the_rendered_template_shows_groups_and_checkpoints_only(w, variant):
    fields = get_template_detail(w["db"], _tpl(w, "HT_1").id, schedule_variant=variant)["fields"]

    assert {f["field_type"] for f in fields} == {"text", "group"}
    assert len([f for f in fields if f["field_type"] == "text"]) == (21 if variant in IC_ONLY else 15)
    assert len([f for f in fields if f["field_type"] == "group"]) == 2


def test_18_db_no_standard_and_19_no_options_anywhere(w):
    fields = [f for code in CODES for f in _tpl(w, code).fields]

    assert len(fields) == 112
    assert all(f.standard_value is None for f in fields)
    assert all(f.options is None for f in fields)
    assert all(f.default_value is None for f in fields)
    assert {f.field_type for f in fields} == {"text", "group"}


def test_20_db_no_instance_metadata_field_exists_for_conventional(w):
    rows = (w["db"].query(MinorInspectionInstanceField)
            .join(ChecksheetTemplate, ChecksheetTemplate.id == MinorInspectionInstanceField.template_id)
            .filter(ChecksheetTemplate.template_code.like(f"{PREFIX}-%")).all())

    assert rows == []
    assert all(f.required for code in CODES for f in _tpl(w, code).fields if f.field_type != "group")


def test_21_every_template_renders_only_its_own_fields(w):
    for code in CODES:
        tpl = _tpl(w, code)
        fields = get_template_detail(w["db"], tpl.id, schedule_variant="IC")["fields"]

        assert {f["id"] for f in fields} == {f.id for f in tpl.fields}
        assert all(f.template_id == tpl.id for f in tpl.fields)


def test_13_and_14_db_printed_serials_survive_the_seed(w):
    def serials(code):
        rows = (w["db"].query(MinorInspectionCheckpoint)
                .filter(MinorInspectionCheckpoint.template_id == _tpl(w, code).id)
                .order_by(MinorInspectionCheckpoint.display_order).all())
        return [(c.source_serial_no, c.source_schedule_label, c.field.field_label) for c in rows
                if c.field.field_type != "group"]

    tk, c118 = serials("TK_PANEL"), serials("C118")
    assert [s for s, _, _ in tk] == [str(n) for n in range(1, 10)]
    assert tk[2][2] == tk[3][2] == "Check the coil and shunts."
    assert [s for s, _, _ in c118] == ["9", "10"]
    assert [lbl for _, lbl, _ in c118] == ["IA/IB/IC", "IA/IB/IC"]


def test_15_db_every_checkpoint_keeps_a_printed_schedule_label(w):
    rows = (w["db"].query(MinorInspectionCheckpoint)
            .join(ChecksheetTemplate, ChecksheetTemplate.id == MinorInspectionCheckpoint.template_id)
            .filter(ChecksheetTemplate.template_code.like(f"{PREFIX}-%")).all())
    results = [c for c in rows if c.field.field_type != "group"]

    assert len(results) == 95
    # Nothing is stored NULL here: a merged cell prints a label, unlike M4-HR's genuinely blank ones.
    assert all(c.source_schedule_label in ("IA/IB/IC", "IC") for c in results)
    assert sum(1 for c in results if c.source_schedule_label == "IA/IB/IC") == 80
    assert sum(1 for c in results if c.source_schedule_label == "IC") == 15


def test_22_every_slot_can_be_created_and_submitted_on_every_variant(w):
    db, created = w["db"], []
    for variant in MINOR:
        for code in CODES:
            tpl = _tpl(w, code)
            values = [ChecksheetFieldValue(field_id=cp.template_field_id, value="Done")
                      for cp in minor_inspection_service.applicable_checkpoints(db, tpl.id, variant)
                      if cp.field.field_type != "group"]
            payload = ChecksheetHeaderCreate(
                locomotive_id=w["loco"].id, section_id=w["section"].id, template_id=tpl.id,
                work_type=variant, values=values, shed_visit_id=VISIT + MINOR.index(variant),
                schedule_family="MINOR", schedule_variant=variant,
                workflow_stage_type="SCHEDULE_INSPECTION")
            head = create_checksheet(db, payload, w["user"])
            change_checksheet_status(db, head["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED),
                                     w["user"])
            created.append((variant, code, head["id"], len(values)))

    assert len(created) == 60
    assert {c for _, c, _, _ in created} == set(CODES)
    assert all(v == (95 if var in IC_ONLY else 80) for var in MINOR
               for v in [sum(n for vv, _, _, n in created if vv == var)])
    assert db.query(ChecksheetHeader).count() == 60
    assert all(h.status == ChecksheetStatus.SUBMITTED.value for h in db.query(ChecksheetHeader).all())


# =============================================================== NON-INTERFERENCE ==

def test_25_the_3_phase_m1hr_configuration_is_untouched(w):
    db = w["db"]
    three_phase = (db.query(MinorInspectionEquipment)
                   .filter(MinorInspectionEquipment.technology == "3_PHASE")
                   .order_by(MinorInspectionEquipment.display_order).all())

    assert len(three_phase) == 16
    assert len(w["three_phase"]["templates"]) == 16 and len(w["three_phase"]["templates_by_performa"]) == 16
    items = resolve_applicability(loco_type="WAP-7", schedule_family="MINOR", schedule_variant="IB",
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=db)
    # 16 equipment, 18 rows: PT-1 and PT-2 each offer two make performas for their one slot.
    assert len(items) == 18
    assert len({i.minor_inspection_equipment_id for i in items}) == 16
    assert all(i.minor_inspection_equipment_code not in CODES for i in items)


def test_25_a_conventional_loco_never_sees_3_phase_content_and_the_reverse(w):
    conv = resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant="IA",
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])
    three = resolve_applicability(loco_type="WAP-7", schedule_family="MINOR", schedule_variant="IA",
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])

    assert {i.minor_inspection_equipment_code for i in conv} == set(CODES)
    assert not {i.minor_inspection_equipment_code for i in three} & set(CODES)
    assert not {i.template_id for i in conv} & {i.template_id for i in three}


def test_25_the_3_phase_ui_controls_are_not_disturbed_by_this_seed(w):
    """Migration 041 reconciled dropdowns on 3_PHASE rows; this seed adds none and changes none."""
    three_phase_fields = [f for tpl in w["three_phase"]["templates"].values() for f in tpl.fields]
    conventional_fields = [f for code in CODES for f in _tpl(w, code).fields]

    assert all(f.options is None for f in conventional_fields)
    assert not {f.id for f in conventional_fields} & {f.id for f in three_phase_fields}


def test_26_major_m1hr_is_untouched_and_never_rendered_as_minor(w):
    db, major = w["db"], w["major_tpl"]

    assert major.minor_inspection_equipment_id is None
    assert [f.field_label for f in major.fields] == ["Major HT panel row"]
    items = resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant="IA",
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=db)
    assert major.id not in {i.template_id for i in items}
    assert db.query(Equipment).filter(Equipment.id == w["major_eq"].id).one().is_active


def test_24_conventional_has_no_test_before_no_test_after_and_no_completeness(w):
    """The stage stays operationally unavailable: no TB/TA applicability, no stage-configuration row."""
    db = w["db"]
    for stage in ("TEST_BEFORE", "TEST_AFTER"):
        rows = (db.query(ChecksheetTemplateApplicability)
                .join(ChecksheetTemplate, ChecksheetTemplate.id == ChecksheetTemplateApplicability.template_id)
                .filter(ChecksheetTemplateApplicability.workflow_stage_type == stage,
                        ChecksheetTemplate.technology == "CONVENTIONAL").all())
        assert rows == [], stage

    assert db.query(MinorInspectionStageConfiguration).filter_by(technology="CONVENTIONAL").one_or_none() is None
    assert minor_inspection_service.inspection_stage_configuration_complete(db, "CONVENTIONAL") is False


def test_28_seeding_configuration_creates_no_visit_and_no_checksheet(w):
    """Configuration staging only (D6): the seed is content, never operational work."""
    db = w["db"]

    assert db.query(ChecksheetHeader).count() == 0
    assert "shed_visit" not in MIGRATION.read_text().lower().replace("checksheet_header", "")
    assert "INSERT INTO checksheet_header" not in MIGRATION.read_text()
