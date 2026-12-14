"""M35-CP Major: Auxiliary Compressor CRC150 (migration 050).

Source: CPA_MAJOR_COMMON.pdf - printed title "OVER HAULING & TESTNG OF AUXILIARY COMPRESSOR TYPE CRC150".
ONE source definition (scripts/data/major/m35_cp_crc150_common_v1.json), materialised by
scripts/build_major_template_migration.py into two technology-scoped MAJOR templates, because the Major
resolver matches template technology exactly (a COMMON template is never offered as work).

User decisions (2026-09-21):
  * Section M35-CP - not a new M35-CPA. New physical equipment CPA (3-Phase) and CPA_Conv (Conventional),
    'Auxiliary Compressor CRC150'. The existing M35-CP 'Compressor' (CP / CP_Conv) is the ELGI main
    compressor and is NOT reused: a second template on it would turn both into NON-required choices.
  * maintenance_type NULL - one template per equipment, nothing to disambiguate.
  * MAJOR only, IOH and TOH alike (Major has no IOH/TOH template scoping). No Minor row of any kind.
  * M35-Aux MCPA / MCPA-3Ph and legacy COMMON template 21 stay exactly as they are (and unreachable).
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
from app.domain.minor_inspection_schedule import MINOR_RUNTIME_VARIANTS
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionEquipment
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_work_service import get_checksheet_work
from app.services.major_requirement_resolver import resolve_major_requirements_for_shed
from app.services.section_equipment_map_service import normalize_technology
from tests.minor_inspection_fixtures import DATA, seed_section

BACKEND = Path(__file__).resolve().parents[1]
SOURCE = BACKEND / "scripts" / "data" / "major" / "m35_cp_crc150_common_v1.json"
AUDIT = BACKEND / "scripts" / "data" / "major" / "m35_cp_crc150_common_v1.audit.json"
MIGRATION = BACKEND / "migrations" / "050_seed_m35cp_cpa_crc150_major.sql"
GENERATOR = BACKEND / "scripts" / "build_major_template_migration.py"
NAME = "Auxiliary Compressor CRC150"
LOCOS = {"CONVENTIONAL": ("WAP-4", "22324"), "3_PHASE": ("WAP-7", "30476")}

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("build_major_template_migration", GENERATOR)
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def _source():
    return gen.load(SOURCE)


def _rows():
    return _source()["_rows"]


# ================================================================= the one source definition ==

def test_15_one_shared_source_materialised_into_both_technologies():
    data = _source()
    assert [(m["technology"], m["equipment_code"], m["map_technology"]) for m in data["materialize"]] == [
        ("3_PHASE", "CPA", "3-Phase"), ("CONVENTIONAL", "CPA_Conv", "Conventional")]
    assert data["source"]["technologies"] == ["3_PHASE", "CONVENTIONAL"]
    assert data["source"]["section_code"] == "M35-CP" and data["equipment_name"] == NAME
    assert "fields" in json.loads(SOURCE.read_text()) and "fields" not in json.loads(SOURCE.read_text())["materialize"][0]


def test_17_to_22_exact_field_counts_and_types():
    rows = _rows()
    results = [n for n, _p, _d in rows if n["type"] != "group"]
    assert len(rows) == 20 and len(results) == 14
    by_parent = {}
    for n, p, _d in rows:
        by_parent.setdefault(p, []).append(n)
    tests = [n for g in ("time_taken_0_to_8_0", "current_dc", "motor_rpm_at_8_5") for n in by_parent[g]]
    assert [n["label"] for n in tests] == ["Pre-testing", "Final testing"] * 3                         # 19
    assert all(n["type"] == "number" and n["required"] for n in tests)
    oem = by_parent["data_as_per_oem_manual"]
    assert [n["label"] for n in oem] == ["01 Cylinder dia", "02 Piston dia", "03 Difference", "04 Top dead center"]  # 20
    assert all(n["unit"] == "mm" and n["help"] == "Reading Obtained" for n in oem)
    selects = by_parent["must_changed_item"]
    assert [(n["type"], n["options"]) for n in selects] == [("select", ["Replaced", "Not Replaced"])] * 2       # 21
    meta = by_parent[None][:2]
    assert [(n["label"], n["type"], n.get("required")) for n in meta] == [
        ("(A) EQUIPMENT SR. NO.", "text", False), ("MCPA SR. NO./MAKE", "text", False)]                          # 22


def test_references_are_standards_never_readings_and_rpm_gets_none():
    groups = {n["key"]: n for n, _p, _d in _rows() if n["type"] == "group"}
    assert groups["time_taken_0_to_8_0"]["standard"] == "5.0 minutes"
    assert groups["current_dc"]["standard"] == "8.5 amp."
    assert "standard" not in groups["motor_rpm_at_8_5"]
    rpm = [n for n, p, _d in _rows() if p == "motor_rpm_at_8_5"]
    assert all("unit" not in n and "standard" not in n for n in rpm)


def test_24_no_max_is_invented():
    oem = {n["key"]: n for n, p, _d in _rows() if p == "data_as_per_oem_manual"}
    assert (oem["cylinder_dia"]["type"], oem["cylinder_dia"]["max"]) == ("numeric_range", 60.127)
    assert (oem["difference"]["type"], oem["difference"]["max"]) == ("numeric_range", 0.20)
    for key in ("piston_dia", "top_dead_center"):
        assert oem[key]["type"] == "number" and "max" not in oem[key] and oem[key]["printed"]["max_mm"] is None
    assert oem["cylinder_dia"]["standard"] == "New 60-60.01 mm / Max 60.127 mm"
    assert oem["piston_dia"]["standard"] == "New 59.92-59.94 mm"
    assert oem["difference"]["standard"] == "New 0.06 to 0.09 mm / Max 0.20 mm"
    assert oem["top_dead_center"]["standard"] == "New 0.1-0.2 mm"
    assert not any("min" in n for n, _p, _d in _rows())


def test_23_printed_quirks_are_retained():
    data = _source()
    labels = [n["label"] for n, _p, _d in _rows()]
    assert data["source"]["title_printed"] == "OVER HAULING & TESTNG OF AUXILIARY COMPRESSOR TYPE CRC150"
    assert "Time Taken 0 to 8.0 kg/sqcm." in labels and "Motor RPM at 8.5 kg/cm2" in labels
    assert "1) Set of gasket. PL No. 25-97-4798" in labels
    assert "2) Plain compression ring set. PL No. 23-51-4814" in labels
    assert all("TESTNG" in m["description"] for m in data["materialize"])


def test_workflow_owned_prompts_are_not_seeded():
    labels = " ".join(n["label"] for n, _p, _d in _rows()).upper()
    for prompt in ("PROVIDED LOCO", "NAME OF TECH", "SIGNATURE OF SUPERVISOR"):
        assert prompt not in labels
    assert _source()["excluded_printed_prompts"] == ["PROVIDED LOCO NO. & DATE :", "NAME OF TECH :",
                                                     "SIGNATURE OF SUPERVISOR :"]


# ============================================================================= the migration ==

def test_migration_050_is_exactly_the_generator_output(tmp_path):
    out, audit = tmp_path / MIGRATION.name, tmp_path / "a.json"
    subprocess.run([sys.executable, str(GENERATOR), str(SOURCE), "--migration", str(out), "--audit", str(audit)],
                   check=True, cwd=BACKEND)
    assert out.read_text() == MIGRATION.read_text()
    assert audit.read_text() == AUDIT.read_text()


def test_migration_050_is_insert_only_and_touches_no_minor_or_applicability_table():
    body = MIGRATION.read_text()
    sql = "\n".join(line for line in body.splitlines() if not line.startswith("--"))
    assert not re.search(r"\b(UPDATE|DELETE|TRUNCATE)\b", sql) and "setval" not in sql
    inserts = sorted(set(re.findall(r"INSERT INTO (\w+)", sql)))
    assert inserts == ["_mj_fields", "checksheet_templates", "equipment", "section_equipment_map", "template_fields"]
    template_insert = sql[sql.index("INSERT INTO checksheet_templates"):]
    template_insert = template_insert[:template_insert.index(";")]
    assert "minor_inspection_equipment_id" not in template_insert and "minor_inspection_performa_variant" not in template_insert
    assert "'CPA_CRC150'" not in body
    assert body.count("BEGIN;") == 1 and body.rstrip().endswith("COMMIT;")


def test_migration_050_guards_and_second_run():
    body = MIGRATION.read_text()
    for guard in ("expected exactly one section M35-CP", "section M35-CP is id %, expected 15",
                  "equipment CPA/CPA_Conv already exists (% rows) - 050 already applied?",
                  "M35-CP has % equipment mappings, expected 4", "template codes 144/145 are already in use",
                  "M35-CP Major checksheets exist (%) - refusing",
                  "an existing equipment row changed", "an existing mapping changed", "an existing template changed",
                  "an existing field changed", "applicability changed", "Minor equipment changed",
                  "the materialised field trees differ between technologies"):
        assert guard in body, guard
    # The "already applied" guard is the first thing checked after the section.
    assert body.index("050 already applied?") < body.index("equipment mappings, expected 4")
    for eq_id, code in ((141, "CP"), (142, "AC"), (143, "CP_Conv"), (144, "AC_Conv")):
        assert f"existing equipment {eq_id} {code} is not as audited" in body
    for tpl in (140, 141, 142, 143):
        assert f"template {tpl} is not as audited" in body


# ================================================================================= database ==

def _apply_050(db):
    """Mirror of migration 050, row for row, from the same generator loader."""
    data = _source()
    section = db.query(Section).filter_by(name="M35-CP").one()
    created = {}
    for m in data["materialize"]:
        eq = Equipment(equipment_code=m["equipment_code"], equipment_name=data["equipment_name"], is_active=True)
        db.add(eq)
        db.flush()
        db.add(SectionEquipmentMap(section_id=section.id, equipment_id=eq.id, technology=m["map_technology"], is_active=True))
        tpl = ChecksheetTemplate(template_code=m["template_code"], version=1, equipment_id=eq.id, section_id=None,
                                 technology=m["technology"], maintenance_type=None, template_name=m["template_name"],
                                 description=m["description"], is_active=True)
        db.add(tpl)
        db.flush()
        by_key = {}
        for order, (n, parent, _depth) in enumerate(data["_rows"], start=1):
            f = TemplateField(template_id=tpl.id, field_key=n["key"], field_label=n["label"], field_type=n["type"],
                              display_order=order, required=bool(n.get("required")), unit=n.get("unit"),
                              options=", ".join(n["options"]) if n.get("options") else None, help_text=n.get("help"),
                              min_value=n.get("min"), max_value=n.get("max"), decimal_precision=n.get("decimal_precision"),
                              standard_value=n.get("standard"), page_number=1, is_active=True,
                              parent_field_id=by_key[parent].id if parent else None)
            db.add(f)
            db.flush()
            by_key[n["key"]] = f
        created[m["technology"]] = (eq, tpl)
    db.commit()
    return created


def _major_template(db, eq, technology, name, fields=2):
    tpl = ChecksheetTemplate(template_code=f"T{eq.id}", version=1, equipment_id=eq.id, technology=technology,
                             template_name=name, is_active=True)
    db.add(tpl)
    db.flush()
    for n in range(fields):
        db.add(TemplateField(template_id=tpl.id, field_key=f"f{n}", field_label=f"{name} row {n}", field_type="text",
                             display_order=n + 1, required=True, page_number=1, is_active=True))
    return tpl


@pytest.fixture()
def w():
    """M35-CP and M35-Aux as production has them (main Compressor + Cab AC per technology; MCPA / MCPA-3Ph
    with the COMMON motor template 21), a live Minor M35-CP compressor - then 050."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    cp, aux = Section(name="M35-CP"), Section(name="M35-Aux")
    db.add_all([cp, aux])
    db.commit()
    existing = {}
    for code, name, tech, map_tech, section in (
            ("CP", "Compressor", "3_PHASE", "3-Phase", cp), ("AC", "Cab AC", "3_PHASE", "3-Phase", cp),
            ("CP_Conv", "Compressor", "CONVENTIONAL", "Conventional", cp),
            ("AC_Conv", "Cab AC", "CONVENTIONAL", "Conventional", cp),
            ("MCPA", "MCPA- Baby Compressor", None, "Conventional", aux),
            ("MCPA-3Ph", "MCPA-3Ph- Baby Compressor for 3-Ph", None, "3-Phase", aux)):
        eq = Equipment(equipment_code=code, equipment_name=name, is_active=True)
        db.add(eq)
        db.flush()
        db.add(SectionEquipmentMap(section_id=section.id, equipment_id=eq.id, technology=map_tech, is_active=True))
        existing[code] = eq
        if tech:
            _major_template(db, eq, tech, f"Checksheet for {name} {tech}")
    template_21 = _major_template(db, existing["MCPA"], "COMMON", "Checksheet for MCPA", fields=3)
    tech = User(employee_id="CPT1", name="CP Tech", mobile="9000006001", email="cpt@x.com", password_hash="x",
                role="Technician", is_active=True, section_id=cp.id)
    db.add_all([tech, Locomotive(loco_number="22324", loco_model="WAP-4", technology="CONVENTIONAL", is_active=True),
                Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True)])
    db.commit()
    seed_section(db, DATA / "m35cp_3phase_v1.json", cp.id, "M35-CP", "MINSP-M35CP-3PH")
    seed_section(db, DATA / "m35cp_conventional_v1.json", cp.id, "M35-CP", "MINSP-M35CP-CONV", technology="CONVENTIONAL",
                 stage_configuration_row=False)

    def fingerprint():
        return {
            "equipment": sorted((e.id, e.equipment_code, e.equipment_name, e.is_active) for e in db.query(Equipment)),
            "maps": sorted((m.id, m.section_id, m.equipment_id, m.technology, m.is_active) for m in db.query(SectionEquipmentMap)),
            "templates": sorted((t.id, t.template_code, t.equipment_id, t.technology, t.maintenance_type, t.template_name,
                                 t.is_active) for t in db.query(ChecksheetTemplate)),
            "fields": sorted((f.id, f.template_id, f.field_key, f.field_type, f.field_label, f.options, f.standard_value)
                             for f in db.query(TemplateField)),
            "applicability": db.query(ChecksheetTemplateApplicability).count(),
            "minor_equipment": db.query(MinorInspectionEquipment).count(),
        }

    before = fingerprint()
    resolved_before = {t: _resolve(db, t) for t in LOCOS}
    created = _apply_050(db)
    yield {"db": db, "cp": cp, "aux": aux, "tech": tech, "existing": existing, "template_21": template_21,
           "created": created, "before": before, "after": fingerprint(), "resolved_before": resolved_before}
    db.close()


