-- 230 — allow the history and base-repair operations in the remote source audit log.
-- remote_tool.handle() writes one op_log row for every operation it serves (diff/log/show/merge_preview and
-- resolve_base_dirty included), but the op CHECK still listed only the operations up to move (159), so those
-- inserts failed and were swallowed by the best-effort logger: these operations left no audit row.
-- Preserve the audit table, rows, indexes and sequence while widening op (cf. 159).
DO $$
DECLARE constraint_name text;
BEGIN
  FOR constraint_name IN
    SELECT c.conname FROM pg_constraint c
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
    WHERE c.conrelid = 'remote_tool_op_log'::regclass AND c.contype = 'c'
      AND a.attname = 'op'
  LOOP
    EXECUTE format('ALTER TABLE remote_tool_op_log DROP CONSTRAINT %I', constraint_name);
  END LOOP;
END $$;
ALTER TABLE remote_tool_op_log ADD CONSTRAINT remote_tool_op_log_op_check_history_ops
  CHECK (op IN ('read', 'write', 'grep', 'glob', 'remove', 'patch', 'stat', 'move',
                'diff', 'log', 'show', 'merge_preview', 'resolve_base_dirty'));
