"""subflow cards"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261224_1650_7s2f'
down_revision = '20261224_0640_f693'
rollback = "restore"

# node_type of graph_draft_nodes and graph_revision_nodes also takes 'subflow', 'subflow_start' and 'subflow_end'.
# Three new tables:
#   graph_draft_subflow_members     the subflow card a card of the draft is inside of (no row: the main canvas)
#   graph_revision_subflow_members  the same for a confirmed revision
#   graph_subflow_viewports         where a person last looked on the canvas inside a subflow card
# SQLite cannot change a CHECK, so both node tables are made again with every row. The trigger that cleans up after a
# deleted group names them: it goes first and comes back with the new tables added.
sqlite = [
    "DROP TRIGGER IF EXISTS trg_graph_definitions_group_deleted",
    """
CREATE TABLE graph_draft_nodes_new (
    group_id              TEXT NOT NULL REFERENCES graph_drafts(group_id) ON DELETE CASCADE,
    node_key              TEXT NOT NULL,
    ordinal               INTEGER NOT NULL CHECK (ordinal >= 0),
    node_type             TEXT NOT NULL CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join', 'subflow',
                                               'subflow_start', 'subflow_end')),
    doc_type              TEXT,
    palette_item_id       TEXT,
    label                 TEXT NOT NULL,
    assignee_kind         TEXT CHECK (assignee_kind IS NULL OR assignee_kind IN ('human', 'ai')),
    assignee_user_id      TEXT,
    assignee_provider_id  TEXT,
    PRIMARY KEY (group_id, node_key),
    UNIQUE (group_id, ordinal),
    CHECK ((node_type = 'document' AND doc_type IS NOT NULL) OR (node_type <> 'document' AND doc_type IS NULL)),
    CHECK ((assignee_kind IS NULL AND assignee_user_id IS NULL AND assignee_provider_id IS NULL)
        OR (assignee_kind = 'human' AND assignee_user_id IS NOT NULL)
        OR (assignee_kind = 'ai' AND assignee_provider_id IS NOT NULL))
)
""",
    """
INSERT INTO graph_draft_nodes_new
    (group_id, node_key, ordinal, node_type, doc_type, palette_item_id, label,
     assignee_kind, assignee_user_id, assignee_provider_id)
SELECT group_id, node_key, ordinal, node_type, doc_type, palette_item_id, label,
     assignee_kind, assignee_user_id, assignee_provider_id
FROM graph_draft_nodes
""",
    """
CREATE TABLE graph_revision_nodes_new (
    group_id              TEXT NOT NULL,
    revision_no           INTEGER NOT NULL,
    node_key              TEXT NOT NULL,
    ordinal               INTEGER NOT NULL CHECK (ordinal >= 0),
    node_type             TEXT NOT NULL CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join', 'subflow',
                                               'subflow_start', 'subflow_end')),
    doc_type              TEXT,
    palette_item_id       TEXT,
    label                 TEXT NOT NULL,
    assignee_kind         TEXT CHECK (assignee_kind IS NULL OR assignee_kind IN ('human', 'ai')),
    assignee_user_id      TEXT,
    assignee_provider_id  TEXT,
    PRIMARY KEY (group_id, revision_no, node_key),
    UNIQUE (group_id, revision_no, ordinal),
    FOREIGN KEY (group_id, revision_no) REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE,
    CHECK ((node_type = 'document' AND doc_type IS NOT NULL) OR (node_type <> 'document' AND doc_type IS NULL)),
    CHECK ((assignee_kind IS NULL AND assignee_user_id IS NULL AND assignee_provider_id IS NULL)
        OR (assignee_kind = 'human' AND assignee_user_id IS NOT NULL)
        OR (assignee_kind = 'ai' AND assignee_provider_id IS NOT NULL))
)
""",
    """
INSERT INTO graph_revision_nodes_new
    (group_id, revision_no, node_key, ordinal, node_type, doc_type, palette_item_id, label,
     assignee_kind, assignee_user_id, assignee_provider_id)
