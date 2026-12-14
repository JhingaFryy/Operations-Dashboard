"""Generate the forward migration that reconciles production's Minor Inspection UI controls to the
approved, source-controlled state in scripts/data/minor_inspection/*.json.

    python scripts/build_minor_ui_controls_migration.py \
        --migration migrations/041_minor_inspection_ui_controls.sql \
        m1hr:M1-HR:MINSP-M1HR-3PH m2hr:M2-HR:MINSP-M2HR-3PH m35cp:M35-CP:MINSP-M35CP-3PH

Why a separate generator: the seed migrations (029/032/034/...) are already applied and must keep
regenerating byte-identically, so build_minor_inspection_seed.py deliberately ignores the `ui`
block. This script turns that same block into the one forward migration that changes production's
CONTROLS - field_type and options - and nothing else.

What it may write:
  * field_type  ('select' where ui.input_type is select, 'text' where a row has no ui, 'group' for
    a heading that must never be answerable)
  * options     (the approved option list, or NULL for text/group)
  * field_label ONLY for rows listed in LABEL_RESTORES below - an explicitly approved restoration of
    authoritative source text that was edited in production, guarded on both old and new value.

What it must never touch: schedules, applicability, required flags, display order, parent
relationships, template ownership, standards, checkpoint serials, equipment, templates, or any
minor_inspection_* provenance row. Every one of those is asserted unchanged before COMMIT.
"""

import argparse
import importlib.util
import json
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "build_minor_inspection_seed", BACKEND / "scripts" / "build_minor_inspection_seed.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

# Approved source-text restorations: (template_code, display_order) -> (expected_now, restore_to).
# Production was edited through the template editor without source evidence; the seed JSON is
# authoritative. Both values are asserted in the migration, so it aborts if production says
# anything else.
LABEL_RESTORES = {
    ("MINSP-M2HR-3PH-A", 1): ("Ensure the proper condition of VCD.",
                              "Ensure the proper function of VCD."),
}


