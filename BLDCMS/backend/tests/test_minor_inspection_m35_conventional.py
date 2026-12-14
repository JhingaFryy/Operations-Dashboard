"""M35-Aux / M35-CP / M35-TM CONVENTIONAL (WAP-4) Minor Inspection (migrations 046 / 047 / 048).

Three independent sources, each an English rendering of a FILLED register page (loco 22324, IC, 12.8.26):
only the black printed content is transcribed; every filled entry is excluded (user decision D9).

  * D1  'IA / IC' is literal: IA, IA0, IC, IC0 - never IB. Every Aux and TM row is 'IA / IC' or 'IC', so
        those slots must not exist on IB at all; the seeds use the opt-in variant-aware applicability so no
        variant ever receives an empty, uncompletable requirement.
  * D2  M35-CP prints NO schedule column: rows without a schedule in their own text take the approved rule
        'no printed schedule = all five variants' (recorded, never presented as printed). Row 1.11 prints
        '(IC)' and is IC-only. Row 1.12 stays one instruction, available on all five variants.
  * D3  Aux: AUXILIARY_MOTOR, MVMT_AUXILIARY, ARNO, MCPA; TM: ONE Traction Motor slot + TM_DDS.
  * D4  derived codes (printed identifiers are numbers), printed block numbers kept in provenance.
  * D5  ARNO is required ('ARNO N/A' is a filled entry, not source).
  * D6  CP 1.12: a non-editable heading with the full printed text + readings CPA / CP-1 / CP-2 / CP-3.
  * D7/D8 no invented timing or measurement tables.  D10 no dropdowns.

CONVENTIONAL: 30 -> 37 / 37 / 31 / 37 / 37 (IA / IA0 / IB / IC / IC0); still no Test Before / Test After.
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
from app.domain.minor_inspection_schedule import materialize_runtime_variants
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionEquipment, MinorInspectionStageConfiguration
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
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
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
NOT_IB = ("IA", "IA0", "IC", "IC0")
# section -> (source stem, template prefix, migration number, variant-aware, codes)
SECTIONS = {
    "M35-Aux": ("m35aux_conventional", "MINSP-M35AUX-CONV", "046", True,
                ["AUXILIARY_MOTOR", "MVMT_AUXILIARY", "ARNO", "MCPA"]),
    "M35-CP": ("m35cp_conventional", "MINSP-M35CP-CONV", "047", False, ["COMPRESSOR"]),
    "M35-TM": ("m35tm_conventional", "MINSP-M35TM-CONV", "048", True, ["TRACTION_MOTOR", "TM_DDS"]),
}
THREE_PHASE = {"M35-Aux": ("m35aux_3phase", "MINSP-M35AUX-3PH"), "M35-CP": ("m35cp_3phase", "MINSP-M35CP-3PH"),
               "M35-TM": ("m35tm_3phase", "MINSP-M35TM-3PH")}
FILLED_VALUES = ("22324", "12.8.26", "12/8/26", "12-8-26", "ARNO N/A", "Full greasing", "Mukesh", "Sanjay",
                 "82 sec", "92 sec", "2 Ltr", "T/B", "Found Normal", "Normal Condition", "Tightened")


def _source(section):
    return json.loads((DATA / f"{SECTIONS[section][0]}_v1.json").read_text())


def _audit(section):
    return json.loads((DATA / f"{SECTIONS[section][0]}_v1.audit.json").read_text())


def _migration(section):
    return next((BACKEND / "migrations").glob(f"{SECTIONS[section][2]}_*.sql"))


def _loaded(section):
    return generator.load(DATA / f"{SECTIONS[section][0]}_v1.json")


def _results(section, code):
    e = next(e for e in _loaded(section)["equipment"] if e["code"] == code)
    return [c for c in e["performas"][0]["checkpoints"] if not c["is_group"]]


# ===================================================================== D1: 'IA / IC' literal ==

@pytest.mark.parametrize("label", ["IA / IC", "IA/IC"])
def test_ia_ic_maps_to_ia_ia0_ic_ic0_and_never_ib(label):
    assert materialize_runtime_variants(label) == NOT_IB
    assert materialize_runtime_variants("IC") == ("IA0", "IC", "IC0")


@pytest.mark.parametrize("section", ["M35-Aux", "M35-TM"])
def test_every_aux_and_tm_row_is_ia_ic_or_ic_so_nothing_applies_to_ib(section):
    for e in _loaded(section)["equipment"]:
        rows = [c for c in e["performas"][0]["checkpoints"] if not c["is_group"]]
        assert {c["sch"] for c in rows} <= {"IA / IC", "IC"}, e["code"]
        assert all("IB" not in c["variants"] for c in rows), e["code"]
        assert generator.template_variants(e["performas"][0]) == NOT_IB


@pytest.mark.parametrize("section", ["M35-Aux", "M35-TM"])
def test_the_migration_never_writes_an_ib_applicability_row(section):
    body = _migration(section).read_text()
    block = body[body.index("INSERT INTO _mi_template_variants VALUES"):]
    block = block[:block.index(";")]
    assert "'IB'" not in block
    assert "CROSS JOIN (VALUES ('IA'), ('IA0'), ('IB'), ('IC'), ('IC0'))" not in body
    assert "empty requirements: % applicability rows have no applicable result" in body


# ============================================================================ counts ==

@pytest.mark.parametrize("section,equipment,fields,groups,schedule_rows,applicability", [
    ("M35-Aux", 4, 17, 0, 64, 16),
    ("M35-CP", 1, 16, 1, 78, 5),
    ("M35-TM", 2, 22, 0, 83, 8),
])
def test_source_counts_per_section(section, equipment, fields, groups, schedule_rows, applicability):
    data = _loaded(section)
    rows = [c for e in data["equipment"] for c in e["performas"][0]["checkpoints"]]
    aware = SECTIONS[section][3]

    assert len(data["equipment"]) == equipment
    assert [e["code"] for e in data["equipment"]] == SECTIONS[section][4]
    assert (len(rows), sum(1 for c in rows if c["is_group"])) == (fields, groups)
    assert sum(len(c["variants"]) for c in rows) == schedule_rows
    n_appl = sum(len(generator.template_variants(e["performas"][0]) if aware else MINOR) for e in data["equipment"])
    assert n_appl == applicability


# =============================================================================== M35-Aux ==

def test_aux_slots_keep_printed_block_numbers_and_derived_codes():
    eq = _source("M35-Aux")["equipment"]
    assert [(e["code"], e["name"], e["printed_block_number"]) for e in eq] == [
        ("AUXILIARY_MOTOR", "Auxiliary Motor", "1"), ("MVMT_AUXILIARY", "MVMT Auxiliary", "2"),
        ("ARNO", "ARNO", "3"), ("MCPA", "MCPA", "4")]
    assert not any(e["code_is_printed"] for e in eq)
    assert [e["printed_block_number"] for e in _audit("M35-Aux")["equipment"]] == ["1", "2", "3", "4"]


def test_aux_sub_blocks_are_row_schedules_not_extra_slots():
    motor = _results("M35-Aux", "AUXILIARY_MOTOR")
    arno = _results("M35-Aux", "ARNO")
    assert [c["sch"] for c in motor] == ["IA / IC"] * 7 + ["IC"] * 3
    assert [c["sch"] for c in arno] == ["IA / IC", "IA / IC", "IC"]
    assert all(c.get("applicability_source") == "printed_on_block_heading" for c in motor + arno)


def test_arno_is_required_and_the_filled_na_is_only_recorded():
    arno = next(e for e in _loaded("M35-Aux")["equipment"] if e["code"] == "ARNO")
    assert arno["required"] is True
    flag = next(a for a in _source("M35-Aux")["ambiguities"] if a["id"] == "M35AUXC-ARNO-NA-FILLED")
    assert "not printed source content" in flag["text"]


# ================================================================================ M35-CP ==

def test_cp_no_schedule_rows_are_derived_and_never_presented_as_printed():
    rows = next(e for e in _source("M35-CP")["equipment"])["checkpoints"]
    derived = [c for c in rows if c.get("applicability_source") == "approved_no_schedule_column_rule"]

    assert [c["sr"] for c in derived if c["sr"]] == [f"1.{n}" for n in range(1, 11)]
    assert len(derived) == 14                                            # 10 rows + 4 readings
    assert all(c["sch"] is None and c["sch_derived"] == "IA/IB/IC" and c["derived_rule"] for c in derived)
    listed = _audit("M35-CP")["equipment"][0]["performas"][0]["derived_applicability"]
    assert len(listed) == 14 and all(d["printed_sch"] is None and d["derived_sch"] == "IA/IB/IC" for d in listed)
    body = _migration("M35-CP").read_text()
    assert "'1.1', NULL," in body                                         # source_schedule_label stays NULL


def test_cp_row_1_11_is_ic_only_because_ic_is_printed_in_its_text():
    row = next(c for c in _results("M35-CP", "COMPRESSOR") if c.get("sr") == "1.11")
    assert row["activity"] == "Overhaul the non-return valves of all compressors. (IC)"
    assert row["variants"] == ("IA0", "IC", "IC0")
    assert row["applicability_source"] == "printed_in_activity_text"


def test_cp_row_1_12_is_one_heading_with_exactly_four_unit_readings_on_all_variants():
    e = next(e for e in _loaded("M35-CP")["equipment"])
    cps = e["performas"][0]["checkpoints"]
    heading = next(c for c in cps if c["is_group"])
    readings = [c for c in cps if c["parent_order"] == heading["display_order"]]

    assert heading["sr"] == "1.12"
    assert "Change the oil of each compressor during every IC inspection." in heading["activity"]
    assert heading["activity"].endswith("(Servo Press 150). (ELRS/TC/0034 (Rev.4) dated 21-7-2008)")
    assert [c["activity"] for c in readings] == ["CPA", "CP-1", "CP-2", "CP-3"]
    assert all(c["variants"] == MINOR and c["reading_of_serial"] == "1.12" for c in readings)
    assert heading["variants"] == MINOR
    assert sum(1 for c in cps if c["is_group"]) == 1                      # no invented separate IC checkpoint


def test_cp_rows_1_6_and_1_9_stay_single_text_rows_with_their_printed_limits():
    rows = {c.get("sr"): c for c in _results("M35-CP", "COMPRESSOR")}
    assert "8.0 kg/cm² to 9.5 kg/cm² (120 sec)" in rows["1.6"]["activity"]
    assert "from 0.0 kg/cm² to 8.0 kg/cm²" in rows["1.9"]["activity"]
    assert not any(c.get("parent") for c in rows.values() if c.get("sr") in ("1.6", "1.9"))


# ================================================================================ M35-TM ==

def test_conventional_traction_motor_is_one_slot():
    eq = _source("M35-TM")["equipment"]
    assert [(e["code"], e["name"]) for e in eq] == [("TRACTION_MOTOR", "Traction Motor"), ("TM_DDS", "TM DDS")]
    assert not any("TM_1_2_3" in e["code"] or "TM_4_5_6" in e["code"] for e in eq)
    assert [c["sch"] for c in _results("M35-TM", "TRACTION_MOTOR")] == ["IA / IC"] * 13 + ["IC"] * 5


def test_tm_standards_are_printed_and_measurement_rows_stay_text():
    rows = _results("M35-TM", "TRACTION_MOTOR") + _results("M35-TM", "TM_DDS")
    assert all(c["standard"] for c in rows)
    measure = [c for c in rows if c["activity"].startswith("Measure")]
    assert [c["standard"] for c in measure] == ["Record", "Normal", "Normal"]
    assert not any(c.get("parent") for c in measure)
    assert _source("M35-TM")["source"]["standard_classification"]["row_counts"] == {
        "condition": 13, "ensured_or_performed": 9, "measurement_numeric": 0, "compound": 0}


# ======================================================================== all three sources ==

@pytest.mark.parametrize("section", list(SECTIONS))
def test_no_filled_record_value_is_seeded(section):
    body = _migration(section).read_text()
    for value in FILLED_VALUES:
        assert value not in body, (section, value)


@pytest.mark.parametrize("section", list(SECTIONS))
def test_source_nature_is_recorded(section):
    source = _source(section)["source"]
    assert source["source_nature"] == "english_rendering_of_filled_register_page"
    assert source["technology"] == "CONVENTIONAL"
    assert any("Only the black printed content is transcribed" in n for n in source["notes"])


@pytest.mark.parametrize("section", list(SECTIONS))
def test_no_select_controls_and_no_instance_fields(section):
    rows = [c for e in _source(section)["equipment"] for c in e["checkpoints"]]
    assert not any("ui" in c for c in rows)
    assert _audit(section)["totals"]["ui_select_controls"] == 0
    assert _audit(section)["totals"]["template_instance_metadata_fields"] == 0


@pytest.mark.parametrize("section", list(SECTIONS))
def test_each_migration_is_the_generator_output_for_its_own_section_only(section, tmp_path):
    stem, prefix, num, aware, _codes = SECTIONS[section]
    out = tmp_path / _migration(section).name
    flags = ["--verify-technology-scoped", "--no-stage-configuration-row"] + (["--variant-aware-applicability"] if aware else [])
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(DATA / f"{stem}_v1.json"),
                    "--section-code", section, "--template-prefix", prefix, *flags, "--migration", str(out),
                    "--audit", str(tmp_path / "a.json")], check=True, cwd=BACKEND)
    body = _migration(section).read_text()

    assert out.read_text() == body
    assert (tmp_path / "a.json").read_text() == (DATA / f"{stem}_v1.audit.json").read_text()
    assert not re.search(r"\bDELETE\s+FROM\b", body) and not re.search(r"\bTRUNCATE\b", body) and "setval" not in body
    assert len(re.findall(r"\bUPDATE\b", body)) == 1
    assert "INSERT INTO minor_inspection_stage_configuration" not in body
    assert "e.technology = 'CONVENTIONAL'" in body and "'3_PHASE'" not in body
    assert f"minor inspection equipment already exists for {section}/CONVENTIONAL" in body
    others = [s for s in SECTIONS if s != section]
    assert not any(SECTIONS[o][1] in body or f"s.code = '{o}'" in body for o in others)


def test_the_variant_aware_option_is_opt_in_and_historical_seeds_are_unchanged(tmp_path):
    for stem, code, prefix, num, extra in (
            ("m35aux_3phase", "M35-Aux", "MINSP-M35AUX-3PH", "033", []),
            ("m35cp_3phase", "M35-CP", "MINSP-M35CP-3PH", "034", []),
            ("m35tm_3phase", "M35-TM", "MINSP-M35TM-3PH", "035", []),
            ("m4hr_3phase", "M4-HR", "MINSP-M4HR-3PH", "038", []),
            ("m2hr_conventional", "M2-HR", "MINSP-M2HR-CONV", "045",
             ["--verify-technology-scoped", "--no-stage-configuration-row", "--all-variant-applicability"])):
        migration = next((BACKEND / "migrations").glob(f"{num}_*.sql"))
        out = tmp_path / migration.name
        subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(DATA / f"{stem}_v1.json"),
                        "--section-code", code, "--template-prefix", prefix, *extra, "--migration", str(out),
                        "--audit", str(tmp_path / f"{stem}.json")], check=True, cwd=BACKEND)
        assert out.read_text() == migration.read_text(), stem
        assert (tmp_path / f"{stem}.json").read_text() == (DATA / f"{stem}_v1.audit.json").read_text(), stem


# ============================================================================== database ==

@pytest.fixture()
def w():
    """CONVENTIONAL as production has it after 045 (M1-HR 042 + 044, M2-HR 045), the three live 3_PHASE M35
    sections, a Major M35 template - then 046, 047, 048 seeded exactly as generated."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    sections = {name: Section(name=name) for name in ("M1-HR", "M2-HR", "M35-Aux", "M35-CP", "M35-TM")}
    db.add_all(sections.values())
    db.commit()
    major_eq = Equipment(equipment_code="ARNO-MAJ", equipment_name="ARNO Converter", is_active=True)
    db.add(major_eq)
    db.flush()
    major = ChecksheetTemplate(template_code="18", version=1, equipment_id=major_eq.id, section_id=sections["M35-Aux"].id,
                               technology="CONVENTIONAL", template_name="Checksheet for ARNO Converter", is_active=True)
    db.add(major)
    db.flush()
    db.add(TemplateField(template_id=major.id, field_key="m1", field_label="Major ARNO row", field_type="text",
                         display_order=1, required=True, page_number=1, is_active=True))
    users = {name: User(employee_id=f"T{i}", name=name, mobile=f"90000051{i:02d}", email=f"t{i}@x.com",
                        password_hash="x", role="Technician", is_active=True, section_id=sections[name].id)
             for i, name in enumerate(("M35-Aux", "M35-CP", "M35-TM"))}
    admin = User(employee_id="ADMX", name="Admin", mobile="9000005199", email="ax@x.com", password_hash="x",
                 role="Admin", is_active=True)
    conv = Locomotive(loco_number="22324", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True)
    db.add_all([*users.values(), admin, conv, Locomotive(loco_number="30476", loco_model="WAP-7",
                                                         technology="3_PHASE", is_active=True)])
    db.commit()
    for name, (stem, prefix) in THREE_PHASE.items():
        seed_section(db, DATA / f"{stem}_v1.json", sections[name].id, name, prefix)
    seed_section(db, DATA / "m1hr_conventional_v1.json", sections["M1-HR"].id, "M1-HR", "MINSP-M1HR-CONV",
                 technology="CONVENTIONAL", stage_configuration_row=False)
    apply_revision(db, sections["M1-HR"].id, technologies=("CONVENTIONAL",))
    seed_section(db, DATA / "m2hr_conventional_v1.json", sections["M2-HR"].id, "M2-HR", "MINSP-M2HR-CONV",
                 technology="CONVENTIONAL", stage_configuration_row=False)

    def snapshot():
        return {t.id: (t.template_code, t.is_active, t.technology,
                       tuple(sorted((f.id, f.field_label, f.field_type, f.options) for f in t.fields)),
                       tuple(sorted((a.schedule_variant, a.is_active, a.is_required)
                                    for a in db.query(ChecksheetTemplateApplicability).filter_by(template_id=t.id))))
                for t in db.query(ChecksheetTemplate).all()}

    before = snapshot()
    conv_before = {v: _requirements(db, "WAP-4", v) for v in MINOR}
    three_before = {v: _requirements(db, "WAP-7", v) for v in MINOR}
    seeded = {}
    for name, (stem, prefix, _num, aware, _codes) in SECTIONS.items():
        seeded[name] = seed_section(db, DATA / f"{stem}_v1.json", sections[name].id, name, prefix,
                                    technology="CONVENTIONAL", stage_configuration_row=False,
                                    variant_aware_applicability=aware)
    yield {"db": db, "sections": sections, "users": users, "admin": admin, "conv": conv, "major": major,
           "seeded": seeded, "before": before, "snapshot": snapshot, "conv_before": conv_before,
           "three_before": three_before}
    db.close()


