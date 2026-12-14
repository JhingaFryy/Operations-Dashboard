-- 108 - Checksheet Builder drafts (unified Major/Minor checksheet configuration page).
-- Adds ONE new table. No existing table, column, constraint, row or grant is changed.
-- A draft is a JSON document; nothing is written to equipment / mappings / templates / fields /
-- applicability until it is published (one transaction, app/services/checksheet_builder_service.py).
-- Grants: elsbladmin is the application AND nightly-backup role; a table or sequence it cannot read
-- breaks pg_dump (see 097a). Idempotent refusal: fails if the table already exists.
-- Review cycle: DRAFT -> SUBMITTED (author asks an Admin to review) -> RETURNED (Admin asks for a
-- correction, with review_note) -> SUBMITTED ... -> PUBLISHED (Admin only). DISCARDED at any open stage.
-- Locks: the three FOREIGN KEYs take a brief SHARE ROW EXCLUSIVE lock on sections, users and
-- checksheet_templates (blocks writes to them for the few milliseconds the CREATE takes; reads are not
-- blocked). lock_timeout makes the migration fail fast instead of queueing behind a long transaction.
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE TABLE checksheet_builder_drafts (
    id                     SERIAL PRIMARY KEY,
    name                   VARCHAR(100) NOT NULL,
    schedule_family        VARCHAR(10)  NOT NULL,
    section_id             INTEGER REFERENCES sections(id),
    payload                JSONB        NOT NULL,
    status                 VARCHAR(12)  NOT NULL DEFAULT 'DRAFT',
    revision               INTEGER      NOT NULL DEFAULT 1,
    created_by             INTEGER      NOT NULL REFERENCES users(id),
    updated_by             INTEGER      NOT NULL REFERENCES users(id),
    created_at             TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at             TIMESTAMPTZ  NOT NULL DEFAULT now(),
    published_template_id  INTEGER REFERENCES checksheet_templates(id),
    published_by           INTEGER REFERENCES users(id),
    published_at           TIMESTAMPTZ,
    submitted_by           INTEGER REFERENCES users(id),
    submitted_at           TIMESTAMPTZ,
    review_note            TEXT,
    reviewed_by            INTEGER REFERENCES users(id),
    reviewed_at            TIMESTAMPTZ,
    CONSTRAINT chk_builder_draft_status CHECK (status IN ('DRAFT', 'SUBMITTED', 'RETURNED', 'PUBLISHED', 'DISCARDED')),
    CONSTRAINT chk_builder_draft_family CHECK (schedule_family IN ('MAJOR', 'MINOR')),
    CONSTRAINT chk_builder_draft_published CHECK (
        (status = 'PUBLISHED') = (published_template_id IS NOT NULL AND published_at IS NOT NULL)),
    CONSTRAINT chk_builder_draft_returned CHECK (status <> 'RETURNED' OR (review_note IS NOT NULL AND reviewed_by IS NOT NULL))
);
CREATE INDEX ix_checksheet_builder_drafts_section_id ON checksheet_builder_drafts (section_id);
CREATE INDEX ix_checksheet_builder_drafts_status ON checksheet_builder_drafts (status);
GRANT SELECT, INSERT, UPDATE ON checksheet_builder_drafts TO elsbladmin;
GRANT USAGE, SELECT ON SEQUENCE checksheet_builder_drafts_id_seq TO elsbladmin;
COMMIT;
