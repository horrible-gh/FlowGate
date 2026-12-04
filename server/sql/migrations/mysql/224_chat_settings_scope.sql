-- 224_chat_settings_scope.sql
-- Chat settings move out of the per-chat row (user_conversation_settings):
--   user_chat_execution_limits  one row per user: chat timeout, command timeout, card follow-up limit
--                               (NULL = default). Own table so user_chat_settings (is_default) is untouched.
--   user_chat_flow_provider     one row per (user, project, Flow): the AI picked in that Flow (NULL = the
--                               user default AI). Own table so user_chat_source_access is untouched.
-- Existing values are copied: per user (per user and Flow for the AI) the newest non-NULL value by
-- updated_at, each value on its own. The Flow comes from the documents table, never from the chat id.
-- The old per-chat columns stay in place and are no longer read.

CREATE TABLE IF NOT EXISTS user_chat_execution_limits (
    user_id                 VARCHAR(191) NOT NULL PRIMARY KEY,
    timeout_seconds         INTEGER NULL CHECK (timeout_seconds BETWEEN 60 AND 604800),
    command_timeout_seconds INTEGER NULL CHECK (command_timeout_seconds BETWEEN 0 AND 1800),
    card_followup_limit     INTEGER NULL CHECK (card_followup_limit BETWEEN 0 AND 10),
    created_at              VARCHAR(64) NOT NULL,
    updated_at              VARCHAR(64) NOT NULL,
    CONSTRAINT fk_ucel_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS user_chat_flow_provider (
    user_id     VARCHAR(191) NOT NULL,
    project_id  VARCHAR(191) NOT NULL,
    group_id    VARCHAR(191) NOT NULL,
    provider_id VARCHAR(191) NULL,
    created_at  VARCHAR(64) NOT NULL,
    updated_at  VARCHAR(64) NOT NULL,
    PRIMARY KEY (user_id, project_id, group_id),
    CONSTRAINT fk_ucfp_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT fk_ucfp_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE,
    CONSTRAINT fk_ucfp_provider FOREIGN KEY (provider_id) REFERENCES ai_providers(provider_id) ON DELETE SET NULL
);

INSERT INTO user_chat_execution_limits
    (user_id, timeout_seconds, command_timeout_seconds, card_followup_limit, created_at, updated_at)
SELECT k.user_id,
    (SELECT s.timeout_seconds FROM user_conversation_settings s
      WHERE s.user_id = k.user_id AND s.timeout_seconds IS NOT NULL
      ORDER BY s.updated_at DESC, s.doc_id DESC LIMIT 1),
    (SELECT s.command_timeout_seconds FROM user_conversation_settings s
      WHERE s.user_id = k.user_id AND s.command_timeout_seconds IS NOT NULL
      ORDER BY s.updated_at DESC, s.doc_id DESC LIMIT 1),
    (SELECT s.card_followup_limit FROM user_conversation_settings s
      WHERE s.user_id = k.user_id AND s.card_followup_limit IS NOT NULL
      ORDER BY s.updated_at DESC, s.doc_id DESC LIMIT 1),
    k.updated_at, k.updated_at
FROM (SELECT user_id, MAX(updated_at) AS updated_at FROM user_conversation_settings
      WHERE timeout_seconds IS NOT NULL OR command_timeout_seconds IS NOT NULL OR card_followup_limit IS NOT NULL
      GROUP BY user_id) k;

INSERT INTO user_chat_flow_provider (user_id, project_id, group_id, provider_id, created_at, updated_at)
SELECT k.user_id, k.project_id, k.group_id,
    (SELECT s.provider_id FROM user_conversation_settings s JOIN documents d ON d.doc_id = s.doc_id
      WHERE s.user_id = k.user_id AND d.project_id = k.project_id AND d.group_id = k.group_id
        AND s.provider_id IS NOT NULL
      ORDER BY s.updated_at DESC, s.doc_id DESC LIMIT 1),
    k.updated_at, k.updated_at
FROM (SELECT s.user_id, d.project_id, d.group_id, MAX(s.updated_at) AS updated_at
      FROM user_conversation_settings s JOIN documents d ON d.doc_id = s.doc_id
      WHERE s.provider_id IS NOT NULL AND d.group_id IS NOT NULL
      GROUP BY s.user_id, d.project_id, d.group_id) k;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS user_chat_flow_provider;
-- DROP TABLE IF EXISTS user_chat_execution_limits;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