def _requirements(db, loco_type, variant):
    items = resolve_applicability(loco_type=loco_type, schedule_family="MINOR", schedule_variant=variant,
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=db)
    return {i.minor_inspection_equipment_id: i for i in items if i.minor_inspection_equipment_id}


def _conv_codes(w, variant, section):
    return sorted(i.minor_inspection_equipment_code for i in _requirements(w["db"], "WAP-4", variant).values()
                  if i.section_name == section)


@pytest.mark.parametrize("variant,total", [("IA", 37), ("IA0", 37), ("IB", 31), ("IC", 37), ("IC0", 37)])
def test_combined_conventional_package_totals(w, variant, total):
    assert len(w["conv_before"][variant]) == 30
    assert len(_requirements(w["db"], "WAP-4", variant)) == total
    for stage in ("TEST_BEFORE", "TEST_AFTER"):
        assert resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant=variant,
                                     workflow_stage_type=stage, db=w["db"]) == []
    assert w["db"].query(MinorInspectionStageConfiguration).filter_by(technology="CONVENTIONAL").one_or_none() is None


def test_ib_package_has_no_aux_or_tm_requirement_but_has_the_compressor(w):
    assert _conv_codes(w, "IB", "M35-Aux") == []
    assert _conv_codes(w, "IB", "M35-TM") == []
    assert _conv_codes(w, "IB", "M35-CP") == ["COMPRESSOR"]
    for v in NOT_IB:
        assert _conv_codes(w, v, "M35-Aux") == sorted(SECTIONS["M35-Aux"][4])
        assert _conv_codes(w, v, "M35-TM") == sorted(SECTIONS["M35-TM"][4])


