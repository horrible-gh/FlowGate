-- 216_graph_node_documents_brief_slot.sql — flowgate.v02test.0081 0041-T (the test card's brief line) (PostgreSQL)
-- graph_node_documents.slot admits 'brief': the optional brief a person writes on a test (TS) card.
-- The CHECKs that read graph_node_documents.slot are found in the catalog and dropped, then added again with the list
-- widened (the same shape as 166). Rows are not touched; safe to run again.
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT DISTINCT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        JOIN pg_attribute a
          ON a.attrelid = t.oid
         AND a.attnum = ANY (c.conkey)
        WHERE n.nspname = current_schema()
          AND t.relname = 'graph_node_documents'
          AND c.contype = 'c'
          AND a.attname = 'slot'
    LOOP
        EXECUTE format('ALTER TABLE %I.graph_node_documents DROP CONSTRAINT %I', current_schema(), r.conname);
    END LOOP;
END $$;

ALTER TABLE graph_node_documents
    ADD CONSTRAINT graph_node_documents_slot_check
    CHECK (slot IN ('requirement', 'delegation', 'plan', 'deploy', 'instruction', 'brief', 'scenario', 'report'));

-- ── DOWN (rollback) ───────────────────────────────────────────────────────────
-- Default rollback = revert the code only (the widened CHECK stays; brief rows are read by nothing).
-- ── END DOWN ──────────────────────────────────────────────────────────────────
