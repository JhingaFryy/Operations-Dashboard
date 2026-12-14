"""Build a MAJOR-schedule checksheet seed migration (and audit) from ONE common source definition.

    python scripts/build_major_template_migration.py \
        scripts/data/major/m35_cp_crc150_common_v1.json \
        --migration migrations/050_seed_m35cp_cpa_crc150_major.sql \
        --audit scripts/data/major/m35_cp_crc150_common_v1.audit.json

MAJOR is NOT Minor Inspection. Major work is resolved by BL-DCMS from the legacy model (see
app/services/major_checksheet_work_service.py): section_equipment_map (section + equipment + locomotive
technology, display vocabulary '3-Phase' / 'Conventional') and checksheet_templates.equipment_id +
.technology, the technology matched EXACTLY. There is no applicability table, no workflow stage, no
IOH/TOH scoping (work_type is header metadata) and no minor_inspection_* row. Nothing here touches any
of those.

A performa common to both technologies is written ONCE (fields[]) and materialised by materialize[] into
one technology-scoped template per technology, each on its own equipment record mapped to the section.
A COMMON template is deliberately not used: the resolver would never offer it as work.

Field tree: each node is {key, label, type, required, unit, standard, min, max, decimal_precision,
options, help, children}. Groups are non-answerable headings (required false). Nothing is invented:
min / max / unit / Standard are written only when the node declares them.

The SQL inserts fields depth by depth (parents first, children joined to their parent by field_key), so
it contains no UPDATE at all. It is guarded (refuses on any unexpected pre-state and on a second run)
and verifies its own result, including byte fingerprints of every pre-existing Major row, before COMMIT.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

FIELD_TYPES = {"text", "textarea", "number", "numeric_range", "group", "select", "radio", "checkbox",
               "date", "datetime", "boolean"}
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,99}$")


def q(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def flatten(nodes, parent=None, depth=0, out=None):
    """Tree -> [(node, parent_key, depth)] in display order."""
    out = [] if out is None else out
    for n in nodes:
        out.append((n, parent, depth))
        flatten(n.get("children", []), n["key"], depth + 1, out)
    return out


def load(path: Path) -> dict:
    data = json.loads(path.read_text())
    rows = flatten(data["fields"])
    keys = [n["key"] for n, _p, _d in rows]
    dupes = [k for k, c in Counter(keys).items() if c > 1]
    if dupes:
        raise SystemExit(f"duplicate field keys: {dupes}")
    for n, _parent, _depth in rows:
        if not KEY_RE.match(n["key"]):
            raise SystemExit(f"invalid field key {n['key']!r}")
        if n["type"] not in FIELD_TYPES:
            raise SystemExit(f"{n['key']}: unknown field type {n['type']!r}")
        if n["type"] == "group":
            if n.get("required") or n.get("children") is None:
                raise SystemExit(f"{n['key']}: a group has children and is never required")
        elif n.get("children"):
            raise SystemExit(f"{n['key']}: only a group may have children")
        if n["type"] in ("select", "radio"):
            options = n.get("options") or []
            if len(options) < 2 or len(set(options)) != len(options) or not all(str(o).strip() for o in options):
                raise SystemExit(f"{n['key']}: a select needs >= 2 distinct non-empty options")
        elif n.get("options"):
            raise SystemExit(f"{n['key']}: options only belong on a select/radio")
        if ("min" in n or "max" in n) and n["type"] != "numeric_range":
            raise SystemExit(f"{n['key']}: min/max only belong on a numeric_range")
        if n["type"] == "numeric_range" and "min" not in n and "max" not in n:
            raise SystemExit(f"{n['key']}: a numeric_range needs a printed limit; use number otherwise")
    codes = [m["equipment_code"] for m in data["materialize"]]
    techs = [m["technology"] for m in data["materialize"]]
    if len(set(codes)) != len(codes) or len(set(techs)) != len(techs):
        raise SystemExit("materialize: one equipment code and one template per technology")
    if set(techs) != set(data["source"]["technologies"]):
        raise SystemExit("materialize must cover exactly the source technologies")
    for m in data["materialize"]:
        if len(m["template_code"]) > 50 or len(m["template_name"]) > 100:
            raise SystemExit(f"{m['equipment_code']}: template code/name too long")
    data["_rows"] = rows
    return data


def audit(data: dict) -> dict:
    rows = data["_rows"]
    results = [n for n, _p, _d in rows if n["type"] != "group"]
    return {
        "source": data["source"],
        "equipment_name": data["equipment_name"],
        "totals": {
            "templates": len(data["materialize"]),
            "fields_per_template": len(rows),
            "results_per_template": len(results),
            "groups_per_template": len(rows) - len(results),
            "fields_total": len(rows) * len(data["materialize"]),
            "by_type": dict(sorted(Counter(n["type"] for n, _p, _d in rows).items())),
            "soft_limits": sum(1 for n in results if "max" in n or "min" in n),
        },
        "field_tree": [
            {"key": n["key"], "label": n["label"], "type": n["type"], "parent": p, "depth": d,
             "required": bool(n.get("required")), "unit": n.get("unit"), "standard": n.get("standard"),
             "min": n.get("min"), "max": n.get("max"), "decimal_precision": n.get("decimal_precision"),
             "options": n.get("options"), "printed": n.get("printed")}
            for n, p, d in rows
        ],
        "materialize": data["materialize"],
        "excluded_printed_prompts": data.get("excluded_printed_prompts", []),
        "ambiguities": data.get("ambiguities", []),
    }


def build_sql(data: dict, migration_name: str, section_code: str, existing: dict) -> str:
    L = []
    w = L.append
    rows = data["_rows"]
    mats = data["materialize"]
    n_fields = len(rows)
    max_depth = max(d for _n, _p, d in rows)
    codes = [m["equipment_code"] for m in mats]
    tcodes = [m["template_code"] for m in mats]

    w(f"-- {migration_name}")
    w("--")
    w("-- GENERATED by scripts/build_major_template_migration.py from")
    w("--   scripts/data/major/m35_cp_crc150_common_v1.json (ONE common source definition).")
    w(f"-- Source document: {data['source']['document']} - printed title:")
    w(f"--   \"{data['source']['title_printed']}\"")
    w("-- Do not edit by hand - edit the JSON and regenerate.")
    w("--")
    w(f"-- MAJOR schedule only (IOH and TOH alike - the Major architecture has no IOH/TOH template scoping).")
    w(f"-- Section {section_code}. New physical equipment '{data['equipment_name']}', one record per technology,")
    w("-- each mapped to the section and carrying ONE technology-scoped Major template built from the same")
    w("-- definition (maintenance_type NULL: nothing to disambiguate).")
    w("--")
    for m in mats:
        w(f"--   {m['technology']:12} equipment {m['equipment_code']:9} map '{m['map_technology']}'  template {m['template_code']} "
          f"'{m['template_name']}'")
    w("--")
    w(f"--   {len(mats)} equipment, {len(mats)} section_equipment_map rows, {len(mats)} templates, "
      f"{n_fields * len(mats)} template_fields ({n_fields} per template).")
    w("--   No applicability, no Minor Inspection row, no stage configuration, no visit or checksheet.")
    w("--   Every existing Major equipment / mapping / template / field is fingerprinted and must not change.")
    w("-- Insert-only: fields are inserted depth by depth (parents first), so there is no UPDATE.")
    w("-- Aborts (nothing written) on any unexpected pre-state, including a second run.")
    w("")
    w("BEGIN;")
    w("")
    w("CREATE TEMP TABLE _mj_baseline ON COMMIT DROP AS SELECT")
    w("    (SELECT count(*) FROM equipment) AS equipment,")
    w("    (SELECT count(*) FROM section_equipment_map) AS maps,")
    w("    (SELECT count(*) FROM checksheet_templates) AS templates,")
    w("    (SELECT count(*) FROM template_fields) AS fields,")
    w("    (SELECT coalesce(max(id), 0) FROM equipment) AS max_equipment_id,")
    w("    (SELECT coalesce(max(id), 0) FROM section_equipment_map) AS max_map_id,")
    w("    (SELECT coalesce(max(id), 0) FROM checksheet_templates) AS max_template_id,")
    w("    (SELECT coalesce(max(id), 0) FROM template_fields) AS max_field_id,")
    w("    (SELECT count(*) FROM checksheet_template_applicability) AS applicability,")
    w("    (SELECT count(*) FROM minor_inspection_equipment) AS minor_equipment,")
    w("    (SELECT count(*) FROM minor_inspection_checkpoint) AS minor_checkpoints,")
    w("    (SELECT count(*) FROM minor_inspection_stage_configuration) AS stage_rows,")
    w("    (SELECT count(*) FROM checksheet_header) AS headers,")
    w("    (SELECT count(*) FROM shed_visits) AS visits,")
    w("    (SELECT md5(string_agg(id || ':' || equipment_code || ':' || equipment_name || ':' || is_active, ',' ORDER BY id)) FROM equipment) AS equipment_digest,")
    w("    (SELECT md5(string_agg(id || ':' || section_id || ':' || equipment_id || ':' || technology || ':' || is_active, ',' ORDER BY id)) FROM section_equipment_map) AS map_digest,")
    w("    (SELECT md5(string_agg(id || ':' || template_code || ':' || version || ':' || coalesce(equipment_id::text, '') || ':' || coalesce(section_id::text, '')")
    w("                           || ':' || technology || ':' || coalesce(maintenance_type, '') || ':' || template_name || ':' || is_active, ',' ORDER BY id))")
    w("       FROM checksheet_templates) AS template_digest,")
    w("    (SELECT md5(string_agg(id || ':' || template_id || ':' || field_key || ':' || field_type || ':' || field_label || ':' || coalesce(options, '')")
    w("                           || ':' || coalesce(standard_value, '') || ':' || coalesce(parent_field_id::text, '') || ':' || coalesce(is_active::text, ''), ',' ORDER BY id))")
    w("       FROM template_fields) AS field_digest;")
    w("")

    # ------------------------------------------------------------------------------ guards --
    w("DO $$")
    w("DECLARE v_n int; v_sec int;")
    w("BEGIN")
    w(f"  SELECT count(*), min(id) INTO v_n, v_sec FROM sections WHERE code = {q(section_code)} AND name = {q(section_code)};")
    w(f"  IF v_n <> 1 THEN RAISE EXCEPTION 'expected exactly one section {section_code}, found %', v_n; END IF;")
    w(f"  IF v_sec <> {existing['section_id']} THEN RAISE EXCEPTION 'section {section_code} is id %, expected {existing['section_id']}', v_sec; END IF;")
    # First, so a second run reports itself plainly rather than as a changed mapping count.
    w(f"  SELECT count(*) INTO v_n FROM equipment WHERE upper(equipment_code) IN ({', '.join(q(c.upper()) for c in codes)});")
    w(f"  IF v_n <> 0 THEN RAISE EXCEPTION 'equipment {'/'.join(codes)} already exists (% rows) - 050 already applied?', v_n; END IF;")
    # existing equipment exactly as audited
    for e in existing["equipment"]:
        w(f"  SELECT count(*) INTO v_n FROM equipment WHERE id = {e['id']} AND equipment_code = {q(e['code'])}"
          f" AND equipment_name = {q(e['name'])} AND is_active;")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION 'existing equipment {e['id']} {e['code']} is not as audited'; END IF;")
    w(f"  SELECT count(*) INTO v_n FROM section_equipment_map WHERE section_id = v_sec;")
    w(f"  IF v_n <> {len(existing['maps'])} THEN RAISE EXCEPTION '{section_code} has % equipment mappings, expected {len(existing['maps'])}', v_n; END IF;")
    for mp in existing["maps"]:
        w(f"  SELECT count(*) INTO v_n FROM section_equipment_map WHERE id = {mp['id']} AND section_id = v_sec"
          f" AND equipment_id = {mp['equipment_id']} AND technology = {q(mp['technology'])} AND is_active;")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION 'mapping {mp['id']} is not as audited'; END IF;")
    for t in existing["templates"]:
        w(f"  SELECT count(*) INTO v_n FROM checksheet_templates WHERE id = {t['id']} AND template_code = {q(t['code'])}"
          f" AND equipment_id = {t['equipment_id']} AND technology = {q(t['technology'])} AND maintenance_type IS NULL AND is_active;")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION 'template {t['id']} is not as audited'; END IF;")
        w(f"  SELECT count(*) INTO v_n FROM template_fields WHERE template_id = {t['id']};")
        w(f"  IF v_n <> {t['fields']} THEN RAISE EXCEPTION 'template {t['id']} has % fields, expected {t['fields']}', v_n; END IF;")
    eq_ids = ", ".join(str(e["id"]) for e in existing["equipment"])
    w(f"  SELECT count(*) INTO v_n FROM checksheet_templates WHERE equipment_id IN ({eq_ids}) AND is_active;")
    w(f"  IF v_n <> {len(existing['templates'])} THEN RAISE EXCEPTION '{section_code} equipment carry % active templates, expected {len(existing['templates'])}', v_n; END IF;")
    w(f"  SELECT count(*) INTO v_n FROM checksheet_templates WHERE template_code IN ({', '.join(q(c) for c in tcodes)});")
    w(f"  IF v_n <> 0 THEN RAISE EXCEPTION 'template codes {'/'.join(tcodes)} are already in use (% rows)', v_n; END IF;")
    tpl_ids = ", ".join(str(t["id"]) for t in existing["templates"])
    w(f"  SELECT count(*) INTO v_n FROM checksheet_header WHERE template_id IN ({tpl_ids}) OR equipment_id IN ({eq_ids});")
    w(f"  IF v_n <> 0 THEN RAISE EXCEPTION '{section_code} Major checksheets exist (%) - refusing', v_n; END IF;")
    w("END $$;")
    w("")

    # ------------------------------------------------------------------------------ inserts --
    w("-- New physical equipment, one record per technology.")
    w("INSERT INTO equipment (equipment_code, equipment_name, is_active) VALUES")
    w(",\n".join(f"    ({q(m['equipment_code'])}, {q(data['equipment_name'])}, TRUE)" for m in mats) + ";")
    w("")
    w(f"-- Route each to {section_code} for its own technology only.")
    w("INSERT INTO section_equipment_map (section_id, equipment_id, technology, is_active)")
    w("SELECT s.id, e.id, v.map_technology, TRUE")
    w("  FROM (VALUES")
    w(",\n".join(f"    ({q(m['equipment_code'])}, {q(m['map_technology'])})" for m in mats))
    w("  ) AS v(equipment_code, map_technology)")
    w("  JOIN equipment e ON e.equipment_code = v.equipment_code")
    w(f"  JOIN sections s ON s.code = {q(section_code)};")
    w("")
    w("-- One technology-scoped Major template per equipment (section_id NULL, as every equipment-based template).")
    w("INSERT INTO checksheet_templates (template_code, version, equipment_id, section_id, technology, maintenance_type,")
    w("                                  template_name, description, is_active)")
    w("SELECT v.template_code, 1, e.id, NULL, v.technology, NULL, v.template_name, v.description, TRUE")
    w("  FROM (VALUES")
    w(",\n".join(f"    ({q(m['template_code'])}, {q(m['equipment_code'])}, {q(m['technology'])}, {q(m['template_name'])}, "
                 f"{q(m['description'])})" for m in mats))
    w("  ) AS v(template_code, equipment_code, technology, template_name, description)")
    w("  JOIN equipment e ON e.equipment_code = v.equipment_code;")
    w("")
    w("-- The common field tree, once; materialised into every new template below.")
    w("CREATE TEMP TABLE _mj_fields (field_key text, parent_key text, depth int, display_order int, field_label text,")
    w("                              field_type text, required boolean, unit text, options text, help_text text,")
    w("                              min_value double precision, max_value double precision, decimal_precision int,")
    w("                              standard_value text) ON COMMIT DROP;")
    w("INSERT INTO _mj_fields VALUES")
    lines = []
    for order, (n, parent, depth) in enumerate(rows, start=1):
        options = ", ".join(n["options"]) if n.get("options") else None
        lines.append(f"    ({q(n['key'])}, {q(parent)}, {depth}, {order}, {q(n['label'])}, {q(n['type'])}, "
                     f"{q(bool(n.get('required')))}, {q(n.get('unit'))}, {q(options)}, {q(n.get('help'))}, "
                     f"{q(n.get('min'))}, {q(n.get('max'))}, {q(n.get('decimal_precision'))}, {q(n.get('standard'))})")
    w(",\n".join(lines) + ";")
    tpl_codes_sql = ", ".join(q(c) for c in tcodes)
    for depth in range(max_depth + 1):
        w("")
        w(f"-- depth {depth}" + ("" if depth == 0 else " (children attach to their parent, inserted above, by field_key)"))
        w("INSERT INTO template_fields (template_id, field_key, field_label, field_type, display_order, required, unit, options,")
        w("                             help_text, min_value, max_value, decimal_precision, standard_value, parent_field_id,")
        w("                             page_number, is_active, is_deleted)")
        w("SELECT t.id, f.field_key, f.field_label, f.field_type, f.display_order, f.required, f.unit, f.options,")
        w("       f.help_text, f.min_value, f.max_value, f.decimal_precision, f.standard_value, " +
          ("NULL" if depth == 0 else "p.id") + ",")
        w("       1, TRUE, FALSE")
        w("  FROM _mj_fields f")
        w(f"  JOIN checksheet_templates t ON t.template_code IN ({tpl_codes_sql}) AND t.version = 1")
        if depth > 0:
            w("  JOIN template_fields p ON p.template_id = t.id AND p.field_key = f.parent_key")
        w(f" WHERE f.depth = {depth};")
    w("")

    # ------------------------------------------------------------------------ verification --
    n_new = len(mats)
    w("DO $$")
    w("DECLARE v_n int; b record;")
    w("BEGIN")
    w("  SELECT * INTO b FROM _mj_baseline;")
    for m in mats:
        w(f"  SELECT count(*) INTO v_n FROM equipment e JOIN section_equipment_map sm ON sm.equipment_id = e.id AND sm.is_active")
        w(f"    JOIN sections s ON s.id = sm.section_id AND s.code = {q(section_code)}")
        w(f"   WHERE e.equipment_code = {q(m['equipment_code'])} AND sm.technology = {q(m['map_technology'])};")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION '{m['equipment_code']} is not mapped to {section_code} / {m['map_technology']} exactly once'; END IF;")
        w(f"  SELECT count(*) INTO v_n FROM section_equipment_map sm JOIN equipment e ON e.id = sm.equipment_id WHERE e.equipment_code = {q(m['equipment_code'])};")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION '{m['equipment_code']} must have exactly one mapping, found %', v_n; END IF;")
        w(f"  SELECT count(*) INTO v_n FROM checksheet_templates t JOIN equipment e ON e.id = t.equipment_id")
        w(f"   WHERE e.equipment_code = {q(m['equipment_code'])} AND t.is_active AND t.technology = {q(m['technology'])}")
        w(f"     AND t.maintenance_type IS NULL AND t.minor_inspection_equipment_id IS NULL AND t.section_id IS NULL;")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION '{m['equipment_code']} must carry exactly one active {m['technology']} Major template'; END IF;")
        w(f"  SELECT count(*) INTO v_n FROM template_fields f JOIN checksheet_templates t ON t.id = f.template_id WHERE t.template_code = {q(m['template_code'])};")
        w(f"  IF v_n <> {n_fields} THEN RAISE EXCEPTION 'template {m['template_code']} has % fields, expected {n_fields}', v_n; END IF;")
        w(f"  SELECT count(*) INTO v_n FROM template_fields f JOIN checksheet_templates t ON t.id = f.template_id WHERE t.template_code = {q(m['template_code'])}")
        w("     AND f.parent_field_id IS NULL AND f.field_key IN (SELECT field_key FROM _mj_fields WHERE depth > 0);")
        w(f"  IF v_n <> 0 THEN RAISE EXCEPTION 'template {m['template_code']}: % child fields lost their parent', v_n; END IF;")
    # the two field trees are equivalent
    a, b2 = tcodes[0], tcodes[1] if len(tcodes) > 1 else tcodes[0]
    tree = ("(SELECT md5(string_agg(f.field_key || ':' || f.field_type || ':' || f.field_label || ':' || f.display_order || ':' || coalesce(p.field_key, '')"
            " || ':' || coalesce(f.unit, '') || ':' || coalesce(f.options, '') || ':' || coalesce(f.standard_value, '') || ':' || coalesce(f.max_value::text, '')"
            " || ':' || coalesce(f.decimal_precision::text, '') || ':' || f.required, ',' ORDER BY f.display_order))"
            " FROM template_fields f JOIN checksheet_templates t ON t.id = f.template_id LEFT JOIN template_fields p ON p.id = f.parent_field_id"
            " WHERE t.template_code = {c})")
    w(f"  IF {tree.format(c=q(a))} IS DISTINCT FROM {tree.format(c=q(b2))} THEN")
    w("    RAISE EXCEPTION 'the materialised field trees differ between technologies'; END IF;")
    w(f"  IF (SELECT count(*) FROM equipment) <> b.equipment + {n_new} THEN RAISE EXCEPTION 'unexpected equipment count'; END IF;")
    w(f"  IF (SELECT count(*) FROM section_equipment_map) <> b.maps + {n_new} THEN RAISE EXCEPTION 'unexpected mapping count'; END IF;")
    w(f"  IF (SELECT count(*) FROM checksheet_templates) <> b.templates + {n_new} THEN RAISE EXCEPTION 'unexpected template count'; END IF;")
    w(f"  IF (SELECT count(*) FROM template_fields) <> b.fields + {n_new * n_fields} THEN RAISE EXCEPTION 'unexpected field count'; END IF;")
    w("  IF (SELECT count(*) FROM checksheet_template_applicability) <> b.applicability THEN RAISE EXCEPTION 'applicability changed'; END IF;")
    w("  IF (SELECT count(*) FROM minor_inspection_equipment) <> b.minor_equipment THEN RAISE EXCEPTION 'Minor equipment changed'; END IF;")
    w("  IF (SELECT count(*) FROM minor_inspection_checkpoint) <> b.minor_checkpoints THEN RAISE EXCEPTION 'Minor checkpoints changed'; END IF;")
    w("  IF (SELECT count(*) FROM minor_inspection_stage_configuration) <> b.stage_rows THEN RAISE EXCEPTION 'stage configuration changed'; END IF;")
    w("  IF (SELECT count(*) FROM checksheet_header) <> b.headers THEN RAISE EXCEPTION 'checksheets changed'; END IF;")
    w("  IF (SELECT count(*) FROM shed_visits) <> b.visits THEN RAISE EXCEPTION 'visits changed'; END IF;")
    w("  IF (SELECT md5(string_agg(id || ':' || equipment_code || ':' || equipment_name || ':' || is_active, ',' ORDER BY id)) FROM equipment WHERE id <= b.max_equipment_id)")
    w("     IS DISTINCT FROM b.equipment_digest THEN RAISE EXCEPTION 'an existing equipment row changed'; END IF;")
    w("  IF (SELECT md5(string_agg(id || ':' || section_id || ':' || equipment_id || ':' || technology || ':' || is_active, ',' ORDER BY id)) FROM section_equipment_map WHERE id <= b.max_map_id)")
    w("     IS DISTINCT FROM b.map_digest THEN RAISE EXCEPTION 'an existing mapping changed'; END IF;")
    w("  IF (SELECT md5(string_agg(id || ':' || template_code || ':' || version || ':' || coalesce(equipment_id::text, '') || ':' || coalesce(section_id::text, '')")
    w("                            || ':' || technology || ':' || coalesce(maintenance_type, '') || ':' || template_name || ':' || is_active, ',' ORDER BY id))")
    w("        FROM checksheet_templates WHERE id <= b.max_template_id) IS DISTINCT FROM b.template_digest THEN RAISE EXCEPTION 'an existing template changed'; END IF;")
    w("  IF (SELECT md5(string_agg(id || ':' || template_id || ':' || field_key || ':' || field_type || ':' || field_label || ':' || coalesce(options, '')")
    w("                            || ':' || coalesce(standard_value, '') || ':' || coalesce(parent_field_id::text, '') || ':' || coalesce(is_active::text, ''), ',' ORDER BY id))")
    w("        FROM template_fields WHERE id <= b.max_field_id) IS DISTINCT FROM b.field_digest THEN RAISE EXCEPTION 'an existing field changed'; END IF;")
    w("END $$;")
    w("")
    w("COMMIT;")
    return "\n".join(L) + "\n"


# Production state audited 2026-09-21 (M35-CP, section 15): the rows 050 must find exactly as they are.
M35CP_EXISTING = {
    "section_id": 15,
    "equipment": [{"id": 141, "code": "CP", "name": "Compressor"}, {"id": 142, "code": "AC", "name": "Cab AC"},
                  {"id": 143, "code": "CP_Conv", "name": "Compressor"}, {"id": 144, "code": "AC_Conv", "name": "Cab AC"}],
    "maps": [{"id": 142, "equipment_id": 141, "technology": "3-Phase"}, {"id": 143, "equipment_id": 142, "technology": "3-Phase"},
             {"id": 144, "equipment_id": 143, "technology": "Conventional"}, {"id": 145, "equipment_id": 144, "technology": "Conventional"}],
    "templates": [{"id": 140, "code": "135", "equipment_id": 142, "technology": "3_PHASE", "fields": 272},
                  {"id": 141, "code": "136", "equipment_id": 144, "technology": "CONVENTIONAL", "fields": 272},
                  {"id": 142, "code": "137", "equipment_id": 141, "technology": "3_PHASE", "fields": 87},
                  {"id": 143, "code": "138", "equipment_id": 143, "technology": "CONVENTIONAL", "fields": 87}],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source_json", type=Path)
    ap.add_argument("--migration", type=Path, required=True)
    ap.add_argument("--audit", type=Path, required=True)
    args = ap.parse_args()
    data = load(args.source_json)
    section = data["source"]["section_code"]
    if section != "M35-CP":
        raise SystemExit("only the audited M35-CP pre-state is encoded in this generator")
    args.audit.write_text(json.dumps(audit(data), indent=2, ensure_ascii=False) + "\n")
    args.migration.write_text(build_sql(data, args.migration.name, section, M35CP_EXISTING))
    print(f"wrote {args.migration} and {args.audit}")


if __name__ == "__main__":
    main()
