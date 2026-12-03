-- 222_graph_join_card.sql — F116-4 (join card, requirement 3.3) (PostgreSQL)
-- Numbered after the integration branch's 220 (was 219_graph_join_card.sql): it must run after 216_graph_command_cards,
-- which rebuilds the same CHECK with 'exec' (the command card) and without 'join'. The list holds every node type of
-- both branches: document, gate, custom, exec (216) and join. A database that already
-- applied the old 219 name does not run this file: the boot rename repair (migration_rename_repair.py, pass 2) records it
-- as applied under that name. Such a database gets the full list from 223_graph_join_card_restore.sql (215a keeps its
-- join rows through 216).
-- graph_draft_nodes.node_type and graph_revision_nodes.node_type admit 'join': the join card, the one card that takes
-- arrows from two or more lines (F116-2 defined it in the model; F116-4 stores and runs it). A join card has no
-- document type (the document / doc_type pairing CHECK already holds for it) and no assignee.
-- The CHECK that holds each column's value list is found in the catalog and dropped (the node_type CHECKs that name
-- 'custom' and not doc_type: the pairing CHECK stays), then added again with the list widened (the 166 shape). Rows
-- are not touched; safe to run again.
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

-- ── DOWN (rollback) ───────────────────────────────────────────────────────────
-- Not advised: a stored join card would break the narrower CHECK. Default rollback = revert the code only.
-- ── END DOWN ──────────────────────────────────────────────────────────────────
