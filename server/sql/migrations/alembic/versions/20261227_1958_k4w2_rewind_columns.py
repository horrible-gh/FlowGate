"""rewind columns"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261227_1958_k4w2'
down_revision = '20261227_1019_a9d5'
rollback = "restore"

# commit_reflections
#   removed_operation_id, removed_at  the rewind that took the commit out of the source, and when
#   replaced_by_sha                   the commit that carries the same work after the branch was moved (not a rewind)
#   line_no, source_node_key          of a merge a join made: the line it merged and the last card of that line
# chat_run_observations.start_head    HEAD of the Flow branch when the chat run started
# group_work_base_sync_log.kind       also takes 'rewind': the work base was set back
# operation_job.kind                  also takes 'source_card_create': a card for source changes is still to be made
# SQLite cannot change a CHECK, so the last two tables are made again with every row and index.
sqlite = [
    "ALTER TABLE commit_reflections ADD COLUMN removed_operation_id TEXT",
    "ALTER TABLE commit_reflections ADD COLUMN removed_at TEXT",
    "ALTER TABLE commit_reflections ADD COLUMN replaced_by_sha TEXT",
    "ALTER TABLE commit_reflections ADD COLUMN line_no INTEGER",
    "ALTER TABLE commit_reflections ADD COLUMN source_node_key TEXT",
    "ALTER TABLE chat_run_observations ADD COLUMN start_head TEXT",
    """
CREATE TABLE group_work_base_sync_log_new (
    log_id       TEXT PRIMARY KEY,
    group_id     TEXT NOT NULL,
    project_id   TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('fork', 'reopen_fork', 'update', 'backfill', 'manual_confirm',
                                               'rewind')),
    source_ref   TEXT NULL,
    source_sha   TEXT NULL,
    result_head  TEXT NULL,
    merge_id     INTEGER NULL,
    actor        TEXT NULL,
    evidence     TEXT NULL,
    created_at   TEXT NOT NULL
)
""",
    """
INSERT INTO group_work_base_sync_log_new
    (log_id, group_id, project_id, kind, source_ref, source_sha, result_head, merge_id, actor, evidence, created_at)
SELECT log_id, group_id, project_id, kind, source_ref, source_sha, result_head, merge_id, actor, evidence, created_at
FROM group_work_base_sync_log
""",
    "DROP TABLE group_work_base_sync_log",
    "ALTER TABLE group_work_base_sync_log_new RENAME TO group_work_base_sync_log",
    "CREATE INDEX idx_gwbsl_group ON group_work_base_sync_log(group_id, created_at)",
    """
CREATE TABLE operation_job_new (
    job_id              VARCHAR(30)  NOT NULL PRIMARY KEY,
    kind                VARCHAR(32)  NOT NULL
                        CHECK (kind IN ('final_approval_publish', 'branch_merge_publish', 'worktree_provision',
                                        'worktree_cleanup', 'base_publish', 'archive_preserve', 'archive_restore',
                                        'archive_purge', 'project_provision', 'gate_publish', 'gate_cleanup',
                                        'git_execution', 'source_card_create')),
    project_id          TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    group_id            TEXT NULL,
    target_key          TEXT NULL,
    request_key         TEXT NOT NULL,
    request_key_hash    CHAR(64)     NOT NULL,
    request_fingerprint CHAR(64)     NOT NULL,
    has_freeze_phase    INTEGER      NOT NULL DEFAULT 0 CHECK (has_freeze_phase IN (0, 1)),
    status              VARCHAR(20)  NOT NULL
                        CHECK (status IN ('freezing', 'freeze_wait', 'pending', 'running', 'blocked', 'retry_wait',
                                          'recovery_required', 'succeeded', 'failed', 'cancelled')),
    phase               VARCHAR(40)  NULL,
    payload             TEXT NULL,
    evidence            TEXT NULL,
    freeze_record       TEXT NULL,
    freeze_completed    INTEGER      NOT NULL DEFAULT 0 CHECK (freeze_completed IN (0, 1)),
    frozen_sha          VARCHAR(64)  NULL,
    frozen_tree         VARCHAR(64)  NULL,
    pin_ref             VARCHAR(80)  NULL,
    attempt_count       INTEGER      NOT NULL DEFAULT 0,
    available_at        VARCHAR(25)  NOT NULL,
    lease_owner         VARCHAR(37)  NULL REFERENCES server_instance(instance_id) ON DELETE RESTRICT,
    lease_token         VARCHAR(35)  NULL,
    lease_until         VARCHAR(25)  NULL,
    claimed_from        VARCHAR(20)  NULL,
    blocked_domain      VARCHAR(1)   NULL
                        CHECK (blocked_domain IS NULL OR blocked_domain IN ('P', 'G', 'W', 'B', 'R', 'M')),
    blocked_lock_key    VARCHAR(66)  NULL,
    blocked_holder      VARCHAR(120) NULL,
    blocked_operation   VARCHAR(32)  NULL,
    wait_started_at     VARCHAR(25)  NULL,
    last_error_code     VARCHAR(64)  NULL,
    retryable           INTEGER      NULL CHECK (retryable IS NULL OR retryable IN (0, 1)),
    cancel_requested    INTEGER      NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
    release_intent      TEXT NULL,
    reconcile_claimed   INTEGER      NOT NULL DEFAULT 0 CHECK (reconcile_claimed IN (0, 1)),
    reconcile_reason    VARCHAR(20)  NULL
                        CHECK (reconcile_reason IS NULL OR reconcile_reason IN ('lease_expired', 'owner_dead')),
    recovery_since      VARCHAR(25)  NULL,
    phase_note          VARCHAR(40)  NULL,
    requested_by        TEXT NULL,
    result              TEXT NULL,
    created_at          VARCHAR(25)  NOT NULL,
    updated_at          VARCHAR(25)  NOT NULL,
    finished_at         VARCHAR(25)  NULL,
    touch_seq           INTEGER      NOT NULL DEFAULT 0,
    CHECK (freeze_completed = 0 OR (frozen_sha IS NOT NULL AND frozen_tree IS NOT NULL AND pin_ref IS NOT NULL))
)
""",
    """
