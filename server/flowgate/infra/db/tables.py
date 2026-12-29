"""Table and column names for SQLAlchemy Core statements.

Alembic owns the schema, so types, defaults, keys and constraints are not repeated here. Every column of a table is
listed: ``select(<table>)`` reads exactly these. A variable has the name of its table.
The ``_g_`` columns that MariaDB generates for partial unique indexes are not data and are not listed.
"""
from __future__ import annotations

from sqlalchemy import column, table

# AI groups

ai_groups = table("ai_groups", *map(column, (
    "ai_group_id", "name", "name_key", "name_key_hash", "description",
    "work_executor_provider_id", "reviewer_provider_id", "reworker_provider_id",
    "supervisor_member_id", "enabled", "default_key", "group_type", "role_group_key", "owner_user_id", "owner_key",
    "created_at", "updated_at")))

ai_group_members = table("ai_group_members", *map(column, (
    "member_id", "ai_group_id", "provider_id", "created_at")))

ai_group_roles = table("ai_group_roles", *map(column, (
    "role_id", "ai_group_id", "name", "name_key", "name_key_hash", "description", "criteria", "position",
    "created_at", "updated_at")))

ai_group_member_roles = table("ai_group_member_roles", *map(column, (
    "member_id", "role_id", "ai_group_id", "created_at")))

ai_group_runtime_bindings = table("ai_group_runtime_bindings", *map(column, (
    "ai_group_id", "slot", "provider_id", "updated_at")))

ai_group_role_profiles = table("ai_group_role_profiles", *map(column, (
    "ai_group_id", "type_key", "position",
    "instruction_kind", "instruction_provider_id", "instruction_provider_name",
    "execution_kind", "execution_provider_id", "execution_provider_name",
    "review_kind", "review_provider_id", "review_provider_name",
    "created_at", "updated_at", "review_count")))

# AI agents and their jobs

agents = table("agents", *map(column, (
    "agent_id", "name", "enabled", "location", "connection_mode", "local_executable_path", "configured_ai_cli",
    "configured_ai_api", "configured_storage", "reported_ai_cli", "reported_ai_api", "reported_storage",
    "last_seen_at", "agent_version", "protocol_version", "os", "architecture", "protocol_compatibility",
    "last_rejected_protocol_version", "last_protocol_rejection_at", "created_at", "updated_at", "owner_user_id",
    "remote_workdir", "last_claim_poll_at", "last_claim_refusal_code", "last_claim_refusal_at",
    "workspace_cleanup_enabled", "workspace_cleanup_retention_hours", "deleted_at", "max_concurrent_jobs",
    "seen_api_base")))

agent_credentials = table("agent_credentials", *map(column, (
    "credential_id", "agent_id", "credential_digest", "pepper_id", "issued_at", "revoked_at", "last_heartbeat_at")))

agent_enrollments = table("agent_enrollments", *map(column, (
    "enrollment_id", "agent_id", "token_digest", "pepper_id", "created_at", "expires_at", "consumed_at",
    "revoked_at")))

agent_jobs = table("agent_jobs", *map(column, (
    "job_id", "attempt_id", "execution_type", "command_line", "stdin_text", "cwd", "timeout_seconds", "status",
    "target_agent_id", "payload_digest", "lease_owner_agent_id", "lease_token", "lease_expires_at",
    "cancel_requested", "child_exit_code", "stdout", "stderr", "stdout_truncated", "stderr_truncated", "diagnostics",
    "end_reason", "duration_seconds", "reported_at", "result_digest", "created_at", "claimed_at", "started_at",
    "finished_at", "updated_at", "requested_by_user_id", "project_id", "ai_run_id", "graph_exec_id", "ai_group_id",
    "ai_token_id", "cancel_requested_at", "terminal_cause", "retrieval_state", "retrieval_owner",
    "retrieval_deadline_at", "fenced_at", "scrubbed_at", "claim_wait_cause", "capacity_wait_at", "timeout_unlimited",
    "auth_header")))

# AI evaluation

ai_evaluation_sets = table("ai_evaluation_sets", *map(column, (
    "set_id", "name", "name_key", "name_key_hash", "instruction", "constraints", "created_by", "created_at",
    "updated_at", "sample_files", "criteria", "revision", "checks")))

ai_evaluation_runs = table("ai_evaluation_runs", *map(column, (
    "evaluation_id", "project_id", "project_run_seq", "provider_id", "provider_name_snapshot", "subject_fingerprint",
    "subject_fingerprint_version", "active_dedupe_key", "lifecycle", "verdict", "reason_code", "diagnostic_summary",
    "created_by", "created_at", "started_at", "finished_at", "updated_at")))

ai_evaluations = table("ai_evaluations", *map(column, (
    "evaluation_id", "target_provider_id", "target_provider_name", "judge_provider_id", "judge_provider_name",
    "lifecycle", "active_dedupe_key", "task_title", "task_summary", "task_instruction", "target_report", "artifacts",
    "scratch_ref", "total_score", "review_summary", "failure_stage", "reason_code", "diagnostic_summary",
    "created_by", "created_at", "started_at", "finished_at", "updated_at", "evaluation_set_id", "evaluation_set_name",
    "human_score", "human_comment", "human_reviewer_id", "human_reviewed_at", "evaluation_set_revision",
    "task_package", "check_run", "target_limit_sec", "target_timing", "target_rounds")))

ai_evaluation_scores = table("ai_evaluation_scores", *map(column, (
    "evaluation_id", "criterion_key", "position", "criterion_description", "score", "rationale")))

# AI providers and the AI choices of an account

ai_providers = table("ai_providers", *map(column, (
    "provider_id", "project_id", "name", "exec_type", "kind", "enabled", "cli_command", "api_base_url", "api_model",
    "api_key", "sort_order", "created_at", "updated_at", "owner_scope", "owner_user_id", "project_access",
    "exec_location", "deleted_at", "target_agent_id")))

ai_provider_doctype_map = table("ai_provider_doctype_map", *map(column, (
    "id", "project_id", "doc_type", "provider_id", "created_at", "updated_at")))

engine_recipes = table("engine_recipes", *map(column, (
    "id", "engine", "label", "setup", "run_example", "notes", "origin", "status", "last_success_run_id",
    "last_success_at", "updated_by", "created_at", "updated_at")))

user_ai_defaults = table("user_ai_defaults", *map(column, (
    "user_id", "provider_id", "updated_at")))

user_ai_order = table("user_ai_order", *map(column, (
    "user_id", "provider_id", "sort_order", "updated_at")))

user_ai_preferences = table("user_ai_preferences", *map(column, (
    "user_id", "title_provider", "repeat_count_max", "updated_at")))

# Remote source tools

remote_tool_grant = table("remote_tool_grant", *map(column, (
    "grant_id", "token_hash", "project", "module", "report_doc_id", "session_id", "status", "issued_at", "expires_at",
    "created_at", "updated_at", "group_id")))

remote_tool_grant_scope = table("remote_tool_grant_scope", *map(column, (
    "grant_id", "scope")))

remote_tool_op_log = table("remote_tool_op_log", *map(column, (
    "log_id", "grant_id", "op", "target_path", "target_pattern", "result", "error_code", "bytes_processed",
    "occurred_at", "created_at")))

# AI run leases and review loops

group_ai_leases = table("group_ai_leases", *map(column, (
    "group_id", "project_id", "run_id", "chain_id", "token_id", "action_scope", "worker_identity", "state",
    "generation", "acquired_at", "heartbeat_at", "expires_at", "updated_at", "edit_once_user_id",
    "edit_once_committed_at", "cancel_requested_at")))

group_ai_lease_events = table("group_ai_lease_events", *map(column, (
    "id", "event_id", "event_type", "group_id", "project_id", "run_id", "token_id", "chain_id", "action_scope",
    "lease_generation", "reason", "requested_snapshot", "blocking_snapshot", "detail", "created_at")))

project_ai_leases = table("project_ai_leases", *map(column, (
    "project_id", "run_id", "state", "acquired_at", "heartbeat_at", "expires_at")))

