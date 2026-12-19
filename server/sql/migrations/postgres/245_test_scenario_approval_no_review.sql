-- 245_test_scenario_approval_no_review.sql (postgres)
-- flowgate.v02test.0198 (F198-8): a test card with no review approves its AI result as submitted. Its approval
-- snapshot is 'no_review', told apart from 'review_exhausted_continue' (the review count spent, then continued).
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = current_schema()
          AND t.relname = 'test_scenario_approvals'
          AND c.contype = 'c'
          AND pg_get_constraintdef(c.oid) LIKE '%approval_kind%'
    LOOP
        EXECUTE format('ALTER TABLE %I.test_scenario_approvals DROP CONSTRAINT %I', current_schema(), r.conname);
    END LOOP;
END $$;

ALTER TABLE test_scenario_approvals
    ADD CONSTRAINT test_scenario_approvals_approval_kind_check
    CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review', 'human', 'migrated'));

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE test_scenario_approvals DROP CONSTRAINT test_scenario_approvals_approval_kind_check;
-- ALTER TABLE test_scenario_approvals ADD CONSTRAINT test_scenario_approvals_approval_kind_check
--     CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'human', 'migrated'));
-- ── END DOWN ─────────────────────────────────────────────────────────────────
