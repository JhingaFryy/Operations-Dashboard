"""Migration 077: M1-HR Pantograph field standardization, per performa.

These assert the MIGRATION FILE, not a live database. The migration is generated from a
production extract (the canonical state exists only in production - it was made by hand through
the Admin Dashboard), so what can be checked here is that the generated SQL says what it is
supposed to say and refuses what it is supposed to refuse. The behavioural proof is the
production-derived scratch run recorded in the report.

THE RULE UNDER TEST. Each manually edited 3-PHASE PT-1 template is canonical FOR ITS OWN
PERFORMA, propagated to that performa's 3-PHASE PT-2, CONVENTIONAL PT-1 and CONVENTIONAL PT-2.
The seven performas are seven different manufacturers' RDSO-approved documents and are never
merged into one another.
"""

import re
from pathlib import Path

import pytest

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "077_m1hr_pantograph_standardization.sql"
GENERATOR = Path(__file__).resolve().parents[1] / "scripts" / "build_pantograph_standardization_migration.py"


@pytest.fixture(scope="module")
def sql():
    return MIGRATION.read_text(encoding="utf-8")


# ------------------------------------------------------------- what it must not do --


def test_1_no_template_is_created(sql):
    assert "INSERT INTO checksheet_templates" not in sql
    assert "count(*) FROM checksheet_templates) <> b.templates" in sql


def test_2_no_equipment_slot_is_created(sql):
    assert "INSERT INTO minor_inspection_equipment" not in sql
    assert "count(*) FROM minor_inspection_equipment) <> b.minor_equipment" in sql


def test_2b_no_applicability_row_is_created(sql):
    assert "INSERT INTO checksheet_template_applicability" not in sql


def test_3_no_stored_answer_is_written(sql):
    """History is never rewritten - not the values, and not by deletion."""
    assert "UPDATE checksheet_value" not in sql
    assert "DELETE FROM checksheet_value" not in sql
    assert "INSERT INTO checksheet_value" not in sql


def test_4_no_template_field_is_deleted(sql):
    """0 fields are retired by this migration; nothing is removed, so no historical answer can
    be orphaned."""
    assert "DELETE FROM template_fields" not in sql


def test_5_no_checksheet_or_signature_is_touched(sql):
    for forbidden in ("UPDATE checksheet_header", "DELETE FROM checksheet_header",
                      "UPDATE digital_signatures", "DELETE FROM digital_signatures"):
        assert forbidden not in sql, forbidden


def test_6_provenance_columns_are_never_rewritten(sql):
    """source_serial_no / source_page / source_schedule_label identify the printed performa row
    and are never updated.

    NOTE: the migration DOES update minor_inspection_checkpoint.display_order - that is
    ORDERING, not provenance, and it drives the printed PDF's checkpoint order. The first draft
    updated only template_fields.display_order, which left the PDF order stale and caused the
    production failure on uq_minor_inspection_checkpoint_order. So this asserts the narrower,
    correct thing: every checkpoint UPDATE touches display_order and nothing else.
    """
    for stmt in re.findall(r"UPDATE minor_inspection_checkpoint SET [^;]*;", sql):
        assert "display_order" in stmt
        for provenance in ("source_serial_no", "source_page", "source_schedule_label",
                           "template_id", "template_field_id",
                           "minor_inspection_equipment_id"):
            assert provenance not in stmt.split("WHERE")[0], (provenance, stmt[:120])


def test_7_no_node_is_moved_between_templates(sql):
    assert not re.search(r"UPDATE template_fields SET[^;]*template_id\s*=", sql, re.S)


# ------------------------------------------------------------------ the ZPT trap --


def test_8_the_zpt_template_is_excluded(sql):
    """MINSP-M1HR-CONV-ZPT is a DIFFERENT equipment slot that happens to contain the letters
    'PT'. A LIKE 'MINSP-M1HR-%PT%' filter matches it, which would have broken both the
    pre-flight count and the final structural assertion against production."""
    assert "'MINSP-M1HR-%PT%'" not in sql
    assert r"MINSP-M1HR-%-HRPT\_PT\_%" in sql


# ------------------------------------------------------------- safety assertions --


def test_9_it_asserts_the_expected_before_state(sql):
    assert "expected 28 active Pantograph templates" in sql
    # The count is a RAISE parameter, not inlined into the message text.
    assert "expected % Pantograph template_fields" in sql
    assert "was taken', 1205;" in sql


def test_10_a_rerun_is_refused_before_anything_is_written(sql):
    """The field-count guard sits in the pre-flight DO block, ahead of every write, so a second
    run fails without inserting its 39 fields again."""
    # Anchor on the first statement that WRITES, not on a phrase that also appears in the
    # header comment above the pre-flight.
    preflight = sql[: sql.index("UPDATE template_fields SET")]
    assert "expected % Pantograph template_fields" in preflight
    assert "migration 077 has already been applied" in preflight
    assert "INSERT INTO template_fields" not in preflight


