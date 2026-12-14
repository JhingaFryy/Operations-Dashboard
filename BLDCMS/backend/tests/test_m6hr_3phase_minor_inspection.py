"""M6-HR 3-PHASE Minor Inspection: nineteen checksheets transcribed from the printed schedule.

WHAT THIS SECTION IS. The source is the four-page "Check sheet for WAG9/WAP7/WAP5 of M6-HR",
printing blocks A-S with their own serial sequences. Each block becomes one checksheet; they are
never merged. Every row prints a Standard, so every technician control is a SELECT whose first
option is that Standard exactly and whose second is its negation - the vocabulary every other
Minor Inspection source already uses. No technician-answer field is a boolean anywhere in this
section, and a contract test below refuses one for the whole Minor Inspection corpus.

THE P/M ROWS. K/14 and L/7 print "IA0/IC0/P/M". IA0 and IC0 are Minor runtime variants; "P/M" names
no variant this application models and nothing in the codebase interprets it. User decision
2026-09-25: those rows run on IA0 and IC0, and the printed label is stored verbatim so the P/M part
is never lost from provenance. The tests below pin both halves of that: the runtime variants AND
the untouched printed label.
"""

import json
import re
from pathlib import Path

import pytest

from app.domain.minor_inspection_schedule import MINOR_RUNTIME_VARIANTS
from app.domain.minor_inspection_sections import REQUIRED_MINOR_SECTIONS

BACKEND = Path(__file__).resolve().parents[1]
SOURCES = BACKEND / "scripts" / "data" / "minor_inspection"
MIGRATIONS = BACKEND / "migrations"

SOURCE = SOURCES / "m6hr_3phase_v1.json"
AUDIT = SOURCES / "m6hr_3phase_v1.audit.json"
SEED = MIGRATIONS / "071_seed_m6hr_3phase_minor_inspection.sql"
CONTROLS = MIGRATIONS / "072_m6hr_3phase_ui_controls.sql"
ACTIVATION = MIGRATIONS / "073_activate_m6hr_3phase_minor_inspection_applicability.sql"
STAGE = MIGRATIONS / "074_complete_3phase_minor_inspection_stage_configuration.sql"

# The printed sheet, block by block: letter -> (name, number of printed rows, page).
PRINTED_BLOCKS = [
    ("A", "HB Cubicle", 1, 1),
    ("B", "SB Cubicle", 1, 1),
    ("C", "Driver Desk Panels", 1, 1),
    ("D", "VCB & Main Bushing", 1, 1),
    ("E", "Lighting Unit", 9, 1),
    ("F", "Water-less Urinal", 4, 1),
    ("G", "Main Transformer", 4, 2),
    ("H", "Traction Converter (SR)", 1, 2),
    ("I", "Battery Box & Battery Box MCB", 2, 2),
    ("J", "Cleaning of Machine Room", 1, 2),
    ("K", "HOG IV Coupler", 14, 2),
    ("L", "HOG UIC Coupler", 7, 3),
    ("M", "Loco Body / Cab - Body Structure", 3, 3),
    ("N", "Doors and Steps", 3, 3),
    ("O", "Lookout Glass and Side Window", 6, 3),
    ("P", "Crew Seat", 3, 4),
    ("Q", "External Finish", 2, 4),
    ("R", "Roof and Side Body Filter", 1, 4),
    ("S", "Cab Floor", 1, 4),
]
TOTAL_CHECKPOINTS = sum(rows for _c, _n, rows, _p in PRINTED_BLOCKS)


@pytest.fixture(scope="module")
def source():
    return json.loads(SOURCE.read_text())


@pytest.fixture(scope="module")
def audit():
    return json.loads(AUDIT.read_text())


@pytest.fixture(scope="module")
def checkpoints(source):
    return [(e["code"], c) for e in source["equipment"] for c in e["checkpoints"]]


# ------------------------------------------------------------------ source fidelity ---


def test_every_printed_block_is_its_own_checksheet(source):
    """Nineteen blocks, nineteen templates. Merging them would lose the printed structure and
    the separate serial sequences that go with it."""
    assert [(e["code"], e["name"]) for e in source["equipment"]] == [
        (code, name) for code, name, _rows, _page in PRINTED_BLOCKS
    ]


