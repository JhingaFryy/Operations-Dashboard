-- Extend section signing to TOH/IOH without rewriting existing signatures or mode rows.
BEGIN;
ALTER TABLE minor_inspection_section_signoff DROP CONSTRAINT chk_minor_signoff_variant;
ALTER TABLE minor_inspection_section_signoff ADD CONSTRAINT chk_minor_signoff_variant
CHECK (schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0', 'TOH', 'IOH'));
CREATE OR REPLACE FUNCTION minor_signoff_checksheet_is_minor()
RETURNS TRIGGER AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM checksheet_header h
        JOIN minor_inspection_section_signoff s ON s.id = NEW.signoff_id
        WHERE h.id = NEW.checksheet_header_id AND h.shed_visit_id = s.shed_visit_id
          AND h.section_id = s.section_id AND h.schedule_variant = s.schedule_variant
          AND h.status = 'APPROVED'
          AND ((h.minor_inspection_equipment_id IS NOT NULL
                AND h.schedule_family = 'MINOR' AND h.workflow_stage_type = 'SCHEDULE_INSPECTION')
               OR (h.schedule_family = 'MAJOR' AND h.schedule_variant IN ('TOH', 'IOH')
                   AND h.workflow_stage_type IS NULL))
    ) THEN
        RAISE EXCEPTION 'Checksheet % is not an approved inspection of this visit, schedule and section', NEW.checksheet_header_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
-- Current Major visits move to section review; historical visits and explicit legacy modes stay intact.
INSERT INTO shed_visit_checksheet_signoff_mode (shed_visit_id, mode)
SELECT id, 'SECTION_SIGNOFF' FROM shed_visits
WHERE schedule_family = 'MAJOR' AND schedule_variant IN ('TOH', 'IOH')
  AND status IN ('IN_SHED', 'READY')
ON CONFLICT (shed_visit_id) DO NOTHING;
COMMIT;
