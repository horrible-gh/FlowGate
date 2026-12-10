-- 232_command_runs_output_raw.sql
-- flowgate.v02test.0172 (F172-12): a command run's output lines as the bytes the command wrote.
--   stdout_raw_b64  base64 of the last 200 lines of stdout, byte for byte, each line whole,
--   stderr_raw_b64  the same for stderr. Kept by the worker that ran the command (command_queue._execute,
--                   executor.OutputLines) for the test run's output evidence file; stdout_tail / stderr_tail
--                   stay the 64 KiB tails decoded. NULL when no process ran (refused, spawn failed, ended while
--                   queued, recovered).
-- Additive only; existing rows keep NULL.

ALTER TABLE command_runs ADD COLUMN stdout_raw_b64 LONGTEXT NULL;
ALTER TABLE command_runs ADD COLUMN stderr_raw_b64 LONGTEXT NULL;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE command_runs DROP COLUMN stderr_raw_b64;
-- ALTER TABLE command_runs DROP COLUMN stdout_raw_b64;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
