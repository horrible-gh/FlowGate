-- 227_user_designer_view.sql
-- flowgate.v02test.0160 (F160-4): the Designer tab visibility and the start layout density -- one row per user for what the
-- Preferences window sets (File > Preferences... > Tab visibility / Layout density): which of the five tabs (project explorer,
-- file explorer, palette, conversation, Git) are hidden, and the density the Designer starts in.
-- Read and written through GET/PATCH /api/v1/me/ui-settings (designer_tab_hidden_project / _file / _palette /
-- _conversation / _git as booleans, and designer_start_density).
--
-- A table of its own, like 206 user_designer_layout and 226 user_designer_font_scale: user_ui_settings' row existence is the
-- answer to "has this person ever chosen a finished-card retention" (is_default), and changing a tab or the density must
-- not create that row.
--
-- No schema default and no CHECK on purpose: the density list (wide / normal / narrow / freeform), its default (normal)
-- and the hidden flags (0 = shown, 1 = hidden; default 0) live in flowgate/account/settings/ui/service.py only. A stored
-- value outside them reads back as the default.
--
-- Additive only, and reversible: remove the table, then delete its row from the migrations ledger.

BEGIN;

CREATE TABLE IF NOT EXISTS user_designer_view (
    user_id           TEXT    NOT NULL PRIMARY KEY
                              REFERENCES users(user_id) ON DELETE CASCADE,
    hide_project      INTEGER NOT NULL,
    hide_file         INTEGER NOT NULL,
    hide_palette      INTEGER NOT NULL,
    hide_conversation INTEGER NOT NULL,
    hide_git          INTEGER NOT NULL,
    start_density     TEXT    NOT NULL,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL
);

COMMIT;
