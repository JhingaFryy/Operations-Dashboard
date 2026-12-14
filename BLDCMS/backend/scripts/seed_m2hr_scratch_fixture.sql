-- M2-HR 3-PHASE Minor Inspection, rebuilt for the scratch database.
--
-- WHY THIS EXISTS RATHER THAN REPLAYING MIGRATION 029. The real seed cannot run against the current
-- schema: it predates migration 030, which added minor_inspection_checkpoint.template_id as NOT NULL,
-- so 029's checkpoint INSERT now fails with a null-template_id violation. A historical seed is valid
-- only against the schema of its own era.
--
-- WHAT THIS IS FAITHFUL TO, AND WHAT IT IS NOT. The SHAPE is exact: the same 20 printed letter codes
-- A..T in the same display_order, source_code_is_printed TRUE (migration 030), one template per
-- equipment named MINSP-M2HR-3PH-<code>, checkpoints owned by their template with schedule rows, and
-- applicability per IA/IB/IC. Every production CONSTRAINT applies, because the schema came from
-- pg_dump. The checkpoint TEXT and the per-slot counts are synthetic.
--
-- That is sufficient to prove migration 079's mechanics, because nothing in 079 is hard-coded: it
-- clones by SELECT and asserts slot-2 equals slot-1, so the proof holds for any field or checkpoint
-- count. What it does NOT prove is the real per-slot numbers - use
-- diagnostics/m2hr_equipment_split_audit.sql against production for those.

BEGIN;

INSERT INTO sections (name, code)
SELECT 'M2-HR', 'M2-HR'
WHERE NOT EXISTS (SELECT 1 FROM sections WHERE code = 'M2-HR');

-- The 20 slots, exactly as migration 029 orders them.
INSERT INTO minor_inspection_equipment
    (section_id, technology, source_code, source_code_is_printed, name, display_order, is_active)
SELECT s.id, '3_PHASE', v.code, TRUE, v.name, v.ord, TRUE
  FROM sections s CROSS JOIN (VALUES
    ('A', 'VCD', 1), ('B', 'FL UNIT & Marker Light', 2),
    ('C', 'GAUGES AND PRESSURE SWITCHES', 3), ('D', 'Meter panel', 4),
    ('E', 'Driver Display Unit & Buzzer', 5), ('F', 'TMDDS', 6),
    ('G', 'CENTRAL ELECTRONICS RACK', 7),
    ('H', 'AUXILIARY CONVERTER 1, 2 & 3', 8),
    ('I', 'TRACTION CONVERTER (SR)', 9),
    ('J', 'FIRE DETECTION UNIT', 10), ('K', 'FB PANEL / CUBICLE', 11),
    ('L', 'HB Cubicle', 12), ('M', 'SB Cubicle', 13),
    ('N', 'QFL relay & Voltage transducer', 14), ('O', 'OCR relay', 15),
    ('P', 'MEMOTEL (SPEEDOMETER)', 16), ('Q', 'X''Mer Temp & pressure sensor', 17),
    ('R', 'RMS (REMOTE MONITORING SYSTEM)', 18), ('S', 'CVVRS', 19),
    ('T', 'HOTEL LOAD CONVERTOR (HLC)', 20)
  ) AS v(code, name, ord)
 WHERE s.code = 'M2-HR';

-- One template per equipment, the M2-HR naming pattern.
INSERT INTO checksheet_templates
    (template_code, version, equipment_id, section_id, technology, template_name, is_active,
     minor_inspection_equipment_id)
SELECT 'MINSP-M2HR-3PH-' || e.source_code, 1, NULL, e.section_id, e.technology,
       'M2-HR Minor Inspection - ' || e.source_code || ' - ' || e.name, TRUE, e.id
  FROM minor_inspection_equipment e
  JOIN sections s ON s.id = e.section_id
 WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE';

-- Three checkpoints per slot, each a select field with a printed standard, so the clone has real
-- option lists, standards and ordering to copy rather than empty columns.
INSERT INTO template_fields
    (template_id, field_key, field_label, field_type, display_order, required, unit, options,
     standard_value, is_active)
SELECT t.id,
       lower(e.source_code) || '_cp' || g.n,
       'Check ' || e.name || ' point ' || g.n,
       'select', g.n, TRUE,
       CASE WHEN g.n = 2 THEN 'bar' END,
       '["OK", "Not OK", "NA"]',
       'As per standard ' || g.n,
       TRUE
  FROM checksheet_templates t
  JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
  JOIN sections s ON s.id = e.section_id
  CROSS JOIN generate_series(1, 3) AS g(n)
 WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE';

INSERT INTO minor_inspection_checkpoint
    (minor_inspection_equipment_id, template_field_id, template_id, source_serial_no,
     source_schedule_label, source_page, display_order, is_active)
SELECT e.id, f.id, t.id, f.display_order::text, 'IA/IB/IC', 1, f.display_order, TRUE
  FROM template_fields f
  JOIN checksheet_templates t ON t.id = f.template_id
  JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
  JOIN sections s ON s.id = e.section_id
 WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE';

INSERT INTO minor_inspection_checkpoint_schedule (checkpoint_id, schedule_variant)
SELECT c.id, v.variant
  FROM minor_inspection_checkpoint c
  JOIN minor_inspection_equipment e ON e.id = c.minor_inspection_equipment_id
  JOIN sections s ON s.id = e.section_id
  CROSS JOIN (VALUES ('IA'), ('IB'), ('IC')) AS v(variant)
 WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE';

INSERT INTO checksheet_template_applicability
    (template_id, schedule_family, schedule_variant, workflow_stage_type, is_required, is_active)
