-- 243_test_scenarios.sql (postgres)
-- flowgate.v02test.0198 (F198-6): the test card's cases, runs and reviews move from the TS document to tables.
-- One scenario per test card. A case keeps its own id and definition version, every run and every review is a row.
-- test_case_remarks gets the scenario key (scenario_case_id, because its case_id column holds the case number).
-- Additive only: dropping the seven tables and the two remark columns is a complete rollback.

CREATE TABLE IF NOT EXISTS test_scenarios (
    scenario_id           TEXT    PRIMARY KEY,
    flow_id               TEXT    NOT NULL,
    node_key              TEXT    NOT NULL,
    anchor_doc_id         TEXT    NOT NULL,
    title                 TEXT    NOT NULL DEFAULT '',
    created_via           TEXT    NOT NULL CHECK (created_via IN ('card_cycle', 'human', 'migration')),
    change_seq            INTEGER NOT NULL DEFAULT 0 CHECK (change_seq >= 0),
    approved_snapshot_id  TEXT,
    migrated_from         TEXT,
    created_at            TEXT    NOT NULL,
    updated_at            TEXT    NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_test_scenarios_card   ON test_scenarios(flow_id, node_key);
CREATE UNIQUE INDEX IF NOT EXISTS uq_test_scenarios_anchor ON test_scenarios(anchor_doc_id);

CREATE TABLE IF NOT EXISTS test_cases (
    case_id             TEXT    PRIMARY KEY,
    scenario_id         TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    case_label          TEXT    NOT NULL,
    order_no            INTEGER NOT NULL DEFAULT 0,
    title               TEXT    NOT NULL DEFAULT '',
    category            TEXT,
    content             TEXT,
    case_procedure      TEXT,
    expected            TEXT,
    check_method        TEXT    NOT NULL CHECK (check_method IN ('code', 'manual')),
    checker             TEXT    CHECK (checker IN ('ai', 'human', 'external')),
    run_command         TEXT,
    run_cwd             TEXT,
    automation_ref      TEXT,
    timeout_sec         INTEGER,
    input               TEXT,
    check_points        TEXT,
    test_assets         TEXT,
    required            INTEGER NOT NULL DEFAULT 1 CHECK (required IN (0, 1)),
    definition_version  INTEGER NOT NULL DEFAULT 1 CHECK (definition_version >= 1),
    state               TEXT    NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'removed')),
    removed_at          TEXT,
    removed_by          TEXT,
    created_by          TEXT,
    created_at          TEXT    NOT NULL,
    updated_by          TEXT,
    updated_at          TEXT    NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_test_cases_label ON test_cases(scenario_id, case_label);

CREATE TABLE IF NOT EXISTS test_case_versions (
    case_id             TEXT    NOT NULL REFERENCES test_cases(case_id),
    definition_version  INTEGER NOT NULL CHECK (definition_version >= 1),
    title               TEXT    NOT NULL DEFAULT '',
    required            INTEGER NOT NULL DEFAULT 1 CHECK (required IN (0, 1)),
    content             TEXT,
    case_procedure      TEXT,
    expected            TEXT,
    check_method        TEXT    NOT NULL CHECK (check_method IN ('code', 'manual')),
    checker             TEXT    CHECK (checker IN ('ai', 'human', 'external')),
    run_command         TEXT,
    run_cwd             TEXT,
    automation_ref      TEXT,
    timeout_sec         INTEGER,
    input               TEXT,
    check_points        TEXT,
    test_assets         TEXT,
    changed_by          TEXT,
    changed_at          TEXT    NOT NULL,
    change_note         TEXT,
    source_revision     TEXT,
    restored            INTEGER NOT NULL DEFAULT 1 CHECK (restored IN (0, 1)),
    PRIMARY KEY (case_id, definition_version)
);