def test_row_counts_match_the_printed_sheet(source):
    assert {e["code"]: len(e["checkpoints"]) for e in source["equipment"]} == {
        code: rows for code, _name, rows, _page in PRINTED_BLOCKS
    }
    assert sum(len(e["checkpoints"]) for e in source["equipment"]) == TOTAL_CHECKPOINTS == 65


def test_source_serials_are_the_printed_ones(checkpoints, source):
    """Printed serials are immutable provenance. They restart at 1 in every block and are never
    renumbered from a runtime display order."""
    for e in source["equipment"]:
        serials = [c["sr"] for c in e["checkpoints"]]
        if e["code"] == "S":
            # Block S prints the letter and one unnumbered row.
            assert serials == [None]
        else:
            assert serials == [str(i) for i in range(1, len(serials) + 1)], e["code"]


def test_source_pages_match_the_scan(source):
    by_page = {}
    for e in source["equipment"]:
        for c in e["checkpoints"]:
            by_page[c["page"]] = by_page.get(c["page"], 0) + 1
    assert by_page == {1: 17, 2: 22, 3: 19, 4: 7}


def test_every_row_carries_its_printed_standard(checkpoints):
    """The sheet prints a Standard column, so a blank Standard would be a transcription loss."""
    for code, c in checkpoints:
        assert str(c.get("standard") or "").strip(), f"{code}/{c['sr']}"


def test_no_row_was_split_into_several_answers(source):
    """One printed result cell = one field. P/1 prints several bulleted clauses in ONE cell and
    stays one field, every clause preserved in the activity text."""
    p1 = next(c for e in source["equipment"] if e["code"] == "P" for c in e["checkpoints"]
              if c["sr"] == "1")
    assert p1["activity"].count("•") == 2          # the printed bullets survive
    assert len([c for e in source["equipment"] if e["code"] == "P" for c in e["checkpoints"]]) == 3


def test_no_group_headings_are_invented(source):
    """This sheet prints flat numbered rows - no sub-numbered reading grids anywhere."""
    assert not [c for e in source["equipment"] for c in e["checkpoints"] if c.get("kind") == "group"]


def test_filled_record_data_is_not_transcribed(source):
    """The scan is a filled register page. Nothing handwritten may reach the database."""
    blob = json.dumps(source["equipment"])
    for handwritten in ("41688", "12-8-26", "Raju", "Bharesh", "Vinod", "Ravindra"):
        assert handwritten not in blob


# ------------------------------------------------------------- schedule applicability ---


def test_schedule_labels_are_exactly_what_the_sheet_prints(checkpoints):
    printed = {f"{code}/{c['sr']}": c["sch"] for code, c in checkpoints}
    assert printed["M/3"] == printed["N/3"] == printed["Q/2"] == "IC"
    assert printed["K/14"] == printed["L/7"] == "IA0/IC0/P/M"
    others = {k: v for k, v in printed.items()
              if k not in {"M/3", "N/3", "Q/2", "K/14", "L/7"}}
    assert set(others.values()) == {"IA/IB/IC"}


def test_the_pm_rows_run_on_ia0_and_ic0_and_keep_their_printed_label(checkpoints):
    """P/M is not a variant this application models. The rows run on the two variants the cell
    DOES name, and the printed label survives untouched so the P/M part is never lost."""
    by_key = {f"{code}/{c['sr']}": c for code, c in checkpoints}
    for key in ("K/14", "L/7"):
        row = by_key[key]
        assert row["sch"] == "IA0/IC0/P/M"                  # provenance, never rewritten
        assert row["runtime_schedule"] == "IA0/IC0"
        assert row["schedule_rule"] == "literal_runtime_variant"
        assert "P/M" in row["schedule_rule_note"]


def test_pm_is_not_a_runtime_variant_anywhere(checkpoints):
    """If P/M ever becomes a modelled variant this test fails and the two rows are revisited."""
    assert "P/M" not in MINOR_RUNTIME_VARIANTS
    assert "PM" not in MINOR_RUNTIME_VARIANTS
    for _code, c in checkpoints:
        for variant in str(c.get("runtime_schedule") or "").split("/"):
            if variant:
                assert variant in MINOR_RUNTIME_VARIANTS


