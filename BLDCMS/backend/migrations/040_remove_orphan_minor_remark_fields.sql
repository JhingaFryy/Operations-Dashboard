-- 040_remove_orphan_minor_remark_fields.sql  -- PREPARED, NOT APPLIED. Run only after approval.
--
-- Removes the hand-added "Remark" fields that were created on M1-HR Minor Inspection templates
-- through the Dashboard template editor on 2026-09-19 (13 rows, ids 20644-20656, all by user 1).
--
-- Why they must go rather than stay harmlessly: a Minor Inspection template renders and validates
-- ONLY fields that carry a provenance row - app/services/checksheet_template_service.py's
-- get_template_detail() keeps a field just when it is a minor_inspection_checkpoint or a
-- minor_inspection_instance_field, and minor_inspection_service.applicable_field_ids() (used for
-- required-value validation and ensure_values_within_scope) is built from the same two tables.
-- These rows are in neither, so they never reach a technician, can never be filled, and a value
-- sent for one is refused. They are dead weight that makes the template look richer than it is.
--
-- Deliberately NOT done here: "Remark" is not added to the Minor source model. If the shed wants a
-- per-performa remark, it belongs in the section's source JSON (an instance_fields[] entry or a
-- printed checkpoint) and comes back through a normal seed migration with provenance.
--
-- Migration 032 (the M1-HR seed) is NOT edited - it stays the historical record of what was seeded.
--
-- Safety: only rows that satisfy EVERY one of these are deleted, and the script aborts otherwise:
--   * the template is a Minor Inspection template (minor_inspection_equipment_id IS NOT NULL)
--   * the field has NO minor_inspection_checkpoint row
--   * the field has NO minor_inspection_instance_field row
--   * field_key = 'Remark'
--   * no checksheet_value references it
--   * it is not a parent of any other field
-- The 13 audited ids must all be present; extra rows matching the same predicate (if the editor
-- added more after the audit) are reported and removed too, and anything else aborts the run.
--
--   psql "$PGURL" -X -v ON_ERROR_STOP=1 -f migrations/040_remove_orphan_minor_remark_fields.sql

BEGIN;

CREATE TEMP TABLE _orphan ON COMMIT DROP AS
SELECT f.id, f.template_id, t.template_code, f.field_key, f.field_label
  FROM template_fields f
  JOIN checksheet_templates t ON t.id = f.template_id
 WHERE t.minor_inspection_equipment_id IS NOT NULL
   AND f.field_key = 'Remark'
   AND NOT EXISTS (SELECT 1 FROM minor_inspection_checkpoint c WHERE c.template_field_id = f.id)
   AND NOT EXISTS (SELECT 1 FROM minor_inspection_instance_field i WHERE i.template_field_id = f.id);

CREATE TEMP TABLE _baseline ON COMMIT DROP AS SELECT
    (SELECT count(*) FROM template_fields)                      AS template_fields,
    (SELECT count(*) FROM checksheet_templates)                 AS templates,
    (SELECT count(*) FROM minor_inspection_equipment)           AS mi_equipment,
    (SELECT count(*) FROM minor_inspection_checkpoint)          AS mi_checkpoint,
    (SELECT count(*) FROM minor_inspection_checkpoint_schedule) AS mi_schedule,
    (SELECT count(*) FROM minor_inspection_instance_field)      AS mi_instance_field,
    (SELECT count(*) FROM checksheet_template_applicability)    AS applicability,
    (SELECT count(*) FROM checksheet_value)                     AS checksheet_values;

