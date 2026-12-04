-- 221_graph_lines.sql — the line facts arrows cannot tell (SQLite)
-- Numbered after the integration branch's 220 (was 218_graph_lines.sql). A database that already applied it
-- under the old name does not run it again (the boot rename repair records it, same slug); every statement is IF NOT
-- EXISTS, so a second run would change nothing either.
-- Line numbers are computed from the execution edges on every read and never stored. Three facts are kept per Flow:
-- graph_line_mainlines: per branch card, the target of the arrow that continues its line (no row: the arrow connected
-- first); graph_line_pins: per pinned line number, the card the line starts at (a pinned number never moves and is not
-- handed out again, also after the card is removed); graph_line_edge_order: per arrow, the sequence it was first
-- connected in ("the arrow connected first" of a branch, never a save request's list order).
-- node and edge keys have no FK: nodes and edges change with the draft / revisions.
-- Additive; rollback: DROP TRIGGER trg_graph_lines_group_deleted; DROP TABLE graph_line_edge_order; DROP TABLE graph_line_pins; DROP TABLE graph_line_mainlines.
BEGIN;

CREATE TABLE IF NOT EXISTS graph_line_mainlines (
    group_id         TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    source_node_key  TEXT NOT NULL,
    target_node_key  TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    updated_by       TEXT,
    PRIMARY KEY (group_id, source_node_key)
);

CREATE TABLE IF NOT EXISTS graph_line_pins (
    group_id       TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    line_no        INTEGER NOT NULL CHECK (line_no >= 1),
    head_node_key  TEXT NOT NULL,
    pinned_at      TEXT NOT NULL,
    PRIMARY KEY (group_id, line_no),
    CONSTRAINT uq_graph_line_pins_head UNIQUE (group_id, head_node_key)
);

CREATE TABLE IF NOT EXISTS graph_line_edge_order (
    group_id  TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    edge_id   TEXT NOT NULL,
    seq       INTEGER NOT NULL CHECK (seq >= 1),
    PRIMARY KEY (group_id, edge_id)
);

-- SQLite only (149_graph_node_memos pattern): FK-independent cleanup for hard deletes run with foreign_keys OFF.
CREATE TRIGGER IF NOT EXISTS trg_graph_lines_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_line_mainlines WHERE group_id = OLD.group_id; DELETE FROM graph_line_pins WHERE group_id = OLD.group_id; DELETE FROM graph_line_edge_order WHERE group_id = OLD.group_id; END;

COMMIT;
