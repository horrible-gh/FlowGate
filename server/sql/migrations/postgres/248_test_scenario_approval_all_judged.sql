-- 248_test_scenario_approval_all_judged.sql (postgres)
-- the review AI ended without its verdict after every case had been judged, and the server approved the card. Its
-- approval snapshot is 'all_judged', told apart from 'review_pass' (a review verdict) and 'no_review' (no review).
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
    CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review', 'all_judged', 'human', 'migrated'));

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE test_scenario_approvals DROP CONSTRAINT test_scenario_approvals_approval_kind_check;
-- ALTER TABLE test_scenario_approvals ADD CONSTRAINT test_scenario_approvals_approval_kind_check
--     CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review', 'human', 'migrated'));
-- ── END DOWN ─────────────────────────────────────────────────────────────────
