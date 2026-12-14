-- 059_correct_ist_wallclock_timestamps.sql
--
-- Corrects the timestamps that were stored as ASIA/KOLKATA WALL CLOCK in columns the application
-- reads as UTC.
--
-- WHAT HAPPENED
-- rdcms carries a database-level `ALTER DATABASE rdcms SET TimeZone = 'Asia/Kolkata'`
-- (pg_db_role_setting, xmin 30719). This application's own tables are `timestamp without time
-- zone` holding UTC wall clock, and BOTH write paths take their wall clock from the connection's
-- timezone: `now()` is rendered in it, and an aware datetime (timestamptz) is cast down to
-- timestamp with it. From the moment that setting took effect, every write stored IST instead of
-- UTC, 5h30m ahead of the instant it represents.
--
-- WHEN IT HAPPENED - bounded by transaction-id ordering, not by guesswork:
--   activity_logs id 1636, xmin 30691 (< 30719) : 2026-08-22 03:11:04.852405  -> stored UTC
--   activity_logs id 1637, xmin 30735 (> 30719) : 2026-08-22 13:00:02.224691  -> stored IST
-- Row 1637 is the daily backup cron, which runs at 13:00 IST (earlier days stored it as 07:30:06,
-- i.e. the same 13:00 IST in UTC), so its stored value is IST wall clock by independent evidence.
-- The switch therefore happened between 03:11:04 UTC and 07:30:02 UTC on 2026-08-22, and NO value
-- in ANY naive column of this database falls inside that window - asserted below. Any cutoff
-- inside the window classifies every row identically; 08:00 is used.
--
-- WHAT IS CORRECTED, AND WHAT IS NOT
--   A  application clock-writes (created_at, submitted_at, approved_at, ...) - shifted -5h30m
--      when the VALUE is at or after the cutoff, because for a clock-write the value IS the
--      moment it was written.
--   B  user_sessions.expires_at - derived, not a clock-write: it is created_at + TTL and is
--      normally in the FUTURE, so a value-based rule would wrongly shift sessions created long
--      before the switch (162 of them). Classified by its ROW's created_at instead.
--   C  digital_signatures.certificate_valid_from / certificate_valid_to - NEVER shifted. They are
--      read out of the signer's X.509 certificate, not written from the server clock.
--   D  activity_logs.old_value / new_value / activity_metadata may contain timestamp text inside
--      audit payloads (137 rows, all certificate validity strings). NEVER rewritten: an audit
--      payload records what was said at the time.
--
-- SAFETY
--   * one transaction, fail-closed: any failed assertion aborts the whole migration;
--   * refuses to run twice (timestamp_correction_audit);
--   * refuses to run while any other session is connected to this database, because a write
--     landing mid-correction could not be classified afterwards;
--   * re-verifies the empty transition window before touching anything;
--   * fingerprints every non-timestamp business column before and after and asserts they match;
--   * records per-column counts, which the operator compares against the dry run
--     (scripts/timestamp_correction_dryrun.py) taken with the backend already stopped.
--
-- APPLY ONLY WITH THE BACKEND STOPPED. See the deployment sequence in the task report.

BEGIN;

-- ---------------------------------------------------------------- bookkeeping (schema change) --
-- The only schema change here, and it exists solely so this correction is auditable and cannot be
-- applied twice.
CREATE TABLE IF NOT EXISTS timestamp_correction_audit (
    id                  serial PRIMARY KEY,
    migration           text        NOT NULL UNIQUE,
    executed_at         timestamptz NOT NULL DEFAULT now(),
    cutoff              timestamp   NOT NULL,
    shift               interval    NOT NULL,
    values_corrected    integer     NOT NULL,
    per_column_counts   jsonb       NOT NULL,
    fingerprint_before  text        NOT NULL,
    fingerprint_after   text        NOT NULL
);

-- ------------------------------------------------- fingerprint of everything that is NOT a time --
-- Session-local (pg_temp): it disappears when this psql session ends and is not a schema change.
-- For every business table it hashes each row's non-timestamp columns, so the before/after
-- comparison proves this migration moved timestamps and nothing else.
CREATE FUNCTION pg_temp.ts_fingerprint() RETURNS text AS $f$
DECLARE r record; v text; acc text := ''; v_ts text[];
BEGIN
    FOR r IN SELECT table_name FROM information_schema.tables
              WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                AND table_name <> 'timestamp_correction_audit'
              ORDER BY table_name
    LOOP
        SELECT coalesce(array_agg(column_name::text), '{}') INTO v_ts
          FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = r.table_name
           AND data_type IN ('timestamp without time zone', 'timestamp with time zone');
        EXECUTE format(
            'SELECT md5(coalesce(string_agg(t, E''\n'' ORDER BY t), '''')) '
            'FROM (SELECT (to_jsonb(x) - $1)::text AS t FROM %I x) s', r.table_name)
           INTO v USING v_ts;
        acc := acc || r.table_name || '=' || v || E'\n';
    END LOOP;
    RETURN md5(acc);
END $f$ LANGUAGE plpgsql;

-- --------------------------------------------------------------- ordering-invariant counters --
-- Counted BEFORE and AFTER, and compared, rather than asserted absolutely: some of these orderings
-- are legitimately violated by real workflow history. Five checksheets were REJECTED and then
-- corrected and re-submitted, so their submitted_at is later than their rejected_at - business
-- reality, not corruption. What must never happen is this migration making any of them WORSE.
CREATE FUNCTION pg_temp.ts_violations() RETURNS jsonb AS $v$
BEGIN
    RETURN jsonb_build_object(
        'submitted_before_created', (SELECT count(*) FROM checksheet_header
            WHERE submitted_at IS NOT NULL AND created_at IS NOT NULL AND submitted_at < created_at),
        'approved_before_submitted', (SELECT count(*) FROM checksheet_header
            WHERE approved_at IS NOT NULL AND submitted_at IS NOT NULL AND approved_at < submitted_at),
        'rejected_before_submitted', (SELECT count(*) FROM checksheet_header
            WHERE rejected_at IS NOT NULL AND submitted_at IS NOT NULL AND rejected_at < submitted_at),
        'rejected_before_created', (SELECT count(*) FROM checksheet_header
            WHERE rejected_at IS NOT NULL AND created_at IS NOT NULL AND rejected_at < created_at),
        'signed_before_submitted', (SELECT count(*) FROM digital_signatures d
            JOIN checksheet_header h ON h.id = d.checksheet_id
            WHERE h.submitted_at IS NOT NULL AND d.signing_timestamp < h.submitted_at),
        'value_before_header', (SELECT count(*) FROM checksheet_value cv
            JOIN checksheet_header h ON h.id = cv.checksheet_id
            WHERE cv.created_at IS NOT NULL AND h.created_at IS NOT NULL AND cv.created_at < h.created_at),
        'session_expires_before_created', (SELECT count(*) FROM user_sessions
            WHERE expires_at IS NOT NULL AND created_at IS NOT NULL AND expires_at <= created_at),
        'session_active_before_created', (SELECT count(*) FROM user_sessions
            WHERE last_activity IS NOT NULL AND created_at IS NOT NULL AND last_activity < created_at),
        'session_revoked_before_created', (SELECT count(*) FROM user_sessions
            WHERE revoked_at IS NOT NULL AND created_at IS NOT NULL AND revoked_at < created_at),
        'clock_write_in_the_future', (SELECT count(*) FROM checksheet_header
            WHERE greatest(coalesce(created_at, '-infinity'), coalesce(submitted_at, '-infinity'),
                           coalesce(approved_at, '-infinity')) > (now() AT TIME ZONE 'UTC') + interval '1 minute')
    );
END $v$ LANGUAGE plpgsql;

DO $$
DECLARE
    v_cutoff    CONSTANT timestamp := timestamp '2026-08-22 08:00:00';
    v_gap_lo    CONSTANT timestamp := timestamp '2026-08-22 03:11:05.3';
    v_gap_hi    CONSTANT timestamp := timestamp '2026-08-22 13:00:02.2';
    v_shift     CONSTANT interval  := interval '5 hours 30 minutes';
    v_col       record;
    v_n         bigint;
    v_total     bigint := 0;
    v_counts    jsonb  := '{}'::jsonb;
    v_before    text;
    v_after     text;
    v_viol_before jsonb;
    v_viol_after  jsonb;
    v_key       text;
    v_sql       text;

    -- Category A: application clock-writes. Classified by their own value.
    v_clock_write CONSTANT text[][] := ARRAY[
        ['activity_logs','created_at'],
        ['checksheet_header','created_at'], ['checksheet_header','submitted_at'],
        ['checksheet_header','approved_at'], ['checksheet_header','rejected_at'],
        ['checksheet_header','last_modified_at'],
        ['checksheet_template_applicability','created_at'],
        ['checksheet_template_applicability','updated_at'],
        ['checksheet_templates','created_at'],
        ['checksheet_value','created_at'],
        ['device_info','created_at'], ['device_info','last_seen_at'],
        ['device_info','disclosure_acknowledged_at'],
        ['digital_signatures','created_at'], ['digital_signatures','signing_timestamp'],
        ['equipment','created_at'],
        ['minor_inspection_checkpoint','created_at'],
        ['minor_inspection_equipment','created_at'], ['minor_inspection_equipment','updated_at'],
        ['minor_inspection_instance_field','created_at'],
        ['minor_inspection_stage_configuration','updated_at'],
        ['notifications','created_at'],
        ['sections','created_at'],
        ['system_settings','created_at'], ['system_settings','updated_at'],
        ['template_fields','deleted_at'],
        ['user_sessions','created_at'], ['user_sessions','last_activity'],
        ['user_sessions','revoked_at'],
        ['users','created_at'],
        ['locomotives','created_at']
    ];
BEGIN
    -- 1. refuse a second execution -------------------------------------------------------------
    IF EXISTS (SELECT 1 FROM timestamp_correction_audit
                WHERE migration = '059_correct_ist_wallclock_timestamps') THEN
        RAISE EXCEPTION 'migration 059 has already been applied (see timestamp_correction_audit) - refusing to shift these columns a second time';
    END IF;

    -- 2. refuse to run alongside the application ------------------------------------------------
    SELECT count(*) INTO v_n FROM pg_stat_activity
     WHERE datname = current_database() AND pid <> pg_backend_pid() AND backend_type = 'client backend';
    IF v_n <> 0 THEN
        RAISE EXCEPTION '% other session(s) are connected to % - stop bldcms-backend and operations-dashboard-backend before applying this correction', v_n, current_database();
    END IF;

    -- 3. the evidence this correction rests on --------------------------------------------------
    IF NOT EXISTS (SELECT 1 FROM activity_logs WHERE id = 1636 AND created_at = timestamp '2026-08-22 03:11:04.852405') THEN
        RAISE EXCEPTION 'the last known UTC-stored row (activity_logs 1636) does not hold its expected value - this database is not the one that was audited; STOP';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM activity_logs WHERE id = 1637 AND created_at = timestamp '2026-08-22 13:00:02.224691') THEN
        RAISE EXCEPTION 'the first known IST-stored row (activity_logs 1637) does not hold its expected value - this database is not the one that was audited; STOP';
    END IF;

    -- 4. no value may sit inside the transition window; if one does, it cannot be classified ----
    FOR v_col IN SELECT table_name, column_name FROM information_schema.columns
                  WHERE table_schema = 'public' AND data_type = 'timestamp without time zone'
    LOOP
        EXECUTE format('SELECT count(*) FROM %I WHERE %I > $1 AND %I < $2',
                       v_col.table_name, v_col.column_name, v_col.column_name)
           INTO v_n USING v_gap_lo, v_gap_hi;
        IF v_n <> 0 THEN
            RAISE EXCEPTION '%.% has % value(s) inside the transition window %..% - they cannot be classified as UTC or IST; STOP and review manually',
                v_col.table_name, v_col.column_name, v_n, v_gap_lo, v_gap_hi;
        END IF;
    END LOOP;

    -- 5. fingerprint the non-timestamp business columns -----------------------------------------
    v_before := pg_temp.ts_fingerprint();
    v_viol_before := pg_temp.ts_violations();

    -- 6. category B FIRST: session expiry, classified by the row that owns it --------------------
    -- Deliberately before category A: expires_at is classified by its row's created_at, and once
    -- created_at has itself been corrected the two cutoffs would overlap - a session created at
    -- 03:11 UTC (before the switch, so NOT to be shifted) is indistinguishable from a corrected
    -- 08:41 IST one. Reading created_at while it is still untouched keeps the test exact.
    UPDATE user_sessions SET expires_at = expires_at - v_shift
     WHERE expires_at IS NOT NULL AND created_at >= v_cutoff;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_total  := v_total + v_n;
    v_counts := v_counts || jsonb_build_object('user_sessions.expires_at', v_n);

    -- 7. category A: shift by value --------------------------------------------------------------
    FOR i IN 1 .. array_length(v_clock_write, 1) LOOP
        v_sql := format('UPDATE %I SET %I = %I - $1 WHERE %I IS NOT NULL AND %I >= $2',
                        v_clock_write[i][1], v_clock_write[i][2], v_clock_write[i][2],
                        v_clock_write[i][2], v_clock_write[i][2]);
        EXECUTE v_sql USING v_shift, v_cutoff;
        GET DIAGNOSTICS v_n = ROW_COUNT;
        v_total  := v_total + v_n;
        v_counts := v_counts || jsonb_build_object(v_clock_write[i][1] || '.' || v_clock_write[i][2], v_n);
    END LOOP;

    -- 8. category C is absent from every list above, by construction:
    --    digital_signatures.certificate_valid_from / certificate_valid_to are never touched.

    -- 9. nothing but timestamps may have moved ---------------------------------------------------
    v_after := pg_temp.ts_fingerprint();
    IF v_after IS DISTINCT FROM v_before THEN
        RAISE EXCEPTION 'business (non-timestamp) data changed during the correction: % -> % ; rolling back', v_before, v_after;
    END IF;

    -- 10. the count must be the one the dry run predicted ---------------------------------------
    -- Pass it from scripts/timestamp_correction_dryrun.py, taken with the backend already stopped:
    --   PGOPTIONS="-c bldcms.expected_total=13461" psql ... -f 059_correct_ist_wallclock_timestamps.sql
    -- If anything wrote to the database between the dry run and this migration, the numbers differ
    -- and nothing is committed. Omitting the setting records the count without asserting it.
    IF coalesce(current_setting('bldcms.expected_total', true), '') <> '' THEN
        IF v_total <> current_setting('bldcms.expected_total', true)::bigint THEN
            RAISE EXCEPTION 'expected to correct % values but this run would correct % - the database changed since the dry run; rolling back',
                current_setting('bldcms.expected_total', true), v_total;
        END IF;
    ELSE
        RAISE WARNING 'bldcms.expected_total was not set - correcting % values without asserting the dry run''s number', v_total;
    END IF;

    -- 11. ordering invariants: no pair may be made worse ----------------------------------------
    v_viol_after := pg_temp.ts_violations();
    FOR v_key IN SELECT jsonb_object_keys(v_viol_after) LOOP
        IF (v_viol_after ->> v_key)::bigint > (v_viol_before ->> v_key)::bigint THEN
            RAISE EXCEPTION 'correction broke an ordering invariant (%): % before -> % after; rolling back',
                v_key, v_viol_before ->> v_key, v_viol_after ->> v_key;
        END IF;
    END LOOP;
    IF (v_viol_after ->> 'clock_write_in_the_future')::bigint <> 0 THEN
        RAISE EXCEPTION '% checksheet timestamp(s) are still in the future after correction',
            v_viol_after ->> 'clock_write_in_the_future';
    END IF;
    RAISE NOTICE 'ordering invariants before %', v_viol_before;
    RAISE NOTICE 'ordering invariants after  %', v_viol_after;

    INSERT INTO timestamp_correction_audit
        (migration, cutoff, shift, values_corrected, per_column_counts, fingerprint_before, fingerprint_after)
    VALUES ('059_correct_ist_wallclock_timestamps', v_cutoff, v_shift, v_total, v_counts, v_before, v_after);

    RAISE NOTICE 'corrected % timestamp values: %', v_total, v_counts;
END $$;

COMMIT;
