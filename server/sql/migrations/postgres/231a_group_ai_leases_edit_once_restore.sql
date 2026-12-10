-- 231a_group_ai_leases_edit_once_restore.sql (postgres)
-- flowgate.v02test.0175 (F175-7): a cancelled edit-once chat call gives its one time back even when the server
-- restarts before the call is cleaned up. The commit marker (user, microsecond commit stamp) and the user's cancel
-- are kept on the run's lease row, so the startup reclaim can call user_chat_source_access.restore_once before it
-- deletes the row. The row is deleted on every normal release, so the marker never outlives its lease.
-- DOWN: ALTER TABLE group_ai_leases DROP COLUMN edit_once_user_id; (and the two columns below)
ALTER TABLE group_ai_leases ADD COLUMN IF NOT EXISTS edit_once_user_id TEXT;
ALTER TABLE group_ai_leases ADD COLUMN IF NOT EXISTS edit_once_committed_at TEXT;
ALTER TABLE group_ai_leases ADD COLUMN IF NOT EXISTS cancel_requested_at TEXT;
