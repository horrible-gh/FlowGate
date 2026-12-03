-- 223_graph_join_card_restore.sql — F116-6: widen the node_type CHECK and put back the join cards 215a held
-- Pairs with 215a_graph_join_hold.sql. On a pre-merge F116 database the boot rename repair records 222_graph_join_card
-- as already applied (it was applied as 219_graph_join_card), so 222 does not run there, while 216_graph_command_cards
-- has just rebuilt the CHECK with 'exec' and without 'join'. This file therefore rebuilds the CHECK to the full list itself
-- (the same statements as 222: document, gate, custom, exec, join) and then sets every row 215a recorded back to 'join'.
-- Only rows that are still 'custom' are touched. The hold table is dropped at the end.
-- On a fresh database and on a feature/v0.2.0 database the hold table is empty: this run only rebuilds the CHECK that
-- 222 has just built (same list) and changes no row. The hold table is created first if it is missing, so the file
-- also runs on its own.
--
-- SQLite cannot widen a CHECK in place: both tables are rebuilt with every column and row kept (the 222 / 166 shape).
PRAGMA foreign_keys=OFF;
BEGIN;

CREATE TABLE IF NOT EXISTS graph_join_card_holds (
    node_table   TEXT NOT NULL CHECK (node_table IN ('draft', 'revision')),
    group_id     TEXT NOT NULL,
    revision_no  INTEGER NOT NULL,
    node_key     TEXT NOT NULL,
    PRIMARY KEY (node_table, group_id, revision_no, node_key)
);
DROP TABLE IF EXISTS graph_draft_nodes_new;
DROP TABLE IF EXISTS graph_revision_nodes_new;

CREATE TABLE graph_draft_nodes_new (
    group_id              TEXT NOT NULL REFERENCES graph_drafts(group_id) ON DELETE CASCADE,
    node_key              TEXT NOT NULL,
    ordinal               INTEGER NOT NULL CHECK (ordinal >= 0),
    node_type             TEXT NOT NULL CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join')),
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

CREATE TABLE graph_revision_nodes_new (
    group_id              TEXT NOT NULL,
    revision_no           INTEGER NOT NULL,
    node_key              TEXT NOT NULL,
    ordinal               INTEGER NOT NULL CHECK (ordinal >= 0),
    node_type             TEXT NOT NULL CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join')),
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

DROP TRIGGER IF EXISTS trg_graph_definitions_group_deleted;
DROP TABLE graph_draft_nodes;
ALTER TABLE graph_draft_nodes_new RENAME TO graph_draft_nodes;
DROP TABLE graph_revision_nodes;
ALTER TABLE graph_revision_nodes_new RENAME TO graph_revision_nodes;
-- SQLite only (142's §5.3 trigger, unchanged): FK-independent cleanup for hard deletes run with foreign_keys OFF.
CREATE TRIGGER IF NOT EXISTS trg_graph_definitions_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_draft_edges WHERE group_id = OLD.group_id; DELETE FROM graph_draft_nodes WHERE group_id = OLD.group_id; DELETE FROM graph_drafts WHERE group_id = OLD.group_id; DELETE FROM graph_revision_edges WHERE group_id = OLD.group_id; DELETE FROM graph_revision_nodes WHERE group_id = OLD.group_id; DELETE FROM graph_revisions WHERE group_id = OLD.group_id; END;


-- Put back the join cards 215a held (only rows still stored as custom), then drop the hold table.
UPDATE graph_draft_nodes SET node_type = 'join'
 WHERE node_type = 'custom'
   AND EXISTS (SELECT 1 FROM graph_join_card_holds h
                WHERE h.node_table = 'draft' AND h.group_id = graph_draft_nodes.group_id
                  AND h.node_key = graph_draft_nodes.node_key);
UPDATE graph_revision_nodes SET node_type = 'join'
 WHERE node_type = 'custom'
   AND EXISTS (SELECT 1 FROM graph_join_card_holds h
                WHERE h.node_table = 'revision' AND h.group_id = graph_revision_nodes.group_id
                  AND h.revision_no = graph_revision_nodes.revision_no AND h.node_key = graph_revision_nodes.node_key);
DROP TABLE IF EXISTS graph_join_card_holds;

COMMIT;
PRAGMA foreign_keys=ON;

