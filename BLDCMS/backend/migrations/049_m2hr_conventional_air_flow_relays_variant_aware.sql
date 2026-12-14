-- 049_m2hr_conventional_air_flow_relays_variant_aware.sql
--
-- Removes two EMPTY requirements left by migration 045 (M2-HR CONVENTIONAL, applied 2026-09-21).
--
-- M2-HR CONVENTIONAL slot I - Air Flow Relays has exactly one checkpoint, printed IC, whose runtime
-- variants are IA0 / IC / IC0. Migration 045 was generated before variant-aware applicability existed and
-- gave every slot all five variants, so a WAP-4 visit on IA or IB received an "Air Flow Relays" requirement
-- with nothing on it to fill - uncompletable work that still counted towards readiness.
--
-- This migration deactivates exactly those two SCHEDULE_INSPECTION applicability rows (IA, IB) of template
-- MINSP-M2HR-CONV-I. Nothing is deleted. The equipment, template, checkpoint, its schedule rows, its printed
-- activity and Standard, every other M2-HR slot, M2-HR 3_PHASE and Major M2-HR are untouched. Migration 045
-- is not modified: the source (scripts/data/minor_inspection/m2hr_conventional_v1.json) now declares
-- applicability_mode 'variant_aware', so generating from it yields this corrected state directly.
--
--   before: I applies to IA, IA0, IB, IC, IC0      after: I applies to IA0, IC, IC0
--   CONVENTIONAL requirements per variant: IA 37 -> 36, IB 31 -> 30; IA0 / IC / IC0 unchanged at 37.
--
-- Aborts (nothing written) unless the slot is in exactly the state 045 left it; a second run refuses.

BEGIN;

CREATE TEMP TABLE _m049_baseline ON COMMIT DROP AS SELECT
    (SELECT count(*) FROM checksheet_template_applicability) AS applicability,
    (SELECT count(*) FROM checksheet_template_applicability WHERE is_active) AS active_applicability,
    (SELECT count(*) FROM checksheet_templates) AS templates,
    (SELECT count(*) FROM template_fields) AS fields,
    (SELECT count(*) FROM minor_inspection_equipment) AS minor_equipment,
    (SELECT count(*) FROM minor_inspection_checkpoint) AS checkpoints,
    (SELECT count(*) FROM minor_inspection_checkpoint_schedule) AS schedule_rows,
    (SELECT count(*) FROM minor_inspection_stage_configuration) AS stage_rows,
    (SELECT md5(string_agg(a.id || ':' || a.is_active || ':' || a.is_required || ':' || a.schedule_variant, ',' ORDER BY a.id))
       FROM checksheet_template_applicability a
      WHERE NOT EXISTS (SELECT 1 FROM checksheet_templates t WHERE t.id = a.template_id
                          AND t.template_code = 'MINSP-M2HR-CONV-I' AND t.version = 1)) AS other_applicability_digest,
    (SELECT md5(string_agg(id || ':' || field_type || ':' || coalesce(options, '') || ':' || field_label
                           || ':' || coalesce(standard_value, ''), ',' ORDER BY id))
       FROM template_fields) AS fields_digest;

