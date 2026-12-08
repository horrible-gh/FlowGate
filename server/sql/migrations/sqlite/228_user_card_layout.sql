-- 228_user_card_layout.sql
-- flowgate.v02test.0164 (F164-3): how a chat lays out the cards it places -- one row per user, the account's card
-- layout preference: horizontal (next card to the right), vertical (next card below) or auto (the server decides).
-- Read and written by the chat card placement (POST /api/v2/chat/flows/{flow_id}/cards, layout.preference); with no
-- row the placement asks once (409 layout_preference_required) when neither the request nor the Flow gives a direction.
--
-- A table of its own, like 206 user_designer_layout: user_ui_settings' row existence is the answer to "has this person
-- ever chosen a finished-card retention", and choosing a card direction must not create that row.
--
-- No schema default and no CHECK on purpose: the list (horizontal / vertical / auto) lives in
-- flowgate/interaction/chat/control/card_layout.py only. A stored value outside it reads back as no preference.
--
-- Additive only, and reversible: remove the table, then delete its row from the migrations ledger.

BEGIN;

CREATE TABLE IF NOT EXISTS user_card_layout (
    user_id     TEXT    NOT NULL PRIMARY KEY
                       REFERENCES users(user_id) ON DELETE CASCADE,
    preference  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

COMMIT;
