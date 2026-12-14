"""M4-HR 3_PHASE Minor Schedule Inspection (migration 038).

Source: "M4 HR Inspection Checksheet in English.pdf" (14 pages, printed title "WAG-9 & WAP-7"),
transcribed in scripts/data/minor_inspection/m4hr_3phase_v1.json. User decisions (2026-09-19):

  * 17 equipment slots, one per printed block heading, derived codes (nothing is printed as a code).
  * BOGIE CLEARANCE (page 14) is NOT an 18th slot: its 48 readings are the reading group of WHEEL
    PROFILE MEASUREMENT's printed checkpoint 1.4 and inherit 1.4's printed IA/IB/IC.
  * "DAMPERS AND SPHERI BLOCK" (p1) and "DAMPER AND SPHERIBLOCKS" (p8) stay two independent slots.
  * PLATE THICKNESS belongs to CBC, not SCREW COUPLING.
  * APPROVED BUSINESS RULE: a BLANK printed Schedule cell means the row is required for ALL five
    Minor schedules. Those rows keep sch=null (the source printed nothing and is never rewritten)
    and carry sch_derived + applicability_source="approved_blank_cell_rule"; the database stores
    source_schedule_label NULL for them, so a derived applicability can never be read back as one
    the performa printed. Covered: CBC rows 2-11, the CBC PLATE THICKNESS table and SCREW COUPLING
    row 5.
  * The rule does NOT override explicit source applicability, so two blocks stay held (preserved in
    the JSON and audit, seeding nothing): CBC row 12's WAP7-only H-type block, and the three AXLE
    BOX (UST) rows printed "WAG9 IC / WAP7- 6 Month" - "6 Month" is never mapped onto a variant.
  * The performa prints no Standard column, so no Standard is seeded anywhere.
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
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.checksheet_template import ChecksheetTemplate  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionCheckpoint, MinorInspectionEquipment
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.services import minor_inspection_service
from app.services.checksheet_template_service import get_template_detail
from tests.minor_inspection_fixtures import DATA, generator, seed_section

BACKEND = Path(__file__).resolve().parents[1]
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
IC_ONLY = ("IA0", "IC", "IC0")
SOURCE = DATA / "m4hr_3phase_v1.json"
AUDIT = DATA / "m4hr_3phase_v1.audit.json"
MIGRATION = BACKEND / "migrations" / "038_seed_m4hr_3phase_minor_inspection.sql"
PREFIX = "MINSP-M4HR-3PH"

SLOTS = ["HELICAL_SPRING", "DAMPERS_AND_SPHERI_BLOCK", "TM_BOGIE", "BUFFERS", "BOGIE_FRAME", "CBC",
         "SCREW_COUPLING", "DRAFT_GEAR", "RAIL_GUARD_AND_CATTLE_GUARD", "BREAK_RIGGING", "HAND_BREAK",
         "DAMPER_AND_SPHERIBLOCKS", "SANDER", "TRACTION_BAR", "GEAR_CASE_OILING", "AXLE_BOX_UST",
         "WHEEL_PROFILE_MEASUREMENT"]
# Runtime results per slot: (IA/IB, IC-effective)
RESULTS = {"HELICAL_SPRING": (1, 1), "DAMPERS_AND_SPHERI_BLOCK": (2, 3), "TM_BOGIE": (3, 5),
           "BUFFERS": (9, 9), "BOGIE_FRAME": (7, 7), "CBC": (17, 17), "SCREW_COUPLING": (10, 10),
           "DRAFT_GEAR": (3, 3), "RAIL_GUARD_AND_CATTLE_GUARD": (9, 9), "BREAK_RIGGING": (16, 16),
           "HAND_BREAK": (3, 3), "DAMPER_AND_SPHERIBLOCKS": (3, 3), "SANDER": (4, 4),
           "TRACTION_BAR": (5, 5), "GEAR_CASE_OILING": (17, 17), "AXLE_BOX_UST": (11, 17),
           "WHEEL_PROFILE_MEASUREMENT": (109, 109)}


def _source():
    return json.loads(SOURCE.read_text())


def _held_rows():
    audit = json.loads(AUDIT.read_text())
    return [(e["source_code"], h) for e in audit["equipment"] for h in e["performas"][0]["held_from_runtime"]]


# ============================================================== source / provenance ==

def test_seventeen_slots_in_printed_order_with_derived_codes():
    data = _source()
    assert [e["code"] for e in data["equipment"]] == SLOTS
    assert all(e["code_is_printed"] is False for e in data["equipment"])
    assert data["source"]["technology"] == "3_PHASE"
    assert data["source"]["standard_column_printed"] is False


def test_bogie_clearance_is_not_an_eighteenth_requirement():
    data = _source()
    assert "BOGIE_CLEARANCE" not in [e["code"] for e in data["equipment"]]
    wheel = next(e for e in data["equipment"] if e["code"] == "WHEEL_PROFILE_MEASUREMENT")
    group = next(c for c in wheel["checkpoints"] if c.get("key") == "BOGIE_CLEARANCE")
    children = [c for c in wheel["checkpoints"] if c.get("parent") == "BOGIE_CLEARANCE"]

    assert group["sr"] == "1.4" and group["sch"] == "IA/IB/IC"
    assert len(children) == 48
    assert all(c["reading_of_serial"] == "1.4" for c in children)
    assert all(c["applicability_source"] == "inherited_from_parent_row" for c in children)
    assert len([c for c in children if c["activity"].startswith("Bogie-1")]) == 24
    assert len([c for c in children if c["activity"].startswith("Bogie-2")]) == 24
    for limit in ("Primary Clearance Vertical (27 to 45)", "Primary Clearance Lateral (15 to 22)",
                  "Secondary Clearance Vertical (32 to 60)", "Secondary Clearance Lateral (45 to 55)"):
        assert len([c for c in children if c["activity"].endswith(limit)]) == 12


def test_the_two_damper_blocks_stay_distinct():
    data = _source()
    first = next(e for e in data["equipment"] if e["code"] == "DAMPERS_AND_SPHERI_BLOCK")
    second = next(e for e in data["equipment"] if e["code"] == "DAMPER_AND_SPHERIBLOCKS")

    assert (first["name"], first["page"]) == ("DAMPERS AND SPHERI BLOCK", 1)
    assert (second["name"], second["page"]) == ("DAMPER AND SPHERIBLOCKS", 8)
    # The difference that merging them would destroy.
    assert first["checkpoints"][1]["sch"] == "IC"
    assert second["checkpoints"][1]["sch"] == "IA/IB/IC"
    assert "270 degrees" in second["checkpoints"][2]["activity"]
    assert "270 degrees" not in first["checkpoints"][2]["activity"]


def test_cbc_rows_1_to_11_are_runtime_active():
    cbc = next(e for e in _source()["equipment"] if e["code"] == "CBC")
    numbered = [c for c in cbc["checkpoints"]
                if c.get("sr") and not c.get("parent") and c.get("key") != "CBC_HTYPE"]

    assert [c["sr"] for c in numbered] == [str(n) for n in range(1, 12)]
    assert all(not c.get("held_from_runtime") for c in numbered)
    assert numbered[0]["sch"] == "IA/IB/IC"                       # printed
    assert all(c["sch"] is None and c["sch_derived"] == "IA/IB/IC" for c in numbered[1:])


@pytest.mark.parametrize("sr", [str(n) for n in range(2, 12)])
def test_a_blank_cell_row_is_seeded_by_the_approved_rule_without_rewriting_the_source(sr):
    cbc = next(e for e in _source()["equipment"] if e["code"] == "CBC")
    row = next(c for c in cbc["checkpoints"] if c.get("sr") == sr and not c.get("parent"))

    assert not row.get("held_from_runtime")
    assert row["sch"] is None                                     # the document printed nothing
    assert row["sch_derived"] == "IA/IB/IC"                       # and the rule supplied this
    assert row["applicability_source"] == "approved_blank_cell_rule"
    assert "Blank Schedule cell = all Minor schedules" in row["derived_rule"]


def test_the_wap7_h_type_block_is_preserved_whole_but_held():
    cbc = next(e for e in _source()["equipment"] if e["code"] == "CBC")
    group = next(c for c in cbc["checkpoints"] if c.get("key") == "CBC_HTYPE")
    children = [c for c in cbc["checkpoints"] if c.get("parent") == "CBC_HTYPE"]

    assert group["sr"] == "12" and group["held_from_runtime"] is True
    assert "(WAP7)" in group["activity"]
    assert len(children) == 11 and [c["sr"] for c in children] == [str(n) for n in range(1, 12)]
    assert all(c["held_from_runtime"] for c in children)
    assert all("WAP7-only content" in c["held_reason"] for c in [group, *children])
    # The six printed gauges live inside printed item 7 and are not lost.
    seven = next(c for c in children if c["sr"] == "7")
    for gauge in ("CONTOUR MAINTENANCE GAUGE", "CONTOUR CONDEMNING LIMIT GAUGE",
                  "ALIGNING WING LIMIT GAUGE", "VERTICAL HEIGHT ALIGNING WING POCKET",
                  "VERTICAL HEIGHT CONDEMNING LIMIT", "KNUCKLE NOSE WEAR AND STRETCH LIMIT GAUGE"):
        assert gauge in seven["activity"]


def test_cbc_plate_thickness_is_runtime_active_under_cbc():
    data = _source()
    cbc = next(e for e in data["equipment"] if e["code"] == "CBC")
    screw = next(e for e in data["equipment"] if e["code"] == "SCREW_COUPLING")
    group = next(c for c in cbc["checkpoints"] if c.get("key") == "CBC_PLATE")
    children = [c for c in cbc["checkpoints"] if c.get("parent") == "CBC_PLATE"]

    assert "PLATE THICKNESS" not in json.dumps(screw)          # never the Screw Coupling's
    assert group["sch"] is None and group["applicability_source"] == "approved_blank_cell_rule"
    assert not group.get("held_from_runtime")
    assert len(children) == 6
    assert all(not c.get("held_from_runtime") for c in children)
    assert all(c["sch"] is None and c["sch_derived"] == "IA/IB/IC" for c in children)
    assert sorted({c["activity"].rsplit(" - ", 1)[1] for c in children}) == ["CAB 1", "CAB 2"]
    for part in ("SHANK WEAR PLATE (New 6mm, Condemn- 1mm)", "STRIKER WEAR PLATE (New 8mm, Condemn- 2mm)",
                 "LOCKING PIN DIAMETER (New 16mm)"):
        assert len([c for c in children if c["activity"].startswith(part)]) == 2


def test_screw_coupling_row_5_is_runtime_active_with_six_children():
    screw = next(e for e in _source()["equipment"] if e["code"] == "SCREW_COUPLING")
    group = next(c for c in screw["checkpoints"] if c.get("key") == "SC_DSHACKLE")
    children = [c for c in screw["checkpoints"] if c.get("parent") == "SC_DSHACKLE"]

    assert group["sr"] == "5." and group["sch"] is None and not group.get("held_from_runtime")
    assert group["applicability_source"] == "approved_blank_cell_rule"
    assert "(Condemn-39.5)mm" in group["activity"]
    assert [c["activity"] for c in children] == [
        "CAB-1 - D Shackle", "CAB-1 - Coupling Number", "CAB-2 - D Shackle",
        "CAB-2 - Coupling Number", "Spare Coupling - D Shackle", "Spare Coupling - Coupling Number"]
    assert all(not c.get("held_from_runtime") for c in children)
    assert all(c["sch_derived"] == "IA/IB/IC" for c in children)


def test_the_blank_cell_rule_does_not_reach_the_model_specific_rows():
    """Explicit printed applicability always wins over the blank-cell rule."""
    axle = next(e for e in _source()["equipment"] if e["code"] == "AXLE_BOX_UST")
    cbc = next(e for e in _source()["equipment"] if e["code"] == "CBC")
    htype = [c for c in cbc["checkpoints"] if c.get("key") == "CBC_HTYPE" or c.get("parent") == "CBC_HTYPE"]

    assert all("sch_derived" not in c for c in axle["checkpoints"] if c.get("held_from_runtime"))
    assert all("sch_derived" not in c for c in htype)
    assert all(c.get("held_from_runtime") for c in htype)


def test_the_three_axle_box_model_frequency_rows_are_held_with_both_values():
    axle = next(e for e in _source()["equipment"] if e["code"] == "AXLE_BOX_UST")
    held = [c for c in axle["checkpoints"] if c.get("held_from_runtime")]

    assert [c["sr"] for c in held] == [None, "5", "6"]
    assert all(c["sch"] == "WAG9 IC / WAP7- 6 Month" for c in held)      # printed, never approximated
    assert all("6 Month" in c["held_reason"] for c in held)
    assert "grease metal content" in held[0]["activity"]
    assert "ultrasonic flaw detector" in held[1]["activity"]
    assert "Axle box greasing" in held[2]["activity"]


def test_every_seeded_row_states_where_its_applicability_came_from():
    """Either the document printed it, or the approved rule supplied it - never both, never neither."""
    for e in _source()["equipment"]:
        for c in e["checkpoints"]:
            if c.get("held_from_runtime"):
                continue
            if c["sch"] is None and c.get("kind") != "group":
                assert c["sch_derived"] == "IA/IB/IC", (e["code"], c.get("sr"))
                assert c["applicability_source"] == "approved_blank_cell_rule"
                assert c["derived_rule"]
            elif c["sch"] is not None:
                assert c["sch"] in ("IA/IB/IC", "IC"), (e["code"], c.get("sr"), c["sch"])
                assert "sch_derived" not in c, (e["code"], c.get("sr"))


def test_no_ordinary_blank_schedule_row_is_held():
    """Only explicit model/frequency applicability keeps a row out of runtime - never a blank cell."""
    for code, h in _held_rows():
        assert ("WAP7-only content" in h["reason"]) or ("6 Month" in h["reason"]), (code, h["reason"])
        assert "Blank" not in h["reason"] or "6 Month" in h["reason"]


def test_a_rule_derived_row_is_stored_with_a_null_printed_schedule():
    """The database must keep saying the document printed nothing for these rows."""
    sql = MIGRATION.read_text()
    row = next(l for l in sql.splitlines() if "Check the knuckles, Knuckle pin hole" in l)

    assert "'2', NULL," in row                                     # source_serial_no, printed label
    assert "ARRAY['IA', 'IA0', 'IB', 'IC', 'IC0']" in row
    plate = next(l for l in sql.splitlines() if "SHANK WEAR PLATE" in l and "CAB 1" in l)
    assert "NULL, NULL," in plate and "ARRAY['IA', 'IA0', 'IB', 'IC', 'IC0']" in plate


def test_six_month_is_never_mapped_onto_a_minor_variant():
    sql = MIGRATION.read_text()
    assert "6 Month" not in sql
    assert "ultrasonic flaw detector" not in sql
    assert "grease metal content" not in sql
    for _code, h in _held_rows():
        assert h["printed_sch"] in (None, "WAG9 IC / WAP7- 6 Month")


def test_held_rows_are_recorded_in_the_audit_with_their_reason():
    held = _held_rows()
    assert len(held) == 15                       # 12 H-type rows + 3 axle box rows, nothing else
    assert {code for code, _ in held} == {"CBC", "AXLE_BOX_UST"}
    assert all(h["reason"].strip() for _code, h in held)
    audit = json.loads(AUDIT.read_text())
    assert audit["totals"]["held_checkpoints"] == 3
    assert audit["totals"]["held_reading_fields"] == 11
    assert audit["totals"]["held_groups"] == 1


def test_the_audit_lists_every_rule_derived_row_separately_from_printed_ones():
    audit = json.loads(AUDIT.read_text())
    derived = {e["source_code"]: e["performas"][0]["derived_applicability"] for e in audit["equipment"]}

    assert audit["totals"]["derived_blank_cell_rows"] == 24
    assert len(derived["CBC"]) == 17             # rows 2-11 + the plate thickness heading and its 6
    assert len(derived["SCREW_COUPLING"]) == 7   # row 5 heading and its 6 readings
    assert sum(len(v) for v in derived.values()) == 24
    for rows in derived.values():
        for r in rows:
            assert r["printed_sch"] is None                      # nothing was printed
            assert r["derived_sch"] == "IA/IB/IC"
            assert set(r["variants"]) == set(MINOR)
            assert "Blank Schedule cell = all Minor schedules" in r["rule"]
    # A printed schedule is never reported as rule-derived.
    assert derived["AXLE_BOX_UST"] == [] and derived["BUFFERS"] == []


def test_derived_applicability_is_never_recorded_as_printed_on_the_row():
    audit = json.loads(AUDIT.read_text())
    inherited = {e["source_code"]: e["performas"][0]["inherited_applicability_rows"] for e in audit["equipment"]}

    assert len(inherited["RAIL_GUARD_AND_CATTLE_GUARD"]) == 4
    assert len(inherited["AXLE_BOX_UST"]) == 10
    assert len(inherited["WHEEL_PROFILE_MEASUREMENT"]) == 108        # 60 wheel + 48 bogie clearance
    assert inherited["CBC"] == [] and inherited["SCREW_COUPLING"] == []   # those are rule-derived
    assert sum(len(v) for v in inherited.values()) == 122
    for rows in inherited.values():
        assert all(set(r["variants"]) == set(MINOR) for r in rows)
    # A caption that prints its own Sch. is reported as such, not as inherited.
    buffers = next(e for e in audit["equipment"] if e["source_code"] == "BUFFERS")
    assert "printed_on_caption" in buffers["performas"][0]["applicability_provenance"]
    assert buffers["performas"][0]["inherited_applicability_rows"] == []


def test_printed_serial_gaps_are_preserved():
    data = {e["code"]: e for e in _source()["equipment"]}
    serial = lambda code: [c["sr"] for c in data[code]["checkpoints"] if not c.get("parent") and c.get("sr")]

    assert serial("SANDER") == ["1", "2", "4", "5"]
    assert serial("TRACTION_BAR") == ["1", "2", "5", "6", "7"]
    assert serial("WHEEL_PROFILE_MEASUREMENT") == ["1.1", "1.2", "1.4"]
    axle = [c.get("sr") for c in data["AXLE_BOX_UST"]["checkpoints"] if not c.get("parent")]
    assert axle == ["1", "2", "3", "4", None, "5", "6", "7", "8", "9", "10", "11"]


def test_no_standard_is_invented_anywhere():
    for e in _source()["equipment"]:
        assert all(c.get("standard") is None for c in e["checkpoints"])
    sql = MIGRATION.read_text()
    assert "standard_value" not in sql.split("INSERT INTO template_fields")[1].split(";")[0] or "NULL" in sql


def test_buffer_height_stays_a_plain_checkpoint_and_buffer_length_keeps_four_readings():
    buffers = next(e for e in _source()["equipment"] if e["code"] == "BUFFERS")
    height = next(c for c in buffers["checkpoints"] if c.get("sr") == "5")
    group = next(c for c in buffers["checkpoints"] if c.get("key") == "BUF_LEN")
    children = [c for c in buffers["checkpoints"] if c.get("parent") == "BUF_LEN"]

    assert height["sch"] == "IA/IB/IC" and "parent" not in height and height.get("kind") is None
    assert "buffer height" in height["activity"] and "1100 +05/-70" in height["activity"]
    assert group["sch"] == "IA/IB/IC" and group["applicability_source"] == "printed_on_caption"
    assert [c["activity"] for c in children] == ["CAB -1 - LP Side", "CAB -1 - ALP Side",
                                                 "CAB-2 - LP Side", "CAB-2 - ALP Side"]


def test_migration_is_exactly_the_generator_output_and_only_inserts(tmp_path):
    out = tmp_path / MIGRATION.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(SOURCE),
                    "--section-code", "M4-HR", "--template-prefix", PREFIX,
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")], check=True, cwd=BACKEND)

    assert out.read_text() == MIGRATION.read_text()
    assert (tmp_path / "a.json").read_text() == AUDIT.read_text()
    body = MIGRATION.read_text()
    assert not re.search(r"\bDELETE\s+FROM\b", body) and not re.search(r"\bTRUNCATE\b", body)
    # The only DROP is the generator's own "CREATE TEMP TABLE ... ON COMMIT DROP" baseline.
    assert re.findall(r"\bDROP\b(?! TABLE| COLUMN| CONSTRAINT| INDEX)", body) == re.findall(r"\bDROP\b", body)
    assert all("ON COMMIT DROP" in line for line in body.splitlines() if "DROP" in line)
    assert "setval" not in body
    # The one UPDATE is the generator's own parent_field_id re-point, never a content rewrite.
    assert len(re.findall(r"\bUPDATE\b", body)) == 1


def test_existing_sections_still_regenerate_identically(tmp_path):
    for name, code, prefix in (("m1hr", "M1-HR", "MINSP-M1HR-3PH"), ("m35cp", "M35-CP", "MINSP-M35CP-3PH"),
                               ("m35tm", "M35-TM", "MINSP-M35TM-3PH")):
        src = DATA / f"{name}_3phase_v1.json"
        migration = next(p for p in (BACKEND / "migrations").glob(f"*_seed_{name}_3phase_minor_inspection.sql"))
        out = tmp_path / migration.name
        subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(src),
                        "--section-code", code, "--template-prefix", prefix, "--migration", str(out),
                        "--audit", str(tmp_path / f"{name}.json")], check=True, cwd=BACKEND)
        assert out.read_text() == migration.read_text(), name


# ===================================================================== DATABASE ==

@pytest.fixture()
def w():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    section = Section(name="M4-HR")
    db.add(section)
    db.commit()
    # Live Major M4-HR content in the same section: it must stay untouched and unrendered.
    major_eq = Equipment(equipment_code="BF-1", equipment_name="Bogie Frame-1", is_active=True)
    db.add(major_eq)
    db.flush()
    db.add(SectionEquipmentMap(section_id=section.id, equipment_id=major_eq.id, technology="3-Phase",
                               is_active=True))
    major_tpl = ChecksheetTemplate(template_code="M4-MAJOR-BF1", version=1, equipment_id=major_eq.id,
                                   section_id=section.id, technology="3_PHASE",
                                   template_name="Checksheet for Bogie Frame-1 Overhauling", is_active=True)
    db.add(major_tpl)
    db.flush()
    db.add(TemplateField(template_id=major_tpl.id, field_key="major_1", field_label="Major bogie frame row",
                         field_type="text", display_order=1, required=True, page_number=1, is_active=True))
    db.add_all([
        User(employee_id="T400", name="M4 Tech", mobile="9000004001", email="t400@x.com", password_hash="x",
             role="Technician", is_active=True, section_id=section.id),
        Locomotive(loco_number="41771", loco_model="WAG9HC", technology="3_PHASE", is_active=True),
    ])
    db.commit()
    seeded = seed_section(db, SOURCE, section.id, "M4-HR", PREFIX)
    yield {"db": db, "section": section, "seeded": seeded, "major_tpl": major_tpl, "major_eq": major_eq}
    db.close()


def _tpl(w, code):
    return w["seeded"]["templates"][code]


def test_seventeen_equipment_rows_in_printed_order(w):
    rows = (w["db"].query(MinorInspectionEquipment)
            .order_by(MinorInspectionEquipment.display_order).all())

    assert [r.source_code for r in rows] == SLOTS
    assert [r.display_label for r in rows] == [
        "HELICAL SPRING", "DAMPERS AND SPHERI BLOCK", "TM (BOGIE)", "BUFFERS", "BOGIE FRAME", "CBC",
        "SCREW COUPLING", "DRAFT GEAR", "RAIL GUARD AND CATTLE GUARD", "BREAK RIGGING", "HAND BREAK",
        "DAMPER AND SPHERIBLOCKS", "SANDER", "TRACTION BAR", "GEAR CASE (OILING)", "AXLE BOX (UST)",
        "WHEEL PROFILE MEASUREMENT"]
    assert all(r.technology == "3_PHASE" and r.is_active for r in rows)


@pytest.mark.parametrize("variant", MINOR)
def test_a_minor_visit_of_any_variant_gains_exactly_seventeen_m4hr_requirements(w, variant):
    items = resolve_applicability(loco_type="WAG9HC", schedule_family="MINOR", schedule_variant=variant,
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])

    assert len(items) == 17
    assert [i.minor_inspection_equipment_code for i in items] == SLOTS
    assert all(i.section_name == "M4-HR" and i.is_required for i in items)


def test_the_loco_master_spelling_resolves_the_same_seventeen(w):
    for spelling in ("WAG9H", "WAG9HC", "WAP7", "WAP-7"):
        items = resolve_applicability(loco_type=spelling, schedule_family="MINOR", schedule_variant="IA",
                                      workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])
        assert [i.minor_inspection_equipment_code for i in items] == SLOTS, spelling


@pytest.mark.parametrize("variant", MINOR)
def test_result_counts_per_slot_per_variant(w, variant):
    db = w["db"]
    ic = variant in IC_ONLY
    for code, (ia_count, ic_count) in RESULTS.items():
        expected = ic_count if ic else ia_count
        assert minor_inspection_service.result_checkpoint_count(db, _tpl(w, code).id, variant) == expected, code
    total = sum((c if ic else a) for a, c in RESULTS.values())
    assert total == (238 if ic else 229)


def test_every_template_renders_only_its_own_fields(w):
    for code in SLOTS:
        tpl = _tpl(w, code)
        detail = get_template_detail(w["db"], tpl.id, None, section_id=tpl.section_id, schedule_variant="IC")
        assert {f["template_id"] for f in detail["fields"]} == {tpl.id}, code
        assert "Major bogie frame row" not in [f["field_label"] for f in detail["fields"]], code


def test_group_headings_are_not_editable_and_own_their_readings(w):
    db = w["db"]
    expected = {"BUFFERS": 1, "CBC": 1, "SCREW_COUPLING": 1, "RAIL_GUARD_AND_CATTLE_GUARD": 1,
                "BREAK_RIGGING": 1, "GEAR_CASE_OILING": 1, "AXLE_BOX_UST": 2,
                "WHEEL_PROFILE_MEASUREMENT": 2}
    for code in SLOTS:
        fields = db.query(TemplateField).filter_by(template_id=_tpl(w, code).id).all()
        groups = [f for f in fields if f.field_type == "group"]
        assert len(groups) == expected.get(code, 0), code
        assert all(g.required is False and g.standard_value is None for g in groups)
        assert all(f.required for f in fields if f.field_type != "group"), code
        assert {f.parent_field_id for f in fields if f.parent_field_id} <= {g.id for g in groups}, code


def test_the_reading_tables_are_seeded_whole(w):
    db = w["db"]
    labels = lambda code: [f.field_label for f in
                           db.query(TemplateField).filter_by(template_id=_tpl(w, code).id).all()]

    assert len([l for l in labels("BREAK_RIGGING") if l.startswith("B/cyl-")]) == 8
    assert len([l for l in labels("GEAR_CASE_OILING") if l.startswith("TM No.")]) == 12
    assert len([l for l in labels("AXLE_BOX_UST") if l.startswith("Axle Box No.")]) == 10
    wheel = labels("WHEEL_PROFILE_MEASUREMENT")
    assert len([l for l in wheel if l.startswith("Wheel No.")]) == 60
    assert len([l for l in wheel if l.startswith("Bogie-")]) == 48
    assert len([l for l in labels("CBC") if "WEAR PLATE" in l or "LOCKING PIN" in l]) == 6
    assert len([l for l in labels("SCREW_COUPLING") if l.endswith(("D Shackle", "Coupling Number"))]) == 6
    side = lambda code: [l for l in labels(code) if l.endswith(("LP Side", "ALP Side"))]
    assert side("RAIL_GUARD_AND_CATTLE_GUARD") == ["CAB-1 - LP Side", "CAB-1 - ALP Side",
                                                   "CAB-2 - LP Side", "CAB-2 - ALP Side"]
    assert side("BUFFERS") == ["CAB -1 - LP Side", "CAB -1 - ALP Side",
                               "CAB-2 - LP Side", "CAB-2 - ALP Side"]


def test_held_content_is_absent_from_the_database(w):
    db = w["db"]
    all_labels = " | ".join(f.field_label for f in db.query(TemplateField).all())

    for absent in ("H type CBC", "CONTOUR MAINTENANCE GAUGE", "ultrasonic flaw detector",
                   "grease metal content", "Axle box greasing"):
        assert absent not in all_labels, absent
    for present in ("SHANK WEAR PLATE", "LOCKING PIN DIAMETER", "Coupling Number", "Condemn-39.5"):
        assert present in all_labels, present
    assert db.query(TemplateField).filter_by(template_id=_tpl(w, "CBC").id).count() == 18   # 17 + heading
    assert db.query(TemplateField).filter_by(template_id=_tpl(w, "SCREW_COUPLING").id).count() == 11
    assert not db.query(MinorInspectionCheckpoint).filter(
        MinorInspectionCheckpoint.source_schedule_label.like("%6 Month%")).count()


def test_major_m4hr_content_is_untouched(w):
    db = w["db"]
    major = db.query(TemplateField).filter_by(template_id=w["major_tpl"].id).all()

    assert [f.field_label for f in major] == ["Major bogie frame row"]
    assert w["major_tpl"].equipment_id == w["major_eq"].id
    assert db.query(ChecksheetTemplate).filter(
        ChecksheetTemplate.minor_inspection_equipment_id.is_(None)).count() == 1
    assert db.query(SectionEquipmentMap).count() == 1
