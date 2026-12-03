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
--
-- SQLite cannot drop the column UNIQUE on name_key_hash (migration 135), so ai_groups is rebuilt
-- the 135 way (new table, copy, drop, rename). The pragma below does nothing when the runner
-- already holds a transaction, so the child rows are copied first and put back after the rebuild
-- (a no-op when the DROP did not cascade), as migration 217 does for teams.
PRAGMA foreign_keys = OFF;
BEGIN;

CREATE TABLE ai_groups_218_owner AS
SELECT u.ai_group_id, MIN(p.owner_user_id) AS owner_user_id
FROM (SELECT ai_group_id, provider_id FROM ai_group_members
      UNION SELECT ai_group_id, provider_id FROM ai_group_runtime_bindings
      UNION SELECT ai_group_id, instruction_provider_id FROM ai_group_role_profiles WHERE instruction_kind = 'assigned'
      UNION SELECT ai_group_id, execution_provider_id FROM ai_group_role_profiles WHERE execution_kind = 'assigned'
      UNION SELECT ai_group_id, review_provider_id FROM ai_group_role_profiles WHERE review_kind = 'assigned') u
JOIN ai_providers p ON p.provider_id = u.provider_id
WHERE p.owner_scope = 'user' AND p.owner_user_id IS NOT NULL
GROUP BY u.ai_group_id
HAVING COUNT(DISTINCT p.owner_user_id) = 1;

CREATE TABLE ai_groups_218_members AS SELECT * FROM ai_group_members;
CREATE TABLE ai_groups_218_roles AS SELECT * FROM ai_group_roles;
CREATE TABLE ai_groups_218_member_roles AS SELECT * FROM ai_group_member_roles;
CREATE TABLE ai_groups_218_bindings AS SELECT * FROM ai_group_runtime_bindings;
CREATE TABLE ai_groups_218_profiles AS SELECT * FROM ai_group_role_profiles;

CREATE TABLE ai_groups__new (
    ai_group_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    name_key_hash TEXT NOT NULL CHECK (length(name_key_hash) = 64),
    description TEXT,
    work_executor_provider_id TEXT,
    reviewer_provider_id TEXT,
    reworker_provider_id TEXT,
    supervisor_member_id TEXT,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    default_key TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    group_type VARCHAR(16) NOT NULL DEFAULT 'general'
        CHECK (group_type IN ('general', 'role')),
    role_group_key VARCHAR(16)
        CHECK ((group_type = 'general' AND role_group_key IS NULL) OR
               (group_type = 'role' AND role_group_key IS NOT NULL AND role_group_key = 'role')),
    owner_user_id TEXT,
    owner_key TEXT NOT NULL DEFAULT 'system'
        CHECK ((owner_user_id IS NULL AND owner_key = 'system') OR
               (owner_user_id IS NOT NULL AND owner_key = 'user:' || owner_user_id))
);

INSERT INTO ai_groups__new
    (ai_group_id, name, name_key, name_key_hash, description,
     work_executor_provider_id, reviewer_provider_id, reworker_provider_id,
     supervisor_member_id, enabled, default_key, created_at, updated_at,
     group_type, role_group_key, owner_user_id, owner_key)
SELECT g.ai_group_id, g.name, g.name_key, g.name_key_hash, g.description,
       g.work_executor_provider_id, g.reviewer_provider_id, g.reworker_provider_id,
       g.supervisor_member_id, g.enabled, g.default_key, g.created_at, g.updated_at,
       g.group_type, g.role_group_key, o.owner_user_id,
       CASE WHEN o.owner_user_id IS NULL THEN 'system' ELSE 'user:' || o.owner_user_id END
FROM ai_groups g LEFT JOIN ai_groups_218_owner o ON o.ai_group_id = g.ai_group_id;

DROP TABLE ai_groups;
ALTER TABLE ai_groups__new RENAME TO ai_groups;
CREATE INDEX IF NOT EXISTS idx_ai_groups_updated ON ai_groups(updated_at, ai_group_id);
CREATE UNIQUE INDEX uq_ai_groups_owner_name_hash ON ai_groups(owner_key, name_key_hash);
CREATE UNIQUE INDEX uq_ai_groups_owner_default_key ON ai_groups(owner_key, default_key);
CREATE UNIQUE INDEX uq_ai_groups_owner_role_group_key ON ai_groups(owner_key, role_group_key);

INSERT OR IGNORE INTO ai_group_members SELECT * FROM ai_groups_218_members;
INSERT OR IGNORE INTO ai_group_roles SELECT * FROM ai_groups_218_roles;
INSERT OR IGNORE INTO ai_group_member_roles SELECT * FROM ai_groups_218_member_roles;
INSERT OR IGNORE INTO ai_group_runtime_bindings SELECT * FROM ai_groups_218_bindings;
INSERT OR IGNORE INTO ai_group_role_profiles SELECT * FROM ai_groups_218_profiles;
DROP TABLE ai_groups_218_members;
DROP TABLE ai_groups_218_roles;
DROP TABLE ai_groups_218_member_roles;
DROP TABLE ai_groups_218_bindings;
DROP TABLE ai_groups_218_profiles;
DROP TABLE ai_groups_218_owner;

COMMIT;
PRAGMA foreign_keys = ON;
