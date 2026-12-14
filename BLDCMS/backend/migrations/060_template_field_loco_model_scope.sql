-- 060_template_field_loco_model_scope.sql
--
-- Adds per-FIELD locomotive-model scope to checksheet templates.
--
-- WHY
-- The 3_PHASE Bogie & Underframe performa is ONE checklist whose source document carries a
-- subsection headed "WAP7 / WAG9 / WAG9H LOCOS". Those rows must not be shown to a WAP-5 (or to any
-- locomotive whose model is unknown), while the rest of the same performa applies to every 3_PHASE
-- locomotive. Model scope already exists for Minor Inspection (minor_inspection_equipment
-- .loco_models, migration 053) but that is scoped to an EQUIPMENT row and cannot scope the fields
-- of a Test Before / Test After template.
--
-- SEMANTICS (identical to migration 053's, deliberately - one model-scope concept in this system)
--   NULL      the field applies to every locomotive the template itself applies to. This is the
--             value every existing row gets, so nothing about any existing template changes.
--   non-NULL  the field is rendered, required and accepted ONLY for a locomotive whose canonical
--             model is in the list. Canonical form is upper case with hyphens removed ('WAP-7' and
--             'WAP7' are both 'WAP7'), matching app/models/minor_inspection.canonical_loco_model.
--             FAIL CLOSED: a locomotive with no resolvable model matches nothing.
--
-- An empty array is refused: it would mean "applies to no locomotive at all", which is never what
-- is meant and would silently hide a printed row from everyone.
--
-- Additive and reversible: one nullable column, no data written, no existing row touched.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'template_fields'
                  AND column_name = 'loco_models') THEN
        RAISE EXCEPTION 'template_fields.loco_models already exists - migration 060 has already been applied';
    END IF;
END $$;

ALTER TABLE template_fields ADD COLUMN loco_models TEXT[];

ALTER TABLE template_fields
    ADD CONSTRAINT chk_template_fields_loco_models_not_empty
    CHECK (loco_models IS NULL OR array_length(loco_models, 1) >= 1);

COMMENT ON COLUMN template_fields.loco_models IS
    'Canonical locomotive models (upper case, no hyphens) this field applies to. NULL = every model the template applies to. Fail closed: an unknown model matches nothing. See migration 060.';

DO $$
DECLARE v_scoped int;
BEGIN
    SELECT count(*) INTO v_scoped FROM template_fields WHERE loco_models IS NOT NULL;
    IF v_scoped <> 0 THEN
        RAISE EXCEPTION 'expected every existing field to keep NULL scope, found % scoped row(s)', v_scoped;
    END IF;
    RAISE NOTICE 'template_fields.loco_models added; % existing fields keep NULL (unscoped) behaviour',
        (SELECT count(*) FROM template_fields);
END $$;

COMMIT;
