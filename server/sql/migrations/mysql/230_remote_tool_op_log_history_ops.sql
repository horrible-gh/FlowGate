SET FOREIGN_KEY_CHECKS=0;
-- 230 — allow the history and base-repair operations in the remote source audit log.
-- remote_tool.handle() writes one op_log row for every operation it serves (diff/log/show/merge_preview and
-- resolve_base_dirty included), but the op CHECK still listed only the operations up to move (159), so those
-- inserts failed and were swallowed by the best-effort logger: these operations left no audit row.

ALTER TABLE remote_tool_op_log RENAME TO remote_tool_op_log_before_history_ops;

CREATE TABLE remote_tool_op_log (
  log_id          INTEGER PRIMARY KEY AUTO_INCREMENT,
  grant_id        VARCHAR(191) NOT NULL
                    REFERENCES remote_tool_grant(grant_id) ON DELETE RESTRICT,
  op              TEXT NOT NULL
                    CHECK (op IN ('read', 'write', 'grep', 'glob', 'remove', 'patch', 'stat', 'move',
                                  'diff', 'log', 'show', 'merge_preview', 'resolve_base_dirty')),
  target_path     TEXT,
  target_pattern  TEXT,
  result          VARCHAR(191) NOT NULL
                    CHECK (result IN ('success', 'denied', 'not_found',
                                      'conflict', 'too_large', 'error', 'unavailable')),
  error_code      TEXT
                    CHECK (error_code IS NULL OR error_code IN
                      ('forbidden', 'not_found', 'conflict',
                       'too_large', 'invalid_request', 'unavailable')),
  bytes_processed INTEGER CHECK (bytes_processed IS NULL OR bytes_processed >= 0),
  occurred_at     VARCHAR(191) NOT NULL,
  created_at      TEXT NOT NULL
);

INSERT INTO remote_tool_op_log
    (log_id, grant_id, op, target_path, target_pattern, result, error_code,
     bytes_processed, occurred_at, created_at)
SELECT
    log_id, grant_id, op, target_path, target_pattern, result, error_code,
    bytes_processed, occurred_at, created_at
FROM remote_tool_op_log_before_history_ops;

DROP TABLE remote_tool_op_log_before_history_ops;

CREATE INDEX idx_oplog_grant_time ON remote_tool_op_log (grant_id, occurred_at);
CREATE INDEX idx_oplog_time       ON remote_tool_op_log (occurred_at);
CREATE INDEX idx_oplog_result     ON remote_tool_op_log (result);
SET FOREIGN_KEY_CHECKS=1;
