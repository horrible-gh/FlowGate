-- 200_ai_evaluation_task_package.sql (postgres)
-- flowgate.v02test.0155 (F155-2): reusable evaluation task package.
--   ai_evaluation_sets.sample_files / criteria   fixed starting files ([{path, content}]) and
--                                                per-criterion standard ({key: text}); NULL = not fixed.
--   ai_evaluation_sets.revision                  bumped when the task content changes.
--   ai_evaluations.evaluation_set_revision       set revision the evaluation ran.
--   ai_evaluations.task_package                  instruction/constraints/files/criteria actually used.
ALTER TABLE ai_evaluation_sets ADD COLUMN IF NOT EXISTS sample_files TEXT;
ALTER TABLE ai_evaluation_sets ADD COLUMN IF NOT EXISTS criteria TEXT;
ALTER TABLE ai_evaluation_sets ADD COLUMN IF NOT EXISTS revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE ai_evaluations ADD COLUMN IF NOT EXISTS evaluation_set_revision INTEGER;
ALTER TABLE ai_evaluations ADD COLUMN IF NOT EXISTS task_package TEXT;
UPDATE ai_evaluations SET evaluation_set_revision = 1 WHERE evaluation_set_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_ai_evaluations_set ON ai_evaluations(evaluation_set_id, created_at);
