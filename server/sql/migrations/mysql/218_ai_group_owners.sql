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
ALTER TABLE ai_groups ADD COLUMN owner_user_id VARCHAR(191) NULL;
ALTER TABLE ai_groups ADD COLUMN owner_key VARCHAR(255) NOT NULL DEFAULT 'system';

UPDATE ai_groups g
JOIN (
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
) o ON o.ai_group_id = g.ai_group_id
SET g.owner_user_id = o.owner_user_id, g.owner_key = CONCAT('user:', o.owner_user_id)
WHERE g.owner_user_id IS NULL;

ALTER TABLE ai_groups ADD CONSTRAINT ck_ai_groups_owner_key
    CHECK ((owner_user_id IS NULL AND owner_key = 'system') OR
           (owner_user_id IS NOT NULL AND owner_key = CONCAT('user:', owner_user_id)));

ALTER TABLE ai_groups DROP INDEX uq_ai_groups_name_hash;
ALTER TABLE ai_groups DROP INDEX uq_ai_groups_default_key;
ALTER TABLE ai_groups DROP INDEX uq_ai_groups_role_group_key;
ALTER TABLE ai_groups ADD UNIQUE KEY uq_ai_groups_owner_name_hash (owner_key, name_key_hash);
ALTER TABLE ai_groups ADD UNIQUE KEY uq_ai_groups_owner_default_key (owner_key, default_key);
ALTER TABLE ai_groups ADD UNIQUE KEY uq_ai_groups_owner_role_group_key (owner_key, role_group_key);
