"""M35-Aux, M35-CP and M35-TM 3_PHASE Minor Schedule Inspection (migrations 033-035).

Source: M35-Aux.pdf, M35-CP.pdf, M35TM.pdf - one page each, transcribed in
scripts/data/minor_inspection/m35{aux,cp,tm}_3phase_v1.json. User decisions (2026-09-17):
  * M35-Aux: five printed-letter slots A-E (E = "EARTHING POINTS", its single printed row); blank Sch.
    cells follow the merged cell above.
  * M35-CP: one "Compressor" slot; the performa prints no Standard column, so none is seeded; row "1."
    and item "3." are non-editable headings; item 3's printed reading table gives three required,
    unnumbered reading rows (CPA, CP-1, CP-2). The Hindi performa is labelled with the user-approved
    English translation; the exact Hindi is kept in activity_original and the audit mapping only.
  * M35-TM: exactly two slots, "TM 1, 2 & 3" and "TM 4, 5 & 6", generated from ONE shared definition;
    "TRACTION MOTOR" and "TMDDS" are non-editable group headings.
"""

import re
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
from app.models.checksheet_value import ChecksheetValue  # noqa: F401
from app.models.digital_signature import DigitalSignature  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.locomotive import Locomotive
from app.models.minor_inspection import MinorInspectionCheckpoint, MinorInspectionEquipment
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap  # noqa: F401
from app.models.template_field import TemplateField
from app.models.user import User
from app.models.user_session import UserSession  # noqa: F401
from app.schemas.checksheet_header import ChecksheetHeaderCreate
from app.services import minor_inspection_service
from app.services import operations_dashboard_client as client_module
from app.services.checksheet_service import create_checksheet
from app.services.checksheet_template_service import get_template_detail
from app.services.checksheet_work_service import get_checksheet_work
from tests.minor_inspection_fixtures import DATA, generator, seed_section

BACKEND = Path(__file__).resolve().parents[1]
MINOR = ("IA", "IA0", "IB", "IC", "IC0")
ALL, IC_ONLY = MINOR, ("IA0", "IC", "IC0")
VISIT = 41
AUX_JSON, CP_JSON, TM_JSON = (DATA / f"{n}_3phase_v1.json" for n in ("m35aux", "m35cp", "m35tm"))
SECTIONS = {
    "M35-Aux": (AUX_JSON, "MINSP-M35AUX-3PH", "033_seed_m35aux_3phase_minor_inspection.sql"),
    "M35-CP": (CP_JSON, "MINSP-M35CP-3PH", "034_seed_m35cp_3phase_minor_inspection.sql"),
    "M35-TM": (TM_JSON, "MINSP-M35TM-3PH", "035_seed_m35tm_3phase_minor_inspection.sql"),
}
# Every handwritten entry on the three scans - none may reach a label, Standard or default.
HANDWRITING = ["41688", "Tighd", "cleaned", "No damage", "No crack", "Enshred", "checked", "Bharat", "Solanki",
               "found ok", "found Normal", "oil checked", "WAG-9", "RAKESH", "JITENDRA", "Not fitted", "N/A",
               "No oil ingress", "No water ingress", "Tightness Normal", "Not rubbing", "Ensured tightness",
               "Earthing Normal", "Normal Condition", "MPT Normal", "No damage found", "tightness OK",
               "greasing done", "Cleaned & condition normal", "Bellow plate welding", "12/08/26", "19.8.26"]


def _load(path):
    return generator.load(path)


def _results(perf):
    return [c for c in perf["checkpoints"] if not c["is_group"]]


def _perf(data, code):
    return next(e for e in data["equipment"] if e["code"] == code)["performas"][0]


# ======================================================================= TRANSCRIPTION ==

def test_m35_aux_has_exactly_five_lettered_equipment_in_printed_order():
    data = _load(AUX_JSON)
    assert [(e["code"], e["name"], e["code_is_printed"]) for e in data["equipment"]] == [
        ("A", "CPA + MCPA", True), ("B", "OIL CIRCULATING PUMPS (SR & TFP)", True), ("C", "AUXILIARY MOTOR", True),
        ("D", "OIL COOLING UNIT RADIATOR", True), ("E", "EARTHING POINTS", True)]
    assert [len(_results(e["performas"][0])) for e in data["equipment"]] == [2, 3, 11, 2, 1]
    assert all(not c["is_group"] for e in data["equipment"] for c in e["performas"][0]["checkpoints"])


