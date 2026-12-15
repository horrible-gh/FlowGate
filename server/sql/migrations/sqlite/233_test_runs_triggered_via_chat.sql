-- 233_test_runs_triggered_via_chat.sql (sqlite)
-- flowgate.v02test.0172 (F172-30): a test run or result a chat AI records for the person who called the chat is kept
-- as triggered_via 'chat' (besides 'ui', a person on the screen, and 'token', the card AI).
-- SQLite cannot alter a CHECK in place, so the table is rebuilt in 074a's order (new table, copy, DROP, rename): no
-- other table references test_runs_new, so test_run_cases.run_id keeps pointing at test_runs. Every column added
-- since 074a (099, 106, 114, 122), all rows and both indexes (052, 194) are kept.
-- DOWN: UPDATE test_runs SET triggered_via = 'token' WHERE triggered_via = 'chat'; then rebuild with the two-value CHECK.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE test_runs_new (
    run_id       TEXT PRIMARY KEY,
    doc_id       TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    revision_no  INTEGER NOT NULL,
    status       TEXT    NOT NULL
                     CHECK (status IN ('running','passed','failed','cancelling','cancelled')),
    triggered_via TEXT   NOT NULL CHECK (triggered_via IN ('ui','token','chat')),
    runner_id    TEXT    NOT NULL,
    case_total   INTEGER NOT NULL DEFAULT 0,
    case_passed  INTEGER NOT NULL DEFAULT 0,
    case_failed  INTEGER NOT NULL DEFAULT 0,
    error        TEXT,
    picked_at    TEXT,
    started_at   TEXT,
    finished_at  TEXT,
    port         INTEGER,
    tsr_doc_id   TEXT REFERENCES documents(doc_id) ON DELETE SET NULL,
    created_at   TEXT    NOT NULL,
    source_root  TEXT,
    source_root_kind TEXT,
    locale       TEXT,
    failure_origin TEXT,
    failure_origin_reviewer_id TEXT,
    failure_origin_findings TEXT,
    failure_origin_comment TEXT,
    failure_origin_reviewed_at TEXT,
    failure_origin_ai_run_id TEXT,
    failure_origin_actual_provider_id TEXT,
    failure_origin_actual_provider_name TEXT,
    contract_version INTEGER,
    overall      TEXT,
    result_meta  TEXT
);

INSERT INTO test_runs_new (
    run_id, doc_id, revision_no, status, triggered_via, runner_id,
    case_total, case_passed, case_failed, error, picked_at, started_at,
    finished_at, port, tsr_doc_id, created_at, source_root, source_root_kind,
    locale, failure_origin, failure_origin_reviewer_id, failure_origin_findings,
    failure_origin_comment, failure_origin_reviewed_at, failure_origin_ai_run_id,
    failure_origin_actual_provider_id, failure_origin_actual_provider_name,
    contract_version, overall, result_meta
)
SELECT
    run_id, doc_id, revision_no, status, triggered_via, runner_id,
    case_total, case_passed, case_failed, error, picked_at, started_at,
    finished_at, port, tsr_doc_id, created_at, source_root, source_root_kind,
    locale, failure_origin, failure_origin_reviewer_id, failure_origin_findings,
    failure_origin_comment, failure_origin_reviewed_at, failure_origin_ai_run_id,
    failure_origin_actual_provider_id, failure_origin_actual_provider_name,
    contract_version, overall, result_meta
FROM test_runs;

DROP TABLE test_runs;

ALTER TABLE test_runs_new RENAME TO test_runs;

CREATE INDEX IF NOT EXISTS idx_test_runs_doc
    ON test_runs(doc_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_test_runs_tsr_doc_id ON test_runs (tsr_doc_id);

COMMIT;

PRAGMA foreign_keys = ON;
