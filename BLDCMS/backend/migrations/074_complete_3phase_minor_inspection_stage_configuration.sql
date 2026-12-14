-- 074_complete_3phase_minor_inspection_stage_configuration.sql
--
-- Declares the 3_PHASE Minor Inspection STAGE complete.
--
-- WHY NOW. minor_inspection_stage_configuration.all_required_sections_configured is the
-- authoritative "the WHOLE Minor Inspection stage is configured" answer; it is a STORED flag read
-- by minor_inspection_service.inspection_stage_configuration_complete() and never recomputed. It
-- has been FALSE for 3_PHASE because M6-HR - a required section in
-- app/domain/minor_inspection_sections.REQUIRED_MINOR_SECTIONS['3_PHASE'] - had no 3_PHASE content
-- at all. Migrations 071, 072 and 073 supply and activate it, so 3_PHASE now has every required
-- section configured and activated.
--
-- WHAT THIS CHANGES OPERATIONALLY. This is not bookkeeping. Flipping the flag turns the 3_PHASE
-- Minor Inspection stage ON for the fleet: everything gated on it starts treating the stage as
-- configured. It is deliberately a migration of its own so that seeding content and declaring the
-- stage live are two separate, separately reversible decisions.
--
-- WHAT IT DOES NOT TOUCH. CONVENTIONAL is left exactly as it is - M7-HR is configured there but the
-- CONVENTIONAL row stays FALSE and is asserted unchanged before COMMIT. No visit, package or
-- requirement row is written, and that is proven below.
--
-- REFUSES rather than guesses: if any required 3_PHASE section is still missing content or
-- activated applicability, this migration aborts and changes nothing.
--
--   psql "$PGURL" -X -v ON_ERROR_STOP=1 -f migrations/074_complete_3phase_minor_inspection_stage_configuration.sql

BEGIN;

DO $$
DECLARE
    -- Mirrors REQUIRED_MINOR_SECTIONS['3_PHASE'] exactly. A test asserts the two stay in step, so
    -- this list can never silently drift from the application's own definition.
    v_required CONSTANT text[] := ARRAY[
        'M1-HR', 'M2-HR', 'M4-HR', 'M6-HR', 'M8-HR', 'M9-HR',
        'M35-Aux', 'M35-CP', 'M35-TM'];
    v_missing      text;
    v_conv_before  boolean;
    v_conv_after   boolean;
    v_pkg_before   int;
    v_req_before   int;
    v_n            int;
BEGIN
    -- Every required section must hold 3_PHASE equipment AND have at least one active
    -- SCHEDULE_INSPECTION applicability row, or the stage is not actually configured.
    -- The alias is required_code, NOT code: `sections` has a column of that name, so `s.code =
    -- code` would resolve to `s.code = s.code` and silently pass for every section.
    SELECT string_agg(required_code, ', ' ORDER BY required_code) INTO v_missing
      FROM unnest(v_required) AS required_code
     WHERE NOT EXISTS (
        SELECT 1 FROM sections s
          JOIN minor_inspection_equipment e ON e.section_id = s.id AND e.technology = '3_PHASE'
          JOIN checksheet_templates t ON t.minor_inspection_equipment_id = e.id
          JOIN checksheet_template_applicability a ON a.template_id = t.id
         WHERE s.code = required_code
           AND a.workflow_stage_type = 'SCHEDULE_INSPECTION' AND a.is_active);
    IF v_missing IS NOT NULL THEN
        RAISE EXCEPTION 'required 3_PHASE Minor section(s) not configured/activated: %', v_missing;
    END IF;

    SELECT all_required_sections_configured INTO v_conv_before
      FROM minor_inspection_stage_configuration WHERE technology = 'CONVENTIONAL';
    SELECT count(*) INTO v_pkg_before FROM shed_visit_checksheet_packages;
    SELECT count(*) INTO v_req_before FROM shed_visit_checksheet_requirements;

    INSERT INTO minor_inspection_stage_configuration (technology, all_required_sections_configured, note)
    VALUES ('3_PHASE', TRUE,
            'Configured: M1-HR, M2-HR, M4-HR, M6-HR, M8-HR, M9-HR, M35-Aux, M35-CP, M35-TM. '
            'Every required 3_PHASE Minor Inspection section holds content and active '
            'SCHEDULE_INSPECTION applicability (migration 074).')
    ON CONFLICT (technology) DO UPDATE
       SET all_required_sections_configured = TRUE,
           note = EXCLUDED.note;

    SELECT count(*) INTO v_n FROM minor_inspection_stage_configuration
     WHERE technology = '3_PHASE' AND all_required_sections_configured;
    IF v_n <> 1 THEN
        RAISE EXCEPTION '3_PHASE stage configuration was not set (got % row(s))', v_n;
    END IF;

    -- CONVENTIONAL is a separate technology and a separate decision.
    SELECT all_required_sections_configured INTO v_conv_after
      FROM minor_inspection_stage_configuration WHERE technology = 'CONVENTIONAL';
    IF v_conv_before IS DISTINCT FROM v_conv_after THEN
        RAISE EXCEPTION 'CONVENTIONAL stage configuration changed (% -> %)', v_conv_before, v_conv_after;
    END IF;

    SELECT count(*) INTO v_n FROM shed_visit_checksheet_packages;
    IF v_n <> v_pkg_before THEN
        RAISE EXCEPTION 'frozen work packages changed (% -> %)', v_pkg_before, v_n;
    END IF;
    SELECT count(*) INTO v_n FROM shed_visit_checksheet_requirements;
    IF v_n <> v_req_before THEN
        RAISE EXCEPTION 'frozen visit requirements changed (% -> %)', v_req_before, v_n;
    END IF;

    RAISE NOTICE '3_PHASE Minor Inspection stage marked configured; CONVENTIONAL left at %; % package(s) and % requirement(s) untouched',
        v_conv_after, v_pkg_before, v_req_before;
END $$;

COMMIT;
