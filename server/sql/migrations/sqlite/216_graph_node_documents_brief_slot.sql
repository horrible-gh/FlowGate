-- 216_graph_node_documents_brief_slot.sql — flowgate.v02test.0081 0041-T (the test card's brief line)
-- graph_node_documents.slot admits 'brief': the optional brief a person writes on a test (TS) card.
-- SQLite cannot widen a CHECK in place, so graph_node_documents is rebuilt: every column, every row is kept. Nothing
-- references graph_node_documents; its cleanup trigger sits on groups and names the table in its body, so it is
-- dropped before the old table goes and created again (same name, same body) after the replacement is renamed into
-- place, and the doc_id index is created again on the new table. Safe to run again.
PRAGMA foreign_keys=OFF;
BEGIN;
DROP TABLE IF EXISTS graph_node_documents_new;

CREATE TABLE graph_node_documents_new (
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key    TEXT NOT NULL,
    slot        TEXT NOT NULL CHECK (slot IN ('requirement', 'delegation', 'plan', 'deploy',
                                              'instruction', 'brief', 'scenario', 'report')),
    doc_type    TEXT NOT NULL,
    doc_id      TEXT NOT NULL,
    owned       INTEGER NOT NULL DEFAULT 1 CHECK (owned IN (0, 1)),
    ordinal     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    created_by  TEXT,
    PRIMARY KEY (group_id, node_key, slot, doc_type)
);

INSERT INTO graph_node_documents_new (group_id, node_key, slot, doc_type, doc_id, owned, ordinal, created_at, created_by)
SELECT group_id, node_key, slot, doc_type, doc_id, owned, ordinal, created_at, created_by FROM graph_node_documents;

DROP TRIGGER IF EXISTS trg_graph_node_documents_group_deleted;
DROP TABLE graph_node_documents;
ALTER TABLE graph_node_documents_new RENAME TO graph_node_documents;
CREATE INDEX IF NOT EXISTS idx_graph_node_documents_doc ON graph_node_documents(doc_id);
CREATE TRIGGER IF NOT EXISTS trg_graph_node_documents_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_documents WHERE group_id = OLD.group_id; END;

COMMIT;
PRAGMA foreign_keys=ON;

-- ── DOWN (rollback) ───────────────────────────────────────────────────────────
-- Default rollback = revert the code only (the widened CHECK stays; brief rows are read by nothing).
-- ── END DOWN ──────────────────────────────────────────────────────────────────
