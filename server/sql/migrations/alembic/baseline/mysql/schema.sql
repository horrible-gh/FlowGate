CREATE TABLE `agent_jobs` (
    `job_id` VARCHAR(96) NOT NULL,
    `attempt_id` VARCHAR(96) NOT NULL,
    `execution_type` LONGTEXT NOT NULL,
    `command_line` LONGTEXT NOT NULL,
    `stdin_text` LONGTEXT NOT NULL,
    `cwd` LONGTEXT NOT NULL,
    `timeout_seconds` INT NOT NULL,
    `status` VARCHAR(16) NOT NULL,
    `target_agent_id` VARCHAR(96),
    `payload_digest` CHAR(64) NOT NULL,
    `lease_owner_agent_id` LONGTEXT,
    `lease_token` LONGTEXT,
    `lease_expires_at` VARCHAR(40),
    `cancel_requested` BOOLEAN DEFAULT FALSE NOT NULL,
    `child_exit_code` INT,
    `stdout` LONGTEXT,
    `stderr` LONGTEXT,
    `stdout_truncated` BOOLEAN DEFAULT FALSE NOT NULL,
    `stderr_truncated` BOOLEAN DEFAULT FALSE NOT NULL,
    `diagnostics` LONGTEXT,
    `end_reason` LONGTEXT,
    `duration_seconds` DOUBLE,
    `reported_at` LONGTEXT,
    `result_digest` CHAR(64),
    `created_at` VARCHAR(40) NOT NULL,
    `claimed_at` LONGTEXT,
    `started_at` LONGTEXT,
    `finished_at` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    `requested_by_user_id` VARCHAR(191),
    `project_id` LONGTEXT,
    `ai_run_id` VARCHAR(96),
    `graph_exec_id` VARCHAR(191),
    `ai_group_id` LONGTEXT,
    `ai_token_id` LONGTEXT,
    `cancel_requested_at` LONGTEXT,
    `terminal_cause` LONGTEXT,
    `retrieval_state` LONGTEXT,
    `retrieval_owner` LONGTEXT,
    `retrieval_deadline_at` LONGTEXT,
    `fenced_at` LONGTEXT,
    `scrubbed_at` LONGTEXT,
    `claim_wait_cause` LONGTEXT,
    `capacity_wait_at` LONGTEXT,
    `timeout_unlimited` BOOLEAN DEFAULT FALSE NOT NULL,
    `auth_header` LONGTEXT,
    `_g_uq_agent_jobs_active` VARCHAR(96) GENERATED ALWAYS AS (IF(`status` IN ('NEW', 'CLAIMED', 'STARTED'), `job_id`, NULL)) STORED INVISIBLE,
    PRIMARY KEY (`job_id`, `attempt_id`),
    KEY `idx_agent_jobs_ai_graph_exec` (`graph_exec_id`),
    KEY `idx_agent_jobs_ai_run` (`ai_run_id`),
    KEY `idx_agent_jobs_claim` (`status`, `target_agent_id`, `created_at`),
    KEY `idx_agent_jobs_lease` (`status`, `lease_expires_at`),
    KEY `idx_agent_jobs_requester` (`status`, `requested_by_user_id`, `created_at`),
    UNIQUE KEY `uq_agent_jobs_active` (`_g_uq_agent_jobs_active`),
    CONSTRAINT `agent_jobs_check` CHECK (`lease_owner_agent_id` IS NULL AND `lease_token` IS NULL AND `lease_expires_at` IS NULL OR `lease_owner_agent_id` IS NOT NULL AND `lease_token` IS NOT NULL),
    CONSTRAINT `agent_jobs_execution_type_check` CHECK (`execution_type` = 'remote_cli'),
    CONSTRAINT `agent_jobs_retrieval_state_check` CHECK (`retrieval_state` IS NULL OR `retrieval_state` IN ('pending', 'collected', 'handed_over')),
    CONSTRAINT `agent_jobs_status_check` CHECK (`status` IN ('NEW', 'CLAIMED', 'STARTED', 'DONE', 'FAILED', 'CANCELLED', 'TIMED_OUT', 'REJECTED')),
    CONSTRAINT `agent_jobs_timeout_seconds_check` CHECK (`timeout_seconds` > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_groups` (
    `ai_group_id` VARCHAR(191) NOT NULL,
    `name` LONGTEXT NOT NULL,
    `name_key` LONGTEXT NOT NULL,
    `name_key_hash` CHAR(64) NOT NULL,
    `description` LONGTEXT,
    `work_executor_provider_id` LONGTEXT,
    `reviewer_provider_id` LONGTEXT,
    `reworker_provider_id` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` VARCHAR(64) NOT NULL,
    `supervisor_member_id` LONGTEXT,
    `enabled` INT DEFAULT 1 NOT NULL,
    `default_key` VARCHAR(191),
    `group_type` VARCHAR(16) DEFAULT 'general' NOT NULL,
    `role_group_key` VARCHAR(16),
    `owner_user_id` LONGTEXT,
    `owner_key` VARCHAR(255) DEFAULT 'system' NOT NULL,
    PRIMARY KEY (`ai_group_id`),
    KEY `idx_ai_groups_updated` (`updated_at`, `ai_group_id`),
    UNIQUE KEY `uq_ai_groups_owner_default_key` (`owner_key`, `default_key`),
    UNIQUE KEY `uq_ai_groups_owner_name_hash` (`owner_key`, `name_key_hash`),
    UNIQUE KEY `uq_ai_groups_owner_role_group_key` (`owner_key`, `role_group_key`),
    CONSTRAINT `ai_groups_enabled_check` CHECK (`enabled` IN (0, 1)),
    CONSTRAINT `ai_groups_group_type_check` CHECK (`group_type` IN ('general', 'role')),
    CONSTRAINT `ai_groups_name_key_hash_check` CHECK (CHAR_LENGTH(`name_key_hash`) = 64),
    CONSTRAINT `ck_ai_groups_owner_key` CHECK (`owner_user_id` IS NULL AND `owner_key` = 'system' OR `owner_user_id` IS NOT NULL AND `owner_key` = CONCAT('user:', `owner_user_id`)),
    CONSTRAINT `ck_ai_groups_role_type_key` CHECK (`group_type` = 'general' AND `role_group_key` IS NULL OR `group_type` = 'role' AND `role_group_key` IS NOT NULL AND `role_group_key` = 'role')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_remote_recovery_holds` (
    `run_id` VARCHAR(96) NOT NULL,
    `group_id` LONGTEXT,
    `project_id` LONGTEXT,
    `graph_exec_id` LONGTEXT,
    `token_id` LONGTEXT,
    `held_at` LONGTEXT NOT NULL,
    `token_revoked_at` LONGTEXT,
    `resumed_at` LONGTEXT,
    `last_error` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`run_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_role_invocation_outputs` (
    `inv_id` VARCHAR(191) NOT NULL,
    `ai_run_id` VARCHAR(191),
    `launch_no` INT,
    `body` LONGTEXT,
    `stderr_tail` LONGTEXT,
    `stdout_tail` LONGTEXT,
    `register_errors_json` LONGTEXT,
    `detail` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`inv_id`),
    KEY `idx_ai_role_invocation_outputs_run` (`ai_run_id`, `launch_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_role_invocations` (
    `record_seq` BIGINT NOT NULL AUTO_INCREMENT,
    `inv_id` VARCHAR(255) NOT NULL,
    `create_seq` BIGINT NOT NULL,
    `ai_run_id` VARCHAR(191),
    `launch_no` INT,
    `hop_no` INT,
    `graph_exec_id` VARCHAR(64),
    `origin_kind` LONGTEXT NOT NULL,
    `inv_role` LONGTEXT,
    `purpose` LONGTEXT,
    `target_group_id` VARCHAR(191),
    `target_graph_run_id` LONGTEXT,
    `target_node_key` VARCHAR(200),
    `target_attempt_id` LONGTEXT,
    `target_stage` LONGTEXT,
    `target_seq` INT,
    `target_doc_id` LONGTEXT,
    `target_doc_revision_no` INT,
    `target_unresolved_reason` LONGTEXT,
    `qa_item_id` LONGTEXT,
    `qa_question_id` LONGTEXT,
    `qa_asker_ai_run_id` LONGTEXT,
    `qa_asker_inv_id` LONGTEXT,
    `qa_card_class` LONGTEXT,
    `round_no` INT,
    `requested_ai_id` LONGTEXT,
    `role_source` LONGTEXT,
    `legacy_selected_provider_source` LONGTEXT,
    `actual_ai_id` LONGTEXT,
    `actual_ai_name` LONGTEXT,
    `provider_exec_type` LONGTEXT,
    `provider_kind` LONGTEXT,
    `provider_shell_kind` LONGTEXT,
    `provider_fingerprint` VARCHAR(64),
    `requested_model_state` LONGTEXT NOT NULL,
    `requested_model_value` LONGTEXT,
    `requested_model_reason` LONGTEXT,
    `confirmed_model_state` LONGTEXT,
    `confirmed_model_values_json` LONGTEXT,
    `confirmed_model_truncated` INT DEFAULT 0 NOT NULL,
    `confirmed_coverage` LONGTEXT,
    `calls_total` INT,
    `calls_reported` INT,
    `calls_absent` INT,
    `calls_unreadable` INT,
    `calls_failed` INT,
    `bad_lines` INT,
    `unverifiable_reason` LONGTEXT,
    `model_capability` LONGTEXT,
    `result` LONGTEXT NOT NULL,
    `result_detail` LONGTEXT,
    `exit_code` INT,
    `timeout_kind` LONGTEXT,
    `model_call_failure_kind` LONGTEXT,
    `model_call_no` INT,
    `model_turn_no` INT,
    `model_http_status` INT,
    `run_end_reason` LONGTEXT,
    `run_stop_code` LONGTEXT,
    `link_kind` LONGTEXT NOT NULL,
    `prev_inv_id` LONGTEXT,
    `unit_kind` LONGTEXT NOT NULL,
    `unit_key_hash` VARCHAR(64) NOT NULL,
    `chain_root_id` LONGTEXT,
    `started_at` LONGTEXT,
    `ended_at` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`record_seq`),
    KEY `idx_ari_exec` (`graph_exec_id`, `create_seq`),
    KEY `idx_ari_target_node` (`target_group_id`, `target_node_key`, `create_seq`),
    KEY `idx_ari_unit` (`unit_key_hash`, `create_seq`, `inv_id`),
    UNIQUE KEY `ux_ari_inv` (`inv_id`),
    UNIQUE KEY `ux_ari_run_launch` (`ai_run_id`, `launch_no`),
    CONSTRAINT `ai_role_invocations_bad_lines_check` CHECK (`bad_lines` IS NULL OR `bad_lines` >= 0),
    CONSTRAINT `ai_role_invocations_calls_absent_check` CHECK (`calls_absent` IS NULL OR `calls_absent` >= 0),
    CONSTRAINT `ai_role_invocations_calls_failed_check` CHECK (`calls_failed` IS NULL OR `calls_failed` >= 0),
    CONSTRAINT `ai_role_invocations_calls_reported_check` CHECK (`calls_reported` IS NULL OR `calls_reported` >= 0),
    CONSTRAINT `ai_role_invocations_calls_total_check` CHECK (`calls_total` IS NULL OR `calls_total` >= 0),
    CONSTRAINT `ai_role_invocations_calls_unreadable_check` CHECK (`calls_unreadable` IS NULL OR `calls_unreadable` >= 0),
    CONSTRAINT `ai_role_invocations_check` CHECK (`ai_run_id` IS NULL AND `launch_no` IS NULL AND `result` = 'admission_refused' OR `ai_run_id` IS NOT NULL AND `launch_no` IS NOT NULL AND `result` <> 'admission_refused'),
    CONSTRAINT `ai_role_invocations_check1` CHECK (`origin_kind` = 'non_card' AND `inv_role` IS NULL AND `purpose` IS NULL AND `target_group_id` IS NULL OR `origin_kind` <> 'non_card' AND `inv_role` IS NOT NULL AND `purpose` IS NOT NULL AND `target_group_id` IS NOT NULL),
    CONSTRAINT `ai_role_invocations_check2` CHECK (`origin_kind` <> 'card_assigned' OR `target_attempt_id` IS NOT NULL AND `target_stage` IS NOT NULL AND `target_seq` IS NOT NULL),
    CONSTRAINT `ai_role_invocations_check3` CHECK (`origin_kind` = 'card_qa' AND `inv_role` IS NOT NULL AND `inv_role` = 'qa_response' AND `qa_item_id` IS NOT NULL AND `qa_card_class` IS NOT NULL OR `origin_kind` <> 'card_qa' AND (`inv_role` IS NULL OR `inv_role` <> 'qa_response') AND `qa_item_id` IS NULL AND `qa_question_id` IS NULL AND `qa_asker_ai_run_id` IS NULL AND `qa_asker_inv_id` IS NULL AND `qa_card_class` IS NULL),
    CONSTRAINT `ai_role_invocations_check4` CHECK (`result` <> 'admission_refused' OR `actual_ai_id` IS NULL AND `requested_model_state` = 'not_parsed' AND `confirmed_model_state` IS NOT NULL AND `confirmed_model_state` = 'unverifiable'),
    CONSTRAINT `ai_role_invocations_check5` CHECK (`requested_model_state` = 'value' AND `requested_model_value` IS NOT NULL AND `requested_model_reason` IS NULL OR `requested_model_state` <> 'value' AND `requested_model_value` IS NULL AND `requested_model_reason` IS NOT NULL),
    CONSTRAINT `ai_role_invocations_check6` CHECK (`result` = 'running' AND `confirmed_model_state` IS NULL AND `confirmed_model_values_json` IS NULL AND `confirmed_model_truncated` = 0 AND `confirmed_coverage` IS NULL AND `unverifiable_reason` IS NULL AND `calls_total` IS NULL AND `calls_reported` IS NULL AND `calls_absent` IS NULL AND `calls_unreadable` IS NULL AND `calls_failed` IS NULL AND `bad_lines` IS NULL OR `result` <> 'running' AND `confirmed_model_state` IS NOT NULL AND `confirmed_model_state` = 'confirmed' AND `confirmed_model_values_json` IS NOT NULL AND `confirmed_coverage` IS NOT NULL AND `unverifiable_reason` IS NULL AND (`confirmed_model_truncated` = 0 OR `confirmed_coverage` = 'partial') OR `result` <> 'running' AND `confirmed_model_state` IS NOT NULL AND `confirmed_model_state` = 'unverifiable' AND `confirmed_model_values_json` IS NULL AND `confirmed_model_truncated` = 0 AND `confirmed_coverage` IS NULL AND `unverifiable_reason` IS NOT NULL AND TRIM(`unverifiable_reason`) <> ''),
    CONSTRAINT `ai_role_invocations_check7` CHECK (`result` = 'running' AND `ended_at` IS NULL OR `result` <> 'running' AND `ended_at` IS NOT NULL),
    CONSTRAINT `ai_role_invocations_check8` CHECK (`model_call_failure_kind` IS NULL AND `model_call_no` IS NULL AND `model_turn_no` IS NULL AND `model_http_status` IS NULL OR `model_call_failure_kind` IS NOT NULL AND `model_call_no` IS NOT NULL AND `model_turn_no` IS NOT NULL),
    CONSTRAINT `ai_role_invocations_confirmed_coverage_check` CHECK (`confirmed_coverage` IS NULL OR `confirmed_coverage` IN ('full', 'partial')),
    CONSTRAINT `ai_role_invocations_confirmed_model_state_check` CHECK (`confirmed_model_state` IS NULL OR `confirmed_model_state` IN ('confirmed', 'unverifiable')),
    CONSTRAINT `ai_role_invocations_confirmed_model_truncated_check` CHECK (`confirmed_model_truncated` IN (0, 1)),
    CONSTRAINT `ai_role_invocations_create_seq_check` CHECK (`create_seq` >= 1),
    CONSTRAINT `ai_role_invocations_hop_no_check` CHECK (`hop_no` IS NULL OR `hop_no` >= 1),
    CONSTRAINT `ai_role_invocations_inv_role_check` CHECK (`inv_role` IS NULL OR `inv_role` IN ('instruction', 'execution', 'review', 'instruction_review', 'rework', 'qa_response')),
    CONSTRAINT `ai_role_invocations_launch_no_check` CHECK (`launch_no` IS NULL OR `launch_no` >= 1),
    CONSTRAINT `ai_role_invocations_origin_kind_check` CHECK (`origin_kind` IN ('card_assigned', 'card_legacy_attempt', 'card_qa', 'non_card')),
    CONSTRAINT `ai_role_invocations_provider_exec_type_check` CHECK (`provider_exec_type` IS NULL OR `provider_exec_type` IN ('cli', 'api')),
    CONSTRAINT `ai_role_invocations_provider_fingerprint_check` CHECK (`provider_fingerprint` IS NULL OR `provider_fingerprint` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `ai_role_invocations_qa_card_class_check` CHECK (`qa_card_class` IS NULL OR `qa_card_class` IN ('qa_legacy', 'qa_new')),
    CONSTRAINT `ai_role_invocations_requested_model_state_check` CHECK (`requested_model_state` IN ('value', 'none', 'unreadable', 'not_parsed')),
    CONSTRAINT `ai_role_invocations_result_check` CHECK (`result` IN ('running', 'succeeded', 'admission_refused', 'start_failed', 'call_failed', 'user_stopped')),
    CONSTRAINT `ai_role_invocations_round_no_check` CHECK (`round_no` IS NULL OR `round_no` >= 1),
    CONSTRAINT `ai_role_invocations_unit_key_hash_check` CHECK (`unit_key_hash` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `ai_role_invocations_unit_kind_check` CHECK (`unit_kind` IN ('assignment', 'legacy', 'qa', 'run'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_role_setup_requests` (
    `user_id` VARCHAR(191) NOT NULL,
    `request_id` VARCHAR(64) NOT NULL,
    `flow_id` LONGTEXT NOT NULL,
    `result_json` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`, `request_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_run_id_contract` (
    `singleton` INT NOT NULL,
    `version` INT NOT NULL,
    PRIMARY KEY (`singleton`),
    CONSTRAINT `ai_run_id_contract_singleton_check` CHECK (`singleton` = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_run_id_counters` (
    `utc_date` VARCHAR(8) NOT NULL,
    `serial` INT NOT NULL,
    PRIMARY KEY (`utc_date`),
    CONSTRAINT `ai_run_id_counters_serial_check` CHECK (`serial` >= 0 AND `serial` <= 999999)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_run_owners` (
    `run_id` VARCHAR(32) NOT NULL,
    `execution_nonce` VARCHAR(36) NOT NULL,
    `project_id` VARCHAR(255) NOT NULL,
    `group_id` VARCHAR(255) NOT NULL,
    `started_at` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`run_id`),
    CONSTRAINT `ai_run_owners_execution_nonce_key` UNIQUE (`execution_nonce`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_run_source_changes` (
    `run_id` VARCHAR(191) NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `project_id` LONGTEXT NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `start_tree` LONGTEXT NOT NULL,
    `end_tree` LONGTEXT NOT NULL,
    `run_started_at` LONGTEXT,
    `run_finished_at` LONGTEXT,
    `files_changed` INT NOT NULL,
    `insertions` INT,
    `deletions` INT,
    `files_json` LONGTEXT NOT NULL,
    `created_at` VARCHAR(64) NOT NULL,
    `run_start_seq` INT,
    `anchor_seq` INT,
    `anchor_position` VARCHAR(8),
    `anchor_state` VARCHAR(16),
    PRIMARY KEY (`run_id`),
    KEY `idx_run_changes_anchor` (`doc_id`, `anchor_seq`),
    KEY `idx_run_changes_doc` (`doc_id`, `created_at`),
    CONSTRAINT `ai_run_source_changes_anchor_position_check` CHECK (`anchor_position` IS NULL OR `anchor_position` IN ('before', 'after')),
    CONSTRAINT `ai_run_source_changes_anchor_state_check` CHECK (`anchor_state` IS NULL OR `anchor_state` IN ('reply', 'run_start', 'ambiguous', 'unresolved')),
    CONSTRAINT `ai_run_source_changes_files_changed_check` CHECK (`files_changed` > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `card_run_default_apply_flows` (
    `user_id` VARCHAR(191) NOT NULL,
    `request_id` VARCHAR(64) NOT NULL,
    `flow_id` VARCHAR(191) NOT NULL,
    `result_json` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`, `request_id`, `flow_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `card_run_default_apply_requests` (
    `user_id` VARCHAR(191) NOT NULL,
    `request_id` VARCHAR(64) NOT NULL,
    `result_json` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`, `request_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `chat_ai_leases` (
    `doc_id` VARCHAR(255) NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `project_id` LONGTEXT NOT NULL,
    `run_id` VARCHAR(255) NOT NULL,
    `chain_id` LONGTEXT,
    `token_id` LONGTEXT,
    `action_scope` LONGTEXT NOT NULL,
    `worker_identity` LONGTEXT,
    `state` LONGTEXT NOT NULL,
    `generation` INT DEFAULT 1 NOT NULL,
    `acquired_at` LONGTEXT NOT NULL,
    `heartbeat_at` LONGTEXT NOT NULL,
    `expires_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`doc_id`),
    CONSTRAINT `chat_ai_leases_run_id_key` UNIQUE (`run_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `chat_card_followups` (
    `group_id` VARCHAR(191) NOT NULL,
    `chat_doc_id` VARCHAR(191) NOT NULL,
    `user_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `armed_mode` VARCHAR(16) NOT NULL,
    `state` VARCHAR(16) NOT NULL,
    `wakes_used` INT DEFAULT 0 NOT NULL,
    `armed_ai_run_id` VARCHAR(191),
    `last_wake_ai_run_id` VARCHAR(191),
    `armed_at` VARCHAR(64) NOT NULL,
    `updated_at` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`group_id`),
    CONSTRAINT `chat_card_followups_armed_mode_check` CHECK (`armed_mode` IN ('edit', 'edit_once')),
    CONSTRAINT `chat_card_followups_state_check` CHECK (`state` IN ('armed', 'waking', 'done')),
    CONSTRAINT `chat_card_followups_wakes_used_check` CHECK (`wakes_used` >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `chat_command_requests` (
    `request_id` VARCHAR(191) NOT NULL,
    `ai_run_id` VARCHAR(191) NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `project_id` LONGTEXT NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `token_id` LONGTEXT,
    `issued_to` LONGTEXT,
    `provider_name` LONGTEXT,
    `program` LONGTEXT NOT NULL,
    `args_json` LONGTEXT NOT NULL,
    `cwd_relative` LONGTEXT NOT NULL,
    `timeout_seconds` INT NOT NULL,
    `category` LONGTEXT NOT NULL,
    `policy` LONGTEXT NOT NULL,
    `status` VARCHAR(64) NOT NULL,
    `decision_source` LONGTEXT,
    `decided_by` LONGTEXT,
    `decided_at` LONGTEXT,
    `started_at` LONGTEXT,
    `finished_at` LONGTEXT,
    `duration_ms` INT,
    `exit_code` INT,
    `timed_out` INT DEFAULT 0 NOT NULL,
    `stdout_tail` LONGTEXT,
    `stderr_tail` LONGTEXT,
    `error_code` LONGTEXT,
    `created_at` VARCHAR(64) NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `run_start_seq` INT,
    `anchor_seq` INT,
    `anchor_position` VARCHAR(8),
    `anchor_state` VARCHAR(16),
    `stdout_truncated` INT DEFAULT 0 NOT NULL,
    `stderr_truncated` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`request_id`),
    KEY `idx_chat_cmd_anchor` (`doc_id`, `anchor_seq`),
    KEY `idx_chat_cmd_doc` (`doc_id`, `created_at`),
    KEY `idx_chat_cmd_run` (`ai_run_id`, `created_at`),
    KEY `idx_chat_cmd_status` (`status`),
    CONSTRAINT `chat_command_requests_anchor_position_check` CHECK (`anchor_position` IS NULL OR `anchor_position` IN ('before', 'after')),
    CONSTRAINT `chat_command_requests_anchor_state_check` CHECK (`anchor_state` IS NULL OR `anchor_state` IN ('reply', 'run_start', 'ambiguous', 'unresolved')),
    CONSTRAINT `chat_command_requests_policy_check` CHECK (`policy` IN ('always_approve', 'user_approval', 'reject')),
    CONSTRAINT `chat_command_requests_status_check` CHECK (`status` IN ('pending_approval', 'approved', 'rejected', 'running', 'succeeded', 'failed', 'timed_out', 'cancelled')),
    CONSTRAINT `chat_command_requests_stderr_truncated_check` CHECK (`stderr_truncated` IN (0, 1)),
    CONSTRAINT `chat_command_requests_stdout_truncated_check` CHECK (`stdout_truncated` IN (0, 1)),
    CONSTRAINT `chat_command_requests_timed_out_check` CHECK (`timed_out` IN (0, 1)),
    CONSTRAINT `chat_command_requests_timeout_seconds_check` CHECK (`timeout_seconds` >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `chat_run_observations` (
    `run_id` VARCHAR(255) NOT NULL,
    `doc_id` LONGTEXT NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `observed_during_card_run` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`run_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `command_queue_lock` (
    `lock_id` VARCHAR(64) NOT NULL,
    `updated_at` LONGTEXT,
    PRIMARY KEY (`lock_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `command_runs` (
    `run_id` VARCHAR(64) NOT NULL,
    `cmd_line` VARCHAR(16) NOT NULL,
    `source_ref` LONGTEXT,
    `host_node_key` VARCHAR(191) NOT NULL,
    `argv_json` LONGTEXT NOT NULL,
    `cwd` LONGTEXT NOT NULL,
    `env_ref` LONGTEXT,
    `summary` LONGTEXT NOT NULL,
    `timeout_seconds` INT DEFAULT 0 NOT NULL,
    `status` VARCHAR(16) NOT NULL,
    `cancel_requested` INT DEFAULT 0 NOT NULL,
    `exit_code` INT,
    `timed_out` INT DEFAULT 0 NOT NULL,
    `memory_exceeded` INT DEFAULT 0 NOT NULL,
    `stdout_tail` LONGTEXT,
    `stderr_tail` LONGTEXT,
    `error_code` LONGTEXT,
    `slot_id` LONGTEXT,
    `lease_owner` LONGTEXT,
    `lease_until` LONGTEXT,
    `supervisor_pid` INT,
    `supervisor_start_identity` LONGTEXT,
    `target_pid` INT,
    `target_start_identity` LONGTEXT,
    `requeue_count` INT DEFAULT 0 NOT NULL,
    `queue_order` VARCHAR(40) NOT NULL,
    `requested_by` LONGTEXT,
    `enqueued_at` LONGTEXT NOT NULL,
    `started_at` LONGTEXT,
    `finished_at` VARCHAR(40),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `owner_marker` LONGTEXT,
    `process_owner_kind` LONGTEXT,
    `spawn_started_at` LONGTEXT,
    `recovery_reason` LONGTEXT,
    `ram_mb` INT DEFAULT 0 NOT NULL,
    `duration_ms` INT,
    `stdout_raw_b64` LONGTEXT,
    `stderr_raw_b64` LONGTEXT,
    PRIMARY KEY (`run_id`),
    KEY `idx_command_runs_finished` (`finished_at`),
    KEY `idx_command_runs_queue` (`status`, `cmd_line`, `host_node_key`, `queue_order`),
    CONSTRAINT `command_runs_status_check` CHECK (`status` IN ('queued', 'running', 'completed', 'failed', 'cancelled'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `commands` (
    `command_id` VARCHAR(191) NOT NULL,
    `kind` VARCHAR(191) NOT NULL,
    `name` VARCHAR(191) NOT NULL,
    `template` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`command_id`),
    CONSTRAINT `commands_kind_name_key` UNIQUE (`kind`, `name`),
    KEY `idx_commands_kind` (`kind`),
    CONSTRAINT `commands_kind_check` CHECK (`kind` IN ('system', 'user'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `commit_reflections` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `project_id` LONGTEXT NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(191) DEFAULT '' NOT NULL,
    `commit_sha` VARCHAR(64) NOT NULL,
    `parent_sha` LONGTEXT,
    `commit_kind` LONGTEXT NOT NULL,
    `status` LONGTEXT NOT NULL,
    `error_code` LONGTEXT,
    `subject` LONGTEXT,
    `doc_id` LONGTEXT,
    `attempt_id` LONGTEXT,
    `file_count` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_commit_reflections_card_commit` (`group_id`, `node_key`, `commit_sha`),
    CONSTRAINT `commit_reflections_commit_kind_check` CHECK (`commit_kind` IN ('work', 'merge', 'conflict_resolution', 'revert')),
    CONSTRAINT `commit_reflections_status_check` CHECK (`status` IN ('recorded', 'unrecorded'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `engine_recipes` (
    `id` BIGINT NOT NULL AUTO_INCREMENT,
    `engine` VARCHAR(191) NOT NULL,
    `label` LONGTEXT DEFAULT '' NOT NULL,
    `setup` LONGTEXT NOT NULL,
    `run_example` LONGTEXT DEFAULT '' NOT NULL,
    `notes` LONGTEXT DEFAULT '' NOT NULL,
    `origin` LONGTEXT DEFAULT 'worker' NOT NULL,
    `status` VARCHAR(16) DEFAULT 'active' NOT NULL,
    `last_success_run_id` LONGTEXT,
    `last_success_at` LONGTEXT,
    `updated_by` LONGTEXT DEFAULT '' NOT NULL,
    `created_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    `updated_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    PRIMARY KEY (`id`),
    CONSTRAINT `engine_recipes_engine_key` UNIQUE (`engine`),
    KEY `idx_engine_recipes_lookup` (`status`, `engine`),
    CONSTRAINT `engine_recipes_origin_check` CHECK (`origin` IN ('seed', 'auto', 'worker')),
    CONSTRAINT `engine_recipes_status_check` CHECK (`status` IN ('active', 'suppressed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `env_variables` (
    `var_id` VARCHAR(191) NOT NULL,
    `kind` VARCHAR(191) NOT NULL,
    `name` VARCHAR(191) NOT NULL,
    `value` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `is_secret` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`var_id`),
    CONSTRAINT `env_variables_kind_name_key` UNIQUE (`kind`, `name`),
    KEY `idx_env_vars_kind` (`kind`),
    CONSTRAINT `env_variables_kind_check` CHECK (`kind` IN ('system', 'user'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `gate_cleanup_records` (
    `cleanup_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `run_id` LONGTEXT,
    `job_id` LONGTEXT,
    `branch_name` LONGTEXT,
    `end_head_sha` LONGTEXT NOT NULL,
    `basis_kind` LONGTEXT,
    `basis_ref` LONGTEXT,
    `basis_sha` LONGTEXT,
    `reachable` INT,
    `keep_requested` INT DEFAULT 0 NOT NULL,
    `result` LONGTEXT NOT NULL,
    `result_reason` LONGTEXT,
    `evidence_json` LONGTEXT,
    `created_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`cleanup_id`),
    KEY `idx_gate_cleanup_group` (`group_id`, `created_at`),
    CONSTRAINT `gate_cleanup_records_basis_kind_check` CHECK (`basis_kind` IS NULL OR `basis_kind` IN ('archive_checkpoint', 'recovery_ref', 'merged_target')),
    CONSTRAINT `gate_cleanup_records_keep_requested_check` CHECK (`keep_requested` IN (0, 1)),
    CONSTRAINT `gate_cleanup_records_reachable_check` CHECK (`reachable` IS NULL OR `reachable` IN (0, 1)),
    CONSTRAINT `gate_cleanup_records_result_check` CHECK (`result` IN ('deleted', 'retained', 'retained_uncovered_head', 'failed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `gate_data_migrations` (
    `name` VARCHAR(100) NOT NULL,
    `applied_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `gate_decision_requests` (
    `decision_id` VARCHAR(40) NOT NULL,
    `actor_user_id` VARCHAR(191) NOT NULL,
    `action` VARCHAR(16) NOT NULL,
    `request_id` VARCHAR(128) NOT NULL,
    `request_fingerprint` CHAR(64) NOT NULL,
    `http_status` INT NOT NULL,
    `response_json` LONGTEXT,
    `created_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`decision_id`, `actor_user_id`, `action`, `request_id`),
    KEY `idx_gate_decision_requests_decision` (`decision_id`, `created_at`),
    CONSTRAINT `gate_decision_requests_action_check` CHECK (`action` IN ('retry', 'cancel', 'resolve'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `gate_decisions` (
    `decision_id` VARCHAR(40) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(64) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `attempt_id` LONGTEXT NOT NULL,
    `valid_attempt_key` VARCHAR(64),
    `revision_no` INT NOT NULL,
    `policy_version` LONGTEXT,
    `actor_user_id` VARCHAR(191) NOT NULL,
    `request_id` VARCHAR(128) NOT NULL,
    `request_fingerprint` CHAR(64) NOT NULL,
    `decision` LONGTEXT NOT NULL,
    `decision_comment` LONGTEXT,
    `status` VARCHAR(24) NOT NULL,
    `decision_version` INT DEFAULT 1 NOT NULL,
    `settings_version` INT,
    `settings_json` LONGTEXT,
    `frozen_sha` LONGTEXT,
    `input_attempt_ref` LONGTEXT,
    `target_remote` LONGTEXT,
    `target_branch` LONGTEXT,
    `target_sha` LONGTEXT,
    `job_id` LONGTEXT,
    `previous_decision_id` LONGTEXT,
    `superseded_by_decision_id` LONGTEXT,
    `time_machine_ref` LONGTEXT,
    `last_error_code` LONGTEXT,
    `close_kind` LONGTEXT,
    `closed_by` LONGTEXT,
    `close_reason` LONGTEXT,
    `closed_at` LONGTEXT,
    `recovery_reset_required` INT DEFAULT 0 NOT NULL,
    `accepted_at` VARCHAR(40) NOT NULL,
    `completed_at` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    `accept_wake` INT DEFAULT 0 NOT NULL,
    `accept_event_seq` BIGINT,
    PRIMARY KEY (`decision_id`),
    UNIQUE KEY `idx_gate_decisions_attempt` (`valid_attempt_key`),
    KEY `idx_gate_decisions_node` (`group_id`, `node_key`, `accepted_at`, `decision_id`),
    UNIQUE KEY `idx_gate_decisions_request` (`run_id`, `node_key`, `actor_user_id`, `request_id`),
    KEY `idx_gate_decisions_run` (`run_id`, `node_key`, `status`),
    CONSTRAINT `gate_decisions_accept_wake_check` CHECK (`accept_wake` IN (0, 1)),
    CONSTRAINT `gate_decisions_check` CHECK (`status` = 'canceled' AND `valid_attempt_key` IS NULL OR `status` <> 'canceled' AND `valid_attempt_key` IS NOT NULL AND `valid_attempt_key` = `attempt_id`),
    CONSTRAINT `gate_decisions_check1` CHECK (`close_kind` IS NULL OR `status` IN ('succeeded', 'abandoned')),
    CONSTRAINT `gate_decisions_check2` CHECK (`recovery_reset_required` = 0 OR `status` = 'abandoned'),
    CONSTRAINT `gate_decisions_close_kind_check` CHECK (`close_kind` IS NULL OR `close_kind` IN ('effects_confirmed', 'abandon')),
    CONSTRAINT `gate_decisions_decision_check` CHECK (`decision` IN ('confirm', 'reject')),
    CONSTRAINT `gate_decisions_decision_version_check` CHECK (`decision_version` >= 1),
    CONSTRAINT `gate_decisions_recovery_reset_required_check` CHECK (`recovery_reset_required` IN (0, 1)),
    CONSTRAINT `gate_decisions_status_check` CHECK (`status` IN ('accepted', 'failed', 'recovery_required', 'succeeded', 'rejected', 'canceled', 'abandoned'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `git_merge_request_binding` (
    `kind` VARCHAR(16) NOT NULL,
    `request_id` VARCHAR(128) NOT NULL,
    `binding_digest` VARCHAR(64) NOT NULL,
    `merge_id` BIGINT NOT NULL,
    `group_id` VARCHAR(255),
    `created_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`kind`, `request_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `git_resolution_checkpoint` (
    `checkpoint_id` VARCHAR(64) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `source_merge_id` BIGINT NOT NULL,
    `target_branch` LONGTEXT NOT NULL,
    `source_branch` LONGTEXT NOT NULL,
    `base_head` VARCHAR(64) NOT NULL,
    `merge_head` VARCHAR(64) NOT NULL,
    `expected_remote_head` VARCHAR(64),
    `resolved_paths` LONGTEXT NOT NULL,
    `conflict_origins` LONGTEXT NOT NULL,
    `provenance` LONGTEXT NOT NULL,
    `state` VARCHAR(16) NOT NULL,
    `replay_merge_id` BIGINT,
    `replay_result` LONGTEXT,
    `created_at` VARCHAR(40) NOT NULL,
    `updated_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`checkpoint_id`),
    KEY `idx_git_resolution_checkpoint_owner` (`project_id`, `group_id`, `state`),
    KEY `idx_git_resolution_checkpoint_replay` (`replay_merge_id`, `state`),
    CONSTRAINT `git_resolution_checkpoint_state_check` CHECK (`state` IN ('active', 'consumed', 'invalidated'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_attempt_report_baselines` (
    `attempt_id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `node_key` VARCHAR(191) NOT NULL,
    `doc_id` LONGTEXT,
    `revision_no` INT,
    `body_sha256` LONGTEXT,
    `body_event_id` INT,
    `carried_from` LONGTEXT,
    `recorded_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`attempt_id`),
    KEY `idx_graph_attempt_report_baselines_node` (`run_id`, `node_key`, `recorded_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_card_completion_decisions` (
    `completion_id` VARCHAR(160) NOT NULL,
    `decision_id` VARCHAR(160) NOT NULL,
    PRIMARY KEY (`completion_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_card_completion_meta` (
    `meta_key` VARCHAR(64) NOT NULL,
    `meta_value` LONGTEXT NOT NULL,
    PRIMARY KEY (`meta_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_card_completions` (
    `completion_id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `node_key` VARCHAR(191) NOT NULL,
    `attempt_id` VARCHAR(191) NOT NULL,
    `result_doc_id` VARCHAR(191) NOT NULL,
    `generation` INT DEFAULT 0 NOT NULL,
    `revision_no` INT,
    `cause` LONGTEXT NOT NULL,
    `actor_kind` LONGTEXT NOT NULL,
    `actor_id` LONGTEXT,
    `requested_by` LONGTEXT,
    `verdict_id` LONGTEXT,
    `status` VARCHAR(16) NOT NULL,
    `status_reason` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `applied_at` LONGTEXT,
    `applied_event_seq` INT,
    `status_changed_at` LONGTEXT,
    PRIMARY KEY (`completion_id`),
    KEY `idx_graph_card_completions_node` (`run_id`, `node_key`, `status`),
    UNIQUE KEY `ux_graph_card_completions_key` (`run_id`, `node_key`, `attempt_id`, `result_doc_id`, `generation`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_document_decision_requests` (
    `request_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(191) NOT NULL,
    `request_key` VARCHAR(128) NOT NULL,
    `request_hash` LONGTEXT NOT NULL,
    `decision_version` INT NOT NULL,
    `actor_id` LONGTEXT NOT NULL,
    `context_json` LONGTEXT NOT NULL,
    `result_json` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`request_id`),
    CONSTRAINT `graph_document_decision_reque_group_id_node_key_decision_ve_key` UNIQUE (`group_id`, `node_key`, `decision_version`),
    CONSTRAINT `graph_document_decision_reque_group_id_node_key_request_key_key` UNIQUE (`group_id`, `node_key`, `request_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_document_decisions` (
    `decision_id` VARCHAR(191) NOT NULL,
    `request_id` LONGTEXT NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(191) NOT NULL,
    `slot` VARCHAR(32) NOT NULL,
    `doc_id` LONGTEXT NOT NULL,
    `revision_no` INT NOT NULL,
    `document_mark_json` LONGTEXT NOT NULL,
    `decision_version` INT NOT NULL,
    `action` LONGTEXT NOT NULL,
    `before_state` LONGTEXT,
    `after_state` LONGTEXT NOT NULL,
    `actor_kind` LONGTEXT NOT NULL,
    `actor_id` LONGTEXT NOT NULL,
    `cause` LONGTEXT NOT NULL,
    `reason` LONGTEXT,
    `request_key` LONGTEXT NOT NULL,
    `cascade_from` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`decision_id`),
    CONSTRAINT `graph_document_decisions_group_id_node_key_slot_decision_ve_key` UNIQUE (`group_id`, `node_key`, `slot`, `decision_version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_document_recovery_items` (
    `operation_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(255) NOT NULL,
    `node_key` VARCHAR(128) NOT NULL,
    `generation` INT NOT NULL,
    `item_kind` VARCHAR(32) NOT NULL,
    `item_id` VARCHAR(255) NOT NULL,
    `disposition` VARCHAR(32) NOT NULL,
    `detail_json` LONGTEXT NOT NULL,
    `created_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`operation_id`, `item_kind`, `item_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_merge_auto_resolve` (
    `merge_id` BIGINT NOT NULL,
    `attempt_id` LONGTEXT NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `node_key` LONGTEXT NOT NULL,
    `run_id` LONGTEXT NOT NULL,
    `state` VARCHAR(32) NOT NULL,
    `payload` LONGTEXT NOT NULL,
    `version` INT DEFAULT 0 NOT NULL,
    `owner` VARCHAR(64),
    `claim_until` BIGINT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`merge_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `group_work_base_sync_log` (
    `log_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `project_id` LONGTEXT NOT NULL,
    `kind` LONGTEXT NOT NULL,
    `source_ref` LONGTEXT,
    `source_sha` LONGTEXT,
    `result_head` LONGTEXT,
    `merge_id` INT,
    `actor` LONGTEXT,
    `evidence` LONGTEXT,
    `created_at` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`log_id`),
    KEY `idx_gwbsl_group` (`group_id`, `created_at`),
    CONSTRAINT `group_work_base_sync_log_kind_check` CHECK (`kind` IN ('fork', 'reopen_fork', 'update', 'backfill', 'manual_confirm'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `id_counter` (
    `project_id` VARCHAR(64) NOT NULL,
    `module` VARCHAR(64) DEFAULT '__ALL__' NOT NULL,
    `group_seq` VARCHAR(64) DEFAULT '' NOT NULL,
    `sub_group_seq` VARCHAR(64) DEFAULT '' NOT NULL,
    `series` VARCHAR(64) DEFAULT '' NOT NULL,
    `type_code` VARCHAR(64) DEFAULT '' NOT NULL,
    `last_seq` INT DEFAULT 0 NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`project_id`, `module`, `group_seq`, `sub_group_seq`, `series`, `type_code`),
    CONSTRAINT `id_counter_new_series_check` CHECK (`series` IN ('', 'general', 'instruction', 'design', 'work', 'action'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `message_audio` (
    `audio_id` VARCHAR(64) NOT NULL,
    `flow_id` VARCHAR(200) NOT NULL,
    `project_id` VARCHAR(100) NOT NULL,
    `uploaded_by` VARCHAR(100) NOT NULL,
    `sha256` VARCHAR(64) NOT NULL,
    `size` INT NOT NULL,
    `transcript` LONGTEXT NOT NULL,
    `state` VARCHAR(16) NOT NULL,
    `created_at` VARCHAR(40) NOT NULL,
    `conversation_id` VARCHAR(200),
    `seq` INT,
    PRIMARY KEY (`audio_id`),
    KEY `ix_message_audio_expiry` (`state`, `created_at`),
    KEY `ix_message_audio_flow` (`flow_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `message_image_links` (
    `flow_id` VARCHAR(200) NOT NULL,
    `conversation_id` VARCHAR(200) NOT NULL,
    `seq` INT NOT NULL,
    `image_id` VARCHAR(64) NOT NULL,
    `position` INT NOT NULL,
    PRIMARY KEY (`conversation_id`, `seq`, `position`),
    CONSTRAINT `message_image_links_image_id_key` UNIQUE (`image_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `message_images` (
    `image_id` VARCHAR(64) NOT NULL,
    `flow_id` VARCHAR(200) NOT NULL,
    `project_id` VARCHAR(100) NOT NULL,
    `uploaded_by` VARCHAR(100) NOT NULL,
    `sha256` VARCHAR(64) NOT NULL,
    `media_type` VARCHAR(32) NOT NULL,
    `size` INT NOT NULL,
    `width` INT NOT NULL,
    `height` INT NOT NULL,
    `file_path` LONGTEXT NOT NULL,
    `state` VARCHAR(16) NOT NULL,
    `created_at` VARCHAR(40) NOT NULL,
    `linked_at` VARCHAR(40),
    PRIMARY KEY (`image_id`),
    KEY `ix_message_images_expiry` (`state`, `created_at`),
    KEY `ix_message_images_flow` (`flow_id`),
    CONSTRAINT `message_images_state_check` CHECK (`state` IN ('temp', 'linked'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `migrations` (
    `filename` VARCHAR(255) NOT NULL,
    `applied_at` DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (`filename`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `permissions` (
    `permission_id` VARCHAR(191) NOT NULL,
    `permission_name` VARCHAR(191) NOT NULL,
    `description` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`permission_id`),
    CONSTRAINT `permissions_permission_name_key` UNIQUE (`permission_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `permissions_legacy_0090` (
    `permission_id` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`permission_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `project_ai_leases` (
    `project_id` VARCHAR(255) NOT NULL,
    `run_id` VARCHAR(255) NOT NULL,
    `state` LONGTEXT NOT NULL,
    `acquired_at` LONGTEXT NOT NULL,
    `heartbeat_at` LONGTEXT NOT NULL,
    `expires_at` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`project_id`),
    CONSTRAINT `project_ai_leases_run_id_key` UNIQUE (`run_id`),
    KEY `idx_project_ai_leases_expiry` (`expires_at`),
    CONSTRAINT `project_ai_leases_state_check` CHECK (`state` IN ('acquiring', 'active'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `question_loop_waits` (
    `wait_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `doc_ref` LONGTEXT NOT NULL,
    `loop_run_id` VARCHAR(64) NOT NULL,
    `graph_exec_id` LONGTEXT,
    `graph_attempt_id` LONGTEXT,
    `graph_run_id` LONGTEXT,
    `node_key` LONGTEXT,
    `assignment_stage` LONGTEXT,
    `assignment_seq` INT,
    `asked_hop_kind` LONGTEXT NOT NULL,
    `asker_inv_id` LONGTEXT,
    `asked_round_no` INT NOT NULL,
    `hop_outcome` LONGTEXT,
    `resume_stage` LONGTEXT NOT NULL,
    `resume_round_no` INT NOT NULL,
    `resume_attempts_used` INT DEFAULT 0 NOT NULL,
    `question_item_ids` LONGTEXT NOT NULL,
    `status` VARCHAR(16) NOT NULL,
    `waited_at` LONGTEXT NOT NULL,
    `answered_at` LONGTEXT,
    `resume_requested_at` LONGTEXT,
    `resume_exec_id` VARCHAR(64),
    `resumed_at` LONGTEXT,
    `resumed_run_id` LONGTEXT,
    `ended_at` LONGTEXT,
    `end_reason` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`wait_id`),
    KEY `idx_question_loop_waits_group_status` (`group_id`, `status`),
    KEY `idx_question_loop_waits_resume_exec` (`resume_exec_id`),
    UNIQUE KEY `uq_question_loop_waits_loop_run` (`loop_run_id`),
    CONSTRAINT `question_loop_waits_asked_hop_kind_check` CHECK (`asked_hop_kind` IN ('review', 'rework')),
    CONSTRAINT `question_loop_waits_hop_outcome_check` CHECK (`hop_outcome` IS NULL OR `hop_outcome` IN ('succeeded', 'failed')),
    CONSTRAINT `question_loop_waits_resume_stage_check` CHECK (`resume_stage` IN ('review', 'rework')),
    CONSTRAINT `question_loop_waits_status_check` CHECK (`status` IN ('waiting', 'resuming', 'resumed', 'cancelled'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `question_search_audits` (
    `precheck_id` VARCHAR(80) NOT NULL,
    `doc_id` VARCHAR(255) NOT NULL,
    `project_id` VARCHAR(255) NOT NULL,
    `asker_run_id` VARCHAR(255),
    `invocation_id` VARCHAR(255),
    `fingerprint` VARCHAR(64) NOT NULL,
    `query_text` LONGTEXT NOT NULL,
    `algorithm_version` VARCHAR(80) NOT NULL,
    `status` VARCHAR(40) NOT NULL,
    `found_count` INT,
    `returned_count` INT NOT NULL,
    `candidate_answer_ids` LONGTEXT NOT NULL,
    `reused_answer_id` INT,
    `rejection_reason` LONGTEXT,
    `added_item_ids` LONGTEXT NOT NULL,
    `result_json` LONGTEXT NOT NULL,
    `created_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`precheck_id`),
    KEY `idx_question_search_audits_doc` (`doc_id`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `rbac_change_audit` (
    `change_id` VARCHAR(32) NOT NULL,
    `actor_id` VARCHAR(255),
    `operation` VARCHAR(80) NOT NULL,
    `target_id` VARCHAR(512) NOT NULL,
    `changed_at` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`change_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `rbac_migrations` (
    `migration_id` VARCHAR(191) NOT NULL,
    `status` LONGTEXT NOT NULL,
    `attempt` INT DEFAULT 0 NOT NULL,
    `started_at` LONGTEXT,
    `finished_at` LONGTEXT,
    `before_digest` LONGTEXT,
    `after_digest` LONGTEXT,
    `summary` LONGTEXT,
    `diff` LONGTEXT,
    `error` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`migration_id`),
    CONSTRAINT `rbac_migrations_status_check` CHECK (`status` IN ('running', 'completed', 'failed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `rbac_state` (
    `state_key` VARCHAR(191) NOT NULL,
    `global_version` INT DEFAULT 0 NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`state_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `remote_tool_grant` (
    `grant_id` VARCHAR(191) NOT NULL,
    `token_hash` VARCHAR(191) NOT NULL,
    `project` LONGTEXT NOT NULL,
    `module` LONGTEXT NOT NULL,
    `report_doc_id` LONGTEXT,
    `session_id` LONGTEXT,
    `status` LONGTEXT DEFAULT 'active' NOT NULL,
    `issued_at` LONGTEXT NOT NULL,
    `expires_at` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `group_id` LONGTEXT,
    PRIMARY KEY (`grant_id`),
    CONSTRAINT `remote_tool_grant_token_hash_key` UNIQUE (`token_hash`),
    CONSTRAINT `remote_tool_grant_status_check` CHECK (`status` IN ('active', 'revoked', 'expired'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `remote_tool_grant_scope` (
    `grant_id` VARCHAR(191) NOT NULL,
    `scope` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`grant_id`, `scope`),
    CONSTRAINT `remote_tool_grant_scope_scope_check` CHECK (`scope` IN ('read', 'write', 'grep', 'remove')),
    CONSTRAINT `remote_tool_grant_scope_grant_id_fkey` FOREIGN KEY (`grant_id`) REFERENCES `remote_tool_grant` (`grant_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `remote_tool_op_log` (
    `log_id` INT NOT NULL AUTO_INCREMENT,
    `grant_id` VARCHAR(191) NOT NULL,
    `op` LONGTEXT NOT NULL,
    `target_path` LONGTEXT,
    `target_pattern` LONGTEXT,
    `result` VARCHAR(191) NOT NULL,
    `error_code` LONGTEXT,
    `bytes_processed` INT,
    `occurred_at` VARCHAR(191) NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`log_id`),
    KEY `idx_oplog_grant_time` (`grant_id`, `occurred_at`),
    KEY `idx_oplog_result` (`result`),
    KEY `idx_oplog_time` (`occurred_at`),
    CONSTRAINT `remote_tool_op_log_bytes_processed_check1` CHECK (`bytes_processed` IS NULL OR `bytes_processed` >= 0),
    CONSTRAINT `remote_tool_op_log_check2` CHECK (`result` = 'success' AND `error_code` IS NULL OR `result` <> 'success' AND `error_code` IS NOT NULL),
    CONSTRAINT `remote_tool_op_log_check3` CHECK (`result` = 'success' OR `result` = 'denied' AND `error_code` = 'forbidden' OR `result` = 'error' AND `error_code` = 'invalid_request' OR `result` = 'not_found' AND `error_code` = 'not_found' OR `result` = 'conflict' AND `error_code` = 'conflict' OR `result` = 'too_large' AND `error_code` = 'too_large' OR `result` = 'unavailable' AND `error_code` = 'unavailable'),
    CONSTRAINT `remote_tool_op_log_error_code_check1` CHECK (`error_code` IS NULL OR `error_code` IN ('forbidden', 'not_found', 'conflict', 'too_large', 'invalid_request', 'unavailable')),
    CONSTRAINT `remote_tool_op_log_op_check_history_ops` CHECK (`op` IN ('read', 'write', 'grep', 'glob', 'remove', 'patch', 'stat', 'move', 'diff', 'log', 'show', 'merge_preview', 'resolve_base_dirty')),
    CONSTRAINT `remote_tool_op_log_result_check1` CHECK (`result` IN ('success', 'denied', 'not_found', 'conflict', 'too_large', 'error', 'unavailable')),
    CONSTRAINT `remote_tool_op_log_grant_id_fkey1` FOREIGN KEY (`grant_id`) REFERENCES `remote_tool_grant` (`grant_id`) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `review_count_exclusions` (
    `exclusion_id` VARCHAR(64) NOT NULL,
    `review_id` INT NOT NULL,
    `doc_ref` VARCHAR(191) NOT NULL,
    `review_run_id` LONGTEXT,
    `revision_no` INT,
    `cause` LONGTEXT NOT NULL,
    `wait_id` LONGTEXT NOT NULL,
    `basis` LONGTEXT NOT NULL,
    `question_item_ids` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`exclusion_id`),
    KEY `idx_review_count_exclusions_doc` (`doc_ref`),
    UNIQUE KEY `uq_review_count_exclusions_review` (`review_id`),
    CONSTRAINT `review_count_exclusions_basis_check` CHECK (`basis` IN ('asked_with_verdict', 'answer_contradicted')),
    CONSTRAINT `review_count_exclusions_cause_check` CHECK (`cause` = 'question_wait')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `role_permissions_legacy_0090` (
    `role_id` VARCHAR(191) NOT NULL,
    `permission_id` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`role_id`, `permission_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `roles` (
    `role_id` VARCHAR(191) NOT NULL,
    `role_name` VARCHAR(191) NOT NULL,
    `description` LONGTEXT,
    `is_system` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`role_id`),
    CONSTRAINT `roles_role_name_key` UNIQUE (`role_name`),
    UNIQUE KEY `ux_roles_name` (`role_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `server_instance` (
    `instance_id` VARCHAR(37) NOT NULL,
    `node_key` LONGTEXT NOT NULL,
    `pid` INT NOT NULL,
    `process_started_at` VARCHAR(25),
    `started_at` VARCHAR(25) NOT NULL,
    `heartbeat_at` VARCHAR(25) NOT NULL,
    `status` VARCHAR(8) DEFAULT 'alive' NOT NULL,
    `stopped_at` VARCHAR(25),
    `touch_seq` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`instance_id`),
    KEY `idx_instance_liveness` (`status`, `heartbeat_at`),
    CONSTRAINT `server_instance_status_check` CHECK (`status` IN ('alive', 'stopped', 'dead'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `server_logs` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `first_seen_at` VARCHAR(40) NOT NULL,
    `last_seen_at` VARCHAR(40) NOT NULL,
    `level` VARCHAR(16) NOT NULL,
    `logger_name` LONGTEXT NOT NULL,
    `location` LONGTEXT NOT NULL,
    `func_name` LONGTEXT,
    `message` LONGTEXT NOT NULL,
    `exc_type` LONGTEXT,
    `exc_text` LONGTEXT,
    `request_id` LONGTEXT,
    `source` LONGTEXT DEFAULT 'server' NOT NULL,
    `repeat_count` INT DEFAULT 1 NOT NULL,
    `fingerprint` VARCHAR(64) NOT NULL,
    `extra_json` LONGTEXT,
    PRIMARY KEY (`id`),
    KEY `idx_server_logs_fingerprint` (`fingerprint`, `first_seen_at`),
    KEY `idx_server_logs_last_seen` (`last_seen_at`),
    KEY `idx_server_logs_level_seen` (`level`, `last_seen_at`),
    CONSTRAINT `server_logs_repeat_count_check` CHECK (`repeat_count` >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `snapshot_requests` (
    `snapshot_id` VARCHAR(64) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `token_id` LONGTEXT NOT NULL,
    `provider_id` LONGTEXT NOT NULL,
    `reason` LONGTEXT NOT NULL,
    `scope` LONGTEXT NOT NULL,
    `requested_paths` LONGTEXT NOT NULL,
    `purpose` LONGTEXT NOT NULL,
    `source_kind` LONGTEXT DEFAULT 'current_worktree' NOT NULL,
    `status` VARCHAR(32) DEFAULT 'requested' NOT NULL,
    `requested_at` VARCHAR(40) NOT NULL,
    `approved_at` LONGTEXT,
    `approved_by` LONGTEXT,
    `rejected_at` LONGTEXT,
    `rejected_by` LONGTEXT,
    `source_revision` LONGTEXT,
    `source_fingerprint` LONGTEXT,
    `created_at` LONGTEXT,
    `expires_at` LONGTEXT,
    `deleted_at` LONGTEXT,
    `stale` BOOLEAN DEFAULT FALSE NOT NULL,
    `stale_detected_at` LONGTEXT,
    `cleanup_failed` BOOLEAN DEFAULT FALSE NOT NULL,
    `cleanup_attempts` INT DEFAULT 0 NOT NULL,
    `cleanup_last_error` LONGTEXT,
    `cleanup_next_at` LONGTEXT,
    `failure_code` LONGTEXT,
    `failure_reason` LONGTEXT,
    `copied_file_count` INT,
    `copied_byte_size` BIGINT,
    `chain_id` VARCHAR(191),
    `rejection_reason` LONGTEXT,
    `requested_provider_id` LONGTEXT,
    `actual_provider_name` LONGTEXT,
    `provider_source` LONGTEXT,
    `attempt_no` INT,
    `fallback_used` BOOLEAN,
    `_g_uq_snapshot_pending_owner` VARCHAR(191) GENERATED ALWAYS AS (IF(`status` = 'requested', COALESCE(NULLIF(`chain_id`, ''), `run_id`), NULL)) STORED INVISIBLE,
    PRIMARY KEY (`snapshot_id`),
    KEY `idx_snapshot_requests_cleanup` (`status`, `expires_at`(191), `cleanup_next_at`(191)),
    KEY `idx_snapshot_requests_lineage` (`project_id`, `group_id`, `chain_id`, `status`),
    KEY `idx_snapshot_requests_pending` (`project_id`, `group_id`, `status`, `requested_at`),
    UNIQUE KEY `uq_snapshot_pending_owner` (`project_id`, `group_id`, `_g_uq_snapshot_pending_owner`),
    CONSTRAINT `snapshot_requests_scope_check` CHECK (`scope` IN ('single_file', 'selected_files', 'directory', 'whole_source')),
    CONSTRAINT `snapshot_requests_source_kind_check` CHECK (`source_kind` = 'current_worktree'),
    CONSTRAINT `snapshot_requests_status_check` CHECK (`status` IN ('requested', 'approved', 'rejected', 'created', 'failed', 'deleted'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `snapshot_usages` (
    `usage_id` VARCHAR(64) NOT NULL,
    `snapshot_id` VARCHAR(64) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `token_id` LONGTEXT NOT NULL,
    `access_kind` LONGTEXT NOT NULL,
    `operation` LONGTEXT NOT NULL,
    `task_kind` LONGTEXT,
    `success` BOOLEAN DEFAULT TRUE NOT NULL,
    `stale_at_use` BOOLEAN DEFAULT FALSE NOT NULL,
    `current_worktree_claim` BOOLEAN DEFAULT FALSE NOT NULL,
    `detail` LONGTEXT,
    `used_at` VARCHAR(40) NOT NULL,
    `document_id` VARCHAR(191),
    PRIMARY KEY (`usage_id`),
    KEY `idx_snapshot_usages_document` (`document_id`, `used_at`),
    KEY `idx_snapshot_usages_run` (`run_id`, `used_at`),
    KEY `idx_snapshot_usages_snapshot` (`snapshot_id`, `used_at`),
    CONSTRAINT `snapshot_usages_access_kind_check` CHECK (`access_kind` IN ('access', 'execution'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `system_paths` (
    `path_id` VARCHAR(191) NOT NULL,
    `dir` VARCHAR(512) NOT NULL,
    `position` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`path_id`),
    CONSTRAINT `system_paths_dir_key` UNIQUE (`dir`),
    KEY `idx_system_paths_position` (`position`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `system_settings_lock` (
    `lock_id` VARCHAR(64) NOT NULL,
    `updated_at` LONGTEXT,
    PRIMARY KEY (`lock_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_case_remarks` (
    `remark_id` VARCHAR(64) NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `case_id` VARCHAR(191) NOT NULL,
    `author_kind` VARCHAR(16) NOT NULL,
    `author_name` VARCHAR(200) DEFAULT '' NOT NULL,
    `phase` VARCHAR(16) NOT NULL,
    `state` VARCHAR(16) DEFAULT 'open' NOT NULL,
    `body` LONGTEXT NOT NULL,
    `ai_reply` LONGTEXT,
    `created_at` VARCHAR(64) NOT NULL,
    `updated_at` VARCHAR(64) NOT NULL,
    `resolved_at` VARCHAR(64),
    `scenario_id` VARCHAR(64),
    `scenario_case_id` VARCHAR(64),
    PRIMARY KEY (`remark_id`),
    KEY `idx_test_case_remarks_doc` (`doc_id`, `case_id`),
    KEY `idx_test_case_remarks_scenario` (`scenario_id`, `scenario_case_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_scenarios` (
    `scenario_id` VARCHAR(64) NOT NULL,
    `flow_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(191) NOT NULL,
    `anchor_doc_id` VARCHAR(191) NOT NULL,
    `title` LONGTEXT DEFAULT '' NOT NULL,
    `created_via` LONGTEXT NOT NULL,
    `change_seq` INT DEFAULT 0 NOT NULL,
    `approved_snapshot_id` LONGTEXT,
    `migrated_from` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`scenario_id`),
    UNIQUE KEY `uq_test_scenarios_anchor` (`anchor_doc_id`),
    UNIQUE KEY `uq_test_scenarios_card` (`flow_id`, `node_key`),
    CONSTRAINT `test_scenarios_change_seq_check` CHECK (`change_seq` >= 0),
    CONSTRAINT `test_scenarios_created_via_check` CHECK (`created_via` IN ('card_cycle', 'human', 'migration'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr_history_recovery` (
    `id` BIGINT NOT NULL AUTO_INCREMENT,
    `recovery_id` VARCHAR(64) NOT NULL,
    `project_id` LONGTEXT NOT NULL,
    `group_id` VARCHAR(255) NOT NULL,
    `doc_id` LONGTEXT NOT NULL,
    `operation` LONGTEXT NOT NULL,
    `source_ledger_row_id` BIGINT NOT NULL,
    `phase` VARCHAR(32) NOT NULL,
    `pre_git_head_sha` LONGTEXT,
    `git_commit_sha` LONGTEXT,
    `resolution` LONGTEXT,
    `error_detail` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    CONSTRAINT `tr_history_recovery_recovery_id_key` UNIQUE (`recovery_id`),
    KEY `idx_tr_history_recovery_group_phase` (`group_id`, `phase`),
    KEY `idx_tr_history_recovery_source` (`source_ledger_row_id`, `id`),
    CONSTRAINT `tr_history_recovery_operation_check` CHECK (`operation` = 'reapply'),
    CONSTRAINT `tr_history_recovery_phase_check` CHECK (`phase` IN ('prepared', 'git_applied', 'recovery_required', 'resolved')),
    CONSTRAINT `tr_history_recovery_resolution_check` CHECK (`resolution` IS NULL OR `resolution` IN ('ledger_completed', 'compensated'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr_self_check_anchor_tokens` (
    `token_id` VARCHAR(191) NOT NULL,
    `anchor_id` VARCHAR(64) NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`token_id`),
    KEY `idx_selfcheck_anchor_tokens_anchor` (`anchor_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr_self_check_anchors` (
    `anchor_id` VARCHAR(64) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `prev_doc_ref` LONGTEXT,
    `open_key` VARCHAR(64),
    `tr_doc_id` VARCHAR(191),
    `state` VARCHAR(16) NOT NULL,
    `base_commit` VARCHAR(64),
    `reason` LONGTEXT,
    `first_token_id` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `linked_at` LONGTEXT,
    PRIMARY KEY (`anchor_id`),
    CONSTRAINT `tr_self_check_anchors_open_key_key` UNIQUE (`open_key`),
    CONSTRAINT `tr_self_check_anchors_tr_doc_id_key` UNIQUE (`tr_doc_id`),
    KEY `idx_selfcheck_anchor_group` (`project_id`, `group_id`),
    CONSTRAINT `tr_self_check_anchors_check` CHECK (`state` = 'recorded' AND `base_commit` IS NOT NULL OR `state` = 'none' AND `base_commit` IS NULL),
    CONSTRAINT `tr_self_check_anchors_open_key_check` CHECK (`open_key` IS NULL OR `open_key` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `tr_self_check_anchors_state_check` CHECK (`state` IN ('recorded', 'none'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr_self_check_capacity_lock` (
    `lock_id` VARCHAR(64) NOT NULL,
    `updated_at` LONGTEXT,
    PRIMARY KEY (`lock_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr_self_check_owner_scopes` (
    `scope_id` VARCHAR(191) NOT NULL,
    `ai_run_id` VARCHAR(191) NOT NULL,
    `hop_id` VARCHAR(191) NOT NULL,
    `provider_attempt_id` VARCHAR(191) NOT NULL,
    `owner_token_id` VARCHAR(191) NOT NULL,
    `project_id` LONGTEXT NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `closed_at` LONGTEXT,
    `cancel_requested` INT DEFAULT 0 NOT NULL,
    `close_reason` LONGTEXT,
    PRIMARY KEY (`scope_id`),
    KEY `idx_selfcheck_owner_parent` (`ai_run_id`, `hop_id`, `provider_attempt_id`),
    KEY `idx_selfcheck_owner_token` (`owner_token_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_project_roles_legacy_0090` (
    `user_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `role_id` LONGTEXT NOT NULL,
    `granted_at` LONGTEXT,
    `granted_by` LONGTEXT,
    `copied_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`, `project_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `users` (
    `user_id` VARCHAR(191) NOT NULL,
    `username` VARCHAR(191) NOT NULL,
    `email` VARCHAR(191) NOT NULL,
    `password` LONGTEXT NOT NULL,
    `totp_secret` LONGTEXT,
    `is_active` INT DEFAULT 1 NOT NULL,
    `is_admin` INT DEFAULT 0 NOT NULL,
    `first_login_required` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `totp_failed_count` INT DEFAULT 0 NOT NULL,
    `totp_locked_until` LONGTEXT,
    `login_failed_count` INT DEFAULT 0 NOT NULL,
    `login_locked_until` LONGTEXT,
    `last_login_at` LONGTEXT,
    `invited_at` LONGTEXT,
    `invite_token_hash` LONGTEXT,
    `invite_expires_at` LONGTEXT,
    `authz_version` INT DEFAULT 0 NOT NULL,
    `auth_source` VARCHAR(8) DEFAULT 'local' NOT NULL,
    `display_name` VARCHAR(100),
    PRIMARY KEY (`user_id`),
    CONSTRAINT `users_email_key` UNIQUE (`email`),
    CONSTRAINT `users_username_key` UNIQUE (`username`),
    KEY `idx_users_active` (`is_active`),
    UNIQUE KEY `ux_users_email` (`email`),
    UNIQUE KEY `ux_users_username` (`username`),
    CONSTRAINT `users_auth_source_check` CHECK (`auth_source` IN ('local', 'os'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workflow_sequences` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `head_advanced_at` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    CONSTRAINT `workflow_sequences_doc_id_key` UNIQUE (`doc_id`),
    UNIQUE KEY `idx_wfseq_doc_id` (`doc_id`),
    KEY `idx_wfseq_head_advanced` (`head_advanced_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workspace_role_permissions` (
    `workspace_role` VARCHAR(16) NOT NULL,
    `permission_id` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`workspace_role`, `permission_id`),
    CONSTRAINT `workspace_role_permissions_workspace_role_check` CHECK (`workspace_role` IN ('owner', 'admin', 'member')),
    CONSTRAINT `workspace_role_permissions_permission_id_fkey` FOREIGN KEY (`permission_id`) REFERENCES `permissions` (`permission_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workspaces` (
    `workspace_id` VARCHAR(191) NOT NULL,
    `name` LONGTEXT NOT NULL,
    `name_key` VARCHAR(191) NOT NULL,
    `status` LONGTEXT DEFAULT 'active' NOT NULL,
    `is_default` INT DEFAULT 0 NOT NULL,
    `ai_policy_mode` LONGTEXT DEFAULT 'off' NOT NULL,
    `project_create_policy` LONGTEXT DEFAULT 'owner_admin' NOT NULL,
    `default_access_owner` LONGTEXT DEFAULT 'admin' NOT NULL,
    `default_access_admin` LONGTEXT DEFAULT 'dev' NOT NULL,
    `default_access_member` LONGTEXT DEFAULT 'none' NOT NULL,
    `created_by` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`workspace_id`),
    CONSTRAINT `workspaces_name_key_key` UNIQUE (`name_key`),
    CONSTRAINT `workspaces_ai_policy_mode_check` CHECK (`ai_policy_mode` IN ('off', 'allowlist')),
    CONSTRAINT `workspaces_default_access_admin_check` CHECK (`default_access_admin` IN ('admin', 'dev', 'review', 'none')),
    CONSTRAINT `workspaces_default_access_member_check` CHECK (`default_access_member` IN ('admin', 'dev', 'review', 'none')),
    CONSTRAINT `workspaces_default_access_owner_check` CHECK (`default_access_owner` IN ('admin', 'dev', 'review', 'none')),
    CONSTRAINT `workspaces_is_default_check` CHECK (`is_default` IN (0, 1)),
    CONSTRAINT `workspaces_project_create_policy_check` CHECK (`project_create_policy` IN ('owner', 'owner_admin', 'all')),
    CONSTRAINT `workspaces_status_check` CHECK (`status` IN ('active', 'disabled')),
    CONSTRAINT `workspaces_created_by_fkey` FOREIGN KEY (`created_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `agents` (
    `agent_id` VARCHAR(64) NOT NULL,
    `name` LONGTEXT NOT NULL,
    `enabled` BOOLEAN DEFAULT TRUE NOT NULL,
    `location` LONGTEXT NOT NULL,
    `connection_mode` LONGTEXT,
    `local_executable_path` LONGTEXT,
    `configured_ai_cli` BOOLEAN DEFAULT FALSE NOT NULL,
    `configured_ai_api` BOOLEAN DEFAULT FALSE NOT NULL,
    `configured_storage` BOOLEAN DEFAULT FALSE NOT NULL,
    `reported_ai_cli` BOOLEAN,
    `reported_ai_api` BOOLEAN,
    `reported_storage` BOOLEAN,
    `last_seen_at` LONGTEXT,
    `agent_version` LONGTEXT,
    `protocol_version` INT,
    `os` LONGTEXT,
    `architecture` LONGTEXT,
    `protocol_compatibility` LONGTEXT DEFAULT 'unknown' NOT NULL,
    `last_rejected_protocol_version` INT,
    `last_protocol_rejection_at` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `owner_user_id` VARCHAR(191),
    `remote_workdir` LONGTEXT,
    `last_claim_poll_at` LONGTEXT,
    `last_claim_refusal_code` LONGTEXT,
    `last_claim_refusal_at` LONGTEXT,
    `workspace_cleanup_enabled` BOOLEAN DEFAULT TRUE NOT NULL,
    `workspace_cleanup_retention_hours` INT DEFAULT 24 NOT NULL,
    `deleted_at` LONGTEXT,
    `max_concurrent_jobs` INT DEFAULT 4 NOT NULL,
    `seen_api_base` LONGTEXT,
    PRIMARY KEY (`agent_id`),
    KEY `idx_agents_owner` (`owner_user_id`),
    CONSTRAINT `agents_check` CHECK (`reported_ai_cli` IS NULL AND `reported_ai_api` IS NULL AND `reported_storage` IS NULL OR `reported_ai_cli` IS NOT NULL AND `reported_ai_api` IS NOT NULL AND `reported_storage` IS NOT NULL),
    CONSTRAINT `agents_check1` CHECK (`protocol_compatibility` = 'incompatible' AND `last_rejected_protocol_version` IS NOT NULL AND `last_protocol_rejection_at` IS NOT NULL OR `protocol_compatibility` <> 'incompatible' AND `last_rejected_protocol_version` IS NULL AND `last_protocol_rejection_at` IS NULL),
    CONSTRAINT `agents_check2` CHECK (`location` = 'local' AND `connection_mode` IS NULL AND `reported_ai_cli` IS NULL AND `reported_ai_api` IS NULL AND `reported_storage` IS NULL AND `last_seen_at` IS NULL AND `agent_version` IS NULL AND `protocol_version` IS NULL AND `os` IS NULL AND `architecture` IS NULL AND `protocol_compatibility` = 'unknown' OR `location` = 'remote' AND `connection_mode` = 'agent_pull' AND `local_executable_path` IS NULL),
    CONSTRAINT `agents_location_check` CHECK (`location` IN ('local', 'remote')),
    CONSTRAINT `agents_max_concurrent_jobs_check` CHECK (`max_concurrent_jobs` >= 1 AND `max_concurrent_jobs` <= 32),
    CONSTRAINT `agents_name_check` CHECK (CHAR_LENGTH(TRIM(`name`)) >= 1 AND CHAR_LENGTH(TRIM(`name`)) <= 100),
    CONSTRAINT `agents_protocol_compatibility_check` CHECK (`protocol_compatibility` IN ('unknown', 'compatible', 'incompatible')),
    CONSTRAINT `agents_workspace_cleanup_retention_hours_check` CHECK (`workspace_cleanup_retention_hours` >= 1 AND `workspace_cleanup_retention_hours` <= 720),
    CONSTRAINT `agents_owner_user_id_fkey` FOREIGN KEY (`owner_user_id`) REFERENCES `users` (`user_id`) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_evaluation_sets` (
    `set_id` VARCHAR(191) NOT NULL,
    `name` LONGTEXT NOT NULL,
    `name_key` LONGTEXT NOT NULL,
    `name_key_hash` CHAR(64) NOT NULL,
    `instruction` LONGTEXT NOT NULL,
    `constraints` LONGTEXT,
    `created_by` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `sample_files` LONGTEXT,
    `criteria` LONGTEXT,
    `revision` INT DEFAULT 1 NOT NULL,
    `checks` LONGTEXT,
    PRIMARY KEY (`set_id`),
    UNIQUE KEY `uq_ai_evaluation_sets_name_hash` (`name_key_hash`),
    CONSTRAINT `ai_evaluation_sets_name_key_hash_check` CHECK (CHAR_LENGTH(`name_key_hash`) = 64),
    CONSTRAINT `ai_evaluation_sets_created_by_fkey` FOREIGN KEY (`created_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_evaluations` (
    `evaluation_id` VARCHAR(191) NOT NULL,
    `target_provider_id` VARCHAR(191) NOT NULL,
    `target_provider_name` LONGTEXT,
    `judge_provider_id` LONGTEXT NOT NULL,
    `judge_provider_name` LONGTEXT,
    `lifecycle` LONGTEXT NOT NULL,
    `active_dedupe_key` CHAR(64),
    `task_title` LONGTEXT,
    `task_summary` LONGTEXT,
    `task_instruction` LONGTEXT,
    `target_report` LONGTEXT,
    `artifacts` LONGTEXT,
    `scratch_ref` LONGTEXT,
    `total_score` INT,
    `review_summary` LONGTEXT,
    `failure_stage` LONGTEXT,
    `reason_code` LONGTEXT,
    `diagnostic_summary` LONGTEXT,
    `created_by` VARCHAR(191),
    `created_at` VARCHAR(64) NOT NULL,
    `started_at` LONGTEXT,
    `finished_at` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    `evaluation_set_id` VARCHAR(191),
    `evaluation_set_name` LONGTEXT,
    `human_score` INT,
    `human_comment` LONGTEXT,
    `human_reviewer_id` LONGTEXT,
    `human_reviewed_at` LONGTEXT,
    `evaluation_set_revision` INT,
    `task_package` LONGTEXT,
    `check_run` LONGTEXT,
    `target_limit_sec` INT,
    `target_timing` LONGTEXT,
    `target_rounds` LONGTEXT,
    PRIMARY KEY (`evaluation_id`),
    CONSTRAINT `ai_evaluations_active_dedupe_key_key` UNIQUE (`active_dedupe_key`),
    KEY `idx_ai_evaluations_created` (`created_at`, `evaluation_id`),
    KEY `idx_ai_evaluations_set` (`evaluation_set_id`, `created_at`),
    KEY `idx_ai_evaluations_target` (`target_provider_id`, `created_at`),
    CONSTRAINT `ai_evaluations_active_dedupe_key_check` CHECK (`active_dedupe_key` IS NULL OR CHAR_LENGTH(`active_dedupe_key`) = 64),
    CONSTRAINT `ai_evaluations_check` CHECK (`target_provider_id` <> `judge_provider_id`),
    CONSTRAINT `ai_evaluations_human_score_check` CHECK (`human_score` IS NULL OR `human_score` >= 0 AND `human_score` <= 100),
    CONSTRAINT `ai_evaluations_lifecycle_check` CHECK (`lifecycle` IN ('pending', 'preparing', 'running', 'reviewing', 'completed', 'failed', 'cancelled')),
    CONSTRAINT `ai_evaluations_total_score_check` CHECK (`total_score` IS NULL OR `total_score` >= 0 AND `total_score` <= 100),
    CONSTRAINT `ai_evaluations_created_by_fkey` FOREIGN KEY (`created_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_group_members` (
    `member_id` VARCHAR(191) NOT NULL,
    `ai_group_id` VARCHAR(191) NOT NULL,
    `provider_id` VARCHAR(191) NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`member_id`),
    CONSTRAINT `ai_group_members_ai_group_id_provider_id_key` UNIQUE (`ai_group_id`, `provider_id`),
    CONSTRAINT `ai_group_members_ai_group_id_fkey` FOREIGN KEY (`ai_group_id`) REFERENCES `ai_groups` (`ai_group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_group_role_profiles` (
    `ai_group_id` VARCHAR(191) NOT NULL,
    `type_key` VARCHAR(64) NOT NULL,
    `position` INT NOT NULL,
    `instruction_kind` VARCHAR(16) NOT NULL,
    `instruction_provider_id` LONGTEXT,
    `instruction_provider_name` LONGTEXT,
    `execution_kind` VARCHAR(16) NOT NULL,
    `execution_provider_id` LONGTEXT,
    `execution_provider_name` LONGTEXT,
    `review_kind` VARCHAR(16) NOT NULL,
    `review_provider_id` LONGTEXT,
    `review_provider_name` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `review_count` INT,
    PRIMARY KEY (`ai_group_id`, `type_key`),
    CONSTRAINT `ai_group_role_profiles_check` CHECK (`type_key` = 'common' AND `position` = 0 OR `type_key` <> 'common' AND `position` > 0),
    CONSTRAINT `ai_group_role_profiles_check1` CHECK ((`type_key` = 'common' AND `instruction_kind` IN ('unset', 'not_used', 'assigned') OR `type_key` <> 'common' AND `instruction_kind` IN ('inherit', 'not_used', 'assigned')) AND (`instruction_kind` = 'assigned' AND `instruction_provider_id` IS NOT NULL AND `instruction_provider_id` <> '' OR `instruction_kind` <> 'assigned' AND `instruction_provider_id` IS NULL AND `instruction_provider_name` IS NULL)),
    CONSTRAINT `ai_group_role_profiles_check2` CHECK ((`type_key` = 'common' AND `execution_kind` IN ('unset', 'not_used', 'assigned') OR `type_key` <> 'common' AND `execution_kind` IN ('inherit', 'not_used', 'assigned')) AND (`execution_kind` = 'assigned' AND `execution_provider_id` IS NOT NULL AND `execution_provider_id` <> '' OR `execution_kind` <> 'assigned' AND `execution_provider_id` IS NULL AND `execution_provider_name` IS NULL)),
    CONSTRAINT `ai_group_role_profiles_check3` CHECK ((`type_key` = 'common' AND `review_kind` IN ('unset', 'not_used', 'assigned') OR `type_key` <> 'common' AND `review_kind` IN ('inherit', 'not_used', 'assigned')) AND (`review_kind` = 'assigned' AND `review_provider_id` IS NOT NULL AND `review_provider_id` <> '' OR `review_kind` <> 'assigned' AND `review_provider_id` IS NULL AND `review_provider_name` IS NULL)),
    CONSTRAINT `ai_group_role_profiles_position_check` CHECK (`position` >= 0),
    CONSTRAINT `ai_group_role_profiles_type_key_check` CHECK (`type_key` <> ''),
    CONSTRAINT `ai_group_role_profiles_ai_group_id_fkey` FOREIGN KEY (`ai_group_id`) REFERENCES `ai_groups` (`ai_group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_group_roles` (
    `role_id` VARCHAR(191) NOT NULL,
    `ai_group_id` VARCHAR(191) NOT NULL,
    `name` LONGTEXT NOT NULL,
    `name_key` LONGTEXT NOT NULL,
    `name_key_hash` CHAR(64) NOT NULL,
    `description` LONGTEXT,
    `position` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `criteria` LONGTEXT,
    PRIMARY KEY (`role_id`),
    CONSTRAINT `ai_group_roles_ai_group_id_name_key_hash_key` UNIQUE (`ai_group_id`, `name_key_hash`),
    CONSTRAINT `ai_group_roles_name_key_hash_check` CHECK (CHAR_LENGTH(`name_key_hash`) = 64),
    CONSTRAINT `ai_group_roles_ai_group_id_fkey` FOREIGN KEY (`ai_group_id`) REFERENCES `ai_groups` (`ai_group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_group_runtime_bindings` (
    `ai_group_id` VARCHAR(191) NOT NULL,
    `slot` VARCHAR(32) NOT NULL,
    `provider_id` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`ai_group_id`, `slot`),
    CONSTRAINT `ai_group_runtime_bindings_slot_check` CHECK (`slot` IN ('work_executor', 'reviewer', 'reworker')),
    CONSTRAINT `ai_group_runtime_bindings_ai_group_id_fkey` FOREIGN KEY (`ai_group_id`) REFERENCES `ai_groups` (`ai_group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `auth_sessions` (
    `session_id` VARCHAR(191) NOT NULL,
    `user_id` VARCHAR(191) NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `last_used_at` LONGTEXT NOT NULL,
    `device_label` LONGTEXT,
    `ip_display` LONGTEXT,
    `revoked_at` LONGTEXT,
    `revoke_reason` LONGTEXT,
    PRIMARY KEY (`session_id`),
    KEY `idx_auth_sessions_user` (`user_id`, `revoked_at`(191)),
    CONSTRAINT `auth_sessions_revoke_reason_check` CHECK (`revoke_reason` IN ('logout', 'remote', 'revoke_others', 'password_change', 'reuse_detected', 'admin')),
    CONSTRAINT `auth_sessions_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `backup_codes` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `user_id` VARCHAR(191) NOT NULL,
    `code` LONGTEXT NOT NULL,
    `used_at` LONGTEXT,
    `created_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_backup_codes_user` (`user_id`),
    CONSTRAINT `backup_codes_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `commit_reflection_files` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `reflection_id` INT NOT NULL,
    `path` LONGTEXT NOT NULL,
    `path_b64` LONGTEXT NOT NULL,
    `change_type` LONGTEXT NOT NULL,
    `before_sha256` LONGTEXT,
    `before_size` BIGINT,
    `after_sha256` LONGTEXT,
    `after_size` BIGINT,
    `is_binary` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_commit_reflection_files_reflection` (`reflection_id`),
    CONSTRAINT `commit_reflection_files_change_type_check` CHECK (`change_type` IN ('M', 'A', 'D')),
    CONSTRAINT `commit_reflection_files_reflection_id_fkey` FOREIGN KEY (`reflection_id`) REFERENCES `commit_reflections` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `gate_archive_checkpoints` (
    `archive_id` VARCHAR(64) NOT NULL,
    `decision_id` VARCHAR(40) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `run_id` LONGTEXT NOT NULL,
    `node_key` LONGTEXT NOT NULL,
    `attempt_id` LONGTEXT NOT NULL,
    `source_sha` LONGTEXT NOT NULL,
    `applied_sha` LONGTEXT,
    `ref_name` VARCHAR(255) NOT NULL,
    `applied_ref` LONGTEXT,
    `restore_info` LONGTEXT,
    `preserved_at` VARCHAR(40) NOT NULL,
    `last_restored_at` LONGTEXT,
    PRIMARY KEY (`archive_id`),
    UNIQUE KEY `idx_gate_archive_decision` (`decision_id`),
    KEY `idx_gate_archive_group` (`group_id`, `preserved_at`),
    UNIQUE KEY `idx_gate_archive_ref` (`ref_name`),
    CONSTRAINT `gate_archive_checkpoints_decision_id_fkey` FOREIGN KEY (`decision_id`) REFERENCES `gate_decisions` (`decision_id`) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `gate_decision_effects` (
    `decision_id` VARCHAR(40) NOT NULL,
    `phase` VARCHAR(40) NOT NULL,
    `status` LONGTEXT NOT NULL,
    `target_ref` LONGTEXT,
    `sha_before` LONGTEXT,
    `sha_after` LONGTEXT,
    `evidence_json` LONGTEXT,
    `archive_id` LONGTEXT,
    `error_code` LONGTEXT,
    `recovery_state` LONGTEXT DEFAULT 'none' NOT NULL,
    `recovery_ref` LONGTEXT,
    `attempt_count` INT DEFAULT 0 NOT NULL,
    `evidence_version` INT DEFAULT 1 NOT NULL,
    `reviewed_evidence_version` INT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`decision_id`, `phase`),
    CONSTRAINT `gate_decision_effects_attempt_count_check` CHECK (`attempt_count` >= 0),
    CONSTRAINT `gate_decision_effects_evidence_version_check` CHECK (`evidence_version` >= 1),
    CONSTRAINT `gate_decision_effects_recovery_state_check` CHECK (`recovery_state` IN ('none', 'required', 'confirmed', 'unknown', 'abandoned')),
    CONSTRAINT `gate_decision_effects_status_check` CHECK (`status` IN ('pending', 'succeeded', 'failed', 'unknown', 'skipped')),
    CONSTRAINT `gate_decision_effects_decision_id_fkey` FOREIGN KEY (`decision_id`) REFERENCES `gate_decisions` (`decision_id`) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `projects` (
    `project_id` VARCHAR(191) NOT NULL,
    `project_name` VARCHAR(191) NOT NULL,
    `description` LONGTEXT,
    `is_active` INT DEFAULT 1 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `color` LONGTEXT,
    `source_path` LONGTEXT,
    `workspace_id` VARCHAR(191),
    PRIMARY KEY (`project_id`),
    KEY `idx_projects_active` (`is_active`),
    KEY `idx_projects_workspace` (`workspace_id`),
    UNIQUE KEY `ux_projects_project_name` (`project_name`),
    CONSTRAINT `projects_workspace_id_fkey` FOREIGN KEY (`workspace_id`) REFERENCES `workspaces` (`workspace_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `refresh_tokens` (
    `jti` VARCHAR(191) NOT NULL,
    `user_id` VARCHAR(191) NOT NULL,
    `issued_at` LONGTEXT NOT NULL,
    `expires_at` VARCHAR(191) NOT NULL,
    `revoked_at` LONGTEXT,
    `replaced_by` VARCHAR(191),
    `session_id` VARCHAR(191),
    PRIMARY KEY (`jti`),
    KEY `idx_refresh_tokens_expires` (`expires_at`),
    KEY `idx_refresh_tokens_session` (`session_id`),
    KEY `idx_refresh_tokens_user` (`user_id`),
    CONSTRAINT `refresh_tokens_replaced_by_fkey` FOREIGN KEY (`replaced_by`) REFERENCES `refresh_tokens` (`jti`),
    CONSTRAINT `refresh_tokens_session_id_fkey` FOREIGN KEY (`session_id`) REFERENCES `auth_sessions` (`session_id`) ON DELETE SET NULL,
    CONSTRAINT `refresh_tokens_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `role_permissions` (
    `role_id` VARCHAR(191) NOT NULL,
    `permission_id` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`role_id`, `permission_id`),
    KEY `idx_role_permissions_permission` (`permission_id`),
    CONSTRAINT `role_permissions_permission_id_fkey` FOREIGN KEY (`permission_id`) REFERENCES `permissions` (`permission_id`) ON DELETE CASCADE,
    CONSTRAINT `role_permissions_role_id_fkey` FOREIGN KEY (`role_id`) REFERENCES `roles` (`role_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `system_settings` (
    `setting_key` VARCHAR(191) NOT NULL,
    `setting_value` LONGTEXT,
    `value_type` LONGTEXT DEFAULT 'string' NOT NULL,
    `description` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` VARCHAR(191),
    PRIMARY KEY (`setting_key`),
    CONSTRAINT `system_settings_value_type_check` CHECK (`value_type` IN ('string', 'integer', 'boolean', 'json')),
    CONSTRAINT `system_settings_updated_by_fkey` FOREIGN KEY (`updated_by`) REFERENCES `users` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `teams` (
    `team_id` VARCHAR(191) NOT NULL,
    `name` VARCHAR(191) NOT NULL,
    `created_by` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `is_active` INT DEFAULT 1 NOT NULL,
    PRIMARY KEY (`team_id`),
    UNIQUE KEY `ux_teams_name` (`name`),
    CONSTRAINT `teams_created_by_fkey` FOREIGN KEY (`created_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_cases` (
    `case_id` VARCHAR(64) NOT NULL,
    `scenario_id` VARCHAR(64) NOT NULL,
    `case_label` VARCHAR(191) NOT NULL,
    `order_no` INT DEFAULT 0 NOT NULL,
    `title` LONGTEXT DEFAULT '' NOT NULL,
    `category` LONGTEXT,
    `content` LONGTEXT,
    `case_procedure` LONGTEXT,
    `expected` LONGTEXT,
    `check_method` LONGTEXT NOT NULL,
    `checker` LONGTEXT,
    `run_command` LONGTEXT,
    `run_cwd` LONGTEXT,
    `automation_ref` LONGTEXT,
    `timeout_sec` INT,
    `input` LONGTEXT,
    `check_points` LONGTEXT,
    `test_assets` LONGTEXT,
    `required` INT DEFAULT 1 NOT NULL,
    `definition_version` INT DEFAULT 1 NOT NULL,
    `state` LONGTEXT DEFAULT 'active' NOT NULL,
    `removed_at` LONGTEXT,
    `removed_by` LONGTEXT,
    `created_by` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`case_id`),
    UNIQUE KEY `uq_test_cases_label` (`scenario_id`, `case_label`),
    CONSTRAINT `test_cases_check_method_check` CHECK (`check_method` IN ('code', 'manual')),
    CONSTRAINT `test_cases_checker_check` CHECK (`checker` IN ('ai', 'human', 'external')),
    CONSTRAINT `test_cases_definition_version_check` CHECK (`definition_version` >= 1),
    CONSTRAINT `test_cases_required_check` CHECK (`required` IN (0, 1)),
    CONSTRAINT `test_cases_state_check` CHECK (`state` IN ('active', 'removed')),
    CONSTRAINT `test_cases_scenario_id_fkey` FOREIGN KEY (`scenario_id`) REFERENCES `test_scenarios` (`scenario_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_scenario_approvals` (
    `snapshot_id` VARCHAR(64) NOT NULL,
    `scenario_id` VARCHAR(64) NOT NULL,
    `change_seq` INT NOT NULL,
    `approval_kind` LONGTEXT NOT NULL,
    `cases` LONGTEXT NOT NULL,
    `approved_by` LONGTEXT,
    `approved_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`snapshot_id`),
    KEY `idx_test_scenario_approvals_scenario` (`scenario_id`, `approved_at`),
    CONSTRAINT `test_scenario_approvals_approval_kind_check` CHECK (`approval_kind` IN ('review_pass', 'review_exhausted_continue', 'no_review', 'human', 'migrated')),
    CONSTRAINT `test_scenario_approvals_change_seq_check` CHECK (`change_seq` >= 0),
    CONSTRAINT `test_scenario_approvals_scenario_id_fkey` FOREIGN KEY (`scenario_id`) REFERENCES `test_scenarios` (`scenario_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_scenario_requests` (
    `scenario_id` VARCHAR(64) NOT NULL,
    `operation` VARCHAR(16) NOT NULL,
    `idempotency_key` VARCHAR(191) NOT NULL,
    `request_sha256` LONGTEXT NOT NULL,
    `result` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`scenario_id`, `operation`, `idempotency_key`),
    CONSTRAINT `test_scenario_requests_operation_check` CHECK (`operation` IN ('cases', 'runs', 'result', 'evidence')),
    CONSTRAINT `test_scenario_requests_scenario_id_fkey` FOREIGN KEY (`scenario_id`) REFERENCES `test_scenarios` (`scenario_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `token_blacklist` (
    `jti` VARCHAR(191) NOT NULL,
    `user_id` VARCHAR(191) NOT NULL,
    `revoked_at` LONGTEXT NOT NULL,
    `expires_at` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`jti`),
    KEY `idx_token_blacklist_expires` (`expires_at`),
    KEY `idx_token_blacklist_user` (`user_id`),
    CONSTRAINT `token_blacklist_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_ai_preferences` (
    `user_id` VARCHAR(191) NOT NULL,
    `title_provider` VARCHAR(191) DEFAULT 'auto' NOT NULL,
    `repeat_count_max` INT,
    `updated_at` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_ai_preferences_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_ai_role_defaults` (
    `user_id` VARCHAR(191) NOT NULL,
    `instruction_kind` LONGTEXT NOT NULL,
    `instruction_provider_id` LONGTEXT,
    `instruction_provider_name` LONGTEXT,
    `execution_kind` LONGTEXT NOT NULL,
    `execution_provider_id` LONGTEXT,
    `execution_provider_name` LONGTEXT,
    `review_kind` LONGTEXT NOT NULL,
    `review_provider_id` LONGTEXT,
    `review_provider_name` LONGTEXT,
    `setup_completed_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_ai_role_defaults_check` CHECK (`instruction_kind` = 'assigned' AND `instruction_provider_id` IS NOT NULL AND TRIM(`instruction_provider_id`) <> '' OR `instruction_kind` = 'not_used' AND `instruction_provider_id` IS NULL AND `instruction_provider_name` IS NULL),
    CONSTRAINT `user_ai_role_defaults_check1` CHECK (`execution_kind` = 'assigned' AND `execution_provider_id` IS NOT NULL AND TRIM(`execution_provider_id`) <> '' OR `execution_kind` = 'not_used' AND `execution_provider_id` IS NULL AND `execution_provider_name` IS NULL),
    CONSTRAINT `user_ai_role_defaults_check2` CHECK (`review_kind` = 'assigned' AND `review_provider_id` IS NOT NULL AND TRIM(`review_provider_id`) <> '' OR `review_kind` = 'not_used' AND `review_provider_id` IS NULL AND `review_provider_name` IS NULL),
    CONSTRAINT `user_ai_role_defaults_execution_kind_check` CHECK (`execution_kind` IN ('assigned', 'not_used')),
    CONSTRAINT `user_ai_role_defaults_instruction_kind_check` CHECK (`instruction_kind` IN ('assigned', 'not_used')),
    CONSTRAINT `user_ai_role_defaults_review_kind_check` CHECK (`review_kind` IN ('assigned', 'not_used')),
    CONSTRAINT `user_ai_role_defaults_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_canvas_width` (
    `user_id` VARCHAR(191) NOT NULL,
    `width` DOUBLE NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_canvas_width_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_card_layout` (
    `user_id` VARCHAR(191) NOT NULL,
    `preference` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_card_layout_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_card_run_defaults` (
    `user_id` VARCHAR(191) NOT NULL,
    `time_limit_sec` INT,
    `verify_run_sec` INT,
    `ai_judge_run_sec` INT,
    `code_case_timeout_sec` INT,
    `updated_at` VARCHAR(64) NOT NULL,
    `verify_max_runs` INT,
    `ai_judge_runs` INT,
    `restart` INT,
    `review_count` INT,
    `after_review_exhausted_run` VARCHAR(16),
    `after_review_exhausted_test` VARCHAR(16),
    `review_count_test` INT,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_card_run_defaults_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_chat_command_policy` (
    `user_id` VARCHAR(191) NOT NULL,
    `command_policy` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_chat_command_policy_command_policy_check` CHECK (`command_policy` IN ('always_approve', 'user_approval', 'reject')),
    CONSTRAINT `user_chat_command_policy_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_chat_execution_limits` (
    `user_id` VARCHAR(191) NOT NULL,
    `timeout_seconds` INT,
    `command_timeout_seconds` INT,
    `card_followup_limit` INT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_chat_execution_limits_card_followup_limit_check` CHECK (`card_followup_limit` >= 0 AND `card_followup_limit` <= 10),
    CONSTRAINT `user_chat_execution_limits_command_timeout_seconds_check` CHECK (`command_timeout_seconds` >= 0 AND `command_timeout_seconds` <= 1800),
    CONSTRAINT `user_chat_execution_limits_timeout_seconds_check` CHECK (`timeout_seconds` >= 60 AND `timeout_seconds` <= 604800),
    CONSTRAINT `user_chat_execution_limits_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_chat_settings` (
    `user_id` VARCHAR(191) NOT NULL,
    `send_action` LONGTEXT NOT NULL,
    `context_mode` LONGTEXT NOT NULL,
    `context_turns` INT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `checkpoint_max_turns` INT DEFAULT 10 NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_chat_settings_context_mode_check` CHECK (`context_mode` IN ('recent', 'all', 'checkpoint', 'checkpoint_recent')),
    CONSTRAINT `user_chat_settings_context_turns_check` CHECK (`context_turns` >= 1),
    CONSTRAINT `user_chat_settings_send_action_check` CHECK (`send_action` IN ('copy_mention', 'invoke_ai', 'none')),
    CONSTRAINT `user_chat_settings_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_designer_font_scale` (
    `user_id` VARCHAR(191) NOT NULL,
    `scale_all` INT NOT NULL,
    `scale_chat` INT NOT NULL,
    `scale_document` INT NOT NULL,
    `scale_panel` INT NOT NULL,
    `scale_code` INT NOT NULL,
    `scale_terminal` INT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_designer_font_scale_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_designer_layout` (
    `user_id` VARCHAR(191) NOT NULL,
    `left_width` INT NOT NULL,
    `right_width` INT NOT NULL,
    `bottom_height` INT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_designer_layout_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_designer_theme` (
    `user_id` VARCHAR(191) NOT NULL,
    `taskbar_style` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_designer_theme_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_designer_view` (
    `user_id` VARCHAR(191) NOT NULL,
    `hide_project` INT NOT NULL,
    `hide_file` INT NOT NULL,
    `hide_palette` INT NOT NULL,
    `hide_conversation` INT NOT NULL,
    `hide_git` INT NOT NULL,
    `start_density` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `right_tab_order` LONGTEXT DEFAULT 'conversation,palette,git,file' NOT NULL,
    `right_tab_floating` LONGTEXT DEFAULT 'file' NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_designer_view_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_policy_sections` (
    `user_id` VARCHAR(191) NOT NULL,
    `section` VARCHAR(32) NOT NULL,
    `body` LONGTEXT NOT NULL,
    `enabled` INT,
    `provider_id` LONGTEXT,
    `updated_at` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`user_id`, `section`),
    CONSTRAINT `user_policy_sections_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_project_roles` (
    `user_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `role_id` VARCHAR(191) NOT NULL,
    `granted_at` LONGTEXT NOT NULL,
    `granted_by` VARCHAR(191),
    PRIMARY KEY (`user_id`, `project_id`),
    KEY `idx_upr_role` (`role_id`),
    UNIQUE KEY `ux_upr_user_project` (`user_id`, `project_id`),
    CONSTRAINT `user_project_roles_granted_by_fkey` FOREIGN KEY (`granted_by`) REFERENCES `users` (`user_id`),
    CONSTRAINT `user_project_roles_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE,
    CONSTRAINT `user_project_roles_role_id_fkey` FOREIGN KEY (`role_id`) REFERENCES `roles` (`role_id`) ON DELETE CASCADE,
    CONSTRAINT `user_project_roles_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_question_policies` (
    `user_id` VARCHAR(191) NOT NULL,
    `body` LONGTEXT NOT NULL,
    `updated_at` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_question_policies_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_quick_messages` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `user_id` VARCHAR(191) NOT NULL,
    `title` LONGTEXT NOT NULL,
    `message` LONGTEXT NOT NULL,
    `kind` LONGTEXT NOT NULL,
    `sort_order` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_user_quick_messages_user` (`user_id`),
    CONSTRAINT `user_quick_messages_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_ui_settings` (
    `user_id` VARCHAR(191) NOT NULL,
    `ai_finished_card_retention_minutes` INT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_ui_settings_ai_finished_card_retention_minutes_check` CHECK (`ai_finished_card_retention_minutes` IN (-1, 0, 30, 60, 120, 180, 360, 720, 1440)),
    CONSTRAINT `user_ui_settings_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_voice_settings` (
    `user_id` VARCHAR(191) NOT NULL,
    `voice_action` LONGTEXT NOT NULL,
    `voice_service` LONGTEXT NOT NULL,
    `voice_model` LONGTEXT NOT NULL,
    `voice_realtime` INT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_voice_settings_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workspace_ai_allowlist` (
    `workspace_id` VARCHAR(191) NOT NULL,
    `resource_type` VARCHAR(16) NOT NULL,
    `resource_id` VARCHAR(191) NOT NULL,
    `status` LONGTEXT DEFAULT 'approved' NOT NULL,
    `source` LONGTEXT DEFAULT 'admin' NOT NULL,
    `requested_by` VARCHAR(191),
    `decided_by` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`workspace_id`, `resource_type`, `resource_id`),
    CONSTRAINT `workspace_ai_allowlist_resource_type_check` CHECK (`resource_type` IN ('provider', 'agent')),
    CONSTRAINT `workspace_ai_allowlist_source_check` CHECK (`source` IN ('admin', 'request')),
    CONSTRAINT `workspace_ai_allowlist_status_check` CHECK (`status` IN ('pending', 'approved', 'rejected', 'revoked')),
    CONSTRAINT `workspace_ai_allowlist_decided_by_fkey` FOREIGN KEY (`decided_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `workspace_ai_allowlist_requested_by_fkey` FOREIGN KEY (`requested_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `workspace_ai_allowlist_workspace_id_fkey` FOREIGN KEY (`workspace_id`) REFERENCES `workspaces` (`workspace_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workspace_members` (
    `workspace_id` VARCHAR(191) NOT NULL,
    `user_id` VARCHAR(191) NOT NULL,
    `role` LONGTEXT NOT NULL,
    `added_by` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`workspace_id`, `user_id`),
    KEY `idx_workspace_members_user` (`user_id`),
    CONSTRAINT `workspace_members_role_check` CHECK (`role` IN ('owner', 'admin', 'member')),
    CONSTRAINT `workspace_members_added_by_fkey` FOREIGN KEY (`added_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `workspace_members_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE,
    CONSTRAINT `workspace_members_workspace_id_fkey` FOREIGN KEY (`workspace_id`) REFERENCES `workspaces` (`workspace_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workspace_project_access` (
    `project_id` VARCHAR(191) NOT NULL,
    `user_id` VARCHAR(191) NOT NULL,
    `workspace_id` VARCHAR(191) NOT NULL,
    `access` LONGTEXT NOT NULL,
    `updated_by` VARCHAR(191),
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`project_id`, `user_id`),
    KEY `idx_workspace_project_access_ws` (`workspace_id`, `user_id`),
    CONSTRAINT `workspace_project_access_access_check` CHECK (`access` IN ('admin', 'dev', 'review', 'none')),
    CONSTRAINT `workspace_project_access_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE,
    CONSTRAINT `workspace_project_access_updated_by_fkey` FOREIGN KEY (`updated_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `workspace_project_access_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE,
    CONSTRAINT `workspace_project_access_workspace_id_fkey` FOREIGN KEY (`workspace_id`) REFERENCES `workspaces` (`workspace_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workspace_teams` (
    `workspace_id` VARCHAR(191) NOT NULL,
    `team_id` VARCHAR(191) NOT NULL,
    `role` LONGTEXT DEFAULT 'member' NOT NULL,
    `added_by` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`workspace_id`, `team_id`),
    KEY `idx_workspace_teams_team` (`team_id`),
    CONSTRAINT `workspace_teams_role_check` CHECK (`role` IN ('admin', 'member')),
    CONSTRAINT `workspace_teams_added_by_fkey` FOREIGN KEY (`added_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `workspace_teams_team_id_fkey` FOREIGN KEY (`team_id`) REFERENCES `teams` (`team_id`) ON DELETE CASCADE,
    CONSTRAINT `workspace_teams_workspace_id_fkey` FOREIGN KEY (`workspace_id`) REFERENCES `workspaces` (`workspace_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `agent_credentials` (
    `credential_id` VARCHAR(191) NOT NULL,
    `agent_id` VARCHAR(64) NOT NULL,
    `credential_digest` CHAR(64) NOT NULL,
    `pepper_id` LONGTEXT NOT NULL,
    `issued_at` LONGTEXT NOT NULL,
    `revoked_at` LONGTEXT,
    `last_heartbeat_at` LONGTEXT,
    `_g_uq_agent_credentials_active` VARCHAR(64) GENERATED ALWAYS AS (IF(`revoked_at` IS NULL, `agent_id`, NULL)) STORED INVISIBLE,
    PRIMARY KEY (`credential_id`),
    CONSTRAINT `agent_credentials_credential_digest_key` UNIQUE (`credential_digest`),
    KEY `idx_agent_credentials_agent` (`agent_id`),
    UNIQUE KEY `uq_agent_credentials_active` (`_g_uq_agent_credentials_active`),
    CONSTRAINT `agent_credentials_check` CHECK (`revoked_at` IS NULL OR `revoked_at` >= `issued_at`),
    CONSTRAINT `agent_credentials_credential_digest_check` CHECK (`credential_digest` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `agent_credentials_agent_id_fkey` FOREIGN KEY (`agent_id`) REFERENCES `agents` (`agent_id`) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `agent_enrollments` (
    `enrollment_id` VARCHAR(191) NOT NULL,
    `agent_id` VARCHAR(64) NOT NULL,
    `token_digest` CHAR(64) NOT NULL,
    `pepper_id` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `expires_at` LONGTEXT NOT NULL,
    `consumed_at` LONGTEXT,
    `revoked_at` LONGTEXT,
    `_g_uq_agent_enrollments_pending` VARCHAR(64) GENERATED ALWAYS AS (IF(`consumed_at` IS NULL AND `revoked_at` IS NULL, `agent_id`, NULL)) STORED INVISIBLE,
    PRIMARY KEY (`enrollment_id`),
    CONSTRAINT `agent_enrollments_token_digest_key` UNIQUE (`token_digest`),
    KEY `idx_agent_enrollments_agent` (`agent_id`),
    UNIQUE KEY `uq_agent_enrollments_pending` (`_g_uq_agent_enrollments_pending`),
    CONSTRAINT `agent_enrollments_check` CHECK (`expires_at` > `created_at`),
    CONSTRAINT `agent_enrollments_check1` CHECK (`consumed_at` IS NULL OR `revoked_at` IS NULL),
    CONSTRAINT `agent_enrollments_token_digest_check` CHECK (`token_digest` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `agent_enrollments_agent_id_fkey` FOREIGN KEY (`agent_id`) REFERENCES `agents` (`agent_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_evaluation_runs` (
    `evaluation_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `project_run_seq` BIGINT NOT NULL,
    `provider_id` VARCHAR(191) NOT NULL,
    `provider_name_snapshot` LONGTEXT,
    `subject_fingerprint` CHAR(64) NOT NULL,
    `subject_fingerprint_version` INT DEFAULT 1 NOT NULL,
    `active_dedupe_key` CHAR(64),
    `lifecycle` LONGTEXT NOT NULL,
    `verdict` LONGTEXT,
    `reason_code` LONGTEXT,
    `diagnostic_summary` LONGTEXT,
    `created_by` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `started_at` LONGTEXT,
    `finished_at` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`evaluation_id`),
    CONSTRAINT `ai_evaluation_runs_active_dedupe_key_key` UNIQUE (`active_dedupe_key`),
    CONSTRAINT `ai_evaluation_runs_project_id_project_run_seq_key` UNIQUE (`project_id`, `project_run_seq`),
    KEY `idx_ai_evaluation_current` (`project_id`, `provider_id`, `subject_fingerprint_version`, `subject_fingerprint`, `project_run_seq` DESC),
    KEY `idx_ai_evaluation_project_history` (`project_id`, `project_run_seq` DESC),
    KEY `idx_ai_evaluation_provider_history` (`project_id`, `provider_id`, `project_run_seq` DESC),
    CONSTRAINT `ai_evaluation_runs_active_dedupe_key_check` CHECK (`active_dedupe_key` IS NULL OR CHAR_LENGTH(`active_dedupe_key`) = 64),
    CONSTRAINT `ai_evaluation_runs_lifecycle_check` CHECK (`lifecycle` IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
    CONSTRAINT `ai_evaluation_runs_project_run_seq_check` CHECK (`project_run_seq` > 0),
    CONSTRAINT `ai_evaluation_runs_subject_fingerprint_check` CHECK (CHAR_LENGTH(`subject_fingerprint`) = 64),
    CONSTRAINT `ai_evaluation_runs_subject_fingerprint_version_check` CHECK (`subject_fingerprint_version` > 0),
    CONSTRAINT `ai_evaluation_runs_verdict_check` CHECK (`verdict` IS NULL OR `verdict` IN ('suitable', 'unsuitable')),
    CONSTRAINT `ai_evaluation_runs_created_by_fkey` FOREIGN KEY (`created_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `ai_evaluation_runs_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_evaluation_scores` (
    `evaluation_id` VARCHAR(191) NOT NULL,
    `criterion_key` VARCHAR(64) NOT NULL,
    `position` INT NOT NULL,
    `criterion_description` LONGTEXT,
    `score` INT,
    `rationale` LONGTEXT,
    PRIMARY KEY (`evaluation_id`, `criterion_key`),
    CONSTRAINT `ai_evaluation_scores_score_check` CHECK (`score` IS NULL OR `score` >= 0 AND `score` <= 100),
    CONSTRAINT `ai_evaluation_scores_evaluation_id_fkey` FOREIGN KEY (`evaluation_id`) REFERENCES `ai_evaluations` (`evaluation_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_group_member_roles` (
    `member_id` VARCHAR(191) NOT NULL,
    `role_id` VARCHAR(191) NOT NULL,
    `ai_group_id` VARCHAR(191) NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`member_id`, `role_id`),
    KEY `idx_ai_group_member_roles_group` (`ai_group_id`),
    CONSTRAINT `ai_group_member_roles_ai_group_id_fkey` FOREIGN KEY (`ai_group_id`) REFERENCES `ai_groups` (`ai_group_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_group_member_roles_member_id_fkey` FOREIGN KEY (`member_id`) REFERENCES `ai_group_members` (`member_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_group_member_roles_role_id_fkey` FOREIGN KEY (`role_id`) REFERENCES `ai_group_roles` (`role_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_providers` (
    `provider_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191),
    `name` VARCHAR(512) NOT NULL,
    `exec_type` LONGTEXT NOT NULL,
    `kind` LONGTEXT NOT NULL,
    `enabled` INT DEFAULT 1 NOT NULL,
    `cli_command` LONGTEXT,
    `api_base_url` LONGTEXT,
    `api_model` LONGTEXT,
    `api_key` LONGTEXT,
    `sort_order` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `owner_scope` VARCHAR(10) DEFAULT 'system' NOT NULL,
    `owner_user_id` VARCHAR(191),
    `project_access` LONGTEXT DEFAULT 'all' NOT NULL,
    `exec_location` LONGTEXT DEFAULT 'local' NOT NULL,
    `deleted_at` LONGTEXT,
    `target_agent_id` VARCHAR(64),
    `_g_ux_ai_providers_system_name` VARCHAR(512) GENERATED ALWAYS AS (IF(`owner_scope` = 'system' AND `deleted_at` IS NULL, `name`, NULL)) STORED INVISIBLE,
    `_g_ux_ai_providers_user_name` VARCHAR(191) GENERATED ALWAYS AS (IF(`owner_scope` = 'user' AND `deleted_at` IS NULL, `owner_user_id`, NULL)) STORED INVISIBLE,
    PRIMARY KEY (`provider_id`),
    KEY `idx_ai_providers_owner` (`owner_scope`, `owner_user_id`),
    KEY `idx_ai_providers_project` (`project_id`),
    KEY `idx_ai_providers_target_agent` (`target_agent_id`),
    UNIQUE KEY `ux_ai_providers_system_name` (`_g_ux_ai_providers_system_name`),
    UNIQUE KEY `ux_ai_providers_user_name` (`_g_ux_ai_providers_user_name`, `name`),
    CONSTRAINT `ai_providers_exec_location_check` CHECK (`exec_location` IN ('local', 'remote')),
    CONSTRAINT `ai_providers_exec_type_check` CHECK (`exec_type` IN ('cli', 'api')),
    CONSTRAINT `ai_providers_owner_scope_check` CHECK (`owner_scope` IN ('system', 'user')),
    CONSTRAINT `ai_providers_project_access_check` CHECK (`project_access` IN ('all', 'listed')),
    CONSTRAINT `ai_providers_owner_user_id_fkey` FOREIGN KEY (`owner_user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_providers_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_providers_target_agent_id_fkey` FOREIGN KEY (`target_agent_id`) REFERENCES `agents` (`agent_id`) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_type_templates` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `project_id` VARCHAR(191),
    `type_code` VARCHAR(191) NOT NULL,
    `template_path` LONGTEXT,
    `is_active` INT DEFAULT 1 NOT NULL,
    `uploaded_by` VARCHAR(191),
    `uploaded_at` LONGTEXT NOT NULL,
    `_g_uq_dtt_global_type` VARCHAR(191) GENERATED ALWAYS AS (IF(`project_id` IS NULL, `type_code`, NULL)) STORED INVISIBLE,
    PRIMARY KEY (`id`),
    CONSTRAINT `document_type_templates__new_project_id_type_code_key` UNIQUE (`project_id`, `type_code`),
    KEY `idx_dtt_project_type` (`project_id`, `type_code`),
    UNIQUE KEY `uq_dtt_global_type` (`_g_uq_dtt_global_type`),
    CONSTRAINT `document_type_templates__new_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE,
    CONSTRAINT `document_type_templates__new_uploaded_by_fkey` FOREIGN KEY (`uploaded_by`) REFERENCES `users` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_types` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `project_id` VARCHAR(191),
    `type_code` VARCHAR(191) NOT NULL,
    `series` VARCHAR(191) NOT NULL,
    `is_system` INT DEFAULT 0 NOT NULL,
    `is_active` INT DEFAULT 1 NOT NULL,
    `sort_order` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `color` LONGTEXT,
    `description` LONGTEXT,
    `type_name` LONGTEXT,
    `_g_ux_doc_types_global` VARCHAR(191) GENERATED ALWAYS AS (IF(`project_id` IS NULL, `series`, NULL)) STORED INVISIBLE,
    PRIMARY KEY (`id`),
    KEY `idx_doc_types_active` (`is_active`),
    KEY `idx_doc_types_project` (`project_id`),
    KEY `idx_doc_types_series` (`series`),
    UNIQUE KEY `ux_doc_types_global` (`_g_ux_doc_types_global`, `type_code`),
    UNIQUE KEY `ux_doc_types_project` (`project_id`, `series`, `type_code`),
    CONSTRAINT `document_types_new_series_check1` CHECK (`series` IN ('general', 'instruction', 'design', 'work', 'action')),
    CONSTRAINT `document_types_new_project_id_fkey1` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `git_project_lock` (
    `project_id` VARCHAR(191) NOT NULL,
    `holder` LONGTEXT NOT NULL,
    `acquired_at` LONGTEXT NOT NULL,
    `owner_instance_id` VARCHAR(37),
    PRIMARY KEY (`project_id`),
    KEY `idx_git_project_lock_owner` (`owner_instance_id`),
    CONSTRAINT `git_project_lock_owner_instance_id_fkey` FOREIGN KEY (`owner_instance_id`) REFERENCES `server_instance` (`instance_id`) ON DELETE SET NULL,
    CONSTRAINT `git_project_lock_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `git_terminal_cleanup_snapshots` (
    `project_id` VARCHAR(128) NOT NULL,
    `last_run_at` VARCHAR(64) NOT NULL,
    `last_run_status` VARCHAR(16) NOT NULL,
    `last_cleaned_count` INT DEFAULT 0 NOT NULL,
    `pending_json` LONGTEXT DEFAULT '[]' NOT NULL,
    PRIMARY KEY (`project_id`),
    CONSTRAINT `git_terminal_cleanup_snapshots_last_run_status_check` CHECK (`last_run_status` IN ('ok', 'partial', 'failed')),
    CONSTRAINT `git_terminal_cleanup_snapshots_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `groups` (
    `group_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `module` VARCHAR(191) DEFAULT '__ALL__' NOT NULL,
    `parent_id` VARCHAR(191),
    `title` LONGTEXT NOT NULL,
    `priority` LONGTEXT,
    `status` VARCHAR(191) DEFAULT 'draft' NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `closed_at` LONGTEXT,
    `deleted_at` VARCHAR(191),
    `work_base_ref` LONGTEXT,
    `graph_execution_limit` INT DEFAULT 4 NOT NULL,
    `archived_at` LONGTEXT,
    `archived_by` LONGTEXT,
    `archive_restored_at` LONGTEXT,
    PRIMARY KEY (`group_id`),
    KEY `idx_groups_deleted` (`deleted_at`),
    KEY `idx_groups_parent` (`parent_id`),
    KEY `idx_groups_project_module` (`project_id`, `module`),
    KEY `idx_groups_status` (`status`),
    CONSTRAINT `groups_graph_execution_limit_check` CHECK (`graph_execution_limit` > 0),
    CONSTRAINT `groups_status_check` CHECK (`status` IN ('draft', 'in_progress', 'clarifying', 'approved', 'closed', 'OPEN', 'CLOSED', 'CANCELLED')),
    CONSTRAINT `groups_parent_id_fkey` FOREIGN KEY (`parent_id`) REFERENCES `groups` (`group_id`),
    CONSTRAINT `groups_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `legacy_admission_gate` (
    `project_id` VARCHAR(191) NOT NULL,
    `legacy_holder` VARCHAR(191),
    `legacy_since` VARCHAR(25),
    `legacy_instance_id` VARCHAR(37),
    `gate_version` INT DEFAULT 0 NOT NULL,
    `updated_at` VARCHAR(25) NOT NULL,
    PRIMARY KEY (`project_id`),
    KEY `idx_gate_legacy_holder` (`legacy_holder`),
    CONSTRAINT `legacy_admission_gate_legacy_instance_id_fkey` FOREIGN KEY (`legacy_instance_id`) REFERENCES `server_instance` (`instance_id`) ON DELETE RESTRICT,
    CONSTRAINT `legacy_admission_gate_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `notification_seen` (
    `user_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `last_seen_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    PRIMARY KEY (`user_id`, `project_id`),
    CONSTRAINT `notification_seen_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `numbering_jobs` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `project_id` VARCHAR(191) NOT NULL,
    `requested_by` VARCHAR(191) NOT NULL,
    `target` LONGTEXT NOT NULL,
    `from_width` INT NOT NULL,
    `to_width` INT NOT NULL,
    `status` VARCHAR(191) DEFAULT 'queued' NOT NULL,
    `affected_count` INT,
    `error_message` LONGTEXT,
    `created_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    `started_at` LONGTEXT,
    `finished_at` LONGTEXT,
    PRIMARY KEY (`id`),
    KEY `idx_numbering_jobs_project_status` (`project_id`, `status`),
    CONSTRAINT `numbering_jobs_status_check` CHECK (`status` IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    CONSTRAINT `numbering_jobs_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`),
    CONSTRAINT `numbering_jobs_requested_by_fkey` FOREIGN KEY (`requested_by`) REFERENCES `users` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `operation_job` (
    `job_id` VARCHAR(30) NOT NULL,
    `kind` VARCHAR(32) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191),
    `target_key` LONGTEXT,
    `request_key` LONGTEXT NOT NULL,
    `request_key_hash` CHAR(64) NOT NULL,
    `request_fingerprint` CHAR(64) NOT NULL,
    `has_freeze_phase` INT DEFAULT 0 NOT NULL,
    `status` VARCHAR(20) NOT NULL,
    `phase` VARCHAR(40),
    `payload` LONGTEXT,
    `evidence` LONGTEXT,
    `freeze_record` LONGTEXT,
    `freeze_completed` INT DEFAULT 0 NOT NULL,
    `frozen_sha` VARCHAR(64),
    `frozen_tree` VARCHAR(64),
    `pin_ref` VARCHAR(80),
    `attempt_count` INT DEFAULT 0 NOT NULL,
    `available_at` VARCHAR(25) NOT NULL,
    `lease_owner` VARCHAR(37),
    `lease_token` VARCHAR(35),
    `lease_until` VARCHAR(25),
    `claimed_from` VARCHAR(20),
    `blocked_domain` VARCHAR(1),
    `blocked_lock_key` VARCHAR(66),
    `blocked_holder` VARCHAR(120),
    `blocked_operation` VARCHAR(32),
    `wait_started_at` VARCHAR(25),
    `last_error_code` VARCHAR(64),
    `retryable` INT,
    `cancel_requested` INT DEFAULT 0 NOT NULL,
    `release_intent` LONGTEXT,
    `reconcile_claimed` INT DEFAULT 0 NOT NULL,
    `reconcile_reason` VARCHAR(20),
    `recovery_since` VARCHAR(25),
    `phase_note` VARCHAR(40),
    `requested_by` LONGTEXT,
    `result` LONGTEXT,
    `created_at` VARCHAR(25) NOT NULL,
    `updated_at` VARCHAR(25) NOT NULL,
    `finished_at` VARCHAR(25),
    `touch_seq` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`job_id`),
    KEY `idx_job_blocked` (`blocked_lock_key`, `status`, `created_at`),
    KEY `idx_job_claim` (`status`, `available_at`, `project_id`, `created_at`),
    KEY `idx_job_group` (`group_id`, `kind`, `status`),
    KEY `idx_job_lease` (`status`, `lease_until`),
    KEY `idx_job_lease_owner` (`lease_owner`),
    UNIQUE KEY `idx_job_request` (`project_id`, `kind`, `request_key_hash`),
    CONSTRAINT `operation_job_blocked_domain_check` CHECK (`blocked_domain` IS NULL OR `blocked_domain` IN ('P', 'G', 'W', 'B', 'R', 'M')),
    CONSTRAINT `operation_job_cancel_requested_check` CHECK (`cancel_requested` IN (0, 1)),
    CONSTRAINT `operation_job_check` CHECK (`freeze_completed` = 0 OR `frozen_sha` IS NOT NULL AND `frozen_tree` IS NOT NULL AND `pin_ref` IS NOT NULL),
    CONSTRAINT `operation_job_freeze_completed_check` CHECK (`freeze_completed` IN (0, 1)),
    CONSTRAINT `operation_job_has_freeze_phase_check` CHECK (`has_freeze_phase` IN (0, 1)),
    CONSTRAINT `operation_job_kind_check` CHECK (`kind` IN ('final_approval_publish', 'branch_merge_publish', 'worktree_provision', 'worktree_cleanup', 'base_publish', 'archive_preserve', 'archive_restore', 'archive_purge', 'project_provision', 'gate_publish', 'gate_cleanup', 'git_execution')),
    CONSTRAINT `operation_job_reconcile_claimed_check` CHECK (`reconcile_claimed` IN (0, 1)),
    CONSTRAINT `operation_job_reconcile_reason_check` CHECK (`reconcile_reason` IS NULL OR `reconcile_reason` IN ('lease_expired', 'owner_dead')),
    CONSTRAINT `operation_job_retryable_check` CHECK (`retryable` IS NULL OR `retryable` IN (0, 1)),
    CONSTRAINT `operation_job_status_check` CHECK (`status` IN ('freezing', 'freeze_wait', 'pending', 'running', 'blocked', 'retry_wait', 'recovery_required', 'succeeded', 'failed', 'cancelled')),
    CONSTRAINT `operation_job_lease_owner_fkey` FOREIGN KEY (`lease_owner`) REFERENCES `server_instance` (`instance_id`) ON DELETE RESTRICT,
    CONSTRAINT `operation_job_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `project_attachment_request_settings` (
    `project_id` VARCHAR(191) NOT NULL,
    `settings_json` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    PRIMARY KEY (`project_id`),
    CONSTRAINT `project_attachment_request_settings_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `project_git_config` (
    `project_id` VARCHAR(191) NOT NULL,
    `repo_url` LONGTEXT NOT NULL,
    `provider` LONGTEXT DEFAULT 'generic' NOT NULL,
    `username` LONGTEXT,
    `secret_enc` LONGTEXT,
    `base_branch` LONGTEXT DEFAULT 'main' NOT NULL,
    `default_finalize_action` LONGTEXT DEFAULT 'wait' NOT NULL,
    `enabled` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `translate_url` LONGTEXT,
    `author_name` LONGTEXT,
    `author_email` LONGTEXT,
    `tr_scope_stage` LONGTEXT DEFAULT 'observe',
    `default_merge_target` LONGTEXT,
    PRIMARY KEY (`project_id`),
    CONSTRAINT `project_git_config_default_finalize_action_check` CHECK (`default_finalize_action` IN ('merge', 'push', 'wait')),
    CONSTRAINT `project_git_config_enabled_check` CHECK (`enabled` IN (0, 1)),
    CONSTRAINT `project_git_config_provider_check` CHECK (`provider` IN ('github', 'gitlab', 'gitea', 'gitbucket', 'generic')),
    CONSTRAINT `project_git_config_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `project_messages` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `project` VARCHAR(191) NOT NULL,
    `doc_type` VARCHAR(191) NOT NULL,
    `message` LONGTEXT NOT NULL,
    `created_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    `updated_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    `message_usage` VARCHAR(16) DEFAULT 'document' NOT NULL,
    `title` VARCHAR(12) DEFAULT '' NOT NULL,
    `kind` VARCHAR(16) DEFAULT 'once' NOT NULL,
    `sort_order` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_project_messages_lookup` (`project`, `doc_type`),
    KEY `idx_project_messages_message_usage_order` (`project`, `message_usage`, `sort_order`, `id`),
    CONSTRAINT `project_messages_project_fkey` FOREIGN KEY (`project`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `project_modules` (
    `module_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `name` VARCHAR(191) NOT NULL,
    `title` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `archived_at` LONGTEXT,
    `archived_by` LONGTEXT,
    PRIMARY KEY (`module_id`),
    CONSTRAINT `project_modules_project_id_name_key` UNIQUE (`project_id`, `name`),
    KEY `idx_project_modules_project` (`project_id`),
    CONSTRAINT `project_modules_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `project_settings` (
    `project_id` VARCHAR(191) NOT NULL,
    `group_structure` INT DEFAULT 2 NOT NULL,
    `digits_group` INT DEFAULT 4 NOT NULL,
    `digits_sub_group` INT DEFAULT 3 NOT NULL,
    `digits_type` INT DEFAULT 4 NOT NULL,
    `storage_root_override` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    `branch` LONGTEXT DEFAULT 'main' NOT NULL,
    `source_mode_override` LONGTEXT,
    `ai_mode` LONGTEXT,
    `ai_default_provider_id` LONGTEXT,
    `tr_self_check_enabled` INT DEFAULT 1 NOT NULL,
    PRIMARY KEY (`project_id`),
    CONSTRAINT `project_settings_group_structure_check` CHECK (`group_structure` IN (1, 2, 3, 4)),
    CONSTRAINT `project_settings_tr_self_check_enabled_check` CHECK (`tr_self_check_enabled` IN (0, 1)),
    CONSTRAINT `project_settings_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `project_test_commands` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `project` VARCHAR(191) NOT NULL,
    `command` VARCHAR(500) NOT NULL,
    `description` LONGTEXT DEFAULT '' NOT NULL,
    `origin` LONGTEXT DEFAULT 'manual' NOT NULL,
    `status` VARCHAR(16) DEFAULT 'active' NOT NULL,
    `last_success_at` LONGTEXT,
    `created_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    `updated_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    `verified_os` LONGTEXT,
    PRIMARY KEY (`id`),
    CONSTRAINT `project_test_commands_project_command_key` UNIQUE (`project`, `command`),
    KEY `idx_project_test_commands_lookup` (`project`, `status`),
    CONSTRAINT `project_test_commands_origin_check` CHECK (`origin` IN ('manual', 'auto', 'tr2')),
    CONSTRAINT `project_test_commands_status_check` CHECK (`status` IN ('active', 'suppressed')),
    CONSTRAINT `project_test_commands_project_fkey` FOREIGN KEY (`project`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `resource_lock` (
    `lock_key` VARCHAR(66) NOT NULL,
    `domain` VARCHAR(1) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191),
    `target_key` LONGTEXT,
    `holder_ctx_id` VARCHAR(120) NOT NULL,
    `holder_kind` VARCHAR(32) NOT NULL,
    `job_id` VARCHAR(30),
    `instance_id` VARCHAR(37) NOT NULL,
    `lock_epoch` VARCHAR(27) NOT NULL,
    `hold_class` VARCHAR(5) NOT NULL,
    `acquired_at` VARCHAR(25) NOT NULL,
    `heartbeat_until` VARCHAR(25),
    `protected` INT DEFAULT 0 NOT NULL,
    `protect_reason` VARCHAR(40),
    `protected_at` VARCHAR(25),
    `exec_state` VARCHAR(8),
    `exec_pid` INT,
    `exec_started_at` VARCHAR(25),
    `exec_seq` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`lock_key`),
    KEY `idx_resource_lock_instance` (`instance_id`),
    KEY `idx_resource_lock_job` (`job_id`),
    KEY `idx_resource_lock_scope` (`project_id`, `group_id`),
    KEY `idx_resource_lock_sweep_long` (`hold_class`, `protected`, `heartbeat_until`),
    KEY `idx_resource_lock_sweep_short` (`hold_class`, `protected`, `acquired_at`),
    CONSTRAINT `resource_lock_check` CHECK (`domain` <> 'G' OR `group_id` IS NOT NULL),
    CONSTRAINT `resource_lock_check1` CHECK (`domain` <> 'W' OR `target_key` IS NOT NULL),
    CONSTRAINT `resource_lock_domain_check` CHECK (`domain` IN ('P', 'G', 'W', 'B', 'R', 'M')),
    CONSTRAINT `resource_lock_exec_state_check` CHECK (`exec_state` IS NULL OR `exec_state` IN ('spawning', 'running')),
    CONSTRAINT `resource_lock_hold_class_check` CHECK (`hold_class` IN ('short', 'long')),
    CONSTRAINT `resource_lock_holder_kind_check` CHECK (`holder_kind` IN ('selfcheck', 'run_prepare', 'tr2_apply', 'source_mutation', 'tr_commit', 'time_machine', 'tr_conflict', 'approval_freeze', 'publish', 'worktree_provision', 'worktree_cleanup', 'base_mutation', 'branch_meta', 'branch_merge', 'archive', 'rerere', 'merge_resolve', 'review_action', 'project_provision', 'sweeper', 'legacy_bridge')),
    CONSTRAINT `resource_lock_protected_check` CHECK (`protected` IN (0, 1)),
    CONSTRAINT `resource_lock_instance_id_fkey` FOREIGN KEY (`instance_id`) REFERENCES `server_instance` (`instance_id`) ON DELETE RESTRICT,
    CONSTRAINT `resource_lock_job_id_fkey` FOREIGN KEY (`job_id`) REFERENCES `operation_job` (`job_id`) ON DELETE RESTRICT,
    CONSTRAINT `resource_lock_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `resource_reservation` (
    `lock_key` VARCHAR(66) NOT NULL,
    `job_id` VARCHAR(30),
    `first_reserved_at` VARCHAR(25),
    `reserved_at` VARCHAR(25),
    `expires_at` VARCHAR(25),
    `cooldown_until` VARCHAR(25),
    PRIMARY KEY (`lock_key`),
    KEY `idx_reservation_job` (`job_id`),
    CONSTRAINT `resource_reservation_job_id_fkey` FOREIGN KEY (`job_id`) REFERENCES `operation_job` (`job_id`) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `sub_groups` (
    `sub_group_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `title` LONGTEXT NOT NULL,
    `status` LONGTEXT DEFAULT 'OPEN' NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`sub_group_id`),
    KEY `idx_sub_groups_group` (`group_id`),
    CONSTRAINT `sub_groups_status_check` CHECK (`status` IN ('OPEN', 'CLOSED')),
    CONSTRAINT `sub_groups_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `team_members` (
    `team_id` VARCHAR(191) NOT NULL,
    `user_id` VARCHAR(191) NOT NULL,
    `added_by` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`team_id`, `user_id`),
    KEY `idx_team_members_user` (`user_id`),
    CONSTRAINT `team_members_added_by_fkey` FOREIGN KEY (`added_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `team_members_team_id_fkey` FOREIGN KEY (`team_id`) REFERENCES `teams` (`team_id`) ON DELETE CASCADE,
    CONSTRAINT `team_members_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `team_project_roles` (
    `team_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `role_id` VARCHAR(191) NOT NULL,
    `granted_by` VARCHAR(191),
    `granted_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`team_id`, `project_id`),
    KEY `idx_team_project_roles_project` (`project_id`),
    CONSTRAINT `team_project_roles_granted_by_fkey` FOREIGN KEY (`granted_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `team_project_roles_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE,
    CONSTRAINT `team_project_roles_role_id_fkey` FOREIGN KEY (`role_id`) REFERENCES `roles` (`role_id`) ON DELETE CASCADE,
    CONSTRAINT `team_project_roles_team_id_fkey` FOREIGN KEY (`team_id`) REFERENCES `teams` (`team_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_case_runs` (
    `exec_id` VARCHAR(64) NOT NULL,
    `case_id` VARCHAR(64) NOT NULL,
    `scenario_id` VARCHAR(64) NOT NULL,
    `definition_version` INT NOT NULL,
    `attempt_id` LONGTEXT,
    `actor_kind` LONGTEXT NOT NULL,
    `actor_name` LONGTEXT,
    `state` LONGTEXT NOT NULL,
    `outcome` LONGTEXT,
    `broken_reason` LONGTEXT,
    `skip_reason` LONGTEXT,
    `actual` LONGTEXT,
    `exit_code` INT,
    `duration_ms` INT,
    `output_tail` LONGTEXT,
    `source_commit` LONGTEXT,
    `source_dirty` INT,
    `basis_id` LONGTEXT,
    `basis_detail` LONGTEXT,
    `engine_job_id` VARCHAR(191),
    `legacy_record` LONGTEXT,
    `idempotency_key` VARCHAR(191),
    `started_at` VARCHAR(40) NOT NULL,
    `finished_at` LONGTEXT,
    `actor_ref` LONGTEXT,
    PRIMARY KEY (`exec_id`),
    KEY `idx_test_case_runs_case` (`case_id`, `definition_version`, `started_at`),
    KEY `idx_test_case_runs_job` (`engine_job_id`),
    KEY `idx_test_case_runs_scenario` (`scenario_id`, `started_at`),
    UNIQUE KEY `uq_test_case_runs_idem` (`case_id`, `idempotency_key`),
    CONSTRAINT `test_case_runs_actor_kind_check` CHECK (`actor_kind` IN ('ai', 'human', 'server', 'external')),
    CONSTRAINT `test_case_runs_check` CHECK ((`state` = 'done') = (`outcome` IS NOT NULL)),
    CONSTRAINT `test_case_runs_definition_version_check` CHECK (`definition_version` >= 1),
    CONSTRAINT `test_case_runs_outcome_check` CHECK (`outcome` IN ('pass', 'fail')),
    CONSTRAINT `test_case_runs_source_dirty_check` CHECK (`source_dirty` IN (0, 1)),
    CONSTRAINT `test_case_runs_state_check` CHECK (`state` IN ('running', 'done', 'broken', 'skipped', 'cancelled')),
    CONSTRAINT `test_case_runs_case_id_fkey` FOREIGN KEY (`case_id`) REFERENCES `test_cases` (`case_id`),
    CONSTRAINT `test_case_runs_scenario_id_fkey` FOREIGN KEY (`scenario_id`) REFERENCES `test_scenarios` (`scenario_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_case_versions` (
    `case_id` VARCHAR(64) NOT NULL,
    `definition_version` INT NOT NULL,
    `title` LONGTEXT DEFAULT '' NOT NULL,
    `required` INT DEFAULT 1 NOT NULL,
    `content` LONGTEXT,
    `case_procedure` LONGTEXT,
    `expected` LONGTEXT,
    `check_method` LONGTEXT NOT NULL,
    `checker` LONGTEXT,
    `run_command` LONGTEXT,
    `run_cwd` LONGTEXT,
    `automation_ref` LONGTEXT,
    `timeout_sec` INT,
    `input` LONGTEXT,
    `check_points` LONGTEXT,
    `test_assets` LONGTEXT,
    `changed_by` LONGTEXT,
    `changed_at` LONGTEXT NOT NULL,
    `change_note` LONGTEXT,
    `source_revision` LONGTEXT,
    `restored` INT DEFAULT 1 NOT NULL,
    PRIMARY KEY (`case_id`, `definition_version`),
    CONSTRAINT `test_case_versions_check_method_check` CHECK (`check_method` IN ('code', 'manual')),
    CONSTRAINT `test_case_versions_checker_check` CHECK (`checker` IN ('ai', 'human', 'external')),
    CONSTRAINT `test_case_versions_definition_version_check` CHECK (`definition_version` >= 1),
    CONSTRAINT `test_case_versions_required_check` CHECK (`required` IN (0, 1)),
    CONSTRAINT `test_case_versions_restored_check` CHECK (`restored` IN (0, 1)),
    CONSTRAINT `test_case_versions_case_id_fkey` FOREIGN KEY (`case_id`) REFERENCES `test_cases` (`case_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tokens` (
    `token_id` VARCHAR(191) NOT NULL,
    `hash` VARCHAR(191) NOT NULL,
    `pepper_id` LONGTEXT NOT NULL,
    `project` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191),
    `doc_ref` LONGTEXT,
    `action_scope` LONGTEXT NOT NULL,
    `issued_to` VARCHAR(191) NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `expires_at` VARCHAR(191) NOT NULL,
    `consumed_at` LONGTEXT,
    `revoked_at` LONGTEXT,
    `scratch_dir` LONGTEXT,
    `dry_run_count` INT DEFAULT 0 NOT NULL,
    `continuation_target_seq` INT,
    `continuation_review_mode` INT DEFAULT 0 NOT NULL,
    `continuation_locale` LONGTEXT,
    `merge_id` INT,
    `continuation_instruction_mode` LONGTEXT,
    `provider_id` VARCHAR(191),
    `ai_run_id` LONGTEXT,
    `continuation_auto_approve_item_seqs` LONGTEXT,
    `revoke_claim` LONGTEXT,
    `source_access` LONGTEXT,
    `failure_origin_target_run_id` LONGTEXT,
    `failure_origin_before_marker` DATETIME(6),
    `command_access` LONGTEXT,
    `client_device` LONGTEXT,
    PRIMARY KEY (`token_id`),
    CONSTRAINT `tokens_hash_key` UNIQUE (`hash`),
    KEY `idx_tokens_expires_at` (`expires_at`),
    KEY `idx_tokens_group_id` (`group_id`),
    KEY `idx_tokens_issued_to` (`issued_to`),
    KEY `idx_tokens_project` (`project`),
    UNIQUE KEY `ux_tokens_hash` (`hash`),
    CONSTRAINT `tokens_action_scope_check` CHECK (`action_scope` IN ('new', 'edit', 'workflow_decide', 'review', 'test_run', 'workflow_sequence_edit', 'resolve_conflict', 'chat', 'failure_origin_review', 'resolve_base_dirty')),
    CONSTRAINT `tokens_command_access_check` CHECK (`command_access` = 'execute'),
    CONSTRAINT `tokens_source_access_check` CHECK (`source_access` IN ('read', 'read_write')),
    CONSTRAINT `tokens_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`),
    CONSTRAINT `tokens_issued_to_fkey` FOREIGN KEY (`issued_to`) REFERENCES `users` (`user_id`),
    CONSTRAINT `tokens_project_fkey` FOREIGN KEY (`project`) REFERENCES `projects` (`project_id`),
    CONSTRAINT `tokens_provider_id_fkey1` FOREIGN KEY (`provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_ai_defaults` (
    `user_id` VARCHAR(191) NOT NULL,
    `provider_id` VARCHAR(191),
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    CONSTRAINT `user_ai_defaults_provider_id_fkey` FOREIGN KEY (`provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE SET NULL,
    CONSTRAINT `user_ai_defaults_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_ai_order` (
    `user_id` VARCHAR(191) NOT NULL,
    `provider_id` VARCHAR(191) NOT NULL,
    `sort_order` INT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`, `provider_id`),
    CONSTRAINT `user_ai_order_provider_id_fkey` FOREIGN KEY (`provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE CASCADE,
    CONSTRAINT `user_ai_order_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_chat_flow_provider` (
    `user_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `provider_id` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`, `project_id`, `group_id`),
    KEY `idx_user_chat_flow_provider_group_id` (`group_id`),
    CONSTRAINT `user_chat_flow_provider_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `user_chat_flow_provider_provider_id_fkey` FOREIGN KEY (`provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE SET NULL,
    CONSTRAINT `user_chat_flow_provider_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_chat_source_access` (
    `user_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `source_access_mode` LONGTEXT NOT NULL,
    `one_shot_token_id` VARCHAR(191),
    `one_shot_claimed_at` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`, `project_id`, `group_id`),
    UNIQUE KEY `idx_ucsa_group_one_shot_token_id` (`one_shot_token_id`),
    KEY `idx_user_chat_source_access_group_id` (`group_id`),
    CONSTRAINT `ck_ucsa_group_marker` CHECK ((`one_shot_token_id` IS NULL) = (`one_shot_claimed_at` IS NULL)),
    CONSTRAINT `ck_ucsa_group_mode` CHECK (`source_access_mode` IN ('read_only', 'execute', 'edit', 'edit_once')),
    CONSTRAINT `fk_ucsa_group_group` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `fk_ucsa_group_token` FOREIGN KEY (`one_shot_token_id`) REFERENCES `tokens` (`token_id`) ON DELETE RESTRICT,
    CONSTRAINT `fk_ucsa_group_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_chat_source_access_legacy_177` (
    `user_id` VARCHAR(191) NOT NULL,
    `source_access_mode` LONGTEXT NOT NULL,
    `one_shot_token_id` VARCHAR(191),
    `one_shot_claimed_at` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`user_id`),
    KEY `idx_ucsa_one_shot_token_id` (`one_shot_token_id`),
    CONSTRAINT `user_chat_source_access_check` CHECK ((`one_shot_token_id` IS NULL) = (`one_shot_claimed_at` IS NULL)),
    CONSTRAINT `user_chat_source_access_source_access_mode_check` CHECK (`source_access_mode` IN ('read_only', 'edit', 'edit_once')),
    CONSTRAINT `user_chat_source_access_one_shot_token_id_fkey` FOREIGN KEY (`one_shot_token_id`) REFERENCES `tokens` (`token_id`) ON DELETE RESTRICT,
    CONSTRAINT `user_chat_source_access_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `user_conversation_settings` (
    `user_id` VARCHAR(191) NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `provider_id` VARCHAR(191),
    `context_checkpoint_seq` INT,
    `updated_at` LONGTEXT NOT NULL,
    `context_checkpoint_kind` LONGTEXT,
    `timeout_minutes` INT,
    `timeout_seconds` INT,
    `command_timeout_seconds` INT,
    `card_followup_limit` INT,
    PRIMARY KEY (`user_id`, `doc_id`),
    CONSTRAINT `user_conversation_settings_card_followup_limit_check` CHECK (`card_followup_limit` >= 0 AND `card_followup_limit` <= 10),
    CONSTRAINT `user_conversation_settings_command_timeout_seconds_check` CHECK (`command_timeout_seconds` >= 0 AND `command_timeout_seconds` <= 1800),
    CONSTRAINT `user_conversation_settings_timeout_minutes_check` CHECK (`timeout_minutes` >= 1 AND `timeout_minutes` <= 10080),
    CONSTRAINT `user_conversation_settings_timeout_seconds_check` CHECK (`timeout_seconds` >= 60 AND `timeout_seconds` <= 604800),
    CONSTRAINT `user_conversation_settings_provider_id_fkey` FOREIGN KEY (`provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE SET NULL,
    CONSTRAINT `user_conversation_settings_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workflow_return_points` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `group_id` VARCHAR(191) NOT NULL,
    `front_seq` INT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `root_prev_status` LONGTEXT,
    PRIMARY KEY (`id`),
    CONSTRAINT `workflow_return_points_group_id_key` UNIQUE (`group_id`),
    CONSTRAINT `workflow_return_points_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_invoke_runs` (
    `run_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `doc_ref` LONGTEXT NOT NULL,
    `mode` LONGTEXT NOT NULL,
    `status` LONGTEXT DEFAULT 'finished' NOT NULL,
    `outcome` LONGTEXT,
    `docs_reached` INT DEFAULT 0 NOT NULL,
    `docs_target` INT,
    `reached_doc_ids` LONGTEXT,
    `end_reason` LONGTEXT,
    `stop_code` LONGTEXT,
    `stop_reason` LONGTEXT,
    `resumable` INT DEFAULT 0 NOT NULL,
    `exit_code` INT,
    `last_message` LONGTEXT,
    `last_message_excerpt` LONGTEXT,
    `provider_id` VARCHAR(191),
    `provider_name` LONGTEXT,
    `attempt_no` INT DEFAULT 0 NOT NULL,
    `attempts_used` INT DEFAULT 0 NOT NULL,
    `attempts_max` INT,
    `fallback_history` LONGTEXT,
    `register_errors` LONGTEXT,
    `tool_call_misses` INT DEFAULT 0 NOT NULL,
    `turn_limit_exhausted` INT DEFAULT 0 NOT NULL,
    `oracle_mismatch` INT DEFAULT 0 NOT NULL,
    `source_dirty` INT,
    `scratch_retained` LONGTEXT,
    `hop_item_seq` INT,
    `token_id` LONGTEXT,
    `issued_to` VARCHAR(191),
    `started_at` VARCHAR(191) NOT NULL,
    `finished_at` VARCHAR(191) NOT NULL,
    `duration_ms` INT,
    `timeout_sec` INT,
    `deadline_at` LONGTEXT,
    `worker_document_type` LONGTEXT,
    `continuation_instruction_mode_requested` LONGTEXT,
    `continuation_instruction_mode_normalized` LONGTEXT,
    `continuation_instruction_mode_fallback_applied` INT DEFAULT 0 NOT NULL,
    `auto_handled_item_seqs` LONGTEXT,
    `prompt_message_source` LONGTEXT,
    `prompt_common_default_applied` INT DEFAULT 0 NOT NULL,
    `prompt_user_message_length` INT DEFAULT 0 NOT NULL,
    `prompt_user_message_sha256` LONGTEXT,
    `prompt_final_length` INT DEFAULT 0 NOT NULL,
    `prompt_final_sha256` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `timeout_kind` LONGTEXT,
    `timeout_diagnosis` LONGTEXT,
    `stdout_tail` LONGTEXT,
    `stderr_tail` LONGTEXT,
    `source_dirty_files` LONGTEXT,
    `selected_provider_source` LONGTEXT,
    `fallback_allowed` SMALLINT DEFAULT 0,
    `operator_api_base` LONGTEXT,
    `transport_api_base` LONGTEXT,
    `last_tool_name` LONGTEXT,
    `last_tool_status` INT,
    `last_tool_error` LONGTEXT,
    `api_turns_used` INT,
    `model_http_calls` INT,
    `model_last_http_status` INT,
    `tool_calls_received` INT,
    `tool_calls_executed` INT,
    `api_turn_trace` LONGTEXT,
    `transport_fallback_kind` LONGTEXT,
    `write_requested_by_human` INT,
    `allow_test_edits` INT,
    `write_plan_json` LONGTEXT,
    `requested_ai_group_id` LONGTEXT,
    `invocation_origin_kind` LONGTEXT,
    `graph_exec_id` VARCHAR(64),
    `remote_job_json` LONGTEXT,
    `execution_nonce` VARCHAR(36),
    `client_provider_origin` LONGTEXT,
    PRIMARY KEY (`run_id`),
    KEY `idx_air_finished_at` (`finished_at`),
    KEY `idx_air_graph_exec` (`graph_exec_id`),
    KEY `idx_air_group_started` (`group_id`, `started_at` DESC, `run_id` DESC),
    KEY `idx_air_project_started` (`project_id`, `started_at` DESC, `run_id` DESC),
    CONSTRAINT `ai_invoke_runs_allow_test_edits_check` CHECK (`allow_test_edits` IS NULL OR `allow_test_edits` IN (0, 1)),
    CONSTRAINT `ai_invoke_runs_attempt_no_check1` CHECK (`attempt_no` >= 0),
    CONSTRAINT `ai_invoke_runs_attempts_max_check1` CHECK (`attempts_max` IS NULL OR `attempts_max` >= 1 OR `attempts_max` = -1),
    CONSTRAINT `ai_invoke_runs_attempts_used_check1` CHECK (`attempts_used` >= 0),
    CONSTRAINT `ai_invoke_runs_docs_reached_check1` CHECK (`docs_reached` >= 0),
    CONSTRAINT `ai_invoke_runs_docs_target_check1` CHECK (`docs_target` IS NULL OR `docs_target` >= 0),
    CONSTRAINT `ai_invoke_runs_duration_ms_check1` CHECK (`duration_ms` IS NULL OR `duration_ms` >= 0),
    CONSTRAINT `ai_invoke_runs_hop_item_seq_check1` CHECK (`hop_item_seq` IS NULL OR `hop_item_seq` >= 1),
    CONSTRAINT `ai_invoke_runs_mode_check1` CHECK (`mode` IN ('single', 'continuous')),
    CONSTRAINT `ai_invoke_runs_oracle_mismatch_check1` CHECK (`oracle_mismatch` IN (0, 1)),
    CONSTRAINT `ai_invoke_runs_outcome_check1` CHECK (`outcome` IS NULL OR `outcome` IN ('complete', 'partial', 'none')),
    CONSTRAINT `ai_invoke_runs_resumable_check1` CHECK (`resumable` IN (0, 1)),
    CONSTRAINT `ai_invoke_runs_source_dirty_check1` CHECK (`source_dirty` IS NULL OR `source_dirty` IN (0, 1)),
    CONSTRAINT `ai_invoke_runs_status_check1` CHECK (`status` = 'finished'),
    CONSTRAINT `ai_invoke_runs_timeout_sec_check1` CHECK (`timeout_sec` IS NULL OR `timeout_sec` > 0),
    CONSTRAINT `ai_invoke_runs_tool_call_misses_check1` CHECK (`tool_call_misses` >= 0),
    CONSTRAINT `ai_invoke_runs_turn_limit_exhausted_check1` CHECK (`turn_limit_exhausted` IN (0, 1)),
    CONSTRAINT `ai_invoke_runs_write_requested_by_human_check` CHECK (`write_requested_by_human` IS NULL OR `write_requested_by_human` IN (0, 1)),
    CONSTRAINT `ai_invoke_runs_group_id_fkey1` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_invoke_runs_issued_to_fkey1` FOREIGN KEY (`issued_to`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `ai_invoke_runs_project_id_fkey1` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_invoke_runs_provider_id_fkey1` FOREIGN KEY (`provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_provider_doctype_map` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `project_id` VARCHAR(191) NOT NULL,
    `doc_type` VARCHAR(191) NOT NULL,
    `provider_id` VARCHAR(191) NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    CONSTRAINT `ai_provider_doctype_map_project_id_doc_type_key` UNIQUE (`project_id`, `doc_type`),
    KEY `idx_aipdm_project` (`project_id`),
    CONSTRAINT `ai_provider_doctype_map_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_provider_doctype_map_provider_id_fkey` FOREIGN KEY (`provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `attachment_upload_requests` (
    `request_id` VARCHAR(64) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `origin` LONGTEXT NOT NULL,
    `source_doc_id` VARCHAR(191),
    `target_flow_id` VARCHAR(191) NOT NULL,
    `target_node_key` VARCHAR(191) NOT NULL,
    `target_doc_id` LONGTEXT,
    `target_title` LONGTEXT,
    `ai_run_id` LONGTEXT,
    `graph_run_id` VARCHAR(64),
    `token_id` LONGTEXT,
    `requested_by` LONGTEXT,
    `provider_name` LONGTEXT,
    `original_filename` LONGTEXT NOT NULL,
    `filename` LONGTEXT NOT NULL,
    `size` BIGINT NOT NULL,
    `content_type` LONGTEXT NOT NULL,
    `content_sha256` LONGTEXT NOT NULL,
    `staging_path` LONGTEXT NOT NULL,
    `note` LONGTEXT,
    `status` VARCHAR(16) NOT NULL,
    `decision` LONGTEXT,
    `decided_by` LONGTEXT,
    `decided_at` LONGTEXT,
    `final_doc_id` LONGTEXT,
    `final_filename` LONGTEXT,
    `approve_phase` LONGTEXT,
    `approve_temp_name` LONGTEXT,
    `backup_path` LONGTEXT,
    `backup_expires_at` VARCHAR(40),
    `error_code` LONGTEXT,
    `run_start_seq` INT,
    `expires_at` VARCHAR(40) NOT NULL,
    `created_at` VARCHAR(40) NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`request_id`),
    KEY `idx_attachment_upload_requests_group_id` (`group_id`),
    KEY `idx_aur_backup_expires` (`backup_expires_at`),
    KEY `idx_aur_graph_run` (`graph_run_id`, `status`),
    KEY `idx_aur_project_status` (`project_id`, `status`),
    KEY `idx_aur_source_doc` (`source_doc_id`, `created_at`),
    KEY `idx_aur_status_expires` (`status`, `expires_at`),
    KEY `idx_aur_target_node` (`target_flow_id`, `target_node_key`, `status`),
    CONSTRAINT `attachment_upload_requests_content_sha256_check` CHECK (CHAR_LENGTH(`content_sha256`) = 64),
    CONSTRAINT `attachment_upload_requests_decision_check` CHECK (`decision` IS NULL OR `decision` IN ('keep_both', 'overwrite')),
    CONSTRAINT `attachment_upload_requests_origin_check` CHECK (`origin` IN ('chat', 'card')),
    CONSTRAINT `attachment_upload_requests_size_check` CHECK (`size` >= 0),
    CONSTRAINT `attachment_upload_requests_status_check` CHECK (`status` IN ('pending', 'approving', 'approved', 'rejected', 'expired', 'failed')),
    CONSTRAINT `attachment_upload_requests_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `chat_card_layout_marks` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `user_id` VARCHAR(191),
    `anchor_key` LONGTEXT,
    `x` DOUBLE NOT NULL,
    `y` DOUBLE NOT NULL,
    `placed_at` LONGTEXT NOT NULL,
    `sample_direction` LONGTEXT,
    `sample_gap` DOUBLE,
    `moved_at` LONGTEXT,
    PRIMARY KEY (`group_id`, `node_key`),
    KEY `idx_chat_card_layout_marks_user` (`user_id`),
    CONSTRAINT `chat_card_layout_marks_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `chat_card_role_audit` (
    `audit_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `role` LONGTEXT NOT NULL,
    `before_json` LONGTEXT,
    `after_json` LONGTEXT,
    `changed` INT NOT NULL,
    `settings_version` INT,
    `token_id` LONGTEXT,
    `ai_run_id` LONGTEXT,
    `chat_doc_id` LONGTEXT NOT NULL,
    `actor_user_id` LONGTEXT NOT NULL,
    `created_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`audit_id`),
    KEY `idx_chat_card_role_audit_card` (`group_id`, `node_key`, `created_at`),
    CONSTRAINT `chat_card_role_audit_changed_check` CHECK (`changed` IN (0, 1)),
    CONSTRAINT `chat_card_role_audit_role_check` CHECK (`role` IN ('instruction', 'execution', 'review')),
    CONSTRAINT `chat_card_role_audit_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `chat_card_setting_audit` (
    `audit_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `field` LONGTEXT NOT NULL,
    `before_json` LONGTEXT,
    `after_json` LONGTEXT,
    `changed` INT NOT NULL,
    `settings_version` INT,
    `token_id` LONGTEXT,
    `ai_run_id` LONGTEXT,
    `chat_doc_id` LONGTEXT NOT NULL,
    `actor_user_id` LONGTEXT NOT NULL,
    `created_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`audit_id`),
    KEY `idx_chat_card_setting_audit_card` (`group_id`, `node_key`, `created_at`),
    CONSTRAINT `chat_card_setting_audit_changed_check` CHECK (`changed` IN (0, 1)),
    CONSTRAINT `chat_card_setting_audit_field_check` CHECK (`field` IN ('review_count', 'restart', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'auto_case_timeout_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs', 'review_basis', 'after_review_exhausted')),
    CONSTRAINT `chat_card_setting_audit_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `chat_placed_cards` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `chat_doc_id` VARCHAR(191) NOT NULL,
    `token_id` LONGTEXT,
    `ai_run_id` LONGTEXT,
    `placed_by` LONGTEXT,
    `placed_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `node_key`),
    KEY `idx_chat_placed_cards_chat` (`group_id`, `chat_doc_id`),
    CONSTRAINT `chat_placed_cards_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_type_descriptions` (
    `document_type_id` INT NOT NULL,
    `locale` VARCHAR(191) NOT NULL,
    `description` LONGTEXT NOT NULL,
    PRIMARY KEY (`document_type_id`, `locale`),
    KEY `idx_dtd_locale` (`locale`),
    CONSTRAINT `document_type_descriptions_document_type_id_fkey` FOREIGN KEY (`document_type_id`) REFERENCES `document_types` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_type_names` (
    `document_type_id` INT NOT NULL,
    `locale` VARCHAR(191) NOT NULL,
    `type_name` LONGTEXT NOT NULL,
    PRIMARY KEY (`document_type_id`, `locale`),
    KEY `idx_dtn_locale` (`locale`),
    CONSTRAINT `document_type_names_document_type_id_fkey` FOREIGN KEY (`document_type_id`) REFERENCES `document_types` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_type_template_contents` (
    `template_id` INT NOT NULL,
    `locale` VARCHAR(191) NOT NULL,
    `content` LONGTEXT NOT NULL,
    `updated_by` VARCHAR(191),
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`template_id`, `locale`),
    KEY `idx_dttc_locale` (`locale`),
    CONSTRAINT `document_type_template_contents_template_id_fkey` FOREIGN KEY (`template_id`) REFERENCES `document_type_templates` (`id`) ON DELETE CASCADE,
    CONSTRAINT `document_type_template_contents_updated_by_fkey` FOREIGN KEY (`updated_by`) REFERENCES `users` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `documents` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `module` VARCHAR(64) DEFAULT '__ALL__' NOT NULL,
    `group_id` VARCHAR(191),
    `sub_group_id` VARCHAR(191),
    `type_code` VARCHAR(191) NOT NULL,
    `seq` INT NOT NULL,
    `title` LONGTEXT NOT NULL,
    `file_path` LONGTEXT,
    `filename` LONGTEXT,
    `status` VARCHAR(64) DEFAULT 'draft' NOT NULL,
    `owner_id` VARCHAR(191),
    `priority` LONGTEXT,
    `due_date` LONGTEXT,
    `direction` LONGTEXT,
    `review_required` INT DEFAULT 0 NOT NULL,
    `tv_type` LONGTEXT,
    `pass_criteria` LONGTEXT DEFAULT 'all',
    `worker_tier` LONGTEXT,
    `target_id` VARCHAR(191),
    `triggered_by` LONGTEXT,
    `superseded_by` LONGTEXT,
    `previous_tv` LONGTEXT,
    `previous_t` LONGTEXT,
    `previous_ds` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `meta` LONGTEXT,
    `updated_at` VARCHAR(191) NOT NULL,
    `workflow_steps` LONGTEXT,
    `revision_no` INT DEFAULT 0 NOT NULL,
    `doc_review_status` LONGTEXT,
    `rejection_reason` LONGTEXT,
    `branch` LONGTEXT DEFAULT 'main' NOT NULL,
    `rejection_history` LONGTEXT DEFAULT '[]' NOT NULL,
    `commit_message` LONGTEXT,
    `origin_provider_name` VARCHAR(191),
    `origin_ai_run_id` LONGTEXT,
    PRIMARY KEY (`id`),
    CONSTRAINT `documents_new_doc_id_key` UNIQUE (`doc_id`),
    KEY `idx_documents_doc_type_status` (`type_code`, `status`),
    KEY `idx_documents_group_seq` (`group_id`, `seq`),
    KEY `idx_documents_group_type_review` (`group_id`, `type_code`, `doc_review_status`(191)),
    KEY `idx_documents_owner` (`owner_id`),
    KEY `idx_documents_prj_group_updated` (`project_id`, `group_id`, `updated_at` DESC),
    KEY `idx_documents_prj_mod_grp_status` (`project_id`, `module`, `group_id`, `status`),
    KEY `idx_documents_prj_type_status` (`project_id`, `type_code`, `status`),
    KEY `idx_documents_sub_group` (`sub_group_id`),
    KEY `idx_documents_superseded_by` (`superseded_by`(191)),
    KEY `idx_documents_target` (`target_id`, `type_code`),
    KEY `idx_documents_updated` (`updated_at` DESC),
    UNIQUE KEY `ux_documents_doc_id` (`doc_id`),
    CONSTRAINT `documents_new_doc_review_status_check` CHECK (`doc_review_status` IN ('pending_review', 'approved', 'rejected', 'revised', 'wf_in_progress', 'wf_done')),
    CONSTRAINT `documents_new_status_check` CHECK (`status` IN ('draft', 'open', 'in_review', 'approved', 'rejected', 'cancelled', 'closed', 'archived', 'answered')),
    CONSTRAINT `documents_new_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`),
    CONSTRAINT `documents_new_owner_id_fkey` FOREIGN KEY (`owner_id`) REFERENCES `users` (`user_id`),
    CONSTRAINT `documents_new_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`),
    CONSTRAINT `documents_new_sub_group_id_fkey` FOREIGN KEY (`sub_group_id`) REFERENCES `sub_groups` (`sub_group_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `events` (
    `event_id` INT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `event_type` VARCHAR(191) NOT NULL,
    `actor_user_id` VARCHAR(191),
    `memo_file` LONGTEXT,
    `file_hash` LONGTEXT,
    `reason` LONGTEXT,
    `related_doc_id` VARCHAR(191),
    `related_target_id` LONGTEXT,
    `note` LONGTEXT,
    `created_at` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`event_id`),
    KEY `idx_events_actor` (`actor_user_id`),
    KEY `idx_events_created` (`created_at`),
    KEY `idx_events_doc_created` (`doc_id`, `created_at` DESC),
    KEY `idx_events_related_doc_id` (`related_doc_id`),
    KEY `idx_events_type` (`event_type`),
    KEY `idx_events_type_doc_event` (`event_type`, `doc_id`, `event_id`),
    CONSTRAINT `events_actor_user_id_fkey` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`user_id`),
    CONSTRAINT `events_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`),
    CONSTRAINT `events_related_doc_id_fkey` FOREIGN KEY (`related_doc_id`) REFERENCES `documents` (`doc_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `evidence_delete_bulk_runs` (
    `bulk_id` VARCHAR(64) NOT NULL,
    `source_doc_id` VARCHAR(191) NOT NULL,
    `block_id` VARCHAR(64) NOT NULL,
    `project_id` LONGTEXT NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `decision` LONGTEXT NOT NULL,
    `state` LONGTEXT NOT NULL,
    `total` INT DEFAULT 0 NOT NULL,
    `processed` INT DEFAULT 0 NOT NULL,
    `done` INT DEFAULT 0 NOT NULL,
    `skipped` INT DEFAULT 0 NOT NULL,
    `failed` INT DEFAULT 0 NOT NULL,
    `started_at` LONGTEXT NOT NULL,
    `finished_at` LONGTEXT,
    `heartbeat_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`bulk_id`),
    KEY `idx_edb_group` (`group_id`),
    UNIQUE KEY `uq_edb_block` (`source_doc_id`, `block_id`),
    CONSTRAINT `evidence_delete_bulk_runs_decision_check` CHECK (`decision` IN ('delete', 'reject')),
    CONSTRAINT `evidence_delete_bulk_runs_state_check` CHECK (`state` IN ('running', 'finished')),
    CONSTRAINT `evidence_delete_bulk_runs_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `evidence_delete_requests` (
    `request_id` VARCHAR(64) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `source_doc_id` VARCHAR(191),
    `ai_run_id` LONGTEXT,
    `token_id` LONGTEXT,
    `requested_by` LONGTEXT,
    `provider_name` LONGTEXT,
    `run_start_seq` INT,
    `note` LONGTEXT,
    `ts_doc_id` VARCHAR(191) NOT NULL,
    `card_name` LONGTEXT,
    `case_id` LONGTEXT,
    `attempt` INT,
    `kind` LONGTEXT,
    `evidence_key` LONGTEXT NOT NULL,
    `filename` LONGTEXT,
    `size` BIGINT DEFAULT 0 NOT NULL,
    `content_type` LONGTEXT,
    `content_sha256` LONGTEXT,
    `status` VARCHAR(16) NOT NULL,
    `pending_slot` VARCHAR(64),
    `result_code` LONGTEXT,
    `decided_by` LONGTEXT,
    `decided_at` LONGTEXT,
    `expires_at` VARCHAR(40) NOT NULL,
    `created_at` VARCHAR(40) NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`request_id`),
    KEY `idx_edr_group` (`group_id`),
    KEY `idx_edr_project_status` (`project_id`, `status`),
    KEY `idx_edr_source_doc` (`source_doc_id`, `created_at`),
    KEY `idx_edr_status_expires` (`status`, `expires_at`),
    KEY `idx_edr_ts_status` (`ts_doc_id`, `status`),
    UNIQUE KEY `uq_edr_pending_slot` (`pending_slot`),
    CONSTRAINT `evidence_delete_requests_size_check` CHECK (`size` >= 0),
    CONSTRAINT `evidence_delete_requests_status_check` CHECK (`status` IN ('pending', 'deleting', 'deleted', 'skipped', 'rejected', 'expired', 'failed')),
    CONSTRAINT `evidence_delete_requests_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_card_counters` (
    `group_id` VARCHAR(191) NOT NULL,
    `next_card_no` INT DEFAULT 1 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`),
    CONSTRAINT `graph_card_counters_next_card_no_check` CHECK (`next_card_no` >= 1),
    CONSTRAINT `graph_card_counters_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_card_numbers` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `card_no` INT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `uq_graph_card_numbers_no` UNIQUE (`group_id`, `card_no`),
    CONSTRAINT `graph_card_numbers_card_no_check` CHECK (`card_no` >= 1),
    CONSTRAINT `graph_card_numbers_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_drafts` (
    `group_id` VARCHAR(191) NOT NULL,
    `draft_version` INT NOT NULL,
    `base_revision_no` INT,
    `created_at` LONGTEXT NOT NULL,
    `created_by` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    PRIMARY KEY (`group_id`),
    CONSTRAINT `graph_drafts_base_revision_no_check` CHECK (`base_revision_no` IS NULL OR `base_revision_no` >= 1),
    CONSTRAINT `graph_drafts_draft_version_check` CHECK (`draft_version` >= 1),
    CONSTRAINT `graph_drafts_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_flow_guards` (
    `group_id` VARCHAR(191) NOT NULL,
    `guard_seq` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`),
    CONSTRAINT `graph_flow_guards_guard_seq_check` CHECK (`guard_seq` >= 0),
    CONSTRAINT `graph_flow_guards_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_identity_records` (
    `group_id` VARCHAR(191) NOT NULL,
    `sequence_tag` LONGTEXT,
    `recorded_at` LONGTEXT NOT NULL,
    `recorded_by` LONGTEXT,
    PRIMARY KEY (`group_id`),
    CONSTRAINT `graph_identity_records_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_identity_rows` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `identity_source` LONGTEXT NOT NULL,
    `item_id` INT NOT NULL,
    `item_seq` INT NOT NULL,
    `item_type` LONGTEXT NOT NULL,
    `label` LONGTEXT NOT NULL,
    `sort_order` INT NOT NULL,
    `source_wp_card_id` LONGTEXT,
    `result_doc_id` LONGTEXT,
    `is_protected` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `graph_identity_rows_check` CHECK (`identity_source` <> 'document' OR `result_doc_id` IS NOT NULL),
    CONSTRAINT `graph_identity_rows_identity_source_check` CHECK (`identity_source` IN ('document', 'sequence_row', 'sequence_slot')),
    CONSTRAINT `graph_identity_rows_is_protected_check` CHECK (`is_protected` IN (0, 1)),
    CONSTRAINT `graph_identity_rows_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `graph_identity_records` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_layout_undo` (
    `undo_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `user_id` LONGTEXT,
    `positions` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `used_at` LONGTEXT,
    PRIMARY KEY (`undo_id`),
    KEY `idx_graph_layout_undo_group` (`group_id`),
    CONSTRAINT `graph_layout_undo_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_line_edge_order` (
    `group_id` VARCHAR(191) NOT NULL,
    `edge_id` VARCHAR(200) NOT NULL,
    `seq` INT NOT NULL,
    PRIMARY KEY (`group_id`, `edge_id`),
    CONSTRAINT `graph_line_edge_order_seq_check` CHECK (`seq` >= 1),
    CONSTRAINT `graph_line_edge_order_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_line_mainlines` (
    `group_id` VARCHAR(191) NOT NULL,
    `source_node_key` VARCHAR(200) NOT NULL,
    `target_node_key` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    PRIMARY KEY (`group_id`, `source_node_key`),
    CONSTRAINT `graph_line_mainlines_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_line_pins` (
    `group_id` VARCHAR(191) NOT NULL,
    `line_no` INT NOT NULL,
    `head_node_key` VARCHAR(200) NOT NULL,
    `pinned_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `line_no`),
    CONSTRAINT `uq_graph_line_pins_head` UNIQUE (`group_id`, `head_node_key`),
    CONSTRAINT `graph_line_pins_line_no_check` CHECK (`line_no` >= 1),
    CONSTRAINT `graph_line_pins_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_command_runs` (
    `command_run_id` VARCHAR(80) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `run_no` INT NOT NULL,
    `graph_run_id` LONGTEXT,
    `trigger_kind` LONGTEXT NOT NULL,
    `status` VARCHAR(16) NOT NULL,
    `total` INT NOT NULL,
    `succeeded` INT NOT NULL,
    `stopped_at` INT,
    `requested_by` LONGTEXT,
    `started_at` LONGTEXT NOT NULL,
    `finished_at` LONGTEXT,
    `results_json` LONGTEXT NOT NULL,
    PRIMARY KEY (`command_run_id`),
    CONSTRAINT `graph_node_command_runs_group_id_node_key_run_no_key` UNIQUE (`group_id`, `node_key`, `run_no`),
    KEY `idx_graph_node_command_runs_status` (`status`, `group_id`),
    CONSTRAINT `graph_node_command_runs_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_commands` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `commands_json` LONGTEXT NOT NULL,
    `version` INT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `graph_node_commands_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_documents` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `slot` VARCHAR(32) NOT NULL,
    `doc_type` VARCHAR(16) NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `owned` INT DEFAULT 1 NOT NULL,
    `ordinal` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `created_by` LONGTEXT,
    PRIMARY KEY (`group_id`, `node_key`, `slot`, `doc_type`),
    KEY `idx_graph_node_documents_doc` (`doc_id`),
    CONSTRAINT `graph_node_documents_owned_check` CHECK (`owned` IN (0, 1)),
    CONSTRAINT `graph_node_documents_slot_check` CHECK (`slot` IN ('requirement', 'delegation', 'plan', 'deploy', 'instruction', 'brief', 'scenario', 'report')),
    CONSTRAINT `graph_node_documents_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_memos` (
    `memo_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `title` LONGTEXT NOT NULL,
    `body` LONGTEXT DEFAULT '' NOT NULL,
    `ai_ref` INT DEFAULT 0 NOT NULL,
    `created_by` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    PRIMARY KEY (`memo_id`),
    KEY `idx_graph_node_memos_card` (`group_id`, `node_key`),
    CONSTRAINT `graph_node_memos_ai_ref_check` CHECK (`ai_ref` IN (0, 1)),
    CONSTRAINT `graph_node_memos_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_positions` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `x` DOUBLE NOT NULL,
    `y` DOUBLE NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `graph_node_positions_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_role_init` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `state` LONGTEXT NOT NULL,
    `creator_id` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `initialized_at` LONGTEXT,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `graph_node_role_init_check` CHECK (`state` = 'pending_init' AND `initialized_at` IS NULL OR `state` = 'initialized' AND `initialized_at` IS NOT NULL),
    CONSTRAINT `graph_node_role_init_state_check` CHECK (`state` IN ('pending_init', 'initialized')),
    CONSTRAINT `graph_node_role_init_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_role_slots` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `role` VARCHAR(16) NOT NULL,
    `kind` LONGTEXT NOT NULL,
    `provider_id` LONGTEXT,
    `provider_name` LONGTEXT,
    `source` LONGTEXT NOT NULL,
    `set_by` LONGTEXT,
    `set_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `node_key`, `role`),
    CONSTRAINT `graph_node_role_slots_check` CHECK (`kind` = 'assigned' AND `provider_id` IS NOT NULL AND TRIM(`provider_id`) <> '' OR `kind` = 'not_used' AND `provider_id` IS NULL AND `provider_name` IS NULL),
    CONSTRAINT `graph_node_role_slots_kind_check` CHECK (`kind` IN ('assigned', 'not_used')),
    CONSTRAINT `graph_node_role_slots_role_check` CHECK (`role` IN ('instruction', 'execution', 'review')),
    CONSTRAINT `graph_node_role_slots_setter_check` CHECK (`source` = 'pending_fill' AND `set_by` IS NULL OR `source` <> 'pending_fill' AND `set_by` IS NOT NULL),
    CONSTRAINT `graph_node_role_slots_source_check` CHECK (`source` IN ('creation_copy', 'wp_plan', 'pending_fill', 'card_explicit', 'first_setup')),
    CONSTRAINT `graph_node_role_slots_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_settings` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `field` VARCHAR(64) NOT NULL,
    `value_json` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    `value_source` LONGTEXT,
    PRIMARY KEY (`group_id`, `node_key`, `field`),
    CONSTRAINT `graph_node_settings_value_source_check` CHECK (`value_source` IN ('default', 'card')),
    CONSTRAINT `graph_node_settings_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_settings_version` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `version` INT DEFAULT 0 NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `graph_node_settings_version_version_check` CHECK (`version` >= 0),
    CONSTRAINT `graph_node_settings_version_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_title_states` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `title` LONGTEXT,
    `title_source` LONGTEXT DEFAULT 'none' NOT NULL,
    `human_edited` INT DEFAULT 0 NOT NULL,
    `opportunity_state` LONGTEXT DEFAULT 'unused' NOT NULL,
    `close_reason` LONGTEXT,
    `claimed_token_id` LONGTEXT,
    `claimed_ai_run_id` LONGTEXT,
    `claimed_at` LONGTEXT,
    `closed_at` LONGTEXT,
    `version` INT DEFAULT 1 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `updated_by` LONGTEXT,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `ck_gnts_opportunity` CHECK (`opportunity_state` = 'unused' AND `close_reason` IS NULL AND `claimed_token_id` IS NULL OR `opportunity_state` = 'claimed' AND `close_reason` IS NULL AND `claimed_token_id` IS NOT NULL OR `opportunity_state` = 'closed' AND `close_reason` IS NOT NULL AND `closed_at` IS NOT NULL),
    CONSTRAINT `ck_gnts_source` CHECK (`title_source` = 'none' AND `title` IS NULL AND `human_edited` = 0 OR `title_source` = 'ai' AND `title` IS NOT NULL AND `human_edited` = 0 OR `title_source` = 'human' AND `title` IS NOT NULL AND `human_edited` = 1),
    CONSTRAINT `ck_gnts_title_len` CHECK (`title` IS NULL OR CHAR_LENGTH(`title`) >= 1 AND CHAR_LENGTH(`title`) <= 30),
    CONSTRAINT `graph_node_title_states_human_edited_check` CHECK (`human_edited` IN (0, 1)),
    CONSTRAINT `graph_node_title_states_opportunity_state_check` CHECK (`opportunity_state` IN ('unused', 'claimed', 'closed')),
    CONSTRAINT `graph_node_title_states_version_check` CHECK (`version` >= 1),
    CONSTRAINT `graph_node_title_states_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_recovery_inputs` (
    `owner_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `input_json` LONGTEXT NOT NULL,
    PRIMARY KEY (`owner_id`),
    CONSTRAINT `graph_recovery_inputs_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_recovery_requests` (
    `group_id` VARCHAR(191) NOT NULL,
    `request_id` VARCHAR(128) NOT NULL,
    `fingerprint` VARCHAR(64) NOT NULL,
    `operation` VARCHAR(32) NOT NULL,
    `previous_run_id` LONGTEXT NOT NULL,
    `response_json` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `request_id`),
    CONSTRAINT `graph_recovery_requests_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_retired_node_keys` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `reason` LONGTEXT NOT NULL,
    `retired_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `graph_retired_node_keys_reason_check` CHECK (`reason` IN ('rematch', 'supersede', 'root_binding', 'draft_removed', 'revision_removed')),
    CONSTRAINT `graph_retired_node_keys_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_revisions` (
    `group_id` VARCHAR(191) NOT NULL,
    `revision_no` INT NOT NULL,
    `source_draft_version` INT NOT NULL,
    `base_revision_no` INT,
    `confirmed_at` LONGTEXT NOT NULL,
    `confirmed_by` LONGTEXT,
    PRIMARY KEY (`group_id`, `revision_no`),
    CONSTRAINT `graph_revisions_revision_no_check` CHECK (`revision_no` >= 1),
    CONSTRAINT `graph_revisions_source_draft_version_check` CHECK (`source_draft_version` >= 1),
    CONSTRAINT `graph_revisions_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_run_command_requests` (
    `group_id` VARCHAR(191) NOT NULL,
    `command_request_id` VARCHAR(36) NOT NULL,
    `state` LONGTEXT NOT NULL,
    `run_id` LONGTEXT,
    `command_seq` INT,
    `mode` LONGTEXT,
    `cause` LONGTEXT,
    `actor_user_id` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `command_request_id`),
    CONSTRAINT `graph_run_command_requests_cause_check` CHECK (`cause` IN ('user_start', 'user_command')),
    CONSTRAINT `graph_run_command_requests_check` CHECK (`state` = 'void' AND `run_id` IS NULL AND `command_seq` IS NULL AND `mode` IS NULL AND `cause` IS NULL OR `state` = 'accepted' AND `run_id` IS NOT NULL AND `command_seq` IS NOT NULL AND `command_seq` > 0 AND `cause` IS NOT NULL),
    CONSTRAINT `graph_run_command_requests_mode_check` CHECK (`mode` IN ('step', 'full')),
    CONSTRAINT `graph_run_command_requests_state_check` CHECK (`state` IN ('accepted', 'void')),
    CONSTRAINT `graph_run_command_requests_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_runs` (
    `run_id` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `revision_no` INT NOT NULL,
    `status` LONGTEXT NOT NULL,
    `active_group_id` VARCHAR(191),
    `started_at` VARCHAR(40) NOT NULL,
    `started_by` LONGTEXT,
    `stopped_at` LONGTEXT,
    `finished_at` LONGTEXT,
    `last_event_seq` INT DEFAULT 0 NOT NULL,
    `policy_source` LONGTEXT NOT NULL,
    `policy_set_id` LONGTEXT NOT NULL,
    `policy_set_version` LONGTEXT NOT NULL,
    `policy_digest` VARCHAR(64) NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `run_mode` LONGTEXT,
    `idle_reason` LONGTEXT,
    `step_node_keys` LONGTEXT,
    PRIMARY KEY (`run_id`),
    UNIQUE KEY `idx_graph_runs_active` (`active_group_id`),
    KEY `idx_graph_runs_group_started` (`group_id`, `started_at`, `run_id`),
    CONSTRAINT `graph_runs_check` CHECK (`active_group_id` IS NULL OR `active_group_id` = `group_id`),
    CONSTRAINT `graph_runs_last_event_seq_check` CHECK (`last_event_seq` >= 0),
    CONSTRAINT `graph_runs_policy_digest_check` CHECK (`policy_digest` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `graph_runs_policy_source_check` CHECK (`policy_source` IN ('flow', 'system_default')),
    CONSTRAINT `graph_runs_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `graph_runs_group_id_revision_no_fkey` FOREIGN KEY (`group_id`, `revision_no`) REFERENCES `graph_revisions` (`group_id`, `revision_no`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_viewports` (
    `group_id` VARCHAR(191) NOT NULL,
    `user_id` VARCHAR(191) NOT NULL,
    `x` DOUBLE NOT NULL,
    `y` DOUBLE NOT NULL,
    `zoom` DOUBLE NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`group_id`, `user_id`),
    KEY `idx_graph_viewports_user` (`user_id`),
    CONSTRAINT `graph_viewports_zoom_check` CHECK (`zoom` > 0),
    CONSTRAINT `graph_viewports_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `graph_viewports_user_id_fkey` FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `group_ai_lease_events` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `event_id` VARCHAR(191) NOT NULL,
    `event_type` VARCHAR(64) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `project_id` LONGTEXT,
    `run_id` VARCHAR(191),
    `token_id` VARCHAR(191),
    `chain_id` LONGTEXT,
    `action_scope` LONGTEXT,
    `lease_generation` INT,
    `reason` LONGTEXT,
    `requested_snapshot` LONGTEXT,
    `blocking_snapshot` LONGTEXT,
    `detail` LONGTEXT,
    `created_at` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`id`),
    CONSTRAINT `group_ai_lease_events_event_id_key` UNIQUE (`event_id`),
    KEY `idx_group_ai_lease_events_group_created` (`group_id`, `created_at`),
    KEY `idx_group_ai_lease_events_run` (`run_id`),
    KEY `idx_group_ai_lease_events_token` (`token_id`),
    KEY `idx_group_ai_lease_events_type_created` (`event_type`, `created_at`),
    CONSTRAINT `group_ai_lease_events_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `group_ai_leases` (
    `group_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `chain_id` LONGTEXT,
    `token_id` LONGTEXT,
    `action_scope` LONGTEXT NOT NULL,
    `worker_identity` LONGTEXT,
    `state` LONGTEXT NOT NULL,
    `generation` INT DEFAULT 1 NOT NULL,
    `acquired_at` LONGTEXT NOT NULL,
    `heartbeat_at` LONGTEXT NOT NULL,
    `expires_at` VARCHAR(191) NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `edit_once_user_id` LONGTEXT,
    `edit_once_committed_at` LONGTEXT,
    `cancel_requested_at` LONGTEXT,
    PRIMARY KEY (`group_id`),
    KEY `idx_group_ai_leases_expiry` (`expires_at`),
    KEY `idx_group_ai_leases_project` (`project_id`, `expires_at`),
    UNIQUE KEY `idx_group_ai_leases_run` (`run_id`),
    CONSTRAINT `group_ai_leases_generation_check` CHECK (`generation` >= 1),
    CONSTRAINT `group_ai_leases_state_check` CHECK (`state` IN ('acquiring', 'active', 'releasing')),
    CONSTRAINT `group_ai_leases_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `group_ai_leases_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `group_events` (
    `event_id` INT NOT NULL AUTO_INCREMENT,
    `group_id` VARCHAR(191) NOT NULL,
    `event_type` LONGTEXT NOT NULL,
    `reason` LONGTEXT,
    `note` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`event_id`),
    KEY `idx_group_events_group` (`group_id`, `event_id` DESC),
    CONSTRAINT `group_events_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `questions` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `q_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191),
    `title` LONGTEXT NOT NULL,
    `created_by` VARCHAR(191) NOT NULL,
    `pm_id` VARCHAR(191),
    `related_doc` LONGTEXT,
    `status` VARCHAR(191) DEFAULT 'pending' NOT NULL,
    `created_at` VARCHAR(191) NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `doc_id` VARCHAR(191),
    PRIMARY KEY (`id`),
    CONSTRAINT `questions_q_id_key` UNIQUE (`q_id`),
    KEY `idx_questions_created_by` (`created_by`, `created_at`),
    KEY `idx_questions_doc_status` (`doc_id`, `status`, `created_at`),
    KEY `idx_questions_pm_id` (`pm_id`, `status`),
    KEY `idx_questions_project_id` (`project_id`, `status`, `created_at`),
    UNIQUE KEY `idx_questions_q_id` (`q_id`),
    KEY `idx_questions_status` (`status`),
    UNIQUE KEY `ux_questions_doc` (`doc_id`),
    CONSTRAINT `questions_status_check` CHECK (`status` IN ('pending', 'done')),
    CONSTRAINT `questions_created_by_fkey` FOREIGN KEY (`created_by`) REFERENCES `users` (`user_id`),
    CONSTRAINT `questions_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE,
    CONSTRAINT `questions_pm_id_fkey` FOREIGN KEY (`pm_id`) REFERENCES `users` (`user_id`),
    CONSTRAINT `questions_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `register_context_failures` (
    `id` BIGINT NOT NULL AUTO_INCREMENT,
    `recorded_at` VARCHAR(64) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `correlation_id` VARCHAR(191) NOT NULL,
    `boundary` VARCHAR(32) NOT NULL,
    `action_scope_run` LONGTEXT,
    `action_scope_token` LONGTEXT,
    `action_scope_request` LONGTEXT,
    `project_run` LONGTEXT NOT NULL,
    `project_token` LONGTEXT,
    `group_run` LONGTEXT NOT NULL,
    `group_token_db` LONGTEXT,
    `group_token_resolved` LONGTEXT,
    `doc_ref_run` LONGTEXT NOT NULL,
    `doc_ref_token` LONGTEXT,
    `prev_doc_id_request` LONGTEXT,
    `target_doc_id_request` LONGTEXT,
    `ai_run_id` LONGTEXT,
    `axis_first_mismatch` VARCHAR(16),
    `axes_all_mismatches` LONGTEXT,
    `token_id_hash` LONGTEXT,
    `expected_fingerprint` LONGTEXT,
    `actual_fingerprint` LONGTEXT,
    `binding_relaxed` INT DEFAULT 0 NOT NULL,
    `relaxed_axis` LONGTEXT,
    `status` INT,
    `code` LONGTEXT,
    `reason` LONGTEXT,
    `turn` INT,
    `notes` LONGTEXT,
    PRIMARY KEY (`id`),
    CONSTRAINT `uq_rcf_correlation_boundary` UNIQUE (`correlation_id`, `boundary`),
    KEY `idx_rcf_boundary_axis` (`boundary`, `axis_first_mismatch`),
    KEY `idx_rcf_recorded` (`recorded_at` DESC),
    KEY `idx_rcf_run_time` (`run_id`, `recorded_at` DESC),
    CONSTRAINT `ck_rcf_axis_pair` CHECK ((`axis_first_mismatch` IS NULL) = (`axes_all_mismatches` IS NULL)),
    CONSTRAINT `ck_rcf_live_rows_are_classified` CHECK (`boundary` = 'legacy_unclassified' OR `axis_first_mismatch` IS NOT NULL AND `action_scope_run` IS NOT NULL AND `action_scope_token` IS NOT NULL AND `project_token` IS NOT NULL AND `group_token_resolved` IS NOT NULL AND `doc_ref_token` IS NOT NULL),
    CONSTRAINT `ck_rcf_relaxed_axis_requires_flag` CHECK (`relaxed_axis` IS NULL OR `relaxed_axis` = 'doc'),
    CONSTRAINT `ck_rcf_relaxed_requires_axis` CHECK ((`binding_relaxed` = 1) = (`relaxed_axis` IS NOT NULL)),
    CONSTRAINT `register_context_failures_axis_first_mismatch_check` CHECK (`axis_first_mismatch` IS NULL OR `axis_first_mismatch` IN ('action', 'project', 'group', 'doc')),
    CONSTRAINT `register_context_failures_binding_relaxed_check` CHECK (`binding_relaxed` IN (0, 1)),
    CONSTRAINT `register_context_failures_boundary_check` CHECK (`boundary` IN ('register_dispatch', 'inbox', 'legacy_unclassified')),
    CONSTRAINT `register_context_failures_run_id_fkey` FOREIGN KEY (`run_id`) REFERENCES `ai_invoke_runs` (`run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `review_dry_run_receipts` (
    `receipt_id` VARCHAR(96) NOT NULL,
    `token_id` VARCHAR(255) NOT NULL,
    `project_id` VARCHAR(255) NOT NULL,
    `group_id` VARCHAR(255),
    `doc_id` VARCHAR(255) NOT NULL,
    `revision_no` INT NOT NULL,
    `action_scope` LONGTEXT NOT NULL,
    `payload_identity` LONGTEXT NOT NULL,
    `issued_at` LONGTEXT NOT NULL,
    `expires_at` VARCHAR(64) NOT NULL,
    `used_at` LONGTEXT,
    `superseded_at` LONGTEXT,
    `encoding_provenance` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`receipt_id`),
    KEY `idx_review_dry_run_receipts_group_id` (`group_id`),
    KEY `idx_review_receipts_expiry` (`expires_at`),
    KEY `idx_review_receipts_target` (`doc_id`, `revision_no`),
    KEY `idx_review_receipts_token` (`token_id`),
    CONSTRAINT `review_dry_run_receipts_action_scope_check` CHECK (`action_scope` = 'review'),
    CONSTRAINT `review_dry_run_receipts_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE,
    CONSTRAINT `review_dry_run_receipts_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`),
    CONSTRAINT `review_dry_run_receipts_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`),
    CONSTRAINT `review_dry_run_receipts_token_id_fkey` FOREIGN KEY (`token_id`) REFERENCES `tokens` (`token_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_case_evidence` (
    `evidence_id` VARCHAR(64) NOT NULL,
    `scenario_id` VARCHAR(64) NOT NULL,
    `case_id` VARCHAR(64) NOT NULL,
    `exec_id` VARCHAR(64),
    `link_state` VARCHAR(16) NOT NULL,
    `attachment_id` BIGINT NOT NULL,
    `kind` LONGTEXT NOT NULL,
    `content_sha256` VARCHAR(64),
    `created_by_kind` LONGTEXT NOT NULL,
    `legacy_tag` LONGTEXT,
    `state` LONGTEXT DEFAULT 'active' NOT NULL,
    `created_by` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`evidence_id`),
    KEY `idx_test_case_evidence_att` (`attachment_id`),
    KEY `idx_test_case_evidence_case` (`case_id`, `link_state`),
    KEY `idx_test_case_evidence_run` (`exec_id`, `content_sha256`),
    CONSTRAINT `test_case_evidence_check` CHECK ((`link_state` = 'bound') = (`exec_id` IS NOT NULL)),
    CONSTRAINT `test_case_evidence_created_by_kind_check` CHECK (`created_by_kind` IN ('server', 'ai', 'human', 'external')),
    CONSTRAINT `test_case_evidence_kind_check` CHECK (`kind` IN ('input', 'log', 'output', 'screenshot', 'file', 'url', 'manual_note')),
    CONSTRAINT `test_case_evidence_link_state_check` CHECK (`link_state` IN ('bound', 'unbound')),
    CONSTRAINT `test_case_evidence_state_check` CHECK (`state` IN ('active', 'delete_requested', 'deleted')),
    CONSTRAINT `test_case_evidence_case_id_fkey` FOREIGN KEY (`case_id`) REFERENCES `test_cases` (`case_id`),
    CONSTRAINT `test_case_evidence_exec_id_fkey` FOREIGN KEY (`exec_id`) REFERENCES `test_case_runs` (`exec_id`),
    CONSTRAINT `test_case_evidence_scenario_id_fkey` FOREIGN KEY (`scenario_id`) REFERENCES `test_scenarios` (`scenario_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_case_reviews` (
    `review_id` VARCHAR(64) NOT NULL,
    `case_id` VARCHAR(64) NOT NULL,
    `scenario_id` VARCHAR(64) NOT NULL,
    `exec_id` VARCHAR(64),
    `definition_version` INT NOT NULL,
    `verdict` LONGTEXT NOT NULL,
    `note` LONGTEXT,
    `reviewer_kind` LONGTEXT NOT NULL,
    `reviewer_name` LONGTEXT,
    `review_round_ref` LONGTEXT,
    `legacy_record` LONGTEXT,
    `created_at` VARCHAR(40) NOT NULL,
    PRIMARY KEY (`review_id`),
    KEY `idx_test_case_reviews_case` (`case_id`, `created_at`),
    KEY `idx_test_case_reviews_run` (`exec_id`),
    KEY `idx_test_case_reviews_scenario` (`scenario_id`, `created_at`),
    CONSTRAINT `test_case_reviews_definition_version_check` CHECK (`definition_version` >= 1),
    CONSTRAINT `test_case_reviews_reviewer_kind_check` CHECK (`reviewer_kind` IN ('ai', 'human')),
    CONSTRAINT `test_case_reviews_verdict_check` CHECK (`verdict` IN ('pass', 'fail')),
    CONSTRAINT `test_case_reviews_case_id_fkey` FOREIGN KEY (`case_id`) REFERENCES `test_cases` (`case_id`),
    CONSTRAINT `test_case_reviews_exec_id_fkey` FOREIGN KEY (`exec_id`) REFERENCES `test_case_runs` (`exec_id`),
    CONSTRAINT `test_case_reviews_scenario_id_fkey` FOREIGN KEY (`scenario_id`) REFERENCES `test_scenarios` (`scenario_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_runs` (
    `run_id` VARCHAR(191) NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `revision_no` INT NOT NULL,
    `status` LONGTEXT NOT NULL,
    `triggered_via` LONGTEXT NOT NULL,
    `runner_id` LONGTEXT NOT NULL,
    `case_total` INT DEFAULT 0 NOT NULL,
    `case_passed` INT DEFAULT 0 NOT NULL,
    `case_failed` INT DEFAULT 0 NOT NULL,
    `error` LONGTEXT,
    `picked_at` LONGTEXT,
    `started_at` LONGTEXT,
    `finished_at` LONGTEXT,
    `port` INT,
    `tsr_doc_id` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `source_root` LONGTEXT,
    `source_root_kind` LONGTEXT,
    `locale` LONGTEXT,
    `failure_origin` LONGTEXT,
    `failure_origin_reviewer_id` LONGTEXT,
    `failure_origin_findings` LONGTEXT,
    `failure_origin_comment` LONGTEXT,
    `failure_origin_reviewed_at` DATETIME(6),
    `failure_origin_ai_run_id` LONGTEXT,
    `failure_origin_actual_provider_id` LONGTEXT,
    `failure_origin_actual_provider_name` LONGTEXT,
    `contract_version` INT,
    `overall` LONGTEXT,
    `result_meta` LONGTEXT,
    PRIMARY KEY (`run_id`),
    KEY `idx_test_runs_doc` (`doc_id`, `created_at`(191) DESC),
    KEY `idx_test_runs_tsr_doc_id` (`tsr_doc_id`),
    CONSTRAINT `test_runs_status_check` CHECK (`status` IN ('running', 'passed', 'failed', 'cancelling', 'cancelled')),
    CONSTRAINT `test_runs_triggered_via_check` CHECK (`triggered_via` IN ('ui', 'token', 'chat')),
    CONSTRAINT `test_runs_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE,
    CONSTRAINT `test_runs_tsr_doc_id_fkey` FOREIGN KEY (`tsr_doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr_commit_ledger` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `group_id` VARCHAR(191) NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `state` LONGTEXT DEFAULT 'no_commit' NOT NULL,
    `commit_sha` LONGTEXT,
    `commit_subject` LONGTEXT,
    `skip_reason` LONGTEXT,
    `cancel_commit` LONGTEXT,
    `cancel_reason` LONGTEXT,
    `canceled_at` LONGTEXT,
    `cancel_attempt_log` LONGTEXT DEFAULT '[]' NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `restored_from_id` INT,
    `reopened_terminal_at` LONGTEXT,
    `attempt_id` VARCHAR(64),
    `node_key` LONGTEXT,
    PRIMARY KEY (`id`),
    UNIQUE KEY `idx_trl_attempt` (`attempt_id`),
    KEY `idx_trl_doc` (`doc_id`, `id` DESC),
    KEY `idx_trl_group` (`group_id`, `id` DESC),
    CONSTRAINT `tr_commit_ledger_cancel_reason_check` CHECK (`cancel_reason` IS NULL OR `cancel_reason` = 'empty_revert'),
    CONSTRAINT `tr_commit_ledger_check` CHECK ((`commit_sha` IS NULL) = (`state` = 'no_commit')),
    CONSTRAINT `tr_commit_ledger_check1` CHECK (`skip_reason` IS NULL OR `state` = 'no_commit'),
    CONSTRAINT `tr_commit_ledger_check2` CHECK (`cancel_commit` IS NULL OR `state` = 'canceled'),
    CONSTRAINT `tr_commit_ledger_check3` CHECK (`cancel_reason` IS NULL OR `state` = 'canceled'),
    CONSTRAINT `tr_commit_ledger_check4` CHECK (`canceled_at` IS NULL OR `state` = 'canceled'),
    CONSTRAINT `tr_commit_ledger_skip_reason_check` CHECK (`skip_reason` IS NULL OR `skip_reason` IN ('no_changes', 'artifacts_only', 'git_inactive', 'no_worktree', 'git_busy', 'commit_failed')),
    CONSTRAINT `tr_commit_ledger_state_check` CHECK (`state` IN ('no_commit', 'live', 'canceled')),
    CONSTRAINT `tr_commit_ledger_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE,
    CONSTRAINT `tr_commit_ledger_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr_self_check_runs` (
    `self_check_run_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `tr_doc_id` VARCHAR(191),
    `requested_by` VARCHAR(191),
    `policy_version` LONGTEXT NOT NULL,
    `program` LONGTEXT NOT NULL,
    `args_json` LONGTEXT NOT NULL,
    `resolved_executable_path` LONGTEXT NOT NULL,
    `resolved_executable_name` LONGTEXT NOT NULL,
    `executable_origin` LONGTEXT NOT NULL,
    `cwd_relative` LONGTEXT NOT NULL,
    `timeout_seconds` INT NOT NULL,
    `env_keys_json` LONGTEXT NOT NULL,
    `status` VARCHAR(32) NOT NULL,
    `active_key` VARCHAR(64),
    `exit_code` INT,
    `timed_out` INT DEFAULT 0 NOT NULL,
    `cancel_requested` INT DEFAULT 0 NOT NULL,
    `stdout_tail` LONGTEXT,
    `stderr_tail` LONGTEXT,
    `source_head_before` LONGTEXT,
    `source_head_after` LONGTEXT,
    `source_branch_before` LONGTEXT,
    `source_branch_after` LONGTEXT,
    `source_refs_hash_before` VARCHAR(64),
    `source_refs_hash_after` VARCHAR(64),
    `source_index_hash_before` VARCHAR(64),
    `source_index_hash_after` VARCHAR(64),
    `source_status_hash_before` VARCHAR(64),
    `source_status_hash_after` VARCHAR(64),
    `index_lock_before` INT,
    `index_lock_after` INT,
    `source_changed_during_run` INT DEFAULT 0 NOT NULL,
    `worktree_state_changed` INT DEFAULT 0 NOT NULL,
    `source_lock_holder` LONGTEXT,
    `process_owner_kind` LONGTEXT,
    `target_pid` BIGINT,
    `target_start_identity` LONGTEXT,
    `supervisor_pid` BIGINT,
    `supervisor_start_identity` LONGTEXT,
    `recovery_state` VARCHAR(32) DEFAULT 'none' NOT NULL,
    `recovery_reason` LONGTEXT,
    `error_code` LONGTEXT,
    `cleanup_pending` INT DEFAULT 0 NOT NULL,
    `cleanup_error` LONGTEXT,
    `created_at` VARCHAR(40) NOT NULL,
    `started_at` LONGTEXT,
    `finished_at` VARCHAR(40),
    `updated_at` LONGTEXT NOT NULL,
    `owner_token_id` VARCHAR(191),
    `draft_doc_ref` LONGTEXT,
    `linked_at` LONGTEXT,
    `owner_instance_id` LONGTEXT,
    `owner_marker` LONGTEXT,
    `attempt_id` LONGTEXT,
    `input_commit` LONGTEXT,
    `result_summary` LONGTEXT,
    `environment_evidence` LONGTEXT,
    `host_node_key` LONGTEXT,
    `cpu_reservation` INT,
    `cpu_share_requested` INT,
    `enqueued_at` LONGTEXT,
    `snapshot_path` LONGTEXT,
    `queue_key` VARCHAR(191),
    `queue_lease_owner` LONGTEXT,
    `queue_lease_until` LONGTEXT,
    `queue_requeue_count` INT DEFAULT 0 NOT NULL,
    `queue_order` VARCHAR(40),
    `queue_claimed_at` LONGTEXT,
    `verify_stage_key` VARCHAR(64),
    `verify_max_runs` INT,
    `verify_timeout_sec` INT,
    `verify_started_count` INT DEFAULT 0 NOT NULL,
    `command_ram_mb` INT,
    `copy_key` LONGTEXT,
    PRIMARY KEY (`self_check_run_id`),
    CONSTRAINT `tr_self_check_runs_active_key_key` UNIQUE (`active_key`),
    KEY `idx_selfcheck_doc_created` (`tr_doc_id`, `created_at` DESC, `self_check_run_id` DESC),
    KEY `idx_selfcheck_finished` (`finished_at`),
    KEY `idx_selfcheck_owner_created` (`owner_token_id`, `created_at` DESC, `self_check_run_id` DESC),
    KEY `idx_selfcheck_project_group_status` (`project_id`, `group_id`, `status`),
    KEY `idx_selfcheck_queue` (`status`, `queue_order`),
    KEY `idx_selfcheck_queue_key` (`queue_key`, `status`),
    KEY `idx_selfcheck_recovery` (`recovery_state`, `project_id`),
    KEY `idx_selfcheck_verify_stage` (`verify_stage_key`),
    KEY `idx_tr_self_check_runs_group_id` (`group_id`),
    CONSTRAINT `ck_selfcheck_owner` CHECK (`tr_doc_id` IS NOT NULL OR `owner_token_id` IS NOT NULL AND `draft_doc_ref` IS NOT NULL),
    CONSTRAINT `tr_self_check_runs_active_key_check` CHECK (`active_key` IS NULL OR `active_key` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `tr_self_check_runs_cancel_requested_check` CHECK (`cancel_requested` IN (0, 1)),
    CONSTRAINT `tr_self_check_runs_cleanup_pending_check` CHECK (`cleanup_pending` IN (0, 1)),
    CONSTRAINT `tr_self_check_runs_index_lock_after_check` CHECK (`index_lock_after` IS NULL OR `index_lock_after` IN (0, 1)),
    CONSTRAINT `tr_self_check_runs_index_lock_before_check` CHECK (`index_lock_before` IS NULL OR `index_lock_before` IN (0, 1)),
    CONSTRAINT `tr_self_check_runs_queue_requeue_count_check` CHECK (`queue_requeue_count` >= 0),
    CONSTRAINT `tr_self_check_runs_recovery_state_check` CHECK (`recovery_state` IN ('none', 'recovering', 'incomplete', 'recovered')),
    CONSTRAINT `tr_self_check_runs_source_changed_during_run_check` CHECK (`source_changed_during_run` IN (0, 1)),
    CONSTRAINT `tr_self_check_runs_source_index_hash_after_check` CHECK (`source_index_hash_after` IS NULL OR `source_index_hash_after` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `tr_self_check_runs_source_index_hash_before_check` CHECK (`source_index_hash_before` IS NULL OR `source_index_hash_before` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `tr_self_check_runs_source_refs_hash_after_check` CHECK (`source_refs_hash_after` IS NULL OR `source_refs_hash_after` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `tr_self_check_runs_source_refs_hash_before_check` CHECK (`source_refs_hash_before` IS NULL OR `source_refs_hash_before` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `tr_self_check_runs_source_status_hash_after_check` CHECK (`source_status_hash_after` IS NULL OR `source_status_hash_after` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `tr_self_check_runs_source_status_hash_before_check` CHECK (`source_status_hash_before` IS NULL OR `source_status_hash_before` REGEXP '(?s)^[0-9a-f]{64}(?!.)'),
    CONSTRAINT `tr_self_check_runs_status_check` CHECK (`status` IN ('queued', 'pending', 'running', 'completed', 'failed', 'cancelled')),
    CONSTRAINT `tr_self_check_runs_timed_out_check` CHECK (`timed_out` IN (0, 1)),
    CONSTRAINT `tr_self_check_runs_timeout_seconds_check` CHECK (`timeout_seconds` > 0),
    CONSTRAINT `tr_self_check_runs_worktree_state_changed_check` CHECK (`worktree_state_changed` IN (0, 1)),
    CONSTRAINT `tr_self_check_runs_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `tr_self_check_runs_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE,
    CONSTRAINT `tr_self_check_runs_requested_by_fkey` FOREIGN KEY (`requested_by`) REFERENCES `users` (`user_id`) ON DELETE SET NULL,
    CONSTRAINT `tr_self_check_runs_tr_doc_id_fkey` FOREIGN KEY (`tr_doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tv_scenarios` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `tv_doc_id` VARCHAR(191) NOT NULL,
    `scenario_idx` INT NOT NULL,
    `source` LONGTEXT DEFAULT 'worker' NOT NULL,
    `title` LONGTEXT NOT NULL,
    `result` LONGTEXT,
    `note` LONGTEXT,
    `disabled` INT DEFAULT 0 NOT NULL,
    `disabled_reason` LONGTEXT,
    `meta` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    CONSTRAINT `tv_scenarios_tv_doc_id_scenario_idx_key` UNIQUE (`tv_doc_id`, `scenario_idx`),
    KEY `idx_tv_scenarios_tv_doc` (`tv_doc_id`),
    CONSTRAINT `tv_scenarios_tv_doc_id_fkey` FOREIGN KEY (`tv_doc_id`) REFERENCES `documents` (`doc_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workflow_events` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `event_type` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191),
    `document_id` INT,
    `actor_user_id` VARCHAR(191) NOT NULL,
    `from_state` LONGTEXT,
    `to_state` LONGTEXT,
    `metadata` LONGTEXT,
    `created_at` VARCHAR(191) DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_workflow_events_document_created` (`document_id`, `created_at` DESC),
    KEY `idx_workflow_events_group_created` (`group_id`, `created_at` DESC),
    KEY `idx_workflow_events_project_created` (`project_id`, `created_at` DESC),
    KEY `idx_workflow_events_type_created` (`event_type`, `created_at` DESC),
    CONSTRAINT `workflow_events_actor_user_id_fkey` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`user_id`),
    CONSTRAINT `workflow_events_document_id_fkey` FOREIGN KEY (`document_id`) REFERENCES `documents` (`id`),
    CONSTRAINT `workflow_events_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`),
    CONSTRAINT `workflow_events_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workflow_return_point_docs` (
    `return_point_id` INT NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `seq` INT NOT NULL,
    `prev_status` LONGTEXT NOT NULL,
    `fingerprint` LONGTEXT NOT NULL,
    PRIMARY KEY (`return_point_id`, `doc_id`),
    KEY `idx_workflow_return_point_docs_doc_id` (`doc_id`),
    KEY `idx_wrpd_rp_seq` (`return_point_id`, `seq`),
    CONSTRAINT `workflow_return_point_docs_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE,
    CONSTRAINT `workflow_return_point_docs_return_point_id_fkey` FOREIGN KEY (`return_point_id`) REFERENCES `workflow_return_points` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workflow_sequence_items` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `sequence_id` INT NOT NULL,
    `item_seq` INT NOT NULL,
    `type` LONGTEXT NOT NULL,
    `label` LONGTEXT NOT NULL,
    `doc_class` LONGTEXT NOT NULL,
    `sort_order` INT NOT NULL,
    `result_doc_id` VARCHAR(191),
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `note` LONGTEXT DEFAULT '' NOT NULL,
    `source_doc_id` VARCHAR(191),
    `source_revision_no` INT,
    `provider_id` LONGTEXT,
    `provider_display_name` VARCHAR(191),
    `review_count` INT DEFAULT 0 NOT NULL,
    `reviewer_provider_id` LONGTEXT,
    `reviewer_provider_display_name` VARCHAR(191),
    `pre_instruction_text` LONGTEXT,
    `pre_instruction_attachment_json` LONGTEXT,
    `source_wp_card_id` VARCHAR(128),
    PRIMARY KEY (`id`),
    CONSTRAINT `workflow_sequence_items_new_sequence_id_item_seq_key1` UNIQUE (`sequence_id`, `item_seq`),
    KEY `idx_wfseq_items_seq_order` (`sequence_id`, `sort_order`),
    KEY `idx_workflow_sequence_items_source_doc_id` (`source_doc_id`),
    UNIQUE KEY `uq_wfseq_items_result_doc` (`result_doc_id`),
    CONSTRAINT `ck_wfseq_items_provider_pair` CHECK (`provider_display_name` IS NULL OR `provider_id` IS NOT NULL),
    CONSTRAINT `ck_wfseq_items_reviewer_pair` CHECK (`reviewer_provider_display_name` IS NULL OR `reviewer_provider_id` IS NOT NULL),
    CONSTRAINT `workflow_sequence_items_new_result_doc_id_fkey` FOREIGN KEY (`result_doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE SET NULL,
    CONSTRAINT `workflow_sequence_items_new_sequence_id_fkey1` FOREIGN KEY (`sequence_id`) REFERENCES `workflow_sequences` (`id`) ON DELETE CASCADE,
    CONSTRAINT `workflow_sequence_items_source_doc_id_fkey` FOREIGN KEY (`source_doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_invoke_document_review_loops` (
    `run_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `doc_ref` VARCHAR(191) NOT NULL,
    `review_count` INT NOT NULL,
    `reviewer_provider_id` VARCHAR(191) NOT NULL,
    `review_criteria` LONGTEXT NOT NULL,
    `rework_provider_id` VARCHAR(191) NOT NULL,
    `rework_timeout_sec` INT NOT NULL,
    `rework_message` LONGTEXT DEFAULT '' NOT NULL,
    `failure_restart_max_attempts` INT NOT NULL,
    `total_timeout_sec` INT NOT NULL,
    `review_baseline_id` BIGINT DEFAULT 0 NOT NULL,
    `baseline_revision_no` INT NOT NULL,
    `starts_with_rework` BOOLEAN DEFAULT FALSE NOT NULL,
    `started_at` LONGTEXT NOT NULL,
    `deadline_at` LONGTEXT NOT NULL,
    `round_no` INT DEFAULT 1 NOT NULL,
    `current_stage` LONGTEXT NOT NULL,
    `stop_reason` LONGTEXT,
    `stop_detail` LONGTEXT,
    `last_hop_kind` LONGTEXT,
    `last_hop_outcome` LONGTEXT,
    `attempts_used` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `card_dismissed_at` LONGTEXT,
    PRIMARY KEY (`run_id`),
    KEY `idx_aidrl_doc_updated` (`doc_ref`, `updated_at`(191)),
    KEY `idx_aidrl_group_updated` (`group_id`, `updated_at`(191)),
    CONSTRAINT `ai_invoke_document_review_lo_failure_restart_max_attempts_check` CHECK (`failure_restart_max_attempts` IN (-1, 0, 1, 2)),
    CONSTRAINT `ai_invoke_document_review_loops_attempts_used_check` CHECK (`attempts_used` >= 0),
    CONSTRAINT `ai_invoke_document_review_loops_baseline_revision_no_check` CHECK (`baseline_revision_no` >= 0),
    CONSTRAINT `ai_invoke_document_review_loops_check` CHECK (`current_stage` <> 'stopped' AND `stop_reason` IS NULL AND `stop_detail` IS NULL OR `current_stage` = 'stopped' AND `stop_reason` IS NOT NULL),
    CONSTRAINT `ai_invoke_document_review_loops_check1` CHECK (`stop_reason` IS NULL OR `stop_reason` = 'review_passed' AND `stop_detail` IS NULL OR `stop_reason` <> 'review_passed' AND `stop_detail` IS NOT NULL),
    CONSTRAINT `ai_invoke_document_review_loops_check2` CHECK ((`last_hop_kind` IS NULL) = (`last_hop_outcome` IS NULL)),
    CONSTRAINT `ai_invoke_document_review_loops_current_stage_check` CHECK (`current_stage` IN ('rework', 'review', 'stopped')),
    CONSTRAINT `ai_invoke_document_review_loops_last_hop_kind_check` CHECK (`last_hop_kind` IS NULL OR `last_hop_kind` IN ('rework', 'review')),
    CONSTRAINT `ai_invoke_document_review_loops_last_hop_outcome_check` CHECK (`last_hop_outcome` IS NULL OR `last_hop_outcome` IN ('succeeded', 'failed')),
    CONSTRAINT `ai_invoke_document_review_loops_review_baseline_id_check` CHECK (`review_baseline_id` >= 0),
    CONSTRAINT `ai_invoke_document_review_loops_review_count_check` CHECK (`review_count` = -1 OR `review_count` >= 1),
    CONSTRAINT `ai_invoke_document_review_loops_review_criteria_check` CHECK (`review_criteria` IN ('document_type_default', 'last_rejection_only')),
    CONSTRAINT `ai_invoke_document_review_loops_rework_timeout_sec_check` CHECK (`rework_timeout_sec` IN (1800, 3600, 7200)),
    CONSTRAINT `ai_invoke_document_review_loops_round_no_check` CHECK (`round_no` >= 1),
    CONSTRAINT `ai_invoke_document_review_loops_stop_reason_check` CHECK (`stop_reason` IS NULL OR `stop_reason` IN ('review_passed', 'review_count_exhausted', 'retry_exhausted', 'total_timeout', 'review_verdict_hold', 'restart_orphaned', 'review_stalled')),
    CONSTRAINT `ai_invoke_document_review_loops_total_timeout_sec_check` CHECK (`total_timeout_sec` IN (3600, 7200, 14400)),
    CONSTRAINT `ai_invoke_document_review_loops_doc_ref_fkey` FOREIGN KEY (`doc_ref`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_invoke_document_review_loops_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_invoke_document_review_loops_reviewer_provider_id_fkey` FOREIGN KEY (`reviewer_provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE RESTRICT,
    CONSTRAINT `ai_invoke_document_review_loops_rework_provider_id_fkey` FOREIGN KEY (`rework_provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `ai_invoke_paused_chains` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `group_id` VARCHAR(191) NOT NULL,
    `doc_ref` VARCHAR(191) NOT NULL,
    `mode` LONGTEXT DEFAULT 'continuous' NOT NULL,
    `paused_by` VARCHAR(191) NOT NULL,
    `paused_at` LONGTEXT NOT NULL,
    `continuation_target_seq` INT,
    `docs_target` INT,
    `docs_reached` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `chain_id` LONGTEXT,
    `chain_docs_target` INT,
    `chain_docs_reached` INT DEFAULT 0 NOT NULL,
    `continuation_base_provider_id` VARCHAR(191),
    `continuation_provider_overrides` LONGTEXT,
    `continuation_default_note` LONGTEXT,
    `continuation_note_overrides` LONGTEXT,
    `stop_kind` LONGTEXT,
    `stop_code` LONGTEXT,
    `stop_run_id` LONGTEXT,
    `stop_last_message_excerpt` LONGTEXT,
    `continuation_instruction_mode` LONGTEXT,
    `continuation_auto_approve_item_seqs` LONGTEXT,
    `continuation_step_timeout_sec` INT,
    `continuation_provider_pinned` INT,
    `continuation_review_count_overrides` LONGTEXT,
    `continuation_reviewer_overrides` LONGTEXT,
    `continuation_restart_max_attempts` INT,
    `continuation_work_executor_provider_id` VARCHAR(191),
    `requested_ai_group_id` LONGTEXT,
    `continuation_reworker_provider_id` LONGTEXT,
    PRIMARY KEY (`id`),
    CONSTRAINT `ai_invoke_paused_chains_group_id_key` UNIQUE (`group_id`),
    KEY `idx_ai_invoke_paused_chains_doc_ref` (`doc_ref`),
    KEY `idx_aipc_paused_by` (`paused_by`),
    CONSTRAINT `ai_invoke_paused_chains_mode_check` CHECK (`mode` = 'continuous'),
    CONSTRAINT `ai_invoke_paused_chains_continuation_base_provider_id_fkey` FOREIGN KEY (`continuation_base_provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE SET NULL,
    CONSTRAINT `ai_invoke_paused_chains_continuation_work_executor_provide_fkey` FOREIGN KEY (`continuation_work_executor_provider_id`) REFERENCES `ai_providers` (`provider_id`) ON DELETE SET NULL,
    CONSTRAINT `ai_invoke_paused_chains_doc_ref_fkey` FOREIGN KEY (`doc_ref`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_invoke_paused_chains_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE,
    CONSTRAINT `ai_invoke_paused_chains_paused_by_fkey` FOREIGN KEY (`paused_by`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `attachments` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `original_filename` LONGTEXT NOT NULL,
    `filename` VARCHAR(255) NOT NULL,
    `file_path` VARCHAR(512) NOT NULL,
    `size` BIGINT NOT NULL,
    `content_type` LONGTEXT DEFAULT 'application/octet-stream' NOT NULL,
    `content_sha256` VARCHAR(64) NOT NULL,
    `uploaded_by` VARCHAR(191),
    `uploaded_at` LONGTEXT NOT NULL,
    `is_legacy_migrated` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `test_evidence` LONGTEXT,
    PRIMARY KEY (`id`),
    KEY `idx_attachments_doc_sha` (`doc_id`, `content_sha256`),
    KEY `idx_attachments_doc_uploaded` (`doc_id`, `uploaded_at`(191), `filename`),
    KEY `idx_attachments_uploaded_by` (`uploaded_by`),
    UNIQUE KEY `ux_attachments_doc_filename` (`doc_id`, `filename`),
    UNIQUE KEY `ux_attachments_file_path` (`file_path`),
    CONSTRAINT `attachments_content_sha256_check` CHECK (CHAR_LENGTH(`content_sha256`) = 64),
    CONSTRAINT `attachments_file_path_check` CHECK (`file_path` NOT LIKE '/%'),
    CONSTRAINT `attachments_size_check` CHECK (`size` >= 0),
    CONSTRAINT `attachments_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE,
    CONSTRAINT `attachments_uploaded_by_fkey` FOREIGN KEY (`uploaded_by`) REFERENCES `users` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `conversation_backward_page_audit` (
    `id` BIGINT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `participant_key` LONGTEXT NOT NULL,
    `actor_kind` LONGTEXT NOT NULL,
    `before_seq` INT NOT NULL,
    `returned_count` INT NOT NULL,
    `created_at` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_conversation_backward_audit_doc_created` (`doc_id`, `created_at` DESC),
    CONSTRAINT `conversation_backward_page_audit_before_seq_check` CHECK (`before_seq` >= 1),
    CONSTRAINT `conversation_backward_page_audit_returned_count_check` CHECK (`returned_count` >= 0),
    CONSTRAINT `conversation_backward_page_audit_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `conversation_docs` (
    `doc_id` VARCHAR(191) NOT NULL,
    `migration_state` VARCHAR(191) DEFAULT 'pending' NOT NULL,
    `intro` LONGTEXT,
    `failure_reason` LONGTEXT,
    `turns_migrated` INT DEFAULT 0 NOT NULL,
    `lock_owner` LONGTEXT,
    `lock_acquired_at` LONGTEXT,
    `migrated_at` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`doc_id`),
    KEY `idx_conversation_docs_state` (`migration_state`),
    CONSTRAINT `conversation_docs_migration_state_check` CHECK (`migration_state` IN ('pending', 'in_progress', 'migrated', 'failed')),
    CONSTRAINT `conversation_docs_turns_migrated_check` CHECK (`turns_migrated` >= 0),
    CONSTRAINT `conversation_docs_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `conversation_participants` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `participant_key` VARCHAR(191) NOT NULL,
    `kind` LONGTEXT NOT NULL,
    `display_name` LONGTEXT,
    `first_seen_seq` INT DEFAULT 0 NOT NULL,
    `last_read_seq` INT DEFAULT 0 NOT NULL,
    `last_viewed_seq` INT DEFAULT 0 NOT NULL,
    `last_written_seq` INT DEFAULT 0 NOT NULL,
    `last_seen_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    UNIQUE KEY `ux_conversation_participants_doc_key` (`doc_id`, `participant_key`),
    CONSTRAINT `conversation_participants_check` CHECK (`last_viewed_seq` <= `last_read_seq`),
    CONSTRAINT `conversation_participants_first_seen_seq_check` CHECK (`first_seen_seq` >= 0),
    CONSTRAINT `conversation_participants_kind_check` CHECK (`kind` IN ('user', 'ai')),
    CONSTRAINT `conversation_participants_last_read_seq_check` CHECK (`last_read_seq` >= 0),
    CONSTRAINT `conversation_participants_last_viewed_seq_check` CHECK (`last_viewed_seq` >= 0),
    CONSTRAINT `conversation_participants_last_written_seq_check` CHECK (`last_written_seq` >= 0),
    CONSTRAINT `conversation_participants_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `conversation_turns` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `seq` INT NOT NULL,
    `speaker` LONGTEXT NOT NULL,
    `participant_key` VARCHAR(191) NOT NULL,
    `display_name` LONGTEXT,
    `locale` LONGTEXT,
    `body` LONGTEXT NOT NULL,
    `body_hash` LONGTEXT NOT NULL,
    `based_on_seq` INT DEFAULT 0 NOT NULL,
    `stale_since_seq` INT,
    `source_run_id` VARCHAR(191),
    `idempotency_key` LONGTEXT NOT NULL,
    `idempotency_hash` VARCHAR(191) NOT NULL,
    `created_at` VARCHAR(191) NOT NULL,
    `message_version` INT DEFAULT 1 NOT NULL,
    `edited_at` VARCHAR(40),
    `deleted_at` VARCHAR(40),
    `audio_id` VARCHAR(64),
    PRIMARY KEY (`id`),
    KEY `idx_conversation_turns_created_at` (`created_at` DESC),
    KEY `idx_conversation_turns_doc_participant` (`doc_id`, `participant_key`),
    KEY `idx_conversation_turns_run` (`source_run_id`),
    UNIQUE KEY `ux_conversation_turns_doc_seq` (`doc_id`, `seq`),
    UNIQUE KEY `ux_conversation_turns_idem` (`doc_id`, `idempotency_hash`),
    CONSTRAINT `conversation_turns_based_on_seq_check` CHECK (`based_on_seq` >= 0),
    CONSTRAINT `conversation_turns_body_hash_check` CHECK (CHAR_LENGTH(`body_hash`) = 64),
    CONSTRAINT `conversation_turns_idempotency_hash_check` CHECK (CHAR_LENGTH(`idempotency_hash`) = 64),
    CONSTRAINT `conversation_turns_locale_check` CHECK (`locale` IS NULL OR `locale` IN ('ko', 'en', 'ja')),
    CONSTRAINT `conversation_turns_seq_check` CHECK (`seq` >= 1),
    CONSTRAINT `conversation_turns_speaker_check` CHECK (`speaker` IN ('user', 'ai')),
    CONSTRAINT `conversation_turns_stale_since_seq_check` CHECK (`stale_since_seq` IS NULL OR `stale_since_seq` >= 1),
    CONSTRAINT `conversation_turns_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_mention_copies` (
    `user_id` VARCHAR(191) NOT NULL,
    `doc_id` VARCHAR(191) NOT NULL,
    `mention_kind` LONGTEXT NOT NULL,
    `copied_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    PRIMARY KEY (`user_id`, `doc_id`),
    KEY `idx_document_mention_copies_doc_id` (`doc_id`),
    CONSTRAINT `document_mention_copies_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_review_round_claims` (
    `review_run_id` VARCHAR(96) NOT NULL,
    `doc_id` VARCHAR(255) NOT NULL,
    `revision_no` INT NOT NULL,
    `token_id` LONGTEXT,
    `claimed_at` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`review_run_id`, `doc_id`, `revision_no`),
    KEY `idx_review_round_claims_target` (`doc_id`, `revision_no`),
    CONSTRAINT `document_review_round_claims_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_reviews` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `revision_no` INT DEFAULT 0 NOT NULL,
    `reviewer_id` LONGTEXT NOT NULL,
    `verdict` LONGTEXT DEFAULT 'issues' NOT NULL,
    `findings` LONGTEXT DEFAULT '[]' NOT NULL,
    `comment` LONGTEXT,
    `reviewed_at` LONGTEXT NOT NULL,
    `created_at` VARCHAR(191) DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    `updated_at` LONGTEXT DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    `review_run_id` VARCHAR(191),
    `requested_provider_id` LONGTEXT,
    `actual_provider_id` LONGTEXT,
    `actual_provider_name` LONGTEXT,
    `provider_source` LONGTEXT,
    `attempt_no` INT,
    `fallback_used` BOOLEAN,
    `review_intent` LONGTEXT,
    `superseded_review_id` INT,
    PRIMARY KEY (`id`),
    KEY `idx_document_reviews_doc` (`doc_id`, `created_at` DESC),
    KEY `idx_document_reviews_run` (`review_run_id`),
    CONSTRAINT `document_reviews_review_intent_check` CHECK (`review_intent` IN ('normal', 'rerun')),
    CONSTRAINT `document_reviews_verdict_check` CHECK (`verdict` IN ('pass', 'issues', 'hold')),
    CONSTRAINT `document_reviews_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `document_revisions` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `doc_id` VARCHAR(191) NOT NULL,
    `revision_no` INT NOT NULL,
    `backup_path` LONGTEXT NOT NULL,
    `edit_reason` LONGTEXT NOT NULL,
    `linked_doc_id` LONGTEXT,
    `created_by` VARCHAR(191) NOT NULL,
    `created_at` VARCHAR(191) DEFAULT CONCAT(UTC_TIMESTAMP(6), '+00') NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_doc_revisions_created_at` (`created_at`),
    KEY `idx_doc_revisions_doc_id` (`doc_id`, `revision_no` DESC),
    CONSTRAINT `document_revisions_edit_reason_check` CHECK (`edit_reason` IN ('rejected', 'qna_followup', 'user_comment', 'worker_self')),
    CONSTRAINT `document_revisions_created_by_fkey` FOREIGN KEY (`created_by`) REFERENCES `users` (`user_id`),
    CONSTRAINT `document_revisions_doc_id_fkey` FOREIGN KEY (`doc_id`) REFERENCES `documents` (`doc_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `evidence_delete_claims` (
    `request_id` VARCHAR(64) NOT NULL,
    `owner` VARCHAR(64) NOT NULL,
    `heartbeat_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`request_id`),
    KEY `idx_edc_owner` (`owner`),
    CONSTRAINT `evidence_delete_claims_request_id_fkey` FOREIGN KEY (`request_id`) REFERENCES `evidence_delete_requests` (`request_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_assignments` (
    `group_id` VARCHAR(191) NOT NULL,
    `assigned_revision_no` INT NOT NULL,
    `assigned_at` LONGTEXT NOT NULL,
    `assigned_by` LONGTEXT,
    PRIMARY KEY (`group_id`),
    CONSTRAINT `graph_assignments_assigned_revision_no_check` CHECK (`assigned_revision_no` >= 1),
    CONSTRAINT `graph_assignments_group_id_assigned_revision_no_fkey` FOREIGN KEY (`group_id`, `assigned_revision_no`) REFERENCES `graph_revisions` (`group_id`, `revision_no`) ON DELETE CASCADE,
    CONSTRAINT `graph_assignments_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `groups` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_draft_edges` (
    `group_id` VARCHAR(191) NOT NULL,
    `edge_id` VARCHAR(64) NOT NULL,
    `ordinal` INT NOT NULL,
    `source_node_key` LONGTEXT NOT NULL,
    `target_node_key` LONGTEXT NOT NULL,
    `condition_json` LONGTEXT,
    PRIMARY KEY (`group_id`, `edge_id`),
    CONSTRAINT `graph_draft_edges_group_id_ordinal_key` UNIQUE (`group_id`, `ordinal`),
    CONSTRAINT `graph_draft_edges_ordinal_check` CHECK (`ordinal` >= 0),
    CONSTRAINT `graph_draft_edges_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `graph_drafts` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_draft_nodes` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `ordinal` INT NOT NULL,
    `node_type` LONGTEXT NOT NULL,
    `doc_type` LONGTEXT,
    `palette_item_id` LONGTEXT,
    `label` LONGTEXT NOT NULL,
    `assignee_kind` LONGTEXT,
    `assignee_user_id` LONGTEXT,
    `assignee_provider_id` LONGTEXT,
    PRIMARY KEY (`group_id`, `node_key`),
    CONSTRAINT `graph_draft_nodes_group_id_ordinal_key` UNIQUE (`group_id`, `ordinal`),
    CONSTRAINT `graph_draft_nodes_assignee_kind_check` CHECK (`assignee_kind` IS NULL OR `assignee_kind` IN ('human', 'ai')),
    CONSTRAINT `graph_draft_nodes_check` CHECK (`node_type` = 'document' AND `doc_type` IS NOT NULL OR `node_type` <> 'document' AND `doc_type` IS NULL),
    CONSTRAINT `graph_draft_nodes_check1` CHECK (`assignee_kind` IS NULL AND `assignee_user_id` IS NULL AND `assignee_provider_id` IS NULL OR `assignee_kind` = 'human' AND `assignee_user_id` IS NOT NULL OR `assignee_kind` = 'ai' AND `assignee_provider_id` IS NOT NULL),
    CONSTRAINT `graph_draft_nodes_node_type_check` CHECK (`node_type` IN ('document', 'gate', 'custom', 'exec', 'join')),
    CONSTRAINT `graph_draft_nodes_ordinal_check` CHECK (`ordinal` >= 0),
    CONSTRAINT `graph_draft_nodes_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `graph_drafts` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_attempts` (
    `attempt_id` VARCHAR(64) NOT NULL,
    `run_id` VARCHAR(64) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `revision_no` INT NOT NULL,
    `status` LONGTEXT NOT NULL,
    `active_node_key` VARCHAR(200),
    `invalidated_reason` LONGTEXT,
    `input_commit` LONGTEXT,
    `created_at` VARCHAR(40) NOT NULL,
    `ended_at` LONGTEXT,
    `result_commit` LONGTEXT,
    `integration_status` LONGTEXT,
    `integration_reason` LONGTEXT,
    `integrated_commit` LONGTEXT,
    `input_source` LONGTEXT,
    `input_attempt_ids` LONGTEXT,
    PRIMARY KEY (`attempt_id`),
    UNIQUE KEY `idx_graph_node_attempts_active` (`run_id`, `active_node_key`),
    KEY `idx_graph_node_attempts_node` (`run_id`, `node_key`, `created_at`),
    CONSTRAINT `graph_node_attempts_check` CHECK (`active_node_key` IS NULL OR `active_node_key` = `node_key`),
    CONSTRAINT `graph_node_attempts_run_id_fkey` FOREIGN KEY (`run_id`) REFERENCES `graph_runs` (`run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_node_runs` (
    `run_id` VARCHAR(64) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `status` LONGTEXT NOT NULL,
    `result_doc_id` VARCHAR(191),
    `root_bound` INT DEFAULT 0 NOT NULL,
    `opened_at` LONGTEXT,
    `finished_at` LONGTEXT,
    `dispatch_token_issued` INT,
    `dispatch_issued_to` LONGTEXT,
    `dispatch_mention_id` LONGTEXT,
    `dispatch_error_code` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    `stage` LONGTEXT,
    `instruction_doc_id` LONGTEXT,
    `result_event_floor` BIGINT,
    PRIMARY KEY (`run_id`, `node_key`),
    UNIQUE KEY `idx_graph_node_runs_result_doc` (`run_id`, `result_doc_id`),
    CONSTRAINT `graph_node_runs_check` CHECK (`dispatch_token_issued` IS NOT NULL OR `dispatch_issued_to` IS NULL AND `dispatch_mention_id` IS NULL AND `dispatch_error_code` IS NULL),
    CONSTRAINT `graph_node_runs_dispatch_token_issued_check` CHECK (`dispatch_token_issued` IS NULL OR `dispatch_token_issued` IN (0, 1)),
    CONSTRAINT `graph_node_runs_root_bound_check` CHECK (`root_bound` IN (0, 1)),
    CONSTRAINT `graph_node_runs_run_id_fkey` FOREIGN KEY (`run_id`) REFERENCES `graph_runs` (`run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_revision_nodes` (
    `group_id` VARCHAR(191) NOT NULL,
    `revision_no` INT NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `ordinal` INT NOT NULL,
    `node_type` LONGTEXT NOT NULL,
    `doc_type` LONGTEXT,
    `palette_item_id` LONGTEXT,
    `label` LONGTEXT NOT NULL,
    `assignee_kind` LONGTEXT,
    `assignee_user_id` LONGTEXT,
    `assignee_provider_id` LONGTEXT,
    PRIMARY KEY (`group_id`, `revision_no`, `node_key`),
    CONSTRAINT `graph_revision_nodes_group_id_revision_no_ordinal_key` UNIQUE (`group_id`, `revision_no`, `ordinal`),
    CONSTRAINT `graph_revision_nodes_assignee_kind_check` CHECK (`assignee_kind` IS NULL OR `assignee_kind` IN ('human', 'ai')),
    CONSTRAINT `graph_revision_nodes_check` CHECK (`node_type` = 'document' AND `doc_type` IS NOT NULL OR `node_type` <> 'document' AND `doc_type` IS NULL),
    CONSTRAINT `graph_revision_nodes_check1` CHECK (`assignee_kind` IS NULL AND `assignee_user_id` IS NULL AND `assignee_provider_id` IS NULL OR `assignee_kind` = 'human' AND `assignee_user_id` IS NOT NULL OR `assignee_kind` = 'ai' AND `assignee_provider_id` IS NOT NULL),
    CONSTRAINT `graph_revision_nodes_node_type_check` CHECK (`node_type` IN ('document', 'gate', 'custom', 'exec', 'join')),
    CONSTRAINT `graph_revision_nodes_ordinal_check` CHECK (`ordinal` >= 0),
    CONSTRAINT `graph_revision_nodes_group_id_revision_no_fkey` FOREIGN KEY (`group_id`, `revision_no`) REFERENCES `graph_revisions` (`group_id`, `revision_no`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_root_bindings` (
    `group_id` VARCHAR(191) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `doc_id` LONGTEXT NOT NULL,
    `doc_type` LONGTEXT NOT NULL,
    `bound_at_revision_no` INT NOT NULL,
    `bound_at` LONGTEXT NOT NULL,
    `bound_by` LONGTEXT,
    PRIMARY KEY (`group_id`),
    CONSTRAINT `graph_root_bindings_bound_at_revision_no_check` CHECK (`bound_at_revision_no` >= 1),
    CONSTRAINT `graph_root_bindings_doc_type_check` CHECK (`doc_type` IN ('R', 'B')),
    CONSTRAINT `graph_root_bindings_group_id_bound_at_revision_no_node_key_fkey` FOREIGN KEY (`group_id`, `bound_at_revision_no`, `node_key`) REFERENCES `graph_revision_nodes` (`group_id`, `revision_no`, `node_key`) ON DELETE CASCADE,
    CONSTRAINT `graph_root_bindings_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `graph_assignments` (`group_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_run_events` (
    `run_id` VARCHAR(64) NOT NULL,
    `event_seq` INT NOT NULL,
    `event_type` LONGTEXT NOT NULL,
    `node_key` LONGTEXT,
    `from_status` LONGTEXT,
    `to_status` LONGTEXT NOT NULL,
    `cause` LONGTEXT NOT NULL,
    `result_doc_id` LONGTEXT,
    `canvas_state` LONGTEXT,
    `actor_user_id` LONGTEXT,
    `reason` LONGTEXT,
    `payload_json` LONGTEXT NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`run_id`, `event_seq`),
    CONSTRAINT `graph_run_events_check` CHECK (`event_type` = 'graph_node_state_changed' AND `node_key` IS NOT NULL OR `event_type` = 'graph_run_status_changed' AND `node_key` IS NULL),
    CONSTRAINT `graph_run_events_event_seq_check` CHECK (`event_seq` >= 1),
    CONSTRAINT `graph_run_events_event_type_check` CHECK (`event_type` IN ('graph_run_status_changed', 'graph_node_state_changed')),
    CONSTRAINT `graph_run_events_run_id_fkey` FOREIGN KEY (`run_id`) REFERENCES `graph_runs` (`run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_run_policy_entries` (
    `run_id` VARCHAR(64) NOT NULL,
    `policy_key` VARCHAR(32) NOT NULL,
    `policy_value` VARCHAR(64) NOT NULL,
    `impl_version` VARCHAR(64) NOT NULL,
    PRIMARY KEY (`run_id`, `policy_key`),
    KEY `idx_graph_run_policy_impl` (`policy_key`, `policy_value`, `impl_version`),
    CONSTRAINT `graph_run_policy_entries_policy_key_check` CHECK (`policy_key` IN ('start_node', 'edge_condition', 'parallelism', 'join', 'report_pair', 'rejection_path', 'completion', 'gate_node', 'custom_node')),
    CONSTRAINT `graph_run_policy_entries_run_id_fkey` FOREIGN KEY (`run_id`) REFERENCES `graph_runs` (`run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_run_token_map` (
    `token_id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(64) NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `mapped_at` LONGTEXT NOT NULL,
    `stage` LONGTEXT,
    `attempt_id` VARCHAR(64),
    `map_kind` LONGTEXT,
    PRIMARY KEY (`token_id`),
    KEY `idx_graph_token_map_attempt` (`attempt_id`),
    KEY `idx_graph_token_map_node` (`run_id`, `node_key`),
    CONSTRAINT `graph_run_token_map_map_kind_check` CHECK (`map_kind` IS NULL OR `map_kind` IN ('dispatch', 'ai_start', 'attempt')),
    CONSTRAINT `graph_run_token_map_run_id_node_key_fkey` FOREIGN KEY (`run_id`, `node_key`) REFERENCES `graph_node_runs` (`run_id`, `node_key`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_stage_assignments` (
    `attempt_id` VARCHAR(64) NOT NULL,
    `stage` VARCHAR(24) NOT NULL,
    `seq` INT NOT NULL,
    `run_id` VARCHAR(64) NOT NULL,
    `group_id` LONGTEXT NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `role` LONGTEXT NOT NULL,
    `actor` LONGTEXT NOT NULL,
    `actor_reason` LONGTEXT,
    `provider_id` LONGTEXT,
    `provider_name` LONGTEXT,
    `role_value_kind` LONGTEXT,
    `role_value_provider_id` LONGTEXT,
    `source` LONGTEXT NOT NULL,
    `cause` LONGTEXT,
    `plan_instruction_type` LONGTEXT,
    `plan_result_type` LONGTEXT,
    `reused_doc_id` LONGTEXT,
    `review_rounds` INT,
    `rework_provider_id` LONGTEXT,
    `author` LONGTEXT,
    `author_provider_id` LONGTEXT,
    `basis_doc_id` LONGTEXT,
    `basis_revision_no` INT,
    `basis_rejection_count` INT,
    `decided_at` LONGTEXT NOT NULL,
    `stage_state` LONGTEXT NOT NULL,
    `fail_cause` LONGTEXT,
    `verdict` LONGTEXT,
    `intent_kind` LONGTEXT,
    `intent_exec_id` VARCHAR(64),
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`attempt_id`, `stage`, `seq`),
    KEY `idx_gsa_intent` (`intent_exec_id`),
    KEY `idx_gsa_run_node` (`run_id`, `node_key`, `attempt_id`),
    CONSTRAINT `graph_stage_assignments_actor_check` CHECK (`actor` IN ('ai', 'person', 'no_review', 'wait_setup', 'wait_unavailable')),
    CONSTRAINT `graph_stage_assignments_author_check` CHECK (`author` IS NULL OR `author` IN ('ai', 'person', 'unknown')),
    CONSTRAINT `graph_stage_assignments_check` CHECK (`stage` IN ('instruction', 'result') AND `seq` = 0 OR `stage` IN ('result_review', 'instruction_review') AND `seq` >= 1),
    CONSTRAINT `graph_stage_assignments_check1` CHECK (`stage` = 'instruction' AND `role` = 'instruction' OR `stage` = 'result' AND `role` = 'execution' OR `stage` IN ('result_review', 'instruction_review') AND `role` = 'review'),
    CONSTRAINT `graph_stage_assignments_check10` CHECK (`author_provider_id` IS NULL OR `author` IS NOT NULL AND `author` = 'ai'),
    CONSTRAINT `graph_stage_assignments_check11` CHECK (`basis_doc_id` IS NULL AND `basis_revision_no` IS NULL AND `basis_rejection_count` IS NULL OR `basis_doc_id` IS NOT NULL AND `basis_revision_no` IS NOT NULL AND `basis_rejection_count` IS NOT NULL AND `basis_rejection_count` >= 0),
    CONSTRAINT `graph_stage_assignments_check12` CHECK (`stage_state` = 'failed' AND `fail_cause` IS NOT NULL OR `stage_state` <> 'failed' AND `fail_cause` IS NULL),
    CONSTRAINT `graph_stage_assignments_check13` CHECK (`verdict` IS NULL OR `stage` IN ('result_review', 'instruction_review')),
    CONSTRAINT `graph_stage_assignments_check14` CHECK (`intent_kind` IS NULL AND `intent_exec_id` IS NULL OR `intent_kind` IS NOT NULL AND `intent_kind` = 'execution' AND `intent_exec_id` IS NOT NULL AND TRIM(`intent_exec_id`) <> '' OR `intent_kind` IS NOT NULL AND `intent_kind` = 'approval' AND `intent_exec_id` IS NULL),
    CONSTRAINT `graph_stage_assignments_check2` CHECK (`actor` = 'ai' AND `provider_id` IS NOT NULL AND TRIM(`provider_id`) <> '' OR `actor` = 'wait_unavailable' AND `provider_id` IS NOT NULL OR `actor` NOT IN ('ai', 'wait_unavailable') AND `provider_id` IS NULL),
    CONSTRAINT `graph_stage_assignments_check3` CHECK (`actor` <> 'wait_unavailable' OR `cause` IS NOT NULL),
    CONSTRAINT `graph_stage_assignments_check4` CHECK ((`actor` <> 'person' OR `stage` IN ('instruction', 'result')) AND (`actor` <> 'no_review' OR `stage` IN ('result_review', 'instruction_review'))),
    CONSTRAINT `graph_stage_assignments_check5` CHECK (`role_value_kind` IS NULL AND `role_value_provider_id` IS NULL OR `role_value_kind` IS NOT NULL AND `role_value_kind` = 'assigned' AND `role_value_provider_id` IS NOT NULL AND TRIM(`role_value_provider_id`) <> '' OR `role_value_kind` IS NOT NULL AND `role_value_kind` = 'not_used' AND `role_value_provider_id` IS NULL),
    CONSTRAINT `graph_stage_assignments_check6` CHECK (`plan_result_type` IS NULL AND `plan_instruction_type` IS NULL OR `plan_result_type` IS NOT NULL AND `stage` IN ('instruction', 'result')),
    CONSTRAINT `graph_stage_assignments_check7` CHECK (`reused_doc_id` IS NULL OR `stage` = 'instruction'),
    CONSTRAINT `graph_stage_assignments_check8` CHECK (`stage` IN ('result_review', 'instruction_review') AND `actor` = 'ai' AND `review_rounds` IS NOT NULL AND (`review_rounds` >= 1 OR `review_rounds` = -1) OR NOT (`stage` IN ('result_review', 'instruction_review') AND `actor` = 'ai') AND `review_rounds` IS NULL AND `rework_provider_id` IS NULL),
    CONSTRAINT `graph_stage_assignments_check9` CHECK (`stage` IN ('result_review', 'instruction_review') AND `author` IS NOT NULL AND `basis_doc_id` IS NOT NULL OR `stage` IN ('instruction', 'result') AND `author` IS NULL AND `author_provider_id` IS NULL AND `basis_doc_id` IS NULL),
    CONSTRAINT `graph_stage_assignments_intent_kind_check` CHECK (`intent_kind` IS NULL OR `intent_kind` IN ('execution', 'approval')),
    CONSTRAINT `graph_stage_assignments_role_check` CHECK (`role` IN ('instruction', 'execution', 'review')),
    CONSTRAINT `graph_stage_assignments_role_value_kind_check` CHECK (`role_value_kind` IS NULL OR `role_value_kind` IN ('assigned', 'not_used')),
    CONSTRAINT `graph_stage_assignments_stage_check` CHECK (`stage` IN ('instruction', 'result', 'result_review', 'instruction_review')),
    CONSTRAINT `graph_stage_assignments_stage_state_check` CHECK (`stage_state` IN ('active', 'waiting', 'done', 'failed')),
    CONSTRAINT `graph_stage_assignments_attempt_id_fkey` FOREIGN KEY (`attempt_id`) REFERENCES `graph_node_attempts` (`attempt_id`) ON DELETE CASCADE,
    CONSTRAINT `graph_stage_assignments_run_id_fkey` FOREIGN KEY (`run_id`) REFERENCES `graph_runs` (`run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `question_items` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `question_id` INT NOT NULL,
    `seq` INT NOT NULL,
    `body` LONGTEXT NOT NULL,
    `answer_count` INT DEFAULT 0 NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `title` LONGTEXT,
    `asker_kind` LONGTEXT DEFAULT 'human' NOT NULL,
    `options` LONGTEXT DEFAULT '[]' NOT NULL,
    `asker_ai_run_id` LONGTEXT,
    `asker_actual_provider_id` LONGTEXT,
    `asker_actual_provider_name` LONGTEXT,
    `responder_state` LONGTEXT,
    `responder_run_id` VARCHAR(191),
    `responder_requested_provider_id` LONGTEXT,
    `responder_provider_source` LONGTEXT,
    `responder_error_code` LONGTEXT,
    `responder_error_message` LONGTEXT,
    `responder_attempts` INT DEFAULT 0 NOT NULL,
    `responder_updated_at` LONGTEXT,
    PRIMARY KEY (`id`),
    CONSTRAINT `question_items_question_id_seq_key` UNIQUE (`question_id`, `seq`),
    KEY `idx_question_items_question_id` (`question_id`, `seq`),
    KEY `idx_question_items_responder_run` (`responder_run_id`),
    KEY `idx_question_items_unanswered` (`question_id`, `answer_count`),
    CONSTRAINT `question_items_asker_kind_check` CHECK (`asker_kind` IN ('human', 'ai')),
    CONSTRAINT `question_items_question_id_fkey` FOREIGN KEY (`question_id`) REFERENCES `questions` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `test_run_cases` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `run_id` VARCHAR(191) NOT NULL,
    `kind` LONGTEXT DEFAULT 'case' NOT NULL,
    `case_no` VARCHAR(191) NOT NULL,
    `case_title` LONGTEXT NOT NULL,
    `cmd` LONGTEXT NOT NULL,
    `expect` LONGTEXT NOT NULL,
    `result` LONGTEXT,
    `exit_code` INT,
    `duration_ms` INT,
    `output_tail` LONGTEXT,
    `finished_at` LONGTEXT,
    `assert_mode` LONGTEXT,
    `actual` LONGTEXT,
    `comparison_result` LONGTEXT,
    `case_status` LONGTEXT,
    `case_meta` LONGTEXT,
    PRIMARY KEY (`id`),
    CONSTRAINT `test_run_cases_run_id_case_no_key` UNIQUE (`run_id`, `case_no`),
    KEY `idx_test_run_cases_run` (`run_id`, `id`),
    CONSTRAINT `test_run_cases_kind_check` CHECK (`kind` IN ('case', 'setup', 'service', 'wait', 'teardown')),
    CONSTRAINT `test_run_cases_result_check` CHECK (`result` IN ('pass', 'fail', 'timeout')),
    CONSTRAINT `test_run_cases_run_id_fkey` FOREIGN KEY (`run_id`) REFERENCES `test_runs` (`run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr2_approval_attempts` (
    `id` BIGINT NOT NULL AUTO_INCREMENT,
    `attempt_id` VARCHAR(64) NOT NULL,
    `request_key` VARCHAR(64),
    `tr2_doc_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `document_revision` INT NOT NULL,
    `document_etag` LONGTEXT,
    `approval_round` INT NOT NULL,
    `actor_user_id` VARCHAR(191) NOT NULL,
    `spec_fingerprint` VARCHAR(64) NOT NULL,
    `baseline_fingerprint` VARCHAR(71) NOT NULL,
    `live_fingerprint` VARCHAR(71),
    `state` VARCHAR(32) NOT NULL,
    `phase` VARCHAR(32) NOT NULL,
    `result_code` VARCHAR(64),
    `error_code` VARCHAR(64),
    `error_detail` LONGTEXT,
    `precheck_json` LONGTEXT,
    `apply_json` LONGTEXT,
    `validation_json` LONGTEXT,
    `commit_json` LONGTEXT,
    `ledger_json` LONGTEXT,
    `backup_bundle_id` VARCHAR(64),
    `pre_apply_head_sha` VARCHAR(40),
    `commit_sha` VARCHAR(40),
    `ledger_row_id` INT,
    `started_at` LONGTEXT NOT NULL,
    `heartbeat_at` VARCHAR(64) NOT NULL,
    `finished_at` LONGTEXT,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    CONSTRAINT `tr2_approval_attempts_attempt_id_key` UNIQUE (`attempt_id`),
    CONSTRAINT `tr2_approval_attempts_request_key_key` UNIQUE (`request_key`),
    KEY `idx_tr2_attempt_doc` (`tr2_doc_id`, `id` DESC),
    KEY `idx_tr2_attempt_group_state` (`group_id`, `state`),
    KEY `idx_tr2_attempt_stale` (`state`, `heartbeat_at`),
    CONSTRAINT `tr2_approval_attempts_state_check` CHECK (`state` IN ('in_progress', 'succeeded', 'failed', 'recovery_required')),
    CONSTRAINT `tr2_approval_attempts_ledger_row_id_fkey` FOREIGN KEY (`ledger_row_id`) REFERENCES `tr_commit_ledger` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `tr_self_check_run_progress` (
    `self_check_run_id` VARCHAR(191) NOT NULL,
    `scope_id` VARCHAR(191) NOT NULL,
    `ai_run_id` VARCHAR(191) NOT NULL,
    `hop_id` VARCHAR(191) NOT NULL,
    `provider_attempt_id` VARCHAR(191) NOT NULL,
    `owner_token_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `group_id` VARCHAR(191) NOT NULL,
    `progress_seq` BIGINT DEFAULT 1 NOT NULL,
    `output_bytes` BIGINT DEFAULT 0 NOT NULL,
    `state_rank` INT DEFAULT 0 NOT NULL,
    `status` VARCHAR(191) DEFAULT 'pending' NOT NULL,
    `event_kind` VARCHAR(191) DEFAULT 'created' NOT NULL,
    `progress_at` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`self_check_run_id`),
    KEY `idx_selfcheck_progress_scope` (`scope_id`),
    CONSTRAINT `tr_self_check_run_progress_self_check_run_id_fkey` FOREIGN KEY (`self_check_run_id`) REFERENCES `tr_self_check_runs` (`self_check_run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `workflow_item_results` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `item_id` INT NOT NULL,
    `registered_path` LONGTEXT NOT NULL,
    `registered_doc_id` LONGTEXT NOT NULL,
    `status` VARCHAR(191) DEFAULT 'pending_approval' NOT NULL,
    `registered_at` LONGTEXT NOT NULL,
    `reviewed_at` LONGTEXT,
    `reviewed_by` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_wf_item_results_item_id` (`item_id`),
    KEY `idx_wf_item_results_status` (`item_id`, `status`),
    CONSTRAINT `workflow_item_results_status_check` CHECK (`status` IN ('pending_approval', 'approved', 'rejected')),
    CONSTRAINT `workflow_item_results_item_id_fkey` FOREIGN KEY (`item_id`) REFERENCES `workflow_sequence_items` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `answers` (
    `id` INT NOT NULL AUTO_INCREMENT,
    `question_item_id` INT NOT NULL,
    `body` LONGTEXT NOT NULL,
    `author_kind` LONGTEXT DEFAULT 'human' NOT NULL,
    `author_id` VARCHAR(191),
    `is_accepted` INT DEFAULT 0 NOT NULL,
    `created_at` VARCHAR(191) NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `selected_options` LONGTEXT DEFAULT '[]' NOT NULL,
    `author_ai_run_id` LONGTEXT,
    `author_actual_provider_id` LONGTEXT,
    `author_actual_provider_name` LONGTEXT,
    `author_requested_provider_id` LONGTEXT,
    `author_provider_source` LONGTEXT,
    `author_fallback_used` SMALLINT,
    PRIMARY KEY (`id`),
    KEY `idx_answers_author` (`author_id`, `created_at`),
    KEY `idx_answers_question_item_id` (`question_item_id`, `created_at`),
    CONSTRAINT `answers_new_author_kind_check` CHECK (`author_kind` IN ('human', 'ai')),
    CONSTRAINT `answers_new_author_id_fkey` FOREIGN KEY (`author_id`) REFERENCES `users` (`user_id`),
    CONSTRAINT `answers_new_question_item_id_fkey` FOREIGN KEY (`question_item_id`) REFERENCES `question_items` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_attempt_runs` (
    `exec_id` VARCHAR(64) NOT NULL,
    `attempt_id` VARCHAR(64) NOT NULL,
    `run_id` VARCHAR(64) NOT NULL,
    `kind` LONGTEXT NOT NULL,
    `status` VARCHAR(32) NOT NULL,
    `lease_token` LONGTEXT,
    `lease_expires_at` LONGTEXT,
    `ai_run_id` VARCHAR(64),
    `cancel_requested_at` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `ended_at` LONGTEXT,
    `lease_touch_seq` INT DEFAULT 0 NOT NULL,
    `request_json` LONGTEXT NOT NULL,
    `assignment_stage` VARCHAR(24),
    `assignment_seq` INT,
    `_g_idx_graph_exec_active` VARCHAR(64) GENERATED ALWAYS AS (IF(`status` IN ('requested', 'running'), `attempt_id`, NULL)) STORED INVISIBLE,
    PRIMARY KEY (`exec_id`),
    UNIQUE KEY `idx_graph_exec_active` (`_g_idx_graph_exec_active`),
    KEY `idx_graph_exec_ai` (`ai_run_id`),
    KEY `idx_graph_exec_assignment` (`attempt_id`, `assignment_stage`, `assignment_seq`),
    KEY `idx_graph_exec_run` (`run_id`, `status`),
    CONSTRAINT `graph_attempt_runs_attempt_id_fkey` FOREIGN KEY (`attempt_id`) REFERENCES `graph_node_attempts` (`attempt_id`) ON DELETE CASCADE,
    CONSTRAINT `graph_attempt_runs_run_id_fkey` FOREIGN KEY (`run_id`) REFERENCES `graph_runs` (`run_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_propagations` (
    `run_id` VARCHAR(64) NOT NULL,
    `source_event_seq` INT NOT NULL,
    `node_key` VARCHAR(200) NOT NULL,
    `outcome` LONGTEXT NOT NULL,
    `status` VARCHAR(32) NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `done_at` LONGTEXT,
    PRIMARY KEY (`run_id`, `source_event_seq`),
    KEY `idx_graph_propagations_drain` (`run_id`, `status`, `source_event_seq`),
    CONSTRAINT `graph_propagations_check` CHECK (`status` = 'pending' AND `done_at` IS NULL OR `status` = 'done' AND `done_at` IS NOT NULL),
    CONSTRAINT `graph_propagations_outcome_check` CHECK (`outcome` IN ('approved', 'rejected')),
    CONSTRAINT `graph_propagations_status_check` CHECK (`status` IN ('pending', 'done')),
    CONSTRAINT `graph_propagations_run_id_node_key_fkey` FOREIGN KEY (`run_id`, `node_key`) REFERENCES `graph_node_runs` (`run_id`, `node_key`) ON DELETE CASCADE,
    CONSTRAINT `graph_propagations_run_id_source_event_seq_fkey` FOREIGN KEY (`run_id`, `source_event_seq`) REFERENCES `graph_run_events` (`run_id`, `event_seq`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `graph_revision_edges` (
    `group_id` VARCHAR(191) NOT NULL,
    `revision_no` INT NOT NULL,
    `edge_id` VARCHAR(64) NOT NULL,
    `ordinal` INT NOT NULL,
    `source_node_key` VARCHAR(200) NOT NULL,
    `target_node_key` VARCHAR(200) NOT NULL,
    `condition_json` LONGTEXT,
    PRIMARY KEY (`group_id`, `revision_no`, `edge_id`),
    CONSTRAINT `graph_revision_edges_group_id_revision_no_ordinal_key` UNIQUE (`group_id`, `revision_no`, `ordinal`),
    KEY `idx_graph_rev_edges_source` (`group_id`, `revision_no`, `source_node_key`),
    KEY `idx_graph_rev_edges_target` (`group_id`, `revision_no`, `target_node_key`),
    CONSTRAINT `graph_revision_edges_ordinal_check` CHECK (`ordinal` >= 0),
    CONSTRAINT `graph_revision_edges_group_id_revision_no_fkey` FOREIGN KEY (`group_id`, `revision_no`) REFERENCES `graph_revisions` (`group_id`, `revision_no`) ON DELETE CASCADE,
    CONSTRAINT `graph_revision_edges_group_id_revision_no_source_node_key_fkey` FOREIGN KEY (`group_id`, `revision_no`, `source_node_key`) REFERENCES `graph_revision_nodes` (`group_id`, `revision_no`, `node_key`) ON DELETE CASCADE,
    CONSTRAINT `graph_revision_edges_group_id_revision_no_target_node_key_fkey` FOREIGN KEY (`group_id`, `revision_no`, `target_node_key`) REFERENCES `graph_revision_nodes` (`group_id`, `revision_no`, `node_key`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `git_merge_session` (
    `merge_id` INT NOT NULL AUTO_INCREMENT,
    `group_id` VARCHAR(191),
    `status` VARCHAR(10) DEFAULT 'open' NOT NULL,
    `created_at` LONGTEXT NOT NULL,
    `closed_at` LONGTEXT,
    `touched_at` LONGTEXT,
    `finalize_action` LONGTEXT,
    `kind` LONGTEXT,
    `context` LONGTEXT,
    `owner_type` LONGTEXT,
    `project_id` VARCHAR(191),
    `_g_uq_git_merge_session_open` VARCHAR(191) GENERATED ALWAYS AS (IF(`status` = 'open', `group_id`, NULL)) STORED INVISIBLE,
    PRIMARY KEY (`merge_id`),
    KEY `idx_git_merge_session_project_status` (`project_id`, `status`),
    UNIQUE KEY `uq_git_merge_session_open` (`_g_uq_git_merge_session_open`),
    CONSTRAINT `git_merge_session_status_check` CHECK (`status` IN ('open', 'done', 'aborted'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `git_merge_session_claim` (
    `merge_id` INT NOT NULL,
    `claim_token` VARCHAR(64),
    `owner_instance_id` VARCHAR(37),
    `purpose` VARCHAR(32),
    `claimed_at` VARCHAR(40),
    `lease_until` VARCHAR(40),
    `last_owner_instance_id` VARCHAR(37),
    `last_purpose` VARCHAR(32),
    `last_outcome` VARCHAR(128),
    `last_released_at` VARCHAR(40),
    PRIMARY KEY (`merge_id`),
    CONSTRAINT `git_merge_session_claim_merge_id_fkey` FOREIGN KEY (`merge_id`) REFERENCES `git_merge_session` (`merge_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `git_merge_session_file` (
    `merge_id` INT NOT NULL,
    `path` VARCHAR(191) NOT NULL,
    `resolved` INT DEFAULT 0 NOT NULL,
    `resolved_at` LONGTEXT,
    PRIMARY KEY (`merge_id`, `path`),
    CONSTRAINT `git_merge_session_file_resolved_check` CHECK (`resolved` IN (0, 1)),
    CONSTRAINT `git_merge_session_file_merge_id_fkey` FOREIGN KEY (`merge_id`) REFERENCES `git_merge_session` (`merge_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
CREATE TABLE `group_git_state` (
    `group_id` VARCHAR(191) NOT NULL,
    `project_id` VARCHAR(191) NOT NULL,
    `branch` LONGTEXT NOT NULL,
    `worktree_registered` INT DEFAULT 0 NOT NULL,
    `status` VARCHAR(20) DEFAULT 'none' NOT NULL,
    `merge_id` INT,
    `merge_commit` LONGTEXT,
    `created_at` LONGTEXT NOT NULL,
    `updated_at` LONGTEXT NOT NULL,
    `provision_error` LONGTEXT,
    `provision_failed_at` LONGTEXT,
    `last_cancel_block_reason` LONGTEXT,
    `last_cancel_block_sub` LONGTEXT,
    `last_cancel_block_at` LONGTEXT,
    `initial_source_sync_at` LONGTEXT,
    `initial_source_sync_sha` LONGTEXT,
    `final_approval_retry` LONGTEXT,
    `work_base_sha` LONGTEXT,
    `work_base_sync_sha` LONGTEXT,
    `work_base_state` LONGTEXT,
    `work_base_evidence` LONGTEXT,
    `work_base_recorded_at` LONGTEXT,
    `approval_freeze_job_id` VARCHAR(30),
    `approval_freeze_state` VARCHAR(16),
    `approval_freeze_at` VARCHAR(25),
    `touch_seq` INT DEFAULT 0 NOT NULL,
    PRIMARY KEY (`group_id`),
    KEY `idx_group_git_state_freeze` (`approval_freeze_job_id`),
    KEY `idx_group_git_state_project` (`project_id`, `status`),
    CONSTRAINT `group_git_state_approval_freeze_state_check` CHECK (`approval_freeze_state` IS NULL OR `approval_freeze_state` IN ('freezing', 'publish_wait')),
    CONSTRAINT `group_git_state_status_check` CHECK (`status` IN ('none', 'awaiting_choice', 'merging', 'conflict', 'merged', 'pushed', 'waiting')),
    CONSTRAINT `group_git_state_worktree_registered_check` CHECK (`worktree_registered` IN (0, 1)),
    CONSTRAINT `fk_group_git_state_merge` FOREIGN KEY (`merge_id`) REFERENCES `git_merge_session` (`merge_id`) ON DELETE SET NULL,
    CONSTRAINT `group_git_state_approval_freeze_job_id_fkey` FOREIGN KEY (`approval_freeze_job_id`) REFERENCES `operation_job` (`job_id`) ON DELETE SET NULL,
    CONSTRAINT `group_git_state_project_id_fkey` FOREIGN KEY (`project_id`) REFERENCES `projects` (`project_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin;
--;;
ALTER TABLE `git_merge_session` ADD CONSTRAINT `git_merge_session_group_id_fkey` FOREIGN KEY (`group_id`) REFERENCES `group_git_state` (`group_id`) ON DELETE CASCADE;
--;;
CREATE VIEW `v_tv_progress` AS
SELECT
    `d`.`doc_id`,
    `d`.`project_id`,
    `d`.`module`,
    `d`.`group_id`,
    `d`.`title`,
    `d`.`status`,
    `d`.`tv_type`,
    `d`.`pass_criteria`,
    `d`.`worker_tier`,
    CASE JSON_TYPE(JSON_EXTRACT(`d`.`meta`, '$.tv_clear_scope'))
        WHEN 'NULL' THEN NULL
        ELSE JSON_UNQUOTE(JSON_EXTRACT(`d`.`meta`, '$.tv_clear_scope'))
    END AS `tv_clear_scope`,
    CASE JSON_TYPE(JSON_EXTRACT(`d`.`meta`, '$.tv_progress'))
        WHEN 'NULL' THEN NULL
        ELSE JSON_UNQUOTE(JSON_EXTRACT(`d`.`meta`, '$.tv_progress'))
    END AS `tv_progress_note`,
    CASE JSON_TYPE(JSON_EXTRACT(`d`.`meta`, '$.tv_baseline_doc_id'))
        WHEN 'NULL' THEN NULL
        ELSE JSON_UNQUOTE(JSON_EXTRACT(`d`.`meta`, '$.tv_baseline_doc_id'))
    END AS `tv_baseline_doc_id`,
    CASE JSON_TYPE(JSON_EXTRACT(`d`.`meta`, '$.tv_re_run_reason'))
        WHEN 'NULL' THEN NULL
        ELSE JSON_UNQUOTE(JSON_EXTRACT(`d`.`meta`, '$.tv_re_run_reason'))
    END AS `tv_re_run_reason`,
    COALESCE(`s`.`scenario_total`, 0) AS `scenario_total`,
    COALESCE(`s`.`scenario_active`, 0) AS `scenario_active`,
    COALESCE(`s`.`scenario_done`, 0) AS `scenario_done`,
    COALESCE(`s`.`scenario_pass`, 0) AS `scenario_pass`,
    COALESCE(`s`.`scenario_fail`, 0) AS `scenario_fail`,
    `d`.`owner_id`,
    `d`.`created_at`,
    `d`.`updated_at`
FROM `documents` `d`
LEFT JOIN (
    SELECT
        `tv_doc_id`,
        COUNT(`id`) AS `scenario_total`,
        CAST(SUM(CASE WHEN `disabled` = 0 THEN 1 ELSE 0 END) AS SIGNED) AS `scenario_active`,
        CAST(SUM(CASE WHEN `result` IS NOT NULL AND `disabled` = 0 THEN 1 ELSE 0 END) AS SIGNED) AS `scenario_done`,
        CAST(SUM(CASE WHEN `result` = 'pass' AND `disabled` = 0 THEN 1 ELSE 0 END) AS SIGNED) AS `scenario_pass`,
        CAST(SUM(CASE WHEN `result` = 'fail' AND `disabled` = 0 THEN 1 ELSE 0 END) AS SIGNED) AS `scenario_fail`
    FROM `tv_scenarios`
    GROUP BY `tv_doc_id`
) `s` ON `s`.`tv_doc_id` = `d`.`doc_id`
WHERE `d`.`tv_type` IS NOT NULL;
--;;
CREATE VIEW `v_tv_open` AS
SELECT
    `doc_id`,
    `project_id`,
    `module`,
    `group_id`,
    `title`,
    `status`,
    `tv_type`,
    `pass_criteria`,
    `worker_tier`,
    `tv_clear_scope`,
    `tv_progress_note`,
    `tv_baseline_doc_id`,
    `tv_re_run_reason`,
    `scenario_total`,
    `scenario_active`,
    `scenario_done`,
    `scenario_pass`,
    `scenario_fail`,
    `owner_id`,
    `created_at`,
    `updated_at`
FROM `v_tv_progress`
WHERE `status` NOT IN ('approved', 'closed', 'archived');
