-- 216_graph_node_documents_brief_slot.sql — flowgate.v02test.0081 0041-T (the test card's brief line) (MySQL/MariaDB)
-- graph_node_documents.slot admits 'brief': the optional brief a person writes on a test (TS) card.
-- The CHECK that holds the slot value list is found by name, dropped and added again with the new value (the same
-- shape as 166). Rows are not touched; safe to run again.
SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_node_documents' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%slot%' AND cc.CHECK_CLAUSE LIKE '%requirement%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_node_documents DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;

ALTER TABLE graph_node_documents ADD CONSTRAINT graph_node_documents_slot_check CHECK (slot IN ('requirement', 'delegation', 'plan', 'deploy', 'instruction', 'brief', 'scenario', 'report'));

-- ── DOWN (rollback) ───────────────────────────────────────────────────────────
-- Default rollback = revert the code only (the widened CHECK stays; brief rows are read by nothing).
-- ── END DOWN ──────────────────────────────────────────────────────────────────