def test_m35_aux_serials_standards_and_merged_schedule_cells():
    data = _load(AUX_JSON)
    expected = {
        "A": [("1", "Cleaned and ensured", ALL), ("2", "Tight", ALL)],
        "B": [("1", "Normal", ALL), ("2", "Normal", IC_ONLY), ("3", "Checked", IC_ONLY)],
        "C": [(str(n), s, ALL) for n, s in zip(range(1, 10), [
            "No damage", "Normal & Tight", "Ensured", "Normal", "Ensured", "Normal", "No crack", "Ensured", "Checked"])]
             + [("10", "Checked", IC_ONLY), ("11", "Done", IC_ONLY)],
        "D": [("1", "Checked", ALL), ("2", "Tight", ALL)],
        "E": [("E", "Ensured", ALL)],
    }
    for code, rows in expected.items():
        assert [(c["sr"], c["standard"], c["variants"]) for c in _results(_perf(data, code))] == rows, code
    # C8 follows the printed merged cell, not its "(in every 6 month)" wording.
    c8 = _results(_perf(data, "C"))[7]
    assert "(in every 6 month)" in c8["activity"] and c8["variants"] == ALL


def test_m35_aux_e_is_its_own_slot_and_never_part_of_c():
    data = _load(AUX_JSON)
    (e,) = _results(_perf(data, "E"))
    assert e["activity"] == "Check all earthing points located on equipments (Auxiliary motors) are proper."
    assert (e["standard"], e["sch"], e["variants"]) == ("Ensured", "IA/IB /IC", ALL)
    assert all("earthing points" not in c["activity"] for c in _results(_perf(data, "C")))


