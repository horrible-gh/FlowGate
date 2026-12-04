-- 222_graph_join_card.sql — F116-4 (join card, requirement 3.3)
-- Numbered after the integration branch's 220 (was 219_graph_join_card.sql): it must run after 216_graph_command_cards,
-- which rebuilds the same CHECK with 'exec' (the command card) and without 'join'. The list holds every node type of
-- both branches: document, gate, custom, exec (216) and join. A database that already
-- applied the old 219 name does not run this file: the boot rename repair (migration_rename_repair.py, pass 2) records it
-- as applied under that name. Such a database gets the full list from 223_graph_join_card_restore.sql (215a keeps its
-- join rows through 216).
-- graph_draft_nodes.node_type and graph_revision_nodes.node_type admit 'join': the join card, the one card that takes
-- arrows from two or more lines (F116-2 defined it in the model; F116-4 stores and runs it). A join card has no
-- document type (the document / doc_type pairing CHECK already holds for it) and no assignee.
--
-- SQLite cannot widen a CHECK in place, so both tables are rebuilt: every column, every row is kept (the 166 shape).
-- The replacement is created, filled, the old table dropped and the replacement renamed into place, so the foreign
-- keys that name graph_revision_nodes (graph_revision_edges, 143's assignment table) still name it and are never
-- rewritten to another table. The group cleanup trigger names both tables in its body: it is dropped before the old
-- tables go and created again (same name, same body) after the replacements are in place. Safe to run again: the
-- replacement names are cleared first and a second run rebuilds the same tables.
PRAGMA foreign_keys=OFF;
BEGIN;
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

COMMIT;
PRAGMA foreign_keys=ON;

-- ── DOWN (rollback) ───────────────────────────────────────────────────────────
-- Not advised: a stored join card would break the narrower CHECK. Default rollback = revert the code only (the widened
-- CHECK stays; a join card then stays open with nothing merged until the code is back).
-- ── END DOWN ──────────────────────────────────────────────────────────────────
