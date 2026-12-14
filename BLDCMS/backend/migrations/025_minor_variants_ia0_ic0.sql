-- 025_minor_variants_ia0_ic0.sql
--
-- Adds two new MINOR shed schedule variants, IA0 and IC0, to checksheet_header's visit
-- integration constraints.
--
-- IA0 and IC0 are DISTINCT variants. They are not aliases of IA/IC, are never normalized to
-- them, and never inherit IA/IC checksheet applicability.
--
-- What changes (checksheet_header only):
--   chk_checksheet_schedule_variant     NULL or IA/IB/IC/IOH/TOH  ->  NULL or IA/IA0/IB/IC/IC0/IOH/TOH
--   chk_checksheet_visit_family_model   MINOR branch variant set IA/IB/IC -> IA/IA0/IB/IC/IC0
--
-- What deliberately does NOT change:
--   * The legacy all-NULL branch, the MAJOR branch (IOH/TOH, stage NULL) and every
--     "x IS NOT NULL AND ..." guard are reproduced verbatim from migration 024 (a CHECK passes
--     on NULL, so the guards are load-bearing - see 024's header).
--   * checksheet_template_applicability.chk_applicability_schedule_variant stays IA/IB/IC.
--     No IA0/IC0 applicability is configured in this phase, and keeping the table closed to them
--     guarantees no IA0/IC0 checksheet requirement can be created by accident. Opening it is a
--     separate forward migration when Minor checksheet content for IA0/IC0 is actually added.
--   * shed_visits (Operations Dashboard) has no variant CHECK; validation there is in app code.
--
-- Purely a widening: every row valid under 024 stays valid, so no data assessment is needed.

BEGIN;

ALTER TABLE checksheet_header DROP CONSTRAINT IF EXISTS chk_checksheet_schedule_variant;
ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_schedule_variant
    CHECK (schedule_variant IS NULL
           OR schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0', 'IOH', 'TOH'));

ALTER TABLE checksheet_header DROP CONSTRAINT IF EXISTS chk_checksheet_visit_family_model;
ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_visit_family_model
    CHECK (
        -- Legacy / uncorrelated. Unreachable through the API.
        (shed_visit_id IS NULL AND schedule_family IS NULL
         AND schedule_variant IS NULL AND workflow_stage_type IS NULL)
        OR
        -- MINOR: staged. IA0/IC0 added as distinct variants.
        (shed_visit_id IS NOT NULL
         AND schedule_family IS NOT NULL AND schedule_family = 'MINOR'
         AND schedule_variant IS NOT NULL AND schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0')
         AND workflow_stage_type IS NOT NULL
         AND workflow_stage_type IN ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER'))
        OR
        -- MAJOR: unchanged from 024.
        (shed_visit_id IS NOT NULL
         AND schedule_family IS NOT NULL AND schedule_family = 'MAJOR'
         AND schedule_variant IS NOT NULL AND schedule_variant IN ('IOH', 'TOH')
         AND workflow_stage_type IS NULL)
    );

COMMIT;
