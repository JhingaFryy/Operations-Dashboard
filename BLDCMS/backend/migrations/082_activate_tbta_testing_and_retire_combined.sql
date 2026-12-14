-- 082_activate_tbta_testing_and_retire_combined.sql
--
-- THE ONLY BEHAVIOUR-CHANGING MIGRATION OF THIS CHANGE. Migrations 080 and 081 created the two
-- new performas with no applicability at all, so until this runs they are invisible to
-- resolve_applicable_templates and nothing in the shed has changed.
--
-- WHAT IT DOES
--   1. RETIRES the combined 3-Phase Electrical/Pneumatic performa (3PH-TBTA):
--        its 10 TB/TA applicability rows  -> is_active = FALSE
--        the template row itself          -> is_active = FALSE
--      Nothing is deleted. Not one checksheet_header, checksheet_value, signed PDF, digital
--      signature or template_field row is touched. This is the same retirement shape migration
--      044 used for the four legacy Pantograph templates.
--   2. ACTIVATES the two replacements: 20 rows (2 templates x 5 Minor variants x 2 stages), all
--      required.
--
-- CONSEQUENCES, STATED PLAINLY
--   * A NEW 3_PHASE Minor visit's Test Before becomes THREE required performas - Bogie &
--     Underframe, Pneumatic Testing, Electric Testing - and likewise its Test After. The stage
--     completes only when ALL THREE are satisfied; that gate is already list-aware
--     (checksheet_work_service.compute_test_after_availability and Operations Dashboard's
--     checksheet_stage_reconciliation_service both require every required requirement).
--   * CONVENTIONAL is untouched: it keeps Bogie & Underframe alone, as migration 063 left it.
--   * EXISTING visits with a frozen work package are untouched. The package is the visit's
--     authoritative scope (app/services/frozen_work_package.py) and is never re-resolved, so a
--     pinned 3PH-TBTA requirement stays creatable and openable even though the template is now
--     inactive - that pinned-fallback path exists precisely because of the 2026-09-22 template-324
--     incident, where hand-deactivating a template stranded four open visits.
--   * A visit with NO frozen package (Shed In could not reach BL-DCMS) resolves LIVE and WILL
--     change mid-visit: it loses the combined performa and gains the two new ones. Run
--     diagnostics/tbta_template_inventory_audit.sql section 6 first and pick a window with no such
--     visit in flight.
--   * HISTORY REMAINS FULLY READABLE. Viewing and reporting read checksheet_header -> template_id
--     -> template_fields and never consult applicability, so is_active = FALSE is invisible to
--     them. tb_ta_report_service pairs Test Before with Test After by template_id and is already
--     multi-performa aware.
--
-- Aborts (nothing written) on any unexpected pre-state, including a second run.

BEGIN;

-- Baseline captured BEFORE any write, so the post-conditions compare against reality rather than
-- against an assumption about what production contained.
CREATE TEMPORARY TABLE _tbta_baseline ON COMMIT DROP AS
SELECT (SELECT count(*) FROM checksheet_header h JOIN checksheet_templates t ON t.id = h.template_id
         WHERE t.template_code = '3PH-TBTA')                                   AS old_headers,
       (SELECT count(*) FROM checksheet_value v JOIN checksheet_header h ON h.id = v.checksheet_id
          JOIN checksheet_templates t ON t.id = h.template_id
         WHERE t.template_code = '3PH-TBTA')                                   AS old_values,
       (SELECT count(*) FROM template_fields f JOIN checksheet_templates t ON t.id = f.template_id
         WHERE t.template_code = '3PH-TBTA')                                   AS old_fields,
       (SELECT count(*) FROM checksheet_template_applicability a
          JOIN checksheet_templates t ON t.id = a.template_id
         WHERE t.template_code = 'CONV-BOGIE-TBTA' AND a.is_active)            AS conv_active,
       (SELECT count(*) FROM checksheet_template_applicability a
          JOIN checksheet_templates t ON t.id = a.template_id
         WHERE t.template_code = '3PH-BOGIE-TBTA' AND a.is_active)             AS bogie3_active,
       (SELECT count(*) FROM checksheet_templates)                             AS templates_total;

DO $$
DECLARE
    v_old   int;
    v_pneu  int;
    v_elec  int;
    v_n     int;
