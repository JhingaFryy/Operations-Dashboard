"""Build the M1-HR Pantograph revision migration (and its audit) from the common Pantograph library.

    python scripts/build_pantograph_migration.py \
        --library scripts/data/minor_inspection/m1hr_pantograph_common_v1.json \
        --slots   scripts/data/minor_inspection/m1hr_pantograph_slots_v1.json \
        --migration migrations/044_m1hr_pantograph_common_revision.sql \
        --audit   scripts/data/minor_inspection/m1hr_pantograph_common_v1.audit.json

WHY A SEPARATE GENERATOR
The ordinary seed builder (build_minor_inspection_seed.py) seeds ONE technology into a section that
has no Minor content yet. The Pantograph source breaks both assumptions:

  * it is COMMON to 3_PHASE and CONVENTIONAL (user decision D1/D11) - one transcription must
    materialise into both technologies' physical slots;
  * 3_PHASE M1-HR already has the two physical slots (equipment 87/88, migration 032) with two
    legacy performas each. Those slots are the requirement identity and must survive; only their
    templates are superseded.

This generator therefore reuses the seed builder's row validators unchanged (_materialize_performa:
group structure, schedule vocabulary, held rows, Standard presence, ui rules; _instance_fields), and
adds only what the common source needs:

  blocks{}   - identical printed text defined once. A performa includes a block with ITS OWN printed
               serials, schedule markers and pages ({"include": KEY, "parent": ..., "rows": [...]});
               the text and Standard come from the block, so a shared sentence cannot diverge
               between performas while each performa keeps its printed numbering (Schunk prints 33
               twice). Positions may override the include's parent (explicitly, even to null).
  instance_field_sets{} - the printed per-checksheet prompts per performa family (HRPT / HIGH_SPEED).
  a slots file - which technologies materialise the library into which physical slots: existing
               slots to keep (3_PHASE, with their legacy templates to retire) or new slots to create
               (CONVENTIONAL).

Provenance keys carried into the audit only (never parsed): applicability_source
("printed_on_merged_cell_above" / "inherited_from_previous_page_schedule"), serial_source
("inferred_from_sequence_continuity"), held_from_runtime/held_reason.

The generated SQL is deterministic, guarded (refuses on any unexpected pre-state, and on a second
run), insert-only for the new content, and touches existing rows in exactly three ways: the two slot
display names, and is_active on the four legacy templates and their applicability rows. It never
deletes. It verifies its own result before COMMIT.
"""

import argparse
import copy
import json
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.domain.minor_inspection_schedule import MINOR_RUNTIME_VARIANTS  # noqa: E402

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("build_minor_inspection_seed",
                                               BACKEND / "scripts" / "build_minor_inspection_seed.py")
seed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed)

q, qarr = seed.q, seed.qarr
MERGED = "printed_on_merged_cell_above"
PAGEBREAK = "inherited_from_previous_page_schedule"
INFERRED_SERIAL = "inferred_from_sequence_continuity"
DESCRIPTION_PREFIX = "Minor Schedule Inspection performa. Source: "


# ------------------------------------------------------------------------------ source loading --

def expand_includes(rows: list[dict], blocks: dict, performa: str) -> list[dict]:
    """Replace every {"include": KEY, ...} with the block's rows at the given printed positions."""
    out = []
    for r in rows:
        if "include" not in r:
            out.append(copy.deepcopy(r))
            continue
        key = r["include"]
        if key not in blocks:
            raise SystemExit(f"{performa}: unknown block {key!r}")
        block, positions = blocks[key], r["rows"]
        if len(block) != len(positions):
            raise SystemExit(f"{performa}: block {key} has {len(block)} rows, include gives {len(positions)} positions")
        for text, pos in zip(block, positions):
            if "activity" in pos or "standard" in pos:
                raise SystemExit(f"{performa}: an include position may not override block text: {pos}")
            row = {**copy.deepcopy(text), **copy.deepcopy(pos), "block": key}
            if "parent" not in pos and r.get("parent") is not None:
                row["parent"] = r["parent"]
            if row.get("parent") is None:
                row.pop("parent", None)
            out.append(row)
    return out


def load_library(path: Path) -> dict:
    """-> {"source", "blocks", "ambiguities", "performas": {key: normalized performa}}."""
    data = json.loads(path.read_text())
    if data["source"].get("standard_column_printed") is not True:
        raise SystemExit("the Pantograph source prints a Standard column")
    blocks = data["blocks"]
    field_sets = data["instance_field_sets"]
    performas, variants = {}, Counter()
    for key, p in data["performas"].items():
        if not seed.SOURCE_CODE_RE.match(key):
            raise SystemExit(f"invalid performa code {key!r}")
        if len(p["variant"]) > 80:
            raise SystemExit(f"{key}: performa variant label longer than the 80-character column")
        variants[p["variant"]] += 1
        raw = expand_includes(p["checkpoints"], blocks, key)
        materialized, held = seed._materialize_performa(raw, p["pages"][0], standard_required=True)
        fields = [{**f, "page": p["pages"][0]} for f in field_sets[p["family"]]]
        performas[key] = {
            "key": key, "variant": p["variant"], "family": p["family"], "title_printed": p["title_printed"],
            "pages": p["pages"], "duplicate_scan_pages": p.get("duplicate_scan_pages", []),
            "checkpoints": materialized, "held": held, "raw": raw,
            "instance_fields": seed._instance_fields(fields),
        }
    duplicate = [v for v, n in variants.items() if n > 1]
    if duplicate:
        raise SystemExit(f"duplicate performa variant labels: {duplicate}")
    return {"source": data["source"], "blocks": blocks, "ambiguities": data.get("ambiguities", []),
            "performas": performas}