def test_the_audit_reports_both_schedule_overrides(audit):
    overrides = {(o["equipment"], o["source_serial_no"]): o for o in audit["runtime_schedule_overrides"]}
    assert set(overrides) == {("K", "14"), ("L", "7")}
    for o in overrides.values():
        assert o["printed_sch"] == "IA0/IC0/P/M"
        assert o["variants"] == ["IA0", "IC0"]


def test_the_seed_materializes_the_expected_schedule_rows(source):
    """IA/IB/IC -> all five variants; IC -> IA0/IC/IC0; IA0/IC0 -> two."""
    expected = 0
    for _code, c in [(e["code"], c) for e in source["equipment"] for c in e["checkpoints"]]:
        if c.get("runtime_schedule"):
            expected += 2
        elif c["sch"] == "IC":
            expected += 3
        else:
            expected += 5
    assert expected == 313
    assert "313 schedule rows" in SEED.read_text()


# -------------------------------------------------------------------- model scope ---


def test_no_model_scope_is_invented(source):
    """The header reads WAG9/WAP7/WAP5 - the whole 3-phase fleet - so the documented default
    (absent = every model of the technology) is what the sheet says. Narrowing would invent a
    restriction the document does not print."""
    for e in source["equipment"]:
        assert "loco_models" not in e, e["code"]
    for _code, c in [(e["code"], c) for e in source["equipment"] for c in e["checkpoints"]]:
        assert "required_for_loco_models" not in c
    assert "loco_models" not in SEED.read_text()


def test_the_technology_is_three_phase(source):
    assert source["source"]["technology"] == "3_PHASE"


# ------------------------------------------------------------- controls: never boolean ---


def test_every_technician_control_is_a_select(source):
    for e in source["equipment"]:
        for c in e["checkpoints"]:
            ui = c.get("ui")
            assert ui is not None, f"{e['code']}/{c['sr']} has no approved control"
            assert ui["input_type"] == "select"


def test_the_first_option_is_the_printed_standard(source):
    """An operator paraphrase must never drift away from the sheet."""
    for e in source["equipment"]:
        for c in e["checkpoints"]:
            assert c["ui"]["options"][0] == c["standard"], f"{e['code']}/{c['sr']}"


def test_every_select_offers_a_distinct_negation(source):
    for e in source["equipment"]:
        for c in e["checkpoints"]:
            options = c["ui"]["options"]
            assert len(options) == 2 and len(set(options)) == 2, f"{e['code']}/{c['sr']}"
            assert all(o.strip() for o in options)


def test_the_controls_migration_writes_65_selects_and_nothing_else(source):
    text = CONTROLS.read_text()
    assert "65 rows become (or stay) select with their approved options" in text
    assert "0 rows become (or stay) a typed text result" in text
    assert "0 rows become (or stay) a non-answerable group heading" in text
    assert "0 approved source-text restoration(s)" in text


# ---------------------------------------------------------- the absolute boolean rule ---


def test_no_minor_inspection_source_declares_a_boolean_control():
    """CONTRACT TEST for the whole Minor Inspection corpus, not just M6-HR.

    Technician-answer booleans were migrated to select controls by migration 069 and must never
    come back. A source JSON is where one would be reintroduced first, so every one of them is
    checked here - a new section that declares `boolean` fails this test before it can be seeded.
    """
    offenders = []
    for path in sorted(SOURCES.glob("*_v1.json")):
        data = json.loads(path.read_text())
        for e in data.get("equipment", []):
            for c in e.get("checkpoints", []):
                if (c.get("ui") or {}).get("input_type") == "boolean":
                    offenders.append(f"{path.name}:{e['code']}/{c.get('sr')}")
    assert offenders == []


def test_no_m6hr_migration_can_introduce_a_boolean():
    for migration in (SEED, CONTROLS, ACTIVATION, STAGE):
        text = migration.read_text()
        assert not re.search(r"""field_type\s*=\s*'boolean'""", text), migration.name
        assert "'boolean'" not in text, migration.name


# -------------------------------------------------------------- migrations and scope ---


def test_the_seed_defers_applicability_to_the_activation_migration():
    """Seeding content and making it reachable are two separate, separately reversible steps."""
    assert "0 SCHEDULE_INSPECTION applicability rows" in SEED.read_text()
    assert "19 templates x 5 variants" in ACTIVATION.read_text()


