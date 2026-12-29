"""chat commit style"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261229_0900_c5s1'
down_revision = '20261228_1410_b7a4'
rollback = "code_ok"

# user_chat_commit_style  how each user wants the AI to write commit messages (no row: default). The style stays
#                         while the mode is default, so choosing custom again brings it back.
sqlite = [
    """
CREATE TABLE IF NOT EXISTS user_chat_commit_style (
    user_id     TEXT NOT NULL PRIMARY KEY,
    mode        TEXT NOT NULL,
    style_text  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    CONSTRAINT user_chat_commit_style_mode_check CHECK (mode IN ('default', 'custom')),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
)
""",
]

mysql = [
    """
CREATE TABLE IF NOT EXISTS user_chat_commit_style (
    user_id     VARCHAR(191) NOT NULL PRIMARY KEY,
    mode        VARCHAR(64) NOT NULL,
    style_text  TEXT NOT NULL,
    created_at  VARCHAR(64) NOT NULL,
    updated_at  VARCHAR(64) NOT NULL,
    CONSTRAINT user_chat_commit_style_mode_check CHECK (mode IN ('default', 'custom')),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
]

postgres = [
    """
CREATE TABLE IF NOT EXISTS user_chat_commit_style (
    user_id     TEXT NOT NULL PRIMARY KEY,
    mode        TEXT NOT NULL,
    style_text  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    CONSTRAINT user_chat_commit_style_mode_check CHECK (mode IN ('default', 'custom')),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
)
""",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