SELECT t.id, 'MINOR', v.variant, 'SCHEDULE_INSPECTION', TRUE, TRUE
  FROM checksheet_templates t
  JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
  JOIN sections s ON s.id = e.section_id
  CROSS JOIN (VALUES ('IA'), ('IB'), ('IC')) AS v(variant)
 WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE';

-- ================================================================ CONVENTIONAL M2-HR ===========
-- THE SHAPE THAT BROKE MIGRATION 079 IN PRODUCTION, and the reason this fixture now carries two
-- technologies. M2-HR reuses the printed letters G/H/I in BOTH:
--
--     3_PHASE       G -> MINSP-M2HR-3PH-G
--     CONVENTIONAL  G -> MINSP-M2HR-CONV-G
--
-- source_code is unique only within (section_id, technology), so a predicate that filters on the
-- letter alone sees six templates where it expects three. 079's template pre-flight did exactly that
-- and refused to run. Without these rows the scratch proof passed while production failed, which is
-- the whole lesson: the fixture has to contain the collision, not just the happy shape.
--
-- Deliberately a DIFFERENT definition from the 3-phase side (two fields, not three), so a migration
-- that cloned the wrong one would produce a visible mismatch rather than an identical-looking result.

INSERT INTO minor_inspection_equipment
    (section_id, technology, source_code, source_code_is_printed, name, display_order, is_active)
SELECT s.id, 'CONVENTIONAL', v.code, TRUE, v.name, v.ord, TRUE
  FROM sections s CROSS JOIN (VALUES
    -- ALL SIXTEEN rows, verbatim from migration 045, not a convenient subset.
    --
    -- 'TK-2 Resistance' is why. A four-row fixture let migration 079 ship a guard that asked whether
    -- a Conventional name looked "split-like" (name ~ '-[12](\s|$|&)'); this row's '-2 ' matched it
    -- and the migration aborted in production on the very data the guard existed to protect. A
    -- fixture that does not contain the real names cannot catch a guard that mis-reads them.
    ('A', 'TK-2 Resistance', 1),
    ('B', 'PC-8 Relay', 2),
    ('C', 'DC-DC Converter', 3),
    ('D', 'Flasher Light', 4),
    ('E', 'CVVRS', 5),
    ('F', 'Speedometer', 6),
    -- G, H and I: the same printed letters as the 3_PHASE targets, entirely different equipment.
    ('G', 'TMDDS', 7),
    ('H', 'Pressure Relays, Pressure Switches', 8),
    ('I', 'Air Flow Relays', 9),
    ('J', 'Gauges', 10),
    ('K', 'Marker Lights', 11),
    ('L', 'UA ,U Meter & Ammeter', 12),
    ('M', 'MPCS', 13),
    ('N', 'Signalling Lamp / Panel', 14),
    ('O', 'Target Relays', 15),
    ('P', 'SIV', 16)
  ) AS v(code, name, ord)
 WHERE s.code = 'M2-HR';

INSERT INTO checksheet_templates
    (template_code, version, equipment_id, section_id, technology, template_name, is_active,
     minor_inspection_equipment_id)
SELECT 'MINSP-M2HR-CONV-' || e.source_code, 1, NULL, e.section_id, e.technology,
       'M2-HR Minor Inspection (Conventional) - ' || e.source_code || ' - ' || e.name, TRUE, e.id
  FROM minor_inspection_equipment e
  JOIN sections s ON s.id = e.section_id
 WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL';

INSERT INTO template_fields
    (template_id, field_key, field_label, field_type, display_order, required, options,
     standard_value, is_active)
SELECT t.id, 'conv_' || lower(e.source_code) || '_cp' || g.n,
       'Conventional check ' || e.source_code || ' point ' || g.n,
       'select', g.n, TRUE, '["OK", "Not OK"]', 'Conventional standard ' || g.n, TRUE
  FROM checksheet_templates t
  JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
  JOIN sections s ON s.id = e.section_id
  CROSS JOIN generate_series(1, 2) AS g(n)
 WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL';

INSERT INTO minor_inspection_checkpoint
    (minor_inspection_equipment_id, template_field_id, template_id, source_serial_no,
     source_schedule_label, source_page, display_order, is_active)
SELECT e.id, f.id, t.id, f.display_order::text, 'IA/IB/IC', 1, f.display_order, TRUE
  FROM template_fields f
  JOIN checksheet_templates t ON t.id = f.template_id
  JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
  JOIN sections s ON s.id = e.section_id
 WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL';

INSERT INTO minor_inspection_checkpoint_schedule (checkpoint_id, schedule_variant)
SELECT c.id, v.variant
  FROM minor_inspection_checkpoint c
  JOIN minor_inspection_equipment e ON e.id = c.minor_inspection_equipment_id
  JOIN sections s ON s.id = e.section_id
  CROSS JOIN (VALUES ('IA'), ('IC')) AS v(variant)
 WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL';

INSERT INTO checksheet_template_applicability
    (template_id, schedule_family, schedule_variant, workflow_stage_type, is_required, is_active)
SELECT t.id, 'MINOR', v.variant, 'SCHEDULE_INSPECTION', TRUE, TRUE
  FROM checksheet_templates t
  JOIN minor_inspection_equipment e ON e.id = t.minor_inspection_equipment_id
  JOIN sections s ON s.id = e.section_id
  CROSS JOIN (VALUES ('IA'), ('IC')) AS v(variant)
 WHERE s.code = 'M2-HR' AND e.technology = 'CONVENTIONAL';

COMMIT;
