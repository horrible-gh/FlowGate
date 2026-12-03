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

CREATE TABLE IF NOT EXISTS command_runs (
    run_id                     VARCHAR(64)  NOT NULL,
    cmd_line                   VARCHAR(16)  NOT NULL,
    source_ref                 VARCHAR(191) NULL,
    host_node_key              VARCHAR(191) NOT NULL,
    argv_json                  MEDIUMTEXT   NOT NULL,
    cwd                        TEXT         NOT NULL,
    env_ref                    VARCHAR(191) NULL,
    summary                    VARCHAR(255) NOT NULL,
    timeout_seconds            INTEGER      NOT NULL DEFAULT 0,
    status                     VARCHAR(16)  NOT NULL,
    cancel_requested           INTEGER      NOT NULL DEFAULT 0,
    exit_code                  INTEGER      NULL,
    timed_out                  INTEGER      NOT NULL DEFAULT 0,
    memory_exceeded            INTEGER      NOT NULL DEFAULT 0,
    stdout_tail                MEDIUMTEXT   NULL,
    stderr_tail                MEDIUMTEXT   NULL,
    error_code                 VARCHAR(64)  NULL,
    slot_id                    VARCHAR(64)  NULL,
    lease_owner                VARCHAR(191) NULL,
    lease_until                VARCHAR(40)  NULL,
    supervisor_pid             INTEGER      NULL,
    supervisor_start_identity  VARCHAR(64)  NULL,
    target_pid                 INTEGER      NULL,
    target_start_identity      VARCHAR(64)  NULL,
    requeue_count              INTEGER      NOT NULL DEFAULT 0,
    queue_order                VARCHAR(40)  NOT NULL,
    requested_by               VARCHAR(64)  NULL,
    enqueued_at                VARCHAR(40)  NOT NULL,
    started_at                 VARCHAR(40)  NULL,
    finished_at                VARCHAR(40)  NULL,
    created_at                 VARCHAR(40)  NOT NULL,
    updated_at                 VARCHAR(40)  NOT NULL,
    PRIMARY KEY (run_id),
    KEY idx_command_runs_queue (status, cmd_line, host_node_key, queue_order),
    KEY idx_command_runs_finished (finished_at),
    CONSTRAINT ck_command_runs_status CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled'))
) ROW_FORMAT=DYNAMIC;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS command_runs;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