def _resolve(db, technology):
    loco_type, _ = LOCOS[technology]
    return resolve_major_requirements_for_shed(db, loco_type=loco_type, technology=technology)


def _items(result):
    return result.requirements if hasattr(result, "requirements") else result


def _m35cp(db, technology):
    return [r for r in _items(_resolve(db, technology)) if r.section_name == "M35-CP"]


def test_1_to_4_cpa_identities_are_technology_scoped_and_live_only_in_m35cp(w):
    db = w["db"]
    for technology, code, map_tech in (("3_PHASE", "CPA", "3-Phase"), ("CONVENTIONAL", "CPA_Conv", "Conventional")):
        eq, _tpl = w["created"][technology]
        maps = db.query(SectionEquipmentMap).filter_by(equipment_id=eq.id).all()
        assert (eq.equipment_code, eq.equipment_name) == (code, NAME)
        assert [(m.section_id, m.technology, m.is_active) for m in maps] == [(w["cp"].id, map_tech, True)]
        assert w["aux"].id not in {m.section_id for m in maps}


def test_5_and_6_each_carries_exactly_one_active_template_with_null_maintenance_type(w):
    db = w["db"]
    for technology, (eq, _tpl) in w["created"].items():
        active = db.query(ChecksheetTemplate).filter_by(equipment_id=eq.id, is_active=True).all()
        assert len(active) == 1
        assert (active[0].technology, active[0].maintenance_type, active[0].section_id) == (technology, None, None)
        assert active[0].minor_inspection_equipment_id is None


