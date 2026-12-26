"""case self checks"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261226_1500_e8k4'
down_revision = '20261225_1525_c7d2'
rollback = "code_ok"

# case_self_check_requests   one request of a chat AI to judge test cases it carried out, and its decision
# case_self_check_items      its cases, each with the run it was asked for and the verdict given with it
# user_chat_case_self_check  whether a person approves such requests at once (no row: off)
sqlite = [
    """
CREATE TABLE IF NOT EXISTS case_self_check_requests (
    request_id       TEXT NOT NULL PRIMARY KEY,
    ai_run_id        TEXT NOT NULL,
    doc_id           TEXT NOT NULL,
    project_id       TEXT NOT NULL,
    group_id         TEXT NOT NULL,
    token_id         TEXT,
    issued_to        TEXT,
    provider_name    TEXT,
    scenario_id      TEXT NOT NULL,
    status           TEXT NOT NULL,
    decision_source  TEXT,
    decided_by       TEXT,
    decided_at       TEXT,
    error_code       TEXT,
    run_start_seq    INTEGER,
    ended_at         TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    CONSTRAINT case_self_check_requests_status_check
        CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
    FOREIGN KEY (group_id) REFERENCES groups (group_id) ON DELETE CASCADE
)
""",
    """
CREATE TABLE IF NOT EXISTS case_self_check_items (
    request_id  TEXT NOT NULL,
    case_id     TEXT NOT NULL,
    case_label  TEXT NOT NULL,
    exec_id     TEXT NOT NULL,
    position    INTEGER NOT NULL,
    verdict     TEXT,
    judged_at   TEXT,
    PRIMARY KEY (request_id, case_id),
    CONSTRAINT case_self_check_items_verdict_check CHECK (verdict IS NULL OR verdict IN ('pass', 'fail')),
    FOREIGN KEY (request_id) REFERENCES case_self_check_requests (request_id) ON DELETE CASCADE
)
""",
    """
CREATE TABLE IF NOT EXISTS user_chat_case_self_check (
    user_id       TEXT NOT NULL PRIMARY KEY,
    auto_approve  INTEGER NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    CONSTRAINT user_chat_case_self_check_auto_approve_check CHECK (auto_approve IN (0, 1)),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
)
""",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_run ON case_self_check_requests(ai_run_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_doc ON case_self_check_requests(doc_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_group ON case_self_check_requests(group_id)",
]
mysql = [
    """
CREATE TABLE IF NOT EXISTS case_self_check_requests (
    request_id       VARCHAR(191) NOT NULL PRIMARY KEY,
    ai_run_id        VARCHAR(191) NOT NULL,
    doc_id           VARCHAR(191) NOT NULL,
    project_id       VARCHAR(191) NOT NULL,
    group_id         VARCHAR(191) NOT NULL,
    token_id         VARCHAR(191),
    issued_to        VARCHAR(191),
    provider_name    VARCHAR(255),
    scenario_id      VARCHAR(191) NOT NULL,
    status           VARCHAR(64) NOT NULL,
    decision_source  VARCHAR(64),
    decided_by       VARCHAR(191),
    decided_at       VARCHAR(64),
    error_code       VARCHAR(64),
    run_start_seq    INTEGER,
    ended_at         VARCHAR(64),
    created_at       VARCHAR(64) NOT NULL,
    updated_at       VARCHAR(64) NOT NULL,
    CONSTRAINT case_self_check_requests_status_check
        CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
    FOREIGN KEY (group_id) REFERENCES `groups` (group_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
    """
CREATE TABLE IF NOT EXISTS case_self_check_items (
    request_id  VARCHAR(191) NOT NULL,
    case_id     VARCHAR(191) NOT NULL,
    case_label  VARCHAR(255) NOT NULL,
    exec_id     VARCHAR(191) NOT NULL,
    position    INTEGER NOT NULL,
    verdict     VARCHAR(64),
    judged_at   VARCHAR(64),
    PRIMARY KEY (request_id, case_id),
    CONSTRAINT case_self_check_items_verdict_check CHECK (verdict IS NULL OR verdict IN ('pass', 'fail')),
    FOREIGN KEY (request_id) REFERENCES case_self_check_requests (request_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
    """
CREATE TABLE IF NOT EXISTS user_chat_case_self_check (
    user_id       VARCHAR(191) NOT NULL PRIMARY KEY,
    auto_approve  INTEGER NOT NULL,
    created_at    VARCHAR(64) NOT NULL,
    updated_at    VARCHAR(64) NOT NULL,
    CONSTRAINT user_chat_case_self_check_auto_approve_check CHECK (auto_approve IN (0, 1)),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_run ON case_self_check_requests(ai_run_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_doc ON case_self_check_requests(doc_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_group ON case_self_check_requests(group_id)",
]
postgres = [
    """
CREATE TABLE IF NOT EXISTS case_self_check_requests (
    request_id       TEXT NOT NULL PRIMARY KEY,
    ai_run_id        TEXT NOT NULL,
    doc_id           TEXT NOT NULL,
    project_id       TEXT NOT NULL,
    group_id         TEXT NOT NULL,
    token_id         TEXT,
    issued_to        TEXT,
    provider_name    TEXT,
    scenario_id      TEXT NOT NULL,
    status           TEXT NOT NULL,
    decision_source  TEXT,
    decided_by       TEXT,
    decided_at       TEXT,
    error_code       TEXT,
    run_start_seq    INTEGER,
    ended_at         TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    CONSTRAINT case_self_check_requests_status_check
        CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
    FOREIGN KEY (group_id) REFERENCES groups (group_id) ON DELETE CASCADE
)
""",
    """
CREATE TABLE IF NOT EXISTS case_self_check_items (
    request_id  TEXT NOT NULL,
    case_id     TEXT NOT NULL,
    case_label  TEXT NOT NULL,
    exec_id     TEXT NOT NULL,
    position    INTEGER NOT NULL,
    verdict     TEXT,
    judged_at   TEXT,
    PRIMARY KEY (request_id, case_id),
    CONSTRAINT case_self_check_items_verdict_check CHECK (verdict IS NULL OR verdict IN ('pass', 'fail')),
    FOREIGN KEY (request_id) REFERENCES case_self_check_requests (request_id) ON DELETE CASCADE
)
""",
    """
CREATE TABLE IF NOT EXISTS user_chat_case_self_check (
    user_id       TEXT NOT NULL PRIMARY KEY,
    auto_approve  INTEGER NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    CONSTRAINT user_chat_case_self_check_auto_approve_check CHECK (auto_approve IN (0, 1)),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
)
""",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_run ON case_self_check_requests(ai_run_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_doc ON case_self_check_requests(doc_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_case_self_check_requests_group ON case_self_check_requests(group_id)",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
