-- 233_test_runs_triggered_via_chat.sql (postgres, hand-authored like 074a)
-- flowgate.v02test.0172 (F172-30): a test run or result a chat AI records for the person who called the chat is kept
-- as triggered_via 'chat' (besides 'ui', a person on the screen, and 'token', the card AI).
-- Postgres names 052's inline column CHECK 'test_runs_triggered_via_check' (the convention 074a relies on for
-- test_runs_status_check), so the CHECK is replaced in place; test_run_cases keeps its FK on test_runs.
-- DOWN: UPDATE test_runs SET triggered_via = 'token' WHERE triggered_via = 'chat'; then restore CHECK (triggered_via IN ('ui','token')).
ALTER TABLE test_runs DROP CONSTRAINT IF EXISTS test_runs_triggered_via_check;
ALTER TABLE test_runs ADD CONSTRAINT test_runs_triggered_via_check
    CHECK (triggered_via IN ('ui','token','chat'));
