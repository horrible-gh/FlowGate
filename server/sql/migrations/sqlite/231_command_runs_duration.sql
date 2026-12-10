-- 231_command_runs_duration.sql
-- flowgate.v02test.0172 (F172-12): the execution time of a command run.
--   duration_ms  milliseconds from the moment the command's process started to its end, measured by the
--                worker that ran it (command_queue._execute). The time the request waited in the queue is not
--                in it. NULL when no process ran (refused, spawn failed, ended while queued, recovered).
-- Additive only; existing rows keep NULL.

ALTER TABLE command_runs ADD COLUMN duration_ms INTEGER NULL;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE command_runs DROP COLUMN duration_ms;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