def test_no_new_template_has_an_applicability_row_without_an_applicable_result(w):
    db = w["db"]
    for name, seeded in w["seeded"].items():
        for tpl in seeded["templates"].values():
            for row in db.query(ChecksheetTemplateApplicability).filter_by(template_id=tpl.id):
                n = minor_inspection_service.result_checkpoint_count(db, tpl.id, row.schedule_variant)
                assert n > 0, (name, tpl.template_code, row.schedule_variant)


def test_every_new_slot_creates_saves_and_submits_on_every_applicable_variant(w):
    db, visit, done = w["db"], 9100, 0
    for name, seeded in w["seeded"].items():
        for tpl in seeded["templates"].values():
            for row in db.query(ChecksheetTemplateApplicability).filter_by(template_id=tpl.id):
                visit += 1
                v = row.schedule_variant
                values = [ChecksheetFieldValue(field_id=cp.template_field_id, value="Done")
                          for cp in minor_inspection_service.applicable_checkpoints(db, tpl.id, v)
                          if cp.field.field_type != "group"]
                assert values, (tpl.template_code, v)
                created = create_checksheet(db, ChecksheetHeaderCreate(
                    locomotive_id=w["conv"].id, section_id=w["sections"][name].id, template_id=tpl.id, work_type=v,
                    values=values, shed_visit_id=visit, schedule_family="MINOR", schedule_variant=v,
                    workflow_stage_type="SCHEDULE_INSPECTION"), w["users"][name])
                change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED),
                                         w["users"][name])
                done += 1
    assert done == 16 + 5 + 8                                            # Aux 4x4, CP 1x5, TM 2x4


