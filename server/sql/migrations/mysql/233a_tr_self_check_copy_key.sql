-- 233a_tr_self_check_copy_key.sql
-- flowgate.v02test.0186 (F186-4): one Self-check run at a time per worktree.
--   tr_self_check_runs.copy_key  the test copy (worktree) a queue run uses, as the claim decided it
--                                (``{work}/test/flow`` or ``{work}/test/line/NN``, links resolved,
--                                case folded as the OS does). Written by the claim that starts the run
--                                (``claim_next_queued``) and read by every worker's next claim, so a
--                                run keeps its copy until it ends even when its request can no longer
--                                be read on disk. NULL = no known copy (not a queue run, or a run
--                                claimed before this migration).
-- Additive only; existing rows keep NULL.

ALTER TABLE tr_self_check_runs ADD COLUMN copy_key TEXT NULL;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- ALTER TABLE tr_self_check_runs DROP COLUMN copy_key;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
