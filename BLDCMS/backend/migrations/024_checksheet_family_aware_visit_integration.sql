-- 024_checksheet_family_aware_visit_integration.sql
--
-- Unblocks MAJOR (IOH/TOH) shed-visit correlation.
--
-- THE OLD PROBLEM
-- migrations/021 modelled visit integration as if MINOR were the only schedule family:
--   chk_checksheet_schedule_family          schedule_family = 'MINOR' only
--   chk_checksheet_schedule_variant         IA/IB/IC only
--   chk_checksheet_workflow_stage_type      TEST_BEFORE/SCHEDULE_INSPECTION/TEST_AFTER only
--   chk_checksheet_visit_integration_all_or_none
--                                           shed_visit_id requires a NON-NULL workflow_stage_type
--
-- Together those made a Major checksheet structurally impossible to correlate: MAJOR is not an
-- allowed family, IOH/TOH are not allowed variants, and Major is equipment-wise so it has no
-- workflow stage - yet the all-or-none rule demanded one before shed_visit_id could be set. The
-- result was that every Major work item carried existing_checksheet_id = NULL forever and no
-- Major progress could ever be observed.
--
-- THE NEW MODEL - family-aware, not "Minor plus exceptions"
--   MINOR: shed_visit_id NOT NULL, family MINOR, variant IA/IB/IC, stage NOT NULL and one of the
--          three Minor stages.
--   MAJOR: shed_visit_id NOT NULL, family MAJOR, variant IOH/TOH, stage MUST BE NULL.
--          The work is identified by section/equipment/template/maintenance_type instead.
--
-- No fake MAJOR workflow stage is invented anywhere.
--
-- ON shed_visit_id NULLABILITY
-- The column stays NULLable and the legacy all-NULL branch is retained, deliberately:
--   * Operational enforcement already lives in application code -
--     checksheet_service._ensure_active_shed_visit_ownership() rejects any create without an
--     ACTIVE shed visit, so no uncorrelated checksheet can be produced through the API.
--   * That gate does more than a NOT NULL could: it also verifies the visit is currently in
--     shed, that the locomotive matches, and that the declared schedule matches the visit.
--   * Retaining the branch keeps the defensive "legacy row -> no reconciliation callback" code
--     path exercisable by tests. Production holds 0 checksheet rows after the reset, so the
--     branch describes no live data.
-- Promoting shed_visit_id to NOT NULL is therefore a tightening available at any time, not a
-- prerequisite for this phase.
--
-- No data migration: checksheet_header holds 0 rows (verified immediately before applying).

BEGIN;

-- Guard: this migration assumes an empty table. If rows exist, they have not been assessed
-- against the new family-aware rules and the migration must not silently proceed.
DO $$
DECLARE v_rows int;
BEGIN
  SELECT count(*) INTO v_rows FROM checksheet_header;
  IF v_rows <> 0 THEN
    RAISE EXCEPTION
      'checksheet_header holds % row(s); assess them against the family-aware constraints before applying.',
      v_rows;
  END IF;
END $$;

-- 1. Vocabulary constraints ---------------------------------------------------------------
ALTER TABLE checksheet_header DROP CONSTRAINT IF EXISTS chk_checksheet_schedule_family;
ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_schedule_family
    CHECK (schedule_family IS NULL OR schedule_family IN ('MINOR', 'MAJOR'));

ALTER TABLE checksheet_header DROP CONSTRAINT IF EXISTS chk_checksheet_schedule_variant;
ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_schedule_variant
    CHECK (schedule_variant IS NULL OR schedule_variant IN ('IA', 'IB', 'IC', 'IOH', 'TOH'));

-- Unchanged in content: these three remain the ONLY legal stage values. Major does not get a
-- fourth, invented one - it gets NULL.
ALTER TABLE checksheet_header DROP CONSTRAINT IF EXISTS chk_checksheet_workflow_stage_type;
ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_workflow_stage_type
    CHECK (workflow_stage_type IS NULL
           OR workflow_stage_type IN ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER'));

-- 2. Family-aware coherence -----------------------------------------------------------------
-- Replaces chk_checksheet_visit_integration_all_or_none, whose "all four present" rule could
-- only ever describe Minor. Each branch below is a complete, self-consistent description of one
-- kind of row - so a half-populated row of any family is impossible, and a Minor/Major field mix
-- (e.g. family MAJOR with a TEST_BEFORE stage, or family MINOR with variant IOH) is rejected.
ALTER TABLE checksheet_header DROP CONSTRAINT IF EXISTS chk_checksheet_visit_integration_all_or_none;
-- Also drop the new name, so this migration is safely re-runnable.
ALTER TABLE checksheet_header DROP CONSTRAINT IF EXISTS chk_checksheet_visit_family_model;

ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_visit_family_model
    CHECK (
        -- Legacy / uncorrelated. Unreachable through the API (see the header note above).
        (shed_visit_id IS NULL AND schedule_family IS NULL
         AND schedule_variant IS NULL AND workflow_stage_type IS NULL)
        OR
        -- MINOR: staged, performa/inspection driven.
        (shed_visit_id IS NOT NULL
         AND schedule_family IS NOT NULL AND schedule_family = 'MINOR'
         AND schedule_variant IS NOT NULL AND schedule_variant IN ('IA', 'IB', 'IC')
         AND workflow_stage_type IS NOT NULL
         AND workflow_stage_type IN ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER'))
        OR
        -- MAJOR: equipment-wise, stageless. The work is identified by
        -- section_id / equipment_id / template_id / maintenance_type instead of a stage.
        (shed_visit_id IS NOT NULL
         AND schedule_family IS NOT NULL AND schedule_family = 'MAJOR'
         AND schedule_variant IS NOT NULL AND schedule_variant IN ('IOH', 'TOH')
         AND workflow_stage_type IS NULL)
    );

-- 3. Correlation index ------------------------------------------------------------------------
-- Requirement->instance correlation looks up by full identity within one visit. Without this the
-- pending panel would sequential-scan checksheet_header once per visit.
CREATE INDEX IF NOT EXISTS ix_checksheet_visit_identity
    ON checksheet_header (shed_visit_id, template_id, section_id, equipment_id)
    WHERE shed_visit_id IS NOT NULL;

COMMIT;
