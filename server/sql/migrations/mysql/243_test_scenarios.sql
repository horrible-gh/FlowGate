-- 243_test_scenarios.sql (mysql)
-- flowgate.v02test.0198 (F198-6): the test card's cases, runs and reviews move from the TS document to tables.
-- See the sqlite file for the rationale. MySQL has no CREATE INDEX IF NOT EXISTS, so the indexes are declared inside
-- CREATE TABLE IF NOT EXISTS (same names and columns as the other dialects). The case's procedure column is
-- case_procedure because PROCEDURE is a MySQL reserved word.
-- Additive only: dropping the seven tables and the two remark columns is a complete rollback.

CREATE TABLE IF NOT EXISTS test_scenarios (
    scenario_id           VARCHAR(64)   NOT NULL,
    flow_id               VARCHAR(191)  NOT NULL,
    node_key              VARCHAR(191)  NOT NULL,
    anchor_doc_id         VARCHAR(191)  NOT NULL,
    title                 VARCHAR(512)  NOT NULL DEFAULT '',
    created_via           VARCHAR(16)   NOT NULL,
    change_seq            INTEGER       NOT NULL DEFAULT 0,
    approved_snapshot_id  VARCHAR(64)   NULL,
    migrated_from         TEXT          NULL,
    created_at            VARCHAR(40)   NOT NULL,
    updated_at            VARCHAR(40)   NOT NULL,
    PRIMARY KEY (scenario_id),
    UNIQUE KEY uq_test_scenarios_card (flow_id, node_key),
    UNIQUE KEY uq_test_scenarios_anchor (anchor_doc_id),
    CONSTRAINT ck_tsn_created_via CHECK (created_via IN ('card_cycle', 'human', 'migration')),
    CONSTRAINT ck_tsn_change_seq CHECK (change_seq >= 0)
) ROW_FORMAT=DYNAMIC;

CREATE TABLE IF NOT EXISTS test_cases (
    case_id             VARCHAR(64)   NOT NULL,
    scenario_id         VARCHAR(64)   NOT NULL,
    case_label          VARCHAR(191)  NOT NULL,
    order_no            INTEGER       NOT NULL DEFAULT 0,
    title               VARCHAR(512)  NOT NULL DEFAULT '',
    category            VARCHAR(191)  NULL,
    content             TEXT          NULL,
    case_procedure      TEXT          NULL,
    expected            TEXT          NULL,
    check_method        VARCHAR(16)   NOT NULL,
    checker             VARCHAR(16)   NULL,
    run_command         TEXT          NULL,
    run_cwd             VARCHAR(1024) NULL,
    automation_ref      TEXT          NULL,
    timeout_sec         INTEGER       NULL,
    input               TEXT          NULL,
    check_points        TEXT          NULL,
    test_assets         TEXT          NULL,
    required            INTEGER       NOT NULL DEFAULT 1,
    definition_version  INTEGER       NOT NULL DEFAULT 1,
    state               VARCHAR(16)   NOT NULL DEFAULT 'active',
    removed_at          VARCHAR(40)   NULL,
    removed_by          VARCHAR(191)  NULL,
    created_by          VARCHAR(191)  NULL,
    created_at          VARCHAR(40)   NOT NULL,
    updated_by          VARCHAR(191)  NULL,
    updated_at          VARCHAR(40)   NOT NULL,
    PRIMARY KEY (case_id),
    UNIQUE KEY uq_test_cases_label (scenario_id, case_label),
    CONSTRAINT fk_tc_scenario FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id),
    CONSTRAINT ck_tc_check_method CHECK (check_method IN ('code', 'manual')),
    CONSTRAINT ck_tc_checker CHECK (checker IN ('ai', 'human', 'external')),
    CONSTRAINT ck_tc_required CHECK (required IN (0, 1)),
    CONSTRAINT ck_tc_version CHECK (definition_version >= 1),
    CONSTRAINT ck_tc_state CHECK (state IN ('active', 'removed'))
) ROW_FORMAT=DYNAMIC;

