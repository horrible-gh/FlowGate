-- 244_test_scenario_requests.sql (mysql)
-- flowgate.v02test.0198 (F198-7): a retried scenario API request is told by its idempotency key. See the sqlite
-- file for the rationale.
-- Additive only: dropping the table and the column is a complete rollback.

CREATE TABLE IF NOT EXISTS test_scenario_requests (
    scenario_id      VARCHAR(64)   NOT NULL,
    operation        VARCHAR(16)   NOT NULL,
    idempotency_key  VARCHAR(191)  NOT NULL,
    request_sha256   VARCHAR(64)   NOT NULL,
    result           TEXT          NULL,
    created_at       VARCHAR(40)   NOT NULL,
    PRIMARY KEY (scenario_id, operation, idempotency_key),
    CONSTRAINT fk_tsr_scenario FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id),
    CONSTRAINT ck_tsr_operation CHECK (operation IN ('cases', 'runs', 'result', 'evidence'))
) ROW_FORMAT=DYNAMIC;

ALTER TABLE test_case_runs ADD COLUMN actor_ref VARCHAR(191) NULL;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE test_case_runs DROP COLUMN actor_ref
-- DROP TABLE test_scenario_requests
-- ── END DOWN ─────────────────────────────────────────────────────────────────
