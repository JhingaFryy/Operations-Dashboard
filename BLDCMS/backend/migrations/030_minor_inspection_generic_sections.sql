-- 030_minor_inspection_generic_sections.sql
--
-- Generalizes the Minor Inspection directory (migration 028) beyond the M2-HR performa it was first
-- built for. Found while adding M1-HR: 028 encoded several M2-HR-only assumptions. Schema only; no
-- M1-HR content here (see 031). Every existing M2-HR row stays valid and keeps its meaning.
--
-- 1. source_code: M2-HR prints letters (A..T); M1-HR prints no codes at all. Widened from
--    ^[A-Z]{1,3}$ / VARCHAR(10) to a stable section-local identifier ^[A-Z][A-Z0-9_]{0,39}$ /
--    VARCHAR(40) (e.g. HB_CUBICLE_1). Still unique within (section, technology).
-- 2. source_code_is_printed: TRUE when the code is printed on the performa (M2-HR "A"), FALSE when
--    it is a synthetic identifier. Display labels show "A - VCD" only for printed codes, otherwise
--    just the equipment name - nothing downstream has to guess from the code's shape.
-- 3. Alternative performas per equipment: an equipment may have several active templates, each
--    distinguished by checksheet_templates.minor_inspection_performa_variant (e.g. the FTRTIL LX3600
--    vs Schunk WBL 85 HR pantograph performas). One instance per (visit, stage, equipment) still
--    applies (uq_checksheet_minor_inspection_instance, unchanged) - so one performa per visit.
-- 4. Checkpoints belong to a TEMPLATE (performa): minor_inspection_checkpoint.template_id, backfilled
--    for M2-HR, with order unique per template. Composite foreign keys make it impossible for a
--    checkpoint's field to belong to another template, or its template to another equipment.
-- 5. Source rows without a printed Sr. No. (and group headings without a printed Sch.) are real:
--    source_serial_no and source_schedule_label become nullable (NULL = not printed), never blank.

BEGIN;

DO $$
BEGIN
  IF (SELECT count(*) FROM minor_inspection_equipment) <> 20
     OR (SELECT count(*) FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id WHERE s.code = 'M2-HR') <> 20 THEN
    RAISE EXCEPTION 'unexpected minor_inspection_equipment state; expected exactly the 20 M2-HR rows';
  END IF;
  IF (SELECT count(*) FROM minor_inspection_checkpoint) <> 63 THEN
    RAISE EXCEPTION 'unexpected minor_inspection_checkpoint count; expected 63';
  END IF;
END $$;

-- 1 + 2 ------------------------------------------------------------------------------------------
ALTER TABLE minor_inspection_equipment DROP CONSTRAINT chk_minor_inspection_equipment_source_code;
ALTER TABLE minor_inspection_equipment ALTER COLUMN source_code TYPE VARCHAR(40);
ALTER TABLE minor_inspection_equipment
    ADD CONSTRAINT chk_minor_inspection_equipment_source_code CHECK (source_code ~ '^[A-Z][A-Z0-9_]{0,39}$');
ALTER TABLE minor_inspection_equipment
    ADD COLUMN source_code_is_printed BOOLEAN NOT NULL DEFAULT FALSE;
UPDATE minor_inspection_equipment e SET source_code_is_printed = TRUE
  FROM sections s WHERE s.id = e.section_id AND s.code = 'M2-HR' AND e.technology = '3_PHASE';

-- 3 ----------------------------------------------------------------------------------------------
ALTER TABLE checksheet_templates ADD COLUMN minor_inspection_performa_variant VARCHAR(80) NULL;
ALTER TABLE checksheet_templates
    ADD CONSTRAINT chk_template_performa_variant
    CHECK (minor_inspection_performa_variant IS NULL
           OR (minor_inspection_equipment_id IS NOT NULL AND btrim(minor_inspection_performa_variant) <> ''));
DROP INDEX uq_template_active_minor_inspection_equipment;
CREATE UNIQUE INDEX uq_template_active_minor_inspection_performa
    ON checksheet_templates (minor_inspection_equipment_id, COALESCE(minor_inspection_performa_variant, ''))
    WHERE minor_inspection_equipment_id IS NOT NULL AND is_active IS TRUE;
ALTER TABLE checksheet_templates
    ADD CONSTRAINT uq_template_id_minor_inspection_equipment UNIQUE (id, minor_inspection_equipment_id);

-- 4 ----------------------------------------------------------------------------------------------
ALTER TABLE template_fields ADD CONSTRAINT uq_template_field_id_template UNIQUE (id, template_id);
ALTER TABLE minor_inspection_checkpoint ADD COLUMN template_id INTEGER NULL;
UPDATE minor_inspection_checkpoint c SET template_id = f.template_id FROM template_fields f WHERE f.id = c.template_field_id;
ALTER TABLE minor_inspection_checkpoint ALTER COLUMN template_id SET NOT NULL;
ALTER TABLE minor_inspection_checkpoint
    ADD CONSTRAINT fk_minor_inspection_checkpoint_field_template
    FOREIGN KEY (template_field_id, template_id) REFERENCES template_fields (id, template_id);
ALTER TABLE minor_inspection_checkpoint
    ADD CONSTRAINT fk_minor_inspection_checkpoint_template_equipment
    FOREIGN KEY (template_id, minor_inspection_equipment_id) REFERENCES checksheet_templates (id, minor_inspection_equipment_id);
ALTER TABLE minor_inspection_checkpoint DROP CONSTRAINT uq_minor_inspection_checkpoint_order;
ALTER TABLE minor_inspection_checkpoint
    ADD CONSTRAINT uq_minor_inspection_checkpoint_order UNIQUE (template_id, display_order);

-- 5 ----------------------------------------------------------------------------------------------
ALTER TABLE minor_inspection_checkpoint ALTER COLUMN source_serial_no DROP NOT NULL;
ALTER TABLE minor_inspection_checkpoint ALTER COLUMN source_schedule_label DROP NOT NULL;
ALTER TABLE minor_inspection_checkpoint DROP CONSTRAINT chk_minor_inspection_checkpoint_serial;
ALTER TABLE minor_inspection_checkpoint DROP CONSTRAINT chk_minor_inspection_checkpoint_label;
ALTER TABLE minor_inspection_checkpoint
    ADD CONSTRAINT chk_minor_inspection_checkpoint_serial CHECK (source_serial_no IS NULL OR btrim(source_serial_no) <> '');
ALTER TABLE minor_inspection_checkpoint
    ADD CONSTRAINT chk_minor_inspection_checkpoint_label CHECK (source_schedule_label IS NULL OR btrim(source_schedule_label) <> '');

DO $$
BEGIN
  IF (SELECT count(*) FROM minor_inspection_equipment WHERE source_code_is_printed) <> 20 THEN
    RAISE EXCEPTION 'M2-HR printed-code backfill did not cover 20 rows';
  END IF;
  IF (SELECT count(*) FROM minor_inspection_checkpoint c JOIN checksheet_templates t ON t.id = c.template_id
       WHERE t.minor_inspection_equipment_id = c.minor_inspection_equipment_id) <> 63 THEN
    RAISE EXCEPTION 'checkpoint template backfill inconsistent';
  END IF;
END $$;

COMMIT;
