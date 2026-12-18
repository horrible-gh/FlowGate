-- 241_chat_card_settings_audit_review_fields.sql (postgres)
-- flowgate.v02test.0192 (F192-32): a chat may now also change the review AI's two choices of a card it placed
-- (flowgate.chat_control.run_settings: review_basis, after_review_exhausted -- a work, plan or test card's), so
-- chat_card_setting_audit (191, last widened by 216) must accept them as its `field`.
BEGIN;
ALTER TABLE chat_card_setting_audit DROP CONSTRAINT IF EXISTS chat_card_setting_audit_field_check;
ALTER TABLE chat_card_setting_audit ADD CONSTRAINT chat_card_setting_audit_field_check CHECK (field IN ('review_count', 'restart', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'auto_case_timeout_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs', 'review_basis', 'after_review_exhausted'));
COMMIT;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- After the review_basis / after_review_exhausted rows are gone (not automatic):
-- ALTER TABLE chat_card_setting_audit DROP CONSTRAINT IF EXISTS chat_card_setting_audit_field_check;
-- ALTER TABLE chat_card_setting_audit ADD CONSTRAINT chat_card_setting_audit_field_check CHECK (field IN ('review_count', 'restart', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'auto_case_timeout_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs'));
-- ── END DOWN ─────────────────────────────────────────────────────────────────
