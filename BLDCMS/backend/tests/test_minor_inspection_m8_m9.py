"""M8-HR and M9-HR Minor Inspection (migrations 053-058), user decisions of 2026-09-22.

053  minor_inspection_equipment.loco_models: NULL = every model of the technology; non-NULL = only those
     canonical models (upper case, no hyphens: 'WAP7'). Unknown model never matches (fail closed).
054  M8-HR CONVENTIONAL   - Hindi printed, derived English; 16 printed cells, 12 slots; reading log held.
055  M8-HR 3_PHASE        - technology-wide incl. HLC; IA0-only row; '(IC)' row; coolant row held.
056  M9-HR CONVENTIONAL   - 10 slots / 49 rows.
057  M9-HR 3_PHASE core   - 11 slots shared by every 3_PHASE model (loco_models NULL).
058  M9-HR WAP-7 HLC      - one slot, loco_models ['WAP7']; WAP-5 held/unassigned (does not match).
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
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
from app.models.minor_inspection import MinorInspectionEquipment, canonical_loco_model
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetFieldValue, ChecksheetHeaderCreate
from app.services import minor_inspection_service
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_service import create_checksheet
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from app.services.checksheet_work_service import get_checksheet_work
from app.services.locomotive_service import normalize_loco_model
from tests.minor_inspection_fixtures import DATA, generator, seed_section

BACKEND = Path(__file__).resolve().parents[1]
MIG = BACKEND / "migrations"
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
FLAGS = ["--verify-technology-scoped", "--no-stage-configuration-row", "--variant-aware-applicability",
         "--require-frozen-open-visits"]
SEEDS = {  # migration -> (source stem, section, prefix, extra args)
    "054": ("m8hr_conventional", "M8-HR", "MINSP-M8HR-CONV", []),
    "055": ("m8hr_3phase", "M8-HR", "MINSP-M8HR-3PH", []),
    "056": ("m9hr_conventional", "M9-HR", "MINSP-M9HR-CONV", []),
    "057": ("m9hr_3phase_common", "M9-HR", "MINSP-M9HR-3PH", ["--exclude-codes", "HOTEL_LOAD_CONVERTER"]),
    "058": ("m9hr_3phase_common", "M9-HR", "MINSP-M9HR-3PH", ["--include-codes", "HOTEL_LOAD_CONVERTER", "--append"]),
}


def _src(stem):
    return json.loads((DATA / f"{stem}_v1.json").read_text())


def _loaded(stem):
    return generator.load(DATA / f"{stem}_v1.json")


def _rows(stem, code):
    e = next(e for e in _loaded(stem)["equipment"] if e["code"] == code)
    return [c for c in e["performas"][0]["checkpoints"] if not c["is_group"]]


def _contribution(stem, exclude=(), include=None):
    out = {v: 0 for v in MINOR}
    for e in _loaded(stem)["equipment"]:
        if e["code"] in exclude or (include is not None and e["code"] not in include):
            continue
        for v in generator.template_variants(e["performas"][0]):
            out[v] += 1
    return out


# ================================================================= 053: canonical model + scope ==

@pytest.mark.parametrize("raw,canonical", [("WAP-7", "WAP7"), ("WAP7", "WAP7"), (" wap-7 ", "WAP7"), ("WAG9HC", "WAG9HC"),
                                           ("WAG9H", "WAG9H"), ("WAP-5", "WAP5"), ("WAP5AB", "WAP5AB"), ("WAP-4", "WAP4"),
                                           (None, None), ("", None)])
def test_canonical_model_is_blds_existing_normalization(raw, canonical):
    assert canonical_loco_model(raw) == canonical
    if raw and raw.strip():
        assert canonical == normalize_loco_model(raw)


@pytest.mark.parametrize("model,expected", [("WAP-7", True), ("WAP7", True), ("WAG9", False), ("WAG9H", False),
                                            ("WAG9HC", False), ("WAP-5", False), ("WAP5AB", False), ("WAPX", False),
                                            (None, False)])
def test_model_scoped_slot_matches_only_its_models_and_fails_closed(model, expected):
    assert MinorInspectionEquipment(loco_models=["WAP7"]).applies_to_loco_model(model) is expected


@pytest.mark.parametrize("model", ["WAP-7", "WAG9HC", "WAPX", None])
def test_null_scope_matches_every_model(model):
    assert MinorInspectionEquipment(loco_models=None).applies_to_loco_model(model) is True


def test_053_is_schema_only_and_guarded():
    body = (MIG / "053_minor_equipment_loco_model_scope.sql").read_text()
    assert "ALTER TABLE minor_inspection_equipment ADD COLUMN loco_models text[] NULL;" in body
    assert "cardinality(loco_models) > 0" in body and "array_position(loco_models, NULL) IS NULL" in body
    assert "'^[A-Z0-9]+(,[A-Z0-9]+)*$'" in body                  # canonical form only
    assert "loco_models already exists - 053 was already applied" in body
    assert "an existing slot became model-scoped" in body and "existing minor_inspection_equipment rows changed" in body
    for dml in ("INSERT INTO", "UPDATE ", "DELETE FROM"):
        assert dml not in body


def test_pre_053_seeds_do_not_touch_loco_models():
    for migration in sorted(MIG.glob("0[2-5][0-9]_seed_*minor_inspection.sql")):
        if migration.name[:3] in ("057", "058"):
            continue
        assert "loco_models" not in migration.read_text(), migration.name


# ============================================================================ M8-HR CONVENTIONAL ==

def test_m8_conventional_slots_cells_and_main_transformer_merge():
    loaded = _loaded("m8hr_conventional")
    assert [e["code"] for e in loaded["equipment"]] == [
        "CGR", "MAIN_TRANSFORMER", "RGR", "GR", "SMGR", "SMGR_BLOCK_7", "RPS", "MAIN_BUSHING_CABLE_HEAD", "SL", "SJ",
        "RS_PANEL", "ATFX"]
    counts = {e["code"]: len(_rows("m8hr_conventional", e["code"])) for e in loaded["equipment"]}
    assert sum(counts.values()) == 16 and counts["MAIN_TRANSFORMER"] == 3 and counts["SMGR_BLOCK_7"] == 2
    mt = _rows("m8hr_conventional", "MAIN_TRANSFORMER")
    assert [(c["sr"], c["sch"], c["variants"]) for c in mt] == [
        ("2", "IA/IC", ("IA", "IA0", "IC", "IC0")),
        ("3", "IC/IA0", ("IA0", "IC", "IC0")), ("3", "IC/IA0", ("IA0", "IC", "IC0"))]
    assert all(c["schedule_rule"] == "approved_ic_family_interpretation" for c in mt[1:])


def test_m8_conventional_one_checkpoint_per_printed_cell_keeps_every_line():
    smgr = _rows("m8hr_conventional", "SMGR")
    assert len(smgr) == 1 and smgr[0]["activity_original"].count("\n") == 9 and smgr[0]["activity"].count("\n") == 9


def test_m8_conventional_hindi_is_source_and_english_is_derived():
    src = _src("m8hr_conventional")
    assert src["source"]["original_language"] == "hi" and src["source"]["translation_source"] == "derived"
    audit = json.loads((DATA / "m8hr_conventional_v1.audit.json").read_text())
    assert len(audit["translation_mapping"]) == 16
    assert all(any("\u0900" <= ch <= "\u097f" for ch in m["original"]) for m in audit["translation_mapping"])
    body = (MIG / "054_seed_m8hr_conventional_minor_inspection.sql").read_text()
    assert "Labels are the APPROVED operational English translation of the 'hi' performa" in body


def test_m8_conventional_block_7_title_is_uncertain_and_not_invented():
    e = next(e for e in _src("m8hr_conventional")["equipment"] if e["code"] == "SMGR_BLOCK_7")
    assert e["name"] == e["printed_title"] == "SMGR एवं मोम" and e["source_title_uncertain"] is True
    rows = _rows("m8hr_conventional", "SMGR_BLOCK_7")
    assert rows[1]["page"] == 2 and rows[1]["applicability_source"] == "inherited_from_previous_page_equipment_block"


def test_m8_conventional_reading_log_is_held_with_its_structure():
    held = json.loads((DATA / "m8hr_conventional_v1.audit.json").read_text())["held_tables"]
    assert held[0]["held_from_runtime"] is True
    assert held[0]["reason"] == "Printed running log has no unambiguous Minor equipment ownership or schedule."
    assert held[0]["application_owned_columns_excluded"] == ["Date", "Sch."] and held[0]["value_cells_per_row"] == 15
    assert "CGR Tips" not in (MIG / "054_seed_m8hr_conventional_minor_inspection.sql").read_text()


def test_m8_conventional_contribution():
    assert _contribution("m8hr_conventional") == {"IA": 11, "IA0": 12, "IB": 0, "IC": 12, "IC0": 12}


# ================================================================================ M8-HR 3_PHASE ==

def test_m8_3phase_counts_and_held_coolant_row():
    loaded = _loaded("m8hr_3phase")
    assert len(loaded["equipment"]) == 11
    assert sum(len(_rows("m8hr_3phase", e["code"])) for e in loaded["equipment"]) == 36
    tc = next(e for e in loaded["equipment"] if e["code"] == "TRACTION_CONVERTER_SR")["performas"][0]
    assert [h["activity"] for h in tc["held"]] == ["Coolant sample checking- pH, Ethylene Glycol %, Reverse Alkaline"]
    assert tc["held"][0]["printed_sch"] is None
    assert generator.template_variants(tc) == MINOR                  # row 2 keeps the slot actionable


def test_m8_3phase_ia0_row_is_literal_and_hv_bushing_row_3_is_ic_family():
    pvt = _rows("m8hr_3phase", "PRIMARY_VOLTAGE_TRANSFORMER")[2]
    assert (pvt["sch"], pvt["variants"], pvt["schedule_rule"]) == ("IA0", ("IA0",), "literal_runtime_variant")
    hvb = _rows("m8hr_3phase", "HIGH_VOLTAGE_BUSHING")[2]
    assert hvb["sch"] == "IA/IB/IC" and hvb["activity"].endswith("(IC)")
    assert (hvb["variants"], hvb["schedule_rule"]) == (("IA0", "IC", "IC0"), "printed_in_activity_text")


def test_m8_3phase_standards_printed_only_where_filled():
    mt = _rows("m8hr_3phase", "MAIN_TRANSFORMER")
    assert [c["standard"] for c in mt][:3] == ["Intact & cleaned, Ensured", "Send to M/Lab", "Blue"]
    aux = _rows("m8hr_3phase", "AUXILIARY_TRANSFORMER")
    assert all(c["standard"] is None and c["standard_cell_blank"] for c in aux)


def test_m8_3phase_hlc_is_technology_wide():
    hlc = next(e for e in _src("m8hr_3phase")["equipment"] if e["code"] == "HOTEL_LOAD_CONVERTER")
    assert hlc.get("loco_models") is None
    assert _contribution("m8hr_3phase") == {v: 11 for v in MINOR}


# =========================================================================== M9-HR CONVENTIONAL ==

def test_m9_conventional_counts_schedules_and_standards():
    loaded = _loaded("m9hr_conventional")
    counts = {e["code"]: len(_rows("m9hr_conventional", e["code"])) for e in loaded["equipment"]}
    assert counts == {"VACUUM_CIRCUIT_BREAKER": 8, "RTIS": 2, "EQUIPMENTS_EARTHING": 1, "SURGE_ARRESTOR": 5,
                      "EARTHING_SWITCH_BV_BOX": 8, "BATTERY_SET": 8, "BATTERY_CHARGER": 6, "RSI_RECTIFIER": 8,
                      "MAIN_TRANSFORMER": 2, "TK_PANEL": 1}
    sched = {}
    for code in counts:
        for c in _rows("m9hr_conventional", code):
            sched[c["sch"]] = sched.get(c["sch"], 0) + 1
            assert c["standard"]
    assert sched == {"IA/IC": 26, "IA/IB/IC": 17, "IC": 6}
    assert _contribution("m9hr_conventional") == {"IA": 10, "IA0": 10, "IB": 3, "IC": 10, "IC0": 10}


def test_m9_english_is_operational_and_printed_hindi_is_kept():
    es = _rows("m9hr_conventional", "EARTHING_SWITCH_BV_BOX")
    assert "activity_hi" not in es[2]                                # printed English only
    assert es[3]["activity"].endswith("in the RV Box.") and es[3]["activity_hi"].startswith("BV बॉक्स")
    audit = json.loads((DATA / "m9hr_conventional_v1.audit.json").read_text())
    assert len(audit["printed_hindi"]) == 48


# ==================================================================== M9-HR 3_PHASE core + WAP-7 HLC ==

def test_m9_3phase_core_is_one_shared_transcription_and_hlc_is_the_only_scoped_slot():
    src = _src("m9hr_3phase_common")
    scopes = {e["code"]: e.get("loco_models") for e in src["equipment"]}
    assert len(scopes) == 12 and [c for c, m in scopes.items() if m] == ["HOTEL_LOAD_CONVERTER"]
    assert scopes["HOTEL_LOAD_CONVERTER"] == ["WAP7"]
    scope = src["source"]["model_scope"]
    assert scope["printed_scope_passenger"] == "WAP-5 & WAP-7" and "held/unassigned" in scope["WAP5"]
    assert sum(len(_rows("m9hr_3phase_common", c)) for c in scopes if c != "HOTEL_LOAD_CONVERTER") == 37
    assert len(_rows("m9hr_3phase_common", "HOTEL_LOAD_CONVERTER")) == 12


def test_m9_traction_converter_uses_the_printed_schedule_not_the_handwriting():
    e = next(e for e in _src("m9hr_3phase_common")["equipment"] if e["code"] == "TRACTION_CONVERTER")
    assert "Only IC" in e["handwritten_annotation"]
    assert all(c["sch"] == "IA/IB/IC" and c["variants"] == MINOR for c in _rows("m9hr_3phase_common", "TRACTION_CONVERTER"))


def test_m9_capacitor_discrepancy_is_kept_on_both_sides():
    row = _rows("m9hr_3phase_common", "HARMONIC_FILTER_CAPACITOR")[1]
    assert "380 µF to 420 µf" in row["activity"] and row["standard"] == "Standard 399 µF (±5%)"
    assert "M9HR3-CAPACITOR" in {a["id"] for a in _src("m9hr_3phase_common")["ambiguities"]}


def test_057_and_058_split_one_source_and_require_053():
    core = (MIG / "057_seed_m9hr_3phase_core_minor_inspection.sql").read_text()
    hlc = (MIG / "058_seed_m9hr_wap7_hlc_minor_inspection.sql").read_text()
    assert "HOTEL_LOAD_CONVERTER" not in core and core.count("NULL::text[]") == 11
    assert "ARRAY['WAP7']::text[]" in hlc and "'HOTEL_LOAD_CONVERTER', FALSE, 'Hotel Load Converter', 12" in hlc
    for body in (core, hlc):
        assert "schema is older than migration 053" in body
    assert "already exists for M9-HR/3_PHASE (% rows)" in core
    assert "e.source_code IN ('HOTEL_LOAD_CONVERTER')" in hlc


@pytest.mark.parametrize("num", sorted(SEEDS))
def test_seed_migrations_regenerate_byte_identically(tmp_path, num):
    stem, section, prefix, extra = SEEDS[num]
    migration = next(MIG.glob(f"{num}_*.sql"))
    out = tmp_path / migration.name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                    str(DATA / f"{stem}_v1.json"), "--section-code", section, "--template-prefix", prefix, *FLAGS, *extra,
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")], check=True, cwd=BACKEND)
    assert out.read_text() == migration.read_text()
    assert (tmp_path / "a.json").read_text() == (DATA / f"{stem}_v1.audit.json").read_text()


@pytest.mark.parametrize("num", sorted(SEEDS))
def test_seed_migrations_keep_the_frozen_visit_guard_and_create_no_stage_configuration(num):
    body = next(MIG.glob(f"{num}_*.sql")).read_text()
    assert "Visit-freezing guard" in body and "INSERT INTO minor_inspection_stage_configuration" not in body
    for table in ("shed_visits", "shed_visit_checksheet_packages", "checksheet_header"):
        assert f"INSERT INTO {table}" not in body


# ================================================================================ database matrix ==

@pytest.fixture()
def w(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    sections = {n: Section(name=n) for n in ("M8-HR", "M9-HR")}
    db.add_all(sections.values())
    db.commit()
    major_eq = Equipment(equipment_code="M9-MAJ", equipment_name="M9 Major", is_active=True)
    db.add(major_eq)
    db.flush()
    major = ChecksheetTemplate(template_code="M9-MAJOR", version=1, equipment_id=major_eq.id, section_id=sections["M9-HR"].id,
                               technology="3_PHASE", template_name="Checksheet for M9 Major", is_active=True)
    db.add(major)
    locos = {m: Locomotive(loco_number=f"9{i:04d}", loco_model=m, technology=("CONVENTIONAL" if m == "WAP-4" else "3_PHASE"),
                           is_active=True)
             for i, m in enumerate(("WAP-7", "WAG9HC", "WAG9H", "WAP-5", "WAP-4"))}
    users = {n: User(employee_id=f"T{n}", name=n, mobile=f"90000089{i:02d}", email=f"t{i}@x.test", password_hash="x",
                     role="Technician", is_active=True, section_id=sections[n].id) for i, n in enumerate(sections)}
    db.add_all([*locos.values(), *users.values()])
    db.commit()
    before = {v: {t: resolve_applicable_templates(db, t, "MINOR", v, "SCHEDULE_INSPECTION") for t in ("3_PHASE", "CONVENTIONAL")}
              for v in MINOR}
    seeds = {}
    for num, (stem, section, prefix, extra) in SEEDS.items():
        technology = "CONVENTIONAL" if "conventional" in stem else "3_PHASE"
        seeds[num] = seed_section(db, DATA / f"{stem}_v1.json", sections[section].id, section, prefix, technology=technology,
                                  stage_configuration_row=False, variant_aware_applicability=True,
                                  exclude_codes={"HOTEL_LOAD_CONVERTER"} if num == "057" else None,
                                  include_codes={"HOTEL_LOAD_CONVERTER"} if num == "058" else None)
    visits = {}
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: list(visits.values()))
    yield {"db": db, "sections": sections, "locos": locos, "users": users, "seeds": seeds, "major": major,
           "before": before, "visits": visits}
    db.close()


def _codes(db, model, variant, section=None):
    technology = "CONVENTIONAL" if model == "WAP-4" else "3_PHASE"
    rows = resolve_applicable_templates(db, technology, "MINOR", variant, "SCHEDULE_INSPECTION", loco_model=model)
    return sorted({(r.template.section.name, r.template.minor_inspection_equipment.source_code) for r in rows
                   if section is None or r.template.section.name == section})


def test_before_seeds_no_m8_m9_rows_resolve(w):
    assert all(not rows for by_tech in w["before"].values() for rows in by_tech.values())


@pytest.mark.parametrize("variant", MINOR)
@pytest.mark.parametrize("model,m9_3ph,m9_hlc", [("WAP-7", 11, True), ("WAP7", 11, True), ("WAG9", 11, False),
                                                 ("WAG9H", 11, False), ("WAG9HC", 11, False), ("WAP-5", 11, False),
                                                 ("WAPX", 11, False), (None, 11, False)])
def test_model_scope_matrix(w, variant, model, m9_3ph, m9_hlc):
    m9 = _codes(w["db"], model, variant, "M9-HR")
    m8 = _codes(w["db"], model, variant, "M8-HR")
    assert (("M9-HR", "HOTEL_LOAD_CONVERTER") in m9) is m9_hlc
    assert len(m9) == m9_3ph + (1 if m9_hlc else 0)
    assert ("M8-HR", "HOTEL_LOAD_CONVERTER") in m8 and len(m8) == 11     # M8 HLC is technology-wide


@pytest.mark.parametrize("variant,m8,m9", [("IA", 11, 10), ("IA0", 12, 10), ("IB", 0, 3), ("IC", 12, 10), ("IC0", 12, 10)])
def test_wap4_receives_m8_and_m9_conventional(w, variant, m8, m9):
    assert len(_codes(w["db"], "WAP-4", variant, "M8-HR")) == m8
    assert len(_codes(w["db"], "WAP-4", variant, "M9-HR")) == m9


@pytest.mark.parametrize("loco_type,hlc", [("WAP7", True), ("WAP-7", True), ("WAG9H", False), ("WAG9HC", False),
                                           ("WAP-5", False)])
def test_od_integration_resolver_passes_the_loco_type_as_model(w, loco_type, hlc):
    items = resolve_applicability(loco_type=loco_type, schedule_family="MINOR", schedule_variant="IC",
                                  workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])
    m9_hlc = [i for i in items if i.section_name == "M9-HR" and i.minor_inspection_equipment_code == "HOTEL_LOAD_CONVERTER"]
    assert bool(m9_hlc) is hlc


def _create(w, loco, template, variant, visit_id):
    db = w["db"]
    values = [ChecksheetFieldValue(field_id=cp.template_field_id, value="Done")
              for cp in minor_inspection_service.applicable_checkpoints(db, template.id, variant)]
    return create_checksheet(db, ChecksheetHeaderCreate(
        locomotive_id=w["locos"][loco].id, section_id=w["sections"]["M9-HR"].id, template_id=template.id, work_type=variant,
        values=values, shed_visit_id=visit_id, schedule_family="MINOR", schedule_variant=variant,
        workflow_stage_type="SCHEDULE_INSPECTION"), w["users"]["M9-HR"])


def test_hlc_checksheet_is_creatable_for_wap7_only(w):
    hlc = w["seeds"]["058"]["templates"]["HOTEL_LOAD_CONVERTER"]
    assert _create(w, "WAP-7", hlc, "IC", 501)["id"]
    for loco in ("WAG9HC", "WAG9H", "WAP-5"):
        with pytest.raises(HTTPException) as refused:
            _create(w, loco, hlc, "IC", 502)
        assert "locomotive model" in str(refused.value.detail)


def test_work_list_is_model_scoped_for_an_unfrozen_visit(w):
    for vid, loco in ((601, "WAP-7"), (602, "WAG9HC")):
        w["visits"][vid] = {"shed_visit_id": vid, "loco_number": w["locos"][loco].loco_number, "schedule_family": "MINOR",
                            "schedule_variant": "IB", "status": "IN_SHED", "arrival_at": "2026-09-22T09:00:00+05:30"}
    wap7 = {i.minor_inspection_equipment_code for i in get_checksheet_work(w["db"], 601, w["users"]["M9-HR"]).inspection_items}
    wag9 = {i.minor_inspection_equipment_code for i in get_checksheet_work(w["db"], 602, w["users"]["M9-HR"]).inspection_items}
    assert "HOTEL_LOAD_CONVERTER" in wap7 and "HOTEL_LOAD_CONVERTER" not in wag9
    assert len(wap7) == 12 and len(wag9) == 11


def test_frozen_visit_never_acquires_m8_m9(w, monkeypatch):
    w["visits"][700] = {"shed_visit_id": 700, "loco_number": w["locos"]["WAP-7"].loco_number, "schedule_family": "MINOR",
                        "schedule_variant": "IC", "status": "IN_SHED", "arrival_at": "2026-09-22T09:00:00+05:30"}
    monkeypatch.setattr(client_module, "fetch_frozen_work_package",
                        lambda vid: {"shed_visit_id": vid, "frozen": True, "minor_inspection_configuration_complete": False,
                                     "requirements": []})                    # frozen before any M8/M9 seed
    assert get_checksheet_work(w["db"], 700, w["users"]["M9-HR"]).inspection_items == []
    with pytest.raises(HTTPException):
        _create(w, "WAP-7", w["seeds"]["058"]["templates"]["HOTEL_LOAD_CONVERTER"], "IC", 700)


def test_no_empty_requirement_on_any_seeded_slot(w):
    db = w["db"]
    for seeded in w["seeds"].values():
        for tpl in seeded["templates"].values():
            for row in db.query(ChecksheetTemplateApplicability).filter_by(template_id=tpl.id):
                assert minor_inspection_service.result_checkpoint_count(db, tpl.id, row.schedule_variant) > 0


def test_m8_ia0_only_row_renders_on_ia0_only(w):
    tpl = w["seeds"]["055"]["templates"]["PRIMARY_VOLTAGE_TRANSFORMER"]
    for v in MINOR:
        labels = [cp.field.field_label for cp in minor_inspection_service.applicable_checkpoints(w["db"], tpl.id, v)]
        assert any(label.startswith("Check the connections for tightness") for label in labels) is (v == "IA0")


def test_major_and_equipment_untouched(w):
    db = w["db"]
    major = db.get(ChecksheetTemplate, w["major"].id)
    assert major.minor_inspection_equipment_id is None and major.is_active
    assert db.query(ChecksheetHeader).count() == 0
    assert db.query(TemplateField).filter_by(template_id=major.id).count() == 0
