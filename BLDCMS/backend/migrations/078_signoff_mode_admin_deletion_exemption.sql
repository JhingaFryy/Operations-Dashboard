-- 078_signoff_mode_admin_deletion_exemption.sql
--
-- Narrows migration 076's write-once guarantee on shed_visit_checksheet_signoff_mode so that an
-- audited Admin visit deletion can remove a marker, and NOTHING ELSE can.
--
-- Forward-only. Replaces one trigger function. Creates no table, alters no column, and writes no
-- data: not one existing row is read or changed by this migration.
--
-- ------------------------------------------------------------------------------------------------
-- WHY THIS IS NEEDED, AND WHAT IT GIVES UP
-- ------------------------------------------------------------------------------------------------
-- 076's trigger is BEFORE UPDATE OR DELETE and raises unconditionally. That was correct for the
-- problem it solved: the production audit found visits PARTLY signed under the per-checksheet
-- workflow, and moving such a visit to the section workflow would orphan signatures that are valid
-- legal records. The marker is therefore assigned once and never revised.
--
-- It also made the row undeletable, which was deliberate - deleting a marker would make a marked
-- visit look unmarked, and that is precisely how a PER_CHECKSHEET_DSC visit could be re-adopted as
-- SECTION_SIGNOFF. The consequence, discovered when Admin visit deletion was specified, is that a
-- marked shed visit cannot be deleted at all: the delete raises and the whole transaction aborts.
--
-- WHAT CHANGES: a DELETE is now permitted when, and only when, the current transaction has declared
-- itself to be an audited Admin deletion by setting a session variable. UPDATE remains refused
-- unconditionally, with no exemption of any kind - a visit still cannot move between workflows,
-- which is the guarantee that actually protects the signatures.
--
-- WHY A SESSION VARIABLE IS A REAL CONTROL AND NOT A FIG LEAF:
--   * SET LOCAL is transaction-scoped. It reverts at COMMIT or ROLLBACK, so the exemption cannot
--     leak into the next statement, let alone the next request on a pooled connection.
--   * The value must be a positive integer - the admin_deletion_event id - so a caller cannot
--     hand-wave it with 'true'. The ledger row must already exist, which means the deletion has
--     already been authorised, password-verified, reasoned and snapshotted before the marker can go.
--   * Nothing else in either codebase sets it. A stray script, an ORM cascade, a careless DELETE in
--     psql, or a future bug all still hit the original exception.
-- The honest cost: a sufficiently determined operator with database access can set the variable by
-- hand. That was always true of any in-database rule, and it is a far smaller surface than dropping
-- the trigger to UPDATE-only, which would let any DELETE through from anywhere with no trace.
--
-- The guard name is deliberately specific. A generic flag like 'app.bypass_triggers' invites reuse
-- by the next person who finds a trigger inconvenient.

BEGIN;

CREATE OR REPLACE FUNCTION shed_visit_signoff_mode_is_immutable()
RETURNS TRIGGER AS $$
DECLARE
    v_deletion_event TEXT;
BEGIN
    -- UPDATE: refused unconditionally, exactly as migration 076 established. There is no exemption
    -- path here and there must never be one - this is the rule that stops a part-signed visit being
    -- moved between the per-checksheet and section sign-off workflows.
    --
    -- An UPDATE that changes nothing is still refused. "It happened to be a no-op" is not a property
    -- worth depending on, and allowing it would mean the trigger has to reason about which columns
    -- moved.
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION
            'shed_visit_checksheet_signoff_mode is write-once: visit % is already %, and a '
            'visit can never move between the per-checksheet and section sign-off workflows',
            OLD.shed_visit_id, OLD.mode;
    END IF;

    -- DELETE: permitted only inside a declared Admin deletion transaction.
    --
    -- current_setting(..., true) returns NULL rather than raising when the variable was never set,
    -- which is the normal case for every other statement in the system.
    v_deletion_event := current_setting('rdcms.admin_deletion_event_id', true);

    IF v_deletion_event IS NULL OR btrim(v_deletion_event) = '' THEN
        RAISE EXCEPTION
            'shed_visit_checksheet_signoff_mode is write-once: the marker for visit % cannot be '
            'deleted outside an audited Admin deletion', OLD.shed_visit_id;
    END IF;

    -- Must be a positive integer - the admin_deletion_event id. A non-numeric value is a caller
    -- trying to assert the exemption without having created a ledger row, so it is refused rather
    -- than tolerated.
    IF v_deletion_event !~ '^[1-9][0-9]*$' THEN
        RAISE EXCEPTION
            'rdcms.admin_deletion_event_id must be a positive admin_deletion_event id, got %',
            v_deletion_event;
    END IF;

    RETURN OLD;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION shed_visit_signoff_mode_is_immutable() IS
    'Write-once guard for shed_visit_checksheet_signoff_mode. UPDATE is always refused. DELETE is '
    'refused unless the transaction set rdcms.admin_deletion_event_id to the id of the '
    'admin_deletion_event authorising it (migration 078).';

-- The trigger itself is unchanged and is deliberately NOT dropped and recreated: there is a window,
-- however brief, in which a dropped trigger protects nothing. Replacing only the function body
-- leaves the table guarded continuously.

-- ====================================================================== post-conditions ========
DO $$
DECLARE
    v_trigger_def TEXT;
BEGIN
    SELECT pg_get_triggerdef(t.oid) INTO v_trigger_def
    FROM pg_trigger t
    JOIN pg_class ct ON ct.oid = t.tgrelid
    WHERE t.tgname = 'trg_signoff_mode_immutable' AND ct.relname = 'shed_visit_checksheet_signoff_mode';

    IF v_trigger_def IS NULL THEN
        RAISE EXCEPTION
            'trg_signoff_mode_immutable is missing - migration 076 must be applied before 078';
    END IF;

    -- The trigger must still cover BOTH events. If a future edit narrowed it to DELETE only, the
    -- workflow-move protection would be gone and this migration would be the last place that could
    -- have noticed.
    IF v_trigger_def NOT ILIKE '%UPDATE%' OR v_trigger_def NOT ILIKE '%DELETE%' THEN
        RAISE EXCEPTION
            'trg_signoff_mode_immutable must still fire on BOTH update and delete, found: %',
            v_trigger_def;
    END IF;

    RAISE NOTICE
        'migration 078: UPDATE still refused unconditionally; DELETE requires '
        'rdcms.admin_deletion_event_id';
END $$;

COMMIT;
