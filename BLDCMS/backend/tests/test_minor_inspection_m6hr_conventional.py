"""M6-HR CONVENTIONAL (WAP-4) Minor Inspection (migration 052), source
'M6-HR_Conventional_Minor_Checksheet_English.pdf' (2 pages, an English rendering of a filled register page).

User decisions of 2026-09-22:
  * D1  TM DDS prints no schedule: HELD from runtime - kept in source/audit, seeds nothing.
  * D4  Cab Work is one slot of 8 checkpoints; the 2 page-2 rows continue block 8 and inherit
        IA / IB / IC (inherited_from_previous_page_equipment_block). Crew Seat is ONE checkpoint.
  * D5  derived codes, code_is_printed=false.
  Runtime: 7 slots / 26 checkpoints; contribution IA 7, IA0 7, IB 1, IC 7, IC0 7.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.base import Base
from app.models.checksheet_header import ChecksheetHeader  # noqa: F401
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.minor_inspection import MinorInspectionEquipment
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.user_session import UserSession  # noqa: F401
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from tests.minor_inspection_fixtures import DATA, generator, seed_section

BACKEND = Path(__file__).resolve().parents[1]
SOURCE = DATA / "m6hr_conventional_v1.json"
AUDIT = DATA / "m6hr_conventional_v1.audit.json"
MIGRATION = BACKEND / "migrations" / "052_seed_m6hr_conventional_minor_inspection.sql"
PREFIX = "MINSP-M6HR-CONV"
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
IA_IC = ("IA", "IA0", "IC", "IC0")
RUNTIME = {"FUSE": 5, "SB_1_2": 3, "SB_CAB": 2, "HEAD_LIGHT_DC_DC_CONVERTER": 5, "CAB_CORRIDOR_LIGHT": 2,
           "PNEUMATIC_VALVE": 1, "CAB_WORK": 8}
NAMES = {"FUSE": "Fuse", "SB_1_2": "SB 1, 2", "SB_CAB": "SB Cab", "HEAD_LIGHT_DC_DC_CONVERTER": "Head Light (DC-DC Converter)",
         "CAB_CORRIDOR_LIGHT": "Cab Corridor Light", "TM_DDS": "TM DDS", "PNEUMATIC_VALVE": "Pneumatic Valve",
         "CAB_WORK": "Cab Work"}
FILLED = ("22324", "12-08-26", "Checked OK", "Ensured", "Tightness OK", "No damage", "Working OK", "Secured",
          "Not fused", "No crack", "Cleaned OK", "Good condition", "Signed", "Name of Staff", "Supervisor")


def _loaded():
    return generator.load(SOURCE)


def _rows(code):
    e = next(e for e in _loaded()["equipment"] if e["code"] == code)
    return [c for c in e["performas"][0]["checkpoints"] if not c["is_group"]]


def test_source_order_codes_names_and_printed_blocks():
    src = json.loads(SOURCE.read_text())
    assert [e["code"] for e in src["equipment"]] == ["FUSE", "SB_1_2", "SB_CAB", "HEAD_LIGHT_DC_DC_CONVERTER",
                                                    "CAB_CORRIDOR_LIGHT", "TM_DDS", "PNEUMATIC_VALVE", "CAB_WORK"]
    assert [e["printed_block_number"] for e in src["equipment"]] == [str(n) for n in range(1, 9)]
    assert all(e["code_is_printed"] is False and e["name"] == e["printed_title"] == NAMES[e["code"]] for e in src["equipment"])
    assert src["source"]["standard_column_printed"] is False
    assert src["source"]["source_nature"] == "english_rendering_of_filled_register_page"


def test_seven_runtime_slots_and_26_runtime_checkpoints():
    loaded = _loaded()
    assert {e["code"]: len(_rows(e["code"])) for e in loaded["equipment"]} == RUNTIME
    assert sum(RUNTIME.values()) == 26
    assert all(c["standard"] is None and "ui" not in c for code in RUNTIME for c in _rows(code))


def test_tm_dds_is_held_in_source_and_audit_and_seeds_nothing():
    held = json.loads(AUDIT.read_text())["held_equipment"]
    assert held == [{"source_code": "TM_DDS", "code_is_printed": False, "name": "TM DDS", "printed_block_number": "6",
                     "reason": held[0]["reason"],
                     "rows": [{"source_serial_no": None,
                               "activity": "Check cables and connections. (MS-496 Rev '0' dt. 01.12.2023)",
                               "printed_sch": None, "page": 1}]}]
    assert "not inferred" in held[0]["reason"]
    body = MIGRATION.read_text()
    assert "TM_DDS" not in body and "MS-496" not in body
    assert "7 minor_inspection_equipment rows, 7 checksheet_templates" in body


def test_row_schedules_exactly_as_printed():
    sched = {}
    for code in RUNTIME:
        for c in _rows(code):
            sched[c["sch"]] = sched.get(c["sch"], 0) + 1
    assert sched == {"IA / IC": 17, "IC": 1, "IA / IB / IC": 8}
    assert [c["sch"] for c in _rows("SB_1_2")] == ["IA / IC", "IA / IC", "IC"]
    assert [c["variants"] for c in _rows("SB_1_2")] == [IA_IC, IA_IC, ("IA0", "IC", "IC0")]


def test_cab_work_spans_the_page_break_and_crew_seat_is_one_checkpoint():
    rows = _rows("CAB_WORK")
    assert [c["page"] for c in rows] == [1] * 6 + [2, 2]
    assert [c["applicability_source"] for c in rows[6:]] == ["inherited_from_previous_page_equipment_block"] * 2
    assert all(c["variants"] == MINOR for c in rows)
    assert rows[6]["activity"].startswith("Crew Seat: Check all components") and rows[6]["activity"].count("–") == 2
    assert rows[7]["activity"].startswith("Ensure that water drainage from the cab is not blocked.")


def test_printed_references_are_kept_and_filled_record_data_is_not():
    text = " ".join(c["activity"] for code in RUNTIME for c in _rows(code))
    for printed in ("'trip switch'", "BL make", "(UEPT, UESA, UEUC, VEF)", "03 nos. hinges"):
        assert printed in text
    assert "EL/3.1.35/16 dt. 07/02/12 (Updated: 17-07-26)" in json.loads(SOURCE.read_text())["source"]["reference_printed"]
    seeded = MIGRATION.read_text()
    for filled in FILLED:
        assert f"'{filled}'" not in seeded and filled not in text, filled


def test_variant_contribution_is_7_7_1_7_7():
    contribution = {v: 0 for v in MINOR}
    for e in _loaded()["equipment"]:
        for v in generator.template_variants(e["performas"][0]):
            contribution[v] += 1
    assert contribution == {"IA": 7, "IA0": 7, "IB": 1, "IC": 7, "IC0": 7}


# ============================================================================= migration ==

def test_migration_regenerates_byte_identically(tmp_path):
    out = tmp_path / MIGRATION.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(SOURCE),
                    "--section-code", "M6-HR", "--template-prefix", PREFIX, "--verify-technology-scoped",
                    "--no-stage-configuration-row", "--variant-aware-applicability", "--require-frozen-open-visits",
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")], check=True, cwd=BACKEND)
    assert out.read_text() == MIGRATION.read_text()
    assert (tmp_path / "a.json").read_text() == AUDIT.read_text()


def test_migration_is_guarded_scoped_and_creates_no_stage_configuration_or_visits():
    body = MIGRATION.read_text()
    assert "open CONVENTIONAL MINOR visit(s) have no frozen work package" in body
    assert "v.status IN ('IN_SHED', 'READY') AND v.schedule_family = 'MINOR'" in body
    assert "l.technology IS NULL OR l.technology = 'CONVENTIONAL'" in body
    assert "minor inspection equipment already exists for M6-HR/CONVENTIONAL" in body
    assert "e.technology = 'CONVENTIONAL'" in body and "'3_PHASE'" not in body
    assert "INSERT INTO minor_inspection_stage_configuration" not in body
    for table in ("shed_visits", "shed_visit_checksheet_packages", "shed_visit_checksheet_requirements",
                  "checksheet_header", "checksheet_value"):
        assert f"INSERT INTO {table}" not in body and f"UPDATE {table}" not in body and f"DELETE FROM {table}" not in body
    assert "29 SCHEDULE_INSPECTION applicability rows" in body and "111 schedule rows" in body
    assert body.count("BEGIN;") == 1 and body.rstrip().endswith("COMMIT;")


def test_the_open_visit_guard_is_opt_in_so_historical_seeds_are_unchanged():
    for num in ("038", "046", "047", "048", "051"):
        body = next((BACKEND / "migrations").glob(f"{num}_*.sql")).read_text()
        assert "Visit-freezing guard" not in body, num


def test_051_still_regenerates_identically(tmp_path):
    migration = BACKEND / "migrations" / "051_seed_m4hr_conventional_minor_inspection.sql"
    out = tmp_path / migration.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                    str(DATA / "m4hr_conventional_v1.json"), "--section-code", "M4-HR", "--template-prefix",
                    "MINSP-M4HR-CONV", "--verify-technology-scoped", "--no-stage-configuration-row",
                    "--variant-aware-applicability", "--migration", str(out), "--audit", str(tmp_path / "a.json")],
                   check=True, cwd=BACKEND)
    assert out.read_text() == migration.read_text()


def test_a_held_block_without_a_reason_is_refused(tmp_path):
    data = json.loads(SOURCE.read_text())
    tm = next(e for e in data["equipment"] if e["code"] == "TM_DDS")
    tm.pop("held_reason")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data))
    with pytest.raises(SystemExit, match="held equipment block needs held_reason"):
        generator.load(bad)


# ============================================================================== database ==

@pytest.mark.parametrize("variant,expected", [("IA", 7), ("IA0", 7), ("IB", 1), ("IC", 7), ("IC0", 7)])
def test_seeded_slots_resolve_per_variant_with_no_tm_dds(variant, expected):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    section = Section(name="M6-HR")
    db.add(section)
    db.commit()
    seed_section(db, SOURCE, section.id, "M6-HR", PREFIX, technology="CONVENTIONAL", stage_configuration_row=False,
                 variant_aware_applicability=True)
    rows = resolve_applicable_templates(db, "CONVENTIONAL", "MINOR", variant, "SCHEDULE_INSPECTION")
    assert len(rows) == expected
    assert db.query(MinorInspectionEquipment).filter_by(source_code="TM_DDS").count() == 0
    if variant == "IB":
        assert rows[0].template.template_code == f"{PREFIX}-CAB_WORK"
    db.close()