def test_no_field_leaks_between_the_new_templates(w):
    seen = {}
    for name, seeded in w["seeded"].items():
        for code, tpl in seeded["templates"].items():
            ids = {f.id for f in tpl.fields}
            assert all(f.template_id == tpl.id for f in tpl.fields)
            for other, other_ids in seen.items():
                assert not ids & other_ids, (code, other)
            seen[code] = ids


def test_no_3_phase_or_major_or_earlier_conventional_row_changes(w):
    after = w["snapshot"]()
    for tid, row in w["before"].items():
        assert after[tid] == row, tid
    for v in MINOR:
        assert set(_requirements(w["db"], "WAP-7", v)) == set(w["three_before"][v])
    major = w["db"].get(ChecksheetTemplate, w["major"].id)
    assert major.minor_inspection_equipment_id is None and [f.field_label for f in major.fields] == ["Major ARNO row"]


def test_three_phase_and_conventional_m35_slots_are_separate(w):
    db = w["db"]
    for name in SECTIONS:
        rows = db.query(MinorInspectionEquipment).filter_by(section_id=w["sections"][name].id).all()
        by_tech = {t: {e.id for e in rows if e.technology == t} for t in ("3_PHASE", "CONVENTIONAL")}
        assert by_tech["3_PHASE"] and by_tech["CONVENTIONAL"]
        assert not by_tech["3_PHASE"] & by_tech["CONVENTIONAL"]


def test_seeding_creates_no_visit_or_checksheet(w):
    assert w["db"].query(ChecksheetHeader).count() == 0


def test_every_new_template_is_source_generated_and_admin_editable(w):
    from tests.minor_inspection_fixtures import assert_source_generated_and_admin_managed
    templates = [t for seeded in w["seeded"].values() for t in seeded["templates"].values()]
    assert assert_source_generated_and_admin_managed(w["db"], templates) == 7


def test_known_pre_existing_finding_m2hr_i_has_no_ia_or_ib_result():
    """M2-HR CONVENTIONAL 'I - Air Flow Relays' (migration 045, applied) prints one IC-only row, but 045 used the
    historical all-five-variant applicability, so IA and IB carried a requirement with nothing to fill. 045 stays
    as applied; migration 049 reconciles it (see test_m2hr_conventional_049.py)."""
    e = next(e for e in generator.load(DATA / "m2hr_conventional_v1.json")["equipment"] if e["code"] == "I")
    assert generator.template_variants(e["performas"][0]) == ("IA0", "IC", "IC0")
    assert "CROSS JOIN (VALUES ('IA'), ('IA0'), ('IB'), ('IC'), ('IC0'))" in \
        next((BACKEND / "migrations").glob("045_*.sql")).read_text()
