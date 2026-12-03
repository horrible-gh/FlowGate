-- 223_graph_join_card_restore.sql — F116-6: widen the node_type CHECK and put back the join cards 215a held (MySQL/MariaDB)
-- Pairs with 215a_graph_join_hold.sql. On a pre-merge F116 database the boot rename repair records 222_graph_join_card
-- as already applied (it was applied as 219_graph_join_card), so 222 does not run there, while 216_graph_command_cards
-- has just rebuilt the CHECK with 'exec' and without 'join'. This file therefore rebuilds the CHECK to the full list itself
-- (the same statements as 222: document, gate, custom, exec, join) and then sets every row 215a recorded back to 'join'.
-- Only rows that are still 'custom' are touched. The hold table is dropped at the end.
-- On a fresh database and on a feature/v0.2.0 database the hold table is empty: this run only rebuilds the CHECK that
-- 222 has just built (same list) and changes no row. The hold table is created first if it is missing, so the file
-- also runs on its own.
CREATE TABLE IF NOT EXISTS graph_join_card_holds (
    node_table   VARCHAR(16) NOT NULL,
    group_id     VARCHAR(191) NOT NULL,
    revision_no  INTEGER NOT NULL,
    node_key     VARCHAR(200) NOT NULL,
    PRIMARY KEY (node_table, group_id, revision_no, node_key),
    CONSTRAINT graph_join_card_holds_table_chk CHECK (node_table IN ('draft', 'revision'))
);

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