chat_ai_leases = table("chat_ai_leases", *map(column, (
    "doc_id", "group_id", "project_id", "run_id", "chain_id", "token_id", "action_scope", "worker_identity", "state",
    "generation", "acquired_at", "heartbeat_at", "expires_at", "updated_at")))

chat_run_observations = table("chat_run_observations", *map(column, (
    "run_id", "doc_id", "group_id", "observed_during_card_run", "start_head")))

ai_invoke_document_review_loops = table("ai_invoke_document_review_loops", *map(column, (
    "run_id", "group_id", "doc_ref", "review_count", "reviewer_provider_id", "review_criteria", "rework_provider_id",
    "rework_timeout_sec", "rework_message", "failure_restart_max_attempts", "total_timeout_sec", "review_baseline_id",
    "baseline_revision_no", "starts_with_rework", "started_at", "deadline_at", "round_no", "current_stage",
    "stop_reason", "stop_detail", "last_hop_kind", "last_hop_outcome", "attempts_used", "created_at", "updated_at",
    "card_dismissed_at")))

# AI run records

ai_invoke_runs = table("ai_invoke_runs", *map(column, (
    "run_id", "group_id", "project_id", "doc_ref", "mode", "status", "outcome", "docs_reached", "docs_target",
    "reached_doc_ids", "end_reason", "stop_code", "stop_reason", "resumable", "exit_code", "last_message",
    "last_message_excerpt", "provider_id", "provider_name", "attempt_no", "attempts_used", "attempts_max",
    "fallback_history", "register_errors", "tool_call_misses", "turn_limit_exhausted", "oracle_mismatch",
    "source_dirty", "scratch_retained", "hop_item_seq", "token_id", "issued_to", "started_at", "finished_at",
    "duration_ms", "timeout_sec", "deadline_at", "worker_document_type", "continuation_instruction_mode_requested",
    "continuation_instruction_mode_normalized", "continuation_instruction_mode_fallback_applied",
    "auto_handled_item_seqs", "prompt_message_source", "prompt_common_default_applied", "prompt_user_message_length",
    "prompt_user_message_sha256", "prompt_final_length", "prompt_final_sha256", "created_at", "updated_at",
    "timeout_kind", "timeout_diagnosis", "stdout_tail", "stderr_tail", "source_dirty_files",
    "selected_provider_source", "fallback_allowed", "operator_api_base", "transport_api_base", "last_tool_name",
    "last_tool_status", "last_tool_error", "api_turns_used", "model_http_calls", "model_last_http_status",
    "tool_calls_received", "tool_calls_executed", "api_turn_trace", "transport_fallback_kind",
    "write_requested_by_human", "allow_test_edits", "write_plan_json", "requested_ai_group_id",
    "invocation_origin_kind", "graph_exec_id", "remote_job_json", "execution_nonce", "client_provider_origin")))

ai_invoke_paused_chains = table("ai_invoke_paused_chains", *map(column, (
    "id", "group_id", "doc_ref", "mode", "paused_by", "paused_at", "continuation_target_seq", "docs_target",
    "docs_reached", "created_at", "updated_at", "chain_id", "chain_docs_target", "chain_docs_reached",
    "continuation_base_provider_id", "continuation_provider_overrides", "continuation_default_note",
    "continuation_note_overrides", "stop_kind", "stop_code", "stop_run_id", "stop_last_message_excerpt",
    "continuation_instruction_mode", "continuation_auto_approve_item_seqs", "continuation_step_timeout_sec",
    "continuation_provider_pinned", "continuation_review_count_overrides", "continuation_reviewer_overrides",
    "continuation_restart_max_attempts", "continuation_work_executor_provider_id", "requested_ai_group_id",
    "continuation_reworker_provider_id")))

ai_run_id_contract = table("ai_run_id_contract", *map(column, (
    "singleton", "version")))

ai_run_id_counters = table("ai_run_id_counters", *map(column, (
    "utc_date", "serial")))

ai_run_owners = table("ai_run_owners", *map(column, (
    "run_id", "execution_nonce", "project_id", "group_id", "started_at")))

ai_run_source_changes = table("ai_run_source_changes", *map(column, (
    "run_id", "doc_id", "project_id", "group_id", "start_tree", "end_tree", "run_started_at", "run_finished_at",
    "files_changed", "insertions", "deletions", "files_json", "created_at", "run_start_seq", "anchor_seq",
    "anchor_position", "anchor_state")))

ai_remote_recovery_holds = table("ai_remote_recovery_holds", *map(column, (
    "run_id", "group_id", "project_id", "graph_exec_id", "token_id", "held_at", "token_revoked_at", "resumed_at",
    "last_error", "updated_at")))

# AI roles

user_ai_role_defaults = table("user_ai_role_defaults", *map(column, (
    "user_id", "instruction_kind", "instruction_provider_id", "instruction_provider_name", "execution_kind",
    "execution_provider_id", "execution_provider_name", "review_kind", "review_provider_id", "review_provider_name",
    "setup_completed_at", "updated_at")))

ai_role_setup_requests = table("ai_role_setup_requests", *map(column, (
    "user_id", "request_id", "flow_id", "result_json", "created_at")))

ai_role_invocations = table("ai_role_invocations", *map(column, (
    "record_seq", "inv_id", "create_seq", "ai_run_id", "launch_no", "hop_no", "graph_exec_id", "origin_kind",
    "inv_role", "purpose", "target_group_id", "target_graph_run_id", "target_node_key", "target_attempt_id",
    "target_stage", "target_seq", "target_doc_id", "target_doc_revision_no", "target_unresolved_reason", "qa_item_id",
    "qa_question_id", "qa_asker_ai_run_id", "qa_asker_inv_id", "qa_card_class", "round_no", "requested_ai_id",
    "role_source", "legacy_selected_provider_source", "actual_ai_id", "actual_ai_name", "provider_exec_type",
    "provider_kind", "provider_shell_kind", "provider_fingerprint", "requested_model_state", "requested_model_value",
    "requested_model_reason", "confirmed_model_state", "confirmed_model_values_json", "confirmed_model_truncated",
    "confirmed_coverage", "calls_total", "calls_reported", "calls_absent", "calls_unreadable", "calls_failed",
    "bad_lines", "unverifiable_reason", "model_capability", "result", "result_detail", "exit_code", "timeout_kind",
    "model_call_failure_kind", "model_call_no", "model_turn_no", "model_http_status", "run_end_reason",
    "run_stop_code", "link_kind", "prev_inv_id", "unit_kind", "unit_key_hash", "chain_root_id", "started_at",
    "ended_at", "created_at", "updated_at")))

ai_role_invocation_outputs = table("ai_role_invocation_outputs", *map(column, (
    "inv_id", "ai_run_id", "launch_no", "body", "stderr_tail", "stdout_tail", "register_errors_json", "detail",
    "created_at")))

graph_node_role_slots = table("graph_node_role_slots", *map(column, (
    "group_id", "node_key", "role", "kind", "provider_id", "provider_name", "source", "set_by", "set_at")))

graph_node_role_init = table("graph_node_role_init", *map(column, (
    "group_id", "node_key", "state", "creator_id", "created_at", "initialized_at")))

graph_stage_assignments = table("graph_stage_assignments", *map(column, (
    "attempt_id", "stage", "seq", "run_id", "group_id", "node_key", "role", "actor", "actor_reason", "provider_id",
    "provider_name", "role_value_kind", "role_value_provider_id", "source", "cause", "plan_instruction_type",
    "plan_result_type", "reused_doc_id", "review_rounds", "rework_provider_id", "author", "author_provider_id",
    "basis_doc_id", "basis_revision_no", "basis_rejection_count", "decided_at", "stage_state", "fail_cause",
    "verdict", "intent_kind", "intent_exec_id", "updated_at")))

# Graph runs

graph_runs = table("graph_runs", *map(column, (
    "run_id", "group_id", "revision_no", "status", "active_group_id", "started_at", "started_by", "stopped_at",
    "finished_at", "last_event_seq", "policy_source", "policy_set_id", "policy_set_version", "policy_digest",
    "updated_at", "run_mode", "idle_reason", "step_node_keys")))

