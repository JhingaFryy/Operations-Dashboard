-- 076_minor_inspection_section_signoff.sql
--
-- ONE DSC per Minor Inspection SECTION, instead of one per equipment checksheet.
--
-- WHAT CHANGES, AND WHAT DELIBERATELY DOES NOT.
-- Nothing about an existing checksheet_header row changes. Individual Minor Inspection equipment
-- checksheets remain independent working/audit records, they are never merged, copied into a
-- combined header, or deleted. What is added is a SECTION-LEVEL artifact that pins the exact
-- individual checksheets a Supervisor signed, and carries the single DSC for all of them.
--
-- WHY A SEPARATE SIGNATURE TABLE RATHER THAN digital_signatures.
-- digital_signatures.checksheet_id is NOT NULL and UNIQUE - the table is 1:1 with one
-- checksheet_header row, by construction. A section sign-off is not a checksheet, so it cannot
-- have a row there without making that column nullable, which would weaken the guarantee that
-- every existing signature belongs to exactly one checksheet. The DSC columns below are therefore
-- a deliberate parallel of digital_signatures' own columns, with the SAME types and the same
-- reasoning behind them (certificate_subject/issuer are TEXT because an X.501 DN has no fixed
-- upper bound - see migrations/016 and the production incident it records).
--
-- WHY ONLY MINOR. Major, TB, TA and standalone performas keep the existing per-checksheet
-- approve-and-sign behaviour untouched. That is enforced here by chk_signoff_minor_only on the
-- mapping table: a checksheet may only be pinned to a sign-off if it is a MINOR
-- SCHEDULE_INSPECTION equipment instance (minor_inspection_equipment_id IS NOT NULL, which
-- chk_checksheet_minor_inspection_identity already ties to MINOR + SCHEDULE_INSPECTION).
--
-- HISTORICAL COMPATIBILITY. Minor checksheets already individually DSC-signed under the old
-- workflow keep their digital_signatures row, their signed PDF and their APPROVED status. This
-- migration backfills NOTHING and invalidates NOTHING. The cutover marker is
-- shed_visit_checksheet_signoff_mode below: a visit is governed by the new workflow only if it
-- has a row there saying so, and rows are written only for visits frozen after this migration.
-- An old visit therefore never acquires a section sign-off requirement retroactively.
--
-- ONE ACTIVE SIGN-OFF PER (visit, section) is enforced by uq_minor_signoff_visit_section. There
-- is no versioning: a signed section is final, and any future correction/reopen process is out of
-- scope (it would add a superseded_by column rather than relax this constraint).
--
--   psql "$PGURL" -X -v ON_ERROR_STOP=1 -f migrations/076_minor_inspection_section_signoff.sql

BEGIN;

-- ---------------------------------------------------------------------------------------------
-- Pre-flight. Refuses rather than half-applies.
-- ---------------------------------------------------------------------------------------------
DO $$
BEGIN
    IF to_regclass('minor_inspection_section_signoff') IS NOT NULL THEN
        RAISE EXCEPTION 'minor_inspection_section_signoff already exists - refusing to re-create it';
    END IF;
    IF to_regclass('minor_inspection_section_signoff_checksheet') IS NOT NULL THEN
        RAISE EXCEPTION 'minor_inspection_section_signoff_checksheet already exists - refusing to re-create it';
    END IF;
    IF to_regclass('shed_visit_checksheet_signoff_mode') IS NOT NULL THEN
        RAISE EXCEPTION 'shed_visit_checksheet_signoff_mode already exists - refusing to re-create it';
    END IF;

    -- Wrong-database guards: every table this migration references by FK must already exist.
    IF to_regclass('checksheet_header') IS NULL THEN
        RAISE EXCEPTION 'checksheet_header not found - wrong database?';
    END IF;
    IF to_regclass('sections') IS NULL THEN
        RAISE EXCEPTION 'sections not found - wrong database?';
    END IF;
    IF to_regclass('users') IS NULL THEN
        RAISE EXCEPTION 'users not found - wrong database?';
    END IF;
    IF to_regclass('minor_inspection_equipment') IS NULL THEN
        RAISE EXCEPTION 'minor_inspection_equipment not found - migration 028 must be applied first';
    END IF;
    IF to_regclass('digital_signatures') IS NULL THEN
        RAISE EXCEPTION 'digital_signatures not found - the DSC subsystem must already exist';
    END IF;