DO $$
DECLARE n int; extra text; missing text; r record;
BEGIN
  SELECT count(*) INTO n FROM _orphan;
  IF n = 0 THEN
    RAISE EXCEPTION '040 already applied (no orphan Minor "Remark" field remains)';
  END IF;
  RAISE NOTICE 'orphan Minor "Remark" fields to remove: %', n;
  FOR r IN SELECT id, template_code, field_label FROM _orphan ORDER BY id LOOP
    RAISE NOTICE '  field % on % (%)', r.id, r.template_code, r.field_label;
  END LOOP;

  -- The audited set must still be there; anything extra is reported, never silently assumed.
  SELECT string_agg(x::text, ', ' ORDER BY x) INTO missing
    FROM unnest(ARRAY[20644,20645,20646,20647,20648,20649,20650,20651,20652,20653,20654,20655,20656]) x
   WHERE x NOT IN (SELECT id FROM _orphan);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'audited orphan field(s) % are no longer present - re-audit before applying', missing;
  END IF;
  SELECT string_agg(id::text, ', ' ORDER BY id) INTO extra FROM _orphan
   WHERE id NOT IN (20644,20645,20646,20647,20648,20649,20650,20651,20652,20653,20654,20655,20656);
  IF extra IS NOT NULL THEN
    RAISE NOTICE 'ALSO removing orphan "Remark" field(s) created after the audit: %', extra;
  END IF;

  -- No data may be lost: a filled-in field is never deleted.
  SELECT count(*) INTO n FROM checksheet_value v WHERE v.field_id IN (SELECT id FROM _orphan);
  IF n <> 0 THEN RAISE EXCEPTION '% checksheet value(s) reference these fields - aborting', n; END IF;

  -- None of them may own other fields.
  SELECT count(*) INTO n FROM template_fields f WHERE f.parent_field_id IN (SELECT id FROM _orphan);
  IF n <> 0 THEN RAISE EXCEPTION '% field(s) are children of an orphan row - aborting', n; END IF;

  -- Every target must sit on a Minor Inspection template and carry no provenance (belt and braces:
  -- the same conditions the temp table was built from, re-checked against the live tables).
  SELECT count(*) INTO n FROM _orphan o
   WHERE EXISTS (SELECT 1 FROM minor_inspection_checkpoint c WHERE c.template_field_id = o.id)
      OR EXISTS (SELECT 1 FROM minor_inspection_instance_field i WHERE i.template_field_id = o.id);
  IF n <> 0 THEN RAISE EXCEPTION '% target(s) DO have Minor provenance - aborting', n; END IF;
END $$;

DELETE FROM template_fields WHERE id IN (SELECT id FROM _orphan);

DO $$
DECLARE base record; n int;
BEGIN
  SELECT * INTO base FROM _baseline;

  SELECT count(*) INTO n FROM template_fields f
    JOIN checksheet_templates t ON t.id = f.template_id
   WHERE t.minor_inspection_equipment_id IS NOT NULL
     AND NOT EXISTS (SELECT 1 FROM minor_inspection_checkpoint c WHERE c.template_field_id = f.id)
     AND NOT EXISTS (SELECT 1 FROM minor_inspection_instance_field i WHERE i.template_field_id = f.id);
  IF n <> 0 THEN
    RAISE EXCEPTION '% field(s) on Minor templates still have no provenance', n;
  END IF;

  IF (SELECT count(*) FROM template_fields) <> base.template_fields - (SELECT count(*) FROM _orphan) THEN
    RAISE EXCEPTION 'template_fields changed by more than the orphan rows';
  END IF;
  IF (SELECT count(*) FROM checksheet_templates) <> base.templates THEN RAISE EXCEPTION 'templates changed'; END IF;
  IF (SELECT count(*) FROM minor_inspection_equipment) <> base.mi_equipment THEN RAISE EXCEPTION 'minor equipment changed'; END IF;
  IF (SELECT count(*) FROM minor_inspection_checkpoint) <> base.mi_checkpoint THEN RAISE EXCEPTION 'checkpoints changed'; END IF;
  IF (SELECT count(*) FROM minor_inspection_checkpoint_schedule) <> base.mi_schedule THEN RAISE EXCEPTION 'schedules changed'; END IF;
  IF (SELECT count(*) FROM minor_inspection_instance_field) <> base.mi_instance_field THEN RAISE EXCEPTION 'instance fields changed'; END IF;
  IF (SELECT count(*) FROM checksheet_template_applicability) <> base.applicability THEN RAISE EXCEPTION 'applicability changed'; END IF;
  IF (SELECT count(*) FROM checksheet_value) <> base.checksheet_values THEN RAISE EXCEPTION 'checksheet values changed'; END IF;

  RAISE NOTICE 'removed % orphan field(s); every remaining Minor field has provenance',
    (SELECT count(*) FROM _orphan);
END $$;

COMMIT;
