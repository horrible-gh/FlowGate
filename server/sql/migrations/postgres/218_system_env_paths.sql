-- 218_system_env_paths.sql
-- FlowGate environment settings become one system (admin-only) set: env_variables gets an
-- is_secret flag (secret values are hidden in the list API) and the extra PATH directories
-- the server prepends for child processes get their own ordered table.
-- Existing rows (including kind='user') are kept as they are.

ALTER TABLE env_variables ADD COLUMN is_secret INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS system_paths (
  path_id TEXT PRIMARY KEY,
  dir TEXT NOT NULL UNIQUE,
  position INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_system_paths_position ON system_paths(position);

-- system_settings_lock: one row per settings table. Every write that must check and change
-- that table as one unit (cross-kind name check + insert/rename, PATH append/delete/reorder)
-- locks its row as the first statement of the transaction (SQLite: a no-op UPDATE takes the
-- database write lock, PostgreSQL / MySQL: SELECT ... FOR UPDATE). Nothing else writes it.
CREATE TABLE IF NOT EXISTS system_settings_lock (
  lock_id VARCHAR(64) PRIMARY KEY,
  updated_at TEXT NULL
);

INSERT INTO system_settings_lock (lock_id, updated_at) VALUES ('env_variables', NULL);
INSERT INTO system_settings_lock (lock_id, updated_at) VALUES ('commands', NULL);
INSERT INTO system_settings_lock (lock_id, updated_at) VALUES ('system_paths', NULL);
