-- 070_repair_template_field_ordering_defects.sql
--
-- Repairs the two ordering defects the 2026-09-24 audit found. Forward-only, scoped to the three
-- templates named here, and it repairs nothing else.
--
-- DEFECT 1 - DRIFTED MIRROR, template 326 (MINSP-M4HR-3PH-BUFFERS)
--   template_fields.display_order is already a clean 1..15, but minor_inspection_checkpoint
--   .display_order disagrees with it for 11 of the 15 rows. An earlier reorder through the admin UI
--   moved the fields and left the mirror where it was. The runtime order is the field order, so the
--   mirror is brought back into step with it - the fields themselves are NOT moved.
--
-- DEFECT 2 - DUPLICATE ORDERS, templates 5 ("Checksheet for TMB") and 162 (M2HR_BUR)
--   3 and 5 duplicate display_order pairs respectively. Neither is a Minor Inspection template
--   (no checkpoint mirror, no instance fields) and neither has a single stored checksheet value.
--   Their fields are renumbered contiguous 1..N in exactly their current order, ties broken by id -
--   the same ordering app/services/template_field_ordering.ordered_fields uses, so the admin UI and
--   this repair agree on what "current order" means.
--
-- WHAT IS NEVER TOUCHED
--   * minor_inspection_instance_field.display_order - its own metadata sequence, not a runtime
--     position (these three templates have none anyway; asserted);
--   * minor_inspection_checkpoint.source_serial_no - the printed serial of the paper performa;
--   * field ids, labels, types, options, required, standards, active flags, parent relationships;
--   * checksheet_value - not one stored answer is read or written.
--
-- Two-phase renumbering throughout: minor_inspection_checkpoint carries
-- UNIQUE (template_id, display_order) and CHECK (display_order > 0), so the staging range is a high
-- POSITIVE offset, never negative.

BEGIN;

DO $$
DECLARE
    v_drift_template  CONSTANT int   := 326;
    v_dup_templates   CONSTANT int[] := ARRAY[5, 162];
    v_expected_drift  CONSTANT int   := 11;
    v_staging         CONSTANT int   := 1000000;
    v_n               int;
    v_values_before   int;
    v_serials_before  text;
    v_labels_before   text;
