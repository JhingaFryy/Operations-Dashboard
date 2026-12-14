-- 036_major_duplicate_equipment_slots.sql
--
-- MAJOR (IOH/TOH) ONLY. Gives the equipments below one Major requirement per physical slot, each
-- with its own template, so every slot resolves as its own Pattern A work item and gets its own
-- checksheet instance (identity: visit + section + equipment + template + maintenance_type).
-- Scope (user decisions, 2026-09-17) - only families whose content is genuinely one performa:
--   M2-HR / 3-Phase : Traction Converter-1/-2, VCU-1/-2, Auxiliary Converter-1/-2&3 (ONE equipment)
--   M1-HR           : Pantograph-1/-2 for 3-Phase, and separately for Conventional
--   * The existing equipment becomes slot 1 (renamed only); its template, checksheet history and the
--     requirements frozen into open visits stay attached to it. Slot 2 is a new equipment with a new
--     template that is a field-for-field copy of slot 1's template.
--   * HB/SB are NOT part of this migration. Legacy template 139 "HB & SB Panel", its fields, its
--     equipment and its checksheet history are left exactly as they are (verified below); HB-1/-2
--     and SB-1/-2 will come from the authoritative paper performa in a separate migration.
--   * Deploy only when no open Major visit's frozen package references these templates.
--
-- Every copied field is copied FROM THE DATABASE by this script (never retyped), preserving
-- field_key, label, type, order, required flag, grouping (parent links re-pointed inside the new
-- template), standards, references, validation metadata, page and active/deleted flags.
-- No DELETE, no sequence reset, no change to any other template, to checksheet history or to Minor
-- data. Aborts (nothing written) if the source data is not exactly as audited or the change is
-- already present, and verifies its own result - including field-by-field equality of every copy
-- with its source - before COMMIT. Major has no checksheet_template_applicability rows (the resolver
-- uses section_equipment_map + template technology), so IOH and TOH both resolve every new slot.

BEGIN;

-- ------------------------------------------------------------------------------ the plan --

-- One row per pair: the existing (slot 1) equipment/template and the new slot 2.
CREATE TEMP TABLE _pair (
    pair_order int, source_template_id int, source_template_code text, source_equipment_id int,
    source_equipment_name text, technology text, section_name text, map_technology text, total_fields int,
    slot1_name text, new_equipment_code text, new_equipment_name text, new_template_code text
) ON COMMIT DROP;
INSERT INTO _pair VALUES
    (1, 163, 'M2HR_SR',  163, 'Traction Converter',   '3_PHASE',      'M2-HR', '3-Phase',      22,
        'Traction Converter-1',  'SR-2',      'Traction Converter-2',    'M2HR_SR_2'),
    (2, 161, 'M2HR_VCU', 161, 'Vehical Control Unit', '3_PHASE',      'M2-HR', '3-Phase',      28,
        'VCU-1',                 'VCU-2',     'VCU-2',                   'M2HR_VCU_2'),
    (3, 162, 'M2HR_BUR', 162, 'Auxiliary Converter',  '3_PHASE',      'M2-HR', '3-Phase',      52,
        'Auxiliary Converter-1', 'BUR-2&3',   'Auxiliary Converter-2&3', 'M2HR_BUR_2_3'),
    (4, 131, '126',      130, 'HR Pantograph',        '3_PHASE',      'M1-HR', '3-Phase',      74,
        'Pantograph-1',          'HRPT-2',    'Pantograph-2',            'M1HR_HRPT_2'),
    (5, 130, '125',      140, 'Pantograph',           'CONVENTIONAL', 'M1-HR', 'Conventional', 62,
        'Pantograph-1',          'PT-2_Conv', 'Pantograph-2',            'M1HR_PT_CONV_2');

-- ------------------------------------------------------------------------------ baseline --

