"""Pure, DB-free tests for scripts/seed_3phase_tb_ta_template.py's build_field_specs().

These exercise the CSV -> TemplateField-spec derivation directly (no database, no SQLAlchemy
models) - see that module's own docstring on why build_field_specs() is kept separate from
run_seed() precisely so this kind of check is possible without touching a database.

Covers the BLOCK_4 SN 20 structural fix: the source's single 296-char bundled row ("Brake test
loco (OK/Not OK)- Are the bogies...- ...") is modelled as a 4-child sub-group in the CSV
(scripts/data/3phase_tb_ta_template_model.csv), the same established pattern already used for the
4 other source sub-groups (BLOCK_1 SN 8, BLOCK_1 SN 20, BLOCK_3 SN 15, BLOCK_5 SN 1).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from seed_3phase_tb_ta_template import build_field_specs  # noqa: E402


def _specs():
    return build_field_specs()


def test_no_field_label_exceeds_varchar_255():
    specs = _specs()
    over_limit = [s for s in specs if len(s["field_label"]) > 255]
    assert over_limit == [], (
        f"field_label(s) exceeding varchar(255): "
        f"{[(s['field_key'], len(s['field_label'])) for s in over_limit]}"
    )


def test_all_field_keys_unique():
    specs = _specs()
    keys = [s["field_key"] for s in specs]
    assert len(keys) == len(set(keys))


def test_display_order_strictly_sequential_from_one():
    specs = _specs()
    assert [s["display_order"] for s in specs] == list(range(1, len(specs) + 1))


def test_hierarchy_has_no_orphans():
    specs = _specs()
    keys = {s["field_key"] for s in specs}
    for s in specs:
        parent = s.get("parent_key")
        if parent is not None:
            assert parent in keys, f"{s['field_key']} references missing parent {parent}"


def test_leaf_count_increased_by_exactly_three_vs_old_model():
    """Old model: 214 total / 9 groups / 205 leaves (one 296-char BLOCK_4 SN 20 leaf).
    New model splits that one leaf into 1 group + 4 leaves: net +1 group, +3 leaves, +4 total."""
    specs = _specs()
    groups = [s for s in specs if s["field_type"] == "group"]
    leaves = [s for s in specs if s["field_type"] != "group"]
    assert len(groups) == 10
    assert len(leaves) == 208
    assert len(specs) == 218


def test_block_4_sn20_is_a_parent_group_with_four_children_in_source_order():
    specs = _specs()
    by_key = {s["field_key"]: s for s in specs}

    parent = by_key["block_4_sn20"]
    assert parent["field_type"] == "group"
    assert parent["field_label"] == "Brake test loco (OK/Not OK)"

    child_keys = ["block_4_sn20a", "block_4_sn20b", "block_4_sn20c", "block_4_sn20d"]
    for key in child_keys:
        assert by_key[key]["parent_key"] == "block_4_sn20"

    # Source order preserved: parent immediately followed by its 4 children, in sequence.
    orders = [by_key["block_4_sn20"]["display_order"]] + [by_key[k]["display_order"] for k in child_keys]
    assert orders == sorted(orders)
    assert orders[-1] - orders[0] == 4

    assert by_key["block_4_sn20a"]["field_label"] == "Are the bogies isolating cock in normal position"
    assert by_key["block_4_sn20b"]["field_label"] == (
        "Are the brake applied normally with independent air brake handle"
    )
    assert by_key["block_4_sn20c"]["field_label"] == "Is the Asst. Driver's emergency brake working"

    child_d = by_key["block_4_sn20d"]
    assert child_d["field_label"] == (
        "As per Technical inst. No. WAG9/05/36 Dt-10/05/05 Loco should not move on 150 KN, "
        "but for 100KN for WAP5"
    )
    # Both model-specific thresholds preserved verbatim, neither dropped nor merged/rounded.
    assert "150 KN" in child_d["standard_value"]
    assert "WAG9" in child_d["standard_value"] or "WAG-9" in child_d["standard_value"]
    assert "100 KN" in child_d["standard_value"]
    assert "WAP5" in child_d["standard_value"]
    assert child_d["unit"] == "KN"


def test_block_1_sn20_source_gap_preserved_no_synthetic_d():
    """A DIFFERENT SN 20 (BLOCK_1, not the BLOCK_4 one being split here): the source itself skips
    sub-item 'd' (sequence runs a, b, c, e, ...). Must never be silently back-filled."""
    specs = _specs()
    keys = {s["field_key"] for s in specs}
    assert not any(k.startswith("block_1_sn20d") for k in keys)
    assert any(k.startswith("block_1_sn20c") for k in keys)
    assert any(k.startswith("block_1_sn20e") for k in keys)


def test_no_applicability_concern_leaked_into_specs():
    """build_field_specs() only ever produces TemplateField specs - it has no notion of
    applicability, TEST_BEFORE/TEST_AFTER, or per-stage coupling. Independent stage values follow
    from separate ChecksheetHeader rows sharing this one template, never from anything here."""
    specs = _specs()
    for s in specs:
        assert "applicability" not in s
        assert "workflow_stage_type" not in s
