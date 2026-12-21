-- 246_card_run_review_test_default.sql (postgres)
-- my review count default of a new test card (NULL = the system's 2). Copied at creation only.

ALTER TABLE user_card_run_defaults ADD COLUMN review_count_test INTEGER NULL;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE user_card_run_defaults DROP COLUMN review_count_test;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
