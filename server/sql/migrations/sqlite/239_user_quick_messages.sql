-- 239_user_quick_messages.sql (sqlite)
-- flowgate.v02test.0196 (F196-5): chat quick messages belong to the signed-in account, not to a project. One row per
-- quick message; the same list shows in every project. Read and written through GET/POST/PATCH/DELETE
-- /api/v1/me/quick-messages, which bind every statement to the caller's user_id and check no project permission.
--
-- There is no shared (project) quick message. The older project_messages rows with message_usage = 'chat' (210) are
-- left untouched here: moving them to accounts and cleaning them up wait on a user decision.
--
-- No CHECK on kind ('sticky' | 'once') or on the 1-12 character title, matching the CHECK-less project_messages
-- precedent: the routes validate them (flowgate/account/settings/quick_messages/routes.py).
--
-- Additive only, and reversible: drop the table, then delete its row from the migrations ledger.

CREATE TABLE IF NOT EXISTS user_quick_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL
                        REFERENCES users(user_id) ON DELETE CASCADE,
    title       TEXT    NOT NULL,
    message     TEXT    NOT NULL,
    kind        TEXT    NOT NULL,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_quick_messages_user ON user_quick_messages(user_id);
