-- 239_user_quick_messages.sql (mysql)
-- flowgate.v02test.0196 (F196-5): chat quick messages per account. See the sqlite file for the rationale.
-- Additive only, and reversible: drop the table, then delete its row from the migrations ledger. MySQL has no
-- CREATE INDEX IF NOT EXISTS, so the index is declared inside CREATE TABLE IF NOT EXISTS (same name and column as
-- the other dialects).

CREATE TABLE IF NOT EXISTS user_quick_messages (
    id          INTEGER      NOT NULL AUTO_INCREMENT,
    user_id     VARCHAR(191) NOT NULL,
    title       VARCHAR(191) NOT NULL,
    message     TEXT         NOT NULL,
    kind        VARCHAR(16)  NOT NULL,
    sort_order  INTEGER      NOT NULL DEFAULT 0,
    created_at  VARCHAR(40)  NOT NULL,
    updated_at  VARCHAR(40)  NOT NULL,
    PRIMARY KEY (id),
    KEY idx_user_quick_messages_user (user_id),
    CONSTRAINT fk_user_quick_messages_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ROW_FORMAT=DYNAMIC;