def load_slots(path: Path, library: dict) -> dict:
    data = json.loads(path.read_text())
    order = data["performa_order"]
    if sorted(order) != sorted(library["performas"]):
        raise SystemExit("performa_order must list every library performa exactly once")
    for tech in data["technologies"]:
        if tech["technology"] not in ("3_PHASE", "CONVENTIONAL"):
            raise SystemExit(f"unknown technology {tech['technology']!r}")
        codes = [s["code"] for s in tech.get("existing_slots", []) + tech.get("new_slots", [])]
        if sorted(codes) != sorted(s["code"] for s in data["slots"]):
            raise SystemExit(f"{tech['technology']}: must materialise exactly the slots {data['slots']}")
    return data


# ------------------------------------------------------------------------------- materialize ----

def plan(library: dict, slots: dict) -> dict:
    """Every template the migration creates, in deterministic order."""
    names = {s["code"]: s["name"] for s in slots["slots"]}
    section = slots["section_code"]
    templates = []
    for tech in slots["technologies"]:
        retired_codes = {r["template_code"] for r in tech.get("retire_templates", [])}
        slot_codes = [s["code"] for s in tech.get("existing_slots", []) + tech.get("new_slots", [])]
        for code in slot_codes:
            for pkey in slots["performa_order"]:
                p = library["performas"][pkey]
                tcode = f"{tech['template_prefix']}-{code}-{pkey}"
                if len(tcode) > 50:
                    raise SystemExit(f"template_code too long (>50): {tcode}")
                tname = f"{section} Minor Inspection - {names[code]} ({p['variant']})"
                if len(tname) > 100:
                    raise SystemExit(f"template_name too long (>100): {tname}")
                templates.append({
                    "technology": tech["technology"], "slot": code, "performa": pkey,
                    "template_code": tcode, "template_name": tname, "variant": p["variant"],
                    # A code that already exists as the retired legacy template becomes version 2 of it;
                    # every other code is new (version 1). (template_code, version) is unique.
                    "version": 2 if tcode in retired_codes else 1,
                })
    return {"templates": templates, "names": names, "section": section}


def _field_control(c: dict) -> tuple[str, str | None]:
    if c["is_group"]:
        return "group", None
    ui = c.get("ui")
    if ui and ui["input_type"] == "select":
        return "select", ", ".join(ui["options"])
    return seed.RESULT_FIELD_TYPE, None


# ----------------------------------------------------------------------------------- audit ----

def audit(library: dict, slots: dict, built: dict) -> dict:
    perf_rows = []
    totals = Counter()
    for key in slots["performa_order"]:
        p = library["performas"][key]
        cps = p["checkpoints"]
        results = [c for c in cps if not c["is_group"]]
        held_results = [h for h in p["held"] if not h["is_group"]]
        prov = Counter(c.get("applicability_source", "printed_on_row") for c in results)
        numeric = [c for c in results if any(ch.isdigit() for ch in (c.get("standard") or ""))]
        row = {
            "performa": key, "variant": p["variant"], "family": p["family"],
            "title_printed": p["title_printed"], "pages": p["pages"],
            "duplicate_scan_pages": p["duplicate_scan_pages"],
            "source_checkpoint_count": len(results) + len(held_results),
            "held_checkpoint_count": len(held_results),
            "actionable_checkpoint_count": len(results),
            "group_headings": [{"source_serial_no": c.get("sr"), "heading": c["activity"],
                                "numbered": c.get("sr") is not None} for c in cps if c["is_group"]],
            "held_group_headings": [h["activity"] for h in p["held"] if h["is_group"]],
            "common_ia_ib_ic": sum(1 for c in results if len(c["variants"]) == len(MINOR_RUNTIME_VARIANTS)),
            "ic_specific": sum(1 for c in results if len(c["variants"]) != len(MINOR_RUNTIME_VARIANTS)),
            "resolved_checkpoints_by_variant": {v: sum(1 for c in results if v in c["variants"])
                                                for v in MINOR_RUNTIME_VARIANTS},
            "applicability_provenance": dict(sorted(prov.items())),
            "page_break_inherited_rows": [c.get("sr") for c in results if c.get("applicability_source") == PAGEBREAK],
            "inferred_serials": [
                {"source_serial_no": c.get("sr"), "activity": c["activity"], "held": False}
                for c in cps if c.get("serial_source") == INFERRED_SERIAL
            ] + [
                {"source_serial_no": h.get("sr"), "activity": h["activity"], "held": True}
                for h in p["held"] if h.get("serial_source") == INFERRED_SERIAL
            ],
            "held_from_runtime": [
                {"source_serial_no": h.get("sr"), "kind": "group" if h["is_group"] else "checkpoint",
                 "activity": h["activity"], "standard": h.get("standard"), "page": h["page"],
                 "reason": h["held_reason"]}
                for h in p["held"]
            ],
            "blocks_used": sorted({c["block"] for c in cps if c.get("block")} |
                                  {h["block"] for h in p["held"] if h.get("block")}),
            "measurement_standards": [{"source_serial_no": c.get("sr"), "standard": c["standard"]} for c in numeric],
            "ui_controls": [{"source_serial_no": c.get("sr"), "display_order": c["display_order"],
                             "input_type": c["ui"]["input_type"], "options": c["ui"].get("options"),
                             "printed_standard": c.get("standard"), "rationale": c["ui"].get("rationale")}
                            for c in results if c.get("ui")],
            "instance_metadata_fields": [f["label"] for f in p["instance_fields"]],
            "source_serial_numbers": [c.get("sr") for c in cps],
        }
        perf_rows.append(row)
        totals["performas"] += 1
        totals["source_checkpoints"] += row["source_checkpoint_count"]
        totals["actionable_checkpoints"] += row["actionable_checkpoint_count"]
        totals["held_checkpoints"] += row["held_checkpoint_count"]
        totals["measurement_standards"] += len(numeric)
        totals["ui_select_controls"] += sum(1 for u in row["ui_controls"] if u["input_type"] == "select")
    templates = built["templates"]
    totals["templates_created"] = len(templates)
    totals["templates_retired"] = sum(len(t.get("retire_templates", [])) for t in slots["technologies"])
    totals["templates_version_2"] = sum(1 for t in templates if t["version"] == 2)
    return {
        "source": library["source"],
        "totals": dict(totals),
        "blocks": {k: {"rows": len(v), "used_by": sorted(
            p for p, pr in library["performas"].items()
            if any(c.get("block") == k for c in pr["checkpoints"]) or any(h.get("block") == k for h in pr["held"]))}
            for k, v in library["blocks"].items()},
        "performas": perf_rows,
        "materialization": {
            "slots": slots["slots"],
            "technologies": [
                {"technology": t["technology"], "template_prefix": t["template_prefix"],
                 "existing_slots": t.get("existing_slots", []), "new_slots": t.get("new_slots", []),
                 "retire_templates": t.get("retire_templates", [])}
                for t in slots["technologies"]
            ],
            "templates": [{k: t[k] for k in ("technology", "slot", "performa", "template_code", "version")}
                          for t in templates],
        },
        "ambiguities": library["ambiguities"],
    }


