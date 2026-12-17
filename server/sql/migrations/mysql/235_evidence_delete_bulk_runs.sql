-- 235_evidence_delete_bulk_runs.sql (mysql)
-- flowgate.v02test.0190 (F190-5): evidence delete claims and bulk runs. See the sqlite file for the rationale.
-- Additive only: dropping evidence_delete_claims and evidence_delete_bulk_runs is a complete rollback. MySQL has no
-- CREATE INDEX IF NOT EXISTS, so the indexes are declared inside CREATE TABLE IF NOT EXISTS (same names and columns).

CREATE TABLE IF NOT EXISTS evidence_delete_claims (
    request_id      VARCHAR(64)   NOT NULL,
    owner           VARCHAR(64)   NOT NULL,
    heartbeat_at    VARCHAR(40)   NOT NULL,
    PRIMARY KEY (request_id),
    KEY idx_edc_owner (owner),
    CONSTRAINT fk_edc_request FOREIGN KEY (request_id) REFERENCES evidence_delete_requests(request_id) ON DELETE CASCADE
) ROW_FORMAT=DYNAMIC;

CREATE TABLE IF NOT EXISTS evidence_delete_bulk_runs (
    bulk_id         VARCHAR(64)   NOT NULL,
    source_doc_id   VARCHAR(191)  NOT NULL,
    block_id        VARCHAR(64)   NOT NULL,
    project_id      VARCHAR(191)  NOT NULL,
    group_id        VARCHAR(191)  NOT NULL,
    decision        VARCHAR(16)   NOT NULL,
    state           VARCHAR(16)   NOT NULL,
    total           INTEGER       NOT NULL DEFAULT 0,
    processed       INTEGER       NOT NULL DEFAULT 0,
    done            INTEGER       NOT NULL DEFAULT 0,
    skipped         INTEGER       NOT NULL DEFAULT 0,
    failed          INTEGER       NOT NULL DEFAULT 0,
    started_at      VARCHAR(40)   NOT NULL,
    finished_at     VARCHAR(40)   NULL,
    heartbeat_at    VARCHAR(40)   NOT NULL,
    PRIMARY KEY (bulk_id),
    UNIQUE KEY uq_edb_block (source_doc_id, block_id),
    KEY idx_edb_group (group_id),
    CONSTRAINT fk_edb_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE,
    CONSTRAINT ck_edb_decision CHECK (decision IN ('delete', 'reject')),
    CONSTRAINT ck_edb_state CHECK (state IN ('running', 'finished'))
) ROW_FORMAT=DYNAMIC;