CP_ENGLISH = [
    ("1.", "Air Supply: - Main Compressor (Ref: -SMI/,0296 Rev.'0' Dt. 02.09.16)"),
    ("1.1", "Check the compressor for external damage/ abnormal sound/ proper functioning. If required, also repair the CP and intercooler safety valve."),
    ("1.2", "Check the compressor support bracket thoroughly. Check for crack on the surface of the AVM or deformation in the flexible rubber mount. There should be no gap between the rubber mount and the re-bound nut; if there is a gap between the rubber mount and the rebound/ nyloc nut, it indicates that the rubber has taken a permanent set, replace the mount.(SMI 242Rev 3)"),
    ("1.3", "Visually inspect the various interconnected pipelines of the compressors and their associated clamps for soundness and air leakage."),
    ("1.4", "Clean the intercooler/after-cooler assembly. Drain the intercooler/after-cooler assembly. Ensure cleaning of the input air filter and breather assembly."),
    ("1.5", "Ensure the integrity of the various safety guards of the compressor (CP intercooler safety plate, CP drain cock safety cover). Ensure that two long slings of 8 mm diameter are provided at the compressor and motor ends. (SMI 242 Rev 3)"),
    ("1.6", "Check the coupling between the compressor and motor. Check the compressor fan blade for damage."),
    ("1.7", "Ensure, by a locally manufactured gauge, that there is a minimum gap of 116 mm between the CP leg and the bogie leg. (MS 484 REV.0)"),
    ("1.8", "CP timing should be within the limit. Carry out overhauling of the LP and HP valves as required. (CP time- MR 0-10 kg/cm², without air dryer- 7 minutes. (RDSO/TC/0113 (Rev.'0') Dt. 29.03.12.)"),
    ("1.9", "Ensure RDPT of the underslung compressor legs."),
    ("2.1", "Auxiliary Compressor (CPA): - Clean the CPA from outside. Clean the suction air filter. Check the tightness of all nuts, bolts and foundation bolts."),
    ("2.2", "Measure and record the time and pressure of the auxiliary compressor."),
    ("3.", "Check the condition and level of the oil in the compressor for whitish appearance and low viscosity, and top-up/replace as required. (Servo Press 150). (ELRS/TC/0034 (Rev.4) dated 21-7-2008)"),
    (None, "CPA"), (None, "CP-1"), (None, "CP-2"),
]
# Exact printed Hindi, kept for provenance (spot checks of the rows the user reviewed individually).
CP_ORIGINAL = {
    "1.": "वायु सप्लाई: - मुख्य कंप्रेसर (Ref: -SMI/,0296 Rev.'0' Dt. 02.09.16)",
    "1.3": "कंप्रेसरों की विभिन्न अंतर्सम्बन्धित पाइपलाइनों तथा उनके सहायक क्लेम्पों की उनकी स्वस्थता/वायु लीकेज के लिए दृश्यात्मक जांच करें।",
    "1.4": "इंटरकूलर/आफ्टर कूलर असेंबली की सफाई करे। इंटरकूलर/ आफ्टर कूलर असेंबली को खाली करें। इनपुट एयर फिल्टर, ब्रीदर असेंबली की सफाई सुनिश्चित करें।",
    "1.7": "सुनिश्चित करें कि स्थानीय स्तर पर निर्मित गेज द्वारा सीपी लेग और बोगी लेग के बीच न्यूनतम 116 मिमी का अंतर हो।. (MS 484 REV.0)",
    "1.9": "अंडरस्लंग कंप्रेसर लेग्स का आरडीपीटी (RDPT) सुनिश्चित करें।",
    "2.1": "सहायक कंप्रेसर (CPA): - CPA को बाहर से साफ करें। और सक्शन एयर फ़िल्टर को साफ करें। सभी नट बोल्ट, फाउंडेशन बोल्ट कसावट की जाँच करें।",
    "3.": "कंप्रेसर में ऑयल की स्थिति (सफेदी और कम चिपचिपाहट के लिए) और स्तर की जांच करें और आवश्यकतानुसार टॉप-अप/प्रतिस्थापित करें। (Servo Press 150). (ELRS/TC/0034 (Rev.4) dated 21-7-2008)",
}
DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def test_m35_cp_structure_serials_and_no_standard():
    data = _load(CP_JSON)
    assert [(e["code"], e["name"]) for e in data["equipment"]] == [("COMPRESSOR", "Compressor")]
    rows = _perf(data, "COMPRESSOR")["checkpoints"]
    assert [c["sr"] for c in rows] == ["1.", "1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9",
                                       "2.1", "2.2", "3.", None, None, None]
    assert [c["is_group"] for c in rows] == [True] + [False] * 11 + [True, False, False, False]
    assert len(_results(_perf(data, "COMPRESSOR"))) == 14
    assert all(c["standard"] is None for c in rows)                      # no Standard column printed
    assert all(c["variants"] == ALL and c["sch"] == "IA/IB/IC" for c in rows if not c["is_group"])


def test_m35_cp_operational_text_is_the_approved_english_translation():
    data = _load(CP_JSON)
    rows = _perf(data, "COMPRESSOR")["checkpoints"]
    assert [(c["sr"], c["activity"]) for c in rows] == CP_ENGLISH
    assert not any(DEVANAGARI.search(c["activity"]) for c in rows)
    assert (data["source"]["original_language"], data["source"]["translation"]["status"]) == ("hi", "approved")
    # Reviewed wording decisions.
    text = " ".join(c["activity"] for c in rows)
    for kept in ("SMI/,0296", "taken a permanent set", "soundness", "Drain the intercooler", "whitish appearance",
                 "kg/cm²", "RDSO/TC/0113 (Rev.'0') Dt. 29.03.12.", "MS 484 REV.0", "Servo Press 150",
                 "ELRS/TC/0034 (Rev.4) dated 21-7-2008", "116 mm", "8 mm", "7 minutes", "0-10"):
        assert kept in text, kept
    for rejected in ("healthiness", "whiteness", "milky", "RDPT (RDPT)", "Empty the", "।", ".."):
        assert rejected not in text, rejected