graph_attempt_runs = table("graph_attempt_runs", *map(column, (
    "exec_id", "attempt_id", "run_id", "kind", "status", "lease_token", "lease_expires_at", "ai_run_id",
    "cancel_requested_at", "created_at", "ended_at", "lease_touch_seq", "request_json", "assignment_stage",
    "assignment_seq")))

# Account and system settings

system_settings = table("system_settings", *map(column, (
    "setting_key", "setting_value", "value_type", "description", "updated_at", "updated_by")))

notification_seen = table("notification_seen", *map(column, (
    "user_id", "project_id", "last_seen_at")))

user_card_layout = table("user_card_layout", *map(column, (
    "user_id", "preference", "created_at", "updated_at")))

user_card_run_defaults = table("user_card_run_defaults", *map(column, (
    "user_id", "time_limit_sec", "verify_run_sec", "ai_judge_run_sec", "code_case_timeout_sec", "updated_at",
    "verify_max_runs", "ai_judge_runs", "restart", "review_count", "after_review_exhausted_run",
    "after_review_exhausted_test", "review_count_test")))

user_designer_font_scale = table("user_designer_font_scale", *map(column, (
    "user_id", "scale_all", "scale_chat", "scale_document", "scale_panel", "scale_code", "scale_terminal",
    "created_at", "updated_at")))

user_designer_layout = table("user_designer_layout", *map(column, (
    "user_id", "left_width", "right_width", "bottom_height", "created_at", "updated_at")))

user_designer_theme = table("user_designer_theme", *map(column, (
    "user_id", "taskbar_style", "created_at", "updated_at")))

user_designer_view = table("user_designer_view", *map(column, (
    "user_id", "hide_project", "hide_file", "hide_palette", "hide_conversation", "hide_git", "start_density",
    "created_at", "updated_at", "right_tab_order", "right_tab_floating")))

user_quick_messages = table("user_quick_messages", *map(column, (
    "id", "user_id", "title", "message", "kind", "sort_order", "created_at", "updated_at")))

user_ui_settings = table("user_ui_settings", *map(column, (
    "user_id", "ai_finished_card_retention_minutes", "created_at", "updated_at")))

# Accounts and sign-in

users = table("users", *map(column, (
    "user_id", "username", "email", "password", "totp_secret", "is_active", "is_admin", "first_login_required",
    "created_at", "updated_at", "totp_failed_count", "totp_locked_until", "login_failed_count", "login_locked_until",
    "last_login_at", "invited_at", "invite_token_hash", "invite_expires_at", "authz_version", "auth_source",
    "display_name")))

auth_sessions = table("auth_sessions", *map(column, (
    "session_id", "user_id", "created_at", "last_used_at", "device_label", "ip_display", "revoked_at",
    "revoke_reason")))

refresh_tokens = table("refresh_tokens", *map(column, (
    "jti", "user_id", "issued_at", "expires_at", "revoked_at", "replaced_by", "session_id")))

token_blacklist = table("token_blacklist", *map(column, (
    "jti", "user_id", "revoked_at", "expires_at")))

tokens = table("tokens", *map(column, (
    "token_id", "hash", "pepper_id", "project", "group_id", "doc_ref", "action_scope", "issued_to", "created_at",
    "expires_at", "consumed_at", "revoked_at", "scratch_dir", "dry_run_count", "continuation_target_seq",
    "continuation_review_mode", "continuation_locale", "merge_id", "continuation_instruction_mode", "provider_id",
    "ai_run_id", "continuation_auto_approve_item_seqs", "revoke_claim", "failure_origin_target_run_id",
    "failure_origin_before_marker", "source_access", "command_access", "client_device", "chat_mode")))

backup_codes = table("backup_codes", *map(column, (
    "id", "user_id", "code", "used_at", "created_at")))

# Roles and permissions

roles = table("roles", *map(column, (
    "role_id", "role_name", "description", "is_system", "created_at", "updated_at")))

permissions = table("permissions", *map(column, (
    "permission_id", "permission_name", "description", "created_at")))

role_permissions = table("role_permissions", *map(column, (
    "role_id", "permission_id")))

user_project_roles = table("user_project_roles", *map(column, (
    "user_id", "project_id", "role_id", "granted_at", "granted_by")))

rbac_state = table("rbac_state", *map(column, (
    "state_key", "global_version", "updated_at")))

rbac_change_audit = table("rbac_change_audit", *map(column, (
    "change_id", "actor_id", "operation", "target_id", "changed_at")))

rbac_migrations = table("rbac_migrations", *map(column, (
    "migration_id", "status", "attempt", "started_at", "finished_at", "before_digest", "after_digest", "summary",
    "diff", "error", "updated_at")))

permissions_legacy_0090 = table("permissions_legacy_0090", *map(column, (
    "permission_id",)))

role_permissions_legacy_0090 = table("role_permissions_legacy_0090", *map(column, (
    "role_id", "permission_id")))

# Workspaces and teams

workspaces = table("workspaces", *map(column, (
    "workspace_id", "name", "name_key", "status", "is_default", "ai_policy_mode", "project_create_policy",
    "default_access_owner", "default_access_admin", "default_access_member", "created_by", "created_at",
    "updated_at")))

workspace_members = table("workspace_members", *map(column, (
    "workspace_id", "user_id", "role", "added_by", "created_at", "updated_at")))

workspace_teams = table("workspace_teams", *map(column, (
    "workspace_id", "team_id", "role", "added_by", "created_at", "updated_at")))

workspace_project_access = table("workspace_project_access", *map(column, (
    "project_id", "user_id", "workspace_id", "access", "updated_by", "updated_at")))

workspace_role_permissions = table("workspace_role_permissions", *map(column, (
    "workspace_role", "permission_id")))

workspace_ai_allowlist = table("workspace_ai_allowlist", *map(column, (
    "workspace_id", "resource_type", "resource_id", "status", "source", "requested_by", "decided_by", "created_at",
    "updated_at")))

teams = table("teams", *map(column, (
    "team_id", "name", "created_by", "created_at", "updated_at", "is_active")))

team_members = table("team_members", *map(column, (
    "team_id", "user_id", "added_by", "created_at")))

team_project_roles = table("team_project_roles", *map(column, (
    "team_id", "project_id", "role_id", "granted_by", "granted_at")))

# Projects and documents

projects = table("projects", *map(column, (
    "project_id", "project_name", "description", "is_active", "created_at", "updated_at", "color", "source_path",
    "workspace_id")))

project_settings = table("project_settings", *map(column, (
    "project_id", "group_structure", "digits_group", "digits_sub_group", "digits_type", "storage_root_override",
    "updated_at", "branch", "source_mode_override", "ai_mode", "ai_default_provider_id", "tr_self_check_enabled")))

groups = table("groups", *map(column, (
    "group_id", "project_id", "module", "parent_id", "title", "priority", "status", "created_at", "updated_at",
    "closed_at", "deleted_at", "work_base_ref", "graph_execution_limit", "archived_at", "archived_by",
    "archive_restored_at")))

documents = table("documents", *map(column, (
    "id", "doc_id", "project_id", "module", "group_id", "sub_group_id", "type_code", "seq", "title", "file_path",
    "filename", "status", "owner_id", "priority", "due_date", "direction", "review_required", "tv_type",
    "pass_criteria", "worker_tier", "target_id", "triggered_by", "superseded_by", "previous_tv", "previous_t",
    "previous_ds", "created_at", "meta", "updated_at", "workflow_steps", "revision_no", "doc_review_status",
    "rejection_reason", "branch", "rejection_history", "commit_message", "origin_provider_name", "origin_ai_run_id")))

document_types = table("document_types", *map(column, (
    "id", "project_id", "type_code", "series", "is_system", "is_active", "sort_order", "created_at", "updated_at",
    "color", "description", "type_name")))

events = table("events", *map(column, (
    "event_id", "doc_id", "event_type", "actor_user_id", "memo_file", "file_hash", "reason", "related_doc_id",
    "related_target_id", "note", "created_at")))

# Requests and runs whose project is looked up by id

