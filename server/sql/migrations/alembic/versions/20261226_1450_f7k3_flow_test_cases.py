"""flow test cases"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261226_1450_f7k3'
down_revision = '20261225_1525_c7d2'
rollback = "code_ok"

# The test case window of a Flow: its cases (title, content, group, when the window changed them) and their groups.
# test_cases.flow_case_id names the Flow case of a card's case; empty until the window changes that case.
sqlite = [
    """
CREATE TABLE flow_test_case_groups (
    case_group_id  TEXT NOT NULL PRIMARY KEY,
    flow_id        TEXT NOT NULL,
    name           TEXT NOT NULL,
    created_by     TEXT,
    created_at     TEXT NOT NULL,
    updated_by     TEXT,
    updated_at     TEXT NOT NULL
)
""",
    "CREATE UNIQUE INDEX uq_flow_test_case_groups_name ON flow_test_case_groups(flow_id, name)",
    """
CREATE TABLE flow_test_cases (
    flow_case_id         TEXT NOT NULL PRIMARY KEY,
    flow_id              TEXT NOT NULL,
    case_group_id        TEXT REFERENCES flow_test_case_groups(case_group_id),
    title                TEXT NOT NULL,
    title_edited_at      TEXT,
    content              TEXT,
    case_procedure       TEXT,
    expected             TEXT,
    check_method         TEXT NOT NULL CHECK (check_method IN ('code', 'manual')),
    checker              TEXT CHECK (checker IN ('ai', 'human', 'external')),
    run_command          TEXT,
    run_cwd              TEXT,
    automation_ref       TEXT,
    timeout_sec          INTEGER,
    input                TEXT,
    check_points         TEXT,
    test_assets          TEXT,
    content_edited_at    TEXT,
    content_edited_over  TEXT,
    set_in_window_at     TEXT,
    merged_into          TEXT,
    created_by           TEXT,
    created_at           TEXT NOT NULL,
    updated_by           TEXT,
    updated_at           TEXT NOT NULL
)
""",
    "CREATE INDEX idx_flow_test_cases_flow ON flow_test_cases(flow_id)",
    "CREATE INDEX idx_flow_test_cases_group ON flow_test_cases(case_group_id)",
    "ALTER TABLE test_cases ADD COLUMN flow_case_id TEXT",
]
mysql = [
    """
CREATE TABLE IF NOT EXISTS flow_test_case_groups (
    case_group_id  VARCHAR(64) NOT NULL,
    flow_id        VARCHAR(191) NOT NULL,
    name           VARCHAR(191) NOT NULL,
    created_by     VARCHAR(191) NULL,
    created_at     VARCHAR(40) NOT NULL,
    updated_by     VARCHAR(191) NULL,
    updated_at     VARCHAR(40) NOT NULL,
    PRIMARY KEY (case_group_id),
    UNIQUE KEY uq_flow_test_case_groups_name (flow_id, name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
    """
CREATE TABLE IF NOT EXISTS flow_test_cases (
    flow_case_id         VARCHAR(64) NOT NULL,
    flow_id              VARCHAR(191) NOT NULL,
    case_group_id        VARCHAR(64) NULL,
    title                LONGTEXT NOT NULL,
    title_edited_at      VARCHAR(40) NULL,
    content              LONGTEXT NULL,
    case_procedure       LONGTEXT NULL,
    expected             LONGTEXT NULL,
    check_method         VARCHAR(16) NOT NULL,
    checker              VARCHAR(16) NULL,
    run_command          LONGTEXT NULL,
    run_cwd              LONGTEXT NULL,
    automation_ref       LONGTEXT NULL,
    timeout_sec          INTEGER NULL,
    input                LONGTEXT NULL,
    check_points         LONGTEXT NULL,
    test_assets          LONGTEXT NULL,
    content_edited_at    VARCHAR(40) NULL,
    content_edited_over  VARCHAR(100) NULL,
    set_in_window_at     VARCHAR(40) NULL,
    merged_into          VARCHAR(64) NULL,
    created_by           VARCHAR(191) NULL,
    created_at           VARCHAR(40) NOT NULL,
    updated_by           VARCHAR(191) NULL,
    updated_at           VARCHAR(40) NOT NULL,
    PRIMARY KEY (flow_case_id),
    KEY idx_flow_test_cases_flow (flow_id),
    KEY idx_flow_test_cases_group (case_group_id),
    CONSTRAINT flow_test_cases_check_method_check CHECK (check_method IN ('code', 'manual')),
    CONSTRAINT flow_test_cases_checker_check CHECK (checker IN ('ai', 'human', 'external')),
    FOREIGN KEY (case_group_id) REFERENCES flow_test_case_groups (case_group_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
    "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS flow_case_id VARCHAR(64) NULL",
]
postgres = [
    """
CREATE TABLE flow_test_case_groups (
    case_group_id  TEXT NOT NULL PRIMARY KEY,
    flow_id        TEXT NOT NULL,
    name           TEXT NOT NULL,
    created_by     TEXT,
    created_at     TEXT NOT NULL,
    updated_by     TEXT,
    updated_at     TEXT NOT NULL
)
""",
    "CREATE UNIQUE INDEX uq_flow_test_case_groups_name ON flow_test_case_groups(flow_id, name)",
    """
CREATE TABLE flow_test_cases (
    flow_case_id         TEXT NOT NULL PRIMARY KEY,
    flow_id              TEXT NOT NULL,
    case_group_id        TEXT REFERENCES flow_test_case_groups(case_group_id),
    title                TEXT NOT NULL,
    title_edited_at      TEXT,
    content              TEXT,
    case_procedure       TEXT,
    expected             TEXT,
    check_method         TEXT NOT NULL CHECK (check_method IN ('code', 'manual')),
    checker              TEXT CHECK (checker IN ('ai', 'human', 'external')),
    run_command          TEXT,
    run_cwd              TEXT,
    automation_ref       TEXT,
    timeout_sec          INTEGER,
    input                TEXT,
    check_points         TEXT,
    test_assets          TEXT,
    content_edited_at    TEXT,
    content_edited_over  TEXT,
    set_in_window_at     TEXT,
    merged_into          TEXT,
    created_by           TEXT,
    created_at           TEXT NOT NULL,
    updated_by           TEXT,
    updated_at           TEXT NOT NULL
)
""",
    "CREATE INDEX idx_flow_test_cases_flow ON flow_test_cases(flow_id)",
    "CREATE INDEX idx_flow_test_cases_group ON flow_test_cases(case_group_id)",
    "ALTER TABLE test_cases ADD COLUMN flow_case_id TEXT",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