def test_m35_cp_hindi_originals_are_kept_unaltered_for_provenance():
    rows = _perf(_load(CP_JSON), "COMPRESSOR")["checkpoints"]
    originals = {c["sr"]: c["activity_original"] for c in rows}
    for sr, hindi in CP_ORIGINAL.items():
        assert originals[sr] == hindi, sr
    assert [c["activity_original"] for c in rows[13:]] == ["सीपीए", "सीपी- 1", "सीपी- 2"]
    assert all(DEVANAGARI.search(c["activity_original"]) for c in rows)
    assert "किग्रा/सेमी²" in originals["1.8"]
    # The audit maps every printed row to the English it became; the migration carries only English.
    audit = __import__("json").loads(CP_JSON.with_suffix(".audit.json").read_text())
    assert [(m["source_serial_no"], m["original"], m["operational_en"]) for m in audit["translation_mapping"]] == [
        (c["sr"], c["activity_original"], c["activity"]) for c in rows]
    assert {a["id"] for a in audit["ambiguities"]} >= {"CP-SMI-REFERENCE", "CP-TR-1.4", "CP-TR-1.9"}
    sql = (BACKEND / "migrations" / SECTIONS["M35-CP"][2]).read_text()
    assert not DEVANAGARI.search(sql)


def test_builder_requires_originals_exactly_when_a_source_is_translated(tmp_path):
    import json

    data = json.loads(CP_JSON.read_text())
    data["equipment"][0]["checkpoints"][2].pop("activity_original")
    (tmp_path / "missing.json").write_text(json.dumps(data, ensure_ascii=False))
    with pytest.raises(SystemExit, match="without activity_original"):
        generator.load(tmp_path / "missing.json")

    stray = json.loads(AUX_JSON.read_text())
    stray["equipment"][0]["checkpoints"][0]["activity_original"] = "x"
    (tmp_path / "stray.json").write_text(json.dumps(stray))
    with pytest.raises(SystemExit, match="original_language is not set"):
        generator.load(tmp_path / "stray.json")
    for other in (AUX_JSON, TM_JSON):
        assert "translation_mapping" not in __import__("json").loads(other.with_suffix(".audit.json").read_text())


def test_m35_cp_item_3_is_one_heading_with_three_ordered_reading_rows():
    rows = _perf(_load(CP_JSON), "COMPRESSOR")["checkpoints"]
    heading = rows[12]
    assert heading["is_group"] and heading["sr"] == "3." and heading["sch"] == "IA/IB/IC"
    assert heading["activity"] == CP_ENGLISH[12][1]
    readings = rows[13:]
    assert [(c["activity"], c["sr"], c["parent_order"], c["is_group"]) for c in readings] == [
        ("CPA", None, heading["display_order"], False),
        ("CP-1", None, heading["display_order"], False),
        ("CP-2", None, heading["display_order"], False)]
    assert [c["parent_order"] for c in rows[1:10]] == [1] * 9                # 1.1-1.9 under heading "1."
    assert [c["parent_order"] for c in rows[10:12]] == [None, None]          # no "2." heading is printed


def test_m35_tm_two_slots_share_one_identical_definition():
    data = _load(TM_JSON)
    assert [(e["code"], e["name"], e["code_is_printed"]) for e in data["equipment"]] == [
        ("TM_1_2_3", "TM 1, 2 & 3", False), ("TM_4_5_6", "TM 4, 5 & 6", False)]
    a, b = (_perf(data, code)["checkpoints"] for code in ("TM_1_2_3", "TM_4_5_6"))
    assert a == b and a is not b
    assert [c["activity"] for c in a if c["is_group"]] == ["TRACTION MOTOR", "TMDDS"]
    assert [c["sr"] for c in a] == ["A"] + [str(n) for n in range(1, 13)] + ["B", "1", "2", "3", "4"]
    groups = {c["activity"]: c["display_order"] for c in a if c["is_group"]}
    assert [c["parent_order"] for c in a if not c["is_group"]] == [groups["TRACTION MOTOR"]] * 12 + [groups["TMDDS"]] * 4
    assert [c["variants"] for c in a if not c["is_group"]] == [ALL] * 9 + [IC_ONLY] * 3 + [ALL] * 4
    assert [c["standard"] for c in a if not c["is_group"]] == [
        "No ingress", "Normal", "Tight", "Normal", "Ensured", "Tight", "Ensured", "No cracks", "Checked",
        "Done", "Done & Sent", "Ensured", "Cleaned", "Ensured", "Ensured", "Ensured"]
    texts = " ".join(c["activity"] for c in a)
    for quirk in ("superistructure)", "acuumulated", "teeths", "Dt=01.12.2023"):
        assert quirk in texts
    assert not any(re.fullmatch(r"TM ?[1-6]", e["name"]) for e in data["equipment"])   # no six-TM expansion


