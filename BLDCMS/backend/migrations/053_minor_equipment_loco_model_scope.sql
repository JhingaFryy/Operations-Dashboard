-- 053_minor_equipment_loco_model_scope.sql
--
-- Minor Inspection equipment gains an optional LOCOMOTIVE-MODEL scope (user decision 2026-09-22,
-- M8-HR / M9-HR Phase 2).
--
--   minor_inspection_equipment.loco_models TEXT[] NULL
--     NULL      -> the slot applies to every locomotive model of its technology (every row that
--                  exists today; nothing about them changes).
--     non-NULL  -> the slot applies only to the listed CANONICAL models - BL-DCMS's existing
--                  normalization (locomotive_service.normalize_loco_model): upper case, no hyphens.
--                  Loco Master's 'WAP7' and the locomotive master's 'WAP-7' are both 'WAP7'.
--                  A locomotive whose model is unknown never matches a scoped slot (fail closed,
--                  enforced by the resolver: checksheet_template_applicability_service).
--
-- Schema only: no row is written. Every existing minor_inspection_equipment row keeps
-- loco_models NULL and resolves exactly as before. The resolver that honours the column ships in
-- the same BL-DCMS release and MUST be running before any model-scoped slot is seeded (058).
--
--   psql "$PGURL" -X -v ON_ERROR_STOP=1 -f migrations/053_minor_equipment_loco_model_scope.sql

BEGIN;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
              WHERE table_name = 'minor_inspection_equipment' AND column_name = 'loco_models') THEN
    RAISE EXCEPTION 'minor_inspection_equipment.loco_models already exists - 053 was already applied';
  END IF;
END $$;

CREATE TEMP TABLE _053_baseline ON COMMIT DROP AS
SELECT (SELECT count(*) FROM minor_inspection_equipment) AS equipment,
       (SELECT md5(string_agg(ROW(e.id, e.section_id, e.technology, e.source_code, e.source_code_is_printed, e.name,
                                  e.display_order, e.is_active, e.created_at, e.updated_at)::text, '|' ORDER BY e.id))
          FROM minor_inspection_equipment e) AS digest;

ALTER TABLE minor_inspection_equipment ADD COLUMN loco_models text[] NULL;

ALTER TABLE minor_inspection_equipment ADD CONSTRAINT chk_minor_inspection_equipment_loco_models
  CHECK (loco_models IS NULL
         OR (cardinality(loco_models) > 0
             AND array_position(loco_models, NULL) IS NULL
             AND array_to_string(loco_models, ',') ~ '^[A-Z0-9]+(,[A-Z0-9]+)*$'));

COMMENT ON COLUMN minor_inspection_equipment.loco_models IS
  'Migration 053: NULL = every locomotive model of the technology; otherwise only these canonical models (upper case, no hyphens, e.g. WAP7). Unknown model never matches (fail closed).';

DO $$
DECLARE b record;
BEGIN
  SELECT * INTO b FROM _053_baseline;
  IF (SELECT count(*) FROM minor_inspection_equipment) <> b.equipment THEN
    RAISE EXCEPTION 'minor_inspection_equipment row count changed';
  END IF;
  IF EXISTS (SELECT 1 FROM minor_inspection_equipment WHERE loco_models IS NOT NULL) THEN
    RAISE EXCEPTION 'an existing slot became model-scoped';
  END IF;
  -- The existing columns of every existing row are untouched (same explicit column list as the baseline).
  IF (SELECT md5(string_agg(ROW(e.id, e.section_id, e.technology, e.source_code, e.source_code_is_printed, e.name,
                                e.display_order, e.is_active, e.created_at, e.updated_at)::text, '|' ORDER BY e.id))
        FROM minor_inspection_equipment e) <> b.digest THEN
    RAISE EXCEPTION 'existing minor_inspection_equipment rows changed';
  END IF;
END $$;

COMMIT;
