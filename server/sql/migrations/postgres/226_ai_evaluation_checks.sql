-- 226_ai_evaluation_checks.sql (postgres)
-- AI evaluation checks: the server runs the judge's checks after the target.
--   ai_evaluation_sets.checks    fixed checks ({files: [{path, content}], command}); NULL = none
--                                (a set fixed before checks existed runs without them).
--   ai_evaluations.check_run     the check run result ({status, exit_code, passed, total, duration_ms,
--                                command, output_tail, reason_code}); NULL = no checks or not reached.
-- DOWN: drop ai_evaluation_sets.checks and ai_evaluations.check_run
ALTER TABLE ai_evaluation_sets ADD COLUMN IF NOT EXISTS checks TEXT;
ALTER TABLE ai_evaluations ADD COLUMN IF NOT EXISTS check_run TEXT;
