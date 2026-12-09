-- 226_user_designer_font_scale.sql
-- flowgate.v02test.0160 (F160-3): the Designer font size -- one row per user for the six values the Preferences
-- window sets (File > Preferences... > Font size): "all" and the chat / document / panel / code / terminal areas, in percent.
-- Read and written through GET/PATCH /api/v1/me/ui-settings (designer_font_scale_all / _chat / _document / _panel /
-- _code / _terminal).
--
-- A table of its own, like 206 user_designer_layout: user_ui_settings' row existence is the answer to "has this
-- person ever chosen a finished-card retention" (is_default), and changing a font size must not create that row.
--
-- No schema default and no CHECK on purpose: the closed list (85 / 90 / 100 / 110 / 120 / 135 / 150) and the default
-- (100) live in flowgate/account/settings/ui/service.py only. A stored value outside the list reads back as 100.
--
-- Additive only, and reversible: remove the table, then delete its row from the migrations ledger.

BEGIN;

CREATE TABLE IF NOT EXISTS user_designer_font_scale (
    user_id        TEXT    NOT NULL PRIMARY KEY
                           REFERENCES users(user_id) ON DELETE CASCADE,
    scale_all      INTEGER NOT NULL,
    scale_chat     INTEGER NOT NULL,
    scale_document INTEGER NOT NULL,
    scale_panel    INTEGER NOT NULL,
    scale_code     INTEGER NOT NULL,
    scale_terminal INTEGER NOT NULL,
    created_at     TEXT    NOT NULL,
    updated_at     TEXT    NOT NULL
);

COMMIT;
