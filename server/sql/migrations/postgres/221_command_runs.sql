-- 221_command_runs.sql
-- flowgate.v02test.0127 (F127-5): the command run queue (F127-1 R5).
--
-- command_runs: one row per command request of the ai / card / test lines (Self-check keeps its
-- rows in tr_self_check_runs). The controller (infra.process.command_queue) starts a line's oldest
-- request when the line's concurrency and the command RAM budget have room.
--   status         queued | running | completed | failed | cancelled
--   host_node_key  the server it runs on (where it was registered)
--   argv_json, cwd, env_ref   the command, its folder, the env builder name (no env values)
--   exit_code, stdout_tail, stderr_tail, timed_out, memory_exceeded, error_code   the result
--   lease_owner / lease_until  the running claim; a lapsed claim is settled by recovery
--   queue_order    UTC microseconds, set once (oldest first)

BEGIN;

CREATE TABLE IF NOT EXISTS command_runs (
    run_id                     TEXT    PRIMARY KEY,
    cmd_line                   TEXT    NOT NULL,
    source_ref                 TEXT    NULL,
    host_node_key              TEXT    NOT NULL,
    argv_json                  TEXT    NOT NULL,
    cwd                        TEXT    NOT NULL,
    env_ref                    TEXT    NULL,
    summary                    TEXT    NOT NULL,
    timeout_seconds            INTEGER NOT NULL DEFAULT 0,
    status                     TEXT    NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    cancel_requested           INTEGER NOT NULL DEFAULT 0,
    exit_code                  INTEGER NULL,
    timed_out                  INTEGER NOT NULL DEFAULT 0,
    memory_exceeded            INTEGER NOT NULL DEFAULT 0,
    stdout_tail                TEXT    NULL,
    stderr_tail                TEXT    NULL,
    error_code                 TEXT    NULL,
    slot_id                    TEXT    NULL,
    lease_owner                TEXT    NULL,
    lease_until                TEXT    NULL,
    supervisor_pid             INTEGER NULL,
    supervisor_start_identity  TEXT    NULL,
    target_pid                 INTEGER NULL,
    target_start_identity      TEXT    NULL,
    requeue_count              INTEGER NOT NULL DEFAULT 0,
    queue_order                TEXT    NOT NULL,
    requested_by               TEXT    NULL,
    enqueued_at                TEXT    NOT NULL,
    started_at                 TEXT    NULL,
    finished_at                TEXT    NULL,
    created_at                 TEXT    NOT NULL,
    updated_at                 TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_command_runs_queue ON command_runs (status, cmd_line, host_node_key, queue_order);
CREATE INDEX IF NOT EXISTS idx_command_runs_finished ON command_runs (finished_at);

COMMIT;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS command_runs;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
