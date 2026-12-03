-- 223_graph_join_card_restore.sql — F116-6: widen the node_type CHECK and put back the join cards 215a held (PostgreSQL)
-- Pairs with 215a_graph_join_hold.sql. On a pre-merge F116 database the boot rename repair records 222_graph_join_card
-- as already applied (it was applied as 219_graph_join_card), so 222 does not run there, while 216_graph_command_cards
-- has just rebuilt the CHECK with 'exec' and without 'join'. This file therefore rebuilds the CHECK to the full list itself
-- (the same statements as 222: document, gate, custom, exec, join) and then sets every row 215a recorded back to 'join'.
-- Only rows that are still 'custom' are touched. The hold table is dropped at the end.
-- On a fresh database and on a feature/v0.2.0 database the hold table is empty: this run only rebuilds the CHECK that
-- 222 has just built (same list) and changes no row. The hold table is created first if it is missing, so the file
-- also runs on its own.
CREATE TABLE IF NOT EXISTS graph_join_card_holds (
    node_table   TEXT NOT NULL CHECK (node_table IN ('draft', 'revision')),
    group_id     TEXT NOT NULL,
    revision_no  INTEGER NOT NULL,
    node_key     TEXT NOT NULL,
    PRIMARY KEY (node_table, group_id, revision_no, node_key)
);

DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT DISTINCT t.relname, c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        JOIN pg_attribute a
          ON a.attrelid = t.oid
         AND a.attnum = ANY (c.conkey)
        WHERE n.nspname = current_schema()
          AND t.relname IN ('graph_draft_nodes', 'graph_revision_nodes')
          AND c.contype = 'c'
          AND a.attname = 'node_type'
          AND pg_get_constraintdef(c.oid) LIKE '%custom%'
          AND pg_get_constraintdef(c.oid) NOT LIKE '%doc_type%'
    LOOP
        EXECUTE format('ALTER TABLE %I.%I DROP CONSTRAINT %I', current_schema(), r.relname, r.conname);
    END LOOP;
END $$;

ALTER TABLE graph_draft_nodes
    ADD CONSTRAINT graph_draft_nodes_node_type_check
    CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join'));
ALTER TABLE graph_revision_nodes
    ADD CONSTRAINT graph_revision_nodes_node_type_check
    CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join'));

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