SELECT group_id, revision_no, node_key, ordinal, node_type, doc_type, palette_item_id, label,
     assignee_kind, assignee_user_id, assignee_provider_id
FROM graph_revision_nodes
""",
    "DROP TABLE graph_draft_nodes",
    "ALTER TABLE graph_draft_nodes_new RENAME TO graph_draft_nodes",
    "DROP TABLE graph_revision_nodes",
    "ALTER TABLE graph_revision_nodes_new RENAME TO graph_revision_nodes",
    """
CREATE TABLE IF NOT EXISTS graph_draft_subflow_members (
    group_id     TEXT NOT NULL,
    node_key     TEXT NOT NULL,
    subflow_key  TEXT NOT NULL,
    PRIMARY KEY (group_id, node_key),
    FOREIGN KEY (group_id, node_key) REFERENCES graph_draft_nodes (group_id, node_key) ON DELETE CASCADE
)
""",
    """
CREATE TABLE IF NOT EXISTS graph_revision_subflow_members (
    group_id     TEXT NOT NULL,
    revision_no  INTEGER NOT NULL,
    node_key     TEXT NOT NULL,
    subflow_key  TEXT NOT NULL,
    PRIMARY KEY (group_id, revision_no, node_key),
    FOREIGN KEY (group_id, revision_no, node_key)
        REFERENCES graph_revision_nodes (group_id, revision_no, node_key) ON DELETE CASCADE
)
""",
    """
