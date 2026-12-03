-- 215a_graph_join_hold.sql — F116-6: keep the join cards of a pre-merge F116 database through 216_graph_command_cards (MySQL/MariaDB)
-- A database that ran this Flow before the merge with feature/v0.2.0 holds the old 219_graph_join_card.sql: its node_type
-- CHECK admits 'join' and it may already store join cards, while 216_graph_command_cards.sql (feature/v0.2.0) has not run
-- yet. 216 rebuilds the same CHECK with 'exec' and without 'join', so on that database it fails on the first join row
-- and the boot stops. 222_graph_join_card.sql cannot help there: the boot rename repair (migration_rename_repair.py,
-- pass 2: same slug, old name gone from disk) records 222 as already applied under the old 219 name, so 222 never runs.
-- This file runs before every 216 file (215a sorts after 215_* and before 216_*). It writes down which rows are join
-- cards and stores them as 'custom' for the few migrations in between (no document type, no assignee: both CHECKs still
-- hold). 223_graph_join_card_restore.sql widens the CHECK again and puts every recorded row back to 'join'.
-- On any other database (fresh, feature/v0.2.0 only, already merged) there is no join row yet, so only the empty hold
-- table is created and 223 drops it.
CREATE TABLE IF NOT EXISTS graph_join_card_holds (
    node_table   VARCHAR(16) NOT NULL,
    group_id     VARCHAR(191) NOT NULL,
    revision_no  INTEGER NOT NULL,
    node_key     VARCHAR(200) NOT NULL,
    PRIMARY KEY (node_table, group_id, revision_no, node_key),
    CONSTRAINT graph_join_card_holds_table_chk CHECK (node_table IN ('draft', 'revision'))
);

INSERT IGNORE INTO graph_join_card_holds (node_table, group_id, revision_no, node_key)
    SELECT 'draft', group_id, 0, node_key FROM graph_draft_nodes WHERE node_type = 'join';
INSERT IGNORE INTO graph_join_card_holds (node_table, group_id, revision_no, node_key)
    SELECT 'revision', group_id, revision_no, node_key FROM graph_revision_nodes WHERE node_type = 'join';

UPDATE graph_draft_nodes SET node_type = 'custom' WHERE node_type = 'join';
UPDATE graph_revision_nodes SET node_type = 'custom' WHERE node_type = 'join';