CREATE TEMP TABLE _baseline ON COMMIT DROP AS SELECT
    (SELECT count(*) FROM equipment) AS equipment,
    (SELECT count(*) FROM section_equipment_map) AS mappings,
    (SELECT count(*) FROM checksheet_templates) AS templates,
    (SELECT count(*) FROM template_fields) AS fields,
    (SELECT max(id) FROM template_fields) AS max_field_id,
    (SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) FROM checksheet_templates t) AS all_templates,
    (SELECT md5(string_agg(f::text, '|' ORDER BY f.id)) FROM template_fields f) AS all_fields,
    (SELECT md5(string_agg(m::text, '|' ORDER BY m.id)) FROM section_equipment_map m) AS all_mappings,
    (SELECT md5(string_agg(row(e.id, e.equipment_code, e.is_active, e.created_at)::text, '|' ORDER BY e.id)) FROM equipment e) AS equipment_except_names,
    (SELECT md5(string_agg(e::text, '|' ORDER BY e.id)) FROM equipment e WHERE e.id NOT IN (SELECT source_equipment_id FROM _pair)) AS other_equipment,
    (SELECT md5(t::text) FROM checksheet_templates t WHERE t.id = 139) AS legacy_139_template,
    (SELECT md5(string_agg(f::text, '|' ORDER BY f.id)) FROM template_fields f WHERE f.template_id = 139) AS legacy_139_fields,
    (SELECT md5(e::text) FROM equipment e WHERE e.id = 139) AS legacy_139_equipment,
    (SELECT md5(coalesce(string_agg(h::text, '|' ORDER BY h.id), '')) FROM checksheet_header h) AS headers,
    (SELECT md5(coalesce(string_agg(v::text, '|' ORDER BY v.id), '')) FROM checksheet_value v) AS checksheet_values,
    (SELECT md5(coalesce(string_agg(d::text, '|' ORDER BY d.id), '')) FROM digital_signatures d) AS signatures,
    (SELECT md5(coalesce(string_agg(a::text, '|' ORDER BY a.id), '')) FROM checksheet_template_applicability a) AS applicability,
    (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM minor_inspection_equipment x) AS minor_equipment,
    (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM minor_inspection_checkpoint x) AS minor_checkpoints;

-- ---------------------------------------------------------------------------- pre-checks --

DO $$
DECLARE v_n int; r record;
BEGIN
  -- Already applied (or partly): refuse, write nothing.
  SELECT count(*) INTO v_n FROM equipment WHERE equipment_code IN (SELECT new_equipment_code FROM _pair);
  IF v_n <> 0 THEN RAISE EXCEPTION '036 already applied: % of the new equipment codes exist', v_n; END IF;
  SELECT count(*) INTO v_n FROM checksheet_templates WHERE template_code IN (SELECT new_template_code FROM _pair);
  IF v_n <> 0 THEN RAISE EXCEPTION '036 already applied: % of the new template codes exist', v_n; END IF;

  -- Every source exactly as audited on 2026-09-17.
  FOR r IN SELECT * FROM _pair LOOP
    SELECT count(*) INTO v_n FROM checksheet_templates t JOIN equipment e ON e.id = t.equipment_id
     WHERE t.id = r.source_template_id AND t.template_code = r.source_template_code AND t.version = 1
       AND t.equipment_id = r.source_equipment_id AND t.technology = r.technology AND t.is_active IS TRUE
       AND t.maintenance_type IS NULL AND t.minor_inspection_equipment_id IS NULL
       AND e.equipment_name = r.source_equipment_name AND e.is_active IS TRUE;
    IF v_n <> 1 THEN RAISE EXCEPTION 'source template %/equipment % is not as audited (renamed already?)', r.source_template_id, r.source_equipment_id; END IF;
    SELECT count(*) INTO v_n FROM checksheet_templates t WHERE t.equipment_id = r.source_equipment_id AND t.is_active IS TRUE;
    IF v_n <> 1 THEN RAISE EXCEPTION 'equipment % must have exactly one active template, has %', r.source_equipment_id, v_n; END IF;
    SELECT count(*) INTO v_n FROM template_fields WHERE template_id = r.source_template_id;
    IF v_n <> r.total_fields THEN RAISE EXCEPTION 'template % has % fields, audited %', r.source_template_id, v_n, r.total_fields; END IF;
    SELECT count(*) INTO v_n FROM section_equipment_map m WHERE m.equipment_id = r.source_equipment_id AND m.is_active IS TRUE;
    IF v_n <> 1 THEN RAISE EXCEPTION 'equipment % must have exactly one active mapping, has %', r.source_equipment_id, v_n; END IF;
    SELECT count(*) INTO v_n FROM section_equipment_map m JOIN sections s ON s.id = m.section_id
     WHERE m.equipment_id = r.source_equipment_id AND m.is_active IS TRUE AND s.name = r.section_name AND m.technology = r.map_technology;
    IF v_n <> 1 THEN RAISE EXCEPTION 'equipment % is not mapped to %/% as audited', r.source_equipment_id, r.section_name, r.map_technology; END IF;
    SELECT count(*) INTO v_n FROM template_fields c LEFT JOIN template_fields p ON p.id = c.parent_field_id
     WHERE c.template_id = r.source_template_id AND c.parent_field_id IS NOT NULL AND (p.id IS NULL OR p.template_id <> c.template_id);
    IF v_n <> 0 THEN RAISE EXCEPTION 'template % has cross-template parent links', r.source_template_id; END IF;
    SELECT count(*) - count(DISTINCT field_key) INTO v_n FROM template_fields WHERE template_id = r.source_template_id;
    IF v_n <> 0 THEN RAISE EXCEPTION 'template % has duplicate field keys', r.source_template_id; END IF;
  END LOOP;
