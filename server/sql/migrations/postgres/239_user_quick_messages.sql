-- 239_user_quick_messages.sql (postgres)
-- flowgate.v02test.0196 (F196-5): chat quick messages per account. See the sqlite file for the rationale.
-- Additive only, and reversible: drop the table, then delete its row from the migrations ledger.

CREATE TABLE IF NOT EXISTS user_quick_messages (
    id          SERIAL  PRIMARY KEY,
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
