"""chat edge allowances"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261228_0110_al06'
down_revision = '20261228_0030_ec05'
rollback = "code_ok"

# chat_edge_allowances  one [allow this time] of a user on one blocked answer of a chat AI (doc_id, turn_seq): the next
#                       call the user starts with it holds it, and it is used up once that call has started.
sqlite = [
    """
CREATE TABLE IF NOT EXISTS chat_edge_allowances (
    allowance_id      TEXT NOT NULL PRIMARY KEY,
    doc_id            TEXT NOT NULL,
    turn_seq          INTEGER NOT NULL,
    blocked_token_id  TEXT NOT NULL,
    user_id           TEXT NOT NULL,
    state             TEXT NOT NULL DEFAULT 'ready',
    held_token_id     TEXT,
    held_run_id       TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    CONSTRAINT chat_edge_allowances_turn_unique UNIQUE (doc_id, turn_seq),
    CONSTRAINT chat_edge_allowances_state_check CHECK (state IN ('ready', 'held', 'used')),
    FOREIGN KEY (blocked_token_id) REFERENCES chat_edge_calls (token_id) ON DELETE CASCADE
)
""",
    "CREATE INDEX IF NOT EXISTS idx_chat_edge_allowances_blocked ON chat_edge_allowances(blocked_token_id)",
]

mysql = [
    """
CREATE TABLE IF NOT EXISTS chat_edge_allowances (
    allowance_id      VARCHAR(191) NOT NULL PRIMARY KEY,
    doc_id            VARCHAR(191) NOT NULL,
    turn_seq          INTEGER NOT NULL,
    blocked_token_id  VARCHAR(191) NOT NULL,
    user_id           VARCHAR(191) NOT NULL,
    state             VARCHAR(64) NOT NULL DEFAULT 'ready',
    held_token_id     VARCHAR(191),
    held_run_id       VARCHAR(191),
    created_at        VARCHAR(64) NOT NULL,
    updated_at        VARCHAR(64) NOT NULL,
    CONSTRAINT chat_edge_allowances_turn_unique UNIQUE (doc_id, turn_seq),
    CONSTRAINT chat_edge_allowances_state_check CHECK (state IN ('ready', 'held', 'used')),
    INDEX idx_chat_edge_allowances_blocked (blocked_token_id),
    FOREIGN KEY (blocked_token_id) REFERENCES chat_edge_calls (token_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
]

postgres = [
    """
CREATE TABLE IF NOT EXISTS chat_edge_allowances (
    allowance_id      TEXT NOT NULL PRIMARY KEY,
    doc_id            TEXT NOT NULL,
    turn_seq          INTEGER NOT NULL,
    blocked_token_id  TEXT NOT NULL,
    user_id           TEXT NOT NULL,
    state             TEXT NOT NULL DEFAULT 'ready',
    held_token_id     TEXT,
    held_run_id       TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    CONSTRAINT chat_edge_allowances_turn_unique UNIQUE (doc_id, turn_seq),
    CONSTRAINT chat_edge_allowances_state_check CHECK (state IN ('ready', 'held', 'used')),
    FOREIGN KEY (blocked_token_id) REFERENCES chat_edge_calls (token_id) ON DELETE CASCADE
)
""",
    "CREATE INDEX IF NOT EXISTS idx_chat_edge_allowances_blocked ON chat_edge_allowances(blocked_token_id)",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
