-- 028_minor_inspection_directory.sql
--
-- Minor Schedule Inspection: a dedicated, section-reusable equipment directory and checkpoint
-- model, wired into the EXISTING checksheet lifecycle (checksheet_templates / template_fields /
-- checksheet_header / checksheet_value / digital signatures / PDF). Schema only - the first real
-- content (3_PHASE M2-HR, source "M2HR- Minor Schedule.pdf") is seeded by migration 029.
--
-- WHY A NEW DIRECTORY
-- The legacy `equipment` table is the Major/legacy equipment master (with section_equipment_map).
-- Minor Inspection equipment is defined per section AND technology by a section's own performa
-- ("A VCD", "B FL UNIT & Marker Light", ...): the same letter means different equipment in a
-- different section. It never gets a legacy `equipment` row, and no alias/bridge row is created.
--
-- MODEL
--   template_fields.field_label           widened VARCHAR(255) -> VARCHAR(1000)
--   minor_inspection_equipment            one row per performa equipment heading (A, B, ...)
--       unique (section_id, technology, source_code) - letters are only unique within a section
--   checksheet_templates.minor_inspection_equipment_id
--       the checksheet template that IS that equipment's checksheet (one active per equipment).
--       Mutually exclusive with the legacy equipment_id.
--   template_fields                        (unchanged) the checkpoint text (field_label), printed
--       Standard (standard_value) and the technician's result value engine (checksheet_value)
--   minor_inspection_checkpoint            source provenance for one template_field: source Sr. No.
--       (text, never renumbered), printed Sch. label, page, display order
--   minor_inspection_checkpoint_schedule   explicit runtime applicability: one row per MINOR
--       variant the checkpoint is shown for. Materialized from the source label by the single
--       Minor Inspection schedule resolver (app/domain/minor_inspection_schedule.py) - queries
--       never re-interpret the printed label.
--   checksheet_header.minor_inspection_equipment_id
--       the equipment identity of a Minor Inspection checksheet instance, plus a partial UNIQUE
--       index: at most ONE instance per (shed visit, stage, minor equipment). A later visit of the
--       same locomotive is a different shed_visit_id, so it is never blocked. TB/TA (equipment
--       NULL, template 179 shared) are outside the index's WHERE clause and unaffected.
--   minor_inspection_stage_configuration   per technology: have ALL sections required for Minor
--       Inspection been configured? Defaults FALSE. While FALSE the Inspection stage can never be
--       satisfied (so Test After stays locked) even when every configured section is done.

BEGIN;

-- Three printed M2-HR checkpoints exceed 255 characters (285/260/257) and source text is never
-- truncated. Raising a VARCHAR limit is a catalog-only change in PostgreSQL (no table rewrite,
-- existing values untouched).
ALTER TABLE template_fields ALTER COLUMN field_label TYPE VARCHAR(1000);

CREATE TABLE minor_inspection_equipment (
    id            SERIAL PRIMARY KEY,
    section_id    INTEGER      NOT NULL REFERENCES sections(id),
    technology    VARCHAR(20)  NOT NULL,
    source_code   VARCHAR(10)  NOT NULL,
    name          VARCHAR(200) NOT NULL,
    display_order INTEGER      NOT NULL,
    is_active     BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMP    NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMP    NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_minor_inspection_equipment_technology CHECK (technology IN ('3_PHASE', 'CONVENTIONAL')),
    CONSTRAINT chk_minor_inspection_equipment_source_code CHECK (source_code ~ '^[A-Z]{1,3}$'),
    CONSTRAINT chk_minor_inspection_equipment_name CHECK (btrim(name) <> ''),
    CONSTRAINT chk_minor_inspection_equipment_display_order CHECK (display_order > 0),
    CONSTRAINT uq_minor_inspection_equipment_code UNIQUE (section_id, technology, source_code),
    CONSTRAINT uq_minor_inspection_equipment_order UNIQUE (section_id, technology, display_order)
);