def test_no_handwritten_entry_is_seeded():
    for path in (AUX_JSON, CP_JSON, TM_JSON):
        for e in _load(path)["equipment"]:
            for perf in e["performas"]:
                for c in perf["checkpoints"]:
                    # Printed Standards may legitimately equal a handwritten word (e.g. "Ensured"); what
                    # must never happen is a handwritten-only entry appearing anywhere.
                    for text in HANDWRITING:
                        if text in ("No damage", "No crack", "checked", "cleaned"):
                            continue
                        assert text not in c["activity"], (path.name, text)
                        assert text != (c["standard"] or ""), (path.name, text)
                    assert c.get("default") is None


def test_builder_refuses_a_standard_on_a_no_standard_source_and_requires_one_elsewhere(tmp_path):
    import json

    bad = json.loads(CP_JSON.read_text())
    bad["equipment"][0]["checkpoints"][1]["standard"] = "found ok"
    (tmp_path / "bad.json").write_text(json.dumps(bad, ensure_ascii=False))
    with pytest.raises(SystemExit, match="prints no Standard"):
        generator.load(tmp_path / "bad.json")

    missing = json.loads(AUX_JSON.read_text())
    missing["equipment"][0]["checkpoints"][0]["standard"] = None
    (tmp_path / "missing.json").write_text(json.dumps(missing))
    with pytest.raises(SystemExit, match="missing Standard"):
        generator.load(tmp_path / "missing.json")


@pytest.mark.parametrize("section", sorted(SECTIONS))
def test_migrations_are_exactly_the_generator_output_and_only_insert(tmp_path, section):
    source, prefix, name = SECTIONS[section]
    out = tmp_path / name
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(source),
                    "--section-code", section, "--template-prefix", prefix,
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")], check=True)
    sql = (BACKEND / "migrations" / name).read_text()
    assert out.read_text() == sql
    assert (tmp_path / "a.json").read_text() == source.with_suffix(".audit.json").read_text()
    body = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    assert not re.search(r"^\s*(DELETE|TRUNCATE|DROP|ALTER)\b", body, re.M | re.I)
    # The only UPDATE links the seed's own new grouped rows to their headings.
    assert re.findall(r"^UPDATE\s+(\S+)", body, re.M) == ["template_fields"]
    assert "ON CONFLICT (technology) DO NOTHING" in body and "all_required_sections_configured, note)" in body


def test_existing_m1hr_and_m2hr_migrations_still_regenerate_identically(tmp_path):
    out = tmp_path / "032_seed_m1hr_3phase_minor_inspection.sql"
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                    str(DATA / "m1hr_3phase_v1.json"), "--section-code", "M1-HR", "--template-prefix", "MINSP-M1HR-3PH",
                    "--migration", str(out), "--audit", str(tmp_path / "a.json")], check=True)
    assert out.read_text() == (BACKEND / "migrations" / out.name).read_text()


# ============================================================================ DATABASE ==

@pytest.fixture()
def w():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    sections = {name: Section(name=name) for name in ("SHIFT", "M35-Aux", "M35-CP", "M35-TM")}
    db.add_all(sections.values())
    db.commit()
    # The M35-Aux Major "common page" (live template 6) stays in the section, equipment-less.
    common = ChecksheetTemplate(template_code="M35-AUX-COMMON", version=1, section_id=sections["M35-Aux"].id,
                                technology="COMMON", template_name="M35-Aux Common Auxiliary Information", is_active=True)
    db.add(common)
    db.flush()
    db.add(TemplateField(template_id=common.id, field_key="aux_sn", field_label="Auxiliary Serial Number",
                         field_type="text", display_order=1, required=True, page_number=1, is_active=True))
    users = {name: User(employee_id=f"T{i}", name=name, mobile=f"90000002{i:02d}", email=f"t{i}@x.com",
                        password_hash="x", role="Technician", is_active=True, section_id=s.id)
             for i, (name, s) in enumerate(sections.items())}
    loco = Locomotive(loco_number="30476", loco_model="WAP-7", technology="3_PHASE", is_active=True)
    db.add_all([*users.values(), loco])
    db.commit()
    seeded = {name: seed_section(db, src, sections[name].id, name, prefix) for name, (src, prefix, _) in SECTIONS.items()}
    yield {"db": db, "sections": sections, "users": users, "loco": loco, "common": common, "seeded": seeded}
    db.close()


