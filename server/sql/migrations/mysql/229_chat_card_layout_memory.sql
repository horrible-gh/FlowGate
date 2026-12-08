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
    undo_id     VARCHAR(64)  NOT NULL PRIMARY KEY,
    group_id    VARCHAR(191) NOT NULL,
    user_id     VARCHAR(191) NULL,
    positions   TEXT         NOT NULL,
    created_at  VARCHAR(40)  NOT NULL,
    used_at     VARCHAR(40)  NULL,
    INDEX idx_graph_layout_undo_group (group_id),
    CONSTRAINT fk_graph_layout_undo_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS chat_card_layout_marks (
    group_id          VARCHAR(191) NOT NULL,
    node_key          VARCHAR(200) NOT NULL,
    user_id           VARCHAR(191) NULL,
    anchor_key        VARCHAR(200) NULL,
    x                 DOUBLE       NOT NULL,
    y                 DOUBLE       NOT NULL,
    placed_at         VARCHAR(40)  NOT NULL,
    sample_direction  VARCHAR(16)  NULL,
    sample_gap        DOUBLE       NULL,
    moved_at          VARCHAR(40)  NULL,
    PRIMARY KEY (group_id, node_key),
    INDEX idx_chat_card_layout_marks_user (user_id),
    CONSTRAINT fk_chat_card_layout_marks_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS user_canvas_width (
    user_id     VARCHAR(191) NOT NULL PRIMARY KEY,
    width       DOUBLE       NOT NULL,
    updated_at  VARCHAR(40)  NOT NULL,
    CONSTRAINT fk_user_canvas_width_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);
