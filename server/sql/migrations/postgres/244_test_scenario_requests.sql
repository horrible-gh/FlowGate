-- 244_test_scenario_requests.sql (postgres)
-- flowgate.v02test.0198 (F198-7): a retried scenario API request is told by its idempotency key. One row per
-- (scenario, operation, key) holds the request's hash and what it stored; a run keeps who started it (actor_ref:
-- the card token or the person), so only its starter (or a person with the anchor document's permission) ends it.
-- Additive only: dropping the table and the column is a complete rollback.

CREATE TABLE IF NOT EXISTS test_scenario_requests (
    scenario_id      TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    operation        TEXT    NOT NULL CHECK (operation IN ('cases', 'runs', 'result', 'evidence')),
    idempotency_key  TEXT    NOT NULL,
    request_sha256   TEXT    NOT NULL,
    result           TEXT,
    created_at       TEXT    NOT NULL,
    PRIMARY KEY (scenario_id, operation, idempotency_key)
);

ALTER TABLE test_case_runs ADD COLUMN actor_ref TEXT;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE test_case_runs DROP COLUMN actor_ref
-- DROP TABLE test_scenario_requests
-- ── END DOWN ─────────────────────────────────────────────────────────────────
