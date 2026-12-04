-- 221_graph_lines.sql — the line facts arrows cannot tell (MySQL/MariaDB)
-- Numbered after the integration branch's 220 (was 218_graph_lines.sql). A database that already applied it
-- under the old name does not run it again (the boot rename repair records it, same slug); every statement is IF NOT
-- EXISTS, so a second run would change nothing either.
-- Line numbers are computed from the execution edges on every read and never stored. Three facts are kept per Flow:
-- graph_line_mainlines: per branch card, the target of the arrow that continues its line (no row: the arrow connected
-- first); graph_line_pins: per pinned line number, the card the line starts at (a pinned number never moves and is not
-- handed out again, also after the card is removed); graph_line_edge_order: per arrow, the sequence it was first
-- connected in ("the arrow connected first" of a branch, never a save request's list order).
-- node and edge keys have no FK: nodes and edges change with the draft / revisions.
-- Additive; rollback: DROP TABLE graph_line_edge_order; DROP TABLE graph_line_pins; DROP TABLE graph_line_mainlines.
CREATE TABLE IF NOT EXISTS graph_line_mainlines (
    group_id         VARCHAR(191) NOT NULL,
    source_node_key  VARCHAR(200) NOT NULL,
    target_node_key  VARCHAR(200) NOT NULL,
    updated_at       VARCHAR(40) NOT NULL,
    updated_by       VARCHAR(191) NULL,
    PRIMARY KEY (group_id, source_node_key),
    CONSTRAINT fk_graph_line_mainlines_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS graph_line_pins (
    group_id       VARCHAR(191) NOT NULL,
    line_no        INTEGER NOT NULL,
    head_node_key  VARCHAR(200) NOT NULL,
    pinned_at      VARCHAR(40) NOT NULL,
    PRIMARY KEY (group_id, line_no),
    CONSTRAINT uq_graph_line_pins_head UNIQUE (group_id, head_node_key),
    CONSTRAINT fk_graph_line_pins_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE,
    CONSTRAINT ck_graph_line_pins_no CHECK (line_no >= 1)
);

CREATE TABLE IF NOT EXISTS graph_line_edge_order (
    group_id  VARCHAR(191) NOT NULL,
    edge_id   VARCHAR(200) NOT NULL,
    seq       INTEGER NOT NULL,
    PRIMARY KEY (group_id, edge_id),
    CONSTRAINT fk_graph_line_edge_order_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE,
    CONSTRAINT ck_graph_line_edge_order_seq CHECK (seq >= 1)
);
