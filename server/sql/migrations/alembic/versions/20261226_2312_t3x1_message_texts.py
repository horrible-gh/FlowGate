"""message texts"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261226_2312_t3x1'
down_revision = '20261225_1525_c7d2'
rollback = "code_ok"

# Pasted texts kept as files (message_texts) and the messages that carry them (message_text_links).
# Like message_images: deliberately no document or turn foreign keys.
sqlite = [
    """
CREATE TABLE message_texts (
    text_id      VARCHAR(64) PRIMARY KEY,
    flow_id      VARCHAR(200) NOT NULL,
    project_id   VARCHAR(100) NOT NULL,
    uploaded_by  VARCHAR(100) NOT NULL,
    sha256       VARCHAR(64) NOT NULL,
    size         INTEGER NOT NULL,
    chars        INTEGER NOT NULL,
    line_count   INTEGER NOT NULL,
    head         VARCHAR(200) NOT NULL,
    file_path    TEXT NOT NULL,
    state        VARCHAR(16) NOT NULL CHECK (state IN ('temp', 'linked')),
    created_at   VARCHAR(40) NOT NULL,
    linked_at    VARCHAR(40)
)
""",
    "CREATE INDEX ix_message_texts_expiry ON message_texts(state, created_at)",
    "CREATE INDEX ix_message_texts_flow ON message_texts(flow_id)",
    """
CREATE TABLE message_text_links (
    flow_id          VARCHAR(200) NOT NULL,
    conversation_id  VARCHAR(200) NOT NULL,
    seq              INTEGER NOT NULL,
    text_id          VARCHAR(64) NOT NULL UNIQUE,
    position         INTEGER NOT NULL,
    name             VARCHAR(200) NOT NULL,
    PRIMARY KEY (conversation_id, seq, position)
)
""",
]
mysql = [
    """
CREATE TABLE IF NOT EXISTS message_texts (
    text_id      VARCHAR(64) NOT NULL,
    flow_id      VARCHAR(200) NOT NULL,
    project_id   VARCHAR(100) NOT NULL,
    uploaded_by  VARCHAR(100) NOT NULL,
    sha256       VARCHAR(64) NOT NULL,
    size         INT NOT NULL,
    chars        INT NOT NULL,
    line_count   INT NOT NULL,
    head         VARCHAR(200) NOT NULL,
    file_path    LONGTEXT NOT NULL,
    state        VARCHAR(16) NOT NULL,
    created_at   VARCHAR(40) NOT NULL,
    linked_at    VARCHAR(40),
    PRIMARY KEY (text_id),
    KEY ix_message_texts_expiry (state, created_at),
    KEY ix_message_texts_flow (flow_id),
    CONSTRAINT message_texts_state_check CHECK (state IN ('temp', 'linked'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
    """
CREATE TABLE IF NOT EXISTS message_text_links (
    flow_id          VARCHAR(200) NOT NULL,
    conversation_id  VARCHAR(200) NOT NULL,
    seq              INT NOT NULL,
    text_id          VARCHAR(64) NOT NULL,
    position         INT NOT NULL,
    name             VARCHAR(200) NOT NULL,
    PRIMARY KEY (conversation_id, seq, position),
    UNIQUE KEY message_text_links_text_id_key (text_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
]
postgres = [
    """
CREATE TABLE message_texts (
    text_id      VARCHAR(64) PRIMARY KEY,
    flow_id      VARCHAR(200) NOT NULL,
    project_id   VARCHAR(100) NOT NULL,
    uploaded_by  VARCHAR(100) NOT NULL,
    sha256       VARCHAR(64) NOT NULL,
    size         INTEGER NOT NULL,
    chars        INTEGER NOT NULL,
    line_count   INTEGER NOT NULL,
    head         VARCHAR(200) NOT NULL,
    file_path    TEXT NOT NULL,
    state        VARCHAR(16) NOT NULL CHECK (state IN ('temp', 'linked')),
    created_at   VARCHAR(40) NOT NULL,
    linked_at    VARCHAR(40)
)
""",
    "CREATE INDEX ix_message_texts_expiry ON message_texts(state, created_at)",
    "CREATE INDEX ix_message_texts_flow ON message_texts(flow_id)",
    """
CREATE TABLE message_text_links (
    flow_id          VARCHAR(200) NOT NULL,
    conversation_id  VARCHAR(200) NOT NULL,
    seq              INTEGER NOT NULL,
    text_id          VARCHAR(64) NOT NULL UNIQUE,
    position         INTEGER NOT NULL,
    name             VARCHAR(200) NOT NULL,
    PRIMARY KEY (conversation_id, seq, position)
)
""",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
