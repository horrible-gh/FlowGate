-- A user's own card run time defaults; NULL (or no row) = the system default.
CREATE TABLE IF NOT EXISTS user_card_run_defaults (
    user_id VARCHAR(191) PRIMARY KEY,
    time_limit_sec INTEGER NULL,
    verify_run_sec INTEGER NULL,
    ai_judge_run_sec INTEGER NULL,
    code_case_timeout_sec INTEGER NULL,
    updated_at VARCHAR(64) NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);
