-- 219_graph_join_card.sql — F116-4 (join card, requirement 3.3) (MySQL/MariaDB)
-- graph_draft_nodes.node_type and graph_revision_nodes.node_type admit 'join': the join card, the one card that takes
-- arrows from two or more lines (F116-2 defined it in the model; F116-4 stores and runs it). A join card has no
-- document type (the document / doc_type pairing CHECK already holds for it) and no assignee.
-- The CHECK that holds each column's value list is found by its clause (names node_type and 'custom', not doc_type:
-- the pairing CHECK stays), dropped and added again with the list widened (the 166 shape). Rows are not touched; safe
-- to run again.
SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_draft_nodes' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%node_type%' AND cc.CHECK_CLAUSE LIKE '%custom%' AND cc.CHECK_CLAUSE NOT LIKE '%doc_type%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_draft_nodes DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;
ALTER TABLE graph_draft_nodes ADD CONSTRAINT graph_draft_nodes_node_type_chk CHECK (node_type IN ('document', 'gate', 'custom', 'join'));

SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_revision_nodes' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%node_type%' AND cc.CHECK_CLAUSE LIKE '%custom%' AND cc.CHECK_CLAUSE NOT LIKE '%doc_type%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_revision_nodes DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;
ALTER TABLE graph_revision_nodes ADD CONSTRAINT graph_revision_nodes_node_type_chk CHECK (node_type IN ('document', 'gate', 'custom', 'join'));

-- ── DOWN (rollback) ───────────────────────────────────────────────────────────
-- Not advised: a stored join card would break the narrower CHECK. Default rollback = revert the code only.
-- ── END DOWN ──────────────────────────────────────────────────────────────────
