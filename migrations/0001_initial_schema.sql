-- 0001_initial_schema.sql
-- Versioned schema for procurement document feed, deduplication, and latest document state.

CREATE TABLE IF NOT EXISTS events (
    company_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    operation TEXT NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier TEXT NULL,
    visibility TEXT NULL CHECK (visibility IS NULL OR visibility IN ('operations', 'finance')),
    excerpt TEXT NULL,
    payload_hash TEXT NOT NULL,
    business_hash TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('pending', 'applied', 'stale', 'duplicate_revision')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (company_id, event_id),
    CONSTRAINT events_operation_fields_check CHECK (
        (operation = 'upsert' AND supplier IS NOT NULL AND visibility IS NOT NULL AND excerpt IS NOT NULL)
        OR
        (operation = 'withdraw' AND supplier IS NULL AND visibility IS NULL AND excerpt IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS document_revisions (
    company_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    business_hash TEXT NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier TEXT NULL,
    visibility TEXT NULL CHECK (visibility IS NULL OR visibility IN ('operations', 'finance')),
    excerpt TEXT NULL,
    first_event_id TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (company_id, document_id, revision),
    CONSTRAINT doc_rev_operation_fields_check CHECK (
        (operation = 'upsert' AND supplier IS NOT NULL AND visibility IS NOT NULL AND excerpt IS NOT NULL)
        OR
        (operation = 'withdraw' AND supplier IS NULL AND visibility IS NULL AND excerpt IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS documents (
    company_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    current_revision INTEGER NOT NULL CHECK (current_revision > 0),
    operation TEXT NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier TEXT NULL,
    visibility TEXT NULL CHECK (visibility IS NULL OR visibility IN ('operations', 'finance')),
    excerpt TEXT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (company_id, document_id),
    CONSTRAINT documents_operation_fields_check CHECK (
        (operation = 'upsert' AND supplier IS NOT NULL AND visibility IS NOT NULL AND excerpt IS NOT NULL)
        OR
        (operation = 'withdraw' AND supplier IS NULL AND visibility IS NULL AND excerpt IS NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_documents_company_supplier_lookup
    ON documents (company_id, LOWER(BTRIM(supplier)))
    WHERE operation = 'upsert';