@pytest.mark.parametrize("technology", list(LOCOS))
def test_7_to_10_cpa_is_one_additional_required_item_beside_the_unchanged_ones(w, technology):
    before = [(r.equipment_name, r.template_id, r.is_required, r.source) for r in _items(w["resolved_before"][technology])
              if r.section_name == "M35-CP"]
    after = [(r.equipment_name, r.template_id, r.is_required, r.source) for r in _m35cp(w["db"], technology)]
    new_tpl = w["created"][technology][1].id

    assert [r[0] for r in before] == ["Compressor", "Cab AC"]
    assert after == before + [(NAME, new_tpl, True, "MAJOR_EQUIPMENT")]                 # 9: an addition, not a choice
    assert all(r[2] for r in after)                                                     # 7, 8: all required
    assert sum(1 for r in after if r[0] == NAME) == 1                                   # 10
    assert len(_items(_resolve(w["db"], technology))) == len(_items(w["resolved_before"][technology])) + 1


@pytest.mark.parametrize("technology", list(LOCOS))
def test_11_both_ioh_and_toh_offer_it(w, monkeypatch, technology):
    loco_type, loco_no = LOCOS[technology]
    seen = {}
    for variant in ("IOH", "TOH"):
        visit = {"shed_visit_id": 800, "loco_number": loco_no, "schedule_family": "MAJOR", "schedule_variant": variant,
                 "status": "IN_SHED", "arrival_at": "2026-09-21T10:00:00+00:00"}
        monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None, v=visit: [v])
        work = get_checksheet_work(w["db"], 800, w["tech"])
        items = work.major_equipment_items if hasattr(work, "major_equipment_items") else work.equipment_items
        seen[variant] = sorted((i.equipment_name, i.template_id) for i in items)
    assert seen["IOH"] == seen["TOH"]
    assert (NAME, w["created"][technology][1].id) in seen["IOH"]