chat_command_requests = table("chat_command_requests", *map(column, (
    "request_id", "ai_run_id", "doc_id", "project_id", "group_id", "token_id", "issued_to", "provider_name",
    "program", "args_json", "cwd_relative", "timeout_seconds", "category", "policy", "status", "decision_source",
    "decided_by", "decided_at", "started_at", "finished_at", "duration_ms", "exit_code", "timed_out", "stdout_tail",
    "stderr_tail", "stdout_truncated", "stderr_truncated", "error_code", "created_at", "updated_at", "run_start_seq",
    "anchor_seq", "anchor_position", "anchor_state")))

attachment_upload_requests = table("attachment_upload_requests", *map(column, (
    "request_id", "project_id", "group_id", "origin", "source_doc_id", "target_flow_id", "target_node_key",
    "target_doc_id", "target_title", "ai_run_id", "graph_run_id", "token_id", "requested_by", "provider_name",
    "original_filename", "filename", "size", "content_type", "content_sha256", "staging_path", "note", "status",
    "decision", "decided_by", "decided_at", "final_doc_id", "final_filename", "approve_phase", "approve_temp_name",
    "backup_path", "backup_expires_at", "error_code", "run_start_seq", "expires_at", "created_at", "updated_at")))

evidence_delete_requests = table("evidence_delete_requests", *map(column, (
    "request_id", "project_id", "group_id", "source_doc_id", "ai_run_id", "token_id", "requested_by", "provider_name",
    "run_start_seq", "note", "ts_doc_id", "card_name", "case_id", "attempt", "kind", "evidence_key", "filename",
    "size", "content_type", "content_sha256", "status", "pending_slot", "result_code", "decided_by", "decided_at",
    "expires_at", "created_at", "updated_at")))

case_self_check_requests = table("case_self_check_requests", *map(column, (
    "request_id", "ai_run_id", "doc_id", "project_id", "group_id", "token_id", "issued_to", "provider_name",
    "scenario_id", "status", "decision_source", "decided_by", "decided_at", "error_code", "run_start_seq", "ended_at",
    "created_at", "updated_at")))

case_self_check_items = table("case_self_check_items", *map(column, (
    "request_id", "case_id", "case_label", "exec_id", "position", "verdict", "judged_at")))

tr_self_check_runs = table("tr_self_check_runs", *map(column, (
    "self_check_run_id", "project_id", "group_id", "tr_doc_id", "owner_token_id", "draft_doc_ref", "linked_at",
    "requested_by", "policy_version", "program", "args_json", "resolved_executable_path", "resolved_executable_name",
    "executable_origin", "cwd_relative", "timeout_seconds", "env_keys_json", "status", "active_key", "exit_code",
    "timed_out", "cancel_requested", "stdout_tail", "stderr_tail", "source_head_before", "source_head_after",
    "source_branch_before", "source_branch_after", "source_refs_hash_before", "source_refs_hash_after",
    "source_index_hash_before", "source_index_hash_after", "source_status_hash_before", "source_status_hash_after",
    "index_lock_before", "index_lock_after", "source_changed_during_run", "worktree_state_changed",
    "source_lock_holder", "process_owner_kind", "target_pid", "target_start_identity", "supervisor_pid",
    "supervisor_start_identity", "recovery_state", "recovery_reason", "error_code", "cleanup_pending",
    "cleanup_error", "created_at", "started_at", "finished_at", "updated_at", "owner_instance_id", "owner_marker",
    "attempt_id", "input_commit", "result_summary", "environment_evidence", "host_node_key", "cpu_reservation",
    "cpu_share_requested", "enqueued_at", "snapshot_path", "queue_key", "queue_lease_owner", "queue_lease_until",
    "queue_requeue_count", "queue_order", "queue_claimed_at", "verify_stage_key", "verify_max_runs",
    "verify_timeout_sec", "verify_started_count", "command_ram_mb", "copy_key")))

test_runs = table("test_runs", *map(column, (
    "run_id", "doc_id", "revision_no", "status", "triggered_via", "runner_id", "case_total", "case_passed",
    "case_failed", "error", "picked_at", "started_at", "finished_at", "port", "tsr_doc_id", "created_at",
    "source_root", "source_root_kind", "locale", "failure_origin", "failure_origin_reviewer_id",
    "failure_origin_findings", "failure_origin_comment", "failure_origin_reviewed_at", "failure_origin_ai_run_id",
    "failure_origin_actual_provider_id", "failure_origin_actual_provider_name", "contract_version", "overall",
    "result_meta")))

# Git state and shared locks

server_instance = table("server_instance", *map(column, (
    "instance_id", "node_key", "pid", "process_started_at", "started_at", "heartbeat_at", "status", "stopped_at",
    "touch_seq")))

resource_lock = table("resource_lock", *map(column, (
    "lock_key", "domain", "project_id", "group_id", "target_key", "holder_ctx_id", "holder_kind", "job_id",
    "instance_id", "lock_epoch", "hold_class", "acquired_at", "heartbeat_until", "protected", "protect_reason",
    "protected_at", "exec_state", "exec_pid", "exec_started_at", "exec_seq")))

project_git_config = table("project_git_config", *map(column, (
    "project_id", "repo_url", "provider", "username", "secret_enc", "base_branch", "default_finalize_action",
    "enabled", "created_at", "updated_at", "translate_url", "author_name", "author_email", "tr_scope_stage",
    "default_merge_target")))

group_git_state = table("group_git_state", *map(column, (
    "group_id", "project_id", "branch", "worktree_registered", "status", "merge_id", "merge_commit", "created_at",
    "updated_at", "provision_error", "provision_failed_at", "last_cancel_block_reason", "last_cancel_block_sub",
    "last_cancel_block_at", "initial_source_sync_at", "initial_source_sync_sha", "final_approval_retry",
    "work_base_sha", "work_base_sync_sha", "work_base_state", "work_base_evidence", "work_base_recorded_at",
    "approval_freeze_job_id", "approval_freeze_state", "approval_freeze_at", "touch_seq")))

group_work_base_sync_log = table("group_work_base_sync_log", *map(column, (
    "log_id", "group_id", "project_id", "kind", "source_ref", "source_sha", "result_head", "merge_id", "actor",
    "evidence", "created_at")))

# Merge sessions

git_merge_session = table("git_merge_session", *map(column, (
    "merge_id", "group_id", "status", "created_at", "closed_at", "touched_at", "finalize_action", "kind", "context",
    "owner_type", "project_id")))

git_merge_session_file = table("git_merge_session_file", *map(column, (
    "merge_id", "path", "resolved", "resolved_at")))

git_merge_session_claim = table("git_merge_session_claim", *map(column, (
    "merge_id", "claim_token", "owner_instance_id", "purpose", "claimed_at", "lease_until", "last_owner_instance_id",
    "last_purpose", "last_outcome", "last_released_at")))

git_merge_request_binding = table("git_merge_request_binding", *map(column, (
    "kind", "request_id", "binding_digest", "merge_id", "group_id", "created_at")))

git_resolution_checkpoint = table("git_resolution_checkpoint", *map(column, (
    "checkpoint_id", "project_id", "group_id", "source_merge_id", "target_branch", "source_branch", "base_head",
    "merge_head", "expected_remote_head", "resolved_paths", "conflict_origins", "provenance", "state",
    "replay_merge_id", "replay_result", "created_at", "updated_at")))

# Gate approval decisions

gate_decisions = table("gate_decisions", *map(column, (
    "decision_id", "group_id", "run_id", "node_key", "attempt_id", "valid_attempt_key", "revision_no",
    "policy_version", "actor_user_id", "request_id", "request_fingerprint", "decision", "decision_comment", "status",
    "decision_version", "settings_version", "settings_json", "frozen_sha", "input_attempt_ref", "target_remote",
    "target_branch", "target_sha", "job_id", "previous_decision_id", "superseded_by_decision_id", "time_machine_ref",
    "last_error_code", "close_kind", "closed_by", "close_reason", "closed_at", "recovery_reset_required",
    "accepted_at", "completed_at", "updated_at", "accept_wake", "accept_event_seq")))

gate_decision_requests = table("gate_decision_requests", *map(column, (
    "decision_id", "actor_user_id", "action", "request_id", "request_fingerprint", "http_status", "response_json",
    "created_at")))

