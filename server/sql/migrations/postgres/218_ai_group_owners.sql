-- F90-49: an AI group has an owner. owner_user_id NULL = an administrator's group, a user id = that
-- user's own group. owner_key ('system' / 'user:<owner_user_id>') only carries the per-owner UNIQUE
-- rules: one name, one role group and one default team among the administrator's groups, and the
-- same again inside each user's own groups.
--
-- Existing groups: a group holding a user's own AI (as a member, a runtime slot or a role-profile
-- cell) becomes that user's own group. A group holding the own AI of two or more users stays an
-- administrator's group, untouched. Moving cannot break the new rules: before this migration the
-- name, the role group and the default team were each unique over every group, so they stay unique
-- inside any owner's share of them.
ALTER TABLE ai_groups ADD COLUMN IF NOT EXISTS owner_user_id TEXT;
ALTER TABLE ai_groups ADD COLUMN IF NOT EXISTS owner_key TEXT NOT NULL DEFAULT 'system';

UPDATE ai_groups g
SET owner_user_id = o.owner_user_id, owner_key = 'user:' || o.owner_user_id
FROM (
    SELECT u.ai_group_id, MIN(p.owner_user_id) AS owner_user_id
    FROM (SELECT ai_group_id, provider_id FROM ai_group_members
          UNION SELECT ai_group_id, provider_id FROM ai_group_runtime_bindings
          UNION SELECT ai_group_id, instruction_provider_id FROM ai_group_role_profiles WHERE instruction_kind = 'assigned'
          UNION SELECT ai_group_id, execution_provider_id FROM ai_group_role_profiles WHERE execution_kind = 'assigned'
          UNION SELECT ai_group_id, review_provider_id FROM ai_group_role_profiles WHERE review_kind = 'assigned') u
    JOIN ai_providers p ON p.provider_id = u.provider_id
    WHERE p.owner_scope = 'user' AND p.owner_user_id IS NOT NULL
    GROUP BY u.ai_group_id
    HAVING COUNT(DISTINCT p.owner_user_id) = 1
) o
WHERE g.ai_group_id = o.ai_group_id AND g.owner_user_id IS NULL;

ALTER TABLE ai_groups DROP CONSTRAINT IF EXISTS ck_ai_groups_owner_key;
ALTER TABLE ai_groups ADD CONSTRAINT ck_ai_groups_owner_key
    CHECK ((owner_user_id IS NULL AND owner_key = 'system') OR
           (owner_user_id IS NOT NULL AND owner_key = 'user:' || owner_user_id));

DROP INDEX IF EXISTS uq_ai_groups_name_hash;
DROP INDEX IF EXISTS uq_ai_groups_default_key;
DROP INDEX IF EXISTS uq_ai_groups_role_group_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_groups_owner_name_hash ON ai_groups(owner_key, name_key_hash);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_groups_owner_default_key ON ai_groups(owner_key, default_key);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_groups_owner_role_group_key ON ai_groups(owner_key, role_group_key);
