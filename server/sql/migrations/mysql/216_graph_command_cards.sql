-- 216_graph_command_cards.sql (MySQL/MariaDB)
-- The command card (node_type 'exec'): graph_draft_nodes / graph_revision_nodes accept the new node type, and the
-- card's command list and run records get their tables.
SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_draft_nodes' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%node_type%' AND cc.CHECK_CLAUSE LIKE '%custom%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_draft_nodes DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;

ALTER TABLE graph_draft_nodes ADD CONSTRAINT graph_draft_nodes_node_type_check CHECK (node_type IN ('document', 'gate', 'custom', 'exec'));

SET @fg_chk := (
  SELECT tc.CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS tc
  JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
  WHERE tc.CONSTRAINT_SCHEMA=DATABASE() AND tc.TABLE_NAME='graph_revision_nodes' AND tc.CONSTRAINT_TYPE='CHECK'
    AND cc.CHECK_CLAUSE LIKE '%node_type%' AND cc.CHECK_CLAUSE LIKE '%custom%' LIMIT 1
);
SET @fg_sql := IF(@fg_chk IS NULL, 'SELECT 1', CONCAT('ALTER TABLE graph_revision_nodes DROP CHECK `', REPLACE(@fg_chk,'`','``'), '`'));
PREPARE fg_stmt FROM @fg_sql; EXECUTE fg_stmt; DEALLOCATE PREPARE fg_stmt;

ALTER TABLE graph_revision_nodes ADD CONSTRAINT graph_revision_nodes_node_type_check CHECK (node_type IN ('document', 'gate', 'custom', 'exec'));

CREATE TABLE IF NOT EXISTS graph_node_commands (
    group_id       VARCHAR(191) NOT NULL,
    node_key       VARCHAR(200) NOT NULL,
    commands_json  LONGTEXT NOT NULL,
    version        INTEGER NOT NULL,
    updated_at     VARCHAR(40) NOT NULL,
    updated_by     VARCHAR(191) NULL,
    PRIMARY KEY (group_id, node_key),
    CONSTRAINT fk_graph_node_commands_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS graph_node_command_runs (
    command_run_id  VARCHAR(80) NOT NULL PRIMARY KEY,
    group_id        VARCHAR(191) NOT NULL,
    node_key        VARCHAR(200) NOT NULL,
    run_no          INTEGER NOT NULL,
    graph_run_id    VARCHAR(80) NULL,
    trigger_kind    VARCHAR(16) NOT NULL,
    status          VARCHAR(16) NOT NULL,
    total           INTEGER NOT NULL,
    succeeded       INTEGER NOT NULL,
    stopped_at      INTEGER NULL,
    requested_by    VARCHAR(191) NULL,
    started_at      VARCHAR(40) NOT NULL,
    finished_at     VARCHAR(40) NULL,
    results_json    LONGTEXT NOT NULL,
    UNIQUE KEY uq_graph_node_command_runs_no (group_id, node_key, run_no),
    KEY idx_graph_node_command_runs_status (status, group_id),
    CONSTRAINT fk_graph_node_command_runs_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE
);