gate_decision_effects = table("gate_decision_effects", *map(column, (
    "decision_id", "phase", "status", "target_ref", "sha_before", "sha_after", "evidence_json", "archive_id",
    "error_code", "recovery_state", "recovery_ref", "attempt_count", "evidence_version", "reviewed_evidence_version",
    "created_at", "updated_at")))

gate_archive_checkpoints = table("gate_archive_checkpoints", *map(column, (
    "archive_id", "decision_id", "group_id", "run_id", "node_key", "attempt_id", "source_sha", "applied_sha",
    "ref_name", "applied_ref", "restore_info", "preserved_at", "last_restored_at")))

gate_cleanup_records = table("gate_cleanup_records", *map(column, (
    "cleanup_id", "group_id", "run_id", "job_id", "branch_name", "end_head_sha", "basis_kind", "basis_ref",
    "basis_sha", "reachable", "keep_requested", "result", "result_reason", "evidence_json", "created_at")))

# Graph nodes, run events and workflow events

graph_node_runs = table("graph_node_runs", *map(column, (
    "run_id", "node_key", "status", "result_doc_id", "root_bound", "opened_at", "finished_at",
    "dispatch_token_issued", "dispatch_issued_to", "dispatch_mention_id", "dispatch_error_code", "updated_at",
    "stage", "instruction_doc_id", "result_event_floor")))

graph_node_attempts = table("graph_node_attempts", *map(column, (
    "attempt_id", "run_id", "node_key", "revision_no", "status", "active_node_key", "invalidated_reason",
    "input_commit", "created_at", "ended_at", "result_commit", "integration_status", "integration_reason",
    "integrated_commit", "input_source", "input_attempt_ids")))

graph_node_documents = table("graph_node_documents", *map(column, (
    "group_id", "node_key", "slot", "doc_type", "doc_id", "owned", "ordinal", "created_at", "created_by")))

graph_run_events = table("graph_run_events", *map(column, (
    "run_id", "event_seq", "event_type", "node_key", "from_status", "to_status", "cause", "result_doc_id",
    "canvas_state", "actor_user_id", "reason", "payload_json", "created_at")))

graph_run_token_map = table("graph_run_token_map", *map(column, (
    "token_id", "run_id", "node_key", "mapped_at", "stage", "attempt_id", "map_kind")))

workflow_events = table("workflow_events", *map(column, (
    "id", "event_type", "project_id", "group_id", "document_id", "actor_user_id", "from_state", "to_state",
    "metadata", "created_at")))

# Graph definitions, revisions and card identity

graph_drafts = table("graph_drafts", *map(column, (
    "group_id", "draft_version", "base_revision_no", "created_at", "created_by", "updated_at", "updated_by")))

graph_draft_nodes = table("graph_draft_nodes", *map(column, (
    "group_id", "node_key", "ordinal", "node_type", "doc_type", "palette_item_id", "label", "assignee_kind",
    "assignee_user_id", "assignee_provider_id")))

graph_draft_edges = table("graph_draft_edges", *map(column, (
    "group_id", "edge_id", "ordinal", "source_node_key", "target_node_key", "condition_json")))

graph_revisions = table("graph_revisions", *map(column, (
    "group_id", "revision_no", "source_draft_version", "base_revision_no", "confirmed_at", "confirmed_by")))

graph_revision_nodes = table("graph_revision_nodes", *map(column, (
    "group_id", "revision_no", "node_key", "ordinal", "node_type", "doc_type", "palette_item_id", "label",
    "assignee_kind", "assignee_user_id", "assignee_provider_id")))

graph_revision_edges = table("graph_revision_edges", *map(column, (
    "group_id", "revision_no", "edge_id", "ordinal", "source_node_key", "target_node_key", "condition_json")))

graph_draft_subflow_members = table("graph_draft_subflow_members", *map(column, (
    "group_id", "node_key", "subflow_key")))

graph_revision_subflow_members = table("graph_revision_subflow_members", *map(column, (
    "group_id", "revision_no", "node_key", "subflow_key")))

graph_subflow_viewports = table("graph_subflow_viewports", *map(column, (
    "group_id", "user_id", "subflow_key", "x", "y", "zoom", "updated_at")))

graph_retired_node_keys = table("graph_retired_node_keys", *map(column, (
    "group_id", "node_key", "reason", "retired_at")))

graph_flow_guards = table("graph_flow_guards", *map(column, (
    "group_id", "guard_seq", "created_at")))

graph_root_bindings = table("graph_root_bindings", *map(column, (
    "group_id", "node_key", "doc_id", "doc_type", "bound_at_revision_no", "bound_at", "bound_by")))

graph_assignments = table("graph_assignments", *map(column, (
    "group_id", "assigned_revision_no", "assigned_at", "assigned_by")))

graph_node_title_states = table("graph_node_title_states", *map(column, (
    "group_id", "node_key", "title", "title_source", "human_edited", "opportunity_state", "close_reason",
    "claimed_token_id", "claimed_ai_run_id", "claimed_at", "closed_at", "version", "created_at", "updated_at",
    "updated_by")))

graph_identity_records = table("graph_identity_records", *map(column, (
    "group_id", "sequence_tag", "recorded_at", "recorded_by")))

graph_identity_rows = table("graph_identity_rows", *map(column, (
    "group_id", "node_key", "identity_source", "item_id", "item_seq", "item_type", "label", "sort_order",
    "source_wp_card_id", "result_doc_id", "is_protected")))

# Canvas layout and lines

graph_node_positions = table("graph_node_positions", *map(column, (
    "group_id", "node_key", "x", "y", "updated_at", "updated_by")))

graph_viewports = table("graph_viewports", *map(column, (
    "group_id", "user_id", "x", "y", "zoom", "updated_at")))

graph_layout_undo = table("graph_layout_undo", *map(column, (
    "undo_id", "group_id", "user_id", "positions", "created_at", "used_at")))

chat_card_layout_marks = table("chat_card_layout_marks", *map(column, (
    "group_id", "node_key", "user_id", "anchor_key", "x", "y", "placed_at", "sample_direction", "sample_gap",
    "moved_at")))

user_canvas_width = table("user_canvas_width", *map(column, (
    "user_id", "width", "updated_at")))

graph_line_mainlines = table("graph_line_mainlines", *map(column, (
    "group_id", "source_node_key", "target_node_key", "updated_at", "updated_by")))

graph_line_pins = table("graph_line_pins", *map(column, (
    "group_id", "line_no", "head_node_key", "pinned_at")))

graph_line_edge_order = table("graph_line_edge_order", *map(column, (
    "group_id", "edge_id", "seq")))

# Graph run commands, policies, propagation and recovery

graph_run_command_requests = table("graph_run_command_requests", *map(column, (
    "group_id", "command_request_id", "state", "run_id", "command_seq", "mode", "cause", "actor_user_id",
    "created_at")))

graph_run_policy_entries = table("graph_run_policy_entries", *map(column, (
    "run_id", "policy_key", "policy_value", "impl_version")))

graph_propagations = table("graph_propagations", *map(column, (
    "run_id", "source_event_seq", "node_key", "outcome", "status", "created_at", "done_at")))

graph_recovery_requests = table("graph_recovery_requests", *map(column, (
    "group_id", "request_id", "fingerprint", "operation", "previous_run_id", "response_json")))

graph_recovery_inputs = table("graph_recovery_inputs", *map(column, (
    "owner_id", "group_id", "input_json")))

graph_document_recovery_items = table("graph_document_recovery_items", *map(column, (
    "operation_id", "group_id", "node_key", "generation", "item_kind", "item_id", "disposition", "detail_json",
    "created_at")))

# Card numbers, settings and memos

graph_card_numbers = table("graph_card_numbers", *map(column, (
    "group_id", "node_key", "card_no", "created_at")))

graph_card_counters = table("graph_card_counters", *map(column, (
    "group_id", "next_card_no", "created_at", "updated_at")))

graph_node_settings = table("graph_node_settings", *map(column, (
    "group_id", "node_key", "field", "value_json", "updated_at", "updated_by", "value_source")))