# ------------------------------------------------------------------------------------- SQL ----

def build_sql(library: dict, slots: dict, built: dict, migration_name: str) -> str:
    L = []
    w = L.append
    section = built["section"]
    templates = built["templates"]
    perfs = library["performas"]
    doc = library["source"]["document"]
    three, conv = (next(t for t in slots["technologies"] if t["technology"] == name)
                   for name in ("3_PHASE", "CONVENTIONAL"))
    retire = three["retire_templates"]
    existing = three["existing_slots"]
    new_slots = conv["new_slots"]

    rows = [(t, c) for t in templates for c in perfs[t["performa"]]["checkpoints"]]
    meta = [(t, f) for t in templates for f in perfs[t["performa"]]["instance_fields"]]
    n_tpl, n_fields = len(templates), len(rows) + len(meta)
    n_groups = sum(1 for _, c in rows if c["is_group"])
    n_cp = len(rows)
    n_sched = sum(len(c["variants"]) for _, c in rows)
    n_appl = n_tpl * len(MINOR_RUNTIME_VARIANTS)
    n_select = sum(1 for _, c in rows if _field_control(c)[0] == "select")
    n_retired_appl = len(retire) * len(MINOR_RUNTIME_VARIANTS)
    per_tech = Counter(t["technology"] for t in templates)

    w(f"-- {migration_name}")
    w("--")
    w("-- GENERATED by scripts/build_pantograph_migration.py from")
    w("--   scripts/data/minor_inspection/m1hr_pantograph_common_v1.json  (the common Pantograph library)")
    w("--   scripts/data/minor_inspection/m1hr_pantograph_slots_v1.json   (which slots it materialises into)")
    w(f"-- Source document: {doc}. Do not edit by hand - edit the JSON and regenerate.")
    w("--")
    w(f"-- ONE common Pantograph source for BOTH technologies ({len(perfs)} performas), materialised as")
    w("-- selectable alternatives of each physical slot. The requirement identity is the physical slot")
    w("-- (PT-1 / PT-2), never the performa: alternatives collapse within a slot, slots never merge.")
    w("--")
    w("--   3_PHASE  : keeps equipment 87 / 88 (HRPT_PT_1 / HRPT_PT_2) as the requirement ids, renames them")
    w("--              'Pantograph PT-1' / 'Pantograph PT-2', RETIRES the four legacy templates of migration 032")
    w("--              (310-313: is_active FALSE, with their applicability; rows and history preserved) and")
    w(f"--              creates {per_tech['3_PHASE']} active templates (2 slots x {len(perfs)} performas).")
    w("--   CONVENTIONAL: creates slots HRPT_PT_1 / HRPT_PT_2 (display order 13 / 14, after C118) and")
    w(f"--              {per_tech['CONVENTIONAL']} active templates.")
    w("--")
    w(f"--   {n_tpl} templates, {n_fields} template_fields ({n_cp - n_groups} results, {n_groups} group headings,")
    w(f"--   {len(meta)} optional instance metadata fields), {n_cp} checkpoint provenance rows,")
    w(f"--   {n_sched} schedule rows, {n_appl} SCHEDULE_INSPECTION applicability rows, {n_select} select controls")
    w("--   (the carried-over LX3600 row-1 control; every other result is text).")
    w("--   IR01/AM12 rows 30-35 are held from runtime (Sch./S.No. obscured in the scan): no rows seeded.")
    w("--   No visit, checksheet, TB/TA row or stage-configuration flag is created or changed.")
    w("-- Every template carries minor_inspection_equipment_id, so every template AND its applicability")
    w("-- is source-controlled (409 SOURCE_CONTROLLED_MINOR_TEMPLATE through the admin API).")
    w("-- Aborts (nothing written) on any unexpected pre-state, including a second run.")
    w("")
    w("BEGIN;")
    w("")
    w("CREATE TEMP TABLE _pt_baseline ON COMMIT DROP AS SELECT")
    w("    (SELECT count(*) FROM equipment) AS legacy_equipment,")
    w("    (SELECT count(*) FROM section_equipment_map) AS section_equipment_map,")
    w("    (SELECT count(*) FROM checksheet_template_applicability WHERE workflow_stage_type IN ('TEST_BEFORE','TEST_AFTER')) AS tbta_applicability,")
    w("    (SELECT count(*) FROM checksheet_templates) AS templates,")
    w("    (SELECT count(*) FROM checksheet_templates WHERE is_active) AS active_templates,")
    w("    (SELECT count(*) FROM template_fields) AS fields,")
    w("    (SELECT coalesce(max(id), 0) FROM template_fields) AS max_field_id,")
    w("    (SELECT count(*) FROM checksheet_header) AS headers,")
    w("    (SELECT count(*) FROM checksheet_value) AS answers,")
    w("    (SELECT count(*) FROM minor_inspection_equipment) AS minor_equipment,")
    w("    (SELECT count(*) FROM minor_inspection_checkpoint) AS minor_checkpoints,")
    w("    (SELECT count(*) FROM minor_inspection_checkpoint_schedule) AS schedule_rows,")
    w("    (SELECT count(*) FROM checksheet_template_applicability) AS applicability,")
    w("    (SELECT count(*) FROM checksheet_template_applicability WHERE is_active) AS active_applicability,")
    w("    (SELECT count(*) FROM minor_inspection_stage_configuration) AS stage_rows,")
    w("    (SELECT md5(string_agg(id || ':' || field_type || ':' || coalesce(options, '') || ':' || field_label, ',' ORDER BY id))")
    w("       FROM template_fields) AS fields_digest,")
    w("    (SELECT md5(string_agg(id || ':' || source_code || ':' || name || ':' || display_order || ':' || is_active, ',' ORDER BY id))")
    w("       FROM minor_inspection_equipment WHERE id NOT IN (" + ", ".join(str(s['equipment_id']) for s in existing) + ")) AS other_equipment_digest,")
    w("    (SELECT md5(string_agg(id || ':' || is_active || ':' || template_name, ',' ORDER BY id))")
    w("       FROM checksheet_templates WHERE id NOT IN (" + ", ".join(str(r['id']) for r in retire) + ")) AS other_templates_digest,")
    w("    (SELECT md5(string_agg(id || ':' || is_active || ':' || is_required, ',' ORDER BY id))")
    w("       FROM checksheet_template_applicability WHERE template_id NOT IN (" + ", ".join(str(r['id']) for r in retire) + ")) AS other_applicability_digest;")
    w("")

    # ---------------------------------------------------------------------------- pre-checks --
    w("DO $$")
    w("DECLARE v_n int;")
    w("BEGIN")
    w(f"  SELECT count(*) INTO v_n FROM sections WHERE code = {q(section)} AND name = {q(section)};")
    w(f"  IF v_n <> 1 THEN RAISE EXCEPTION 'expected exactly one section {section}, found %', v_n; END IF;")
    for s in existing:
        w(f"  SELECT count(*) INTO v_n FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id")
        w(f"   WHERE e.id = {s['equipment_id']} AND s.code = {q(section)} AND e.technology = '3_PHASE'")
        w(f"     AND e.source_code = {q(s['code'])} AND e.display_order = {s['display_order']} AND e.is_active;")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION '3_PHASE slot {s['code']} is not equipment {s['equipment_id']} at display order {s['display_order']}'; END IF;")
        w(f"  SELECT count(*) INTO v_n FROM minor_inspection_equipment WHERE id = {s['equipment_id']} AND name = {q(s['current_name'])};")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION 'equipment {s['equipment_id']} is no longer named {s['current_name']} - 044 already applied or state changed'; END IF;")
    for r in retire:
        w(f"  SELECT count(*) INTO v_n FROM checksheet_templates WHERE id = {r['id']} AND template_code = {q(r['template_code'])}")
        w(f"     AND version = {r['version']} AND is_active AND technology = '3_PHASE';")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION 'legacy template {r['id']} ({r['template_code']} v{r['version']}) is not the active template this revision supersedes'; END IF;")
    legacy_ids = ", ".join(str(r["id"]) for r in retire)
    slot_ids = ", ".join(str(s["equipment_id"]) for s in existing)
    w(f"  SELECT count(*) INTO v_n FROM checksheet_templates WHERE minor_inspection_equipment_id IN ({slot_ids}) AND is_active;")
    w(f"  IF v_n <> {len(retire)} THEN RAISE EXCEPTION '3_PHASE Pantograph slots carry % active templates, expected {len(retire)}', v_n; END IF;")
    w(f"  SELECT count(*) INTO v_n FROM checksheet_header WHERE template_id IN ({legacy_ids}) OR minor_inspection_equipment_id IN ({slot_ids});")
    w("  IF v_n <> 0 THEN RAISE EXCEPTION 'Pantograph checksheets exist (%) - this revision assumes none', v_n; END IF;")
    w(f"  SELECT count(*) INTO v_n FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id")
    w(f"   WHERE s.code = {q(section)} AND e.technology = 'CONVENTIONAL';")
    w(f"  IF v_n <> {conv['existing_equipment_count']} THEN RAISE EXCEPTION '{section}/CONVENTIONAL has % equipment, expected {conv['existing_equipment_count']} (migration 042)', v_n; END IF;")
    for s in new_slots:
        w(f"  SELECT count(*) INTO v_n FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id")
        w(f"   WHERE s.code = {q(section)} AND e.technology = 'CONVENTIONAL' AND (e.source_code = {q(s['code'])} OR e.display_order = {s['display_order']});")
        w(f"  IF v_n <> 0 THEN RAISE EXCEPTION 'CONVENTIONAL slot {s['code']} / display order {s['display_order']} already exists - 044 already applied?'; END IF;")
    w("  SELECT count(*) INTO v_n FROM checksheet_templates WHERE (template_code, version) IN (VALUES")
    w(",\n".join(f"    ({q(t['template_code'])}, {t['version']})" for t in templates) + ");")
    w("  IF v_n <> 0 THEN RAISE EXCEPTION '% Pantograph template (code, version) targets already exist - 044 already applied?', v_n; END IF;")
    w("  SELECT count(*) INTO v_n FROM minor_inspection_stage_configuration WHERE all_required_sections_configured;")
    w("  IF v_n <> 0 THEN RAISE EXCEPTION 'a Minor Inspection technology is declared complete - refusing to change its content'; END IF;")
    w("END $$;")
    w("")

    # ---------------------------------------------------------------- 3_PHASE: rename + retire --
    w("-- 3_PHASE: the physical slots stay the requirement identity; only their display name changes")
    w("-- (a slot may now carry a High Speed pantograph, so it is no longer an 'HR' Pantograph).")
    for s in existing:
        name = built["names"][s["code"]]
        w(f"UPDATE minor_inspection_equipment SET name = {q(name)} WHERE id = {s['equipment_id']} AND name = {q(s['current_name'])};")
    w("")
    w("-- Retire the four legacy templates (migration 032) and their applicability. Nothing is deleted:")
    w("-- the rows, their fields and provenance stay as the history of what was in force before 044.")
    w(f"UPDATE checksheet_templates SET is_active = FALSE WHERE id IN ({legacy_ids}) AND is_active;")
    w(f"UPDATE checksheet_template_applicability SET is_active = FALSE WHERE template_id IN ({legacy_ids}) AND is_active;")
    w("")

    # ------------------------------------------------------------------ CONVENTIONAL: slots --
    w("-- CONVENTIONAL: two new physical slots after C118 (migration 042 ends at display order 12).")
    w("INSERT INTO minor_inspection_equipment (section_id, technology, source_code, source_code_is_printed, name, display_order, is_active)")
    w("SELECT s.id, 'CONVENTIONAL', v.source_code, FALSE, v.name, v.display_order, TRUE")
    w("  FROM sections s CROSS JOIN (VALUES")
    w(",\n".join(f"    ({q(s['code'])}, {q(built['names'][s['code']])}, {s['display_order']})" for s in new_slots))
    w("  ) AS v(source_code, name, display_order)")
    w(f" WHERE s.code = {q(section)};")
    w("")

    # -------------------------------------------------------------------------- templates --
    w("-- One template per (technology, slot, performa). Legacy codes continue as version 2.")
    w("CREATE TEMP TABLE _pt_templates (technology text, slot text, template_code text, version int,")
    w("                                 template_name text, performa_variant text) ON COMMIT DROP;")
    w("INSERT INTO _pt_templates VALUES")
    w(",\n".join(f"    ({q(t['technology'])}, {q(t['slot'])}, {q(t['template_code'])}, {t['version']}, "
                 f"{q(t['template_name'])}, {q(t['variant'])})" for t in templates) + ";")
    w("INSERT INTO checksheet_templates (template_code, version, equipment_id, section_id, technology, maintenance_type,")
    w("                                  template_name, description, is_active, minor_inspection_equipment_id, minor_inspection_performa_variant)")
    w("SELECT pt.template_code, pt.version, NULL, e.section_id, e.technology, NULL, pt.template_name,")
    w(f"       {q(DESCRIPTION_PREFIX + doc)}, TRUE, e.id, pt.performa_variant")
    w("  FROM _pt_templates pt")
    w("  JOIN minor_inspection_equipment e ON e.source_code = pt.slot AND e.technology = pt.technology")
    w(f"  JOIN sections s ON s.id = e.section_id AND s.code = {q(section)};")
    w("")

    # ------------------------------------------------------------------------ checkpoints --
    w("CREATE TEMP TABLE _pt_source (template_code text, version int, display_order int, source_serial_no text, sch text,")
    w("                              activity text, standard text, source_page smallint, variants text[], is_group boolean,")
    w("                              parent_order int, field_type text, options text) ON COMMIT DROP;")
    w("INSERT INTO _pt_source VALUES")
    lines = []
    for t, c in rows:
        ftype, options = _field_control(c)
        lines.append(
            f"    ({q(t['template_code'])}, {t['version']}, {c['display_order']}, {q(c.get('sr'))}, {q(c.get('sch'))}, "
            f"{q(c['activity'])}, {q(c.get('standard'))}, {c['page']}, {qarr(c['variants'])}, "
            f"{'TRUE' if c['is_group'] else 'FALSE'}, {c['parent_order'] if c['parent_order'] is not None else 'NULL'}, "
            f"{q(ftype)}, {q(options)})")
    w(",\n".join(lines) + ";")
    w("")
    w("INSERT INTO template_fields (template_id, field_key, field_label, field_type, options, display_order, required,")
    w("                             standard_value, page_number, is_active, is_deleted)")
    w("SELECT t.id, 'cp_' || lpad(src.display_order::text, 2, '0'), src.activity, src.field_type, src.options,")
    w("       src.display_order, NOT src.is_group, src.standard, 1, TRUE, FALSE")
    w("  FROM _pt_source src JOIN checksheet_templates t ON t.template_code = src.template_code AND t.version = src.version;")
    w("")
    w("UPDATE template_fields child SET parent_field_id = parent.id")
    w("  FROM _pt_source src")
    w("  JOIN checksheet_templates t ON t.template_code = src.template_code AND t.version = src.version")
    w("  JOIN template_fields parent ON parent.template_id = t.id AND parent.display_order = src.parent_order")
    w(" WHERE src.parent_order IS NOT NULL AND child.template_id = t.id AND child.display_order = src.display_order;")
    w("")
    w("INSERT INTO minor_inspection_checkpoint (minor_inspection_equipment_id, template_field_id, template_id, source_serial_no,")
    w("                                         source_schedule_label, source_page, display_order, is_active)")
    w("SELECT t.minor_inspection_equipment_id, f.id, t.id, src.source_serial_no, src.sch, src.source_page, src.display_order, TRUE")
    w("  FROM _pt_source src")
    w("  JOIN checksheet_templates t ON t.template_code = src.template_code AND t.version = src.version")
    w("  JOIN template_fields f ON f.template_id = t.id AND f.display_order = src.display_order;")
    w("")
    w("INSERT INTO minor_inspection_checkpoint_schedule (checkpoint_id, schedule_variant)")
    w("SELECT c.id, unnest(src.variants)")
    w("  FROM _pt_source src")
    w("  JOIN checksheet_templates t ON t.template_code = src.template_code AND t.version = src.version")
    w("  JOIN minor_inspection_checkpoint c ON c.template_id = t.id AND c.display_order = src.display_order;")
    w("")

    # -------------------------------------------------------------------- instance fields --
    w("-- Printed per-checksheet prompts (PT S.N. / Mfg. / PCU S.N., or PT S.N. / Make / Type): optional text")
    w("-- fields sorting before every checkpoint, with provenance. Not checkpoints: no schedule rows.")
    w("CREATE TEMP TABLE _pt_instance (template_code text, version int, display_order int, field_key text, source_group text,")
    w("                                source_prompt text, label text, help text, source_page smallint) ON COMMIT DROP;")
    w("INSERT INTO _pt_instance VALUES")
    w(",\n".join(
        f"    ({q(t['template_code'])}, {t['version']}, {f['display_order']}, {q('meta_' + f['key'].lower())}, "
        f"{q(f.get('group'))}, {q(f['prompt'])}, {q(f['label'])}, {q(f.get('help'))}, {f['page']})"
        for t, f in meta) + ";")
    w("INSERT INTO template_fields (template_id, field_key, field_label, field_type, display_order, required,")
    w("                             standard_value, help_text, page_number, is_active, is_deleted)")
    w(f"SELECT t.id, mi.field_key, mi.label, {q(seed.RESULT_FIELD_TYPE)}, mi.display_order - 1000, FALSE, NULL, mi.help, 1, TRUE, FALSE")
    w("  FROM _pt_instance mi JOIN checksheet_templates t ON t.template_code = mi.template_code AND t.version = mi.version;")
    w("INSERT INTO minor_inspection_instance_field (template_id, template_field_id, source_group_label, source_prompt, source_page, display_order)")
    w("SELECT t.id, f.id, mi.source_group, mi.source_prompt, mi.source_page, mi.display_order")
    w("  FROM _pt_instance mi JOIN checksheet_templates t ON t.template_code = mi.template_code AND t.version = mi.version")
    w("  JOIN template_fields f ON f.template_id = t.id AND f.field_key = mi.field_key;")
    w("")

    # ---------------------------------------------------------------------- applicability --
    w("-- Every performa of every slot applies to every MINOR variant; the slot is required.")
    w("INSERT INTO checksheet_template_applicability (template_id, schedule_family, schedule_variant, workflow_stage_type, is_required, is_active)")
    w("SELECT t.id, 'MINOR', v.variant, 'SCHEDULE_INSPECTION', TRUE, TRUE")
    w("  FROM _pt_templates pt JOIN checksheet_templates t ON t.template_code = pt.template_code AND t.version = pt.version")
    w(f" CROSS JOIN (VALUES {', '.join('(' + q(v) + ')' for v in MINOR_RUNTIME_VARIANTS)}) AS v(variant);")
    w("")

    # ----------------------------------------------------------------------- verification --
    tpl_join = ("JOIN checksheet_templates t ON t.id = {x}.template_id "
                "JOIN _pt_templates pt ON pt.template_code = t.template_code AND pt.version = t.version")
    w("DO $$")
    w("DECLARE v_n int; b record;")
    w("BEGIN")
    checks = [
        ("SELECT count(*) FROM checksheet_templates t JOIN _pt_templates pt ON pt.template_code = t.template_code "
         "AND pt.version = t.version WHERE t.is_active AND t.minor_inspection_equipment_id IS NOT NULL "
         "AND t.equipment_id IS NULL", n_tpl, "new active source-controlled templates"),
        (f"SELECT count(*) FROM template_fields f {tpl_join.format(x='f')}", n_fields, "new template fields"),
        (f"SELECT count(*) FROM template_fields f {tpl_join.format(x='f')} WHERE f.field_type = 'group' AND NOT f.required",
         n_groups, "group headings"),
        (f"SELECT count(*) FROM template_fields f {tpl_join.format(x='f')} WHERE f.field_type = 'select'",
         n_select, "select controls"),
        (f"SELECT count(*) FROM template_fields f {tpl_join.format(x='f')} WHERE f.field_type <> 'group' AND f.display_order > 0 "
         "AND (f.standard_value IS NULL OR NOT f.required)", 0, "results without a printed Standard or not required"),
        (f"SELECT count(*) FROM minor_inspection_checkpoint c {tpl_join.format(x='c')}", n_cp, "checkpoint provenance rows"),
        (f"SELECT count(*) FROM minor_inspection_checkpoint_schedule cs JOIN minor_inspection_checkpoint c ON c.id = cs.checkpoint_id "
         f"{tpl_join.format(x='c')}", n_sched, "checkpoint schedule rows"),
        (f"SELECT count(*) FROM minor_inspection_instance_field mi {tpl_join.format(x='mi')}", len(meta), "instance metadata fields"),
        (f"SELECT count(*) FROM checksheet_template_applicability a {tpl_join.format(x='a')} "
         "WHERE a.is_active AND a.is_required AND a.workflow_stage_type = 'SCHEDULE_INSPECTION'", n_appl, "applicability rows"),
        (f"SELECT count(*) FROM checksheet_templates WHERE id IN ({legacy_ids}) AND NOT is_active", len(retire),
         "retired legacy templates"),
        (f"SELECT count(*) FROM checksheet_template_applicability WHERE template_id IN ({legacy_ids}) AND NOT is_active",
         n_retired_appl, "retired legacy applicability rows"),
        (f"SELECT count(*) FROM checksheet_templates WHERE minor_inspection_equipment_id IN ({slot_ids}) AND is_active",
         per_tech["3_PHASE"], "active templates on the 3_PHASE slots"),
    ]
    for v in MINOR_RUNTIME_VARIANTS:
        n = sum(1 for _, c in rows if v in c["variants"])
        checks.append((f"SELECT count(*) FROM minor_inspection_checkpoint_schedule cs JOIN minor_inspection_checkpoint c "
                       f"ON c.id = cs.checkpoint_id {tpl_join.format(x='c')} WHERE cs.schedule_variant = {q(v)}",
                       n, f"resolved {v} rows"))
    for sql, expected, label in checks:
        w(f"  {sql.replace('SELECT count(*)', 'SELECT count(*) INTO v_n', 1)};")
        w(f"  IF v_n <> {expected} THEN RAISE EXCEPTION '{label}: expected {expected}, found %', v_n; END IF;")
    for s in existing:
        w(f"  SELECT count(*) INTO v_n FROM minor_inspection_equipment WHERE id = {s['equipment_id']} AND name = {q(built['names'][s['code']])}")
        w(f"     AND source_code = {q(s['code'])} AND display_order = {s['display_order']} AND is_active;")
        w(f"  IF v_n <> 1 THEN RAISE EXCEPTION 'slot {s['equipment_id']} identity changed'; END IF;")
    for tech in ("3_PHASE", "CONVENTIONAL"):
        w(f"  SELECT count(*) INTO v_n FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id")
        w(f"   WHERE s.code = {q(section)} AND e.technology = {q(tech)} AND e.source_code IN ('HRPT_PT_1', 'HRPT_PT_2') AND e.is_active;")
        w(f"  IF v_n <> 2 THEN RAISE EXCEPTION '{tech} must have exactly two Pantograph slots, found %', v_n; END IF;")
        # Alternatives collapse within a slot: every active template of a slot is a distinct performa.
        w(f"  SELECT count(*) INTO v_n FROM (SELECT t.minor_inspection_equipment_id FROM checksheet_templates t")
        w(f"    JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id")
        w(f"    WHERE e.technology = {q(tech)} AND e.source_code IN ('HRPT_PT_1', 'HRPT_PT_2') AND t.is_active")
        w(f"    GROUP BY 1 HAVING count(*) = {len(perfs)} AND count(DISTINCT t.minor_inspection_performa_variant) = {len(perfs)}) x;")
        w(f"  IF v_n <> 2 THEN RAISE EXCEPTION '{tech}: each slot must offer exactly {len(perfs)} distinct performas'; END IF;")
    w("  SELECT * INTO b FROM _pt_baseline;")
    w("  IF (SELECT count(*) FROM equipment) <> b.legacy_equipment THEN RAISE EXCEPTION 'legacy equipment changed'; END IF;")
    w("  IF (SELECT count(*) FROM section_equipment_map) <> b.section_equipment_map THEN RAISE EXCEPTION 'section_equipment_map changed'; END IF;")
    w("  IF (SELECT count(*) FROM checksheet_template_applicability WHERE workflow_stage_type IN ('TEST_BEFORE','TEST_AFTER')) <> b.tbta_applicability THEN RAISE EXCEPTION 'TB/TA applicability changed'; END IF;")
    w(f"  IF (SELECT count(*) FROM checksheet_templates) <> b.templates + {n_tpl} THEN RAISE EXCEPTION 'unexpected template count'; END IF;")
    w(f"  IF (SELECT count(*) FROM checksheet_templates WHERE is_active) <> b.active_templates + {n_tpl - len(retire)} THEN RAISE EXCEPTION 'unexpected active template count'; END IF;")
    w(f"  IF (SELECT count(*) FROM template_fields) <> b.fields + {n_fields} THEN RAISE EXCEPTION 'unexpected field count'; END IF;")
    w(f"  IF (SELECT count(*) FROM minor_inspection_equipment) <> b.minor_equipment + {len(new_slots)} THEN RAISE EXCEPTION 'unexpected minor equipment count'; END IF;")
    w(f"  IF (SELECT count(*) FROM minor_inspection_checkpoint) <> b.minor_checkpoints + {n_cp} THEN RAISE EXCEPTION 'unexpected checkpoint count'; END IF;")
    w(f"  IF (SELECT count(*) FROM minor_inspection_checkpoint_schedule) <> b.schedule_rows + {n_sched} THEN RAISE EXCEPTION 'unexpected schedule row count'; END IF;")
    w(f"  IF (SELECT count(*) FROM checksheet_template_applicability) <> b.applicability + {n_appl} THEN RAISE EXCEPTION 'unexpected applicability count'; END IF;")
    w(f"  IF (SELECT count(*) FROM checksheet_template_applicability WHERE is_active) <> b.active_applicability + {n_appl - n_retired_appl} THEN RAISE EXCEPTION 'unexpected active applicability count'; END IF;")
    w("  IF (SELECT count(*) FROM checksheet_header) <> b.headers THEN RAISE EXCEPTION 'checksheet_header changed'; END IF;")
    w("  IF (SELECT count(*) FROM checksheet_value) <> b.answers THEN RAISE EXCEPTION 'recorded answers changed'; END IF;")
    w("  IF (SELECT count(*) FROM minor_inspection_stage_configuration) <> b.stage_rows THEN RAISE EXCEPTION 'stage configuration changed'; END IF;")
    w("  IF EXISTS (SELECT 1 FROM minor_inspection_stage_configuration WHERE all_required_sections_configured) THEN")
    w("    RAISE EXCEPTION 'Minor Inspection configuration must not be declared complete by this revision'; END IF;")
    # Nothing pre-existing changed except the documented rows.
    w("  IF (SELECT md5(string_agg(id || ':' || field_type || ':' || coalesce(options, '') || ':' || field_label, ',' ORDER BY id))")
    w("        FROM template_fields WHERE id <= b.max_field_id) IS DISTINCT FROM b.fields_digest")
    w("    THEN RAISE EXCEPTION 'a pre-existing template field changed'; END IF;")
    w("  IF (SELECT md5(string_agg(id || ':' || source_code || ':' || name || ':' || display_order || ':' || is_active, ',' ORDER BY id))")
    w("        FROM minor_inspection_equipment WHERE id NOT IN (" + slot_ids + ") AND NOT (technology = 'CONVENTIONAL' AND source_code IN ('HRPT_PT_1', 'HRPT_PT_2')))")
    w("        IS DISTINCT FROM b.other_equipment_digest THEN RAISE EXCEPTION 'other minor equipment changed'; END IF;")
    w("  IF (SELECT md5(string_agg(t.id || ':' || t.is_active || ':' || t.template_name, ',' ORDER BY t.id))")
    w("        FROM checksheet_templates t WHERE t.id NOT IN (" + legacy_ids + ")")
    w("         AND NOT EXISTS (SELECT 1 FROM _pt_templates pt WHERE pt.template_code = t.template_code AND pt.version = t.version))")
    w("        IS DISTINCT FROM b.other_templates_digest THEN RAISE EXCEPTION 'another template changed'; END IF;")
    w("  IF (SELECT md5(string_agg(a.id || ':' || a.is_active || ':' || a.is_required, ',' ORDER BY a.id))")
    w("        FROM checksheet_template_applicability a WHERE a.template_id NOT IN (" + legacy_ids + ")")
    w("         AND NOT EXISTS (SELECT 1 FROM checksheet_templates t JOIN _pt_templates pt ON pt.template_code = t.template_code")
    w("                          AND pt.version = t.version WHERE t.id = a.template_id))")
    w("        IS DISTINCT FROM b.other_applicability_digest THEN RAISE EXCEPTION 'other applicability changed'; END IF;")
    w("END $$;")
    w("")
    w("COMMIT;")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", type=Path, required=True)
    ap.add_argument("--slots", type=Path, required=True)
    ap.add_argument("--migration", type=Path, required=True)
    ap.add_argument("--audit", type=Path, required=True)
    args = ap.parse_args()
    library = load_library(args.library)
    slots = load_slots(args.slots, library)
    built = plan(library, slots)
    args.audit.write_text(json.dumps(audit(library, slots, built), indent=2, ensure_ascii=False) + "\n")
    args.migration.write_text(build_sql(library, slots, built, args.migration.name))
    print(f"wrote {args.migration} and {args.audit}")


if __name__ == "__main__":
    main()
