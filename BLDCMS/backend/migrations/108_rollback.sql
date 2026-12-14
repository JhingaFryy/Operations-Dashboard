-- 108 rollback. Drops ONLY the builder draft table. Published configuration (equipment, mappings,
-- templates, fields, applicability, activity logs) is ordinary data and is NOT touched.
-- Guard: refuses if any draft was published, so the publication history is not lost silently
-- (export it first:  \copy checksheet_builder_drafts TO 'builder_drafts.csv' CSV HEADER ).
BEGIN;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM checksheet_builder_drafts WHERE status = 'PUBLISHED') THEN
    RAISE EXCEPTION '108 rollback refused: published builder drafts exist; export the table first and drop it manually if intended';
  END IF;
END $$;
DROP TABLE checksheet_builder_drafts;
COMMIT;
