-- 079_m2hr_split_converter_rack_equipment.sql
--
-- M2-HR Minor Inspection: three equipment families become six independent slots, because each
-- locomotive physically carries TWO of each and the workshop must record them separately.
--
--     G  CENTRAL ELECTRONICS RACK      -> Central Electronics Rack-1   + NEW Central Electronics Rack-2
--     H  AUXILIARY CONVERTER 1, 2 & 3  -> Auxiliary Converter-1        + NEW Auxiliary Converter-2&3
--     I  TRACTION CONVERTER (SR)       -> Traction Converter-1 (SR)    + NEW Traction Converter-2 (SR)
--
-- 3_PHASE only. M2-HR CONVENTIONAL (migration 045, WAP-4) has none of these families.
--
-- ------------------------------------------------------------------------------------------------
-- WHY EACH NEW SLOT NEEDS ITS OWN TEMPLATE, rather than reusing the canonical one
-- ------------------------------------------------------------------------------------------------
-- checksheet_templates.minor_inspection_equipment_id is a SCALAR column: a template belongs to
-- exactly one equipment. There is no join table, so one template cannot serve two slots - reuse is
-- not a trade-off here, it is structurally impossible. Two further constraints confirm the shape:
--
--   uq_template_active_minor_inspection_performa  UNIQUE (minor_inspection_equipment_id,
--                                                 COALESCE(performa_variant,'')) WHERE is_active
--       one equipment may have SEVERAL performa variants, but one active template per variant.
--   minor_inspection_checkpoint -> (template_id, minor_inspection_equipment_id) composite FK
--       a checkpoint's template and equipment must agree, so cloned checkpoints must carry BOTH new
--       ids - a clone that kept the old equipment id would be rejected by the database.
--
-- The post-condition is therefore one frozen requirement per slot, each able to create its own
-- checksheet_header, which is what uq_checksheet_minor_inspection_instance
-- (shed_visit_id, workflow_stage_type, minor_inspection_equipment_id) already guarantees: two
-- distinct equipment ids are two distinct instances and cannot collide.
--
-- ------------------------------------------------------------------------------------------------
-- CLONED BY SELECT, NEVER HAND-TYPED
-- ------------------------------------------------------------------------------------------------
-- Every field, checkpoint, schedule row and applicability row for a new slot is INSERT ... SELECT
-- from its canonical sibling. Nothing is transcribed and no count is hard-coded, so this migration is
-- correct whatever the real per-slot numbers turn out to be. The post-conditions then compare each
-- pair with to_jsonb minus the identity keys, which catches a column this file forgot to copy - a
-- stronger check than comparing the columns it happens to name.
--
-- ------------------------------------------------------------------------------------------------
-- HISTORY IS NOT TOUCHED
-- ------------------------------------------------------------------------------------------------
-- The three existing equipment ids and their source_codes are PRESERVED - source_code is the stable
-- section-local identifier that seed and reference migrations resolve by, and it is immutable after
-- creation. Only `name` changes on them. No checksheet_header is moved, duplicated or rewritten, no
-- value, PDF or signature is touched, and no existing frozen work package gains a requirement:
-- Operations Dashboard freezes a package at Shed In and never re-resolves it, so the new slots reach
-- FUTURE visits only. Assertions at the end prove each of those.
--
-- HISTORICAL DISPLAY, stated plainly: display names are read LIVE, not snapshotted on
-- checksheet_header. A visit from last week will therefore show "Central Electronics Rack-1" where it
-- previously showed "CENTRAL ELECTRONICS RACK". The checksheet, its values and its signature are
-- unchanged - only the equipment's current name is rendered. Operations Dashboard's frozen
-- requirements DO carry minor_inspection_equipment_name_snapshot, so its Pending/history views keep
-- the old name for already-frozen visits. That asymmetry is pre-existing, not introduced here.
--
-- ------------------------------------------------------------------------------------------------
-- NEW SOURCE CODES
-- ------------------------------------------------------------------------------------------------
-- M2-HR's codes are the performa's printed letters A..T, and migration 030 marked them printed, so a
-- label reads "G - CENTRAL ELECTRONICS RACK". The performa prints ONE letter per family, so a second
-- slot has no printed letter of its own and cannot reuse 'G' (unique per section+technology).
--
-- The new codes are G2 / H2 / I2 with source_code_is_printed = FALSE: unambiguous about which printed
-- group each belongs to, while not claiming to be printed. The visible consequence is that a pair's
-- labels differ in form - "G - Central Electronics Rack-1" beside "Central Electronics Rack-2" - and
-- that is reported rather than hidden. Marking them printed would read better and be untrue.

