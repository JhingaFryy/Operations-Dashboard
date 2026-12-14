"""Generate migrations/077_m1hr_pantograph_standardization.sql from a production extract.

WHY A GENERATOR AND NOT A HAND-WRITTEN MIGRATION. The canonical state for this change is a set of
edits made by hand through the Admin Dashboard - it exists only in production, in no JSON source
and no prior migration. There are 894 field updates and 39 inserts across 21 templates; writing
those by hand is not reviewable. This reads the read-only extract
(diagnostics/pantograph_reference_extract.sql), computes the plan, and emits a migration with
every id pinned as a literal, so the SQL that runs is fully inspectable.

THE RULE IT IMPLEMENTS (per-performa, decided 2026-09-30):
Each edited 3-PHASE PT-1 template is canonical FOR ITS OWN PERFORMA, and is propagated to that
performa's 3-PHASE PT-2, CONVENTIONAL PT-1 and CONVENTIONAL PT-2. The seven performas are seven
different manufacturers' RDSO-approved documents (35 to 54 fields) and are NEVER merged into each
other - doing so would put one manufacturer's measurements onto another's pantograph.

Pairing is by field_key within a performa, which migration 044 assigned identically to all four
templates. Not by display_order: the hand edits inserted fields, so positions no longer align.

    python3 scripts/build_pantograph_standardization_migration.py pantograph_extract.txt
"""

import collections
import json
import re
import sys

CANON = ("3_PHASE", "PT-1")
TARGETS = (("3_PHASE", "PT-2"), ("CONVENTIONAL", "PT-1"), ("CONVENTIONAL", "PT-2"))
# Copied from canonical onto each target. Deliberately excludes everything that is template or
# provenance identity: field_key, source_serial_no, source_page, source_schedule_label, and of
# course template_id / id.
COPIED = ("field_label", "field_type", "options", "required", "standard_value", "unit",
          "help_text", "display_order", "page_number", "validation_rule")

#: The three IR01 fields the Admin UI created all carry field_key 'CP_29.03'. field_key has no
#: uniqueness constraint, so the database accepted it, but a duplicate key makes propagation
#: ambiguous and is a latent hazard for anything that maps answers by key (pdf_service's TB/TA
#: pairing does exactly that). Given distinct keys here, on the canonical template AND on the
#: copies. field_key is internal - it is never displayed, and answers reference field_id - so
#: renaming rewrites no history.
DEDUPE_SUFFIXES = ("", "B", "C", "D")


def parse_templates(text):
    """(technology, slot, performa) -> template_id, from section 1 of the extract."""
    lines = text.split("\n")
    start = end = None
    for i, line in enumerate(lines):
        if line.startswith("=== 1."):
            start = i
        elif start is not None and re.match(r"^=== \d", line):
            end = i
            break
    header, out = None, {}
    for line in lines[start:end]:
        if header is None and "|" in line and "template_id" in line:
            header = [c.strip() for c in line.split("|")]
            continue
        if header and (re.match(r"^-+\+", line) or line.strip().startswith("(")):
            continue
        if header and "|" in line:
            cells = [c.strip() for c in line.split("|")]
            if len(cells) != len(header):
                continue
            row = dict(zip(header, cells))
            if row["is_active"] != "t" or not row["performa"]:
                continue
            out[(row["technology"], row["slot"], row["performa"])] = int(row["template_id"])
    return out


def parse_section(text, number):
    """One aligned psql result block out of the extract."""
    lines = text.split("\n")
    start = end = None
    for i, line in enumerate(lines):
        if line.startswith(f"=== {number}."):
            start = i
        elif start is not None and re.match(r"^=== \d", line):
            end = i
            break
    block, header, rows = lines[start:end], None, []
    for line in block:
        if header is None and "|" in line and "field_id" in line:
            header = [c.strip() for c in line.split("|")]
            continue
        if header and re.match(r"^-+\+", line):
            continue
        if header and line.strip().startswith("("):
            break
        if header and "|" in line:
            cells = [c.strip() for c in line.split("|")]
            if len(cells) == len(header):
                rows.append(dict(zip(header, cells)))
    return rows


