-- 063_activate_bogie_underframe_applicability.sql
--
-- ACTIVATION. Until this migration runs, both Bogie & Underframe templates (migrations 061 and
-- 062) are completely unreachable: resolve_applicable_templates finds a template only through
-- checksheet_template_applicability, so no work list, no Android flow and no Operations Dashboard
-- work package can surface them. This is the step that makes them live, and it is deliberately
-- last in the sequence - see the deployment order in the task report.
--
-- WHAT IT WRITES
--   20 rows: for EACH of the two templates, 5 Minor schedule variants (IA, IA0, IB, IC, IC0)
--   x 2 workflow stages (TEST_BEFORE, TEST_AFTER), all required.
--
-- CONSEQUENCES, STATED PLAINLY
--   * a NEW 3_PHASE Minor visit's Test Before becomes TWO required performas (the existing
--     Electrical/Pneumatic 3PH-TBTA and Bogie & Underframe), and likewise its Test After. The
--     stage completes only when BOTH are satisfied - that gate is already list-aware
--     (checksheet_work_service.compute_test_after_availability, and Operations Dashboard's
--     checksheet_stage_reconciliation_service, which require ALL required requirements).
--   * a NEW CONVENTIONAL Minor visit gains a Test Before and a Test After for the first time -
--     Bogie & Underframe only, because no Conventional Electrical/Pneumatic performa exists.
--     CONVENTIONAL TB/TA moves from NOT_CONFIGURED to configured. This is intended.
--   * EXISTING visits are untouched. A visit's frozen work package is its authoritative scope
--     (app/services/frozen_work_package.py) and is never re-resolved, so no open visit gains a
--     Bogie requirement, gains a work item, or has its Test After gate changed. This migration
--     writes nothing to shed_visits, shed_visit_checksheet_packages or
--     shed_visit_checksheet_requirements, and the guard below proves it.

BEGIN;

DO $$
DECLARE
    v_conv int;
    v_3ph  int;
    v_pkg_before   int;
    v_req_before   int;
    v_n    int;
    v_variant text;
    v_stage   text;
BEGIN
    SELECT id INTO v_conv FROM checksheet_templates WHERE template_code = 'CONV-BOGIE-TBTA';
    SELECT id INTO v_3ph  FROM checksheet_templates WHERE template_code = '3PH-BOGIE-TBTA';
    IF v_conv IS NULL OR v_3ph IS NULL THEN
        RAISE EXCEPTION 'both Bogie & Underframe templates must be seeded (migrations 061 and 062) before activation';
    END IF;

    IF EXISTS (SELECT 1 FROM checksheet_template_applicability WHERE template_id IN (v_conv, v_3ph)) THEN
        RAISE EXCEPTION 'Bogie & Underframe applicability already exists - refusing to activate twice';
    END IF;

    -- Frozen-visit invariant: recorded before, asserted after. Nothing here may touch an existing
    -- visit's package or its requirements.
    SELECT count(*) INTO v_pkg_before FROM shed_visit_checksheet_packages;
    SELECT count(*) INTO v_req_before FROM shed_visit_checksheet_requirements;

    FOREACH v_variant IN ARRAY ARRAY['IA', 'IA0', 'IB', 'IC', 'IC0'] LOOP
        FOREACH v_stage IN ARRAY ARRAY['TEST_BEFORE', 'TEST_AFTER'] LOOP
            INSERT INTO checksheet_template_applicability
                (template_id, schedule_family, schedule_variant, workflow_stage_type, is_required, is_active)
            VALUES (v_conv, 'MINOR', v_variant, v_stage, TRUE, TRUE),
                   (v_3ph,  'MINOR', v_variant, v_stage, TRUE, TRUE);
        END LOOP;
    END LOOP;

    SELECT count(*) INTO v_n FROM checksheet_template_applicability WHERE template_id IN (v_conv, v_3ph);
    IF v_n <> 20 THEN
        RAISE EXCEPTION 'expected 20 applicability rows (2 templates x 5 variants x 2 stages), got %', v_n;
    END IF;
    SELECT count(*) INTO v_n FROM checksheet_template_applicability
     WHERE template_id IN (v_conv, v_3ph) AND workflow_stage_type = 'TEST_BEFORE';
    IF v_n <> 10 THEN
        RAISE EXCEPTION 'expected 10 TEST_BEFORE applicability rows, got %', v_n;
    END IF;

    -- The existing Electrical/Pneumatic performa is untouched and still carries its own 10 rows.
    SELECT count(*) INTO v_n FROM checksheet_template_applicability a
      JOIN checksheet_templates t ON t.id = a.template_id
     WHERE t.template_code = '3PH-TBTA';
    IF v_n <> 10 THEN
        RAISE EXCEPTION 'the existing 3PH-TBTA performa should still have its 10 applicability rows, found %', v_n;
    END IF;

    SELECT count(*) INTO v_n FROM shed_visit_checksheet_packages;
    IF v_n <> v_pkg_before THEN
        RAISE EXCEPTION 'frozen work packages changed during activation (% -> %)', v_pkg_before, v_n;
    END IF;
    SELECT count(*) INTO v_n FROM shed_visit_checksheet_requirements;
    IF v_n <> v_req_before THEN
        RAISE EXCEPTION 'frozen visit requirements changed during activation (% -> %)', v_req_before, v_n;
    END IF;

    RAISE NOTICE 'activated Bogie & Underframe: 20 applicability rows; % existing package(s) and % requirement(s) untouched',
        v_pkg_before, v_req_before;
END $$;

COMMIT;
