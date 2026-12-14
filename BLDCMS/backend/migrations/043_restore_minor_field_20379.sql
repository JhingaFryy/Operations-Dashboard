-- 043_restore_minor_field_20379.sql
--
-- Restores ONE manually edited Minor Inspection field to its source-controlled state.
--
-- Field 20379 (template 321, MINSP-M35CP-3PH-COMPRESSOR, display_order 2, printed S.No. 1.1,
-- "Check the compressor for external damage/ abnormal sound/ proper functioning...") was set back
-- to a dropdown by hand on 2026-09-19 at 15:23, AFTER migration 041 had reconciled it to free text.
--
-- The source of truth for this row is scripts/data/minor_inspection/m35cp_3phase_v1.json, where the
-- checkpoint carries NO ui block, so the approved control is text with no options (user decisions
-- A7 / 2026-09-19, reaffirmed 2026-09-19 after the drift was found). The manual change was never
-- approved, so this migration reverses exactly that one edit and nothing else.
--
--   before: field_type = 'select', options = 'Check found normal, Abnormal'
--   after:  field_type = 'text',   options = NULL
--
-- Migration 041 is NOT modified. No other field, template, checkpoint or schedule row is touched.
-- Aborts (nothing written) if the field is not in the exact drifted state this migration expects.

BEGIN;

CREATE TEMP TABLE _f20379_baseline ON COMMIT DROP AS SELECT
    (SELECT count(*) FROM template_fields) AS fields,
    (SELECT count(*) FROM template_fields WHERE field_type = 'select') AS selects,
    (SELECT count(*) FROM template_fields WHERE field_type = 'text') AS texts,
    (SELECT count(*) FROM template_fields WHERE field_type = 'group') AS groups,
    (SELECT count(*) FROM minor_inspection_checkpoint) AS checkpoints,
    (SELECT count(*) FROM checksheet_value) AS values_recorded,
    (SELECT md5(string_agg(id || ':' || field_type || ':' || coalesce(options, ''), ',' ORDER BY id))
       FROM template_fields WHERE id <> 20379) AS other_fields_digest;

DO $$
DECLARE v_type text; v_options text; v_template int; v_order int; v_label text; v_n int;
BEGIN
  SELECT f.field_type, f.options, f.template_id, f.display_order, f.field_label
    INTO v_type, v_options, v_template, v_order, v_label
    FROM template_fields f WHERE f.id = 20379;
  IF NOT FOUND THEN RAISE EXCEPTION 'field 20379 does not exist'; END IF;

  -- Exact template ownership: the M35-CP Compressor performa seeded by migration 034.
  IF v_template <> 321 THEN RAISE EXCEPTION 'field 20379 belongs to template %, expected 321', v_template; END IF;
  SELECT count(*) INTO v_n FROM checksheet_templates
   WHERE id = 321 AND template_code = 'MINSP-M35CP-3PH-COMPRESSOR' AND technology = '3_PHASE';
  IF v_n <> 1 THEN RAISE EXCEPTION 'template 321 is not MINSP-M35CP-3PH-COMPRESSOR'; END IF;
  IF v_order <> 2 THEN RAISE EXCEPTION 'field 20379 is at display_order %, expected 2', v_order; END IF;
  IF v_label NOT LIKE 'Check the compressor for external damage/%' THEN
    RAISE EXCEPTION 'field 20379 does not carry the expected printed activity: %', v_label; END IF;

  -- It must be in the KNOWN post-041 drifted state - never guess at what to restore.
  IF v_type <> 'select' THEN
    RAISE EXCEPTION 'field 20379 is already field_type %, not the drifted ''select'' - nothing to restore', v_type; END IF;
  IF v_options IS DISTINCT FROM 'Check found normal, Abnormal' THEN
    RAISE EXCEPTION 'field 20379 options are %, not the known drift ''Check found normal, Abnormal''', coalesce(v_options, 'NULL'); END IF;

  -- The row must still be a source-controlled Minor checkpoint, and no answer may depend on it.
  SELECT count(*) INTO v_n FROM minor_inspection_checkpoint WHERE template_field_id = 20379;
  IF v_n <> 1 THEN RAISE EXCEPTION 'field 20379 has % Minor checkpoint provenance rows, expected 1', v_n; END IF;
  SELECT count(*) INTO v_n FROM checksheet_value WHERE field_id = 20379;
  IF v_n <> 0 THEN RAISE EXCEPTION 'field 20379 already has % recorded answers - refusing to change its control', v_n; END IF;
END $$;

UPDATE template_fields
   SET field_type = 'text', options = NULL
 WHERE id = 20379 AND template_id = 321 AND field_type = 'select'
   AND options = 'Check found normal, Abnormal';

DO $$
DECLARE b record; v_type text; v_options text;
BEGIN
  SELECT field_type, options INTO v_type, v_options FROM template_fields WHERE id = 20379;
  IF v_type <> 'text' OR v_options IS NOT NULL THEN
    RAISE EXCEPTION 'restore failed: field 20379 is %/%', v_type, coalesce(v_options, 'NULL'); END IF;

  SELECT * INTO b FROM _f20379_baseline;
  -- Exactly one field changed, and it changed from select to text.
  IF (SELECT count(*) FROM template_fields) <> b.fields THEN RAISE EXCEPTION 'field count changed'; END IF;
  IF (SELECT count(*) FROM template_fields WHERE field_type = 'select') <> b.selects - 1 THEN
    RAISE EXCEPTION 'select count did not fall by exactly one'; END IF;
  IF (SELECT count(*) FROM template_fields WHERE field_type = 'text') <> b.texts + 1 THEN
    RAISE EXCEPTION 'text count did not rise by exactly one'; END IF;
  IF (SELECT count(*) FROM template_fields WHERE field_type = 'group') <> b.groups THEN
    RAISE EXCEPTION 'group count changed'; END IF;
  -- Every other field in the database is byte-for-byte as it was.
  IF (SELECT md5(string_agg(id || ':' || field_type || ':' || coalesce(options, ''), ',' ORDER BY id))
        FROM template_fields WHERE id <> 20379) IS DISTINCT FROM b.other_fields_digest THEN
    RAISE EXCEPTION 'another field changed - refusing to commit'; END IF;
  IF (SELECT count(*) FROM minor_inspection_checkpoint) <> b.checkpoints THEN RAISE EXCEPTION 'checkpoints changed'; END IF;
  IF (SELECT count(*) FROM checksheet_value) <> b.values_recorded THEN RAISE EXCEPTION 'recorded answers changed'; END IF;
END $$;

COMMIT;