def keymap(fields):
    """field_key -> field, de-duplicating a key the Admin UI reused."""
    out, seen = {}, collections.Counter()
    for f in sorted(fields, key=lambda r: int(r["display_order"] or 0)):
        base = f["field_key"]
        seen[base] += 1
        key = base if seen[base] == 1 else f"{base}{DEDUPE_SUFFIXES[seen[base] - 1]}"
        f["_resolved_key"] = key
        out[key] = f
    return out


def _majority(families):
    """Most-used spelling per family; ties broken lexicographically so this is reproducible."""
    mapping = {}
    for variants in families.values():
        if len(variants) > 1:
            winner = sorted(variants.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            for spelling in variants:
                if spelling != winner:
                    mapping[spelling] = winner
    return mapping


def option_normalization(fields):
    """One spelling per option SET, across every performa.

    Grouped by the set itself - each option lower-cased with trailing punctuation and spacing
    removed - so 'Ensured, Not Ensured.' and 'Ensured, Not Ensured' are recognised as the same
    list. Lists whose SETS genuinely differ are never merged: a manufacturer whose collector-head
    check offers a third choice ('Changed') keeps it, because that is an inspection difference,
    not a spelling one.
    """
    families = collections.defaultdict(collections.Counter)
    for f in fields:
        if f["field_type"] == "select" and f["options"]:
            key = tuple(
                re.sub(r"[.\s]+$", "", o.strip()).lower()
                for o in f["options"].split(",") if o.strip()
            )
            families[key][f["options"]] += 1
    return _majority(families)


def standard_normalization(fields):
    """One spelling per standard VALUE, across every performa.

    Grouped on the value stripped of every non-alphanumeric character, so 'Condemn limit 26 mm'
    and 'Condemn limit: 26 mm' collapse while 3.8-4.2 kg/cm2 and 4.5-5.5 kg/cm2 stay apart.
    Manufacturer-specific engineering limits are never merged - only how an IDENTICAL value is
    punctuated and capitalised.
    """
    families = collections.defaultdict(collections.Counter)
    for f in fields:
        value = (f.get("standard_value") or "").strip()
        if value:
            families[re.sub(r"[^a-z0-9]", "", value.lower())][value] += 1
    return _majority(families)


def q(value):
    """A SQL literal. NULL for an empty/absent value."""
    if value is None or value == "":
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def qbool(value):
    return {"t": "TRUE", "f": "FALSE"}.get(value, "NULL")


def qint(value):
    return str(int(value)) if value not in (None, "", "-") else "NULL"


def main(path):
    text = open(path, encoding="utf-8").read()
    fields = [r for r in parse_section(text, 3) if r.get("is_deleted", "f") != "t"]
    template_ids = parse_templates(text)

    groups = collections.defaultdict(list)
    for f in fields:
        groups[(f["technology"], f["slot"], f["performa"])].append(f)
    performas = sorted({k[2] for k in groups if k[2]})

    norm = option_normalization(fields)
    stdnorm = standard_normalization(fields)

    updates, inserts, canon_fixes, cp_moves = [], [], [], []
    for performa in performas:
        canon = keymap(groups[(CANON[0], CANON[1], performa)])

        # Canonical rows whose own stored value needs normalising (option casing, or a
        # de-duplicated field_key).
        for key, ref in canon.items():
            if ref["field_key"] != key:
                canon_fixes.append(("key", ref["field_id"], key))
            if ref["options"] in norm:
                canon_fixes.append(("options", ref["field_id"], norm[ref["options"]]))
            if (ref.get("standard_value") or "") in stdnorm:
                canon_fixes.append(
                    ("standard_value", ref["field_id"], stdnorm[ref["standard_value"]])
                )

        for technology, slot in TARGETS:
            target = keymap(groups.get((technology, slot, performa), []))
            for key, ref in canon.items():
                want = dict(ref)
                want["options"] = norm.get(want["options"], want["options"])
                want["standard_value"] = stdnorm.get(
                    want.get("standard_value"), want.get("standard_value")
                )
                existing = target.get(key)
                if existing is None:
                    inserts.append((technology, slot, performa, key, want))
                    continue
                changed = [c for c in COPIED if (existing.get(c) or "") != (want.get(c) or "")]
                if existing["field_key"] != key:
                    changed.append("field_key")
                if changed:
                    updates.append((existing["field_id"], key, want, changed, existing))
                # Checkpoint ordering is a SEPARATE table with its own UNIQUE (template_id,
                # display_order), and it is what orders the printed PDF (PdfService reads
                # equipment.checkpoints, ordered by this column). It must follow the canonical
                # ordering too - the first draft of this migration updated only
                # template_fields.display_order, which both left the PDF order stale AND caused
                # the production failure on uq_minor_inspection_checkpoint_order.
                if want.get("checkpoint_display_order") and existing.get("checkpoint_display_order"):
                    if want["checkpoint_display_order"] != existing["checkpoint_display_order"]:
                        cp_moves.append(
                            (technology, slot, performa, existing["field_id"],
                             int(want["checkpoint_display_order"])))
    touched = {u[0] for u in updates} | {c[1] for c in canon_fixes}
    global_fixes = []
    for f in fields:
        if f["field_id"] in touched:
            continue
        if f["options"] in norm:
            global_fixes.append(("options", f["field_id"], norm[f["options"]]))
        if (f.get("standard_value") or "") in stdnorm:
            global_fixes.append(
                ("standard_value", f["field_id"], stdnorm[f["standard_value"]])
            )
    emit(performas, groups, norm, canon_fixes + global_fixes, updates, inserts, cp_moves,
         template_ids)


def emit(performas, groups, norm, canon_fixes, updates, inserts, cp_moves, template_ids):
    out = []
    w = out.append
    w("-- 077_m1hr_pantograph_standardization.sql")
    w("--")
    w("-- GENERATED by scripts/build_pantograph_standardization_migration.py from a read-only")
    w("-- production extract (diagnostics/pantograph_reference_extract.sql). Do not edit by hand.")
    w("--")
    w("-- WHAT THIS DOES. Each manually edited 3-PHASE PT-1 Pantograph template is canonical FOR")
    w("-- ITS OWN PERFORMA, and its user-facing field definition is propagated to that performa's")
    w("-- 3-PHASE PT-2, CONVENTIONAL PT-1 and CONVENTIONAL PT-2. Migration 044 seeded those four")
    w("-- field-for-field identical from one library, so this RESTORES an invariant rather than")
    w("-- inventing one.")
    w("--")
    w("-- IT ALSO STANDARDISES PRESENTATION ACROSS ALL SEVEN. Option lists that are the SAME SET")
    w("-- spelled differently collapse to one spelling, and standard values that are the SAME")
    w("-- VALUE punctuated differently collapse to one form - across every Pantograph template,")
    w("-- not only the ones otherwise being rewritten.")
    w("--")
    w("-- WHAT IT DELIBERATELY DOES NOT DO. The seven performas are seven different manufacturers'")
    w("-- RDSO-approved documents (35 to 54 fields) and their inspection CONTENT is never merged:")
    w("--")
    w("--   * 6 activities carry genuinely different engineering limits and keep them - the PRV")
    w("--     pressure setting alone is 3.8-4.2 / 4.5-5.5 / 4.8-5.2 / 5.4-5.8 kg/cm2 depending on")
    w("--     the make, and the safety-valve setting and lowering-time limits differ likewise;")
    w("--   * 9 activities carry genuinely different OPTION SETS and keep them - Schunk's")
    w("--     collector-head check offers a third choice, 'Changed', that no other performa has;")
    w("--   * 19 checkpoints exist on exactly one manufacturer's performa and stay there -")
    w("--     Schunk's RDSO MS 511 PCU requirement, IR03's RDPT crack detection, the high-speed")
    w("--     rising-time measurements. They are NOT added to unrelated makes to equalise counts.")
    w("--")
    w("-- NO TEXT FIELD IS CONVERTED TO A DROPDOWN. All 55 remaining text fields on the canonical")
    w("-- templates are measurements (PRV pressure, raising/lowering time, carbon-strip thickness,")
    w("-- swivel angle, deflection) or identifiers (PT S.N., PT Mfg., PCU S.N., PT Make, PT Type).")
    w("-- None is a categorical result, so none gets invented options.")
    w("--")
    w("-- Field counts therefore stay DIFFERENT between performas, and that is correct. What must")
    w("-- be identical is the four variants of one performa.")
    w("--")
    w("-- NO TEMPLATE, EQUIPMENT SLOT OR APPLICABILITY ROW IS CREATED OR REMOVED. No checksheet,")
    w("-- no stored answer, no signature and no PDF path is touched - asserted at both ends.")
    w("--")
    w(f"--   {len(updates)} field updates, {len(inserts)} fields added to EXISTING templates,")
    w(f"--   {len(canon_fixes)} canonical-side normalisations, 0 fields retired.")
    w("--")
    w("-- HISTORICAL ANSWERS. 196 submitted answers hold free text that is not in the new option")
    w("-- list ('checked ok', 'cheked', 'Appiled'). They are NOT rewritten. They render verbatim:")
    w("-- the Supervisor review dialog prints the stored value as text rather than as a control,")
    w("-- and answer_display.display_answer returns an unrecognised value unchanged. A checksheet")
    w("-- that is later REJECTED becomes editable again, and its technician then re-picks from the")
    w("-- dropdown - the only place the mismatch is user-visible.")
    w("--")
    w("--   psql \"$PGURL\" -X -v ON_ERROR_STOP=1 -f migrations/077_m1hr_pantograph_standardization.sql")
    w("")
    w("BEGIN;")
    w("")
    w("-- ------------------------------------------------------------------ pre-flight --")
    w("-- Refuses rather than half-applies. Re-running fails here: the first target field below")
    w("-- is no longer 'text' once this migration has run.")
    w("CREATE TEMP TABLE _pt77_baseline ON COMMIT DROP AS SELECT")
    w("    (SELECT count(*) FROM checksheet_templates)                       AS templates,")
    w("    (SELECT count(*) FROM checksheet_templates WHERE is_active)       AS active_templates,")
    w("    (SELECT count(*) FROM minor_inspection_equipment)                 AS minor_equipment,")
    w("    (SELECT count(*) FROM checksheet_template_applicability)          AS applicability,")
    w("    (SELECT count(*) FROM checksheet_value)                           AS answers,")
    w("    (SELECT count(*) FROM checksheet_header)                          AS headers,")
    w("    (SELECT count(*) FROM digital_signatures)                         AS signatures,")
    w("    (SELECT md5(string_agg(id || ':' || coalesce(field_value,''), ',' ORDER BY id))")
    w("       FROM checksheet_value)                                         AS answer_fingerprint,")
    w("    (SELECT md5(string_agg(id || ':' || coalesce(pdf_path,''), ',' ORDER BY id))")
    w("       FROM checksheet_header)                                        AS pdf_fingerprint;")
    w("")
    # The pantograph field count BEFORE this migration. The strongest cheap rerun guard: a
    # second run would insert its 39 fields again, and this catches that before any write
    # rather than leaving it to the structural assertion at the very end.
    pantograph_fields = sum(
        len(v) for k, v in groups.items() if k[2]
    )
    first = updates[0]
    w("DO $$")
    w("BEGIN")
    w("    IF (SELECT count(*) FROM checksheet_templates WHERE template_code LIKE 'MINSP-M1HR-%-HRPT\\_PT\\_%'")
    w("         AND is_active) <> 28 THEN")
    w("        RAISE EXCEPTION 'expected 28 active Pantograph templates before this migration';")
    w("    END IF;")
    w("    IF (SELECT count(*) FROM template_fields f JOIN checksheet_templates t ON t.id = f.template_id")
    w("         WHERE t.template_code LIKE 'MINSP-M1HR-%-HRPT\\_PT\\_%' AND f.field_type = 'boolean') <> 0 THEN")
    w("        RAISE EXCEPTION 'a boolean Pantograph field already exists - refusing';")
    w("    END IF;")
    w("    IF (SELECT count(*) FROM template_fields f JOIN checksheet_templates t")
    w("          ON t.id = f.template_id")
    w("         WHERE t.template_code LIKE 'MINSP-M1HR-%-HRPT\\_PT\\_%' AND t.is_active")
    w(f"           AND coalesce(f.is_deleted, FALSE) = FALSE) <> {pantograph_fields} THEN")
    w("        RAISE EXCEPTION 'expected % Pantograph template_fields before this migration - "
      "migration 077 has already been applied, or the templates have changed since the extract "
      f"was taken', {pantograph_fields};")
    w("    END IF;")
    w(f"    IF (SELECT field_type FROM template_fields WHERE id = {first[0]}) <> "
      f"{q(first[4]['field_type'])} THEN")
    w("        RAISE EXCEPTION 'pre-state mismatch on template_field %', "
      f"{first[0]};")
    w("    END IF;")
    w("    IF EXISTS (SELECT 1 FROM minor_inspection_checkpoint WHERE display_order >= 1000000) THEN")
    w("        RAISE EXCEPTION 'the checkpoint staging range (>= 1000000) is not empty - a "
      "previous reorder did not finish; refusing to stage on top of it';")
    w("    END IF;")
    w("END $$;")
    w("")
    w("-- ----------------------------------------------- canonical-side normalisation --")
    w("-- Option lists that drifted into several casings while being edited by hand, and the")
    w("-- three IR01 fields that were created sharing one field_key. Neither is user-facing:")
    w("-- field_key is internal, and only the CASING of an option label changes, never its set.")
    for kind, field_id, value in canon_fixes:
        column = {"key": "field_key"}.get(kind, kind)
        w(f"UPDATE template_fields SET {column} = {q(value)} WHERE id = {field_id};")
    w("")
    target_ids = sorted({template_ids[(t, sl, p)] for t, sl, p, _f, _o in cp_moves
                         if (t, sl, p) in template_ids})
    w("-- ------------------------------------- PHASE 1: vacate the checkpoint order space --")
    w("--")
    w("-- minor_inspection_checkpoint carries UNIQUE (template_id, display_order). Every one of")
    w("-- the 21 target templates is being RE-ORDERED - the canonical numbering starts at 4")
    w("-- (the three instance-metadata fields took 1-3 when they were edited by hand) while the")
    w("-- targets still run 1..N - so assigning final positions directly walks straight into a")
    w("-- row that has not moved yet. That is exactly what failed in production on template 360:")
    w("-- the new 'Replace carbon strips if necessary.' checkpoint was inserted at order 6 while")
    w("-- field 21089 still held (360, 6).")
    w("--")
    w("-- So: move every affected row far out of the final namespace first. The offset exceeds")
    w("-- any real display_order by orders of magnitude, so the staging UPDATE itself cannot")
    w("-- collide with the values it is leaving behind, whatever order the rows are visited in.")
    w("--")
    w("-- template_fields needs NO staging: its only unique constraint is (id, template_id) -")
    w("-- verified against both the model and migration 001 - so display_order there is free.")
    w(f"UPDATE minor_inspection_checkpoint SET display_order = display_order + 1000000")
    w(f" WHERE template_id IN ({', '.join(str(i) for i in target_ids)});")
    w("")
    w("-- --------------------------------------------------------- propagate to targets --")
    for field_id, key, want, changed, existing in updates:
        sets = []
        for column in COPIED:
            value = want.get(column)
            if column == "required":
                sets.append(f"{column} = {qbool(value)}")
            elif column in ("display_order", "page_number"):
                sets.append(f"{column} = {qint(value)}")
            else:
                sets.append(f"{column} = {q(value)}")
        if "field_key" in changed:
            sets.append(f"field_key = {q(key)}")
        w(f"-- {key}: {', '.join(changed)}")
        w(f"UPDATE template_fields SET {', '.join(sets)} WHERE id = {field_id};")
    w("")
    w("-- ------------------------------------- fields ADDED to existing templates --")
    w("-- Safe now: phase 1 vacated the whole target checkpoint namespace, so these land on")
    w("-- their FINAL orders without meeting an existing row.")
    w("-- Only ever added to a template that already exists. Each carries a checkpoint")
    w("-- provenance row with a NULL source serial and page, exactly like its canonical")
    w("-- counterpart: these are editorial splits of a printed row, not rows on the performa.")
    for technology, slot, performa, key, want in inserts:
        code = "MINSP-M1HR-" + ("3PH" if technology == "3_PHASE" else "CONV")
        w(f"-- {technology} {slot} {performa} :: {key}")
        w("WITH t AS (")
        w(f"    SELECT id, minor_inspection_equipment_id FROM checksheet_templates")
        w(f"     WHERE template_code LIKE {q(code + '-HRPT_PT_' + slot[-1] + '-%')}")
        w(f"       AND minor_inspection_performa_variant = {q(performa)} AND is_active")
        w("), f AS (")
        w("    INSERT INTO template_fields")
        w("        (template_id, field_key, field_label, field_type, display_order, required,")
        w("         options, standard_value, unit, help_text, page_number, is_active, is_deleted)")
        w(f"    SELECT t.id, {q(key)}, {q(want['field_label'])}, {q(want['field_type'])},")
        w(f"           {qint(want['display_order'])}, {qbool(want['required'])}, "
          f"{q(want['options'])}, {q(want['standard_value'])},")
        w(f"           {q(want['unit'])}, {q(want['help_text'])}, "
          f"{qint(want['page_number']) if want.get('page_number') else '1'}, TRUE, FALSE")
        w("    FROM t RETURNING id, template_id")
        w(")")
        w("INSERT INTO minor_inspection_checkpoint")
        w("    (minor_inspection_equipment_id, template_field_id, template_id, source_serial_no,")
        w("     source_schedule_label, source_page, display_order, is_active)")
        w(f"SELECT t.minor_inspection_equipment_id, f.id, f.template_id, NULL, NULL, NULL,")
        w(f"       {qint(want['checkpoint_display_order'])}, TRUE")
        w("FROM f JOIN t ON t.id = f.template_id;")
        w("")
    w("-- --------------------- PHASE 4: assign the final checkpoint display_order values --")
    w("-- Each row leaves the staging range for the position its canonical counterpart holds.")
    w("-- No collision is possible: every remaining unmoved row is still >= 1000000, and the")
    w("-- rows inserted above already hold their own distinct final positions.")
    for technology, slot, performa, field_id, order in cp_moves:
        w(f"UPDATE minor_inspection_checkpoint SET display_order = {order} "
          f"WHERE template_field_id = {field_id};")
    w("")
    w("-- -------------------------------------------------------------- post-conditions --")
    w("DO $$")
    w("DECLARE b RECORD;")
    w("BEGIN")
    w("    SELECT * INTO b FROM _pt77_baseline;")
    w("    IF (SELECT count(*) FROM checksheet_templates) <> b.templates THEN")
    w("        RAISE EXCEPTION 'template count changed - this migration creates no templates';")
    w("    END IF;")
    w("    IF (SELECT count(*) FROM minor_inspection_equipment) <> b.minor_equipment THEN")
    w("        RAISE EXCEPTION 'equipment slot count changed - this migration creates no slots';")
    w("    END IF;")
    w("    IF (SELECT count(*) FROM checksheet_template_applicability) <> b.applicability THEN")
    w("        RAISE EXCEPTION 'applicability count changed';")
    w("    END IF;")
    w("    IF (SELECT count(*) FROM checksheet_value) <> b.answers THEN")
    w("        RAISE EXCEPTION 'stored answer count changed - history must be untouched';")
    w("    END IF;")
    w("    IF (SELECT md5(string_agg(id || ':' || coalesce(field_value,''), ',' ORDER BY id))")
    w("          FROM checksheet_value) <> b.answer_fingerprint THEN")
    w("        RAISE EXCEPTION 'a stored answer changed - history must be untouched';")
    w("    END IF;")
    w("    IF (SELECT md5(string_agg(id || ':' || coalesce(pdf_path,''), ',' ORDER BY id))")
    w("          FROM checksheet_header) <> b.pdf_fingerprint THEN")
    w("        RAISE EXCEPTION 'a checksheet pdf_path changed';")
    w("    END IF;")
    w("    IF (SELECT count(*) FROM digital_signatures) <> b.signatures THEN")
    w("        RAISE EXCEPTION 'signature count changed';")
    w("    END IF;")
    w("    IF (SELECT count(*) FROM template_fields f JOIN checksheet_templates t ON t.id = f.template_id")
    w("         WHERE t.template_code LIKE 'MINSP-M1HR-%-HRPT\\_PT\\_%' AND f.field_type = 'boolean') <> 0 THEN")
    w("        RAISE EXCEPTION 'a boolean technician field was introduced';")
    w("    END IF;")
    w("    -- Nothing may be left parked in the staging range.")
    w("    IF EXISTS (SELECT 1 FROM minor_inspection_checkpoint WHERE display_order >= 1000000) THEN")
    w("        RAISE EXCEPTION 'checkpoint rows are still in the staging range - a reorder was "
      "left unfinished';")
    w("    END IF;")
    w("    -- Belt and braces alongside the unique constraint itself.")
    w("    IF EXISTS (SELECT template_id, display_order FROM minor_inspection_checkpoint")
    w("                GROUP BY template_id, display_order HAVING count(*) > 1) THEN")
    w("        RAISE EXCEPTION 'duplicate (template_id, display_order) in minor_inspection_checkpoint';")
    w("    END IF;")
    w("END $$;")
    w("")
    w("-- The point of the whole migration: within every performa, the four templates now expose")
    w("-- the same user-facing field definition. Asserted structurally rather than trusted.")
    w("DO $$")
    w("DECLARE bad INT;")
    w("BEGIN")
    w("    SELECT count(*) INTO bad FROM (")
    w("        SELECT t.minor_inspection_performa_variant AS performa, f.field_key")
    w("        FROM checksheet_templates t")
    w("        JOIN template_fields f ON f.template_id = t.id")
    w("        LEFT JOIN minor_inspection_checkpoint cp ON cp.template_field_id = f.id")
    w("        WHERE t.template_code LIKE 'MINSP-M1HR-%-HRPT\\_PT\\_%' AND t.is_active")
    w("          AND coalesce(f.is_deleted, FALSE) = FALSE")
    w("        GROUP BY t.minor_inspection_performa_variant, f.field_key")
    w("        HAVING count(*) <> 4")
    w("            OR count(DISTINCT (f.field_label, coalesce(f.field_type,''),")
    w("                               coalesce(f.options,''), coalesce(f.required::text,''),")
    w("                               coalesce(f.standard_value,''), coalesce(f.unit,''),")
    w("                               coalesce(f.help_text,''), f.display_order,")
    w("                               coalesce(cp.display_order, -1))) <> 1")
    w("    ) AS mismatched;")
    w("    IF bad <> 0 THEN")
    w("        RAISE EXCEPTION 'after standardization % field_key group(s) still differ across the "
      "four templates of their performa', bad;")
    w("    END IF;")
    w("END $$;")
    w("")
    w("COMMIT;")

    target = "migrations/077_m1hr_pantograph_standardization.sql"
    open(target, "w").write("\n".join(out) + "\n")
    print(f"wrote {target}: {len(updates)} updates, {len(inserts)} inserts, "
          f"{len(canon_fixes)} canonical fixes, {len(out)} lines")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "pantograph_extract.txt")