INSERT INTO operation_job_new
    (job_id, kind, project_id, group_id, target_key, request_key, request_key_hash, request_fingerprint,
     has_freeze_phase, status, phase, payload, evidence, freeze_record, freeze_completed, frozen_sha,
     frozen_tree, pin_ref, attempt_count, available_at, lease_owner, lease_token, lease_until, claimed_from,
     blocked_domain, blocked_lock_key, blocked_holder, blocked_operation, wait_started_at, last_error_code,
     retryable, cancel_requested, release_intent, reconcile_claimed, reconcile_reason, recovery_since,
     phase_note, requested_by, result, created_at, updated_at, finished_at, touch_seq)
SELECT job_id, kind, project_id, group_id, target_key, request_key, request_key_hash, request_fingerprint,
     has_freeze_phase, status, phase, payload, evidence, freeze_record, freeze_completed, frozen_sha,
     frozen_tree, pin_ref, attempt_count, available_at, lease_owner, lease_token, lease_until, claimed_from,
     blocked_domain, blocked_lock_key, blocked_holder, blocked_operation, wait_started_at, last_error_code,
     retryable, cancel_requested, release_intent, reconcile_claimed, reconcile_reason, recovery_since,
     phase_note, requested_by, result, created_at, updated_at, finished_at, touch_seq
FROM operation_job
""",
    "DROP TABLE operation_job",
    "ALTER TABLE operation_job_new RENAME TO operation_job",
    "CREATE UNIQUE INDEX idx_job_request ON operation_job (project_id, kind, request_key_hash)",
    "CREATE INDEX idx_job_claim ON operation_job (status, available_at, project_id, created_at)",
    "CREATE INDEX idx_job_lease ON operation_job (status, lease_until)",
    "CREATE INDEX idx_job_lease_owner ON operation_job (lease_owner)",
    "CREATE INDEX idx_job_blocked ON operation_job (blocked_lock_key, status, created_at)",
    "CREATE INDEX idx_job_group ON operation_job (group_id, kind, status)",
]
# One ALTER TABLE per table, so that a run that is cut off leaves the old CHECK or the new one and can be repeated.
mysql = [
    """
ALTER TABLE commit_reflections
    ADD COLUMN IF NOT EXISTS removed_operation_id VARCHAR(64) NULL,
    ADD COLUMN IF NOT EXISTS removed_at VARCHAR(40) NULL,
    ADD COLUMN IF NOT EXISTS replaced_by_sha VARCHAR(64) NULL,
    ADD COLUMN IF NOT EXISTS line_no INT NULL,
    ADD COLUMN IF NOT EXISTS source_node_key VARCHAR(191) NULL
""",
    "ALTER TABLE chat_run_observations ADD COLUMN IF NOT EXISTS start_head VARCHAR(64) NULL",
    """
ALTER TABLE group_work_base_sync_log
    DROP CONSTRAINT group_work_base_sync_log_kind_check,
    ADD CONSTRAINT group_work_base_sync_log_kind_check
        CHECK (kind IN ('fork', 'reopen_fork', 'update', 'backfill', 'manual_confirm', 'rewind'))
""",
    """
ALTER TABLE operation_job
    DROP CONSTRAINT operation_job_kind_check,
    ADD CONSTRAINT operation_job_kind_check
        CHECK (kind IN (
               'final_approval_publish', 'branch_merge_publish', 'worktree_provision', 'worktree_cleanup',
               'base_publish', 'archive_preserve', 'archive_restore', 'archive_purge', 'project_provision',
               'gate_publish', 'gate_cleanup', 'git_execution', 'source_card_create'))
""",
]
postgres = [
    """
ALTER TABLE commit_reflections
    ADD COLUMN removed_operation_id TEXT,
    ADD COLUMN removed_at TEXT,
    ADD COLUMN replaced_by_sha TEXT,
    ADD COLUMN line_no INTEGER,
    ADD COLUMN source_node_key TEXT
""",
    "ALTER TABLE chat_run_observations ADD COLUMN start_head TEXT",
    """
ALTER TABLE group_work_base_sync_log
    DROP CONSTRAINT group_work_base_sync_log_kind_check,
    ADD CONSTRAINT group_work_base_sync_log_kind_check
        CHECK (kind IN ('fork', 'reopen_fork', 'update', 'backfill', 'manual_confirm', 'rewind'))
""",
    """
ALTER TABLE operation_job
    DROP CONSTRAINT operation_job_kind_check,
    ADD CONSTRAINT operation_job_kind_check
        CHECK (kind IN (
               'final_approval_publish', 'branch_merge_publish', 'worktree_provision', 'worktree_cleanup',
               'base_publish', 'archive_preserve', 'archive_restore', 'archive_purge', 'project_provision',
               'gate_publish', 'gate_cleanup', 'git_execution', 'source_card_create'))
""",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