graph_node_settings_version = table("graph_node_settings_version", *map(column, (
    "group_id", "node_key", "version", "updated_at")))

card_run_default_apply_requests = table("card_run_default_apply_requests", *map(column, (
    "user_id", "request_id", "result_json", "created_at")))

card_run_default_apply_flows = table("card_run_default_apply_flows", *map(column, (
    "user_id", "request_id", "flow_id", "result_json", "created_at")))

graph_node_memos = table("graph_node_memos", *map(column, (
    "memo_id", "group_id", "node_key", "title", "body", "ai_ref", "created_by", "created_at", "updated_at",
    "updated_by")))

# Card commands

commands = table("commands", *map(column, (
    "command_id", "kind", "name", "template", "created_at", "updated_at")))

graph_node_commands = table("graph_node_commands", *map(column, (
    "group_id", "node_key", "commands_json", "version", "updated_at", "updated_by")))

graph_node_command_runs = table("graph_node_command_runs", *map(column, (
    "command_run_id", "group_id", "node_key", "run_no", "graph_run_id", "trigger_kind", "status", "total",
    "succeeded", "stopped_at", "requested_by", "started_at", "finished_at", "results_json")))

# Card completion, document decisions and merge retries

graph_card_completions = table("graph_card_completions", *map(column, (
    "completion_id", "run_id", "group_id", "node_key", "attempt_id", "result_doc_id", "generation", "revision_no",
    "cause", "actor_kind", "actor_id", "requested_by", "verdict_id", "status", "status_reason", "created_at",
    "applied_at", "applied_event_seq", "status_changed_at")))

graph_card_completion_meta = table("graph_card_completion_meta", *map(column, (
    "meta_key", "meta_value")))

graph_card_completion_decisions = table("graph_card_completion_decisions", *map(column, (
    "completion_id", "decision_id")))

graph_document_decision_requests = table("graph_document_decision_requests", *map(column, (
    "request_id", "group_id", "node_key", "request_key", "request_hash", "decision_version", "actor_id",
    "context_json", "result_json", "created_at")))

graph_document_decisions = table("graph_document_decisions", *map(column, (
    "decision_id", "request_id", "group_id", "node_key", "slot", "doc_id", "revision_no", "document_mark_json",
    "decision_version", "action", "before_state", "after_state", "actor_kind", "actor_id", "cause", "reason",
    "request_key", "cascade_from", "created_at")))

graph_attempt_report_baselines = table("graph_attempt_report_baselines", *map(column, (
    "attempt_id", "run_id", "group_id", "node_key", "doc_id", "revision_no", "body_sha256", "body_event_id",
    "carried_from", "recorded_at")))

graph_merge_auto_resolve = table("graph_merge_auto_resolve", *map(column, (
    "merge_id", "attempt_id", "group_id", "node_key", "run_id", "state", "payload", "version", "owner",
    "claim_until")))

# Workflow return points

workflow_return_points = table("workflow_return_points", *map(column, (
    "id", "group_id", "front_seq", "created_at", "updated_at", "root_prev_status")))

workflow_return_point_docs = table("workflow_return_point_docs", *map(column, (
    "return_point_id", "doc_id", "seq", "prev_status", "fingerprint")))

# Chat

chat_placed_cards = table("chat_placed_cards", *map(column, (
    "group_id", "node_key", "chat_doc_id", "token_id", "ai_run_id", "placed_by", "placed_at")))

chat_card_role_audit = table("chat_card_role_audit", *map(column, (
    "audit_id", "group_id", "node_key", "role", "before_json", "after_json", "changed", "settings_version",
    "token_id", "ai_run_id", "chat_doc_id", "actor_user_id", "created_at")))

chat_card_setting_audit = table("chat_card_setting_audit", *map(column, (
    "audit_id", "group_id", "node_key", "field", "before_json", "after_json", "changed", "settings_version",
    "token_id", "ai_run_id", "chat_doc_id", "actor_user_id", "created_at")))

chat_card_followups = table("chat_card_followups", *map(column, (
    "group_id", "chat_doc_id", "user_id", "project_id", "armed_mode", "state", "wakes_used", "armed_ai_run_id",
    "last_wake_ai_run_id", "armed_at", "updated_at")))

user_chat_settings = table("user_chat_settings", *map(column, (
    "user_id", "send_action", "context_mode", "context_turns", "created_at", "updated_at", "checkpoint_max_turns")))

user_chat_command_policy = table("user_chat_command_policy", *map(column, (
    "user_id", "command_policy", "created_at", "updated_at")))

user_chat_case_self_check = table("user_chat_case_self_check", *map(column, (
    "user_id", "auto_approve", "created_at", "updated_at")))

user_chat_edge_level = table("user_chat_edge_level", *map(column, (
    "user_id", "level", "created_at", "updated_at")))

user_chat_commit_style = table("user_chat_commit_style", *map(column, (
    "user_id", "mode", "style_text", "created_at", "updated_at")))

chat_edge_lines = table("chat_edge_lines", *map(column, (
    "line_key", "sort_order", "text_ko", "text_en", "text_ja", "for_low", "for_mid", "for_high",
    "only_when_step_missing", "enabled", "created_at", "updated_at")))

chat_edge_calls = table("chat_edge_calls", *map(column, (
    "token_id", "user_id", "project_id", "group_id", "doc_id", "ai_run_id", "level", "fallback", "turn_seq",
    "allowance_id", "blocked_action", "missing_steps", "allow_text", "request_seq", "changed_source",
    "source_before", "source_same", "edit_once_carry", "created_at", "updated_at")))

chat_edge_allowances = table("chat_edge_allowances", *map(column, (
    "allowance_id", "doc_id", "turn_seq", "blocked_token_id", "user_id", "state", "held_token_id", "held_run_id",
    "created_at", "updated_at")))

user_chat_execution_limits = table("user_chat_execution_limits", *map(column, (
    "user_id", "timeout_seconds", "command_timeout_seconds", "card_followup_limit", "created_at", "updated_at")))

user_chat_flow_provider = table("user_chat_flow_provider", *map(column, (
    "user_id", "project_id", "group_id", "provider_id", "created_at", "updated_at")))

user_chat_source_access = table("user_chat_source_access", *map(column, (
    "user_id", "project_id", "group_id", "source_access_mode", "one_shot_token_id", "one_shot_claimed_at",
    "created_at", "updated_at")))

# Conversations

conversation_docs = table("conversation_docs", *map(column, (
    "doc_id", "migration_state", "intro", "failure_reason", "turns_migrated", "lock_owner", "lock_acquired_at",
    "migrated_at", "created_at", "updated_at")))

conversation_participants = table("conversation_participants", *map(column, (
    "id", "doc_id", "participant_key", "kind", "display_name", "first_seen_seq", "last_read_seq", "last_viewed_seq",
    "last_written_seq", "last_seen_at")))

conversation_turns = table("conversation_turns", *map(column, (
    "id", "doc_id", "seq", "speaker", "participant_key", "display_name", "locale", "body", "body_hash",
    "based_on_seq", "stale_since_seq", "source_run_id", "idempotency_key", "idempotency_hash", "created_at",
    "message_version", "edited_at", "deleted_at", "audio_id")))

conversation_backward_page_audit = table("conversation_backward_page_audit", *map(column, (
    "id", "doc_id", "participant_key", "actor_kind", "before_seq", "returned_count", "created_at")))

document_mention_copies = table("document_mention_copies", *map(column, (
    "user_id", "doc_id", "mention_kind", "copied_at")))

message_images = table("message_images", *map(column, (
    "image_id", "flow_id", "project_id", "uploaded_by", "sha256", "media_type", "size", "width", "height",
    "file_path", "state", "created_at", "linked_at")))

message_image_links = table("message_image_links", *map(column, (
    "flow_id", "conversation_id", "seq", "image_id", "position")))

message_audio = table("message_audio", *map(column, (
    "audio_id", "flow_id", "project_id", "uploaded_by", "sha256", "size", "transcript", "state", "created_at",
    "conversation_id", "seq")))

