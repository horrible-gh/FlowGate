-- 238_card_run_review_default.sql (postgres)
-- flowgate.v02test.0192 (F192-13): my review count default (NULL = the creator's role group common row, else 0).

ALTER TABLE user_card_run_defaults ADD COLUMN review_count INTEGER NULL;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE user_card_run_defaults DROP COLUMN review_count;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
