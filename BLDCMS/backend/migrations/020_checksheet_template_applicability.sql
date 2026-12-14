-- BL-DCMS Integration Phase 2: the checksheet applicability model.
--
-- Answers "for this locomotive technology and this maintenance schedule/stage, which checksheet
-- templates are required?" - a dimension checksheet_templates has never modeled (it only knows
-- equipment/section/technology/maintenance_type, none of which express Minor schedule variants
-- IA/IB/IC or Operations Dashboard workflow stages TEST_BEFORE/SCHEDULE_INSPECTION/TEST_AFTER).
--
-- Deliberately a separate mapping table rather than more nullable columns on
-- checksheet_templates: one template can be applicable to several (schedule_variant,
-- workflow_stage_type) combinations at once (e.g. the same template required for both IA and IB
-- SCHEDULE_INSPECTION), which a single set of columns on checksheet_templates could not express
-- without either duplicating the template row or losing that many-to-many relationship.
--
-- Deliberately does NOT duplicate locomotive technology, section_id, or equipment_id: all three
-- are already fixed, unambiguous properties of the checksheet_templates row a mapping points to
-- (its technology column; its equipment_id/section_id per the existing equipment-specific vs
-- section-wide "common page" distinction from Module 29.5). Resolving those dimensions is a join
-- to checksheet_templates (see the resolver query in
-- app/services/checksheet_template_applicability_service.py), not a second copy of the same data
-- here.
--
-- schedule_family is constrained to MINOR only for now - no other schedule family (e.g. MAJOR)
-- has any defined meaning anywhere in this project yet (see the BL-DCMS Phase 1 architecture
-- review). Adding one later is a small additive migration (ALTER the CHECK constraint), not a
-- redesign.
--
-- workflow_stage_type deliberately excludes SPECIAL_CHECKING - it is legacy/inactive in the
-- Operations Dashboard workflow this integration targets (that project's own Phase 3D removed it
-- from the active Minor workflow), not part of the three-stage sequence
-- (TEST_BEFORE -> SCHEDULE_INSPECTION -> TEST_AFTER) being integrated here.
--
-- is_required has no column default: every mapping is entered deliberately by an Admin later
-- (this migration seeds no rows), and a silently-defaulted required/optional value on a
-- checklist-completion gate is exactly the kind of mistake worth making impossible to make by
-- accident.
--
-- This is the first table in this project to use CHECK constraints (every existing
-- checksheet-related table validates enum-like columns in Python only - see the Phase 1
-- architecture review's production-risk notes). Deliberate choice for this table specifically:
-- its three controlled-vocabulary columns are the whole point of the table, and are exactly the
-- kind of value a future direct-DB integration (e.g. anything eventually reading/writing this
-- table from outside this app's own Python layer) could otherwise write incorrectly with nothing
-- to stop it.

CREATE TABLE IF NOT EXISTS checksheet_template_applicability (
    id SERIAL PRIMARY KEY,
    template_id INTEGER NOT NULL REFERENCES checksheet_templates(id) ON DELETE CASCADE,
    schedule_family VARCHAR(20) NOT NULL,
    schedule_variant VARCHAR(20) NOT NULL,
    workflow_stage_type VARCHAR(30) NOT NULL,
    is_required BOOLEAN NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),

    CONSTRAINT chk_applicability_schedule_family CHECK (schedule_family IN ('MINOR')),
    CONSTRAINT chk_applicability_schedule_variant CHECK (schedule_variant IN ('IA', 'IB', 'IC')),
    CONSTRAINT chk_applicability_workflow_stage_type CHECK (
        workflow_stage_type IN ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER')
    ),
    CONSTRAINT uq_applicability_identity UNIQUE (
        template_id, schedule_family, schedule_variant, workflow_stage_type
    )
);

-- Every mutation lookup (create's duplicate check, update/deactivate by id) goes through the PK
-- or the unique constraint above, already indexed. These two additional indexes serve the two
-- actual read patterns: "every mapping for this template" (admin UI template detail) and the
-- resolver's exact-match lookup (schedule_family, schedule_variant, workflow_stage_type,
-- is_active) - see resolve_applicable_templates() in
-- app/services/checksheet_template_applicability_service.py.
CREATE INDEX IF NOT EXISTS ix_checksheet_template_applicability_template_id
    ON checksheet_template_applicability (template_id);
CREATE INDEX IF NOT EXISTS ix_checksheet_template_applicability_resolver
    ON checksheet_template_applicability (schedule_family, schedule_variant, workflow_stage_type, is_active);
