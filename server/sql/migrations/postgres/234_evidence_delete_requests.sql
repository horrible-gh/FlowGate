-- 234_evidence_delete_requests.sql (postgres)
-- flowgate.v02test.0172 (F172-38): chat AI evidence delete requests. See the sqlite file for the rationale.
-- Additive only: dropping evidence_delete_requests is a complete rollback.

CREATE TABLE IF NOT EXISTS evidence_delete_requests (
    request_id      TEXT    PRIMARY KEY,
    project_id      TEXT    NOT NULL,
    group_id        TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    source_doc_id   TEXT,
    ai_run_id       TEXT,
    token_id        TEXT,
    requested_by    TEXT,
    provider_name   TEXT,
    run_start_seq   INTEGER,
    note            TEXT,
    ts_doc_id       TEXT    NOT NULL,
    card_name       TEXT,
    case_id         TEXT,
    attempt         INTEGER,
    kind            TEXT,
    evidence_key    TEXT    NOT NULL,
    filename        TEXT,
    size            BIGINT  NOT NULL DEFAULT 0 CHECK (size >= 0),
    content_type    TEXT,
    content_sha256  TEXT,
    status          TEXT    NOT NULL CHECK (status IN ('pending', 'deleting', 'deleted', 'skipped', 'rejected', 'expired', 'failed')),
    pending_slot    TEXT,
    result_code     TEXT,
    decided_by      TEXT,
    decided_at      TEXT,
    expires_at      TEXT    NOT NULL,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_edr_status_expires ON evidence_delete_requests(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_edr_source_doc     ON evidence_delete_requests(source_doc_id, created_at);
CREATE INDEX IF NOT EXISTS idx_edr_ts_status      ON evidence_delete_requests(ts_doc_id, status);
CREATE INDEX IF NOT EXISTS idx_edr_project_status ON evidence_delete_requests(project_id, status);
CREATE INDEX IF NOT EXISTS idx_edr_group          ON evidence_delete_requests(group_id);
-- One pending request per file (scenario, key, bytes): the slot is set while pending and cleared on every move out of
-- pending, so two server processes asking at once cannot store two (NULLs never clash).
CREATE UNIQUE INDEX IF NOT EXISTS uq_edr_pending_slot ON evidence_delete_requests(pending_slot);
