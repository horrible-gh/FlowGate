-- 229_chat_card_layout_memory.sql
-- flowgate.v02test.0164 (F164-4): what the chat card layout remembers between placements.
--   graph_layout_undo       one row per tidy of a Flow (POST /api/v2/chat/flows/{flow_id}/cards rearranged an untidy
--                           Flow before placing): the positions the moved cards had, restored by layout.undo_id.
--   chat_card_layout_marks  one row per card a chat placed at a computed position: where it was put and after which
--                           card. A person moving it within an hour (PUT /canvas/layout) records the direction and gap
--                           they moved it to (sample_*); two samples or more teach the auto mode.
--   user_canvas_width       one row per user: the Canvas width (world units) they last looked at, the auto mode line
--                           wrap width (none: 6 cards, 1,560).
-- The meaning of every value lives in flowgate/interaction/chat/control/card_tidy.py and layout_memory.py.
--
-- Additive only, and reversible: remove the three tables, then delete its row from the migrations ledger.

CREATE TABLE IF NOT EXISTS graph_layout_undo (
    undo_id     TEXT    NOT NULL PRIMARY KEY,
    group_id    TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    user_id     TEXT,
    positions   TEXT    NOT NULL,
    created_at  TEXT    NOT NULL,
    used_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_graph_layout_undo_group ON graph_layout_undo(group_id);

CREATE TABLE IF NOT EXISTS chat_card_layout_marks (
    group_id          TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key          TEXT    NOT NULL,
    user_id           TEXT,
    anchor_key        TEXT,
    x                 DOUBLE PRECISION NOT NULL,
    y                 DOUBLE PRECISION NOT NULL,
    placed_at         TEXT    NOT NULL,
    sample_direction  TEXT,
    sample_gap        DOUBLE PRECISION,
    moved_at          TEXT,
    PRIMARY KEY (group_id, node_key)
);
CREATE INDEX IF NOT EXISTS idx_chat_card_layout_marks_user ON chat_card_layout_marks(user_id);

CREATE TABLE IF NOT EXISTS user_canvas_width (
    user_id     TEXT    NOT NULL PRIMARY KEY
                       REFERENCES users(user_id) ON DELETE CASCADE,
    width       DOUBLE PRECISION NOT NULL,
    updated_at  TEXT    NOT NULL
);
