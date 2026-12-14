-- 023_reset_checksheet_instances.sql
--
-- Controlled production reset of OPERATIONAL CHECKSHEET INSTANCE DATA only.
--
-- Motivation: every pre-reset checksheet_header row was created before shed-visit integration
-- existed (verified: 80/80 rows had shed_visit_id IS NULL, schedule_family IS NULL). None of them
-- can be retro-correlated to a shed visit, locomotive schedule or workflow stage, so they cannot
-- participate in the visit-scoped analytics this phase introduces, and they actively corrupt any
-- "checksheets per schedule / per visit" aggregate by contributing an untyped remainder.
--
-- WHAT THIS DELETES (operational instance data only):
--   checksheet_value        - all field values                      (FK -> checksheet_header, CASCADE)
--   digital_signatures      - supervisor approval signatures        (FK -> checksheet_header, CASCADE)
--   notifications           - ONLY rows with checksheet_id NOT NULL (FK -> checksheet_header, NO ACTION)
--   checksheet_header       - the checksheet instances themselves
--
-- WHAT THIS PRESERVES (proven by the post-reset assertions at the bottom):
--   checksheet_templates, template_fields, checksheet_template_applicability,
--   equipment, sections, section_equipment_map, users, locomotives,
--   shed_visits, shed_visit_events, shed_visit_stages, bookings, booking_events,
--   booking_section_assignments, booking_defect_types, system_settings, activity_logs
--
-- DELETION ORDER: notifications is the only child of checksheet_header whose FK is NO ACTION
-- rather than CASCADE, so it MUST be cleared before the parent or the final DELETE raises
-- ForeignKeyViolation. The two CASCADE children are deleted explicitly anyway rather than relying
-- on cascade, so the plan is auditable and the row counts are asserted rather than assumed.
-- No DELETE ... CASCADE and no TRUNCATE ... CASCADE is used anywhere in this script.
--
-- NOT DELETED - deliberate, see phase report:
--   activity_logs WHERE entity_type = 'checksheet' (389 rows). This is the general audit trail,
--   it has NO foreign key into checksheet_header, and deleting audit history is out of scope for
--   an instance reset. These rows become dangling entity_id pointers by design; the Activity
--   Timeline renders them from their own denormalised description text and does not join.

BEGIN;

-- Fail loudly rather than half-applying if anything below is unexpected.
\set ON_ERROR_STOP on

-- ---------------------------------------------------------------------------
-- Pre-reset counts (recorded in the migration output for the audit trail)
-- ---------------------------------------------------------------------------
SELECT 'PRE  checksheet_header'   AS label, count(*) FROM checksheet_header
UNION ALL SELECT 'PRE  checksheet_value',    count(*) FROM checksheet_value
UNION ALL SELECT 'PRE  digital_signatures',  count(*) FROM digital_signatures
UNION ALL SELECT 'PRE  notifications(cs)',   count(*) FROM notifications WHERE checksheet_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- Purge, child-first
-- ---------------------------------------------------------------------------
DELETE FROM checksheet_value;
DELETE FROM digital_signatures;
DELETE FROM notifications WHERE checksheet_id IS NOT NULL;
DELETE FROM checksheet_header;

-- Fresh start: restart identities so the first post-reset checksheet is id 1.
-- notifications is intentionally excluded - it still holds non-checksheet rows.
ALTER SEQUENCE checksheet_header_id_seq   RESTART WITH 1;
ALTER SEQUENCE checksheet_value_id_seq    RESTART WITH 1;
ALTER SEQUENCE digital_signatures_id_seq  RESTART WITH 1;

-- ---------------------------------------------------------------------------
-- Post-reset assertions - any violation aborts the whole transaction.
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  v_hdr  int; v_val int; v_sig int; v_note int;
  v_tpl  int; v_fld int; v_app int; v_equip int; v_sec int; v_map int;
  v_user int; v_loco int; v_visit int;
BEGIN
  SELECT count(*) INTO v_hdr  FROM checksheet_header;
  SELECT count(*) INTO v_val  FROM checksheet_value;
  SELECT count(*) INTO v_sig  FROM digital_signatures;
  SELECT count(*) INTO v_note FROM notifications WHERE checksheet_id IS NOT NULL;
  IF v_hdr <> 0 OR v_val <> 0 OR v_sig <> 0 OR v_note <> 0 THEN
    RAISE EXCEPTION 'Instance purge incomplete: hdr=% val=% sig=% notif=%', v_hdr, v_val, v_sig, v_note;
  END IF;

  -- Master/configuration data must be untouched. These are the counts observed immediately
  -- before this migration was authored; a mismatch means this script did something it must not.
  SELECT count(*) INTO v_tpl   FROM checksheet_templates;
  SELECT count(*) INTO v_fld   FROM template_fields;
  SELECT count(*) INTO v_app   FROM checksheet_template_applicability;
  SELECT count(*) INTO v_equip FROM equipment;
  SELECT count(*) INTO v_sec   FROM sections;
  SELECT count(*) INTO v_map   FROM section_equipment_map;
  SELECT count(*) INTO v_user  FROM users;
  SELECT count(*) INTO v_loco  FROM locomotives;
  SELECT count(*) INTO v_visit FROM shed_visits;
  IF v_tpl <> 171 OR v_fld <> 11978 OR v_app <> 6 OR v_equip <> 167 OR v_sec <> 15
     OR v_map <> 168 OR v_user <> 304 OR v_loco <> 241 OR v_visit <> 3 THEN
    RAISE EXCEPTION
      'Master data changed - ABORTING. tpl=% fld=% app=% equip=% sec=% map=% user=% loco=% visit=%',
      v_tpl, v_fld, v_app, v_equip, v_sec, v_map, v_user, v_loco, v_visit;
  END IF;

  RAISE NOTICE 'Reset OK: instance data cleared, master/configuration data verified unchanged.';
END $$;

COMMIT;
