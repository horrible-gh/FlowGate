-- 236_graph_node_settings_source.sql (mysql)
-- flowgate.v02test.0192 (F192-3): the source of a stored card value (default | card) and the answers of the apply to existing cards.

ALTER TABLE graph_node_settings ADD COLUMN value_source VARCHAR(16) NULL CHECK (value_source IN ('default', 'card'));

UPDATE graph_node_settings SET value_source = 'card'
 WHERE field IN ('time_limit_sec', 'verify_run_sec', 'auto_case_timeout_sec', 'ai_judge_run_sec',
                 'time_limit', 'verify_run_minutes');

CREATE TABLE IF NOT EXISTS card_run_default_apply_requests (
    user_id      VARCHAR(191) NOT NULL,
    request_id   VARCHAR(64)  NOT NULL,
    result_json  LONGTEXT     NOT NULL,
    created_at   VARCHAR(40)  NOT NULL,
    PRIMARY KEY (user_id, request_id)
);

CREATE TABLE IF NOT EXISTS card_run_default_apply_flows (
    user_id      VARCHAR(191) NOT NULL,
    request_id   VARCHAR(64)  NOT NULL,
    flow_id      VARCHAR(191) NOT NULL,
    result_json  LONGTEXT     NOT NULL,
    created_at   VARCHAR(40)  NOT NULL,
    PRIMARY KEY (user_id, request_id, flow_id)
);

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS card_run_default_apply_flows;
-- DROP TABLE IF EXISTS card_run_default_apply_requests;
-- ALTER TABLE graph_node_settings DROP COLUMN value_source;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
