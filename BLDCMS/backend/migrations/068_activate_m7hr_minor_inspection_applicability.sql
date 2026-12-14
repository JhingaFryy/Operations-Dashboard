-- 068_activate_m7hr_minor_inspection_applicability.sql
--
-- ACTIVATION. Until this migration runs, every template seeded by 065 and 066 and given their controls by 067 is unreachable:
-- resolve_applicable_templates finds a template only through checksheet_template_applicability, so
-- no work list, Android flow or Operations Dashboard work package can surface them. This is the
-- only step that makes M7-HR Minor Inspection live.
--
-- WHAT IT WRITES
--   40 rows: 8 templates (4 CONVENTIONAL + 4 3_PHASE) x 5 MINOR variants, SCHEDULE_INSPECTION,
--   all required and active. Every template carries at least one result on every variant (each has
--   rows that print no schedule restriction), so no variant receives an empty requirement.
--
-- CONSEQUENCES
--   * a NEW MINOR visit gains FOUR M7-HR Inspection slots for its technology - CONVENTIONAL:
--     Pneumatic, Strainer, Fire Extinguisher, Sander; 3_PHASE: Pneumatic, Fire Extinguisher, DPWCS,
--     Sand Injectors. They are never merged into one checksheet.
--   * EXISTING visits are untouched. A visit's frozen work package is its authoritative scope
--     (app/services/frozen_work_package.py) and is never re-resolved, so no open visit gains an
--     M7-HR requirement or work item. This migration writes nothing to shed_visits,
--     shed_visit_checksheet_packages or shed_visit_checksheet_requirements, and proves it below.

BEGIN;

DO $$
DECLARE
    v_codes CONSTANT text[] := ARRAY[
        'MINSP-M7HR-CONV-PNEUMATIC', 'MINSP-M7HR-CONV-STRAINER',
        'MINSP-M7HR-CONV-FIRE_EXTINGUISHER', 'MINSP-M7HR-CONV-SANDER',
        'MINSP-M7HR-3PH-PNEUMATIC', 'MINSP-M7HR-3PH-FIRE_EXTINGUISHER',
        'MINSP-M7HR-3PH-DPWCS', 'MINSP-M7HR-3PH-SAND_INJECTORS'];
    v_n            int;
    v_pkg_before   int;
    v_req_before   int;
BEGIN
    SELECT count(*) INTO v_n FROM checksheet_templates WHERE template_code = ANY(v_codes);
    IF v_n <> 8 THEN
        RAISE EXCEPTION 'expected the 8 M7-HR templates from migrations 065 and 066, found %', v_n;
    END IF;
    IF EXISTS (SELECT 1 FROM checksheet_template_applicability a
                 JOIN checksheet_templates t ON t.id = a.template_id
                WHERE t.template_code = ANY(v_codes)) THEN
        RAISE EXCEPTION 'M7-HR applicability already exists - refusing to activate twice';
    END IF;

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
    IF v_n <> 40 THEN
        RAISE EXCEPTION 'expected 40 applicability rows (8 templates x 5 variants), got %', v_n;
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
        RAISE EXCEPTION '% M7-HR applicability row(s) have no applicable result', v_n;
    END IF;

    SELECT count(*) INTO v_n FROM shed_visit_checksheet_packages;
    IF v_n <> v_pkg_before THEN
        RAISE EXCEPTION 'frozen work packages changed during activation (% -> %)', v_pkg_before, v_n;
    END IF;
    SELECT count(*) INTO v_n FROM shed_visit_checksheet_requirements;
    IF v_n <> v_req_before THEN
        RAISE EXCEPTION 'frozen visit requirements changed during activation (% -> %)', v_req_before, v_n;
    END IF;

    RAISE NOTICE 'activated M7-HR Minor Inspection: 40 applicability rows; % package(s) and % requirement(s) untouched',
        v_pkg_before, v_req_before;
END $$;

COMMIT;