BEGIN;

-- ====================================================================== pre-flight =============
DO $$
DECLARE
    v_section     INTEGER;
    v_families    INTEGER;
    v_existing    INTEGER;
    v_templates   INTEGER;
BEGIN
    SELECT id INTO v_section FROM sections WHERE code = 'M2-HR';
    IF v_section IS NULL THEN
        RAISE EXCEPTION 'section M2-HR not found';
    END IF;

    -- The three canonical slots must exist, be active, and have exactly one template each. A family
    -- with two active templates is an alternative-performa setup this migration does not handle, and
    -- guessing which one to clone would be worse than refusing.
    SELECT count(*) INTO v_families
      FROM minor_inspection_equipment e
     WHERE e.section_id = v_section AND e.technology = '3_PHASE'
       AND e.source_code IN ('G', 'H', 'I') AND e.is_active;
    IF v_families <> 3 THEN
        RAISE EXCEPTION
            'expected 3 active M2-HR/3_PHASE slots G, H, I - found %', v_families;
    END IF;

    -- e.technology IS THE FIX. Without it this counted 6 and the migration refused to run.
    --
    -- source_code is unique only within (section_id, technology) - uq_minor_inspection_equipment_code
    -- says so - and M2-HR genuinely reuses the printed letters G/H/I in BOTH technologies:
    --
    --     3_PHASE       G -> equipment 27, template 246 (MINSP-M2HR-3PH-G)
    --     CONVENTIONAL  G -> equipment 134, template 386 (MINSP-M2HR-CONV-G)
    --
    -- Every other predicate in this file was already scoped by technology; this one count was not,
    -- so it saw both technologies' templates, concluded that each family had two active performas,
    -- and refused. The letters are the same equipment NAME, not the same equipment.
    SELECT count(*) INTO v_templates
      FROM checksheet_templates t
      JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
     WHERE e.section_id = v_section AND e.technology = '3_PHASE'
       AND e.source_code IN ('G', 'H', 'I') AND t.is_active;
    IF v_templates <> 3 THEN
        RAISE EXCEPTION
            'expected exactly one active 3_PHASE template per family (3) - found %. An '
            'alternative-performa family needs a deliberate choice of which definition to clone.',
            v_templates;
    END IF;

    -- The resolved 3_PHASE targets must not overlap the CONVENTIONAL ones. Belt and braces over the
    -- technology filters above: if a future edit widened a predicate again, this aborts before any
    -- write instead of quietly renaming a WAP-4 performa.
    IF EXISTS (
        SELECT 1
          FROM minor_inspection_equipment target
          JOIN minor_inspection_equipment conv
            ON conv.section_id = target.section_id
           AND conv.source_code = target.source_code
           AND conv.technology <> target.technology
         WHERE target.section_id = v_section AND target.technology = '3_PHASE'
           AND target.source_code IN ('G', 'H', 'I')
           AND conv.id = target.id
    ) THEN
        RAISE EXCEPTION 'target resolution collided with another technology';
    END IF;

    -- RERUN REFUSAL. Explicit rather than idempotent: a second run would otherwise have to decide
    -- whether a partially-applied state is safe to continue from, and this migration renames rows.
    SELECT count(*) INTO v_existing
      FROM minor_inspection_equipment e
     WHERE e.section_id = v_section AND e.technology = '3_PHASE'
       AND e.source_code IN ('G2', 'H2', 'I2');
    IF v_existing <> 0 THEN
        RAISE EXCEPTION
            'migration 079 has already been applied: % of the new slots (G2/H2/I2) already exist',
            v_existing;
    END IF;
END $$;

