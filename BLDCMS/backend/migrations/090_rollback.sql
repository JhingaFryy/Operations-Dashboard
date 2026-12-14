-- Reverses 090_admin_template_lifecycle_and_field_revisions.sql.
--
-- Roll the APPLICATION back first (to the pre-090 backend); that backend never reads these columns,
-- so leaving the schema in place is always safe and is the preferred rollback. Run this only when the
-- schema itself must go.
--
-- Refuses (and changes nothing) when Admins have already used the new features in a way that dropping
-- the columns would silently lose:
--   * a DRAFT template exists       - it would look like an ordinary inactive template;
--   * an exclusive bound is set     - validation would silently become inclusive;
--   * an option is retired          - the record of which options were withdrawn would be lost.
-- Field revisions (revision_of_field_id) only record lineage: the archived predecessor keeps its
-- answers either way, so they do not block. Pass -v force=1 to drop regardless.
\set ON_ERROR_STOP on
\if :{?force}
\else
\set force 0
\endif
BEGIN;
SELECT set_config('bldcms.rollback_force', :'force', true);

DO $$
DECLARE forced boolean := current_setting('bldcms.rollback_force') = '1';
BEGIN
    IF NOT forced THEN
        IF EXISTS (SELECT 1 FROM checksheet_templates WHERE lifecycle_status = 'DRAFT') THEN
            RAISE EXCEPTION 'ROLLBACK REFUSED: DRAFT templates exist (publish or archive them, or pass -v force=1)';
        END IF;
        IF EXISTS (SELECT 1 FROM template_fields WHERE min_inclusive IS NOT TRUE OR max_inclusive IS NOT TRUE) THEN
            RAISE EXCEPTION 'ROLLBACK REFUSED: exclusive numeric bounds are configured';
        END IF;
        IF EXISTS (SELECT 1 FROM template_fields WHERE retired_options IS NOT NULL) THEN
            RAISE EXCEPTION 'ROLLBACK REFUSED: retired dropdown options are recorded';
        END IF;
    END IF;
END $$;

ALTER TABLE template_fields DROP COLUMN validation_message;
ALTER TABLE template_fields DROP COLUMN max_inclusive;
ALTER TABLE template_fields DROP COLUMN min_inclusive;
ALTER TABLE template_fields DROP COLUMN retired_options;
DROP INDEX IF EXISTS ix_template_fields_revision_of;
ALTER TABLE template_fields DROP COLUMN revision_of_field_id;

DROP INDEX IF EXISTS ix_checksheet_templates_previous_version;
ALTER TABLE checksheet_templates DROP COLUMN published_at;
ALTER TABLE checksheet_templates DROP COLUMN previous_version_id;
ALTER TABLE checksheet_templates DROP CONSTRAINT chk_template_unpublished_is_inactive;
ALTER TABLE checksheet_templates DROP CONSTRAINT chk_template_lifecycle_status;
ALTER TABLE checksheet_templates DROP COLUMN lifecycle_status;

ALTER TABLE equipment DROP COLUMN updated_at;
ALTER TABLE equipment DROP COLUMN description;

COMMIT;
