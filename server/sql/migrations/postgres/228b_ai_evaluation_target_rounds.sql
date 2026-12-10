-- 228b_ai_evaluation_target_rounds.sql (postgres)
-- AI evaluation rounds of a text-answer target.
--   ai_evaluations.target_rounds  {count, ended_by, rounds: [{round, elapsed_sec, commands: [{command, status,
--                                 exit_code, output_tail}]}]} of a text-answer target that worked in rounds
--                                 (the server ran its RUN: commands); NULL = it did not work in rounds.
-- DOWN: drop ai_evaluations.target_rounds
ALTER TABLE ai_evaluations ADD COLUMN IF NOT EXISTS target_rounds TEXT;
