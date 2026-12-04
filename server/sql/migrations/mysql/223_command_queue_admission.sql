-- 223_command_queue_admission.sql
-- flowgate.v02test.0127 (F127-6): every command goes through the queue (F127-1 R5).
-- The controller counts what runs from the queue rows themselves, so the command_slots ledger
-- (migration 220) and its lock row go away.
--   command_runs.ram_mb                 RAM taken from the command budget while running (0 = none)
--   tr_self_check_runs.command_ram_mb   the same for a Self-check run; NULL = not admitted yet
--   command_queue_lock                  one row, locked first in every admission transaction

DROP TABLE IF EXISTS command_slots_lock;
DROP TABLE IF EXISTS command_slots;

ALTER TABLE command_runs ADD COLUMN ram_mb INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tr_self_check_runs ADD COLUMN command_ram_mb INTEGER NULL;

CREATE TABLE IF NOT EXISTS command_queue_lock (
    lock_id    VARCHAR(64) NOT NULL,
    updated_at VARCHAR(40) NULL,
    PRIMARY KEY (lock_id)
) ROW_FORMAT=DYNAMIC;

INSERT INTO command_queue_lock (lock_id, updated_at) VALUES ('command_queue', NULL);

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS command_queue_lock;
-- ALTER TABLE tr_self_check_runs DROP COLUMN command_ram_mb;
-- ALTER TABLE command_runs DROP COLUMN ram_mb;
-- (command_slots: re-run 220_command_slots.sql)
-- ── END DOWN ─────────────────────────────────────────────────────────────────
