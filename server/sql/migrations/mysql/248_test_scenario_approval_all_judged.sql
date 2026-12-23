-- 248_test_scenario_approval_all_judged.sql (mysql)
-- the review AI ended without its verdict after every case had been judged, and the server approved the card. Its
-- approval snapshot is 'all_judged', told apart from 'review_pass' (a review verdict) and 'no_review' (no review).
SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='test_scenario_approvals' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%approval_kind%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE test_scenario_approvals DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;

ALTER TABLE test_scenario_approvals ADD CONSTRAINT ck_tsa_kind
    CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review', 'all_judged', 'human', 'migrated'));

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE test_scenario_approvals DROP CHECK ck_tsa_kind;
-- ALTER TABLE test_scenario_approvals ADD CONSTRAINT ck_tsa_kind
--     CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review', 'human', 'migrated'));
-- ── END DOWN ─────────────────────────────────────────────────────────────────