def test_11_it_refuses_a_pre_existing_boolean_field(sql):
    assert "a boolean Pantograph field already exists - refusing" in sql


def test_12_no_boolean_technician_field_is_introduced(sql):
    assert "field_type = 'boolean'" not in sql.replace("f.field_type = 'boolean'", "")
    assert "a boolean technician field was introduced" in sql


def test_13_it_fingerprints_answers_and_pdf_paths_both_sides(sql):
    assert sql.count("answer_fingerprint") >= 2
    assert sql.count("pdf_fingerprint") >= 2
    assert "a stored answer changed - history must be untouched" in sql
    assert "a checksheet pdf_path changed" in sql


def test_14_it_asserts_the_four_templates_end_up_identical(sql):
    assert "still differ across the four templates of their performa" in sql


def test_15_it_is_one_transaction(sql):
    # The file opens with its provenance header, so BEGIN; is the first STATEMENT, not the
    # first line.
    statements = [l for l in sql.split("\n") if l.strip() and not l.lstrip().startswith("--")]
    assert statements[0].strip() == "BEGIN;"
    assert statements[-1].strip() == "COMMIT;"


# ------------------------------------------------------------ the propagation shape --


def test_16_it_updates_the_expected_number_of_fields(sql):
    # 894 propagation updates + 42 cosmetic normalisations (option spellings and
    # standard-value punctuation, applied across every Pantograph template).
    assert len(re.findall(r"^UPDATE template_fields SET ", sql, re.M)) == 894 + 42


def test_17_it_adds_exactly_39_fields_to_existing_templates(sql):
    """13 canonical additions x 3 targets. Added to templates selected by code - never created."""
    assert len(re.findall(r"INSERT INTO template_fields", sql)) == 39
    assert len(re.findall(r"INSERT INTO minor_inspection_checkpoint", sql)) == 39


def test_18_added_checkpoints_carry_no_source_serial(sql):
    """The added fields are editorial splits of a printed row, not rows on the performa, so their
    provenance is NULL - exactly like the canonical fields they copy."""
    for block in re.findall(r"INSERT INTO minor_inspection_checkpoint.*?;", sql, re.S):
        assert "NULL, NULL, NULL," in block


def test_19_option_casing_is_normalized_not_invented(sql):
    """Only the casing of an existing list changes; no new option value appears."""
    assert "Option lists that drifted into several casings" in sql
    assert "No crack/No flashing, Crack/Flashing" in sql


def test_20_the_seven_performas_inspection_content_is_never_merged(sql):
    """The documented reason, kept in the migration so a later reader cannot mistake this for an
    incomplete standardization."""
    assert "inspection CONTENT is never merged" in sql
    assert "MERSEN" in sql and "Schunk" in sql
    # The three kinds of genuine difference that are preserved, named in the file itself.
    assert "3.8-4.2 / 4.5-5.5 / 4.8-5.2 / 5.4-5.8 kg/cm2" in sql
    assert "RDSO MS 511" in sql and "RDPT" in sql


def test_20b_no_text_field_is_converted_to_a_dropdown(sql):
    """The 55 remaining text fields are measurements and identifiers, not categorical results.
    Converting them for uniformity would mean inventing options for a pressure reading."""
    assert "NO TEXT FIELD IS CONVERTED TO A DROPDOWN" in sql
    assert "None is a categorical result, so none gets invented options" in sql


def test_20c_genuinely_different_option_sets_survive(sql):
    """Only SAME-SET spelling variants collapse. Schunk's third choice is an inspection
    difference, not a spelling one."""
    assert "Changed" in sql
    assert "Lists whose SETS genuinely differ are never merged" not in sql  # that text is in the generator
    assert "offers a third choice, 'Changed'" in sql


def test_21_the_generator_is_reproducible(sql, tmp_path):
    """Regenerating from the same extract must produce the same file - otherwise the reviewed
    SQL and the shipped SQL can differ."""
    import subprocess, shutil

    backup = tmp_path / "077.sql"
    shutil.copy(MIGRATION, backup)
    try:
        subprocess.run(
            ["python3", str(GENERATOR), str(MIGRATION.parents[1] / "pantograph_extract.txt")],
            cwd=MIGRATION.parents[1], check=True, capture_output=True,
        )
        assert MIGRATION.read_text(encoding="utf-8") == sql
    finally:
        shutil.copy(backup, MIGRATION)


def test_22_historical_free_text_is_documented_as_preserved(sql):
    assert "They are NOT rewritten" in sql
    assert "196" in sql