def _tpl(w, section, code):
    return w["seeded"][section]["templates"][code]


def _active_visit(monkeypatch, variant):
    visit = {"shed_visit_id": VISIT, "loco_number": "30476", "schedule_family": "MINOR", "schedule_variant": variant,
             "status": "IN_SHED", "arrival_at": "2026-09-17T07:30:00+05:30"}
    monkeypatch.setattr(client_module, "fetch_active_shed_visits", lambda schedule_family=None: [visit])


def test_directory_labels_and_order(w):
    rows = w["db"].query(MinorInspectionEquipment).order_by(MinorInspectionEquipment.section_id,
                                                            MinorInspectionEquipment.display_order).all()
    labels = {}
    for r in rows:
        labels.setdefault(r.section_id, []).append((r.display_order, r.display_label, r.technology))
    s = w["sections"]
    assert labels[s["M35-Aux"].id] == [(1, "A - CPA + MCPA", "3_PHASE"), (2, "B - OIL CIRCULATING PUMPS (SR & TFP)", "3_PHASE"),
                                       (3, "C - AUXILIARY MOTOR", "3_PHASE"), (4, "D - OIL COOLING UNIT RADIATOR", "3_PHASE"),
                                       (5, "E - EARTHING POINTS", "3_PHASE")]
    assert labels[s["M35-CP"].id] == [(1, "Compressor", "3_PHASE")]
    assert labels[s["M35-TM"].id] == [(1, "TM 1, 2 & 3", "3_PHASE"), (2, "TM 4, 5 & 6", "3_PHASE")]


@pytest.mark.parametrize("section,code,own", [
    ("M35-Aux", "A", 2), ("M35-Aux", "B", 3), ("M35-Aux", "C", 11), ("M35-Aux", "D", 2), ("M35-Aux", "E", 1),
    ("M35-CP", "COMPRESSOR", 16), ("M35-TM", "TM_1_2_3", 18), ("M35-TM", "TM_4_5_6", 18),
])
def test_each_template_renders_only_its_own_fields_even_with_the_section_common_page_present(w, section, code, own):
    tpl = _tpl(w, section, code)
    detail = get_template_detail(w["db"], tpl.id, None, section_id=tpl.section_id, schedule_variant="IC")
    assert len(detail["fields"]) == own
    assert {f["template_id"] for f in detail["fields"]} == {tpl.id}
    assert "Auxiliary Serial Number" not in [f["field_label"] for f in detail["fields"]]


def test_group_headings_are_not_editable_checkpoints(w):
    db = w["db"]
    for section, code, headings in (("M35-TM", "TM_1_2_3", ["TRACTION MOTOR", "TMDDS"]),
                                    ("M35-TM", "TM_4_5_6", ["TRACTION MOTOR", "TMDDS"]),
                                    ("M35-CP", "COMPRESSOR", None)):
        fields = db.query(TemplateField).filter_by(template_id=_tpl(w, section, code).id).order_by(TemplateField.display_order).all()
        groups = [f for f in fields if f.field_type == "group"]
        if headings:
            assert [g.field_label for g in groups] == headings
        assert len(groups) == 2
        assert all(g.required is False and g.standard_value is None for g in groups)
        assert all(f.required for f in fields if f.field_type != "group")
        assert {f.parent_field_id for f in fields if f.parent_field_id} <= {g.id for g in groups}


