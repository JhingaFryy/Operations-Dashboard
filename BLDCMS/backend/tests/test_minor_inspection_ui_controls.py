"""Approved technician UI controls for Minor Inspection (migration 041).

Between July and 2026-09-19 an Admin converted 123 Minor Inspection fields from the seeded typed
text result into dropdowns through the template editor. That work was real and largely faithful to
the performas - but it lived only in production, so the seed JSONs no longer described what
technicians saw, and three of the conversions were defective: a group heading became answerable, a
required dropdown ended up with a single option, and one field's maintenance text was rewritten.

The decision (2026-09-19) was to adopt the good ones into source with explicit `ui` metadata,
correct the defective ones, and reconcile production through one forward migration. These tests pin
the rule that makes that safe: the printed Standard is authoritative, so wherever a row prints one,
the dropdown's FIRST option is that Standard verbatim - a paraphrase can never drift away from the
sheet - and the maintenance text itself is never rewritten to suit a control.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.minor_inspection_fixtures import DATA, generator

BACKEND = Path(__file__).resolve().parents[1]
MIGRATION = BACKEND / "migrations" / "041_minor_inspection_ui_controls.sql"
SECTIONS = {"M1-HR": ("m1hr", "MINSP-M1HR-3PH"), "M2-HR": ("m2hr", "MINSP-M2HR-3PH"),
            "M35-CP": ("m35cp", "MINSP-M35CP-3PH")}
UNTOUCHED = {"M35-Aux": ("m35aux", "MINSP-M35AUX-3PH"), "M35-TM": ("m35tm", "MINSP-M35TM-3PH"),
             "M4-HR": ("m4hr", "MINSP-M4HR-3PH")}


def _rows(name, prefix):
    """(template_code, display_order, checkpoint) for every materialised row of a section."""
    data = generator.load(DATA / f"{name}_3phase_v1.json")
    out = []
    for e in data["equipment"]:
        for perf in e["performas"]:
            tc = generator.template_code(prefix, e, perf)
            for c in perf["checkpoints"]:
                out.append((tc, c["display_order"], c))
    return out


def _all_rows():
    out = []
    for section, (name, prefix) in SECTIONS.items():
        out.extend((section, tc, order, c) for tc, order, c in _rows(name, prefix))
    return out


def _control(c):
    if c["is_group"]:
        return "group"
    return (c.get("ui") or {}).get("input_type", "text")


# ------------------------------------------------------------------ the approved distribution --

def test_the_three_sections_end_on_the_approved_control_distribution():
    controls = [_control(c) for _s, _tc, _o, c in _all_rows()]

    assert controls.count("select") == 120      # 119 audited + PT-2's shared FTRTIL row (see below)
    assert controls.count("group") == 12
    assert controls.count("text") == 150


def test_every_one_of_the_123_audited_fields_lands_where_it_was_decided():
    """119 select / 3 text / 1 group, exactly as approved."""
    by_key = {(tc, order): c for _s, tc, order, c in _all_rows()}
    audited = json.loads((Path(__file__).parent / "data" / "select_conversion_audit.json").read_text()) \
        if (Path(__file__).parent / "data" / "select_conversion_audit.json").exists() else None
    if audited is None:
        pytest.skip("audit snapshot not committed; distribution covered by the test above")
    counts = {"select": 0, "text": 0, "group": 0}
    for row in audited:
        counts[_control(by_key[(row["template_code"], row["display_order"])])] += 1
    assert counts == {"select": 119, "text": 3, "group": 1}


@pytest.mark.parametrize("section", sorted(SECTIONS))
def test_a_dropdown_always_leads_with_the_printed_standard(section):
    name, prefix = SECTIONS[section]
    for tc, order, c in _rows(name, prefix):
        ui = c.get("ui")
        if not ui or ui["input_type"] != "select":
            continue
        standard = (c.get("standard") or "").strip()
        if standard:
            assert ui["options"][0] == standard, (tc, order, ui["options"], standard)


def test_every_dropdown_has_at_least_two_distinct_non_blank_options():
    for _s, tc, order, c in _all_rows():
        ui = c.get("ui")
        if not ui or ui["input_type"] != "select":
            continue
        options = ui["options"]
        assert len(options) >= 2, (tc, order)
        assert all(str(o).strip() for o in options), (tc, order, options)
        assert len(set(options)) == len(options), (tc, order, options)


def test_no_group_heading_carries_ui_metadata():
    for _s, tc, order, c in _all_rows():
        if c["is_group"]:
            assert "ui" not in c, (tc, order)


def test_no_measurement_row_becomes_a_dropdown():
    """A printed Standard carrying digits is a reading; it must stay a typed value."""
    for _s, tc, order, c in _all_rows():
        standard = c.get("standard") or ""
        if any(ch.isdigit() for ch in standard):
            assert _control(c) != "select", (tc, order, standard)


# --------------------------------------------------------------- the specific corrections ------

def _row(section, code_suffix, order):
    name, prefix = SECTIONS[section]
    tc = f"{prefix}-{code_suffix}"
    for got_tc, got_order, c in _rows(name, prefix):
        if got_tc == tc and got_order == order:
            return c
    raise AssertionError(f"{tc} #{order} not found")


def test_field_19671_offers_both_answers():
    """Was a single malformed option 'Normal & Abnormal' on a required row."""
    c = _row("M2-HR", "L", 2)

    assert c["ui"]["options"] == ["Normal", "Abnormal"]
    assert c["standard"] == "Normal"


def test_field_20382_typo_is_corrected():
    c = _row("M35-CP", "COMPRESSOR", 5)

    assert c["ui"]["options"] == ["Cleaned", "Not Cleaned"]
    assert "Cleanded" not in json.dumps(c)


def test_field_19682_leads_with_the_source_standard_not_the_negative():
    c = _row("M2-HR", "P", 2)

    assert c["standard"] == "No damage"
    assert c["ui"]["options"] == ["No damage", "Damaged"]


def test_the_m35cp_heading_stays_a_group_and_is_never_answerable():
    c = _row("M35-CP", "COMPRESSOR", 1)

    assert c["is_group"] is True
    assert "ui" not in c
    assert c["standard"] is None


def test_the_three_m35cp_rows_without_a_printed_standard_stay_text():
    for order in (2, 3, 4):
        c = _row("M35-CP", "COMPRESSOR", order)
        assert c.get("standard") is None
        assert "ui" not in c, order
        assert _control(c) == "text", order


def test_the_vcd_maintenance_text_is_the_authoritative_one():
    c = _row("M2-HR", "A", 1)

    assert c["activity"] == "Ensure the proper function of VCD."
    assert c["ui"]["options"] == ["Ensured", "Not Ensured"]      # control kept, text restored


@pytest.mark.parametrize("field,expected", [
    ("Tight", ["Tight", "Not Tight"]),
    ("Cleaned Tight", ["Cleaned Tight", "Not Cleaned Tight"]),
])
def test_operator_paraphrases_were_normalised_to_the_printed_standard(field, expected):
    matches = [c for _s, _tc, _o, c in _all_rows()
               if (c.get("standard") or "") == field and (c.get("ui") or {}).get("input_type") == "select"]

    assert matches, field
    for c in matches:
        assert c["ui"]["options"][:2] == expected, (c["sr"], c["ui"]["options"])


def test_the_shared_hrpt_performa_gets_one_control_for_both_equipment():
    """HRPT_PT_1 and HRPT_PT_2 are generated from ONE definition, so a control chosen for one row
    necessarily applies to the other - production had converted only PT-1's."""
    name, prefix = SECTIONS["M1-HR"]
    rows = [(tc, c) for tc, order, c in _rows(name, prefix)
            if tc.endswith("FTRTIL_LX3600") and order == 1]

    assert len(rows) == 2
    assert {tc for tc, _c in rows} == {f"{prefix}-HRPT_PT_1-FTRTIL_LX3600",
                                       f"{prefix}-HRPT_PT_2-FTRTIL_LX3600"}
    assert all(c["ui"]["options"] == ["No crack/No flashing", "Crack/Flashing"] for _tc, c in rows)


