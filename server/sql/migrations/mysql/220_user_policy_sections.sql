-- flowgate.v02test.0057 F57-4 (policy layer ①): one policy per user and section (qa, report, test).
-- The saved question policy (user_question_policies, 189) moves unchanged into the qa section; the old
-- table stays in place as it was and is no longer written.
-- enabled NULL = the section's default (flowgate.workspace.question.repository.user_policy_sections.DEFAULTS).
-- provider_id NULL = the policy AI follows the review AI setting.
CREATE TABLE IF NOT EXISTS user_policy_sections (
    user_id VARCHAR(191) NOT NULL,
    section VARCHAR(32) NOT NULL,
    body MEDIUMTEXT NOT NULL,
    enabled INTEGER,
    provider_id VARCHAR(191),
    updated_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (user_id, section),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

INSERT INTO user_policy_sections (user_id, section, body, enabled, provider_id, updated_at)
SELECT q.user_id, 'qa', q.body, NULL, NULL, q.updated_at FROM user_question_policies q
WHERE NOT EXISTS (SELECT 1 FROM user_policy_sections s WHERE s.user_id = q.user_id AND s.section = 'qa');