END $$;

-- ---------------------------------------------------------------------------------------------
-- The section-level sign-off artifact.
-- ---------------------------------------------------------------------------------------------
CREATE TABLE minor_inspection_section_signoff (
    id                          BIGSERIAL PRIMARY KEY,

    -- Visit identity, not loco_number + schedule text: the same locomotive has IA many times over
    -- its life, and only shed_visit_id distinguishes those. Deliberately NOT a foreign key - that
    -- table belongs to Operations Dashboard; same cross-system convention and same reasoning as
    -- checksheet_header.shed_visit_id (see migrations/021).
    shed_visit_id               BIGINT      NOT NULL,
    section_id                  INTEGER     NOT NULL REFERENCES sections(id),

    -- Immutable audit snapshots, taken at signing time. These duplicate values that are otherwise
    -- derivable, and that is the point: the signed PDF asserts them, so the record of what was
    -- signed must not change when a locomotive is renumbered or a schedule is corrected later.
    schedule_variant            VARCHAR(20) NOT NULL,
    technology                  VARCHAR(20) NOT NULL,
    locomotive_id               INTEGER     NOT NULL REFERENCES locomotives(id),
    locomotive_number_snapshot  VARCHAR(50) NOT NULL,
    section_name_snapshot       VARCHAR(100) NOT NULL,

    status                      VARCHAR(20) NOT NULL,

    -- Who signed, denormalized at signing time - same convention as digital_signatures.
    signed_by_user_id           INTEGER     REFERENCES users(id),
    signed_by_name              VARCHAR(100),
    signed_by_employee_id       VARCHAR(20),
    signed_at                   TIMESTAMP,

    -- The combined PDF, stored exactly like a signed checksheet PDF: a path into the backend's
    -- PRIVATE storage directory (backend/storage/pdfs), never a web-served location. Released
    -- only through an authenticated route that re-confines the path - see signed_document_service.
    signed_pdf_path             TEXT,
    document_hash               VARCHAR(128),

    -- DSC metadata, mirroring digital_signatures column for column (TEXT for the DNs - X.501 has
    -- no length bound; see migrations/016).
    certificate_subject         TEXT,
    certificate_issuer          TEXT,
    certificate_serial_number   VARCHAR(100),
    certificate_thumbprint      VARCHAR(128),
    certificate_valid_from      TIMESTAMP,
    certificate_valid_to        TIMESTAMP,
    signature_hash              VARCHAR(128),
    verification_status         VARCHAR(30),
    provider                    VARCHAR(30),

    created_at                  TIMESTAMP   NOT NULL DEFAULT now(),
    updated_at                  TIMESTAMP   NOT NULL DEFAULT now(),

    CONSTRAINT chk_minor_signoff_status
        CHECK (status IN ('READY_TO_SIGN', 'SIGNED')),

    -- A SIGNED row is fully populated or it is not SIGNED. This is what stops a partially-written
    -- signature (PDF stored but certificate columns empty, or vice versa) from ever being read
    -- back as a valid signed artifact. READY_TO_SIGN rows carry none of it.
    CONSTRAINT chk_minor_signoff_signed_completeness CHECK (
        (status = 'READY_TO_SIGN'
            AND signed_by_user_id IS NULL AND signed_at IS NULL AND signed_pdf_path IS NULL
            AND document_hash IS NULL AND certificate_thumbprint IS NULL
            AND signature_hash IS NULL AND verification_status IS NULL AND provider IS NULL)
        OR
        (status = 'SIGNED'
            AND signed_by_user_id IS NOT NULL AND signed_by_name IS NOT NULL
            AND signed_by_employee_id IS NOT NULL AND signed_at IS NOT NULL
            AND signed_pdf_path IS NOT NULL AND document_hash IS NOT NULL
            AND certificate_subject IS NOT NULL AND certificate_issuer IS NOT NULL
            AND certificate_serial_number IS NOT NULL AND certificate_thumbprint IS NOT NULL
            AND certificate_valid_from IS NOT NULL AND certificate_valid_to IS NOT NULL
            AND signature_hash IS NOT NULL AND verification_status IS NOT NULL
            AND provider IS NOT NULL)
    ),

    CONSTRAINT chk_minor_signoff_variant
        CHECK (schedule_variant IN ('IA', 'IA0', 'IB', 'IC', 'IC0')),
    CONSTRAINT chk_minor_signoff_technology
        CHECK (technology IN ('3_PHASE', 'CONVENTIONAL'))
);

