-- 064_template_field_required_for_loco_model.sql
--
-- Adds the generic "this row really applies to these models, so N/A is not an answer for them" rule.
--
-- WHY
-- M7-HR 3_PHASE prints points 18-18.3 (brake cylinder actuator / parking brake) for every 3_PHASE
-- locomotive, but they are genuinely applicable only to WAP-5. The shed's decision is that the rows
-- stay VISIBLE to every model and that WAP-7 and the WAG9 family answer "N/A" - not a fabricated
-- "OK". What must not happen is a WAP-5 answering "N/A" to the only rows that exist for it.
--
-- SEMANTICS
--   NULL      no model-specific restriction. Every existing field gets this, so nothing anywhere
--             changes: the column is inert until a seed populates it.
--   non-NULL  for these canonical models (upper case, no hyphens - the same form as
--             minor_inspection_equipment.loco_models and template_fields.loco_models) the value
--             "N/A" is refused at submit time.
--
-- THIS IS NOT A VISIBILITY RULE. It never hides a field and never changes which schedule a
-- checkpoint belongs to. template_fields.loco_models (migration 060) is the one that hides; these
-- two are deliberately separate columns so neither can be mistaken for the other.
--
-- Additive, backward-compatible and reversible: one nullable column, no data written, no existing
-- row touched.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'template_fields'
                  AND column_name = 'required_for_loco_models') THEN
        RAISE EXCEPTION 'template_fields.required_for_loco_models already exists - migration 064 has already been applied';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'template_fields'
                      AND column_name = 'loco_models') THEN
        RAISE EXCEPTION 'template_fields.loco_models is missing - apply migration 060 first';
    END IF;
END $$;

ALTER TABLE template_fields ADD COLUMN required_for_loco_models TEXT[];

ALTER TABLE template_fields
    ADD CONSTRAINT chk_template_fields_required_for_loco_models_not_empty
    CHECK (required_for_loco_models IS NULL OR array_length(required_for_loco_models, 1) >= 1);

COMMENT ON COLUMN template_fields.required_for_loco_models IS
    'Canonical locomotive models (upper case, no hyphens) this field is genuinely applicable to: for them the answer "N/A" is refused at submit time. NULL = no restriction. Never hides the field - that is loco_models. See migration 064.';

DO $$
DECLARE v_set int; v_total int;
BEGIN
    SELECT count(*) INTO v_set FROM template_fields WHERE required_for_loco_models IS NOT NULL;
    IF v_set <> 0 THEN
        RAISE EXCEPTION 'expected every existing field to keep NULL, found % restricted row(s)', v_set;
    END IF;
    SELECT count(*) INTO v_total FROM template_fields;
    RAISE NOTICE 'template_fields.required_for_loco_models added; all % existing fields keep NULL (no restriction)', v_total;
END $$;

COMMIT;
