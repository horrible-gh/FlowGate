-- 242_card_review_exhausted_defaults.sql (postgres)
-- flowgate.v02test.0198 (F198): my default of what follows an exhausted review count on a new work card / test card
-- ('continue' | 'stop'; NULL = the system's: a work card continue, a test card stop). Copied at creation only.

ALTER TABLE user_card_run_defaults ADD COLUMN after_review_exhausted_run VARCHAR(16) NULL;
ALTER TABLE user_card_run_defaults ADD COLUMN after_review_exhausted_test VARCHAR(16) NULL;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE user_card_run_defaults DROP COLUMN after_review_exhausted_test;
-- ALTER TABLE user_card_run_defaults DROP COLUMN after_review_exhausted_run;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