user_conversation_settings = table("user_conversation_settings", *map(column, (
    "user_id", "doc_id", "provider_id", "context_checkpoint_seq", "updated_at", "context_checkpoint_kind",
    "timeout_minutes", "timeout_seconds", "command_timeout_seconds", "card_followup_limit")))

# Commit records and approval attempts

tr_commit_ledger = table("tr_commit_ledger", *map(column, (
    "id", "group_id", "doc_id", "state", "commit_sha", "commit_subject", "skip_reason", "cancel_commit",
    "cancel_reason", "canceled_at", "cancel_attempt_log", "created_at", "updated_at", "restored_from_id",
    "reopened_terminal_at", "attempt_id", "node_key")))

tr_history_recovery = table("tr_history_recovery", *map(column, (
    "id", "recovery_id", "project_id", "group_id", "doc_id", "operation", "source_ledger_row_id", "phase",
    "pre_git_head_sha", "git_commit_sha", "resolution", "error_detail", "created_at", "updated_at")))

tr2_approval_attempts = table("tr2_approval_attempts", *map(column, (
    "id", "attempt_id", "request_key", "tr2_doc_id", "project_id", "group_id", "document_revision", "document_etag",
    "approval_round", "actor_user_id", "spec_fingerprint", "baseline_fingerprint", "live_fingerprint", "state",
    "phase", "result_code", "error_code", "error_detail", "precheck_json", "apply_json", "validation_json",
    "commit_json", "ledger_json", "backup_bundle_id", "pre_apply_head_sha", "commit_sha", "ledger_row_id",
    "started_at", "heartbeat_at", "finished_at", "updated_at")))

review_count_exclusions = table("review_count_exclusions", *map(column, (
    "exclusion_id", "review_id", "doc_ref", "review_run_id", "revision_no", "cause", "wait_id", "basis",
    "question_item_ids", "created_at")))

review_dry_run_receipts = table("review_dry_run_receipts", *map(column, (
    "receipt_id", "token_id", "project_id", "group_id", "doc_id", "revision_no", "action_scope", "payload_identity",
    "issued_at", "expires_at", "used_at", "superseded_at", "encoding_provenance", "created_at", "updated_at")))

commit_reflections = table("commit_reflections", *map(column, (
    "id", "project_id", "group_id", "node_key", "commit_sha", "parent_sha", "commit_kind", "status", "error_code",
    "subject", "doc_id", "attempt_id", "file_count", "created_at", "removed_operation_id", "removed_at",
    "replaced_by_sha", "line_no", "source_node_key")))

commit_reflection_files = table("commit_reflection_files", *map(column, (
    "id", "reflection_id", "path", "path_b64", "change_type", "before_sha256", "before_size", "after_sha256",
    "after_size", "is_binary")))

# Self-check queue

tr_self_check_anchors = table("tr_self_check_anchors", *map(column, (
    "anchor_id", "project_id", "group_id", "prev_doc_ref", "open_key", "tr_doc_id", "state", "base_commit", "reason",
    "first_token_id", "created_at", "linked_at")))

tr_self_check_anchor_tokens = table("tr_self_check_anchor_tokens", *map(column, (
    "token_id", "anchor_id", "created_at")))

tr_self_check_owner_scopes = table("tr_self_check_owner_scopes", *map(column, (
    "scope_id", "ai_run_id", "hop_id", "provider_attempt_id", "owner_token_id", "project_id", "group_id", "closed_at",
    "cancel_requested", "close_reason")))

tr_self_check_run_progress = table("tr_self_check_run_progress", *map(column, (
    "self_check_run_id", "scope_id", "ai_run_id", "hop_id", "provider_attempt_id", "owner_token_id", "project_id",
    "group_id", "progress_seq", "output_bytes", "state_rank", "status", "event_kind", "progress_at")))

tr_self_check_capacity_lock = table("tr_self_check_capacity_lock", *map(column, (
    "lock_id", "updated_at")))

# Test runs, scenarios and evidence deletion

test_run_cases = table("test_run_cases", *map(column, (
    "id", "run_id", "kind", "case_no", "case_title", "cmd", "expect", "result", "exit_code", "duration_ms",
    "output_tail", "finished_at", "assert_mode", "actual", "comparison_result", "case_status", "case_meta")))

test_case_remarks = table("test_case_remarks", *map(column, (
    "remark_id", "doc_id", "case_id", "author_kind", "author_name", "phase", "state", "body", "ai_reply",
    "created_at", "updated_at", "resolved_at", "scenario_id", "scenario_case_id")))

test_scenarios = table("test_scenarios", *map(column, (
    "scenario_id", "flow_id", "node_key", "anchor_doc_id", "title", "created_via", "change_seq",
    "approved_snapshot_id", "migrated_from", "created_at", "updated_at")))

test_cases = table("test_cases", *map(column, (
    "case_id", "scenario_id", "case_label", "order_no", "title", "category", "content", "case_procedure", "expected",
    "check_method", "checker", "run_command", "run_cwd", "automation_ref", "timeout_sec", "input", "check_points",
    "test_assets", "required", "definition_version", "state", "removed_at", "removed_by", "created_by", "created_at",
    "updated_by", "updated_at", "retest_of", "flow_case_id")))

flow_test_case_groups = table("flow_test_case_groups", *map(column, (
    "case_group_id", "flow_id", "name", "created_by", "created_at", "updated_by", "updated_at")))

flow_test_cases = table("flow_test_cases", *map(column, (
    "flow_case_id", "flow_id", "case_group_id", "title", "title_edited_at", "content", "case_procedure", "expected",
    "check_method", "checker", "run_command", "run_cwd", "automation_ref", "timeout_sec", "input", "check_points",
    "test_assets", "content_edited_at", "content_edited_over", "set_in_window_at", "merged_into", "created_by",
    "created_at", "updated_by", "updated_at")))

test_case_versions = table("test_case_versions", *map(column, (
    "case_id", "definition_version", "title", "required", "content", "case_procedure", "expected", "check_method",
    "checker", "run_command", "run_cwd", "automation_ref", "timeout_sec", "input", "check_points", "test_assets",
    "changed_by", "changed_at", "change_note", "source_revision", "restored")))

test_case_runs = table("test_case_runs", *map(column, (
    "exec_id", "case_id", "scenario_id", "definition_version", "attempt_id", "actor_kind", "actor_name", "state",
    "outcome", "broken_reason", "skip_reason", "actual", "exit_code", "duration_ms", "output_tail", "source_commit",
    "source_dirty", "basis_id", "basis_detail", "engine_job_id", "legacy_record", "idempotency_key", "started_at",
    "finished_at", "actor_ref")))

test_case_evidence = table("test_case_evidence", *map(column, (
    "evidence_id", "scenario_id", "case_id", "exec_id", "link_state", "attachment_id", "kind", "content_sha256",
    "created_by_kind", "legacy_tag", "state", "created_by", "created_at")))

test_case_reviews = table("test_case_reviews", *map(column, (
    "review_id", "case_id", "scenario_id", "exec_id", "definition_version", "verdict", "note", "reviewer_kind",
    "reviewer_name", "review_round_ref", "legacy_record", "created_at", "judged_source")))

test_scenario_requests = table("test_scenario_requests", *map(column, (
    "scenario_id", "operation", "idempotency_key", "request_sha256", "result", "created_at")))

test_scenario_approvals = table("test_scenario_approvals", *map(column, (
    "snapshot_id", "scenario_id", "change_seq", "approval_kind", "cases", "approved_by", "approved_at")))

evidence_delete_claims = table("evidence_delete_claims", *map(column, (
    "request_id", "owner", "heartbeat_at")))

evidence_delete_bulk_runs = table("evidence_delete_bulk_runs", *map(column, (
    "bulk_id", "source_doc_id", "block_id", "project_id", "group_id", "decision", "state", "total", "processed",
    "done", "skipped", "failed", "started_at", "finished_at", "heartbeat_at")))

# Document revisions, reviews and attachments

document_revisions = table("document_revisions", *map(column, (
    "id", "doc_id", "revision_no", "backup_path", "edit_reason", "linked_doc_id", "created_by", "created_at")))

