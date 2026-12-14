-- 073_activate_m6hr_3phase_minor_inspection_applicability.sql
--
-- ACTIVATION. Until this migration runs, every template seeded by 071 and given its controls by 072
-- is unreachable: resolve_applicable_templates finds a template only through
-- checksheet_template_applicability, so no work list, Android flow or Operations Dashboard work
-- package can surface them. This is the only step that makes M6-HR 3_PHASE Minor Inspection live.
--
-- WHAT IT WRITES
--   95 rows: 19 3_PHASE templates x 5 MINOR variants, SCHEDULE_INSPECTION, required and active.
--   Every block prints at least one IA/IB/IC row, so each template carries at least one applicable
--   result on every variant and no variant receives an empty requirement. Proven below.
--
-- WHAT IT DOES NOT DO
--   * It does not touch M6-HR CONVENTIONAL (migration 052), whose applicability rows are asserted
--     unchanged before COMMIT.
--   * It does not flip minor_inspection_stage_configuration. M6-HR is the last unconfigured
--     REQUIRED 3_PHASE section (app/domain/minor_inspection_sections.REQUIRED_MINOR_SECTIONS), so
--     completing the stage is a separate, deliberate step - migration 074.
--
-- CONSEQUENCES
--   * a NEW 3_PHASE MINOR visit gains 19 M6-HR Inspection slots (HB Cubicle ... Cab Floor). They are
--     never merged into one checksheet.
--   * EXISTING visits are untouched. A visit's frozen work package is its authoritative scope
--     (app/services/frozen_work_package.py) and is never re-resolved, so no open visit gains an
--     M6-HR requirement or work item. This migration writes nothing to shed_visits,
--     shed_visit_checksheet_packages or shed_visit_checksheet_requirements, and proves it below.

BEGIN;

DO $$
DECLARE
    v_codes CONSTANT text[] := ARRAY[
        'MINSP-M6HR-3PH-A', 'MINSP-M6HR-3PH-B', 'MINSP-M6HR-3PH-C',
        'MINSP-M6HR-3PH-D', 'MINSP-M6HR-3PH-E', 'MINSP-M6HR-3PH-F',
        'MINSP-M6HR-3PH-G', 'MINSP-M6HR-3PH-H', 'MINSP-M6HR-3PH-I',
        'MINSP-M6HR-3PH-J', 'MINSP-M6HR-3PH-K', 'MINSP-M6HR-3PH-L',
        'MINSP-M6HR-3PH-M', 'MINSP-M6HR-3PH-N', 'MINSP-M6HR-3PH-O',
        'MINSP-M6HR-3PH-P', 'MINSP-M6HR-3PH-Q', 'MINSP-M6HR-3PH-R',
        'MINSP-M6HR-3PH-S'];
    v_n            int;
    v_conv_before  int;
    v_pkg_before   int;
    v_req_before   int;
BEGIN
    SELECT count(*) INTO v_n FROM checksheet_templates WHERE template_code = ANY(v_codes);
    IF v_n <> 19 THEN
        RAISE EXCEPTION 'expected the 19 M6-HR 3_PHASE templates from migration 071, found %', v_n;
    END IF;

    -- 072 must have run first: an activated template whose controls are still the seed's plain text
    -- would put 95 requirements in front of technicians with no dropdown.
    SELECT count(*) INTO v_n FROM template_fields f
      JOIN checksheet_templates t ON t.id = f.template_id
     WHERE t.template_code = ANY(v_codes) AND f.field_type <> 'select';
    IF v_n <> 0 THEN
        RAISE EXCEPTION '% M6-HR 3_PHASE field(s) are not select controls - apply migration 072 first', v_n;
    END IF;

    IF EXISTS (SELECT 1 FROM checksheet_template_applicability a
                 JOIN checksheet_templates t ON t.id = a.template_id
                WHERE t.template_code = ANY(v_codes)) THEN
        RAISE EXCEPTION 'M6-HR 3_PHASE applicability already exists - refusing to activate twice';
    END IF;

    SELECT count(*) INTO v_conv_before FROM checksheet_template_applicability a
      JOIN checksheet_templates t ON t.id = a.template_id
      JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
      JOIN sections s ON s.id = e.section_id AND s.code = 'M6-HR'
     WHERE e.technology = 'CONVENTIONAL';
    SELECT count(*) INTO v_pkg_before FROM shed_visit_checksheet_packages;
    SELECT count(*) INTO v_req_before FROM shed_visit_checksheet_requirements;

    INSERT INTO checksheet_template_applicability
        (template_id, schedule_family, schedule_variant, workflow_stage_type, is_required, is_active)
    SELECT t.id, 'MINOR', v.variant, 'SCHEDULE_INSPECTION', TRUE, TRUE
      FROM checksheet_templates t
      CROSS JOIN (VALUES ('IA'), ('IA0'), ('IB'), ('IC'), ('IC0')) AS v(variant)
     WHERE t.template_code = ANY(v_codes);

    SELECT count(*) INTO v_n FROM checksheet_template_applicability a
      JOIN checksheet_templates t ON t.id = a.template_id WHERE t.template_code = ANY(v_codes);
    IF v_n <> 95 THEN
        RAISE EXCEPTION 'expected 95 applicability rows (19 templates x 5 variants), got %', v_n;
    END IF;

    -- No variant may receive a requirement with nothing to fill in on it.
    SELECT count(*) INTO v_n FROM checksheet_template_applicability a
      JOIN checksheet_templates t ON t.id = a.template_id
     WHERE t.template_code = ANY(v_codes)
       AND NOT EXISTS (SELECT 1 FROM minor_inspection_checkpoint c
                         JOIN template_fields f ON f.id = c.template_field_id
                         JOIN minor_inspection_checkpoint_schedule cs ON cs.checkpoint_id = c.id
                        WHERE c.template_id = t.id AND f.field_type <> 'group'
                          AND cs.schedule_variant = a.schedule_variant);
    IF v_n <> 0 THEN
        RAISE EXCEPTION '% M6-HR 3_PHASE applicability row(s) have no applicable result', v_n;
    END IF;

    SELECT count(*) INTO v_n FROM checksheet_template_applicability a
      JOIN checksheet_templates t ON t.id = a.template_id
      JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
      JOIN sections s ON s.id = e.section_id AND s.code = 'M6-HR'
     WHERE e.technology = 'CONVENTIONAL';
    IF v_n <> v_conv_before THEN
        RAISE EXCEPTION 'M6-HR CONVENTIONAL applicability changed (% -> %)', v_conv_before, v_n;
    END IF;

    SELECT count(*) INTO v_n FROM shed_visit_checksheet_packages;
    IF v_n <> v_pkg_before THEN
        RAISE EXCEPTION 'frozen work packages changed during activation (% -> %)', v_pkg_before, v_n;
    END IF;
    SELECT count(*) INTO v_n FROM shed_visit_checksheet_requirements;
    IF v_n <> v_req_before THEN
        RAISE EXCEPTION 'frozen visit requirements changed during activation (% -> %)', v_req_before, v_n;
    END IF;

    RAISE NOTICE 'activated M6-HR 3_PHASE Minor Inspection: 95 applicability rows; % package(s) and % requirement(s) untouched',
        v_pkg_before, v_req_before;
END $$;

COMMIT;