def test_both_tm_slots_store_identical_checkpoint_definitions(w):
    db = w["db"]

    def rows(code):
        tpl = _tpl(w, "M35-TM", code)
        out = []
        for cp in db.query(MinorInspectionCheckpoint).filter_by(template_id=tpl.id).order_by(MinorInspectionCheckpoint.display_order):
            f = cp.field
            parent = db.get(TemplateField, f.parent_field_id).display_order if f.parent_field_id else None
            variants = sorted(v.schedule_variant for v in cp.schedules)
            out.append((cp.display_order, cp.source_serial_no, cp.source_schedule_label, cp.source_page,
                        f.field_type, f.field_label, f.standard_value, f.required, parent, variants))
        return out

    assert rows("TM_1_2_3") == rows("TM_4_5_6") and len(rows("TM_1_2_3")) == 18


@pytest.mark.parametrize("variant", MINOR)
def test_resolved_result_counts_per_variant(w, variant):
    db = w["db"]
    ic = variant not in ("IA", "IB")
    expected = {("M35-Aux", "A"): 2, ("M35-Aux", "B"): 3 if ic else 1, ("M35-Aux", "C"): 11 if ic else 9,
                ("M35-Aux", "D"): 2, ("M35-Aux", "E"): 1, ("M35-CP", "COMPRESSOR"): 14,
                ("M35-TM", "TM_1_2_3"): 16 if ic else 13, ("M35-TM", "TM_4_5_6"): 16 if ic else 13}
    for (section, code), n in expected.items():
        assert minor_inspection_service.result_checkpoint_count(db, _tpl(w, section, code).id, variant) == n, (section, code)


def test_integration_preview_offers_exactly_eight_new_requirements(w):
    for variant in MINOR:
        items = resolve_applicability(loco_type="WAP-7", schedule_family="MINOR", schedule_variant=variant,
                                      workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"])
        assert [(i.section_name, i.minor_inspection_equipment_label, i.is_required) for i in items] == [
            ("M35-Aux", "A - CPA + MCPA", True), ("M35-Aux", "B - OIL CIRCULATING PUMPS (SR & TFP)", True),
            ("M35-Aux", "C - AUXILIARY MOTOR", True), ("M35-Aux", "D - OIL COOLING UNIT RADIATOR", True),
            ("M35-Aux", "E - EARTHING POINTS", True), ("M35-CP", "Compressor", True),
            ("M35-TM", "TM 1, 2 & 3", True), ("M35-TM", "TM 4, 5 & 6", True)]
        assert len({i.minor_inspection_equipment_id for i in items}) == 8
    # Conventional locomotives receive none of it.
    assert resolve_applicability(loco_type="WAP-4", schedule_family="MINOR", schedule_variant="IB",
                                 workflow_stage_type="SCHEDULE_INSPECTION", db=w["db"]) == []


@pytest.mark.parametrize("section,labels", [
    ("M35-Aux", ["A - CPA + MCPA", "B - OIL CIRCULATING PUMPS (SR & TFP)", "C - AUXILIARY MOTOR",
                 "D - OIL COOLING UNIT RADIATOR", "E - EARTHING POINTS"]),
    ("M35-CP", ["Compressor"]),
    ("M35-TM", ["TM 1, 2 & 3", "TM 4, 5 & 6"]),
])
def test_android_work_list_shows_each_equipment_separately_for_its_own_section(w, monkeypatch, section, labels):
    _active_visit(monkeypatch, "IB")
    items = get_checksheet_work(w["db"], VISIT, w["users"][section]).inspection_items
    assert [i.minor_inspection_equipment_label for i in items] == labels


def test_one_checksheet_per_visit_and_equipment(w, monkeypatch):
    _active_visit(monkeypatch, "IC")
    db, tech = w["db"], w["users"]["M35-TM"]

    def payload(code, visit=VISIT):
        tpl = _tpl(w, "M35-TM", code)
        return ChecksheetHeaderCreate(locomotive_id=w["loco"].id, section_id=tpl.section_id, template_id=tpl.id,
                                      work_type="IC", values=[], shed_visit_id=visit, schedule_family="MINOR",
                                      schedule_variant="IC", workflow_stage_type="SCHEDULE_INSPECTION")

    create_checksheet(db, payload("TM_1_2_3"), tech)
    with pytest.raises(HTTPException) as exc:
        create_checksheet(db, payload("TM_1_2_3"), tech)
    assert exc.value.status_code == 409
    create_checksheet(db, payload("TM_4_5_6"), tech)          # the other slot is its own requirement
    assert db.query(ChecksheetHeader).count() == 2
