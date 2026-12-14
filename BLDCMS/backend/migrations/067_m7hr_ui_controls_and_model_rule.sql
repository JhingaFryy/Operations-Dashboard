-- 067_m7hr_ui_controls_and_model_rule.sql
--
-- The presentation control and the model rule for M7-HR 3_PHASE points 18, 18.1, 18.2 and 18.3.
--
-- WHY THIS IS NOT PART OF THE SEED
-- A Minor Inspection seed writes the printed maintenance content and nothing else; the answer
-- CONTROL is a separate, approved presentation decision reconciled by its own forward migration
-- (the precedent is 041_minor_inspection_ui_controls.sql, and
-- tests/test_minor_inspection_ui_controls.py enforces that a seed never carries it). 066 therefore
-- seeds these four rows as ordinary text results, exactly like every other row, and this migration
-- turns them into the approved dropdown.
--
-- WHAT IT DOES, FOR FOUR ROWS ONLY
--   field_type               text  -> select
--   options                  NULL  -> 'OK, Not OK, N/A'
--   required_for_loco_models NULL  -> ARRAY['WAP5']
--
-- THE RULE
-- The printed sheet gives these rows to every 3_PHASE locomotive, but the brake cylinder actuator
-- and parking brake they describe are real work only on a WAP-5. The rows stay VISIBLE to every
-- eligible model - nothing is hidden, loco_models is deliberately untouched - and a WAP-7 or a
-- WAG9-family locomotive answers "N/A". required_for_loco_models is what refuses "N/A" for a WAP-5,
-- for which these are the only rows that exist.
--
-- Touches template_fields.field_type, options and required_for_loco_models for these four rows and
-- nothing else. Every other column, every other field and all provenance are asserted unchanged.

BEGIN;

DO $$
DECLARE
    v_serials CONSTANT text[] := ARRAY['18', '18.1', '18.2', '18.3'];
    v_n            int;
    v_fields_total int;
    v_selects_before int;
    v_provenance   int;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'template_fields'
                      AND column_name = 'required_for_loco_models') THEN
        RAISE EXCEPTION 'template_fields.required_for_loco_models is missing - apply migration 064 first';
    END IF;

    SELECT count(*) INTO v_n
      FROM template_fields f
      JOIN minor_inspection_checkpoint c ON c.template_field_id = f.id
      JOIN checksheet_templates t ON t.id = c.template_id
     WHERE t.template_code = 'MINSP-M7HR-3PH-PNEUMATIC' AND c.source_serial_no = ANY(v_serials);
    IF v_n <> 4 THEN
        RAISE EXCEPTION 'expected the 4 rows 18-18.3 of MINSP-M7HR-3PH-PNEUMATIC (migration 066), found %', v_n;
    END IF;

    SELECT count(*) INTO v_n
      FROM template_fields f
      JOIN minor_inspection_checkpoint c ON c.template_field_id = f.id
      JOIN checksheet_templates t ON t.id = c.template_id
     WHERE t.template_code = 'MINSP-M7HR-3PH-PNEUMATIC' AND c.source_serial_no = ANY(v_serials)
       AND (f.field_type <> 'text' OR f.options IS NOT NULL OR f.required_for_loco_models IS NOT NULL);
    IF v_n <> 0 THEN
        RAISE EXCEPTION 'migration 067 has already been applied (% of the 4 rows are no longer plain text)', v_n;
    END IF;

    SELECT count(*) INTO v_fields_total FROM template_fields;
    SELECT count(*) INTO v_selects_before FROM template_fields WHERE field_type = 'select';
    SELECT count(*) INTO v_provenance FROM minor_inspection_checkpoint;

    UPDATE template_fields f
       SET field_type = 'select',
           options = 'OK, Not OK, N/A',
           required_for_loco_models = ARRAY['WAP5']::text[]
      FROM minor_inspection_checkpoint c, checksheet_templates t
     WHERE c.template_field_id = f.id AND t.id = c.template_id
       AND t.template_code = 'MINSP-M7HR-3PH-PNEUMATIC' AND c.source_serial_no = ANY(v_serials);
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n <> 4 THEN RAISE EXCEPTION 'expected to update 4 rows, updated %', v_n; END IF;

    -- Nothing else moved.
    IF (SELECT count(*) FROM template_fields) <> v_fields_total THEN
        RAISE EXCEPTION 'template_fields row count changed';
    END IF;
    IF (SELECT count(*) FROM template_fields WHERE field_type = 'select') <> v_selects_before + 4 THEN
        RAISE EXCEPTION 'dropdowns changed outside the four approved rows';
    END IF;
    IF (SELECT count(*) FROM minor_inspection_checkpoint) <> v_provenance THEN
        RAISE EXCEPTION 'checkpoint provenance changed';
    END IF;
    IF (SELECT count(*) FROM template_fields WHERE required_for_loco_models IS NOT NULL) <> 4 THEN
        RAISE EXCEPTION 'the model rule reached fields outside the four approved rows';
    END IF;
    -- The rows are never hidden: that is loco_models, and it stays NULL for all four.
    IF (SELECT count(*) FROM template_fields WHERE required_for_loco_models IS NOT NULL
                                               AND loco_models IS NOT NULL) <> 0 THEN
        RAISE EXCEPTION 'a model-ruled row must not also be model-scoped - it would be hidden, not answered N/A';
    END IF;

    RAISE NOTICE 'M7-HR 3_PHASE points 18-18.3: select OK / Not OK / N/A, N/A refused for WAP5';
END $$;

COMMIT;
