-- 075_operations_dashboard_handoff_codes.sql
--
-- One table, so a BL-DCMS user can open the Operations Dashboard without logging in again.
--
-- WHY A TABLE AT ALL. BL-DCMS and Operations Dashboard cannot share a session: they sign JWTs
-- with DIFFERENT secrets, put different claims in them (BL carries a session jti bound to a
-- device row; OD is stateless sub/user_id/role), and are served from different origins
-- (BL: the default host; OD: operations.elsbl), so localStorage is not shared either. A token
-- minted by one is meaningless to the other, by design - neither should start trusting the
-- other's signing key. What they DO share is this database and the `users` rows in it, so a
-- short-lived handoff record is the smallest safe bridge.
--
-- WHAT IS AND IS NOT IN THE CODE. `code_hash` is a SHA-256 of the opaque random code; the code
-- itself is never stored, exactly as a password is never stored, so a leaked database row
-- cannot be replayed. The code carries no user data, no role and no secret - it is 32 random
-- bytes and nothing else, and it is exchanged for an identity only by Operations Dashboard
-- calling back over the existing internal-API-key channel. A JWT or a password never appears
-- in a URL at any point.
--
-- SINGLE USE AND SHORT LIVED are enforced by `redeemed_at` and `expires_at`, checked and
-- written in the same transaction that redeems, so two concurrent redemptions cannot both win.
--
-- AUDIT: who minted it, from where, when, and whether it was ever redeemed. Rows are kept after
-- redemption deliberately - a handoff is an authentication event and deleting the evidence on
-- use would leave no trail.
--
--   psql "$PGURL" -X -v ON_ERROR_STOP=1 -f migrations/075_operations_dashboard_handoff_codes.sql

BEGIN;

DO $$
BEGIN
    IF to_regclass('operations_handoff_codes') IS NOT NULL THEN
        RAISE EXCEPTION 'operations_handoff_codes already exists - refusing to re-create it';
    END IF;
    IF to_regclass('users') IS NULL THEN
        RAISE EXCEPTION 'users table not found - wrong database?';
    END IF;
END $$;

CREATE TABLE operations_handoff_codes (
    id              BIGSERIAL PRIMARY KEY,
    -- SHA-256 hex of the opaque code. The code itself is never persisted.
    code_hash       CHAR(64)    NOT NULL,
    -- The identity being handed over. employee_id is the key both applications share.
    user_id         INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    employee_id     VARCHAR(20) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ NOT NULL,
    redeemed_at     TIMESTAMPTZ,
    -- Audit only; never used to make an authorization decision.
    created_ip      VARCHAR(45),
    created_user_agent TEXT,

    CONSTRAINT uq_operations_handoff_code_hash UNIQUE (code_hash),
    -- A TTL longer than a browser redirect needs is a replay window for no benefit.
    CONSTRAINT chk_operations_handoff_ttl CHECK (expires_at > created_at),
    CONSTRAINT chk_operations_handoff_ttl_max CHECK (expires_at <= created_at + INTERVAL '5 minutes')
);

-- Redemption looks a code up by hash and nothing else.
CREATE INDEX idx_operations_handoff_codes_unredeemed
    ON operations_handoff_codes (expires_at)
    WHERE redeemed_at IS NULL;

COMMENT ON TABLE operations_handoff_codes IS
    'Single-use, short-lived codes that hand a BL-DCMS-authenticated identity to the Operations '
    'Dashboard. The code is never stored (only its SHA-256), never contains user data, and is '
    'redeemed server-to-server. Rows are retained after redemption as an authentication audit trail.';

DO $$
DECLARE v_n int;
BEGIN
    SELECT count(*) INTO v_n FROM operations_handoff_codes;
    IF v_n <> 0 THEN RAISE EXCEPTION 'new table is not empty (% rows)', v_n; END IF;
    RAISE NOTICE 'operations_handoff_codes created (empty, single-use, max 5 minute TTL)';
END $$;

COMMIT;
