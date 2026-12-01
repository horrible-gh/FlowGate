-- 216_graph_command_cards.sql (PostgreSQL)
-- The command card (node_type 'exec'): a card that holds an ordered list of commands a person registered and the
-- record of each time the server ran them. graph_draft_nodes / graph_revision_nodes accept the new node type.
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT t.relname, c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = current_schema()
          AND t.relname IN ('graph_draft_nodes', 'graph_revision_nodes')
          AND c.contype = 'c'
          AND pg_get_constraintdef(c.oid) LIKE '%custom%'
    LOOP
        EXECUTE format('ALTER TABLE %I.%I DROP CONSTRAINT %I', current_schema(), r.relname, r.conname);
    END LOOP;
END $$;

ALTER TABLE graph_draft_nodes
    ADD CONSTRAINT graph_draft_nodes_node_type_check
    CHECK (node_type IN ('document', 'gate', 'custom', 'exec'));
ALTER TABLE graph_revision_nodes
    ADD CONSTRAINT graph_revision_nodes_node_type_check
    CHECK (node_type IN ('document', 'gate', 'custom', 'exec'));

CREATE TABLE IF NOT EXISTS graph_node_commands (
    group_id       TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key       TEXT NOT NULL,
    commands_json  TEXT NOT NULL,
    version        INTEGER NOT NULL,
    updated_at     TEXT NOT NULL,
    updated_by     TEXT,
    PRIMARY KEY (group_id, node_key)
);

CREATE TABLE IF NOT EXISTS graph_node_command_runs (
    command_run_id  TEXT PRIMARY KEY,
    group_id        TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key        TEXT NOT NULL,
    run_no          INTEGER NOT NULL,
    graph_run_id    TEXT,
    trigger_kind    TEXT NOT NULL,
    status          TEXT NOT NULL,
    total           INTEGER NOT NULL,
    succeeded       INTEGER NOT NULL,
    stopped_at      INTEGER,
    requested_by    TEXT,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    results_json    TEXT NOT NULL,
    UNIQUE (group_id, node_key, run_no)
);
CREATE INDEX IF NOT EXISTS idx_graph_node_command_runs_status ON graph_node_command_runs(status, group_id);
