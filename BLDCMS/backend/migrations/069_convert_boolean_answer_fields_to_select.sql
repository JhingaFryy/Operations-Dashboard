-- 069_convert_boolean_answer_fields_to_select.sql
--
-- Replaces every technician-answer BOOLEAN control with the OK / Not OK dropdown.
--
-- SCOPE, MEASURED ON PRODUCTION (2026-09-24)
--   155 template_fields rows have field_type = 'boolean' (152 active), in 22 templates:
--     * 101 in template 179 (3PH-TBTA, SHIFT, 3_PHASE Test Before / Test After) - the live one;
--     * 54 across the 21 legacy equipment templates (ids 5-26), which have no section, no
--       applicability and have never produced a single checksheet.
--   Every one of them is a TECHNICIAN ANSWER field. This migration touches template_fields only:
--   is_active, required, is_deleted and every other boolean COLUMN in this database are
--   configuration, not answers, and are not in scope - nothing here reads or writes them.
--
-- WHAT CHANGES, PER ROW
--   field_type  'boolean' -> 'select'
--   options      NULL     -> 'OK, Not OK'     (the canonical comma-separated storage this schema
--                                              already uses for every other select)
--   Nothing else: label, display_order, required, standard_value, unit, help_text, page_number,
--   parent_field_id, is_active, is_deleted, provenance - all asserted unchanged below.
--
-- HISTORY IS NOT REWRITTEN
--   501 checksheet_value rows (5 checksheets: 4 SUBMITTED, 1 UNDER_REVIEW - no DRAFT, no REJECTED)
--   hold the literal 'true' these controls wrote. They are left EXACTLY as they are. Reading them
--   as "OK" is a presentation concern and lives in app/domain/answer_display.py, so a submitted or
--   signed record keeps the bytes it was signed with.
--
-- Refuses a second application.

BEGIN;

DO $$
DECLARE
    v_expected  CONSTANT int := 155;
    v_n         int;
    v_before    text;
    v_after     text;
    v_values    int;
BEGIN
    SELECT count(*) INTO v_n FROM template_fields WHERE field_type = 'boolean';
    IF v_n = 0 THEN
        RAISE EXCEPTION 'no boolean answer fields remain - migration 069 has already been applied';
    END IF;
    IF v_n <> v_expected THEN
        RAISE EXCEPTION 'expected % boolean answer fields, found % - the database is not the one that was audited; STOP',
            v_expected, v_n;
    END IF;
    IF EXISTS (SELECT 1 FROM template_fields WHERE field_type = 'boolean' AND options IS NOT NULL) THEN
        RAISE EXCEPTION 'a boolean field already carries options - review before converting';
    END IF;

    -- The exact rows being converted, pinned by id: other fields already carry the same options
    -- ('OK, Not OK' is an existing vocabulary), so a predicate would compare different row sets.
    CREATE TEMP TABLE _converting ON COMMIT DROP AS
        SELECT id FROM template_fields WHERE field_type = 'boolean';

    -- Everything except field_type and options must come through untouched.
    SELECT md5(string_agg(t, E'\n' ORDER BY t)) INTO v_before FROM (
        SELECT concat_ws('|', id, template_id, field_key, field_label, display_order, required,
                         unit, default_value, help_text, is_active, is_deleted, standard_value,
                         authority_reference, parent_field_id, page_number) AS t
          FROM template_fields WHERE id IN (SELECT id FROM _converting)) z;
    SELECT count(*) INTO v_values FROM checksheet_value v
     WHERE v.field_id IN (SELECT id FROM _converting);

    UPDATE template_fields SET field_type = 'select', options = 'OK, Not OK'
     WHERE id IN (SELECT id FROM _converting);
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n <> v_expected THEN
        RAISE EXCEPTION 'expected to convert % fields, converted %', v_expected, v_n;
    END IF;

    SELECT md5(string_agg(t, E'\n' ORDER BY t)) INTO v_after FROM (
        SELECT concat_ws('|', id, template_id, field_key, field_label, display_order, required,
                         unit, default_value, help_text, is_active, is_deleted, standard_value,
                         authority_reference, parent_field_id, page_number) AS t
          FROM template_fields WHERE id IN (SELECT id FROM _converting)) z;
    IF v_after IS DISTINCT FROM v_before THEN
        RAISE EXCEPTION 'a converted field changed in some other column; rolling back';
    END IF;

    IF EXISTS (SELECT 1 FROM template_fields WHERE field_type = 'boolean') THEN
        RAISE EXCEPTION 'boolean answer fields still remain after the conversion';
    END IF;

    -- No stored answer was touched.
    SELECT count(*) INTO v_n FROM checksheet_value v
     WHERE v.field_id IN (SELECT id FROM _converting);
    IF v_n <> v_values THEN
        RAISE EXCEPTION 'stored answers changed (% -> %)', v_values, v_n;
    END IF;

    RAISE NOTICE 'converted % boolean answer controls to the OK / Not OK list; % stored answers left untouched',
        v_expected, v_values;
END $$;

COMMIT;