CREATE TABLE IF NOT EXISTS test_case_versions (
    case_id             VARCHAR(64)   NOT NULL,
    definition_version  INTEGER       NOT NULL,
    title               VARCHAR(512)  NOT NULL DEFAULT '',
    required            INTEGER       NOT NULL DEFAULT 1,
    content             TEXT          NULL,
    case_procedure      TEXT          NULL,
    expected            TEXT          NULL,
    check_method        VARCHAR(16)   NOT NULL,
    checker             VARCHAR(16)   NULL,
    run_command         TEXT          NULL,
    run_cwd             VARCHAR(1024) NULL,
    automation_ref      TEXT          NULL,
    timeout_sec         INTEGER       NULL,
    input               TEXT          NULL,
    check_points        TEXT          NULL,
    test_assets         TEXT          NULL,
    changed_by          VARCHAR(191)  NULL,
    changed_at          VARCHAR(40)   NOT NULL,
    change_note         TEXT          NULL,
    source_revision     TEXT          NULL,
    restored            INTEGER       NOT NULL DEFAULT 1,
    PRIMARY KEY (case_id, definition_version),
    CONSTRAINT fk_tcv_case FOREIGN KEY (case_id) REFERENCES test_cases(case_id),
    CONSTRAINT ck_tcv_version CHECK (definition_version >= 1),
    CONSTRAINT ck_tcv_required CHECK (required IN (0, 1)),
    CONSTRAINT ck_tcv_check_method CHECK (check_method IN ('code', 'manual')),
    CONSTRAINT ck_tcv_checker CHECK (checker IN ('ai', 'human', 'external')),
    CONSTRAINT ck_tcv_restored CHECK (restored IN (0, 1))
) ROW_FORMAT=DYNAMIC;

CREATE TABLE IF NOT EXISTS test_case_runs (
    exec_id             VARCHAR(64)   NOT NULL,
    case_id             VARCHAR(64)   NOT NULL,
    scenario_id         VARCHAR(64)   NOT NULL,
    definition_version  INTEGER       NOT NULL,
    attempt_id          VARCHAR(191)  NULL,
    actor_kind          VARCHAR(16)   NOT NULL,
    actor_name          VARCHAR(255)  NULL,
    state               VARCHAR(16)   NOT NULL,
    outcome             VARCHAR(16)   NULL,
    broken_reason       TEXT          NULL,
    skip_reason         TEXT          NULL,
    actual              TEXT          NULL,
    exit_code           INTEGER       NULL,
    duration_ms         BIGINT        NULL,
    output_tail         TEXT          NULL,
    source_commit       VARCHAR(64)   NULL,
    source_dirty        INTEGER       NULL,
    basis_id            VARCHAR(191)  NULL,
    basis_detail        TEXT          NULL,
    engine_job_id       VARCHAR(191)  NULL,
    legacy_record       TEXT          NULL,
    idempotency_key     VARCHAR(191)  NULL,
    started_at          VARCHAR(40)   NOT NULL,
    finished_at         VARCHAR(40)   NULL,
    PRIMARY KEY (exec_id),
    KEY idx_test_case_runs_case (case_id, definition_version, started_at),
    KEY idx_test_case_runs_scenario (scenario_id, started_at),
    KEY idx_test_case_runs_job (engine_job_id),
    UNIQUE KEY uq_test_case_runs_idem (case_id, idempotency_key),
    CONSTRAINT fk_tcx_case FOREIGN KEY (case_id) REFERENCES test_cases(case_id),
    CONSTRAINT fk_tcx_scenario FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id),
    CONSTRAINT ck_tcx_version CHECK (definition_version >= 1),
    CONSTRAINT ck_tcx_actor_kind CHECK (actor_kind IN ('ai', 'human', 'server', 'external')),
    CONSTRAINT ck_tcx_state CHECK (state IN ('running', 'done', 'broken', 'skipped', 'cancelled')),
    CONSTRAINT ck_tcx_outcome CHECK (outcome IN ('pass', 'fail')),
    CONSTRAINT ck_tcx_source_dirty CHECK (source_dirty IN (0, 1)),
    CONSTRAINT ck_tcx_done_outcome CHECK ((state = 'done') = (outcome IS NOT NULL))
) ROW_FORMAT=DYNAMIC;

