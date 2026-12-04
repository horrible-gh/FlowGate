-- 222_graph_join_card.sql — F116-4 (join card, requirement 3.3) (MySQL/MariaDB)
-- Numbered after the integration branch's 220 (was 219_graph_join_card.sql): it must run after 216_graph_command_cards,
-- which rebuilds the same CHECK with 'exec' (the command card) and without 'join'. The list holds every node type of
-- both branches: document, gate, custom, exec (216) and join. A database that already
-- applied the old 219 name does not run this file: the boot rename repair (migration_rename_repair.py, pass 2) records it
-- as applied under that name. Such a database gets the full list from 223_graph_join_card_restore.sql (215a keeps its
-- join rows through 216).
-- graph_draft_nodes.node_type and graph_revision_nodes.node_type admit 'join': the join card, the one card that takes
-- arrows from two or more lines (F116-2 defined it in the model; F116-4 stores and runs it). A join card has no
-- document type (the document / doc_type pairing CHECK already holds for it) and no assignee.
-- Every CHECK that holds a column's value list is found by its clause (names node_type and 'custom', not doc_type: the
-- pairing CHECK stays) and dropped. The lookup runs twice per table, so a database where 216's *_node_type_check and
-- the old 219's *_node_type_chk both stand ends with neither. Then the CHECK is added again with the full list (the
-- 166 shape). Rows are not touched; safe to run again.
SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_draft_nodes' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%node_type%' AND cc.CHECK_CLAUSE LIKE '%custom%' AND cc.CHECK_CLAUSE NOT LIKE '%doc_type%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_draft_nodes DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;
SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_draft_nodes' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%node_type%' AND cc.CHECK_CLAUSE LIKE '%custom%' AND cc.CHECK_CLAUSE NOT LIKE '%doc_type%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_draft_nodes DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;
ALTER TABLE graph_draft_nodes ADD CONSTRAINT graph_draft_nodes_node_type_chk CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join'));

SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_revision_nodes' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%node_type%' AND cc.CHECK_CLAUSE LIKE '%custom%' AND cc.CHECK_CLAUSE NOT LIKE '%doc_type%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_revision_nodes DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;
SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_revision_nodes' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%node_type%' AND cc.CHECK_CLAUSE LIKE '%custom%' AND cc.CHECK_CLAUSE NOT LIKE '%doc_type%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_revision_nodes DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;
ALTER TABLE graph_revision_nodes ADD CONSTRAINT graph_revision_nodes_node_type_chk CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join'));

-- ── DOWN (rollback) ───────────────────────────────────────────────────────────
-- Not advised: a stored join card would break the narrower CHECK. Default rollback = revert the code only.
-- ── END DOWN ──────────────────────────────────────────────────────────────────
