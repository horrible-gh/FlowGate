-- 220_command_slots.sql
-- flowgate.v02test.0127 (F127-3): the server's shared command ledger (F127-1 R1).
--
-- command_slots: one row per command FlowGate starts (Self-check, AI command, card command) on a
-- server, written by whichever server instance started it, so the per-line concurrency, the
-- command RAM budget and the running / waiting counts hold for the whole server, not per process.
--   slot_id        the command's slot (cs_<hex>)
--   host_node_key  the server (instance_registry.node_key: FLOWGATE_NODE_ID or the host name)
--   cmd_line       selfcheck | ai | card
--   state          waiting (not admitted yet, no process) | running (admitted)
--   counted        1 = counts against the line's concurrency here (the Self-check queue counts its own)
--   ram_mb         the RAM taken from the budget while running (0 = none)
--   ref            what the slot is for (the Self-check run id), NULL otherwise
--   owner_pid      the server process that wrote the row (diagnostics)
--   alive_until    set 60 s ahead and refreshed every 15 s by the owning instance; a row past it
--                  belongs to an instance that stopped and no longer counts
--
-- command_slots_lock: one row, locked as the first statement of every admission transaction
-- (SQLite: a no-op UPDATE takes the database write lock, PostgreSQL / MySQL: SELECT ... FOR UPDATE),
-- so counting the server's running rows and taking a slot are one unit across instances.
BEGIN;

CREATE TABLE IF NOT EXISTS command_slots (
    slot_id        TEXT    PRIMARY KEY,
    host_node_key  TEXT    NOT NULL,
    cmd_line       TEXT    NOT NULL,
    state          TEXT    NOT NULL CHECK (state IN ('waiting', 'running')),
    counted        INTEGER NOT NULL DEFAULT 0,
    ram_mb         INTEGER NOT NULL DEFAULT 0,
    ref            TEXT    NULL,
    owner_pid      INTEGER NULL,
    created_at     TEXT    NOT NULL,
    alive_until    TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_command_slots_host ON command_slots (host_node_key, alive_until);

CREATE TABLE IF NOT EXISTS command_slots_lock (
    lock_id    TEXT PRIMARY KEY,
    updated_at TEXT NULL
);

INSERT INTO command_slots_lock (lock_id, updated_at) VALUES ('command_slots', NULL);

COMMIT;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS command_slots_lock;
-- DROP TABLE IF EXISTS command_slots;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
