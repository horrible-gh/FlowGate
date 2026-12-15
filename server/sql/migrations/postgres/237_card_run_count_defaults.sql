-- 237_card_run_count_defaults.sql (postgres)
-- flowgate.v02test.0192 (F192-7): my run count defaults (NULL = the system's) and the source of the stored card counts.

ALTER TABLE user_card_run_defaults ADD COLUMN verify_max_runs INTEGER NULL;
ALTER TABLE user_card_run_defaults ADD COLUMN ai_judge_runs INTEGER NULL;
ALTER TABLE user_card_run_defaults ADD COLUMN restart INTEGER NULL;

UPDATE graph_node_settings SET value_source = 'card'
 WHERE field IN ('verify_max_runs', 'ai_judge_runs', 'restart');

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- UPDATE graph_node_settings SET value_source = NULL WHERE field IN ('verify_max_runs', 'ai_judge_runs', 'restart');
-- ALTER TABLE user_card_run_defaults DROP COLUMN restart;
-- ALTER TABLE user_card_run_defaults DROP COLUMN ai_judge_runs;
-- ALTER TABLE user_card_run_defaults DROP COLUMN verify_max_runs;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
