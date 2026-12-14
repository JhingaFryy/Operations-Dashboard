"""Migration 043: restoring one manually edited Minor Inspection field to its source state.

Field 20379 (M35-CP Compressor, printed S.No. 1.1) was turned back into a dropdown by hand on
2026-09-19 at 15:23, AFTER migration 041 had reconciled it to free text. The source JSON carries no
ui block for that checkpoint, so free text is the approved control and the manual edit was never
approved.

043 reverses exactly that one edit. It is deliberately narrow: it names the field id, proves the
field still belongs to the template the seed put it in, refuses unless the field is in the KNOWN
drifted state, refuses if any answer has been recorded against it, and verifies afterwards that
every other field in the database is byte-for-byte unchanged.
"""

import hashlib
import re
from pathlib import Path

from tests.minor_inspection_fixtures import DATA, generator

BACKEND = Path(__file__).resolve().parents[1]
MIGRATION = BACKEND / "migrations" / "043_restore_minor_field_20379.sql"
UI_MIGRATION = BACKEND / "migrations" / "041_minor_inspection_ui_controls.sql"
FIELD_ID = 20379
TEMPLATE_ID = 321
DRIFTED_OPTIONS = "Check found normal, Abnormal"
# Pinned literal: 041 is applied in production and must never be edited again.
UI_MIGRATION_SHA = "1f4e1ac9c695dc73ae4335c1510ca1a836757d7bde25b5f36e66f66595993338"


def _body():
    return MIGRATION.read_text()


# ------------------------------------------------------- what the source actually specifies ---

def test_the_source_json_specifies_free_text_for_this_checkpoint():
    """The whole justification for 043: the transcribed performa proposes no dropdown here."""
    data = generator.load(DATA / "m35cp_3phase_v1.json")
    rows = [c for e in data["equipment"] for p in e["performas"] for c in p["checkpoints"]]
    row = next(c for c in rows if c.get("sr") == "1.1")

    assert row.get("ui") is None
    assert row["activity"].startswith("Check the compressor for external damage/")
    assert generator.RESULT_FIELD_TYPE == "text"


def test_no_approved_dropdown_anywhere_in_the_source_uses_the_drifted_options():
    """"Check found normal, Abnormal" is not an approved option list in any section."""
    for name in ("m1hr_3phase", "m2hr_3phase", "m35aux_3phase", "m35cp_3phase", "m35tm_3phase",
                 "m4hr_3phase", "m1hr_conventional"):
        data = generator.load(DATA / f"{name}_v1.json")
        for e in data["equipment"]:
            for p in e["performas"]:
                for c in p["checkpoints"]:
                    options = (c.get("ui") or {}).get("options")
                    assert options != ["Check found normal", "Abnormal"], (name, c.get("sr"))


# --------------------------------------------------------------------- the migration shape ---

def test_043_restores_exactly_one_field_to_text_with_no_options():
    body = _body()
    updates = re.findall(r"UPDATE\s+template_fields", body)

    assert len(updates) == 1
    assert "SET field_type = 'text', options = NULL" in body
    assert f"WHERE id = {FIELD_ID} AND template_id = {TEMPLATE_ID}" in body
    assert "AND field_type = 'select'" in body
    assert f"AND options = '{DRIFTED_OPTIONS}'" in body


def test_043_is_guarded_on_identity_ownership_and_the_known_drift():
    body = _body()

    assert "field 20379 does not exist" in body
    assert "expected 321" in body and "MINSP-M35CP-3PH-COMPRESSOR" in body
    assert "expected 2" in body                                   # display_order
    assert "Check the compressor for external damage/" in body    # printed activity
    assert "not the drifted ''select''" in body
    assert "not the known drift" in body
    assert "Minor checkpoint provenance rows" in body


def test_043_refuses_when_an_answer_has_been_recorded_against_the_field():
    body = _body()

    assert "FROM checksheet_value WHERE field_id = 20379" in body
    assert "refusing to change its control" in body


def test_043_proves_no_other_field_changed():
    body = _body()

    assert "other_fields_digest" in body
    assert "WHERE id <> 20379" in body
    assert "another field changed - refusing to commit" in body
    for guard in ("select count did not fall by exactly one",
                  "text count did not rise by exactly one",
                  "group count changed", "field count changed",
                  "checkpoints changed", "recorded answers changed"):
        assert guard in body, guard


def test_043_is_second_run_refusing():
    """Once restored the field is 'text', so the drifted-state guard stops a second run."""
    body = _body()

    assert "is already field_type %, not the drifted ''select'' - nothing to restore" in body


def test_043_deletes_nothing_and_touches_no_other_table():
    body = _body()

    assert not re.search(r"\bDELETE\s+FROM\b", body) and not re.search(r"\bTRUNCATE\b", body)
    assert "setval" not in body
    assert "INSERT INTO" not in body
    # The only DROP is the generator-style temp baseline.
    assert all("ON COMMIT DROP" in line for line in body.splitlines() if "DROP" in line)
    for table in ("minor_inspection_checkpoint_schedule", "checksheet_template_applicability",
                  "minor_inspection_equipment", "checksheet_templates", "shed_visits"):
        assert f"UPDATE {table}" not in body and f"DELETE FROM {table}" not in body, table
    assert body.count("BEGIN;") == 1 and body.rstrip().endswith("COMMIT;")


def test_043_leaves_the_other_approved_m35cp_dropdown_alone():
    """20382 ("Cleaned, Not Cleaned") is an APPROVED control and must survive untouched."""
    body = _body()

    assert "20382" not in body
    assert "Cleaned, Not Cleaned" not in body


def test_043_does_not_modify_migration_041():
    """041 stays exactly as applied; 043 is a forward correction, never a rewrite of history."""
    body = _body()

    assert "041" in body                                   # referenced in the explanation only
    assert "041_minor_inspection_ui_controls" not in body
    # 041 still carries the reconciliation it was applied with.
    ui = UI_MIGRATION.read_text()
    assert "UPDATE template_fields" in ui
    assert hashlib.sha256(UI_MIGRATION.read_bytes()).hexdigest() == UI_MIGRATION_SHA