BEGIN
    -- ---------------------------------------------------------------- expected before-state ----
    SELECT count(*) INTO v_n
      FROM minor_inspection_checkpoint c JOIN template_fields f ON f.id = c.template_field_id
     WHERE c.template_id = v_drift_template AND c.display_order <> f.display_order;
    IF v_n <> v_expected_drift THEN
        RAISE EXCEPTION 'expected % drifted checkpoints on template %, found % - this database is not the one that was audited; STOP',
            v_expected_drift, v_drift_template, v_n;
    END IF;

    SELECT count(*) INTO v_n FROM (
        SELECT template_id, display_order FROM template_fields
         WHERE template_id = ANY(v_dup_templates)
         GROUP BY 1, 2 HAVING count(*) > 1) z;
    IF v_n <> 8 THEN
        RAISE EXCEPTION 'expected 8 duplicate display_order pairs on templates %, found % ; STOP', v_dup_templates, v_n;
    END IF;

    IF EXISTS (SELECT 1 FROM minor_inspection_instance_field
                WHERE template_id = ANY(v_dup_templates || v_drift_template)) THEN
        RAISE EXCEPTION 'these templates were expected to have no instance metadata fields; STOP';
    END IF;

    SELECT count(*) INTO v_values_before FROM checksheet_value v JOIN template_fields f ON f.id = v.field_id
     WHERE f.template_id = ANY(v_dup_templates || v_drift_template);
    SELECT md5(string_agg(concat_ws('|', c.id, c.source_serial_no), E'\n' ORDER BY c.id))
      INTO v_serials_before FROM minor_inspection_checkpoint c WHERE c.template_id = v_drift_template;
    SELECT md5(string_agg(concat_ws('|', f.id, f.field_label, f.field_type, f.required, f.is_active,
                                    f.parent_field_id, f.standard_value), E'\n' ORDER BY f.id))
      INTO v_labels_before FROM template_fields f
     WHERE f.template_id = ANY(v_dup_templates || v_drift_template);

    -- ------------------------------------------- defect 1: bring the mirror back to the fields ----
    UPDATE minor_inspection_checkpoint c SET display_order = v_staging + c.display_order
     WHERE c.template_id = v_drift_template;
    UPDATE minor_inspection_checkpoint c SET display_order = f.display_order
      FROM template_fields f
     WHERE f.id = c.template_field_id AND c.template_id = v_drift_template;

    SELECT count(*) INTO v_n
      FROM minor_inspection_checkpoint c JOIN template_fields f ON f.id = c.template_field_id
     WHERE c.template_id = v_drift_template AND c.display_order <> f.display_order;
    IF v_n <> 0 THEN RAISE EXCEPTION 'the mirror still disagrees with % field(s)', v_n; END IF;

    -- --------------------------------------- defect 2: contiguous 1..N, current order preserved ----
    WITH ranked AS (
        SELECT id, row_number() OVER (PARTITION BY template_id
                                      ORDER BY display_order, id) AS position
          FROM template_fields WHERE template_id = ANY(v_dup_templates))
    UPDATE template_fields f SET display_order = v_staging + ranked.position
      FROM ranked WHERE ranked.id = f.id;
    UPDATE template_fields f SET display_order = f.display_order - v_staging
     WHERE f.template_id = ANY(v_dup_templates);

    -- --------------------------------------------------------------- expected after-state ----
    SELECT count(*) INTO v_n FROM (
        SELECT template_id, display_order FROM template_fields
         WHERE template_id = ANY(v_dup_templates || v_drift_template)
         GROUP BY 1, 2 HAVING count(*) > 1) z;
    IF v_n <> 0 THEN RAISE EXCEPTION '% duplicate display_order pair(s) remain', v_n; END IF;

    SELECT count(*) INTO v_n FROM (
        SELECT template_id FROM template_fields
         WHERE template_id = ANY(v_dup_templates || v_drift_template)
         GROUP BY template_id
        HAVING max(display_order) <> count(*) OR min(display_order) <> 1) z;
    IF v_n <> 0 THEN RAISE EXCEPTION '% template(s) are still not contiguous 1..N', v_n; END IF;

    -- --------------------------------------------------------------- nothing else moved ----
    SELECT count(*) INTO v_n FROM checksheet_value v JOIN template_fields f ON f.id = v.field_id
     WHERE f.template_id = ANY(v_dup_templates || v_drift_template);
    IF v_n <> v_values_before THEN
        RAISE EXCEPTION 'stored checksheet values changed (% -> %)', v_values_before, v_n;
    END IF;
    IF (SELECT md5(string_agg(concat_ws('|', c.id, c.source_serial_no), E'\n' ORDER BY c.id))
          FROM minor_inspection_checkpoint c WHERE c.template_id = v_drift_template)
       IS DISTINCT FROM v_serials_before THEN
        RAISE EXCEPTION 'a printed source serial changed - provenance must be untouched';
    END IF;
    IF (SELECT md5(string_agg(concat_ws('|', f.id, f.field_label, f.field_type, f.required, f.is_active,
                                        f.parent_field_id, f.standard_value), E'\n' ORDER BY f.id))
          FROM template_fields f WHERE f.template_id = ANY(v_dup_templates || v_drift_template))
       IS DISTINCT FROM v_labels_before THEN
        RAISE EXCEPTION 'a field changed in some column other than display_order';
    END IF;

    RAISE NOTICE 'repaired ordering: template % mirror re-synchronised (% rows), templates % renumbered contiguous; % stored values untouched',
        v_drift_template, v_expected_drift, v_dup_templates, v_values_before;
END $$;

COMMIT;
