-- 222_command_runs_recovery.sql
-- flowgate.v02test.0127 (F127-5): restart recovery of command_runs by the Self-check release rule.
--   owner_marker        the run's process marker (self_check.proof.owner_marker), stamped with the spawn
--   process_owner_kind  posix_supervisor | windows_job, stamped right before the first process
--   spawn_started_at    the spawn stamp: a stamped run is never queued again (its command may have run)
--   recovery_reason     why a lapsed run is still held (owner_server_unproven, tree_unproven, ...)
-- Additive only; existing rows keep NULL (no spawn stamped).

ALTER TABLE command_runs ADD COLUMN owner_marker VARCHAR(255) NULL;
ALTER TABLE command_runs ADD COLUMN process_owner_kind VARCHAR(32) NULL;
ALTER TABLE command_runs ADD COLUMN spawn_started_at VARCHAR(40) NULL;
ALTER TABLE command_runs ADD COLUMN recovery_reason VARCHAR(64) NULL;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE command_runs DROP COLUMN recovery_reason;
-- ALTER TABLE command_runs DROP COLUMN spawn_started_at;
-- ALTER TABLE command_runs DROP COLUMN process_owner_kind;
-- ALTER TABLE command_runs DROP COLUMN owner_marker;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
