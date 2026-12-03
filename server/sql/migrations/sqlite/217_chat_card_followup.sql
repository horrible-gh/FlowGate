BEGIN;
-- F95: the chat wakes up after its card run stops.
--   user_conversation_settings.card_followup_limit  카드 후속 처리: how many times the chat that started a card run
--                                                   is called again when that run stops (NULL = 3, 0 = 안 함).
--   chat_card_followups  one row per Flow: the chat that last started its card run, the mode it started in and how
--                        many wake-ups this chain has used.
ALTER TABLE user_conversation_settings ADD COLUMN card_followup_limit INTEGER NULL CHECK (card_followup_limit BETWEEN 0 AND 10);
CREATE TABLE IF NOT EXISTS chat_card_followups (
    group_id            VARCHAR(191) PRIMARY KEY,
    chat_doc_id         VARCHAR(191) NOT NULL,
    user_id             VARCHAR(191) NOT NULL,
    project_id          VARCHAR(191) NOT NULL,
    armed_mode          VARCHAR(16)  NOT NULL CHECK (armed_mode IN ('edit', 'edit_once')),
    state               VARCHAR(16)  NOT NULL CHECK (state IN ('armed', 'waking', 'done')),
    wakes_used          INTEGER      NOT NULL DEFAULT 0 CHECK (wakes_used >= 0),
    armed_ai_run_id     VARCHAR(191) NULL,
    last_wake_ai_run_id VARCHAR(191) NULL,
    armed_at            VARCHAR(64)  NOT NULL,
    updated_at          VARCHAR(64)  NOT NULL
);
CREATE TRIGGER IF NOT EXISTS trg_chat_card_followups_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM chat_card_followups WHERE group_id = OLD.group_id; END;
COMMIT;
