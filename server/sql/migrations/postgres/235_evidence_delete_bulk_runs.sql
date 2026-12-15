-- 235_evidence_delete_bulk_runs.sql (postgres)
-- flowgate.v02test.0190 (F190-5): evidence delete claims and bulk runs. See the sqlite file for the rationale.
-- Additive only: dropping evidence_delete_claims and evidence_delete_bulk_runs is a complete rollback.

CREATE TABLE IF NOT EXISTS evidence_delete_claims (
    request_id      TEXT    PRIMARY KEY REFERENCES evidence_delete_requests(request_id) ON DELETE CASCADE,
    owner           TEXT    NOT NULL,
    heartbeat_at    TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_edc_owner ON evidence_delete_claims(owner);

CREATE TABLE IF NOT EXISTS evidence_delete_bulk_runs (
    bulk_id         TEXT    PRIMARY KEY,
    source_doc_id   TEXT    NOT NULL,
    block_id        TEXT    NOT NULL,
    project_id      TEXT    NOT NULL,
    group_id        TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    decision        TEXT    NOT NULL CHECK (decision IN ('delete', 'reject')),
    state           TEXT    NOT NULL CHECK (state IN ('running', 'finished')),
    total           INTEGER NOT NULL DEFAULT 0,
    processed       INTEGER NOT NULL DEFAULT 0,
    done            INTEGER NOT NULL DEFAULT 0,
    skipped         INTEGER NOT NULL DEFAULT 0,
    failed          INTEGER NOT NULL DEFAULT 0,
    started_at      TEXT    NOT NULL,
    finished_at     TEXT,
    heartbeat_at    TEXT    NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_edb_block ON evidence_delete_bulk_runs(source_doc_id, block_id);
CREATE INDEX IF NOT EXISTS idx_edb_group ON evidence_delete_bulk_runs(group_id);