DO $$
DECLARE v_n int; v_eq int; v_tpl int;
BEGIN
  -- Exact section, technology, slot and template.
  SELECT count(*) INTO v_n FROM sections WHERE code = 'M2-HR' AND name = 'M2-HR';
  IF v_n <> 1 THEN RAISE EXCEPTION 'expected exactly one section M2-HR, found %', v_n; END IF;
  SELECT count(*), min(e.id) INTO v_n, v_eq FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id
   WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL' AND e.source_code = 'I'
     AND e.name = 'Air Flow Relays' AND e.source_code_is_printed AND e.is_active;
  IF v_n <> 1 THEN RAISE EXCEPTION 'expected exactly one active M2-HR/CONVENTIONAL slot I - Air Flow Relays, found %', v_n; END IF;
  SELECT count(*), min(t.id) INTO v_n, v_tpl FROM checksheet_templates t
   WHERE t.template_code = 'MINSP-M2HR-CONV-I' AND t.version = 1 AND t.is_active
     AND t.technology = 'CONVENTIONAL' AND t.minor_inspection_equipment_id = v_eq;
  IF v_n <> 1 THEN RAISE EXCEPTION 'expected exactly one active template MINSP-M2HR-CONV-I v1 on slot I, found %', v_n; END IF;
  SELECT count(*) INTO v_n FROM checksheet_templates WHERE minor_inspection_equipment_id = v_eq AND is_active;
  IF v_n <> 1 THEN RAISE EXCEPTION 'slot I carries % active templates, expected 1', v_n; END IF;

  -- One actionable checkpoint, printed IC, with runtime variants IA0 / IC / IC0 and no group row.
  SELECT count(*) INTO v_n FROM template_fields WHERE template_id = v_tpl;
  IF v_n <> 1 THEN RAISE EXCEPTION 'template MINSP-M2HR-CONV-I has % fields, expected 1', v_n; END IF;
  SELECT count(*) INTO v_n FROM minor_inspection_checkpoint c JOIN template_fields f ON f.id = c.template_field_id
   WHERE c.template_id = v_tpl AND f.field_type <> 'group' AND c.source_schedule_label = 'IC' AND c.source_serial_no = '1'
     AND f.field_label = 'check & ensure intactnes of all relays' AND f.standard_value = 'Ensured';
  IF v_n <> 1 THEN RAISE EXCEPTION 'slot I does not carry its one printed IC checkpoint (found %)', v_n; END IF;
  SELECT count(*) INTO v_n FROM minor_inspection_checkpoint_schedule cs JOIN minor_inspection_checkpoint c ON c.id = cs.checkpoint_id
   WHERE c.template_id = v_tpl;
  IF v_n <> 3 THEN RAISE EXCEPTION 'slot I checkpoint has % schedule rows, expected 3 (IA0, IC, IC0)', v_n; END IF;
  SELECT count(*) INTO v_n FROM minor_inspection_checkpoint_schedule cs JOIN minor_inspection_checkpoint c ON c.id = cs.checkpoint_id
   WHERE c.template_id = v_tpl AND cs.schedule_variant IN ('IA0', 'IC', 'IC0');
  IF v_n <> 3 THEN RAISE EXCEPTION 'slot I checkpoint is not scheduled IA0 / IC / IC0'; END IF;

  -- Applicability exactly as 045 left it: five active required rows, one per variant.
  SELECT count(*) INTO v_n FROM checksheet_template_applicability
   WHERE template_id = v_tpl AND schedule_family = 'MINOR' AND workflow_stage_type = 'SCHEDULE_INSPECTION';
  IF v_n <> 5 THEN RAISE EXCEPTION 'template MINSP-M2HR-CONV-I has % applicability rows, expected 5', v_n; END IF;
  SELECT count(*) INTO v_n FROM checksheet_template_applicability
   WHERE template_id = v_tpl AND schedule_variant IN ('IA', 'IB') AND is_active;
  IF v_n <> 2 THEN
    RAISE EXCEPTION '049 already applied or state changed: % of the IA / IB applicability rows of slot I are active, expected 2', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM checksheet_template_applicability
   WHERE template_id = v_tpl AND schedule_variant IN ('IA0', 'IC', 'IC0') AND is_active AND is_required;
  IF v_n <> 3 THEN RAISE EXCEPTION 'slot I IA0 / IC / IC0 applicability is not all active and required (found %)', v_n; END IF;

  -- No operational data depends on it - and none exists at all.
  SELECT count(*) INTO v_n FROM shed_visits;
  IF v_n <> 0 THEN RAISE EXCEPTION 'shed visits exist (%) - this reconciliation assumes none', v_n; END IF;
  SELECT count(*) INTO v_n FROM checksheet_header;
  IF v_n <> 0 THEN RAISE EXCEPTION 'checksheets exist (%) - this reconciliation assumes none', v_n; END IF;
END $$;

UPDATE checksheet_template_applicability a SET is_active = FALSE
  FROM checksheet_templates t
 WHERE t.id = a.template_id AND t.template_code = 'MINSP-M2HR-CONV-I' AND t.version = 1
   AND a.schedule_family = 'MINOR' AND a.workflow_stage_type = 'SCHEDULE_INSPECTION'
   AND a.schedule_variant IN ('IA', 'IB') AND a.is_active;