@pytest.mark.parametrize("technology", list(LOCOS))
def test_12_the_minor_resolver_never_includes_it(w, technology):
    new_tpl = w["created"][technology][1].id
    for variant in MINOR_RUNTIME_VARIANTS:
        for stage in ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER"):
            items = resolve_applicability(loco_type=LOCOS[technology][0], schedule_family="MINOR",
                                          schedule_variant=variant, workflow_stage_type=stage, db=w["db"])
            assert new_tpl not in {i.template_id for i in items}
    assert w["db"].query(ChecksheetTemplateApplicability).filter_by(template_id=new_tpl).count() == 0


def test_13_and_14_template_21_stays_unreachable_and_common_behaviour_is_unchanged(w):
    for technology in LOCOS:
        offered = {r.template_id for r in _items(_resolve(w["db"], technology))}
        assert w["template_21"].id not in offered
        assert not any((r.equipment_name or "").startswith("MCPA") for r in _items(_resolve(w["db"], technology)))
    assert normalize_technology("COMMON") == "COMMON"
    assert w["db"].get(ChecksheetTemplate, w["template_21"].id).technology == "COMMON"


def test_16_both_materialised_field_trees_are_equivalent(w):
    def tree(tpl):
        by_id = {f.id: f for f in tpl.fields}
        return [(f.display_order, f.field_key, f.field_label, f.field_type, f.required, f.unit, f.options, f.help_text,
                 f.min_value, f.max_value, f.decimal_precision, f.standard_value,
                 by_id[f.parent_field_id].field_key if f.parent_field_id else None)
                for f in sorted(tpl.fields, key=lambda f: f.display_order)]
    three, conv = (w["created"][t][1] for t in ("3_PHASE", "CONVENTIONAL"))
    assert tree(three) == tree(conv)
    assert len(tree(three)) == 20 and sum(1 for r in tree(three) if r[3] != "group") == 14


def test_25_no_visit_or_checksheet_is_created(w):
    assert w["db"].query(ChecksheetHeader).count() == 0
    assert "checksheet_header (" not in MIGRATION.read_text() and "shed_visits (" not in MIGRATION.read_text()


def test_26_every_existing_major_and_minor_row_is_unchanged(w):
    before, after = w["before"], w["after"]
    new_eq = {eq.id for eq, _t in w["created"].values()}
    new_tpl = {t.id for _e, t in w["created"].values()}
    assert [e for e in after["equipment"] if e[0] not in new_eq] == before["equipment"]
    assert [m for m in after["maps"] if m[2] not in new_eq] == before["maps"]
    assert [t for t in after["templates"] if t[0] not in new_tpl] == before["templates"]
    assert [f for f in after["fields"] if f[1] not in new_tpl] == before["fields"]
    assert (after["applicability"], after["minor_equipment"]) == (before["applicability"], before["minor_equipment"])
    assert len(after["fields"]) == len(before["fields"]) + 40
