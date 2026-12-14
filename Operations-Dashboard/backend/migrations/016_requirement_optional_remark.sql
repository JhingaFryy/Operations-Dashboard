BEGIN;
ALTER TABLE shed_visit_checksheet_requirements ADD COLUMN IF NOT EXISTS optional_remark TEXT;
COMMIT;