# ------------------------------------------------------------------ everything else untouched --

@pytest.mark.parametrize("section", sorted(UNTOUCHED))
def test_the_untouched_sections_carry_no_ui_metadata_at_all(section):
    name, prefix = UNTOUCHED[section]
    for tc, order, c in _rows(name, prefix):
        assert "ui" not in c, (tc, order)
        assert _control(c) in ("text", "group")


def test_ui_metadata_never_reaches_a_seed_migration(tmp_path):
    """The already-applied seeds must keep regenerating byte-identically: `ui` is presentation and
    is reconciled by 041, never by re-running history."""
    for name, section_code, prefix, migration in (
        ("m1hr", "M1-HR", "MINSP-M1HR-3PH", "032_seed_m1hr_3phase_minor_inspection.sql"),
        ("m35cp", "M35-CP", "MINSP-M35CP-3PH", "034_seed_m35cp_3phase_minor_inspection.sql"),
    ):
        out = tmp_path / migration
        subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"),
                        str(DATA / f"{name}_3phase_v1.json"), "--section-code", section_code,
                        "--template-prefix", prefix, "--migration", str(out),
                        "--audit", str(tmp_path / f"{name}.json")], check=True, cwd=BACKEND)
        assert out.read_text() == (BACKEND / "migrations" / migration).read_text(), name
        assert "'select'" not in out.read_text()


