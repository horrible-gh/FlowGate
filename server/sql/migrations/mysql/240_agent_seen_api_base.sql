-- 240_agent_seen_api_base.sql (mysql)
-- flowgate.v02test.0192 (F192-26): the API base an Agent last reached this server on (heartbeat); a remote
-- card start that has no reachable base uses it. The System setting operator_api_base is retired.

ALTER TABLE agents ADD COLUMN seen_api_base TEXT NULL;
DELETE FROM system_settings WHERE setting_key = 'operator_api_base';

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE agents DROP COLUMN seen_api_base;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
