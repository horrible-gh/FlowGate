-- 235_evidence_delete_bulk_runs.sql (sqlite)
-- flowgate.v02test.0190 (F190-5): a bulk delete / reject of evidence delete requests is carried out by a server thread.
-- Every server process reads the same state: which process carries a request out now (evidence_delete_claims, kept
-- alive by a heartbeat) and each chat block's latest bulk run with its progress and result (evidence_delete_bulk_runs).
-- Additive only: dropping both tables (and their triggers) is a complete rollback.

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

-- One row per chat block: a new run takes the row over once the previous one finished or stopped beating.
CREATE UNIQUE INDEX IF NOT EXISTS uq_edb_block ON evidence_delete_bulk_runs(source_doc_id, block_id);
CREATE INDEX IF NOT EXISTS idx_edb_group ON evidence_delete_bulk_runs(group_id);

-- Match 234: cleanup even on an FK-disabled SQLite connection.
CREATE TRIGGER IF NOT EXISTS trg_edc_request_deleted AFTER DELETE ON evidence_delete_requests
BEGIN DELETE FROM evidence_delete_claims WHERE request_id = OLD.request_id; END;

CREATE TRIGGER IF NOT EXISTS trg_edb_group_deleted AFTER DELETE ON groups
BEGIN DELETE FROM evidence_delete_bulk_runs WHERE group_id = OLD.group_id; END;