-- One sign-off per section per visit. This is what makes a duplicate concurrent sign impossible
-- at the storage layer, not merely unlikely: the losing transaction fails on this index even if
-- both passed their eligibility checks at the same instant.
CREATE UNIQUE INDEX uq_minor_signoff_visit_section
    ON minor_inspection_section_signoff (shed_visit_id, section_id);

CREATE INDEX ix_minor_signoff_visit    ON minor_inspection_section_signoff (shed_visit_id);
CREATE INDEX ix_minor_signoff_section  ON minor_inspection_section_signoff (section_id, status);
CREATE INDEX ix_minor_signoff_signer   ON minor_inspection_section_signoff (signed_by_user_id);

-- ---------------------------------------------------------------------------------------------
-- Exactly which checksheets were signed.
-- ---------------------------------------------------------------------------------------------
--
-- WHY THIS TABLE EXISTS. Without it, "which checksheets does this signature cover?" would have to
-- be answered by re-running a live query at read time - and that query would silently return a
-- DIFFERENT set than the one actually signed as soon as anything about the section changed. The
-- signature is a commitment to specific rows, so those rows are pinned here in the same
-- transaction that writes the signature.
CREATE TABLE minor_inspection_section_signoff_checksheet (
    signoff_id            BIGINT  NOT NULL
        REFERENCES minor_inspection_section_signoff(id) ON DELETE CASCADE,
    checksheet_header_id  INTEGER NOT NULL
        REFERENCES checksheet_header(id),

    -- Snapshot of the equipment ordering used in the signed PDF, so the document can be
    -- re-rendered in its signed order for audit even if display_order is reconfigured later.
    display_order         INTEGER NOT NULL,

    created_at            TIMESTAMP NOT NULL DEFAULT now(),

    PRIMARY KEY (signoff_id, checksheet_header_id)
);

-- A checksheet belongs to at most ONE section sign-off, ever. Two sign-offs claiming the same
-- individual checksheet would make "what was signed" ambiguous.
CREATE UNIQUE INDEX uq_minor_signoff_checksheet_once
    ON minor_inspection_section_signoff_checksheet (checksheet_header_id);

CREATE INDEX ix_minor_signoff_checksheet_signoff
    ON minor_inspection_section_signoff_checksheet (signoff_id, display_order);

-- MINOR ONLY, enforced in the database rather than only in the service layer. A trigger rather
-- than a CHECK because the condition lives on the referenced checksheet_header row.
CREATE OR REPLACE FUNCTION minor_signoff_checksheet_is_minor()
RETURNS TRIGGER AS $$
DECLARE
    v_minor_equipment_id INTEGER;
BEGIN
    SELECT minor_inspection_equipment_id INTO v_minor_equipment_id
    FROM checksheet_header WHERE id = NEW.checksheet_header_id;

    IF v_minor_equipment_id IS NULL THEN
        RAISE EXCEPTION
            'checksheet_header #% is not a Minor Inspection equipment instance and cannot be '
            'pinned to a section sign-off', NEW.checksheet_header_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_minor_signoff_checksheet_is_minor
    BEFORE INSERT OR UPDATE ON minor_inspection_section_signoff_checksheet
    FOR EACH ROW EXECUTE FUNCTION minor_signoff_checksheet_is_minor();