document_reviews = table("document_reviews", *map(column, (
    "id", "doc_id", "revision_no", "reviewer_id", "verdict", "findings", "comment", "reviewed_at", "created_at",
    "updated_at", "review_run_id", "requested_provider_id", "actual_provider_id", "actual_provider_name",
    "provider_source", "attempt_no", "fallback_used", "review_intent", "superseded_review_id")))

document_review_round_claims = table("document_review_round_claims", *map(column, (
    "review_run_id", "doc_id", "revision_no", "token_id", "claimed_at", "created_at")))

attachments = table("attachments", *map(column, (
    "id", "doc_id", "original_filename", "filename", "file_path", "size", "content_type", "content_sha256",
    "uploaded_by", "uploaded_at", "is_legacy_migrated", "created_at", "test_evidence")))

project_attachment_request_settings = table("project_attachment_request_settings", *map(column, (
    "project_id", "settings_json", "updated_at", "updated_by")))

register_context_failures = table("register_context_failures", *map(column, (
    "id", "recorded_at", "run_id", "correlation_id", "boundary", "action_scope_run", "action_scope_token",
    "action_scope_request", "project_run", "project_token", "group_run", "group_token_db", "group_token_resolved",
    "doc_ref_run", "doc_ref_token", "prev_doc_id_request", "target_doc_id_request", "ai_run_id",
    "axis_first_mismatch", "axes_all_mismatches", "token_id_hash", "expected_fingerprint", "actual_fingerprint",
    "binding_relaxed", "relaxed_axis", "status", "code", "reason", "turn", "notes")))

# Document types and templates

document_type_names = table("document_type_names", *map(column, (
    "document_type_id", "locale", "type_name")))

document_type_descriptions = table("document_type_descriptions", *map(column, (
    "document_type_id", "locale", "description")))

document_type_templates = table("document_type_templates", *map(column, (
    "id", "project_id", "type_code", "template_path", "is_active", "uploaded_by", "uploaded_at")))

document_type_template_contents = table("document_type_template_contents", *map(column, (
    "template_id", "locale", "content", "updated_by", "updated_at")))

# Modules, subgroups and numbering

project_modules = table("project_modules", *map(column, (
    "module_id", "project_id", "name", "title", "created_at", "updated_at", "archived_at", "archived_by")))

sub_groups = table("sub_groups", *map(column, (
    "sub_group_id", "group_id", "title", "status", "created_at", "updated_at")))

group_events = table("group_events", *map(column, (
    "event_id", "group_id", "event_type", "reason", "note", "created_at")))

id_counter = table("id_counter", *map(column, (
    "project_id", "module", "group_seq", "sub_group_seq", "series", "type_code", "last_seq", "updated_at")))

numbering_jobs = table("numbering_jobs", *map(column, (
    "id", "project_id", "requested_by", "target", "from_width", "to_width", "status", "affected_count",
    "error_message", "created_at", "started_at", "finished_at")))

# Workflow sequences

workflow_sequences = table("workflow_sequences", *map(column, (
    "id", "doc_id", "head_advanced_at", "created_at", "updated_at")))

workflow_sequence_items = table("workflow_sequence_items", *map(column, (
    "id", "sequence_id", "item_seq", "type", "label", "doc_class", "sort_order", "result_doc_id", "created_at",
    "updated_at", "note", "source_doc_id", "source_revision_no", "provider_id", "provider_display_name",
    "review_count", "reviewer_provider_id", "reviewer_provider_display_name", "pre_instruction_text",
    "pre_instruction_attachment_json", "source_wp_card_id")))

# Git jobs

operation_job = table("operation_job", *map(column, (
    "job_id", "kind", "project_id", "group_id", "target_key", "request_key", "request_key_hash",
    "request_fingerprint", "has_freeze_phase", "status", "phase", "payload", "evidence", "freeze_record",
    "freeze_completed", "frozen_sha", "frozen_tree", "pin_ref", "attempt_count", "available_at", "lease_owner",
    "lease_token", "lease_until", "claimed_from", "blocked_domain", "blocked_lock_key", "blocked_holder",
    "blocked_operation", "wait_started_at", "last_error_code", "retryable", "cancel_requested", "release_intent",
    "reconcile_claimed", "reconcile_reason", "recovery_since", "phase_note", "requested_by", "result", "created_at",
    "updated_at", "finished_at", "touch_seq")))

git_terminal_cleanup_snapshots = table("git_terminal_cleanup_snapshots", *map(column, (
    "project_id", "last_run_at", "last_run_status", "last_cleaned_count", "pending_json")))

# Command runs and server logs

command_runs = table("command_runs", *map(column, (
    "run_id", "cmd_line", "source_ref", "host_node_key", "argv_json", "cwd", "env_ref", "summary", "timeout_seconds",
    "status", "cancel_requested", "exit_code", "timed_out", "memory_exceeded", "stdout_tail", "stderr_tail",
    "error_code", "slot_id", "lease_owner", "lease_until", "supervisor_pid", "supervisor_start_identity",
    "target_pid", "target_start_identity", "requeue_count", "queue_order", "requested_by", "enqueued_at",
    "started_at", "finished_at", "created_at", "updated_at", "owner_marker", "process_owner_kind", "spawn_started_at",
    "recovery_reason", "ram_mb", "duration_ms", "stdout_raw_b64", "stderr_raw_b64")))

command_queue_lock = table("command_queue_lock", *map(column, (
    "lock_id", "updated_at")))

server_logs = table("server_logs", *map(column, (
    "id", "first_seen_at", "last_seen_at", "level", "logger_name", "location", "func_name", "message", "exc_type",
    "exc_text", "request_id", "source", "repeat_count", "fingerprint", "extra_json")))

# Environment variables and system paths

env_variables = table("env_variables", *map(column, (
    "var_id", "kind", "name", "value", "created_at", "updated_at", "is_secret")))

system_paths = table("system_paths", *map(column, (
    "path_id", "dir", "position", "created_at", "updated_at")))

system_settings_lock = table("system_settings_lock", *map(column, (
    "lock_id", "updated_at")))

# Questions and answers

questions = table("questions", *map(column, (
    "id", "q_id", "project_id", "title", "created_by", "pm_id", "related_doc", "status", "created_at", "updated_at",
    "doc_id")))

question_items = table("question_items", *map(column, (
    "id", "question_id", "seq", "body", "answer_count", "created_at", "updated_at", "title", "asker_kind",
    "options", "asker_ai_run_id", "asker_actual_provider_id", "asker_actual_provider_name", "responder_state",
    "responder_run_id", "responder_requested_provider_id", "responder_provider_source", "responder_error_code",
    "responder_error_message", "responder_attempts", "responder_updated_at")))

answers = table("answers", *map(column, (
    "id", "question_item_id", "body", "author_kind", "author_id", "is_accepted", "created_at", "updated_at",
    "selected_options", "author_ai_run_id", "author_actual_provider_id", "author_actual_provider_name",
    "author_requested_provider_id", "author_provider_source", "author_fallback_used")))

# Question policies, question waits and voice settings

user_policy_sections = table("user_policy_sections", *map(column, (
    "user_id", "section", "body", "enabled", "provider_id", "updated_at")))

user_question_policies = table("user_question_policies", *map(column, (
    "user_id", "body", "updated_at")))

question_loop_waits = table("question_loop_waits", *map(column, (
    "wait_id", "group_id", "doc_ref", "loop_run_id", "graph_exec_id", "graph_attempt_id", "graph_run_id", "node_key",
    "assignment_stage", "assignment_seq", "asked_hop_kind", "asker_inv_id", "asked_round_no", "hop_outcome",
    "resume_stage", "resume_round_no", "resume_attempts_used", "question_item_ids", "status", "waited_at",
    "answered_at", "resume_requested_at", "resume_exec_id", "resumed_at", "resumed_run_id", "ended_at", "end_reason",
    "created_at", "updated_at")))

user_voice_settings = table("user_voice_settings", *map(column, (
    "user_id", "voice_action", "voice_service", "voice_model", "voice_realtime", "updated_at")))

# Schema version

alembic_version = table("alembic_version", *map(column, (
    "version_num",)))
