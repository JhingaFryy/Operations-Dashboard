-- 031_minor_inspection_instance_fields.sql
--
-- Instance-level metadata prompts printed on a Minor Inspection performa - e.g. the pantograph
-- performas' "PT Details: S.N. / Mfg." and "PCU Details: S.N." - which identify the physical unit
-- being inspected on THAT checksheet.
--
-- They are deliberately NOT checkpoints:
--   * no minor_inspection_checkpoint row, so no schedule applicability (shown for every variant),
--     never counted as inspection checkpoints, never part of required-result validation or TA gating;
--   * each is an ordinary optional template_fields row (field_type text, required=false, no Standard,
--     no default), so its value is stored on the checksheet instance in checksheet_value and follows
--     the existing lifecycle (draft, submit, reject/correct/resubmit, PDF, signature) unchanged.
--
-- minor_inspection_instance_field records provenance for those fields: the printed group ("PT Details")
-- and prompt ("S.N."), page and order. The composite FK guarantees the field belongs to that template.
-- A field can never be both a checkpoint and an instance field (checked by the seed and the service).
--
-- Schema only; no content. Pure addition.

BEGIN;

CREATE TABLE minor_inspection_instance_field (
    id                    SERIAL PRIMARY KEY,
    template_id           INTEGER      NOT NULL REFERENCES checksheet_templates(id),
    template_field_id     INTEGER      NOT NULL,
    source_group_label    VARCHAR(60)  NULL,
    source_prompt         VARCHAR(60)  NOT NULL,
    source_page           SMALLINT     NULL,
    display_order         INTEGER      NOT NULL,
    created_at            TIMESTAMP    NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_minor_inspection_instance_field_field_template
        FOREIGN KEY (template_field_id, template_id) REFERENCES template_fields (id, template_id),
    CONSTRAINT uq_minor_inspection_instance_field_field UNIQUE (template_field_id),
    CONSTRAINT uq_minor_inspection_instance_field_order UNIQUE (template_id, display_order),
    CONSTRAINT chk_minor_inspection_instance_field_prompt CHECK (btrim(source_prompt) <> ''),
    CONSTRAINT chk_minor_inspection_instance_field_group CHECK (source_group_label IS NULL OR btrim(source_group_label) <> ''),
    CONSTRAINT chk_minor_inspection_instance_field_order CHECK (display_order > 0)
);

COMMIT;
