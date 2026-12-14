"""M1-HR Pantograph: one common source for both technologies (migration 044).

Source: 'M1HR_Pantograph for Minor Schedule.pdf' (18 page images), transcribed ONCE in
scripts/data/minor_inspection/m1hr_pantograph_common_v1.json and materialised by
scripts/build_pantograph_migration.py into both technologies' physical slots (user decisions
2026-09-21):

  * D1  the PDF supersedes the 3_PHASE Schunk / FTRTIL LX3600 content of migration 032. The legacy
        templates 310-313 are RETIRED (inactive, rows kept) and the codes continue as version 2.
  * D11 all seven performas are alternatives of BOTH slots in BOTH technologies.
  * The requirement identity is the PHYSICAL SLOT (PT-1 / PT-2): 3_PHASE keeps equipment 87 / 88,
        CONVENTIONAL gains two slots after C118. Alternatives collapse within a slot; the slots never
        merge. 3_PHASE stays at 63 requirements per variant; CONVENTIONAL goes 12 -> 14.
  * D2  page-break schedules are inherited and marked 'inherited_from_previous_page_schedule'
        (Minel 19-26 are therefore IC). D3 IR01 rows 30-35 are held from runtime. D4 IR03's hidden
        serial 34 is inferred. D5 numbered sub-headings are groups. D6-D8 printed quirks are kept.
  * D9  HRPT: PT S.N. / Mfg. / PCU S.N.; High Speed: PT S.N. / Make / Type - optional instance fields.
  * Only the migration 041 LX3600 row-1 select is carried; every other result is text.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api import checksheet_template as template_api
from app.api import checksheet_template_applicability as applicability_api
from app.api import template_field as field_api
from app.api.integration import resolve_applicability
from app.database.database import get_db
from app.domain.minor_inspection_schedule import MINOR_RUNTIME_VARIANTS
from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_template import ChecksheetTemplate
from app.models.checksheet_template_applicability import ChecksheetTemplateApplicability
from app.models.equipment import Equipment
from app.models.minor_inspection import MinorInspectionEquipment, MinorInspectionInstanceField
from app.models.template_field import TemplateField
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
from app.services.checksheet_work_service import get_checksheet_work
from app.services.source_controlled_templates import SOURCE_CONTROLLED_MINOR_TEMPLATE
from tests.minor_inspection_fixtures import DATA, M1HR_JSON, seed_section
from tests.pantograph_fixtures import (
    AUDIT_JSON,
    LIBRARY_JSON,
    MIGRATION,
    PERFORMAS,
    SLOTS,
    SLOTS_JSON,
    apply_revision,
    load,
)
from tests.test_minor_inspection_m1hr import (  # noqa: F401 - fixtures reused deliberately
    VISIT,
    _active_visit,
    db,
    w,
)

BACKEND = Path(__file__).resolve().parents[1]
MINOR = MINOR_RUNTIME_VARIANTS
IC_ONLY = ("IA0", "IC", "IC0")
TECHS = ("3_PHASE", "CONVENTIONAL")
LOCO = {"3_PHASE": ("3PH", "WAP-7", "30476"), "CONVENTIONAL": ("CONV", "WAP-4", "22560")}
# Per performa: (source checkpoints, actionable, IA/IB-rendered, IC-rendered, family)
COUNTS = {
    "SCHUNK_WBL85HR": (36, 36, 33, 36, "HRPT"), "FTRTIL_LX3600": (36, 36, 25, 36, "HRPT"),
    "FTRTIL_LX3800": (36, 36, 25, 36, "HRPT"), "MERSEN_MPS_HR20": (29, 29, 25, 29, "HRPT"),
    "MINEL_HRP01_V5": (36, 36, 24, 36, "HRPT"), "HS_IR03_AM92": (45, 45, 37, 45, "HIGH_SPEED"),
    "HS_IR01_AM12": (44, 39, 37, 39, "HIGH_SPEED"),
}
VARIANT_LABELS = {
    "SCHUNK_WBL85HR": "Schunk - WBL 85 HR Make HRPT", "FTRTIL_LX3600": "FTRTIL LX3600 make HRPT",
    "FTRTIL_LX3800": "FTRTIL LX3800 make HRPT", "MERSEN_MPS_HR20": "MERSEN MPS HR20 make HRPT",
    "MINEL_HRP01_V5": "MINEL HRP01 - V5 make HRPT",
    "HS_IR03_AM92": "IR03, AM92 & of Similar Design make Pantograph",
    "HS_IR01_AM12": "IR01, AM12 & of Similar Design make Pantograph",
}


def _library():
    return load()[0]


def _raw(performa):
    return _library()["performas"][performa]["raw"]


def _results(performa):
    return [c for c in _library()["performas"][performa]["checkpoints"] if not c["is_group"]]


def _by_sr(performa):
    return [c for c in _raw(performa) if c.get("kind") != "group"]


# ============================================================================== fixtures ==

@pytest.fixture()
def pw(w):
    """Production shape before 044 (3_PHASE M1-HR incl. legacy PT, CONVENTIONAL M1-HR from 042, a Major
    M1-HR template), then migration 044 applied. Snapshots of the pre-044 state are kept for comparison."""
    db = w["db"]
    seed_section(db, DATA / "m1hr_conventional_v1.json", w["m1"].id, "M1-HR", "MINSP-M1HR-CONV",
                 technology="CONVENTIONAL", stage_configuration_row=False)
    major_eq = Equipment(equipment_code="HRPT-MAJ", equipment_name="HR Pantograph (Major)", is_active=True)
    db.add(major_eq)
    db.flush()
    major = ChecksheetTemplate(template_code="M1-MAJOR-HRPT", version=1, equipment_id=major_eq.id,
                               section_id=w["m1"].id, technology="3_PHASE", is_active=True,
                               template_name="Checksheet for HR Pantograph Overhauling")
    db.add(major)
    db.flush()
    db.add(TemplateField(template_id=major.id, field_key="major_1", field_label="Major pantograph row",
                         field_type="text", display_order=1, required=True, page_number=1, is_active=True))
    db.commit()

    def snapshot():
        rows = {}
        for t in db.query(ChecksheetTemplate).all():
            rows[t.id] = (t.template_code, t.version, t.is_active, t.template_name,
                          tuple(sorted((f.id, f.field_label, f.field_type, f.options, f.standard_value)
                                       for f in t.fields)))
        return rows

    slot_ids_before = {e.technology + ":" + e.source_code: e.id
                       for e in db.query(MinorInspectionEquipment).filter(
                           MinorInspectionEquipment.source_code.like("HRPT_PT_%")).all()}
    legacy = [t for t in db.query(ChecksheetTemplate).filter(ChecksheetTemplate.is_active.is_(True),
                                                             ChecksheetTemplate.template_code.like("%HRPT_PT_%")).all()]
    resolved_before = {tech: _resolve(db, tech, "IB") for tech in TECHS}
    before = snapshot()
    revision = apply_revision(db, w["m1"].id)
    return {**w, "revision": revision, "before": before, "snapshot": snapshot, "major": major,
            "legacy_ids": sorted(t.id for t in legacy), "slot_ids_before": slot_ids_before,
            "resolved_before": resolved_before}


def _resolve(db, tech, variant):
    return resolve_applicability(loco_type=LOCO[tech][1], schedule_family="MINOR", schedule_variant=variant,
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=db)


def _tpl(pw, tech, slot, performa):
    return pw["revision"]["templates"][(tech, slot, performa)]


def _slot(pw, tech, slot):
    return pw["revision"]["slots"][tech][slot]


def _answers(db, tpl, variant):
    out = []
    for cp in minor_inspection_service.applicable_checkpoints(db, tpl.id, variant):
        f = cp.field
        if f.field_type == "group":
            continue
        value = f.options.split(", ")[0] if f.field_type == "select" else "Done"
        out.append(ChecksheetFieldValue(field_id=f.id, value=value))
    return out


def _create(pw, tech, tpl, variant, visit, submit=True, values=None):
    db = pw["db"]
    payload = ChecksheetHeaderCreate(
        locomotive_id=pw["locos"][LOCO[tech][0]].id, section_id=tpl.section_id, template_id=tpl.id,
        work_type=variant, values=_answers(db, tpl, variant) if values is None else values,
        shed_visit_id=visit, schedule_family="MINOR", schedule_variant=variant,
        workflow_stage_type="SCHEDULE_INSPECTION")
    created = create_checksheet(db, payload, pw["users"]["m1"])
    if submit:
        change_checksheet_status(db, created["id"], ChecksheetStatusUpdate(status=ChecksheetStatus.SUBMITTED),
                                 pw["users"]["m1"])
    return created


def _pantograph_items(pw, monkeypatch, tech, variant="IB"):
    _active_visit(monkeypatch, variant, loco=LOCO[tech][2])
    work = get_checksheet_work(pw["db"], VISIT, pw["users"]["m1"])
    return [i for i in work.inspection_items if (i.minor_inspection_equipment_code or "").startswith("HRPT_PT_")]


def _client(pw):
    app = FastAPI()
    for router in (template_api.router, field_api.router, applicability_api.router):
        app.include_router(router)
    app.dependency_overrides[get_db] = lambda: pw["db"]
    app.dependency_overrides[get_current_user] = lambda: pw["users"]["admin"]
    app.dependency_overrides[require_admin] = lambda: pw["users"]["admin"]
    return TestClient(app)


# ================================================================ 1-2. the seven performas ==

def test_1_exactly_seven_distinct_pantograph_types():
    library = _library()

    assert tuple(library["performas"]) == PERFORMAS
    assert {k: p["variant"] for k, p in library["performas"].items()} == VARIANT_LABELS
    assert len({p["variant"] for p in library["performas"].values()}) == 7


def test_2_the_minel_duplicate_scan_collapses_to_one_source_performa():
    library = _library()
    minel = [k for k, p in library["performas"].items() if "MINEL" in p["variant"].upper()]

    assert minel == ["MINEL_HRP01_V5"]
    assert library["performas"]["MINEL_HRP01_V5"]["pages"] == [9, 10]
    assert library["performas"]["MINEL_HRP01_V5"]["duplicate_scan_pages"] == [17, 18]
    flag = next(a for a in library["ambiguities"] if a["id"] == "PANTO-MINEL-DUPLICATE-SCAN")
    assert "Handwritten ticks/underline excluded from transcription" in flag["text"]


@pytest.mark.parametrize("performa", PERFORMAS)
def test_source_and_actionable_counts_per_performa(performa):
    source, actionable, ia_ib, ic, family = COUNTS[performa]
    p = _library()["performas"][performa]
    results = [c for c in p["checkpoints"] if not c["is_group"]]
    held = [h for h in p["held"] if not h["is_group"]]

    assert (len(results) + len(held), len(results)) == (source, actionable)
    assert sum(1 for c in results if "IA" in c["variants"]) == ia_ib
    assert sum(1 for c in results if "IC" in c["variants"]) == ic
    assert p["family"] == family


def test_the_audit_totals_match_the_source():
    audit = json.loads(AUDIT_JSON.read_text())

    assert audit["totals"]["source_checkpoints"] == 262
    assert audit["totals"]["actionable_checkpoints"] == 257
    assert audit["totals"]["held_checkpoints"] == 5
    assert audit["totals"]["templates_created"] == 28
    assert audit["totals"]["templates_retired"] == 4
    assert audit["totals"]["ui_select_controls"] == 1


# ==================================================== 3-6. requirement identity and counts ==

@pytest.mark.parametrize("tech", TECHS)
@pytest.mark.parametrize("variant", MINOR)
def test_3_and_4_pt1_and_pt2_are_two_requirements_each_offering_seven_performas(pw, tech, variant):
    items = [i for i in _resolve(pw["db"], tech, variant) if i.minor_inspection_equipment_code in SLOTS]

    assert len(items) == 14                                          # 2 slots x 7 performas
    by_slot = {}
    for i in items:
        by_slot.setdefault(i.minor_inspection_equipment_id, []).append(i.minor_inspection_performa_variant)
    assert len(by_slot) == 2                                         # two physical requirements
    assert all(sorted(v) == sorted(VARIANT_LABELS.values()) for v in by_slot.values())
    assert {i.minor_inspection_equipment_label for i in items} == {"Pantograph PT-1", "Pantograph PT-2"}


def test_5_the_3_phase_m1hr_requirement_count_is_unchanged(pw):
    before = pw["resolved_before"]["3_PHASE"]
    after = _resolve(pw["db"], "3_PHASE", "IB")

    assert len({i.minor_inspection_equipment_id for i in before}) == 16
    assert len({i.minor_inspection_equipment_id for i in after}) == 16
    assert len(before) == 18 and len(after) == 28                    # rows grow, requirements do not


def test_6_conventional_gains_exactly_the_two_pantograph_slots(pw):
    before = pw["resolved_before"]["CONVENTIONAL"]
    after = _resolve(pw["db"], "CONVENTIONAL", "IB")

    assert len({i.minor_inspection_equipment_id for i in before}) == 12
    assert len({i.minor_inspection_equipment_id for i in after}) == 14
    new = {i.minor_inspection_equipment_code for i in after} - {i.minor_inspection_equipment_code for i in before}
    assert new == {"HRPT_PT_1", "HRPT_PT_2"}
    slots = sorted((e.display_order, e.source_code, e.name) for e in pw["revision"]["slots"]["CONVENTIONAL"].values())
    assert slots == [(13, "HRPT_PT_1", "Pantograph PT-1"), (14, "HRPT_PT_2", "Pantograph PT-2")]


def test_37_the_3_phase_requirement_identity_ids_are_unchanged(pw):
    db = pw["db"]
    after = {e.technology + ":" + e.source_code: e.id for e in db.query(MinorInspectionEquipment).filter(
        MinorInspectionEquipment.source_code.like("HRPT_PT_%")).all()}

    assert {k: v for k, v in after.items() if k.startswith("3_PHASE")} == pw["slot_ids_before"]
    assert {e.name for e in pw["revision"]["slots"]["3_PHASE"].values()} == {"Pantograph PT-1", "Pantograph PT-2"}


# ============================================ 7-10. independent selection per physical slot ==

@pytest.mark.parametrize("tech", TECHS)
def test_7_pt1_and_pt2_can_carry_different_types(pw, tech):
    a = _create(pw, tech, _tpl(pw, tech, "HRPT_PT_1", "FTRTIL_LX3600"), "IB", VISIT)
    b = _create(pw, tech, _tpl(pw, tech, "HRPT_PT_2", "SCHUNK_WBL85HR"), "IB", VISIT)

    heads = {h.id: h for h in pw["db"].query(ChecksheetHeader).all()}
    assert heads[a["id"]].template.minor_inspection_performa_variant == "FTRTIL LX3600 make HRPT"
    assert heads[b["id"]].template.minor_inspection_performa_variant == "Schunk - WBL 85 HR Make HRPT"
    assert heads[a["id"]].minor_inspection_equipment_id != heads[b["id"]].minor_inspection_equipment_id


@pytest.mark.parametrize("tech", TECHS)
def test_8_submitting_pt1_never_satisfies_pt2(pw, monkeypatch, tech):
    _create(pw, tech, _tpl(pw, tech, "HRPT_PT_1", "HS_IR03_AM92"), "IB", VISIT)

    items = _pantograph_items(pw, monkeypatch, tech)

    assert {i.minor_inspection_equipment_code for i in items} == {"HRPT_PT_2"}
    assert len(items) == 7                                           # PT-2 still offers every type


@pytest.mark.parametrize("tech", TECHS)
def test_9_a_chosen_type_excludes_the_other_six_for_that_slot(pw, monkeypatch, tech):
    """Once a type is opened (a server DRAFT exists) only that type is offered for the slot, and a
    second type for the same slot is refused - the database allows one instance per slot."""
    _create(pw, tech, _tpl(pw, tech, "HRPT_PT_1", "MINEL_HRP01_V5"), "IB", VISIT, submit=False)

    items = _pantograph_items(pw, monkeypatch, tech)
    pt1 = [i for i in items if i.minor_inspection_equipment_code == "HRPT_PT_1"]
    assert [i.minor_inspection_performa_variant for i in pt1] == ["MINEL HRP01 - V5 make HRPT"]
    assert pt1[0].existing_status == "DRAFT"
    assert len([i for i in items if i.minor_inspection_equipment_code == "HRPT_PT_2"]) == 7

    with pytest.raises(HTTPException) as exc:
        _create(pw, tech, _tpl(pw, tech, "HRPT_PT_1", "SCHUNK_WBL85HR"), "IB", VISIT)
    assert exc.value.status_code == 409


def test_10_all_seven_types_are_available_to_both_technologies(pw):
    for tech in TECHS:
        for slot in SLOTS:
            active = (pw["db"].query(ChecksheetTemplate)
                      .filter_by(minor_inspection_equipment_id=_slot(pw, tech, slot).id, is_active=True).all())
            assert sorted(t.minor_inspection_performa_variant for t in active) == sorted(VARIANT_LABELS.values()), (tech, slot)


# ======================================================== 11-14. the 3_PHASE revision ==

def test_11_the_revised_schunk_and_lx3600_differ_from_the_legacy_as_expected():
    legacy = json.loads(M1HR_JSON.read_text())["performas"]
    for key in ("SCHUNK_WBL85HR", "FTRTIL_LX3600"):
        old = [c for c in legacy[key]["checkpoints"] if c.get("kind") != "group"]
        new = _by_sr(key)
        assert (len(old), len(new)) == (32, 36), key
        old_text, new_text = {c["activity"] for c in old}, {c["activity"] for c in new}
        # The Pantograph insulator block is new on both.
        assert "Check the Foot insulator (Pantograph insulator) for crack & flashing." in new_text - old_text
        # The roof wording changed.
        assert "Check the insulator (Pantograph insulator, Line insulator) for crack & flashing." in old_text - new_text
        assert "Check the insulator (Line insulator) for crack & flashing." in new_text - old_text
        assert any("Vim powder" in a for a in old_text) and not any("Vim powder" in a for a in new_text)
    old17 = next(c for c in legacy["SCHUNK_WBL85HR"]["checkpoints"] if c.get("sr") == "17")
    new17 = next(c for c in _by_sr("SCHUNK_WBL85HR") if c.get("sr") == "17")
    assert (old17["standard"], new17["standard"]) == ("4.3 to 4.7 Kg/cm2", "0.4 - 0.6 kg/cm2 above the PRV pressure")


def test_12_the_four_legacy_3_phase_templates_are_inactive(pw):
    db = pw["db"]
    retired = [db.get(ChecksheetTemplate, i) for i in pw["legacy_ids"]]

    assert len(retired) == 4
    assert all(not t.is_active for t in retired)
    assert all(not a.is_active for t in retired for a in db.query(ChecksheetTemplateApplicability).filter_by(template_id=t.id))
    assert all(t.version == 1 for t in retired)


def test_13_legacy_records_and_their_history_are_preserved(pw):
    db = pw["db"]
    for tid in pw["legacy_ids"]:
        code, version, _active, name, fields = pw["before"][tid]
        t = db.get(ChecksheetTemplate, tid)
        assert (t.template_code, t.version, t.template_name) == (code, version, name)
        assert tuple(sorted((f.id, f.field_label, f.field_type, f.options, f.standard_value) for f in t.fields)) == fields


def test_14_there_are_exactly_28_new_active_pantograph_templates(pw):
    templates = pw["revision"]["templates"]
    active = (pw["db"].query(ChecksheetTemplate)
              .filter(ChecksheetTemplate.is_active.is_(True), ChecksheetTemplate.template_code.like("%HRPT_PT_%")).all())

    assert len(templates) == 28 and len(active) == 28
    assert {t.id for t in active} == {t.id for t in templates.values()}
    v2 = sorted(t.template_code for t in active if t.version == 2)
    assert v2 == sorted(f"MINSP-M1HR-3PH-{s}-{p}" for s in SLOTS for p in ("FTRTIL_LX3600", "SCHUNK_WBL85HR"))


# ================================================= 15, 16, 34. source-controlled everywhere ==

def test_15_every_generated_pantograph_template_is_source_controlled(pw):
    for t in pw["revision"]["templates"].values():
        assert t.minor_inspection_equipment_id is not None and t.equipment_id is None
        assert t.is_source_controlled is True


def test_34_new_pantograph_templates_are_admin_editable_not_locked(pw):
    """Source-generated is provenance, not a lock (test_source_generated_template_authoring.py)."""
    from tests.minor_inspection_fixtures import assert_source_generated_and_admin_managed
    tpl = _tpl(pw, "CONVENTIONAL", "HRPT_PT_1", "HS_IR03_AM92")
    assert assert_source_generated_and_admin_managed(pw["db"], [tpl]) == 1


def test_16_pantograph_requirements_stay_fillable(pw):
    from app.services.minor_template_authoring import empty_minor_requirements
    for t in pw["revision"]["templates"].values():
        assert empty_minor_requirements(pw["db"], t.id) == []


# ================================================================ 17-23. source provenance ==

def test_17_page_break_schedules_carry_their_own_provenance():
    approved = {"SCHUNK_WBL85HR": ([str(n) for n in range(19, 24)], "IA/IB/IC"),
                "FTRTIL_LX3600": ([str(n) for n in range(19, 27)], "IC"),
                "FTRTIL_LX3800": ([str(n) for n in range(21, 28)], "IC"),
                "MERSEN_MPS_HR20": (["19"], "IC"),
                "MINEL_HRP01_V5": ([str(n) for n in range(19, 27)], "IC")}
    for performa, (serials, label) in approved.items():
        rows = [c for c in _by_sr(performa) if c.get("applicability_source") == "inherited_from_previous_page_schedule"]
        assert [c["sr"] for c in rows] == serials, performa
        assert {c["sch"] for c in rows} == {label}, performa
    # A merged cell on the same page is a different provenance, never confused with a page break.
    merged = [c for c in _by_sr("SCHUNK_WBL85HR") if c.get("applicability_source") == "printed_on_merged_cell_above"]
    assert "2" in [c["sr"] for c in merged] and "19" not in [c["sr"] for c in merged]


def test_17_the_rule_applied_beyond_the_listed_rows_is_disclosed():
    """The approved rule also covers High Speed page breaks; they are recorded, not silently applied."""
    audit = {p["performa"]: p for p in json.loads(AUDIT_JSON.read_text())["performas"]}
    assert audit["HS_IR03_AM92"]["page_break_inherited_rows"] == ["13"] + [str(n) for n in range(15, 30)] + ["34", "35", "37"]
    assert audit["HS_IR01_AM12"]["page_break_inherited_rows"] == ["12", "13"] + [str(n) for n in range(15, 30)]
    flag = next(a for a in json.loads(LIBRARY_JSON.read_text())["ambiguities"] if a["id"] == "PANTO-PAGE-BREAK-SCHEDULES")
    assert "IR03 13, 15-29" in flag["text"] and "IR01 12, 13, 15-29" in flag["text"]


def test_18_minel_rows_19_to_26_are_ic_including_the_insulator_rows():
    rows = {c["sr"]: c for c in _by_sr("MINEL_HRP01_V5")}
    for n in range(19, 27):
        assert rows[str(n)]["sch"] == "IC", n
    assert rows["23"]["activity"] == "Check the Foot insulator (Pantograph insulator) for crack & flashing."
    materialized = {c.get("sr"): c for c in _results("MINEL_HRP01_V5")}
    assert materialized["23"]["variants"] == ("IA0", "IC", "IC0")
    # ...while the same row is IA/IB/IC on every other HRPT performa.
    for other in ("SCHUNK_WBL85HR", "FTRTIL_LX3600", "FTRTIL_LX3800", "MERSEN_MPS_HR20"):
        foot = next(c for c in _results(other) if c["activity"].startswith("Check the Foot insulator"))
        assert len(foot["variants"]) == 5, other


def test_19_ir01_rows_30_to_35_are_held_and_never_rendered(pw):
    p = _library()["performas"]["HS_IR01_AM12"]
    held = [(h.get("sr"), h["is_group"]) for h in p["held"]]
    assert held == [("30", False), ("31", False), ("32", False), ("33", True), ("34", False), ("35", False)]
    assert all(h["held_reason"] == "Schedule/S.No. cells obscured in authoritative scan; applicability cannot be verified."
               for h in p["held"])
    held_text = {h["activity"] for h in p["held"]}
    for tech in TECHS:
        tpl = _tpl(pw, tech, "HRPT_PT_1", "HS_IR01_AM12")
        assert not held_text & {f.field_label for f in tpl.fields}, tech          # never seeded
        for v in MINOR:
            rendered = get_template_detail(pw["db"], tpl.id, schedule_variant=v)["fields"]
            assert not held_text & {f["field_label"] for f in rendered}, (tech, v)
            assert minor_inspection_service.result_checkpoint_count(pw["db"], tpl.id, v) == (39 if v in IC_ONLY else 37)


def test_20_ir03_serial_34_is_recorded_as_inferred():
    row = next(c for c in _by_sr("HS_IR03_AM92") if c.get("sr") == "34")
    assert row["serial_source"] == "inferred_from_sequence_continuity"
    assert row["activity"].startswith("If motor is giving abnormal sound")
    printed = [c for c in _by_sr("HS_IR03_AM92") if c.get("serial_source")]
    assert [c["sr"] for c in printed] == ["34"]                      # nothing else claims to be inferred


def test_21_schunk_prints_serial_33_twice_and_no_32():
    serials = [c.get("sr") for c in _by_sr("SCHUNK_WBL85HR")]
    assert serials.count("33") == 2 and "32" not in serials
    assert serials[26:] == ["27", "28", "29", "30", "31", "33", "33", "34", "35", "36"]
    flag = next(a for a in json.loads(LIBRARY_JSON.read_text())["ambiguities"] if a["id"] == "PANTO-SCHUNK-SERIAL-33")
    assert "33 twice" in flag["text"] and "no 32" in flag["text"]


def test_22_lx3600_keeps_its_unnumbered_ord_row():
    rows = _by_sr("FTRTIL_LX3600")
    ord_row = next(c for c in rows if c["activity"] == "Functional inspection of ORD.")
    assert ord_row["sr"] is None
    assert [c.get("sr") for c in rows][:6] == ["1", "2", "3", "4", None, "5"]
    lx3800 = next(c for c in _by_sr("FTRTIL_LX3800") if c["activity"] == "Functional inspection of ORD.")
    assert lx3800["sr"] == "5"


def test_23_lx3800_row_3_is_kept_truncated_exactly_as_printed():
    row = next(c for c in _by_sr("FTRTIL_LX3800") if c.get("sr") == "3")
    assert row["activity"] == ("Perform the visual inspection of flexible connection. Change flexible connection in "
                               "case more than 5% of wire")
    lx3600 = next(c for c in _by_sr("FTRTIL_LX3600") if c.get("sr") == "3")
    assert lx3600["activity"].endswith("of wire strains are broken.")


def test_numbered_sub_headings_are_groups_that_keep_their_serial_and_never_answer():
    expected = {"FTRTIL_LX3600": [("17", "Perform the cleaning and Lubrication.")],
                "FTRTIL_LX3800": [("18", "Perform the cleaning and Lubrication.")],
                "HS_IR03_AM92": [("14", "Metallised carbon strip"), ("33", "Servo motor"),
                                 ("36", "Red Dye penetration testing")],
                "HS_IR01_AM12": [("14", "Metallised carbon strip")]}
    for performa, headings in expected.items():
        groups = [(c.get("sr"), c["activity"]) for c in _library()["performas"][performa]["checkpoints"]
                  if c["is_group"] and c.get("sr")]
        assert groups == headings, performa


# ============================================================== 24-26. fields and controls ==

def test_24_instance_fields_follow_the_performa_family(pw):
    for (tech, slot, performa), tpl in pw["revision"]["templates"].items():
        meta = sorted(pw["db"].query(MinorInspectionInstanceField).filter_by(template_id=tpl.id).all(),
                      key=lambda m: m.display_order)
        labels = [pw["db"].get(TemplateField, m.template_field_id).field_label for m in meta]
        expected = (["PT S.N.", "PT Mfg.", "PCU S.N."] if COUNTS[performa][4] == "HRPT"
                    else ["PT S.N.", "PT Make", "PT Type"])
        assert labels == expected, (tech, slot, performa)
        assert all(not pw["db"].get(TemplateField, m.template_field_id).required for m in meta)


def test_25_the_revised_lx3600_now_carries_pcu_sn(pw):
    legacy = json.loads(M1HR_JSON.read_text())["performas"]["FTRTIL_LX3600"]["instance_fields"]
    assert "PCU S.N." not in [f["label"] for f in legacy]
    tpl = _tpl(pw, "3_PHASE", "HRPT_PT_1", "FTRTIL_LX3600")
    assert "PCU S.N." in {f.field_label for f in tpl.fields}


def test_26_measurement_standards_never_become_selects(pw):
    selects = []
    for (tech, slot, performa), tpl in pw["revision"]["templates"].items():
        for f in tpl.fields:
            if f.standard_value and any(ch.isdigit() for ch in f.standard_value):
                assert f.field_type == "text", (performa, f.field_label, f.standard_value)
            if f.field_type == "select":
                selects.append((performa, f.display_order, f.options))
    # The only control is the carried-over migration 041 LX3600 row 1, on each of its four templates.
    assert selects == [("FTRTIL_LX3600", 1, "No crack/No flashing, Crack/Flashing")] * 4


def test_the_carried_lx3600_control_still_matches_its_printed_row():
    row1 = _by_sr("FTRTIL_LX3600")[0]
    legacy = json.loads(M1HR_JSON.read_text())["performas"]["FTRTIL_LX3600"]["checkpoints"][0]
    assert (row1["activity"], row1["standard"]) == (legacy["activity"], legacy["standard"])
    assert row1["ui"]["options"] == legacy["ui"]["options"]
    assert row1["ui"]["options"][0] == row1["standard"]


# ============================================================ 33. every actionable performa ==

def test_33_every_performa_on_every_slot_creates_saves_and_submits_on_every_variant(pw):
    db, visit, done = pw["db"], 5000, 0
    for (tech, slot, performa), tpl in sorted(pw["revision"]["templates"].items()):
        for variant in MINOR:
            visit += 1
            created = _create(pw, tech, tpl, variant, visit)
            head = db.get(ChecksheetHeader, created["id"])
            assert head.status == ChecksheetStatus.SUBMITTED.value
            assert len(head.values) == (COUNTS[performa][3] if variant in IC_ONLY else COUNTS[performa][2])
            done += 1
    assert done == 28 * 5


# ==================================================================== 35, 36. untouched ==

def test_35_every_non_pantograph_m1hr_template_is_unchanged(pw):
    after = pw["snapshot"]()
    retired, new = set(pw["legacy_ids"]), {t.id for t in pw["revision"]["templates"].values()}
    for tid, row in pw["before"].items():
        if tid in retired:
            continue
        assert after[tid] == row, tid
    assert set(after) - set(pw["before"]) == new


def test_36_major_m1hr_is_unchanged_and_never_a_pantograph_alternative(pw):
    major = pw["db"].get(ChecksheetTemplate, pw["major"].id)
    assert major.is_active and major.minor_inspection_equipment_id is None
    assert [f.field_label for f in major.fields] == ["Major pantograph row"]
    for tech in TECHS:
        assert major.id not in {i.template_id for i in _resolve(pw["db"], tech, "IB")}


# ============================================================= the migration and generator ==

def test_migration_044_is_exactly_the_generator_output(tmp_path):
    out, aud = tmp_path / MIGRATION.name, tmp_path / "a.json"
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_pantograph_migration.py"),
                    "--library", str(LIBRARY_JSON), "--slots", str(SLOTS_JSON),
                    "--migration", str(out), "--audit", str(aud)], check=True, cwd=BACKEND)

    assert out.read_text() == MIGRATION.read_text()
    assert aud.read_text() == AUDIT_JSON.read_text()


def test_migration_044_only_ever_changes_the_documented_existing_rows():
    body = MIGRATION.read_text()

    assert not re.search(r"\bDELETE\s+FROM\b", body) and not re.search(r"\bTRUNCATE\b", body)
    assert "setval" not in body
    assert all("ON COMMIT DROP" in line for line in body.splitlines() if re.search(r"\bDROP\b", line))
    updates = [line.strip() for line in body.splitlines() if re.match(r"\s*UPDATE\b", line)]
    assert updates == [
        "UPDATE minor_inspection_equipment SET name = 'Pantograph PT-1' WHERE id = 87 AND name = 'HR Pantograph PT-1';",
        "UPDATE minor_inspection_equipment SET name = 'Pantograph PT-2' WHERE id = 88 AND name = 'HR Pantograph PT-2';",
        "UPDATE checksheet_templates SET is_active = FALSE WHERE id IN (310, 311, 312, 313) AND is_active;",
        "UPDATE checksheet_template_applicability SET is_active = FALSE WHERE template_id IN (310, 311, 312, 313) AND is_active;",
        "UPDATE template_fields child SET parent_field_id = parent.id",
    ]
    assert "minor_inspection_stage_configuration (" not in body and "INSERT INTO checksheet_header" not in body


def test_migration_044_is_guarded_and_refuses_a_second_run():
    body = MIGRATION.read_text()

    assert "equipment 87 is no longer named HR Pantograph PT-1 - 044 already applied or state changed" in body
    assert "is not the active template this revision supersedes" in body
    assert "Pantograph checksheets exist (%) - this revision assumes none" in body
    assert "already exists - 044 already applied?" in body
    assert "Pantograph template (code, version) targets already exist" in body
    for guard in ("a pre-existing template field changed", "other minor equipment changed",
                  "another template changed", "other applicability changed", "recorded answers changed",
                  "stage configuration changed", "TB/TA applicability changed"):
        assert guard in body, guard
    assert body.count("BEGIN;") == 1 and body.rstrip().endswith("COMMIT;")


def test_an_include_can_never_override_the_shared_text():
    library, _slots, _built = load()
    rows = [{"include": "HRPT_ROOF_AND_ROOF_BAR", "rows": [{"sr": "1", "sch": "IC", "page": 1, "activity": "x"}] * 7}]
    from tests.pantograph_fixtures import panto
    with pytest.raises(SystemExit):
        panto.expand_includes(rows, library["blocks"], "TEST")


def test_the_legacy_3_phase_source_and_existing_seeds_are_untouched(tmp_path):
    for name, code, prefix, num in (("m1hr_3phase", "M1-HR", "MINSP-M1HR-3PH", "032"),
                                    ("m1hr_conventional", "M1-HR", "MINSP-M1HR-CONV", "042")):
        migration = next((BACKEND / "migrations").glob(f"{num}_*.sql"))
        out = tmp_path / migration.name
        extra = ["--no-stage-configuration-row", "--verify-technology-scoped"] if num == "042" else []
        subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                        str(DATA / f"{name}_v1.json"), "--section-code", code, "--template-prefix", prefix,
                        *extra, "--migration", str(out), "--audit", str(tmp_path / f"{name}.json")],
                       check=True, cwd=BACKEND)
        assert out.read_text() == migration.read_text(), name