ALTER TABLE checksheet_templates
    ADD COLUMN minor_inspection_equipment_id INTEGER NULL REFERENCES minor_inspection_equipment(id);
ALTER TABLE checksheet_templates
    ADD CONSTRAINT chk_template_single_equipment_identity
    CHECK (minor_inspection_equipment_id IS NULL OR equipment_id IS NULL);
CREATE UNIQUE INDEX uq_template_active_minor_inspection_equipment
    ON checksheet_templates (minor_inspection_equipment_id)
    WHERE minor_inspection_equipment_id IS NOT NULL AND is_active IS TRUE;

CREATE TABLE minor_inspection_checkpoint (
    id                            SERIAL PRIMARY KEY,
    minor_inspection_equipment_id INTEGER     NOT NULL REFERENCES minor_inspection_equipment(id),
    template_field_id             INTEGER     NOT NULL REFERENCES template_fields(id),
    source_serial_no              VARCHAR(10) NOT NULL,
    source_schedule_label         VARCHAR(30) NOT NULL,
    source_page                   SMALLINT    NULL,
    display_order                 INTEGER     NOT NULL,
    is_active                     BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at                    TIMESTAMP   NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_minor_inspection_checkpoint_serial CHECK (btrim(source_serial_no) <> ''),
    CONSTRAINT chk_minor_inspection_checkpoint_label CHECK (btrim(source_schedule_label) <> ''),
    CONSTRAINT chk_minor_inspection_checkpoint_display_order CHECK (display_order > 0),
    CONSTRAINT uq_minor_inspection_checkpoint_field UNIQUE (template_field_id),
    CONSTRAINT uq_minor_inspection_checkpoint_order UNIQUE (minor_inspection_equipment_id, display_order)
);

CREATE TABLE minor_inspection_checkpoint_schedule (
    checkpoint_id    INTEGER     NOT NULL REFERENCES minor_inspection_checkpoint(id) ON DELETE CASCADE,
    schedule_variant VARCHAR(10) NOT NULL,
    CONSTRAINT chk_minor_inspection_checkpoint_schedule_variant
        CHECK (schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0')),
    CONSTRAINT pk_minor_inspection_checkpoint_schedule PRIMARY KEY (checkpoint_id, schedule_variant)
);
CREATE INDEX ix_minor_inspection_checkpoint_schedule_variant
    ON minor_inspection_checkpoint_schedule (schedule_variant, checkpoint_id);

ALTER TABLE checksheet_header
    ADD COLUMN minor_inspection_equipment_id INTEGER NULL REFERENCES minor_inspection_equipment(id);
-- IS NOT NULL guards: a CHECK passes on NULL, so each comparison is guarded to be genuinely FALSE.
ALTER TABLE checksheet_header
    ADD CONSTRAINT chk_checksheet_minor_inspection_identity
    CHECK (
        minor_inspection_equipment_id IS NULL
        OR (equipment_id IS NULL
            AND shed_visit_id IS NOT NULL
            AND schedule_family IS NOT NULL AND schedule_family = 'MINOR'
            AND workflow_stage_type IS NOT NULL AND workflow_stage_type = 'SCHEDULE_INSPECTION')
    );
CREATE UNIQUE INDEX uq_checksheet_minor_inspection_instance
    ON checksheet_header (shed_visit_id, workflow_stage_type, minor_inspection_equipment_id)
    WHERE minor_inspection_equipment_id IS NOT NULL;

CREATE TABLE minor_inspection_stage_configuration (
    technology                       VARCHAR(20) PRIMARY KEY,
    all_required_sections_configured BOOLEAN     NOT NULL DEFAULT FALSE,
    note                             TEXT        NULL,
    updated_at                       TIMESTAMP   NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_minor_inspection_stage_configuration_technology
        CHECK (technology IN ('3_PHASE', 'CONVENTIONAL'))
);

COMMIT;
