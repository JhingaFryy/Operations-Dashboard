-- 026_applicability_minor_variants_ia0_ic0.sql
--
-- Opens checksheet_template_applicability to the two MINOR variants added by migration 025.
--
--   chk_applicability_schedule_variant   IA/IB/IC  ->  IA/IA0/IB/IC/IC0
--
-- IA0 and IC0 are distinct variants. The resolver matches schedule_variant exactly, so an IA0
-- row never serves an IA visit and vice versa; nothing here copies or derives rows.
--
-- Unchanged: chk_applicability_schedule_family (MINOR only - Major is never modelled in this
-- table), chk_applicability_workflow_stage_type, uq_applicability_identity, NOT NULLs, FK, indexes.
-- Still a closed list: any other variant is rejected.
--
-- Pure widening - every existing row (IA/IB/IC) remains valid. Schema only; the IA0/IC0 rows for
-- the 3-Phase TB/TA template are a separate data migration (027).

BEGIN;

ALTER TABLE checksheet_template_applicability DROP CONSTRAINT IF EXISTS chk_applicability_schedule_variant;
ALTER TABLE checksheet_template_applicability
    ADD CONSTRAINT chk_applicability_schedule_variant
    CHECK (schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0'));

COMMIT;