def test_the_activation_requires_the_controls_migration_first():
    assert "apply migration 072 first" in ACTIVATION.read_text()


def test_every_migration_leaves_conventional_m6hr_alone():
    """M6-HR CONVENTIONAL (migration 052) is a different technology and a different decision."""
    assert "M6-HR CONVENTIONAL applicability changed" in ACTIVATION.read_text()
    seed = SEED.read_text()
    assert "e.technology = '3_PHASE'" in seed or "technology = '3_PHASE'" in seed
    assert "CONVENTIONAL stage configuration changed" in STAGE.read_text()


def test_the_stage_migration_lists_exactly_the_required_sections():
    """The hardcoded list in migration 074 must not drift from the application's own definition."""
    text = STAGE.read_text()
    listed = set(re.findall(r"'(M\d+-HR|M35-[A-Za-z]+)'", text.split("v_required")[1].split("];")[0]))
    assert listed == set(REQUIRED_MINOR_SECTIONS["3_PHASE"])


def test_the_stage_migration_refuses_when_a_required_section_is_missing():
    """It asserts the world before it declares the stage complete, and it names the alias
    explicitly because `sections` has a column called `code`."""
    text = STAGE.read_text()
    assert "required 3_PHASE Minor section(s) not configured/activated" in text
    assert "s.code = required_code" in text


def test_no_migration_touches_a_frozen_work_package():
    for migration in (SEED, ACTIVATION, STAGE):
        text = migration.read_text()
        assert "shed_visit_checksheet_packages" in text      # it is counted...
        assert not re.search(
            r"(INSERT INTO|UPDATE|DELETE FROM)\s+shed_visit_checksheet_(packages|requirements)", text
        ), migration.name                                    # ...and never written


def test_the_m6hr_migrations_are_a_contiguous_block():
    """071-074 belong together and must stay adjacent and in order. Deliberately NOT an
    assertion about being last: later work legitimately adds 075 and beyond."""
    existing = sorted(p.name[:3] for p in MIGRATIONS.glob("*.sql"))
    assert ["071", "072", "073", "074"] == [n for n in existing if n in {"071", "072", "073", "074"}]
    assert existing.index("071") + 3 == existing.index("074")


def test_the_seed_regenerates_byte_identically(tmp_path):
    """The JSON is the source of truth: the migration is a build artefact of it and must be
    reproducible from it exactly, or the two can drift once the migration is applied."""
    import subprocess
    out = tmp_path / SEED.name
    subprocess.run(
        [str(BACKEND / "venv" / "bin" / "python"),
         str(BACKEND / "scripts" / "build_minor_inspection_seed.py"), str(SOURCE),
         "--section-code", "M6-HR", "--template-prefix", "MINSP-M6HR-3PH",
         "--migration", str(out), "--audit", str(tmp_path / "a.json"),
         "--defer-applicability", "--verify-technology-scoped", "--require-frozen-open-visits"],
        check=True, capture_output=True, cwd=BACKEND)
    assert out.read_text() == SEED.read_text()


def test_the_controls_migration_regenerates_byte_identically(tmp_path):
    import subprocess
    out = tmp_path / CONTROLS.name
    subprocess.run(
        [str(BACKEND / "venv" / "bin" / "python"),
         str(BACKEND / "scripts" / "build_minor_ui_controls_migration.py"),
         "--migration", str(out), "m6hr:M6-HR:MINSP-M6HR-3PH"],
        check=True, capture_output=True, cwd=BACKEND)
    assert out.read_text() == CONTROLS.read_text()


def test_the_controls_migration_stays_inside_its_own_sections():
    """Its post-conditions are asserted about M6-HR only. Asserted globally, this migration was
    blocked by other sections' already-approved dropdowns and by a pre-existing defect elsewhere
    (MINSP-M4HR-3PH-BUFFERS order 5 is a group heading marked required in production) - neither of
    which is this migration's to fix. Inside M6-HR nothing is relaxed."""
    text = CONTROLS.read_text()
    assert "s.code IN ('M6-HR')" in text
    assert "dropdown(s) exist on these Minor sections outside the approved set" in text
    # The old unscoped phrasing must not come back.
    assert "dropdown(s) exist on Minor templates outside the approved set" not in text