DO $$
DECLARE v_n int; b record;
BEGIN
  SELECT * INTO b FROM _m049_baseline;
  SELECT count(*) INTO v_n FROM checksheet_template_applicability a JOIN checksheet_templates t ON t.id = a.template_id
   WHERE t.template_code = 'MINSP-M2HR-CONV-I' AND t.version = 1 AND a.is_active;
  IF v_n <> 3 THEN RAISE EXCEPTION 'slot I should apply to exactly IA0 / IC / IC0, found % active rows', v_n; END IF;
  SELECT count(*) INTO v_n FROM checksheet_template_applicability a JOIN checksheet_templates t ON t.id = a.template_id
   WHERE t.template_code = 'MINSP-M2HR-CONV-I' AND t.version = 1 AND a.is_active AND a.schedule_variant IN ('IA', 'IB');
  IF v_n <> 0 THEN RAISE EXCEPTION 'slot I still applies to IA or IB'; END IF;

  -- Exactly two rows changed, nothing else anywhere.
  IF (SELECT count(*) FROM checksheet_template_applicability) <> b.applicability THEN RAISE EXCEPTION 'applicability row count changed'; END IF;
  IF (SELECT count(*) FROM checksheet_template_applicability WHERE is_active) <> b.active_applicability - 2 THEN
    RAISE EXCEPTION 'active applicability did not fall by exactly two'; END IF;
  IF (SELECT md5(string_agg(a.id || ':' || a.is_active || ':' || a.is_required || ':' || a.schedule_variant, ',' ORDER BY a.id))
        FROM checksheet_template_applicability a
       WHERE NOT EXISTS (SELECT 1 FROM checksheet_templates t WHERE t.id = a.template_id
                           AND t.template_code = 'MINSP-M2HR-CONV-I' AND t.version = 1))
     IS DISTINCT FROM b.other_applicability_digest THEN RAISE EXCEPTION 'another applicability row changed'; END IF;
  IF (SELECT md5(string_agg(id || ':' || field_type || ':' || coalesce(options, '') || ':' || field_label
                            || ':' || coalesce(standard_value, ''), ',' ORDER BY id)) FROM template_fields)
     IS DISTINCT FROM b.fields_digest THEN RAISE EXCEPTION 'a template field changed'; END IF;
  IF (SELECT count(*) FROM checksheet_templates) <> b.templates THEN RAISE EXCEPTION 'templates changed'; END IF;
  IF (SELECT count(*) FROM minor_inspection_equipment) <> b.minor_equipment THEN RAISE EXCEPTION 'minor equipment changed'; END IF;
  IF (SELECT count(*) FROM minor_inspection_checkpoint) <> b.checkpoints THEN RAISE EXCEPTION 'checkpoints changed'; END IF;
  IF (SELECT count(*) FROM minor_inspection_checkpoint_schedule) <> b.schedule_rows THEN RAISE EXCEPTION 'schedule rows changed'; END IF;
  IF (SELECT count(*) FROM minor_inspection_stage_configuration) <> b.stage_rows THEN RAISE EXCEPTION 'stage configuration changed'; END IF;

  -- The defect class is gone: no active Minor requirement anywhere without an applicable result.
  SELECT count(*) INTO v_n FROM checksheet_template_applicability a JOIN checksheet_templates t ON t.id = a.template_id
   WHERE a.is_active AND t.is_active AND t.minor_inspection_equipment_id IS NOT NULL
     AND a.workflow_stage_type = 'SCHEDULE_INSPECTION'
     AND NOT EXISTS (SELECT 1 FROM minor_inspection_checkpoint c JOIN template_fields f ON f.id = c.template_field_id
                      JOIN minor_inspection_checkpoint_schedule cs ON cs.checkpoint_id = c.id
                     WHERE c.template_id = t.id AND f.field_type <> 'group' AND cs.schedule_variant = a.schedule_variant);
  IF v_n <> 0 THEN RAISE EXCEPTION '% empty Minor requirements remain', v_n; END IF;
END $$;

COMMIT;