CREATE TABLE IF NOT EXISTS graph_subflow_viewports (
    group_id     TEXT NOT NULL,
    user_id      TEXT NOT NULL,
    subflow_key  TEXT NOT NULL,
    x            REAL NOT NULL,
    y            REAL NOT NULL,
    zoom         REAL NOT NULL,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (group_id, user_id, subflow_key),
    CONSTRAINT graph_subflow_viewports_zoom_check CHECK (zoom > 0),
    FOREIGN KEY (group_id) REFERENCES groups (group_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
)
""",
    "CREATE INDEX IF NOT EXISTS idx_graph_subflow_viewports_user ON graph_subflow_viewports(user_id)",
    """
CREATE TRIGGER trg_graph_definitions_group_deleted AFTER DELETE ON groups BEGIN
    DELETE FROM graph_draft_subflow_members WHERE group_id = OLD.group_id;
    DELETE FROM graph_draft_edges WHERE group_id = OLD.group_id;
    DELETE FROM graph_draft_nodes WHERE group_id = OLD.group_id;
    DELETE FROM graph_drafts WHERE group_id = OLD.group_id;
    DELETE FROM graph_revision_subflow_members WHERE group_id = OLD.group_id;
    DELETE FROM graph_revision_edges WHERE group_id = OLD.group_id;
    DELETE FROM graph_revision_nodes WHERE group_id = OLD.group_id;
    DELETE FROM graph_revisions WHERE group_id = OLD.group_id;
    DELETE FROM graph_subflow_viewports WHERE group_id = OLD.group_id;
END
""",
    "DROP TRIGGER IF EXISTS trg_graph_subflow_viewports_user_deleted",
    """
CREATE TRIGGER trg_graph_subflow_viewports_user_deleted AFTER DELETE ON users BEGIN
    DELETE FROM graph_subflow_viewports WHERE user_id = OLD.user_id;
END
""",
]
# One ALTER TABLE per table, so that a run that is cut off leaves the old CHECK or the new one and can be repeated.
mysql = [
    """
ALTER TABLE graph_draft_nodes
    DROP CONSTRAINT graph_draft_nodes_node_type_check,
    ADD CONSTRAINT graph_draft_nodes_node_type_check
        CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join', 'subflow', 'subflow_start', 'subflow_end'))
""",
    """
ALTER TABLE graph_revision_nodes
    DROP CONSTRAINT graph_revision_nodes_node_type_check,
    ADD CONSTRAINT graph_revision_nodes_node_type_check
        CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join', 'subflow', 'subflow_start', 'subflow_end'))
""",
    """
CREATE TABLE IF NOT EXISTS graph_draft_subflow_members (
    group_id     VARCHAR(191) NOT NULL,
    node_key     VARCHAR(200) NOT NULL,
    subflow_key  VARCHAR(200) NOT NULL,
    PRIMARY KEY (group_id, node_key),
    FOREIGN KEY (group_id, node_key) REFERENCES graph_draft_nodes (group_id, node_key) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
    """
CREATE TABLE IF NOT EXISTS graph_revision_subflow_members (
    group_id     VARCHAR(191) NOT NULL,
    revision_no  INT NOT NULL,
    node_key     VARCHAR(200) NOT NULL,
    subflow_key  VARCHAR(200) NOT NULL,
    PRIMARY KEY (group_id, revision_no, node_key),
    FOREIGN KEY (group_id, revision_no, node_key)
        REFERENCES graph_revision_nodes (group_id, revision_no, node_key) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
    """
CREATE TABLE IF NOT EXISTS graph_subflow_viewports (
    group_id     VARCHAR(191) NOT NULL,
    user_id      VARCHAR(191) NOT NULL,
    subflow_key  VARCHAR(200) NOT NULL,
    x            DOUBLE NOT NULL,
    y            DOUBLE NOT NULL,
    zoom         DOUBLE NOT NULL,
    updated_at   VARCHAR(40) NOT NULL,
    PRIMARY KEY (group_id, user_id, subflow_key),
    KEY idx_graph_subflow_viewports_user (user_id),
    CONSTRAINT graph_subflow_viewports_zoom_check CHECK (zoom > 0),
    FOREIGN KEY (group_id) REFERENCES `groups` (group_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin
""",
]
postgres = [
    """
ALTER TABLE graph_draft_nodes
    DROP CONSTRAINT graph_draft_nodes_node_type_check,
    ADD CONSTRAINT graph_draft_nodes_node_type_check
        CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join', 'subflow', 'subflow_start', 'subflow_end'))
""",
    """
ALTER TABLE graph_revision_nodes
    DROP CONSTRAINT graph_revision_nodes_node_type_check,
    ADD CONSTRAINT graph_revision_nodes_node_type_check
        CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join', 'subflow', 'subflow_start', 'subflow_end'))
""",
    """
CREATE TABLE IF NOT EXISTS graph_draft_subflow_members (
    group_id     TEXT NOT NULL,
    node_key     TEXT NOT NULL,
    subflow_key  TEXT NOT NULL,
    PRIMARY KEY (group_id, node_key),
    FOREIGN KEY (group_id, node_key) REFERENCES graph_draft_nodes (group_id, node_key) ON DELETE CASCADE
)
""",
    """
CREATE TABLE IF NOT EXISTS graph_revision_subflow_members (
    group_id     TEXT NOT NULL,
    revision_no  INTEGER NOT NULL,
    node_key     TEXT NOT NULL,
    subflow_key  TEXT NOT NULL,
    PRIMARY KEY (group_id, revision_no, node_key),
    FOREIGN KEY (group_id, revision_no, node_key)
        REFERENCES graph_revision_nodes (group_id, revision_no, node_key) ON DELETE CASCADE
)
""",
    """
CREATE TABLE IF NOT EXISTS graph_subflow_viewports (
    group_id     TEXT NOT NULL,
    user_id      TEXT NOT NULL,
    subflow_key  TEXT NOT NULL,
    x            DOUBLE PRECISION NOT NULL,
    y            DOUBLE PRECISION NOT NULL,
    zoom         DOUBLE PRECISION NOT NULL,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (group_id, user_id, subflow_key),
    CONSTRAINT graph_subflow_viewports_zoom_check CHECK (zoom > 0),
    FOREIGN KEY (group_id) REFERENCES groups (group_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
)
""",
    "CREATE INDEX IF NOT EXISTS idx_graph_subflow_viewports_user ON graph_subflow_viewports(user_id)",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