def rows_for(source: Path, prefix: str):
    """(template_code, display_order, field_type, options, activity, standard) for every row."""
    data = gen.load(source)
    out = []
    for e in data["equipment"]:
        for perf in e["performas"]:
            tc = gen.template_code(prefix, e, perf)
            for c in perf["checkpoints"]:
                ui = c.get("ui") or {}
                if c["is_group"]:
                    field_type, options = "group", None
                elif ui.get("input_type") == "select":
                    field_type, options = "select", ", ".join(ui["options"])
                else:
                    field_type, options = gen.RESULT_FIELD_TYPE, None
                out.append((tc, c["display_order"], field_type, options, c["activity"],
                            c.get("standard")))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("sections", nargs="+", help="name:SECTION-CODE:TEMPLATE-PREFIX")
    ap.add_argument("--migration", type=Path, required=True)
    args = ap.parse_args()

    targets = []
    prefixes_invoked = []
    for spec in args.sections:
        name, section_code, prefix = spec.split(":")
        prefixes_invoked.append(prefix)
        targets.append((section_code, rows_for(
            BACKEND / "scripts" / "data" / "minor_inspection" / f"{name}_3phase_v1.json", prefix)))

    # A restoration belongs to the section it names, so it is emitted only when THIS invocation
    # covers that section. Without this every later single-section migration would re-carry M2-HR's
    # already-applied restoration and reach outside its own scope. Regeneration of 041 is
    # unaffected: that invocation names M2-HR, so its restore is still included.
    global LABEL_RESTORES
    LABEL_RESTORES = {
        key: value for key, value in LABEL_RESTORES.items()
        if any(key[0].startswith(p) for p in prefixes_invoked)
    }

    # Every post-condition below is asserted about THE SECTIONS THIS MIGRATION RECONCILES.
    # Asserted globally, a single-section migration was blocked by other sections' data -
    # by their own already-approved dropdowns, and by a pre-existing defect elsewhere
    # (MINSP-M4HR-3PH-BUFFERS order 5 is a group heading marked required in production).
    # Neither is this migration's to fix, and refusing to apply because of them hid the
    # real defect instead of reporting it. Within its own sections nothing is relaxed.
    sections_sql = ", ".join(gen.q(sc) for sc, _rows in targets)

    all_rows = [r for _s, rows in targets for r in rows]
    selects = [r for r in all_rows if r[2] == "select"]
    texts = [r for r in all_rows if r[2] == "text"]
    groups = [r for r in all_rows if r[2] == "group"]
    prefixes = sorted({r[0].rsplit("-", 1)[0] if r[0].count("-") > 3 else r[0] for r in all_rows})

    w = []
    a = w.append
    a(f"-- {args.migration.name}")
    a("--")
    a("-- GENERATED by scripts/build_minor_ui_controls_migration.py from")
    a("-- scripts/data/minor_inspection/*.json. Do not edit by hand - edit the JSON and regenerate.")
    a("--")
    a("-- Reconciles production's Minor Inspection UI CONTROLS to the approved source-controlled")
    a("-- state for " + ", ".join(s for s, _ in targets) + ".")
    a("--")
    a(f"--   {len(selects)} rows become (or stay) select with their approved options")
    a(f"--   {len(texts)} rows become (or stay) a typed text result")
    a(f"--   {len(groups)} rows become (or stay) a non-answerable group heading")
    a(f"--   {len(LABEL_RESTORES)} approved source-text restoration(s), guarded on old AND new text")
    a("--")
    a("-- Touches ONLY template_fields.field_type, template_fields.options and the one restored")
    a("-- field_label. Schedules, applicability, required flags, display order, parent links,")
    a("-- template ownership, standards, checkpoint serials, equipment, templates and every")
    a("-- minor_inspection_* provenance row are asserted unchanged before COMMIT.")
    a("--")
    a("-- Historical migrations 029, 032 and 034 are NOT edited: this is a forward reconciliation.")
    a("--")
    a("--   psql \"$PGURL\" -X -v ON_ERROR_STOP=1 -f migrations/" + args.migration.name)
    a("")
    a("BEGIN;")
    a("")
    a("-- The rows whose source text is being restored are excluded from the untouched-label digest.")
    a("CREATE TEMP TABLE _restore_target ON COMMIT DROP AS")
    a("SELECT f.id AS field_id FROM template_fields f")
    a("  JOIN checksheet_templates t ON t.id = f.template_id")
    a(" WHERE " + (" OR ".join(
        f"(t.template_code = {gen.q(tc)} AND f.display_order = {order})"
        for (tc, order) in LABEL_RESTORES) or "FALSE") + ";")
    a("")
    a("CREATE TEMP TABLE _baseline ON COMMIT DROP AS SELECT")
    for label, expr in (
        ("template_fields", "SELECT count(*) FROM template_fields"),
        ("templates", "SELECT count(*) FROM checksheet_templates"),
        ("mi_equipment", "SELECT count(*) FROM minor_inspection_equipment"),
        ("mi_checkpoint", "SELECT count(*) FROM minor_inspection_checkpoint"),
        ("mi_schedule", "SELECT count(*) FROM minor_inspection_checkpoint_schedule"),
        ("mi_instance_field", "SELECT count(*) FROM minor_inspection_instance_field"),
        ("applicability", "SELECT count(*) FROM checksheet_template_applicability"),
        ("checksheet_values", "SELECT count(*) FROM checksheet_value"),
        ("required_true", "SELECT count(*) FROM template_fields WHERE required"),
        ("label_digest", "SELECT md5(string_agg(f.id || ':' || f.field_label || ':' || "
                         "coalesce(f.standard_value,'') || ':' || f.display_order || ':' || "
                         "f.required || ':' || coalesce(f.parent_field_id::text,'') || ':' || "
                         "f.template_id, '|' ORDER BY f.id)) FROM template_fields f "
                         "WHERE f.id NOT IN (SELECT field_id FROM _restore_target)"),
    ):
        a(f"    ({expr}) AS {label}" + ("," if label != "label_digest" else ";"))
    a("")
    a("-- The approved target state, straight from the source JSON.")
    a("CREATE TEMP TABLE _target (template_code text, display_order int, field_type text,")
    a("                          options text, activity text) ON COMMIT DROP;")
    a("INSERT INTO _target (template_code, display_order, field_type, options, activity) VALUES")
    for i, (tc, order, field_type, options, activity, _std) in enumerate(all_rows):
        end = "," if i < len(all_rows) - 1 else ";"
        a(f"    ({gen.q(tc)}, {order}, {gen.q(field_type)}, "
          f"{gen.q(options) if options is not None else 'NULL'}, {gen.q(activity)}){end}")
    a("")
    a("CREATE TEMP TABLE _plan ON COMMIT DROP AS")
    a("SELECT f.id AS field_id, t.template_code, f.display_order, f.field_type AS old_type,")
    a("       f.options AS old_options, tg.field_type AS new_type, tg.options AS new_options")
    a("  FROM _target tg")
    a("  JOIN checksheet_templates t ON t.template_code = tg.template_code")
    a("  JOIN template_fields f ON f.template_id = t.id AND f.display_order = tg.display_order;")
    a("")
    a("DO $$")
    a("DECLARE n int; missing int;")
    a("BEGIN")
    a(f"  SELECT count(*) INTO n FROM _plan;")
    a(f"  SELECT {len(all_rows)} - n INTO missing;")
    a("  IF missing <> 0 THEN")
    a("    RAISE EXCEPTION 'expected % source rows to match production, % did not',")
    a(f"      {len(all_rows)}, missing;")
    a("  END IF;")
    a("  SELECT count(*) INTO n FROM _plan WHERE old_type IS DISTINCT FROM new_type")
    a("     OR coalesce(old_options,'') IS DISTINCT FROM coalesce(new_options,'');")
    a("  RAISE NOTICE 'UI control changes to apply: %', n;")
    a("  IF n = 0 AND NOT EXISTS (")
    a("       SELECT 1 FROM template_fields f JOIN checksheet_templates t ON t.id = f.template_id")
    a("        WHERE " + (" OR ".join(
        f"(t.template_code = {gen.q(tc)} AND f.display_order = {order} AND f.field_label = {gen.q(old)})"
        for (tc, order), (old, _new) in LABEL_RESTORES.items()) or "FALSE") + ") THEN")
    a(f"    RAISE EXCEPTION '{args.migration.name} already applied (controls reconciled"
      " and source text restored)';")
    a("  END IF;")
    # Scoped to the sections THIS migration reconciles. Unscoped, the guard also counted the
    # dropdowns that earlier UI-control migrations approved for other sections (041 for M1-HR /
    # M2-HR / M35-CP, 067 for M7-HR), so every later single-section migration refused to apply.
    # Inside its own sections the guard is unchanged: an unapproved dropdown there still aborts.
    a("  -- Nothing outside the approved set may be a dropdown, within the sections this")
    a("  -- migration reconciles. Other sections' own approved controls are not this migration's")
    a("  -- business and are left alone.")
    a("  SELECT count(*) INTO n FROM template_fields f")
    a("    JOIN checksheet_templates t ON t.id = f.template_id")
    a("    JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id")
    a("    JOIN sections s ON s.id = e.section_id")
    a("   WHERE f.field_type = 'select'")
    a("     AND s.code IN (" + ", ".join(gen.q(sc) for sc, _rows in targets) + ")")
    a("     AND f.id NOT IN (SELECT field_id FROM _plan);")
    a("  IF n <> 0 THEN")
    a("    RAISE EXCEPTION '% dropdown(s) exist on these Minor sections outside the approved set', n;")
    a("  END IF;")
    a("END $$;")
    a("")
    for (tc, order), (old, new) in LABEL_RESTORES.items():
        a("-- Approved source-text restoration (guarded on both the current and the restored text).")
        a("DO $$")
        a("DECLARE v_label text;")
        a("BEGIN")
        a("  SELECT f.field_label INTO v_label FROM template_fields f")
        a("    JOIN checksheet_templates t ON t.id = f.template_id")
        a(f"   WHERE t.template_code = {gen.q(tc)} AND f.display_order = {order};")
        a(f"  IF v_label = {gen.q(new)} THEN")
        a("    RAISE NOTICE 'source text already restored';")
        a(f"  ELSIF v_label IS DISTINCT FROM {gen.q(old)} THEN")
        a("    RAISE EXCEPTION 'unexpected text % - refusing to restore', v_label;")
        a("  ELSE")
        a(f"    UPDATE template_fields f SET field_label = {gen.q(new)}")
        a("      FROM checksheet_templates t")
        a(f"     WHERE t.id = f.template_id AND t.template_code = {gen.q(tc)}")
        a(f"       AND f.display_order = {order};")
        a("  END IF;")
        a("END $$;")
        a("")
    a("UPDATE template_fields f")
    a("   SET field_type = p.new_type,")
    a("       options = p.new_options")
    a("  FROM _plan p")
    a(" WHERE f.id = p.field_id")
    a("   AND (f.field_type IS DISTINCT FROM p.new_type")
    a("        OR coalesce(f.options,'') IS DISTINCT FROM coalesce(p.new_options,''));")
    a("")
    a("DO $$")
    a("DECLARE b record; n int; restored int;")
    a("BEGIN")
    a("  SELECT * INTO b FROM _baseline;")
    a("")
    a("  SELECT count(*) INTO n FROM _plan p JOIN template_fields f ON f.id = p.field_id")
    a("   WHERE f.field_type IS DISTINCT FROM p.new_type")
    a("      OR coalesce(f.options,'') IS DISTINCT FROM coalesce(p.new_options,'');")
    a("  IF n <> 0 THEN RAISE EXCEPTION '% field(s) did not reach the approved control', n; END IF;")
    a("")
    a("  SELECT count(*) INTO n FROM template_fields f")
    a("    JOIN checksheet_templates t ON t.id = f.template_id")
    a("    JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id")
    a("    JOIN sections s ON s.id = e.section_id")
    a("   WHERE f.field_type = 'select' AND s.code IN (" + sections_sql + ")")
    a("     AND (f.options IS NULL OR array_length(string_to_array(f.options, ','), 1) < 2);")
    a("  IF n <> 0 THEN RAISE EXCEPTION '% dropdown(s) have fewer than two options', n; END IF;")
    a("")
    a("  SELECT count(*) INTO n FROM template_fields f")
    a("    JOIN minor_inspection_checkpoint c ON c.template_field_id = f.id")
    a("    JOIN checksheet_templates t ON t.id = f.template_id")
    a("    JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id")
    a("    JOIN sections s ON s.id = e.section_id")
    a("   WHERE f.field_type = 'group' AND f.required AND s.code IN (" + sections_sql + ");")
    a("  IF n <> 0 THEN RAISE EXCEPTION '% group heading(s) are required', n; END IF;")
    a("")
    a("  -- Everything that is NOT a control must be exactly as it was.")
    a("  IF (SELECT count(*) FROM template_fields) <> b.template_fields THEN RAISE EXCEPTION 'template_fields count changed'; END IF;")
    a("  IF (SELECT count(*) FROM checksheet_templates) <> b.templates THEN RAISE EXCEPTION 'templates changed'; END IF;")
    a("  IF (SELECT count(*) FROM minor_inspection_equipment) <> b.mi_equipment THEN RAISE EXCEPTION 'minor equipment changed'; END IF;")
    a("  IF (SELECT count(*) FROM minor_inspection_checkpoint) <> b.mi_checkpoint THEN RAISE EXCEPTION 'checkpoints changed'; END IF;")
    a("  IF (SELECT count(*) FROM minor_inspection_checkpoint_schedule) <> b.mi_schedule THEN RAISE EXCEPTION 'schedule rows changed'; END IF;")
    a("  IF (SELECT count(*) FROM minor_inspection_instance_field) <> b.mi_instance_field THEN RAISE EXCEPTION 'instance fields changed'; END IF;")
    a("  IF (SELECT count(*) FROM checksheet_template_applicability) <> b.applicability THEN RAISE EXCEPTION 'applicability changed'; END IF;")
    a("  IF (SELECT count(*) FROM checksheet_value) <> b.checksheet_values THEN RAISE EXCEPTION 'checksheet values changed'; END IF;")
    a("  IF (SELECT count(*) FROM template_fields WHERE required) <> b.required_true THEN RAISE EXCEPTION 'required flags changed'; END IF;")
    a("")
    a("  -- Labels, standards, order, required, parent and ownership: unchanged apart from the")
    a("  -- approved restoration(s) above.")
    a("  IF (SELECT md5(string_agg(f.id || ':' || f.field_label || ':' || coalesce(f.standard_value,'')")
    a("        || ':' || f.display_order || ':' || f.required || ':' || coalesce(f.parent_field_id::text,'')")
    a("        || ':' || f.template_id, '|' ORDER BY f.id)) FROM template_fields f")
    a("       WHERE f.id NOT IN (SELECT field_id FROM _restore_target)) IS DISTINCT FROM b.label_digest THEN")
    a("    RAISE EXCEPTION 'a label, standard, order, required flag, parent or owner changed outside the approved restoration';")
    a("  END IF;")
    for (tc, order), (_old, new) in LABEL_RESTORES.items():
        a("  SELECT count(*) INTO restored FROM template_fields f")
        a("    JOIN checksheet_templates t ON t.id = f.template_id")
        a(f"   WHERE t.template_code = {gen.q(tc)} AND f.display_order = {order}")
        a(f"     AND f.field_label = {gen.q(new)};")
        a("  IF restored <> 1 THEN RAISE EXCEPTION 'the approved source text was not restored'; END IF;")
    a("")
    a("  RAISE NOTICE 'UI controls reconciled: % select, % text, % group (source-controlled)',")
    a(f"    {len(selects)}, {len(texts)}, {len(groups)};")
    a("END $$;")
    a("")
    a("COMMIT;")

    args.migration.write_text("\n".join(w) + "\n")
    print(f"wrote {args.migration} "
          f"({len(selects)} select / {len(texts)} text / {len(groups)} group, "
          f"{len(LABEL_RESTORES)} label restoration)")


if __name__ == "__main__":
    main()
