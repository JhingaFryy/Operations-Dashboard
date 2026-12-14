-- 027_seed_3phase_tbta_applicability_ia0_ic0.sql
--
-- Data: map the EXISTING shared 3-Phase TB/TA performa (template_code 3PH-TBTA) to IA0 and IC0.
--
--   3_PHASE / MINOR / IA0 / TEST_BEFORE  -> 3PH-TBTA
--   3_PHASE / MINOR / IA0 / TEST_AFTER   -> 3PH-TBTA
--   3_PHASE / MINOR / IC0 / TEST_BEFORE  -> 3PH-TBTA
--   3_PHASE / MINOR / IC0 / TEST_AFTER   -> 3PH-TBTA
--   is_required = true, is_active = true
--
-- Technology, section (SHIFT) and equipment (NULL) are properties of the template row itself -
-- this table has no such columns - and are asserted below rather than assumed.
--
-- Deliberately NOT done: no template clone, no template_fields change, no SCHEDULE_INSPECTION
-- rows, nothing for CONVENTIONAL, no change to the six existing IA/IB/IC rows.
--
-- Idempotent: ON CONFLICT on uq_applicability_identity; a re-run inserts nothing. Requires 026.

BEGIN;

DO $$
DECLARE
  v_tpl  checksheet_templates%ROWTYPE;
  v_sec  text;
  v_n    int;
BEGIN
  SELECT * INTO v_tpl FROM checksheet_templates WHERE template_code = '3PH-TBTA';
  GET DIAGNOSTICS v_n = ROW_COUNT;
  IF v_n <> 1 THEN RAISE EXCEPTION 'expected exactly one 3PH-TBTA template, found %', v_n; END IF;

  SELECT name INTO v_sec FROM sections WHERE id = v_tpl.section_id;
  IF v_tpl.technology IS DISTINCT FROM '3_PHASE' OR v_sec IS DISTINCT FROM 'SHIFT'
     OR v_tpl.equipment_id IS NOT NULL OR v_tpl.is_active IS NOT TRUE THEN
    RAISE EXCEPTION '3PH-TBTA (id %) is not 3_PHASE/SHIFT/equipment NULL/active: tech=% section=% equipment=% active=%',
      v_tpl.id, v_tpl.technology, v_sec, v_tpl.equipment_id, v_tpl.is_active;
  END IF;

  -- The six existing rows must be exactly as verified before this migration was written.
  SELECT count(*) INTO v_n FROM checksheet_template_applicability
   WHERE template_id = v_tpl.id AND schedule_family = 'MINOR'
     AND schedule_variant IN ('IA','IB','IC') AND workflow_stage_type IN ('TEST_BEFORE','TEST_AFTER')
     AND is_required AND is_active;
  IF v_n <> 6 THEN RAISE EXCEPTION 'expected 6 existing IA/IB/IC TB/TA rows for 3PH-TBTA, found %', v_n; END IF;
END $$;

INSERT INTO checksheet_template_applicability
    (template_id, schedule_family, schedule_variant, workflow_stage_type, is_required, is_active)
SELECT t.id, 'MINOR', v.variant, s.stage, true, true
  FROM checksheet_templates t
 CROSS JOIN (VALUES ('IA0'), ('IC0')) AS v(variant)
 CROSS JOIN (VALUES ('TEST_BEFORE'), ('TEST_AFTER')) AS s(stage)
 WHERE t.template_code = '3PH-TBTA'
ON CONFLICT ON CONSTRAINT uq_applicability_identity DO NOTHING;

DO $$
DECLARE v_n int;
BEGIN
  SELECT count(*) INTO v_n FROM checksheet_template_applicability a
    JOIN checksheet_templates t ON t.id = a.template_id
   WHERE t.template_code = '3PH-TBTA' AND a.schedule_variant IN ('IA0','IC0')
     AND a.workflow_stage_type IN ('TEST_BEFORE','TEST_AFTER') AND a.is_required AND a.is_active;
  IF v_n <> 4 THEN RAISE EXCEPTION 'expected 4 IA0/IC0 TB/TA rows after insert, found %', v_n; END IF;

  SELECT count(*) INTO v_n FROM checksheet_template_applicability
   WHERE schedule_variant IN ('IA0','IC0') AND workflow_stage_type = 'SCHEDULE_INSPECTION';
  IF v_n <> 0 THEN RAISE EXCEPTION 'unexpected IA0/IC0 SCHEDULE_INSPECTION rows: %', v_n; END IF;
END $$;

COMMIT;
