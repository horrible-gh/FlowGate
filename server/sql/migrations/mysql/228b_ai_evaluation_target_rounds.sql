-- 228b_ai_evaluation_target_rounds.sql (mysql)
-- AI evaluation rounds of a text-answer target.
--   ai_evaluations.target_rounds  {count, ended_by, rounds: [{round, elapsed_sec, commands: [{command, status,
--                                 exit_code, output_tail}]}]} of a text-answer target that worked in rounds
--                                 (the server ran its RUN: commands); NULL = it did not work in rounds.
-- MEDIUMTEXT: 20 rounds x 3 commands, each with up to 4,000 characters of output (JSON-escaped, utf8mb4)
-- plus the command itself, go well past TEXT's 65,535 bytes; a few MB at most fits MEDIUMTEXT.
-- DOWN: drop ai_evaluations.target_rounds
ALTER TABLE ai_evaluations ADD COLUMN target_rounds MEDIUMTEXT NULL;