END $$;

-- The exact source rows each copy must equal, captured before anything is written.
CREATE TEMP TABLE _copy_snapshot ON COMMIT DROP AS
SELECT p.pair_order, f.field_key, f.field_label, f.field_type, f.display_order, f.required, f.unit, f.default_value,
       f.options, f.help_text, f.is_active, f.min_value, f.max_value, f.decimal_precision, f.standard_value,
       f.authority_reference, pf.field_key AS parent_key, f.page_number, f.is_deleted, f.deleted_at,
       f.validation_rule, f.validation_threshold, f.negative_values
  FROM _pair p JOIN template_fields f ON f.template_id = p.source_template_id
  LEFT JOIN template_fields pf ON pf.id = f.parent_field_id;

-- ------------------------------------------------------------------------------- inserts --

INSERT INTO equipment (equipment_code, equipment_name, is_active)
SELECT new_equipment_code, new_equipment_name, TRUE FROM _pair ORDER BY pair_order;

INSERT INTO section_equipment_map (section_id, equipment_id, technology, is_active)
SELECT m.section_id, ne.id, m.technology, TRUE
  FROM _pair p
  JOIN section_equipment_map m ON m.equipment_id = p.source_equipment_id AND m.is_active IS TRUE
  JOIN equipment ne ON ne.equipment_code = p.new_equipment_code
 ORDER BY p.pair_order;

INSERT INTO checksheet_templates (template_code, version, equipment_id, section_id, technology, maintenance_type,
                                  template_name, description, is_active)
SELECT p.new_template_code, 1, ne.id, st.section_id, st.technology, st.maintenance_type,
       st.template_name, st.description, TRUE
  FROM _pair p
  JOIN checksheet_templates st ON st.id = p.source_template_id
  JOIN equipment ne ON ne.equipment_code = p.new_equipment_code
 ORDER BY p.pair_order;

INSERT INTO template_fields (template_id, field_key, field_label, field_type, display_order, required, unit,
                             default_value, options, help_text, is_active, min_value, max_value, decimal_precision,
                             standard_value, authority_reference, parent_field_id, page_number, is_deleted, deleted_at,
                             validation_rule, validation_threshold, negative_values)
SELECT nt.id, f.field_key, f.field_label, f.field_type, f.display_order, f.required, f.unit,
       f.default_value, f.options, f.help_text, f.is_active, f.min_value, f.max_value, f.decimal_precision,
       f.standard_value, f.authority_reference, NULL, f.page_number, f.is_deleted, f.deleted_at,
       f.validation_rule, f.validation_threshold, f.negative_values
  FROM _pair p
  JOIN checksheet_templates nt ON nt.template_code = p.new_template_code AND nt.version = 1
  JOIN template_fields f ON f.template_id = p.source_template_id
 ORDER BY p.pair_order, f.id;

-- Re-point every copied child at the copy of its own parent (field_key is unique per template).
UPDATE template_fields child
   SET parent_field_id = new_parent.id
  FROM _pair p
  JOIN checksheet_templates nt ON nt.template_code = p.new_template_code AND nt.version = 1
  JOIN template_fields src ON src.template_id = p.source_template_id AND src.parent_field_id IS NOT NULL
  JOIN template_fields src_parent ON src_parent.id = src.parent_field_id
  JOIN template_fields new_parent ON new_parent.template_id = nt.id AND new_parent.field_key = src_parent.field_key
 WHERE child.template_id = nt.id AND child.field_key = src.field_key;