BEGIN
    -- ------------------------------------------------------------------ preconditions
    SELECT id INTO v_old  FROM checksheet_templates WHERE template_code = '3PH-TBTA';
    SELECT id INTO v_pneu FROM checksheet_templates WHERE template_code = '3PH-PNEU-TBTA';
    SELECT id INTO v_elec FROM checksheet_templates WHERE template_code = '3PH-ELEC-TBTA';

    IF v_old IS NULL THEN
        RAISE EXCEPTION 'the combined 3PH-TBTA template was not found - refusing to proceed';
    END IF;
    IF v_pneu IS NULL OR v_elec IS NULL THEN
        RAISE EXCEPTION 'migrations 080 and 081 must be applied before activation '
                        '(3PH-PNEU-TBTA=% 3PH-ELEC-TBTA=%)', v_pneu, v_elec;
    END IF;

    -- The two new templates must still be INERT. If they already carry applicability, this
    -- migration has run before (or someone activated them by hand) and must not run again.
    SELECT count(*) INTO v_n FROM checksheet_template_applicability
     WHERE template_id IN (v_pneu, v_elec);
    IF v_n <> 0 THEN
        RAISE EXCEPTION 'the new templates already carry % applicability row(s) - '
                        'activation has already happened', v_n;
    END IF;

    -- The old template must still be live, with exactly its 10 known TB/TA rows.
    IF (SELECT is_active FROM checksheet_templates WHERE id = v_old) IS NOT TRUE THEN
        RAISE EXCEPTION '3PH-TBTA is already inactive - retirement has already happened';
    END IF;
    SELECT count(*) INTO v_n FROM checksheet_template_applicability
     WHERE template_id = v_old AND workflow_stage_type IN ('TEST_BEFORE','TEST_AFTER') AND is_active;
    IF v_n <> 10 THEN
        RAISE EXCEPTION 'expected 10 active TB/TA applicability rows on 3PH-TBTA, found %', v_n;
    END IF;

    -- Both new templates must be 3_PHASE, SHIFT-owned and equipment-less, like the ones they join.
    IF EXISTS (SELECT 1 FROM checksheet_templates t LEFT JOIN sections s ON s.id = t.section_id
                WHERE t.id IN (v_pneu, v_elec)
                  AND (t.technology IS DISTINCT FROM '3_PHASE'
                       OR s.name IS DISTINCT FROM 'SHIFT'
                       OR t.equipment_id IS NOT NULL
                       OR t.minor_inspection_equipment_id IS NOT NULL
                       OR t.is_active IS NOT TRUE)) THEN
        RAISE EXCEPTION 'a new template is not an active 3_PHASE/SHIFT/equipment-less performa';
    END IF;

    -- Exact names, as approved. A rename upstream must not slip through silently.
    IF (SELECT template_name FROM checksheet_templates WHERE id = v_pneu) <> 'Pneumatic Testing' THEN
        RAISE EXCEPTION 'template 3PH-PNEU-TBTA is not named "Pneumatic Testing"';
    END IF;
    IF (SELECT template_name FROM checksheet_templates WHERE id = v_elec) <> 'Electric Testing' THEN
        RAISE EXCEPTION 'template 3PH-ELEC-TBTA is not named "Electric Testing"';
    END IF;

    -- ------------------------------------------------------------------ 1. retire the old one
    UPDATE checksheet_template_applicability
       SET is_active = FALSE, updated_at = now()
     WHERE template_id = v_old
       AND workflow_stage_type IN ('TEST_BEFORE','TEST_AFTER')
       AND is_active;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n <> 10 THEN
        RAISE EXCEPTION 'expected to retire 10 applicability rows, retired %', v_n;
    END IF;

    UPDATE checksheet_templates SET is_active = FALSE WHERE id = v_old;

    -- ------------------------------------------------------------------ 2. activate the new ones
    INSERT INTO checksheet_template_applicability
        (template_id, schedule_family, schedule_variant, workflow_stage_type, is_required, is_active)
    SELECT t.id, 'MINOR', v.variant, s.stage, TRUE, TRUE
      FROM (VALUES (v_pneu), (v_elec)) AS t(id)
     CROSS JOIN (VALUES ('IA'), ('IA0'), ('IB'), ('IC'), ('IC0')) AS v(variant)
     CROSS JOIN (VALUES ('TEST_BEFORE'), ('TEST_AFTER'))          AS s(stage)
    ON CONFLICT ON CONSTRAINT uq_applicability_identity DO NOTHING;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n <> 20 THEN
        RAISE EXCEPTION 'expected to insert 20 applicability rows, inserted %', v_n;
    END IF;
END $$;

-- ---------------------------------------------------------------------- post-conditions
DO $$
DECLARE
    v_old   int;
    v_pneu  int;
    v_elec  int;
    v_n     int;
    v_base  _tbta_baseline%ROWTYPE;