-- CONVENTIONAL M2-HR, fingerprinted BEFORE anything is written and compared again at the end. This
-- is what turns "the predicates look correctly scoped" into "the Conventional rows are provably
-- unchanged" - the failure mode that actually occurred was a predicate that reached them.
-- Conventional CARDINALITY, captured before any write. The row-by-row snapshot below proves existing
-- rows were not modified; this proves none were ADDED. Together they need no pattern matching at all,
-- which is the point: two successive attempts at this migration failed on wildcard guards.
CREATE TEMPORARY TABLE _m2hr_conv_counts AS
SELECT (SELECT count(*) FROM minor_inspection_equipment e
          JOIN sections s ON s.id = e.section_id
         WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL')          AS equipment_count,
       (SELECT count(*) FROM checksheet_templates t
          JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
          JOIN sections s ON s.id = e.section_id
         WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL')          AS template_count;

CREATE TEMPORARY TABLE _m2hr_conv_before AS
SELECT e.id AS equipment_id,
       to_jsonb(e) AS equipment_row,
       (SELECT jsonb_agg(to_jsonb(t) ORDER BY t.id) FROM checksheet_templates t
         WHERE t.minor_inspection_equipment_id = e.id)                        AS templates,
       (SELECT jsonb_agg(to_jsonb(f) ORDER BY f.id) FROM template_fields f
          JOIN checksheet_templates t2 ON t2.id = f.template_id
         WHERE t2.minor_inspection_equipment_id = e.id)                       AS fields,
       (SELECT jsonb_agg(to_jsonb(c) ORDER BY c.id) FROM minor_inspection_checkpoint c
         WHERE c.minor_inspection_equipment_id = e.id)                        AS checkpoints,
       (SELECT jsonb_agg(to_jsonb(a) ORDER BY a.id) FROM checksheet_template_applicability a
          JOIN checksheet_templates t3 ON t3.id = a.template_id
         WHERE t3.minor_inspection_equipment_id = e.id)                       AS applicability
  FROM minor_inspection_equipment e
  JOIN sections s ON s.id = e.section_id
 WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL';

-- The canonical slots and their templates, resolved once. A TEMPORARY table (not pg_temp function
-- scope) so every later statement reads the same three rows.
CREATE TEMPORARY TABLE _m2hr_split (
    old_equipment_id  INTEGER NOT NULL,
    old_source_code   TEXT    NOT NULL,
    old_template_id   INTEGER NOT NULL,
    new_source_code   TEXT    NOT NULL,
    new_name          TEXT    NOT NULL,
    renamed_old_name  TEXT    NOT NULL,
    new_order         INTEGER NOT NULL,
    renamed_old_order INTEGER NOT NULL,
    new_equipment_id  INTEGER,
    new_template_id   INTEGER
) ON COMMIT DROP;

INSERT INTO _m2hr_split
    (old_equipment_id, old_source_code, old_template_id, new_source_code, new_name,
     renamed_old_name, new_order, renamed_old_order)
SELECT e.id, e.source_code, t.id, v.new_code, v.new_name, v.renamed, v.new_ord, v.old_ord
  FROM minor_inspection_equipment e
  JOIN sections s ON s.id = e.section_id
  JOIN checksheet_templates t
    ON t.minor_inspection_equipment_id = e.id AND t.is_active
  JOIN (VALUES
        -- Pairs sit adjacent, in the printed order G, H, I. Slot-1 keeps the printed letter.
        ('G', 'G2', 'Central Electronics Rack-2', 'Central Electronics Rack-1',  8,  7),
        ('H', 'H2', 'Auxiliary Converter-2&3',    'Auxiliary Converter-1',      10,  9),
        ('I', 'I2', 'Traction Converter-2 (SR)',  'Traction Converter-1 (SR)',  12, 11)
       ) AS v(old_code, new_code, new_name, renamed, new_ord, old_ord)
    ON v.old_code = e.source_code
 WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE';

DO $$
DECLARE v_n INTEGER;
BEGIN
    SELECT count(*) INTO v_n FROM _m2hr_split;
    IF v_n <> 3 THEN
        RAISE EXCEPTION 'expected to resolve 3 families, resolved %', v_n;
    END IF;
END $$;

-- ============================================================ 1. display_order, STAGED ==========
-- uq_minor_inspection_equipment_order is UNIQUE (section_id, technology, display_order) and is NOT
-- deferrable. Inserting a slot after G, H and I shifts everything from position 10 down, and
-- assigning final positions one row at a time walks straight into rows that have not moved yet.
--
-- Migration 077 failed in production for exactly this reason. Every row is therefore pushed past an
-- offset that exceeds any real display_order, and only then given its final position.
UPDATE minor_inspection_equipment e
   SET display_order = e.display_order + 1000000
  FROM sections s
 WHERE s.id = e.section_id AND s.code = 'M2-HR' AND e.technology = '3_PHASE';

-- Finals: 1..6 unchanged, G stays 7, H -> 9, I -> 11, and everything that was 10..20 shifts +3 to
-- make room for the three new slots at 8, 10 and 12.
UPDATE minor_inspection_equipment e
   SET display_order = CASE
         WHEN e.source_code = 'G' THEN 7
         WHEN e.source_code = 'H' THEN 9
         WHEN e.source_code = 'I' THEN 11
         WHEN (e.display_order - 1000000) <= 6 THEN e.display_order - 1000000
         ELSE (e.display_order - 1000000) + 3
       END
  FROM sections s
 WHERE s.id = e.section_id AND s.code = 'M2-HR' AND e.technology = '3_PHASE';

-- ======================================================== 2. rename the canonical slots =========
-- `name` only. id and source_code are untouched: they are what history and the seed migrations
-- resolve by.
UPDATE minor_inspection_equipment e
   SET name = sp.renamed_old_name, updated_at = now()
  FROM _m2hr_split sp
 WHERE e.id = sp.old_equipment_id;

-- ============================================================= 3. the new equipment rows ========
INSERT INTO minor_inspection_equipment
    (section_id, technology, source_code, source_code_is_printed, name, display_order, is_active,
     loco_models)
SELECT e.section_id, e.technology, sp.new_source_code,
       -- FALSE: the performa prints one letter per family, so a second slot has no printed code.
       FALSE,
       sp.new_name, sp.new_order, e.is_active,
       -- Model scope copied from the canonical slot: the two positions are on the same locomotives.
       e.loco_models
  FROM _m2hr_split sp
  JOIN minor_inspection_equipment e ON e.id = sp.old_equipment_id;

UPDATE _m2hr_split sp
   SET new_equipment_id = e.id
  FROM minor_inspection_equipment e
  JOIN sections s ON s.id = e.section_id
 WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE' AND e.source_code = sp.new_source_code;

-- ================================================================ 4. clone the templates ========
INSERT INTO checksheet_templates
    (template_code, version, equipment_id, section_id, technology, maintenance_type, template_name,
     description, is_active, minor_inspection_equipment_id, minor_inspection_performa_variant)
SELECT 'MINSP-M2HR-3PH-' || sp.new_source_code, t.version, t.equipment_id, t.section_id,
       t.technology, t.maintenance_type,
       -- The same naming pattern migration 029 established.
       'M2-HR Minor Inspection - ' || sp.new_source_code || ' - ' || sp.new_name,
       t.description, t.is_active, sp.new_equipment_id, t.minor_inspection_performa_variant
  FROM _m2hr_split sp
  JOIN checksheet_templates t ON t.id = sp.old_template_id;

UPDATE _m2hr_split sp
   SET new_template_id = t.id
  FROM checksheet_templates t
 WHERE t.minor_inspection_equipment_id = sp.new_equipment_id;

-- ===================================================================== 5. clone the fields ======
-- Every column except id and template_id. field_key is reused deliberately: it is unique per
-- template, not globally, and keeping it identical is what makes the two definitions comparable.
INSERT INTO template_fields
    (template_id, field_key, field_label, field_type, display_order, required, unit, default_value,
     options, help_text, is_active, min_value, max_value, decimal_precision, standard_value,
     authority_reference, parent_field_id, page_number, is_deleted, deleted_at, validation_rule,
     validation_threshold, negative_values, loco_models, required_for_loco_models)
SELECT sp.new_template_id, f.field_key, f.field_label, f.field_type, f.display_order, f.required,
       f.unit, f.default_value, f.options, f.help_text, f.is_active, f.min_value, f.max_value,
       f.decimal_precision, f.standard_value, f.authority_reference,
       -- parent_field_id would point at the OLD template's row. Remapped below; NULL here so the
       -- insert cannot create a cross-template parent, which would be a silent structural error.
       NULL,
       f.page_number, f.is_deleted, f.deleted_at, f.validation_rule, f.validation_threshold,
       f.negative_values, f.loco_models, f.required_for_loco_models
  FROM _m2hr_split sp
  JOIN template_fields f ON f.template_id = sp.old_template_id;

-- Re-point nested fields at their clone's own parent, matched by field_key within the new template.
UPDATE template_fields child
   SET parent_field_id = new_parent.id
  FROM _m2hr_split sp
  JOIN template_fields old_child ON old_child.template_id = sp.old_template_id
  JOIN template_fields old_parent ON old_parent.id = old_child.parent_field_id
  JOIN template_fields new_parent
    ON new_parent.template_id = sp.new_template_id AND new_parent.field_key = old_parent.field_key
 WHERE child.template_id = sp.new_template_id
   AND child.field_key = old_child.field_key;

-- ================================================================ 6. clone the checkpoints ======
-- Carries BOTH new ids: the composite FK (template_id, minor_inspection_equipment_id) ->
-- checksheet_templates requires them to agree, so a clone keeping the old equipment id is rejected.
INSERT INTO minor_inspection_checkpoint
    (minor_inspection_equipment_id, template_field_id, template_id, source_serial_no,
     source_schedule_label, source_page, display_order, is_active)
SELECT sp.new_equipment_id, new_f.id, sp.new_template_id, c.source_serial_no,
       c.source_schedule_label, c.source_page, c.display_order, c.is_active
  FROM _m2hr_split sp
  JOIN minor_inspection_checkpoint c ON c.template_id = sp.old_template_id
  JOIN template_fields old_f ON old_f.id = c.template_field_id
  JOIN template_fields new_f
    ON new_f.template_id = sp.new_template_id AND new_f.field_key = old_f.field_key;

INSERT INTO minor_inspection_checkpoint_schedule (checkpoint_id, schedule_variant)
SELECT new_c.id, cs.schedule_variant
  FROM _m2hr_split sp
  JOIN minor_inspection_checkpoint old_c ON old_c.template_id = sp.old_template_id
  JOIN minor_inspection_checkpoint_schedule cs ON cs.checkpoint_id = old_c.id
  JOIN template_fields old_f ON old_f.id = old_c.template_field_id
  JOIN template_fields new_f
    ON new_f.template_id = sp.new_template_id AND new_f.field_key = old_f.field_key
  JOIN minor_inspection_checkpoint new_c
    ON new_c.template_id = sp.new_template_id AND new_c.template_field_id = new_f.id;

-- ======================================================= 7. clone instance fields (if any) ======
INSERT INTO minor_inspection_instance_field
    (template_id, template_field_id, source_group_label, source_prompt, source_page, display_order)
SELECT sp.new_template_id, new_f.id, i.source_group_label, i.source_prompt, i.source_page,
       i.display_order
  FROM _m2hr_split sp
  JOIN minor_inspection_instance_field i ON i.template_id = sp.old_template_id
  JOIN template_fields old_f ON old_f.id = i.template_field_id
  JOIN template_fields new_f
    ON new_f.template_id = sp.new_template_id AND new_f.field_key = old_f.field_key;

-- ==================================================== 8. clone schedule applicability ===========
-- This is what puts the new slot into FUTURE work packages. Existing frozen packages are untouched:
-- Operations Dashboard snapshots a package at Shed In and never re-resolves it.
INSERT INTO checksheet_template_applicability
    (template_id, schedule_family, schedule_variant, workflow_stage_type, is_required, is_active)
SELECT sp.new_template_id, a.schedule_family, a.schedule_variant, a.workflow_stage_type,
       a.is_required, a.is_active
  FROM _m2hr_split sp
  JOIN checksheet_template_applicability a ON a.template_id = sp.old_template_id;

-- ====================================================================== post-conditions ========
-- Executable, inside the same transaction, so a failure rolls the whole thing back rather than
-- shipping. Each one states a promise made above.
DO $$
DECLARE
    v_section   INTEGER;
    v_slots     INTEGER;
    v_dupes     INTEGER;
    r           RECORD;
    v_old_json  JSONB;
    v_new_json  JSONB;
BEGIN
    SELECT id INTO v_section FROM sections WHERE code = 'M2-HR';

    -- 1. SIX slots across the three families, and only three rows added in total.
    SELECT count(*) INTO v_slots
      FROM minor_inspection_equipment e
     WHERE e.section_id = v_section AND e.technology = '3_PHASE'
       AND e.source_code IN ('G', 'G2', 'H', 'H2', 'I', 'I2');
    IF v_slots <> 6 THEN
        RAISE EXCEPTION 'expected 6 slots across the three families, found %', v_slots;
    END IF;

    -- 2. The canonical slots kept their identity. Renaming must not have touched source_code.
    IF EXISTS (
        SELECT 1 FROM minor_inspection_equipment e
         WHERE e.section_id = v_section AND e.technology = '3_PHASE'
           AND e.source_code = 'G' AND e.name <> 'Central Electronics Rack-1'
    ) OR EXISTS (
        SELECT 1 FROM minor_inspection_equipment e
         WHERE e.section_id = v_section AND e.technology = '3_PHASE'
           AND e.source_code = 'H' AND e.name <> 'Auxiliary Converter-1'
    ) OR EXISTS (
        SELECT 1 FROM minor_inspection_equipment e
         WHERE e.section_id = v_section AND e.technology = '3_PHASE'
           AND e.source_code = 'I' AND e.name <> 'Traction Converter-1 (SR)'
    ) THEN
        RAISE EXCEPTION 'a canonical slot was not renamed as intended';
    END IF;

    -- 3. display_order is unique and contiguous, and nothing is left staged.
    SELECT count(*) INTO v_dupes FROM (
        SELECT e.display_order FROM minor_inspection_equipment e
         WHERE e.section_id = v_section AND e.technology = '3_PHASE'
         GROUP BY e.display_order HAVING count(*) > 1
    ) d;
    IF v_dupes <> 0 THEN
        RAISE EXCEPTION 'display_order has % duplicate position(s) in M2-HR/3_PHASE', v_dupes;
    END IF;
    IF EXISTS (
        SELECT 1 FROM minor_inspection_equipment e
         WHERE e.section_id = v_section AND e.technology = '3_PHASE'
           AND e.display_order >= 1000000
    ) THEN
        RAISE EXCEPTION 'a staged display_order survived - the two-phase reorder did not complete';
    END IF;

    -- 4. The pairs are adjacent, in the intended order.
    IF (SELECT array_agg(e.source_code::text ORDER BY e.display_order)
          FROM minor_inspection_equipment e
         WHERE e.section_id = v_section AND e.technology = '3_PHASE'
           AND e.source_code IN ('G','G2','H','H2','I','I2'))
       IS DISTINCT FROM ARRAY['G','G2','H','H2','I','I2'] THEN
        RAISE EXCEPTION 'the six slots are not in the intended adjacent order';
    END IF;

    -- 5. EACH PAIR IS IDENTICAL IN DEFINITION. Compared with to_jsonb minus the identity keys, so a
    --    column this migration forgot to clone is caught - stronger than comparing the columns it
    --    happens to name.
    FOR r IN
        SELECT sp.old_template_id, sp.new_template_id, sp.old_source_code, sp.new_source_code
          FROM _m2hr_split sp
    LOOP
        SELECT jsonb_agg(x ORDER BY x->>'field_key') INTO v_old_json
          FROM (SELECT to_jsonb(f) - 'id' - 'template_id' - 'parent_field_id' AS x
                  FROM template_fields f WHERE f.template_id = r.old_template_id) q;
        SELECT jsonb_agg(x ORDER BY x->>'field_key') INTO v_new_json
          FROM (SELECT to_jsonb(f) - 'id' - 'template_id' - 'parent_field_id' AS x
                  FROM template_fields f WHERE f.template_id = r.new_template_id) q;
        IF v_old_json IS DISTINCT FROM v_new_json THEN
            RAISE EXCEPTION 'template_fields differ between % and %', r.old_source_code, r.new_source_code;
        END IF;

        SELECT jsonb_agg(x ORDER BY x->>'display_order') INTO v_old_json
          FROM (SELECT to_jsonb(c) - 'id' - 'template_id' - 'template_field_id'
                       - 'minor_inspection_equipment_id' - 'created_at' AS x
                  FROM minor_inspection_checkpoint c WHERE c.template_id = r.old_template_id) q;
        SELECT jsonb_agg(x ORDER BY x->>'display_order') INTO v_new_json
          FROM (SELECT to_jsonb(c) - 'id' - 'template_id' - 'template_field_id'
                       - 'minor_inspection_equipment_id' - 'created_at' AS x
                  FROM minor_inspection_checkpoint c WHERE c.template_id = r.new_template_id) q;
        IF v_old_json IS DISTINCT FROM v_new_json THEN
            RAISE EXCEPTION 'checkpoints differ between % and %', r.old_source_code, r.new_source_code;
        END IF;

        -- Schedule membership per checkpoint, keyed by the checkpoint's own display_order.
        SELECT jsonb_agg(x ORDER BY x->>'display_order') INTO v_old_json
          FROM (SELECT jsonb_build_object(
                         'display_order', c.display_order,
                         'variants', (SELECT array_agg(cs.schedule_variant ORDER BY cs.schedule_variant)
                                        FROM minor_inspection_checkpoint_schedule cs
                                       WHERE cs.checkpoint_id = c.id)) AS x
                  FROM minor_inspection_checkpoint c WHERE c.template_id = r.old_template_id) q;
        SELECT jsonb_agg(x ORDER BY x->>'display_order') INTO v_new_json
          FROM (SELECT jsonb_build_object(
                         'display_order', c.display_order,
                         'variants', (SELECT array_agg(cs.schedule_variant ORDER BY cs.schedule_variant)
                                        FROM minor_inspection_checkpoint_schedule cs
                                       WHERE cs.checkpoint_id = c.id)) AS x
                  FROM minor_inspection_checkpoint c WHERE c.template_id = r.new_template_id) q;
        IF v_old_json IS DISTINCT FROM v_new_json THEN
            RAISE EXCEPTION 'checkpoint schedules differ between % and %',
                r.old_source_code, r.new_source_code;
        END IF;

        SELECT jsonb_agg(x ORDER BY x->>'schedule_variant', x->>'workflow_stage_type') INTO v_old_json
          FROM (SELECT to_jsonb(a) - 'id' - 'template_id' - 'created_at' - 'updated_at' AS x
                  FROM checksheet_template_applicability a WHERE a.template_id = r.old_template_id) q;
        SELECT jsonb_agg(x ORDER BY x->>'schedule_variant', x->>'workflow_stage_type') INTO v_new_json
          FROM (SELECT to_jsonb(a) - 'id' - 'template_id' - 'created_at' - 'updated_at' AS x
                  FROM checksheet_template_applicability a WHERE a.template_id = r.new_template_id) q;
        IF v_old_json IS DISTINCT FROM v_new_json THEN
            RAISE EXCEPTION 'applicability differs between % and %',
                r.old_source_code, r.new_source_code;
        END IF;
    END LOOP;

    -- 6. NO HISTORY MOVED. Not one checksheet_header may point at a new slot: the new equipment did
    --    not exist when any existing checksheet was created, so a row here would mean history was
    --    rewritten.
    IF EXISTS (
        SELECT 1 FROM checksheet_header ch
          JOIN _m2hr_split sp ON sp.new_equipment_id = ch.minor_inspection_equipment_id
    ) THEN
        RAISE EXCEPTION 'a checksheet was attached to a newly created slot - history was rewritten';
    END IF;

    -- 7. Each new slot has exactly one template, and the pair has two DISTINCT template ids - which
    --    is what makes two independent requirement identities and two independent checksheets.
    IF EXISTS (SELECT 1 FROM _m2hr_split sp WHERE sp.new_template_id IS NULL
                                               OR sp.new_equipment_id IS NULL) THEN
        RAISE EXCEPTION 'a new slot did not receive an equipment id and a template id';
    END IF;
    IF EXISTS (SELECT 1 FROM _m2hr_split sp WHERE sp.new_template_id = sp.old_template_id
                                               OR sp.new_equipment_id = sp.old_equipment_id) THEN
        RAISE EXCEPTION 'a new slot reused the canonical identity';
    END IF;

    -- 8. CONVENTIONAL M2-HR IS BYTE-FOR-BYTE UNCHANGED. Compared against the snapshot taken before
    --    any write, row by row and column by column via to_jsonb - equipment, templates, fields,
    --    checkpoints and applicability. This is the assertion the failed run would have needed: the
    --    bug was a predicate that reached these rows, so a comment claiming correct scope is not
    --    enough.
    FOR r IN
        SELECT b.equipment_id, b.equipment_row, b.templates, b.fields, b.checkpoints,
               b.applicability
          FROM _m2hr_conv_before b
    LOOP
        IF r.equipment_row IS DISTINCT FROM (
               SELECT to_jsonb(e) FROM minor_inspection_equipment e WHERE e.id = r.equipment_id)
        THEN
            RAISE EXCEPTION
                'CONVENTIONAL equipment % was modified - this migration is 3_PHASE only',
                r.equipment_id;
        END IF;
        IF r.templates IS DISTINCT FROM (
               SELECT jsonb_agg(to_jsonb(t) ORDER BY t.id) FROM checksheet_templates t
                WHERE t.minor_inspection_equipment_id = r.equipment_id)
        THEN
            RAISE EXCEPTION
                'a CONVENTIONAL template of equipment % was modified', r.equipment_id;
        END IF;
        IF r.fields IS DISTINCT FROM (
               SELECT jsonb_agg(to_jsonb(f) ORDER BY f.id) FROM template_fields f
                 JOIN checksheet_templates t2 ON t2.id = f.template_id
                WHERE t2.minor_inspection_equipment_id = r.equipment_id)
        THEN
            RAISE EXCEPTION 'CONVENTIONAL template_fields of equipment % were modified',
                r.equipment_id;
        END IF;
        IF r.checkpoints IS DISTINCT FROM (
               SELECT jsonb_agg(to_jsonb(c) ORDER BY c.id) FROM minor_inspection_checkpoint c
                WHERE c.minor_inspection_equipment_id = r.equipment_id)
        THEN
            RAISE EXCEPTION 'CONVENTIONAL checkpoints of equipment % were modified',
                r.equipment_id;
        END IF;
        IF r.applicability IS DISTINCT FROM (
               SELECT jsonb_agg(to_jsonb(a) ORDER BY a.id)
                 FROM checksheet_template_applicability a
                 JOIN checksheet_templates t3 ON t3.id = a.template_id
                WHERE t3.minor_inspection_equipment_id = r.equipment_id)
        THEN
            RAISE EXCEPTION 'CONVENTIONAL applicability of equipment % was modified',
                r.equipment_id;
        END IF;
    END LOOP;

    -- 9. No CONVENTIONAL row carries one of THIS migration's three new identities.
    --
    -- ENUMERATED EXACTLY, never pattern-matched. The previous version of this guard asked whether a
    -- Conventional name looked "split-like":
    --
    --     e.name ~ '-[12](\s|$|&)'
    --
    -- and M2-HR CONVENTIONAL legitimately contains 'TK-2 Resistance' (source_code A, the first row
    -- migration 045 seeds). '-2' followed by a space matched, so the migration aborted on a row it
    -- was written to protect. A guard against collateral damage caused it.
    --
    -- The only identities this migration can introduce are the three below. Anything else under
    -- CONVENTIONAL is somebody else's equipment and none of this migration's business.
    IF EXISTS (
        SELECT 1 FROM minor_inspection_equipment e
          JOIN sections s2 ON s2.id = e.section_id
         WHERE s2.code = 'M2-HR' AND e.technology = 'CONVENTIONAL'
           AND (
                e.source_code IN ('G2', 'H2', 'I2')
             OR e.name IN ('Central Electronics Rack-2',
                           'Auxiliary Converter-2&3',
                           'Traction Converter-2 (SR)')
           )
    ) THEN
        RAISE EXCEPTION
            'a CONVENTIONAL slot carries one of this migration''s new 3_PHASE identities';
    END IF;

    -- 10. Exactly three new 3_PHASE templates, by exact code.
    IF (SELECT count(*) FROM checksheet_templates
         WHERE template_code IN ('MINSP-M2HR-3PH-G2', 'MINSP-M2HR-3PH-H2',
                                 'MINSP-M2HR-3PH-I2')) <> 3 THEN
        RAISE EXCEPTION 'expected exactly 3 new 3_PHASE templates';
    END IF;

    -- 11. CONVENTIONAL CARDINALITY IS UNCHANGED - nothing added, nothing removed.
    --
    -- This replaces a `template_code LIKE 'MINSP-M2HR-CONV-%2'` test, which was the same wildcard
    -- mistake as the one above and merely had not bitten yet: no Conventional code ends in 2 today,
    -- but a variant-aware code such as MINSP-M2HR-CONV-I-V2 would have tripped it. Comparing counts
    -- against the pre-write snapshot needs no pattern and cannot false-positive on a legitimate name.
    IF (SELECT count(*) FROM minor_inspection_equipment e
          JOIN sections s3 ON s3.id = e.section_id
         WHERE s3.code = 'M2-HR' AND e.technology = 'CONVENTIONAL')
       <> (SELECT equipment_count FROM _m2hr_conv_counts) THEN
        RAISE EXCEPTION
            'the number of CONVENTIONAL M2-HR equipment rows changed - expected %, found %',
            (SELECT equipment_count FROM _m2hr_conv_counts),
            (SELECT count(*) FROM minor_inspection_equipment e
               JOIN sections s3 ON s3.id = e.section_id
              WHERE s3.code = 'M2-HR' AND e.technology = 'CONVENTIONAL');
    END IF;
    IF (SELECT count(*) FROM checksheet_templates t
          JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
          JOIN sections s4 ON s4.id = e.section_id
         WHERE s4.code = 'M2-HR' AND e.technology = 'CONVENTIONAL')
       <> (SELECT template_count FROM _m2hr_conv_counts) THEN
        RAISE EXCEPTION 'the number of CONVENTIONAL M2-HR templates changed';
    END IF;

    RAISE NOTICE
        'migration 079: M2-HR 3_PHASE now has 6 slots across 3 families; pair definitions identical; '
        'display_order unique and adjacent; no checksheet history touched; CONVENTIONAL M2-HR '
        'verified unchanged';
END $$;

COMMIT;