-- Slot 1 = the existing equipment row, renamed only.
UPDATE equipment e SET equipment_name = p.slot1_name
  FROM _pair p
 WHERE e.id = p.source_equipment_id AND e.equipment_name = p.source_equipment_name;

-- ---------------------------------------------------------------------------- verification --

DO $$
DECLARE v_n int; v_expected int; b record; r record;
BEGIN
  SELECT * INTO b FROM _baseline;
  SELECT count(*) INTO v_expected FROM _copy_snapshot;

  IF (SELECT count(*) FROM equipment) <> b.equipment + 5 THEN RAISE EXCEPTION 'equipment: expected +5'; END IF;
  IF (SELECT count(*) FROM section_equipment_map) <> b.mappings + 5 THEN RAISE EXCEPTION 'mappings: expected +5'; END IF;
  IF (SELECT count(*) FROM checksheet_templates) <> b.templates + 5 THEN RAISE EXCEPTION 'templates: expected +5'; END IF;
  IF v_expected <> 238 THEN RAISE EXCEPTION 'copied fields: expected 238, planned %', v_expected; END IF;
  IF (SELECT count(*) FROM template_fields) <> b.fields + 238 THEN RAISE EXCEPTION 'fields: expected +238'; END IF;

  CREATE TEMP TABLE _new_rows ON COMMIT DROP AS
  SELECT p.pair_order, f.field_key, f.field_label, f.field_type, f.display_order, f.required, f.unit, f.default_value,
         f.options, f.help_text, f.is_active, f.min_value, f.max_value, f.decimal_precision, f.standard_value,
         f.authority_reference, pf.field_key AS parent_key, f.page_number, f.is_deleted, f.deleted_at,
         f.validation_rule, f.validation_threshold, f.negative_values
    FROM _pair p
    JOIN checksheet_templates nt ON nt.template_code = p.new_template_code AND nt.version = 1
    JOIN template_fields f ON f.template_id = nt.id
    LEFT JOIN template_fields pf ON pf.id = f.parent_field_id;

  -- Each copy is field-for-field its source (parent compared by the parent's field_key).
  FOR r IN SELECT p.pair_order, p.new_template_code, nt.id AS new_id, nt.equipment_id FROM _pair p
             JOIN checksheet_templates nt ON nt.template_code = p.new_template_code AND nt.version = 1 LOOP
    SELECT count(*) INTO v_n FROM (
      (SELECT field_key, field_label, field_type, display_order, required, unit, default_value, options, help_text,
              is_active, min_value, max_value, decimal_precision, standard_value, authority_reference, parent_key,
              page_number, is_deleted, deleted_at, validation_rule, validation_threshold, negative_values
         FROM _copy_snapshot WHERE pair_order = r.pair_order
       EXCEPT ALL
       SELECT field_key, field_label, field_type, display_order, required, unit, default_value, options, help_text,
              is_active, min_value, max_value, decimal_precision, standard_value, authority_reference, parent_key,
              page_number, is_deleted, deleted_at, validation_rule, validation_threshold, negative_values
         FROM _new_rows WHERE pair_order = r.pair_order)
      UNION ALL
      (SELECT field_key, field_label, field_type, display_order, required, unit, default_value, options, help_text,
              is_active, min_value, max_value, decimal_precision, standard_value, authority_reference, parent_key,
              page_number, is_deleted, deleted_at, validation_rule, validation_threshold, negative_values
         FROM _new_rows WHERE pair_order = r.pair_order
       EXCEPT ALL
       SELECT field_key, field_label, field_type, display_order, required, unit, default_value, options, help_text,
              is_active, min_value, max_value, decimal_precision, standard_value, authority_reference, parent_key,
              page_number, is_deleted, deleted_at, validation_rule, validation_threshold, negative_values
         FROM _copy_snapshot WHERE pair_order = r.pair_order)
    ) diff;
    IF v_n <> 0 THEN RAISE EXCEPTION 'copy % differs from its source in % rows', r.new_template_code, v_n; END IF;
    SELECT count(*) INTO v_n FROM template_fields c LEFT JOIN template_fields p ON p.id = c.parent_field_id
     WHERE c.template_id = r.new_id AND c.parent_field_id IS NOT NULL AND (p.id IS NULL OR p.template_id <> r.new_id);
    IF v_n <> 0 THEN RAISE EXCEPTION 'copy % has parent links outside itself', r.new_template_code; END IF;
    SELECT count(*) INTO v_n FROM checksheet_templates t WHERE t.equipment_id = r.equipment_id AND t.is_active;
    IF v_n <> 1 THEN RAISE EXCEPTION 'new equipment of % must have exactly one active template', r.new_template_code; END IF;
  END LOOP;

  -- Existing templates and fields: byte-for-byte unchanged (only rows were added).
  IF (SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) FROM checksheet_templates t
       WHERE t.template_code NOT IN (SELECT new_template_code FROM _pair)) <> b.all_templates THEN
    RAISE EXCEPTION 'existing templates changed'; END IF;
  IF (SELECT md5(string_agg(f::text, '|' ORDER BY f.id)) FROM template_fields f WHERE f.id <= b.max_field_id) <> b.all_fields THEN
    RAISE EXCEPTION 'existing template fields changed'; END IF;
  IF (SELECT md5(string_agg(m::text, '|' ORDER BY m.id)) FROM section_equipment_map m
       WHERE m.equipment_id NOT IN (SELECT e.id FROM equipment e JOIN _pair p ON p.new_equipment_code = e.equipment_code)) <> b.all_mappings THEN
    RAISE EXCEPTION 'existing mappings changed'; END IF;
  -- Existing equipment: only the five slot-1 names changed.
  IF (SELECT md5(string_agg(row(e.id, e.equipment_code, e.is_active, e.created_at)::text, '|' ORDER BY e.id)) FROM equipment e
       WHERE e.equipment_code NOT IN (SELECT new_equipment_code FROM _pair)) <> b.equipment_except_names THEN
    RAISE EXCEPTION 'existing equipment changed beyond the slot-1 names'; END IF;
  IF (SELECT md5(string_agg(e::text, '|' ORDER BY e.id)) FROM equipment e
       WHERE e.id NOT IN (SELECT source_equipment_id FROM _pair) AND e.equipment_code NOT IN (SELECT new_equipment_code FROM _pair)) <> b.other_equipment THEN
    RAISE EXCEPTION 'other equipment changed'; END IF;
  SELECT count(*) INTO v_n FROM equipment e JOIN _pair p ON p.source_equipment_id = e.id AND e.equipment_name = p.slot1_name;
  IF v_n <> 5 THEN RAISE EXCEPTION 'slot-1 renames: expected 5, found %', v_n; END IF;
  -- Legacy HB & SB Panel (template 139 / equipment 139) is out of scope and untouched.
  IF (SELECT md5(t::text) FROM checksheet_templates t WHERE t.id = 139) IS DISTINCT FROM b.legacy_139_template
     OR (SELECT md5(string_agg(f::text, '|' ORDER BY f.id)) FROM template_fields f WHERE f.template_id = 139) IS DISTINCT FROM b.legacy_139_fields
     OR (SELECT md5(e::text) FROM equipment e WHERE e.id = 139) IS DISTINCT FROM b.legacy_139_equipment THEN
    RAISE EXCEPTION 'legacy template/equipment 139 changed'; END IF;
  IF (SELECT md5(coalesce(string_agg(h::text, '|' ORDER BY h.id), '')) FROM checksheet_header h) <> b.headers THEN RAISE EXCEPTION 'checksheet history changed'; END IF;
  IF (SELECT md5(coalesce(string_agg(v::text, '|' ORDER BY v.id), '')) FROM checksheet_value v) <> b.checksheet_values THEN RAISE EXCEPTION 'checksheet values changed'; END IF;
  IF (SELECT md5(coalesce(string_agg(d::text, '|' ORDER BY d.id), '')) FROM digital_signatures d) <> b.signatures THEN RAISE EXCEPTION 'signatures changed'; END IF;
  IF (SELECT md5(coalesce(string_agg(a::text, '|' ORDER BY a.id), '')) FROM checksheet_template_applicability a) <> b.applicability THEN RAISE EXCEPTION 'applicability changed'; END IF;
  IF (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM minor_inspection_equipment x) <> b.minor_equipment THEN RAISE EXCEPTION 'Minor equipment changed'; END IF;
  IF (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x.id), '')) FROM minor_inspection_checkpoint x) <> b.minor_checkpoints THEN RAISE EXCEPTION 'Minor checkpoints changed'; END IF;
END $$;

COMMIT;