-- ---------------------------------------------------------------------------------------------
-- Cutover marker: which workflow governs a given visit.
-- ---------------------------------------------------------------------------------------------
--
-- A visit with NO row here is governed by the OLD workflow: its Minor checksheets are approved by
-- individual DSC exactly as before, and no section sign-off is required or offered. That is the
-- default for every visit that exists today, which is precisely why nothing historical changes.
--
-- A row with mode = 'SECTION_SIGNOFF' opts that visit into the new workflow. Rows are written by
-- the application when a visit's work package is frozen, from this migration forward - never
-- backfilled onto an open visit, because a visit part-way through the old workflow would
-- otherwise suddenly need a sign-off for checksheets that were already individually signed.
CREATE TABLE shed_visit_checksheet_signoff_mode (
    shed_visit_id  BIGINT      PRIMARY KEY,
    mode           VARCHAR(30) NOT NULL,
    created_at     TIMESTAMP   NOT NULL DEFAULT now(),

    CONSTRAINT chk_signoff_mode
        CHECK (mode IN ('PER_CHECKSHEET_DSC', 'SECTION_SIGNOFF'))
);

-- A VISIT'S MODE IS WRITE-ONCE, ENFORCED BY THE DATABASE.
--
-- The production audit (2026-09-29) found many visits that are PARTLY individually signed - e.g.
-- visit 25 (IC, M2-HR) with 17 required checksheets of which 9 already carry their own DSC, and
-- visit 30 (IA, M2-HR) with 17 required and 2 signed. For such a visit, "switch it to the section
-- workflow" is not a migration, it is a contradiction: the already-signed half cannot be pulled
-- into a combined document without invalidating signatures that are legally valid records.
--
-- The application only ever INSERTs here (see assign_signoff_mode), but an application rule is not
-- a guarantee - a stray UPDATE from a console, a script, or a future change would silently move a
-- visit between workflows. This trigger makes that impossible rather than merely unlikely, and
-- refuses DELETE for the same reason: deleting the row would make a marked visit look unmarked,
-- which is exactly how a PER_CHECKSHEET_DSC visit could be re-adopted as SECTION_SIGNOFF.
--
-- An UPDATE that changes nothing is still refused. "It happened to be a no-op" is not a property
-- worth depending on, and allowing it would mean the trigger has to reason about which columns
-- moved.
CREATE OR REPLACE FUNCTION shed_visit_signoff_mode_is_immutable()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION
            'shed_visit_checksheet_signoff_mode is write-once: visit % is already %, and a '
            'visit can never move between the per-checksheet and section sign-off workflows',
            OLD.shed_visit_id, OLD.mode;
    END IF;
    RAISE EXCEPTION
        'shed_visit_checksheet_signoff_mode is write-once: the marker for visit % cannot be '
        'deleted', OLD.shed_visit_id;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_signoff_mode_immutable
    BEFORE UPDATE OR DELETE ON shed_visit_checksheet_signoff_mode
    FOR EACH ROW EXECUTE FUNCTION shed_visit_signoff_mode_is_immutable();

-- ---------------------------------------------------------------------------------------------
-- NOTHING HISTORICAL IS TOUCHED.
-- ---------------------------------------------------------------------------------------------
--
-- Stated as an executable assertion rather than a comment, so a future edit that adds a backfill
-- to this file fails here instead of shipping. Every existing visit stays unmarked, and therefore
-- stays on the old per-checksheet workflow; it acquires a PER_CHECKSHEET_DSC marker only if and
-- when someone creates another Minor checksheet for it.
DO $$
DECLARE
    v_signoffs  BIGINT;
    v_pinned    BIGINT;
    v_modes     BIGINT;
BEGIN
    SELECT count(*) INTO v_signoffs FROM minor_inspection_section_signoff;
    SELECT count(*) INTO v_pinned   FROM minor_inspection_section_signoff_checksheet;
    SELECT count(*) INTO v_modes    FROM shed_visit_checksheet_signoff_mode;

    IF v_signoffs <> 0 OR v_pinned <> 0 OR v_modes <> 0 THEN
        RAISE EXCEPTION
            'migration 076 must create EMPTY tables - found % signoff(s), % pinned checksheet(s), '
            '% mode row(s). It backfills nothing.', v_signoffs, v_pinned, v_modes;
    END IF;
END $$;

COMMIT;
