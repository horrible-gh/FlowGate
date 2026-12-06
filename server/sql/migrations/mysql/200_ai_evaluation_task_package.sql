-- 200_ai_evaluation_task_package.sql (mysql)
-- flowgate.v02test.0155 (F155-2): reusable evaluation task package.
--   ai_evaluation_sets.sample_files / criteria   fixed starting files ([{path, content}]) and
--                                                per-criterion standard ({key: text}); NULL = not fixed.
--   ai_evaluation_sets.revision                  bumped when the task content changes.
--   ai_evaluations.evaluation_set_revision       set revision the evaluation ran.
--   ai_evaluations.task_package                  instruction/constraints/files/criteria actually used.
-- MEDIUMTEXT: up to 20 files x 64000 characters do not fit TEXT in utf8mb4 (same reason as 132).
ALTER TABLE ai_evaluation_sets ADD COLUMN sample_files MEDIUMTEXT NULL;
ALTER TABLE ai_evaluation_sets ADD COLUMN criteria MEDIUMTEXT NULL;
ALTER TABLE ai_evaluation_sets ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE ai_evaluations ADD COLUMN evaluation_set_revision INTEGER NULL;
ALTER TABLE ai_evaluations ADD COLUMN task_package MEDIUMTEXT NULL;
UPDATE ai_evaluations SET evaluation_set_revision = 1 WHERE evaluation_set_id IS NOT NULL;
CREATE INDEX idx_ai_evaluations_set ON ai_evaluations(evaluation_set_id, created_at);
