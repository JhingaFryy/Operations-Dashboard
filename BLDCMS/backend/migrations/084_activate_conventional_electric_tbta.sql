-- Activate only the new template; leave all existing templates and frozen visits intact.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ DECLARE t integer; n integer; BEGIN
 SELECT t1.id INTO STRICT t FROM checksheet_templates t1 JOIN sections s ON s.id=t1.section_id WHERE t1.template_code='CONV-ELEC-TBTA' AND t1.technology='CONVENTIONAL' AND t1.template_name='Electric Testing' AND t1.is_active AND s.name='SHIFT';
 IF EXISTS(SELECT 1 FROM checksheet_template_applicability WHERE template_id=t) THEN RAISE EXCEPTION 'Activation already applied'; END IF;
 SELECT count(*) INTO n FROM template_fields WHERE template_id=t AND is_active AND NOT is_deleted;
 IF n<>279 THEN RAISE EXCEPTION 'Reviewed 279-field seed is required'; END IF;
 INSERT INTO checksheet_template_applicability(template_id,schedule_family,schedule_variant,workflow_stage_type,is_required,is_active)
 SELECT t,'MINOR',v,s,TRUE,TRUE FROM unnest(ARRAY['IA','IA0','IB','IC','IC0']) v CROSS JOIN unnest(ARRAY['TEST_BEFORE','TEST_AFTER']) s;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>10 THEN RAISE EXCEPTION 'Expected ten applicability mappings'; END IF;
END $$;
COMMIT;
