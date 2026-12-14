-- BL-DCMS Integration Phase 3: visit-aware checksheet records.
--
-- Operations Dashboard (a separate system, sharing this Postgres instance but never referenced
-- via a real FK from here - see below) owns shed_visit_id/schedule/workflow-stage identity.
-- BL-DCMS checksheets need to correlate against that identity without adopting it as their own
-- primary model - "which shed visit, which schedule, which workflow stage" is external context
-- carried on the checksheet, not something BL-DCMS interprets or enforces yet.
--
-- Why shed_visit_id (not just loco_number + schedule_variant): the same locomotive goes through
-- the same schedule variant repeatedly over its life (e.g. 39126 - IA - January, 39126 - IA -
-- March, 39126 - IA - June are three distinct, unrelated maintenance events) - only the visit
-- identifier disambiguates which occurrence a given checksheet belongs to.
--
-- All four columns are nullable and this migration touches zero existing rows: every checksheet
-- created before this phase (and every checksheet an as-yet-unmodified client creates during the
-- transition) simply has all four NULL ("legacy"). A checksheet created by an integration-aware
-- caller supplies all four ("integrated"). The CHECK constraint below is what actually enforces
-- there is no third state - see chk_checksheet_visit_integration_all_or_none.
--
-- Deliberately NO foreign key to shed_visits(id): even though both systems currently happen to
-- share one Postgres database, shed_visits is Operations Dashboard's table, not BL-DCMS's - a
-- real FK would silently couple this backend's schema integrity to a table it doesn't own and
-- has no migration authority over (see the BL-DCMS Phase 1 architecture review's explicit "no
-- cross-database foreign keys" recommendation). shed_visit_id is stored and trusted as an
-- external correlation identifier, exactly like technician_mobile is trusted rather than
-- foreign-keyed to a specific login session.
--
-- schedule_family/schedule_variant/workflow_stage_type reuse the exact same controlled
-- vocabulary already established for checksheet_template_applicability (migration 020) -
-- MINOR/IA-IB-IC/TEST_BEFORE-SCHEDULE_INSPECTION-TEST_AFTER, deliberately excluding
-- SPECIAL_CHECKING (legacy/inactive in the Operations Dashboard workflow this integration
-- targets) and inventing no MAJOR/IOH/TOH semantics this phase has no defined need for.

ALTER TABLE checksheet_header ADD COLUMN IF NOT EXISTS shed_visit_id BIGINT;
ALTER TABLE checksheet_header ADD COLUMN IF NOT EXISTS schedule_family VARCHAR(20);
ALTER TABLE checksheet_header ADD COLUMN IF NOT EXISTS schedule_variant VARCHAR(20);
ALTER TABLE checksheet_header ADD COLUMN IF NOT EXISTS workflow_stage_type VARCHAR(30);

ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_schedule_family
    CHECK (schedule_family IS NULL OR schedule_family IN ('MINOR'));

ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_schedule_variant
    CHECK (schedule_variant IS NULL OR schedule_variant IN ('IA', 'IB', 'IC'));

ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_workflow_stage_type
    CHECK (workflow_stage_type IS NULL OR workflow_stage_type IN ('TEST_BEFORE', 'SCHEDULE_INSPECTION', 'TEST_AFTER'));

-- The actual integrity rule this phase cares about: either all four integration fields are NULL
-- ("legacy", untouched checksheet) or all four are populated ("integrated") - never a partial
-- combination (e.g. a shed_visit_id with no schedule_variant, or a workflow_stage_type with no
-- shed_visit_id). Enforced here, not only in Pydantic, so a direct-DB write from any future
-- integration path can't silently create a half-integrated row the application layer would
-- never have allowed.
ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_visit_integration_all_or_none
    CHECK (
        (shed_visit_id IS NULL AND schedule_family IS NULL AND schedule_variant IS NULL AND workflow_stage_type IS NULL)
        OR
        (shed_visit_id IS NOT NULL AND schedule_family IS NOT NULL AND schedule_variant IS NOT NULL AND workflow_stage_type IS NOT NULL)
    );

-- One composite index, not a composite plus a redundant single-column one: (shed_visit_id,
-- workflow_stage_type) already serves "all checksheets for visit 501" as a leftmost-prefix scan
-- (Postgres can use a multicolumn btree index for a query on just its leading column), and also
-- serves "all TEST_BEFORE checksheets for visit 501" as a full index match - the two query shapes
-- this phase's brief names as the near-term need. A bare single-column index on shed_visit_id
-- alone would add write overhead with no read benefit this composite doesn't already provide.
CREATE INDEX IF NOT EXISTS ix_checksheet_header_shed_visit_stage
    ON checksheet_header (shed_visit_id, workflow_stage_type);