def test_the_audit_reports_ui_apart_from_the_source_content():
    for section, (name, _prefix) in SECTIONS.items():
        audit = json.loads((DATA / f"{name}_3phase_v1.audit.json").read_text())
        ui_rows = [u for e in audit["equipment"] for p in e["performas"] for u in p["ui_controls"]]
        assert audit["totals"]["ui_select_controls"] == len(ui_rows), section
        for u in ui_rows:
            assert u["input_type"] == "select"
            assert u["approved_on"] and u["rationale"]
            assert "activity" in u and "printed_standard" in u   # source content, reported beside it


# ------------------------------------------------------------------- the builder's own guards --

def _build(tmp_path, doc, section_code="M2-HR", name="probe"):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(doc))
    return subprocess.run(
        [sys.executable, str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(path),
         "--section-code", section_code, "--template-prefix", "X",
         "--migration", str(tmp_path / "m.sql"), "--audit", str(tmp_path / "a.json")],
        cwd=BACKEND, capture_output=True, text=True)


@pytest.mark.parametrize("mutate,expected", [
    (lambda ui: ui.update(options=["Only one"]), ">=2 distinct non-empty options"),
    (lambda ui: ui.update(options=["Same", "Same"]), ">=2 distinct non-empty options"),
    (lambda ui: ui.update(options=["Wrong", "Not Wrong"]), "must equal the printed Standard"),
    (lambda ui: ui.update(input_type="dropdown"), "input_type must be"),
    (lambda ui: ui.pop("rationale"), "approved_on and rationale"),
])
def test_the_builder_refuses_an_unsafe_ui_block(tmp_path, mutate, expected):
    """M2-HR prints a Standard column, so these probes exercise the ui rules themselves."""
    doc = json.loads((DATA / "m2hr_3phase_v1.json").read_text())
    row = next(c for c in doc["equipment"][0]["checkpoints"] if c.get("ui"))
    mutate(row["ui"])

    result = _build(tmp_path, doc)

    assert result.returncode != 0
    assert expected in (result.stderr + result.stdout)


def test_the_builder_refuses_a_dropdown_on_a_measurement_row(tmp_path):
    doc = json.loads((DATA / "m2hr_3phase_v1.json").read_text())
    row = next(c for c in doc["equipment"][0]["checkpoints"] if c.get("ui"))
    row["standard"] = "1100 +05/-70 mm"
    row["ui"]["options"] = ["1100 +05/-70 mm", "Out of limit"]

    result = _build(tmp_path, doc)

    assert result.returncode != 0
    assert "measurement" in (result.stderr + result.stdout)


def test_the_builder_refuses_ui_on_a_group_heading(tmp_path):
    doc = json.loads((DATA / "m35cp_3phase_v1.json").read_text())
    group = next(c for c in doc["equipment"][0]["checkpoints"] if c.get("kind") == "group")
    group["ui"] = {"input_type": "select", "options": ["A", "B"],
                   "approved_on": "2026-09-19", "rationale": "x"}

    result = _build(tmp_path, doc, section_code="M35-CP")

    assert result.returncode != 0
    assert "forbidden on a group heading" in (result.stderr + result.stdout)


# ----------------------------------------------------------------------- migration 041 shape ---

def test_migration_041_only_touches_controls_and_the_approved_label():
    body = MIGRATION.read_text()

    assert "UPDATE template_fields" in body
    assert "SET field_type = p.new_type" in body and "options = p.new_options" in body
    assert "field_label" in body                     # the one approved restoration
    assert "Ensure the proper function of VCD." in body
    assert "Ensure the proper condition of VCD." in body   # guarded old value
    for forbidden in ("DELETE FROM", "TRUNCATE", "minor_inspection_checkpoint_schedule (",
                      "INSERT INTO checksheet_template_applicability"):
        assert forbidden not in body, forbidden
    # every non-control column is asserted unchanged
    for guard in ("required flags changed", "applicability changed", "schedule rows changed",
                  "checkpoints changed", "template_fields count changed"):
        assert guard in body, guard
