-- 039_minor_inspection_stage_note_m4hr.sql
--
-- Refreshes ONE descriptive field: minor_inspection_stage_configuration.note for 3_PHASE, so it
-- names M4-HR alongside the sections already listed.
--
-- Why it goes stale: every section seed (029, 032-035 and now 038) inserts this row with
-- ON CONFLICT (technology) DO NOTHING, so the note keeps whatever the FIRST seed wrote and no
-- later seed updates it. 037 refreshed it for M1-HR/M35-*; migration 038 then added M4-HR's 17
-- equipment slots without touching the note, leaving it stale again.
--
-- What this migration does NOT do:
--   * all_required_sections_configured stays FALSE. The Minor Inspection section set is still
--     incomplete, so Test After stays locked exactly as it is today - this aborts if the flag is
--     anything other than FALSE, before and after, and the new text makes no completeness claim.
--   * No schedule logic, no equipment, template, field, checkpoint, schedule or applicability row
--     is written. Nothing of M4-HR's seeded content is touched. Migrations 036 (unapplied) and
--     038 (applied) are not involved.
--
-- Note-only: the note is descriptive metadata. The gate that locks Test After is the FLAG, read by
-- app/services/minor_inspection_service.inspection_stage_configuration_complete(), which never
-- looks at this text.
--
-- Aborts (nothing written) if the note is not the expected text left by 037, if the configured
-- section set is not exactly the six sections named below, or if the flag is TRUE.

BEGIN;

CREATE TEMP TABLE _note_baseline ON COMMIT DROP AS SELECT
    (SELECT count(*) FROM minor_inspection_stage_configuration) AS config_rows,
    (SELECT count(*) FROM minor_inspection_equipment) AS equipment,
    (SELECT count(*) FROM minor_inspection_checkpoint) AS checkpoints,
    (SELECT count(*) FROM minor_inspection_checkpoint_schedule) AS schedules,
    (SELECT count(*) FROM checksheet_templates) AS templates,
    (SELECT count(*) FROM template_fields) AS fields,
    (SELECT count(*) FROM checksheet_template_applicability) AS applicability;

DO $$
DECLARE v_note text; v_flag boolean; v_sections text;
BEGIN
  SELECT note, all_required_sections_configured INTO v_note, v_flag
    FROM minor_inspection_stage_configuration WHERE technology = '3_PHASE';
  IF v_note IS NULL THEN
    RAISE EXCEPTION 'no 3_PHASE minor_inspection_stage_configuration row - nothing to refresh';
  END IF;
  IF v_flag THEN
    RAISE EXCEPTION '3_PHASE is declared fully configured - refusing to rewrite the note under that assumption';
  END IF;
  IF v_note LIKE '%M4-HR%' THEN
    RAISE EXCEPTION '039 already applied (the note already names M4-HR)';
  END IF;
  IF v_note <> 'Configured: M1-HR, M2-HR, M35-Aux, M35-CP, M35-TM. Additional sections pending - '
              'not every required section of 3_PHASE Minor Inspection is configured yet.' THEN
    RAISE EXCEPTION 'note is not the audited text left by 037 (found: %) - refusing to overwrite', v_note;
  END IF;

  SELECT string_agg(DISTINCT s.name, ', ' ORDER BY s.name) INTO v_sections
    FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id
   WHERE e.technology = '3_PHASE' AND e.is_active;
  IF v_sections <> 'M1-HR, M2-HR, M35-Aux, M35-CP, M35-TM, M4-HR' THEN
    RAISE EXCEPTION 'configured 3_PHASE sections are "%" - the new wording would itself be stale', v_sections;
  END IF;
END $$;

UPDATE minor_inspection_stage_configuration
   SET note = 'Configured: M1-HR, M2-HR, M35-Aux, M35-CP, M35-TM, M4-HR. Additional sections '
              'pending - not every required section of 3_PHASE Minor Inspection is configured yet.',
       updated_at = now()
 WHERE technology = '3_PHASE';

DO $$
DECLARE v_flag boolean; v_note text; b record;
BEGIN
  SELECT all_required_sections_configured, note INTO v_flag, v_note
    FROM minor_inspection_stage_configuration WHERE technology = '3_PHASE';
  IF v_flag IS NOT FALSE THEN
    RAISE EXCEPTION 'all_required_sections_configured must stay FALSE, found %', v_flag;
  END IF;
  IF v_note NOT LIKE 'Configured: M1-HR, M2-HR, M35-Aux, M35-CP, M35-TM, M4-HR.%' THEN
    RAISE EXCEPTION 'note was not refreshed as audited';
  END IF;
  IF v_note LIKE '%fully configured%' OR v_note LIKE '%complete%' THEN
    RAISE EXCEPTION 'note must not claim the Minor workflow is complete';
  END IF;

  SELECT * INTO b FROM _note_baseline;
  IF (SELECT count(*) FROM minor_inspection_stage_configuration) <> b.config_rows
     OR (SELECT count(*) FROM minor_inspection_equipment) <> b.equipment
     OR (SELECT count(*) FROM minor_inspection_checkpoint) <> b.checkpoints
     OR (SELECT count(*) FROM minor_inspection_checkpoint_schedule) <> b.schedules
     OR (SELECT count(*) FROM checksheet_templates) <> b.templates
     OR (SELECT count(*) FROM template_fields) <> b.fields
     OR (SELECT count(*) FROM checksheet_template_applicability) <> b.applicability THEN
    RAISE EXCEPTION 'row counts changed - this migration must touch nothing but one note';
  END IF;

  RAISE NOTICE 'note refreshed; all_required_sections_configured stays FALSE (Test After stays locked)';
END $$;

COMMIT;
