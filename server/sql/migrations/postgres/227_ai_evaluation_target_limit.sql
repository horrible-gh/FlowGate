-- 227_ai_evaluation_target_limit.sql (postgres)
-- AI evaluation target stage limit and time-out timing.
--   ai_evaluations.target_limit_sec  target stage limit chosen at start (1800 / 3600 / 7200);
--                                    NULL = an evaluation started before this column (1800).
--   ai_evaluations.target_timing     {limit_sec, elapsed_sec, agent_received_at, agent_started_at}
--                                    when the target stage timed out; NULL otherwise.
-- DOWN: drop ai_evaluations.target_limit_sec and ai_evaluations.target_timing
ALTER TABLE ai_evaluations ADD COLUMN IF NOT EXISTS target_limit_sec INTEGER;
ALTER TABLE ai_evaluations ADD COLUMN IF NOT EXISTS target_timing TEXT;
