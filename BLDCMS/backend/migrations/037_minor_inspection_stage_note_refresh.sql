-- 037_minor_inspection_stage_note_refresh.sql
--
-- Refreshes ONE descriptive field: minor_inspection_stage_configuration.note for 3_PHASE.
--
-- The row was written by 029 (the first Minor Inspection seed) and says "Only M2-HR is
-- configured". Since then 032 (M1-HR), 033 (M35-Aux), 034 (M35-CP) and 035 (M35-TM) have each
-- seeded their own section; every one of those migrations inserts the configuration row with
-- ON CONFLICT (technology) DO NOTHING, so the note has never been updated and is now stale.
--
-- What this migration does NOT do:
--   * all_required_sections_configured stays FALSE. The Minor Inspection section set is still
--     incomplete, so Test After stays locked exactly as it is today - this migration aborts if
--     the flag is anything other than FALSE, before and after.
--   * No equipment, template, field, checkpoint, schedule, applicability or checksheet row is
--     read for anything but verification, and none is written.
--
-- Aborts (nothing written) if the note is not the expected stale text (someone else already
-- changed it), if the configured section set is not exactly the five sections named below (a
-- newer seed landed first and the new wording would itself be stale), or if the flag is TRUE.

BEGIN;

CREATE TEMP TABLE _note_baseline ON COMMIT DROP AS SELECT
    (SELECT count(*) FROM minor_inspection_stage_configuration) AS config_rows,
    (SELECT count(*) FROM minor_inspection_equipment) AS equipment,
    (SELECT count(*) FROM checksheet_templates) AS templates,
    (SELECT count(*) FROM template_fields) AS fields,
    (SELECT count(*) FROM checksheet_template_applicability) AS applicability,
    (SELECT count(*) FROM checksheet_header) AS headers;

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
  IF v_note = 'Configured: M1-HR, M2-HR, M35-Aux, M35-CP, M35-TM. Additional sections pending - '
              'not every required section of 3_PHASE Minor Inspection is configured yet.' THEN
    RAISE EXCEPTION '037 already applied';
  END IF;
  IF v_note <> 'Only M2-HR is configured; the full required section set for 3_PHASE Minor Inspection is not yet defined.' THEN
    RAISE EXCEPTION 'note is not the audited stale text (found: %) - refusing to overwrite', v_note;
  END IF;

  SELECT string_agg(DISTINCT s.name, ', ' ORDER BY s.name) INTO v_sections
    FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id
    WHERE e.technology = '3_PHASE' AND e.is_active;
  IF v_sections <> 'M1-HR, M2-HR, M35-Aux, M35-CP, M35-TM' THEN
    RAISE EXCEPTION 'configured 3_PHASE sections are "%" - the new wording would itself be stale', v_sections;
  END IF;
END $$;

UPDATE minor_inspection_stage_configuration
   SET note = 'Configured: M1-HR, M2-HR, M35-Aux, M35-CP, M35-TM. Additional sections pending - '
              'not every required section of 3_PHASE Minor Inspection is configured yet.',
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
  IF v_note NOT LIKE 'Configured: M1-HR, M2-HR, M35-Aux, M35-CP, M35-TM.%' THEN
    RAISE EXCEPTION 'note was not refreshed as audited';
  END IF;
  IF v_note LIKE '%fully configured%' OR v_note LIKE '%complete%' THEN
    RAISE EXCEPTION 'note must not claim the Minor workflow is complete';
  END IF;

  SELECT * INTO b FROM _note_baseline;
  IF (SELECT count(*) FROM minor_inspection_stage_configuration) <> b.config_rows
     OR (SELECT count(*) FROM minor_inspection_equipment) <> b.equipment
     OR (SELECT count(*) FROM checksheet_templates) <> b.templates
     OR (SELECT count(*) FROM template_fields) <> b.fields
     OR (SELECT count(*) FROM checksheet_template_applicability) <> b.applicability
     OR (SELECT count(*) FROM checksheet_header) <> b.headers THEN
    RAISE EXCEPTION 'row counts changed - this migration must touch nothing but one note';
  END IF;
END $$;

COMMIT;
