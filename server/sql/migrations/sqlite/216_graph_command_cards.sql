-- 216_graph_command_cards.sql
-- The command card (node_type 'exec'): a card that holds an ordered list of commands a person registered and the
-- record of each time the server ran them. graph_draft_nodes / graph_revision_nodes accept the new node type
-- (table rebuild: SQLite cannot alter a CHECK), every row kept.
PRAGMA foreign_keys=OFF;
BEGIN;

DROP TRIGGER IF EXISTS trg_graph_definitions_group_deleted;

DROP TABLE IF EXISTS graph_draft_nodes_new;
CREATE TABLE graph_draft_nodes_new (
    group_id              TEXT NOT NULL REFERENCES graph_drafts(group_id) ON DELETE CASCADE,
    node_key              TEXT NOT NULL,
    ordinal               INTEGER NOT NULL CHECK (ordinal >= 0),
    node_type             TEXT NOT NULL CHECK (node_type IN ('document', 'gate', 'custom', 'exec')),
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
);
INSERT INTO graph_draft_nodes_new (group_id, node_key, ordinal, node_type, doc_type, palette_item_id, label,
                                   assignee_kind, assignee_user_id, assignee_provider_id)
    SELECT group_id, node_key, ordinal, node_type, doc_type, palette_item_id, label,
           assignee_kind, assignee_user_id, assignee_provider_id FROM graph_draft_nodes;
DROP TABLE graph_draft_nodes;
ALTER TABLE graph_draft_nodes_new RENAME TO graph_draft_nodes;

DROP TABLE IF EXISTS graph_revision_nodes_new;
CREATE TABLE graph_revision_nodes_new (
    group_id              TEXT NOT NULL,
    revision_no           INTEGER NOT NULL,
    node_key              TEXT NOT NULL,
    ordinal               INTEGER NOT NULL CHECK (ordinal >= 0),
    node_type             TEXT NOT NULL CHECK (node_type IN ('document', 'gate', 'custom', 'exec')),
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
);
INSERT INTO graph_revision_nodes_new (group_id, revision_no, node_key, ordinal, node_type, doc_type, palette_item_id,
                                      label, assignee_kind, assignee_user_id, assignee_provider_id)
    SELECT group_id, revision_no, node_key, ordinal, node_type, doc_type, palette_item_id,
           label, assignee_kind, assignee_user_id, assignee_provider_id FROM graph_revision_nodes;
DROP TABLE graph_revision_nodes;
ALTER TABLE graph_revision_nodes_new RENAME TO graph_revision_nodes;

CREATE TRIGGER IF NOT EXISTS trg_graph_definitions_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_draft_edges WHERE group_id = OLD.group_id; DELETE FROM graph_draft_nodes WHERE group_id = OLD.group_id; DELETE FROM graph_drafts WHERE group_id = OLD.group_id; DELETE FROM graph_revision_edges WHERE group_id = OLD.group_id; DELETE FROM graph_revision_nodes WHERE group_id = OLD.group_id; DELETE FROM graph_revisions WHERE group_id = OLD.group_id; END;

-- The card's command list (one row per card; commands_json is the ordered list).
CREATE TABLE IF NOT EXISTS graph_node_commands (
    group_id       TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key       TEXT NOT NULL,
    commands_json  TEXT NOT NULL,
    version        INTEGER NOT NULL,
    updated_at     TEXT NOT NULL,
    updated_by     TEXT,
    PRIMARY KEY (group_id, node_key)
);

-- One row per time the card's commands ran; a new run never replaces an earlier one.
CREATE TABLE IF NOT EXISTS graph_node_command_runs (
    command_run_id  TEXT PRIMARY KEY,
    group_id        TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key        TEXT NOT NULL,
    run_no          INTEGER NOT NULL,
    graph_run_id    TEXT,
    trigger_kind    TEXT NOT NULL,
    status          TEXT NOT NULL,
    total           INTEGER NOT NULL,
    succeeded       INTEGER NOT NULL,
    stopped_at      INTEGER,
    requested_by    TEXT,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    results_json    TEXT NOT NULL,
    UNIQUE (group_id, node_key, run_no)
);
CREATE INDEX IF NOT EXISTS idx_graph_node_command_runs_status ON graph_node_command_runs(status, group_id);

CREATE TRIGGER IF NOT EXISTS trg_graph_node_commands_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_commands WHERE group_id = OLD.group_id; DELETE FROM graph_node_command_runs WHERE group_id = OLD.group_id; END;

COMMIT;
PRAGMA foreign_keys=ON;