CREATE TABLE IF NOT EXISTS test_case_evidence (
    evidence_id      VARCHAR(64)   NOT NULL,
    scenario_id      VARCHAR(64)   NOT NULL,
    case_id          VARCHAR(64)   NOT NULL,
    exec_id          VARCHAR(64)   NULL,
    link_state       VARCHAR(16)   NOT NULL,
    attachment_id    BIGINT        NOT NULL,
    kind             VARCHAR(16)   NOT NULL,
    content_sha256   VARCHAR(64)   NULL,
    created_by_kind  VARCHAR(16)   NOT NULL,
    legacy_tag       TEXT          NULL,
    state            VARCHAR(16)   NOT NULL DEFAULT 'active',
    created_by       VARCHAR(191)  NULL,
    created_at       VARCHAR(40)   NOT NULL,
    PRIMARY KEY (evidence_id),
    KEY idx_test_case_evidence_run (exec_id, content_sha256),
    KEY idx_test_case_evidence_case (case_id, link_state),
    KEY idx_test_case_evidence_att (attachment_id),
    CONSTRAINT fk_tce_scenario FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id),
    CONSTRAINT fk_tce_case FOREIGN KEY (case_id) REFERENCES test_cases(case_id),
    CONSTRAINT fk_tce_run FOREIGN KEY (exec_id) REFERENCES test_case_runs(exec_id),
    CONSTRAINT ck_tce_link_state CHECK (link_state IN ('bound', 'unbound')),
    CONSTRAINT ck_tce_kind CHECK (kind IN ('input', 'log', 'output', 'screenshot', 'file', 'url', 'manual_note')),
    CONSTRAINT ck_tce_created_by_kind CHECK (created_by_kind IN ('server', 'ai', 'human', 'external')),
    CONSTRAINT ck_tce_state CHECK (state IN ('active', 'delete_requested', 'deleted')),
    CONSTRAINT ck_tce_bound_run CHECK ((link_state = 'bound') = (exec_id IS NOT NULL))
) ROW_FORMAT=DYNAMIC;

CREATE TABLE IF NOT EXISTS test_case_reviews (
    review_id           VARCHAR(64)   NOT NULL,
    case_id             VARCHAR(64)   NOT NULL,
    scenario_id         VARCHAR(64)   NOT NULL,
    exec_id             VARCHAR(64)   NULL,
    definition_version  INTEGER       NOT NULL,
    verdict             VARCHAR(16)   NOT NULL,
    note                TEXT          NULL,
    reviewer_kind       VARCHAR(16)   NOT NULL,
    reviewer_name       VARCHAR(255)  NULL,
    review_round_ref    VARCHAR(191)  NULL,
    legacy_record       TEXT          NULL,
    created_at          VARCHAR(40)   NOT NULL,
    PRIMARY KEY (review_id),
    KEY idx_test_case_reviews_case (case_id, created_at),
    KEY idx_test_case_reviews_run (exec_id),
    KEY idx_test_case_reviews_scenario (scenario_id, created_at),
    CONSTRAINT fk_tcrv_case FOREIGN KEY (case_id) REFERENCES test_cases(case_id),
    CONSTRAINT fk_tcrv_scenario FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id),
    CONSTRAINT fk_tcrv_run FOREIGN KEY (exec_id) REFERENCES test_case_runs(exec_id),
    CONSTRAINT ck_tcrv_version CHECK (definition_version >= 1),
    CONSTRAINT ck_tcrv_verdict CHECK (verdict IN ('pass', 'fail')),
    CONSTRAINT ck_tcrv_reviewer_kind CHECK (reviewer_kind IN ('ai', 'human'))
) ROW_FORMAT=DYNAMIC;

CREATE TABLE IF NOT EXISTS test_scenario_approvals (
    snapshot_id    VARCHAR(64)   NOT NULL,
    scenario_id    VARCHAR(64)   NOT NULL,
    change_seq     INTEGER       NOT NULL,
    approval_kind  VARCHAR(32)   NOT NULL,
    cases          LONGTEXT      NOT NULL,
    approved_by    VARCHAR(191)  NULL,
    approved_at    VARCHAR(40)   NOT NULL,
    PRIMARY KEY (snapshot_id),
    KEY idx_test_scenario_approvals_scenario (scenario_id, approved_at),
    CONSTRAINT fk_tsa_scenario FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id),
    CONSTRAINT ck_tsa_change_seq CHECK (change_seq >= 0),
    CONSTRAINT ck_tsa_kind CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'human', 'migrated'))
) ROW_FORMAT=DYNAMIC;

ALTER TABLE test_case_remarks ADD COLUMN scenario_id VARCHAR(64) NULL;
ALTER TABLE test_case_remarks ADD COLUMN scenario_case_id VARCHAR(64) NULL;
CREATE INDEX idx_test_case_remarks_scenario ON test_case_remarks (scenario_id, scenario_case_id);

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP INDEX idx_test_case_remarks_scenario ON test_case_remarks
-- ALTER TABLE test_case_remarks DROP COLUMN scenario_case_id
-- ALTER TABLE test_case_remarks DROP COLUMN scenario_id
-- DROP TABLE test_scenario_approvals, test_case_reviews, test_case_evidence, test_case_runs,
--   test_case_versions, test_cases, test_scenarios (in this order)
-- ── END DOWN ─────────────────────────────────────────────────────────────────
