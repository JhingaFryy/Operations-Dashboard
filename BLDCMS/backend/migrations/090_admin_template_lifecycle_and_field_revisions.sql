-- NUMBERING: 086-089 are reserved by the POH release (applied 22 Oct 2026, schema rolled back the same
-- day, to be re-deployed unchanged). This migration touches none of their objects and may run before or
-- after them.
--
-- Admin configuration: template lifecycle, template versions, field revisions, option retirement,
-- bound inclusivity and equipment descriptions.
--
-- INERT FIRST. Every column is additive and defaults to exactly today's behaviour:
--   * every existing template becomes lifecycle_status 'PUBLISHED' (its is_active flag is untouched);
--   * every numeric bound stays inclusive (min_inclusive / max_inclusive TRUE), as validation_service
--     reads them today;
--   * nothing is a revision, no option is retired, no equipment gains a description.
-- The running (pre-090) backend never selects these columns, so this can be applied before the code
-- that uses them is deployed. Reverse with 090_rollback.sql.
--
-- The one new invariant: a template that is not PUBLISHED (a DRAFT being authored, or an ARCHIVED
-- one) is never active. Every resolver - Major equipment/section resolution, Minor applicability,
-- the frozen-package fallback - already ignores inactive templates, so a draft cannot reach a
-- technician by any existing path.
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'checksheet_templates' AND column_name = 'lifecycle_status') THEN
        RAISE EXCEPTION 'checksheet_templates.lifecycle_status already exists - migration 090 has already been applied';
    END IF;
END $$;

ALTER TABLE equipment ADD COLUMN description TEXT;
ALTER TABLE equipment ADD COLUMN updated_at TIMESTAMP;

ALTER TABLE checksheet_templates ADD COLUMN lifecycle_status VARCHAR(16) NOT NULL DEFAULT 'PUBLISHED';
ALTER TABLE checksheet_templates ADD CONSTRAINT chk_template_lifecycle_status
    CHECK (lifecycle_status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED'));
ALTER TABLE checksheet_templates ADD CONSTRAINT chk_template_unpublished_is_inactive
    CHECK (lifecycle_status = 'PUBLISHED' OR is_active IS NOT TRUE);
-- The version this template was created from (POST /templates/{id}/versions). NULL for every
-- existing template and for an independent duplicate.
ALTER TABLE checksheet_templates ADD COLUMN previous_version_id INTEGER REFERENCES checksheet_templates(id);
ALTER TABLE checksheet_templates ADD COLUMN published_at TIMESTAMP;
CREATE INDEX ix_checksheet_templates_previous_version ON checksheet_templates (previous_version_id);

-- A field whose answer format or meaning changed after it had saved answers is REVISED: the old row
-- is archived (is_deleted) and keeps every historical answer and its original definition; the new
-- row points back at it here.
ALTER TABLE template_fields ADD COLUMN revision_of_field_id INTEGER REFERENCES template_fields(id);
CREATE INDEX ix_template_fields_revision_of ON template_fields (revision_of_field_id);
-- Options withdrawn from future input (comma-separated, same representation as options). A stored
-- answer naming a retired option is still read exactly as stored.
ALTER TABLE template_fields ADD COLUMN retired_options TEXT;
ALTER TABLE template_fields ADD COLUMN min_inclusive BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE template_fields ADD COLUMN max_inclusive BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE template_fields ADD COLUMN validation_message VARCHAR(300);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM checksheet_templates WHERE lifecycle_status <> 'PUBLISHED') THEN
        RAISE EXCEPTION 'unexpected non-PUBLISHED template after 090';
    END IF;
    IF EXISTS (SELECT 1 FROM template_fields WHERE min_inclusive IS NOT TRUE OR max_inclusive IS NOT TRUE) THEN
        RAISE EXCEPTION 'unexpected exclusive bound after 090';
    END IF;
END $$;

COMMIT;