BEGIN
    SELECT * INTO v_base FROM _tbta_baseline;
    SELECT id INTO v_old  FROM checksheet_templates WHERE template_code = '3PH-TBTA';
    SELECT id INTO v_pneu FROM checksheet_templates WHERE template_code = '3PH-PNEU-TBTA';
    SELECT id INTO v_elec FROM checksheet_templates WHERE template_code = '3PH-ELEC-TBTA';

    -- The old performa is gone from FUTURE resolution, in both of the ways the resolver checks.
    IF (SELECT is_active FROM checksheet_templates WHERE id = v_old) IS NOT FALSE THEN
        RAISE EXCEPTION '3PH-TBTA template is still active';
    END IF;
    SELECT count(*) INTO v_n FROM checksheet_template_applicability
     WHERE template_id = v_old AND is_active;
    IF v_n <> 0 THEN
        RAISE EXCEPTION '3PH-TBTA still has % active applicability row(s)', v_n;
    END IF;

    -- ...but its rows still EXIST. Retired, never deleted.
    SELECT count(*) INTO v_n FROM checksheet_template_applicability WHERE template_id = v_old;
    IF v_n <> 10 THEN
        RAISE EXCEPTION 'expected 10 retained (inactive) applicability rows, found %', v_n;
    END IF;

    -- HISTORY IS BYTE-FOR-BYTE UNCHANGED.
    SELECT count(*) INTO v_n FROM checksheet_header h JOIN checksheet_templates t ON t.id = h.template_id
     WHERE t.template_code = '3PH-TBTA';
    IF v_n <> v_base.old_headers THEN
        RAISE EXCEPTION 'historical checksheet count changed: % -> %', v_base.old_headers, v_n;
    END IF;
    SELECT count(*) INTO v_n FROM checksheet_value v JOIN checksheet_header h ON h.id = v.checksheet_id
      JOIN checksheet_templates t ON t.id = h.template_id WHERE t.template_code = '3PH-TBTA';
    IF v_n <> v_base.old_values THEN
        RAISE EXCEPTION 'historical answer count changed: % -> %', v_base.old_values, v_n;
    END IF;
    SELECT count(*) INTO v_n FROM template_fields f JOIN checksheet_templates t ON t.id = f.template_id
     WHERE t.template_code = '3PH-TBTA';
    IF v_n <> v_base.old_fields THEN
        RAISE EXCEPTION 'old template_fields count changed: % -> %', v_base.old_fields, v_n;
    END IF;

    -- The two untouched performas are untouched.
    SELECT count(*) INTO v_n FROM checksheet_template_applicability a
      JOIN checksheet_templates t ON t.id = a.template_id
     WHERE t.template_code = 'CONV-BOGIE-TBTA' AND a.is_active;
    IF v_n <> v_base.conv_active THEN
        RAISE EXCEPTION 'CONVENTIONAL Bogie applicability changed: % -> %', v_base.conv_active, v_n;
    END IF;
    SELECT count(*) INTO v_n FROM checksheet_template_applicability a
      JOIN checksheet_templates t ON t.id = a.template_id
     WHERE t.template_code = '3PH-BOGIE-TBTA' AND a.is_active;
    IF v_n <> v_base.bogie3_active THEN
        RAISE EXCEPTION '3_PHASE Bogie applicability changed: % -> %', v_base.bogie3_active, v_n;
    END IF;
    IF (SELECT count(*) FROM checksheet_templates) <> v_base.templates_total THEN
        RAISE EXCEPTION 'the number of templates changed - this migration creates none';
    END IF;

    -- Each new performa is reachable for all five variants in both stages.
    SELECT count(*) INTO v_n FROM checksheet_template_applicability
     WHERE template_id IN (v_pneu, v_elec) AND is_active AND is_required
       AND schedule_family = 'MINOR'
       AND schedule_variant IN ('IA','IA0','IB','IC','IC0')
       AND workflow_stage_type IN ('TEST_BEFORE','TEST_AFTER');
    IF v_n <> 20 THEN
        RAISE EXCEPTION 'expected 20 active required rows for the new performas, found %', v_n;
    END IF;

    -- THE END STATE THE SHOP FLOOR SEES: exactly three 3_PHASE performas per stage.
    FOR v_n IN
        SELECT count(*) FROM checksheet_template_applicability a
          JOIN checksheet_templates t ON t.id = a.template_id
         WHERE a.is_active AND t.is_active AND t.technology = '3_PHASE'
           AND a.schedule_family = 'MINOR' AND a.workflow_stage_type IN ('TEST_BEFORE','TEST_AFTER')
         GROUP BY a.schedule_variant, a.workflow_stage_type
    LOOP
        IF v_n <> 3 THEN
            RAISE EXCEPTION 'a 3_PHASE variant/stage resolves to % performas, expected 3', v_n;
        END IF;
    END LOOP;

    -- No SCHEDULE_INSPECTION row was created or disturbed by any of this.
    IF EXISTS (SELECT 1 FROM checksheet_template_applicability
                WHERE template_id IN (v_pneu, v_elec)
                  AND workflow_stage_type = 'SCHEDULE_INSPECTION') THEN
        RAISE EXCEPTION 'a SCHEDULE_INSPECTION row was created - this change is TB/TA only';
    END IF;

    RAISE NOTICE 'retired 3PH-TBTA (id %); activated Pneumatic Testing (id %) and '
                 'Electric Testing (id %)', v_old, v_pneu, v_elec;
END $$;

COMMIT;