CREATE TABLE IF NOT EXISTS test_case_runs (
    exec_id             TEXT    PRIMARY KEY,
    case_id             TEXT    NOT NULL REFERENCES test_cases(case_id),
    scenario_id         TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    definition_version  INTEGER NOT NULL CHECK (definition_version >= 1),
    attempt_id          TEXT,
    actor_kind          TEXT    NOT NULL CHECK (actor_kind IN ('ai', 'human', 'server', 'external')),
    actor_name          TEXT,
    state               TEXT    NOT NULL CHECK (state IN ('running', 'done', 'broken', 'skipped', 'cancelled')),
    outcome             TEXT    CHECK (outcome IN ('pass', 'fail')),
    broken_reason       TEXT,
    skip_reason         TEXT,
    actual              TEXT,
    exit_code           INTEGER,
    duration_ms         INTEGER,
    output_tail         TEXT,
    source_commit       TEXT,
    source_dirty        INTEGER CHECK (source_dirty IN (0, 1)),
    basis_id            TEXT,
    basis_detail        TEXT,
    engine_job_id       TEXT,
    legacy_record       TEXT,
    idempotency_key     TEXT,
    started_at          TEXT    NOT NULL,
    finished_at         TEXT,
    CHECK ((state = 'done') = (outcome IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_test_case_runs_case     ON test_case_runs(case_id, definition_version, started_at);
CREATE INDEX IF NOT EXISTS idx_test_case_runs_scenario ON test_case_runs(scenario_id, started_at);
CREATE INDEX IF NOT EXISTS idx_test_case_runs_job      ON test_case_runs(engine_job_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_test_case_runs_idem ON test_case_runs(case_id, idempotency_key);

CREATE TABLE IF NOT EXISTS test_case_evidence (
    evidence_id      TEXT    PRIMARY KEY,
    scenario_id      TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    case_id          TEXT    NOT NULL REFERENCES test_cases(case_id),
    exec_id          TEXT    REFERENCES test_case_runs(exec_id),
    link_state       TEXT    NOT NULL CHECK (link_state IN ('bound', 'unbound')),
    attachment_id    BIGINT  NOT NULL,
    kind             TEXT    NOT NULL CHECK (kind IN ('input', 'log', 'output', 'screenshot', 'file', 'url', 'manual_note')),
    content_sha256   TEXT,
    created_by_kind  TEXT    NOT NULL CHECK (created_by_kind IN ('server', 'ai', 'human', 'external')),
    legacy_tag       TEXT,
    state            TEXT    NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'delete_requested', 'deleted')),
    created_by       TEXT,
    created_at       TEXT    NOT NULL,
    CHECK ((link_state = 'bound') = (exec_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_test_case_evidence_run  ON test_case_evidence(exec_id, content_sha256);
CREATE INDEX IF NOT EXISTS idx_test_case_evidence_case ON test_case_evidence(case_id, link_state);
CREATE INDEX IF NOT EXISTS idx_test_case_evidence_att  ON test_case_evidence(attachment_id);

CREATE TABLE IF NOT EXISTS test_case_reviews (
    review_id           TEXT    PRIMARY KEY,
    case_id             TEXT    NOT NULL REFERENCES test_cases(case_id),
    scenario_id         TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    exec_id             TEXT    REFERENCES test_case_runs(exec_id),
    definition_version  INTEGER NOT NULL CHECK (definition_version >= 1),
    verdict             TEXT    NOT NULL CHECK (verdict IN ('pass', 'fail')),
    note                TEXT,
    reviewer_kind       TEXT    NOT NULL CHECK (reviewer_kind IN ('ai', 'human')),
    reviewer_name       TEXT,
    review_round_ref    TEXT,
    legacy_record       TEXT,
    created_at          TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_test_case_reviews_case     ON test_case_reviews(case_id, created_at);
CREATE INDEX IF NOT EXISTS idx_test_case_reviews_run      ON test_case_reviews(exec_id);
CREATE INDEX IF NOT EXISTS idx_test_case_reviews_scenario ON test_case_reviews(scenario_id, created_at);

CREATE TABLE IF NOT EXISTS test_scenario_approvals (
    snapshot_id    TEXT    PRIMARY KEY,
    scenario_id    TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    change_seq     INTEGER NOT NULL CHECK (change_seq >= 0),
    approval_kind  TEXT    NOT NULL CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'human', 'migrated')),
    cases          TEXT    NOT NULL,
    approved_by    TEXT,
    approved_at    TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_test_scenario_approvals_scenario ON test_scenario_approvals(scenario_id, approved_at);

ALTER TABLE test_case_remarks ADD COLUMN scenario_id TEXT;
ALTER TABLE test_case_remarks ADD COLUMN scenario_case_id TEXT;
CREATE INDEX IF NOT EXISTS idx_test_case_remarks_scenario ON test_case_remarks(scenario_id, scenario_case_id);

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP INDEX idx_test_case_remarks_scenario
-- ALTER TABLE test_case_remarks DROP COLUMN scenario_case_id
-- ALTER TABLE test_case_remarks DROP COLUMN scenario_id
-- DROP TABLE test_scenario_approvals, test_case_reviews, test_case_evidence, test_case_runs,
--   test_case_versions, test_cases, test_scenarios (in this order)
-- ── END DOWN ─────────────────────────────────────────────────────────────────
