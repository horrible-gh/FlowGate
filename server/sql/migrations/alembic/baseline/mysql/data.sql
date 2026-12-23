INSERT INTO `ai_run_id_contract` (`singleton`, `version`) VALUES (1, 0);
--;;
INSERT INTO `command_queue_lock` (`lock_id`, `updated_at`) VALUES ('command_queue', NULL);
--;;
INSERT INTO `users` (`user_id`, `username`, `email`, `password`, `totp_secret`, `is_active`, `is_admin`, `first_login_required`, `created_at`, `updated_at`, `totp_failed_count`, `totp_locked_until`, `login_failed_count`, `login_locked_until`, `last_login_at`, `invited_at`, `invite_token_hash`, `invite_expires_at`, `authz_version`, `auth_source`, `display_name`) VALUES ('u-system', 'system', 'system@flowgate.local', '!', NULL, 0, 0, 0, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), 0, NULL, 0, NULL, NULL, NULL, NULL, NULL, 0, 'local', NULL);
--;;
INSERT INTO `engine_recipes` (`id`, `engine`, `label`, `setup`, `run_example`, `notes`, `origin`, `status`, `last_success_run_id`, `last_success_at`, `updated_by`, `created_at`, `updated_at`) VALUES (1, 'pytest', 'Python pytest (venv)', 'python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/pip install pytest', '.venv/bin/pytest server/tests -q', 'Do not pip-install into the system interpreter (PEP668). Never swallow setup failures with ''|| true'' — a failed setup must stay failed so the auto-recovery loop can run.', 'seed', 'active', NULL, NULL, 'seed', CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `engine_recipes` (`id`, `engine`, `label`, `setup`, `run_example`, `notes`, `origin`, `status`, `last_success_run_id`, `last_success_at`, `updated_by`, `created_at`, `updated_at`) VALUES (2, 'npm', 'Node npm/vitest (login shell)', 'bash -lc ''cd client && npm install''', 'bash -lc ''cd client && npx vitest run''', 'The runner executes under a non-login /bin/sh with no nvm PATH — always wrap npm-family commands in bash -lc. Do NOT use npm ci (it locks the esbuild binary).', 'seed', 'active', NULL, NULL, 'seed', CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `gate_data_migrations` (`name`, `applied_at`) VALUES ('158_legacy_merge_target', CONCAT(LEFT(DATE_FORMAT(UTC_TIMESTAMP(3), '%Y-%m-%dT%H:%i:%s.%f'), 23), 'Z'));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('001_flowgate_schema.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('002_auth_columns.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('003_workflow_states.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('004_rbac.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('005_login_lock.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('006_add_color_to_projects.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('007_db_consolidation.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('008_document_types_color.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('009_groups_soft_delete.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('010_add_branch_to_project_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('011_env_vars_and_commands.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('012_documents_workflow_steps.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('013_phase1_tokens_revisions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('014_project_source_path.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('015_phase3_qa.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('016_tokens_scratch_dir.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('017_projects_name_unique.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('018_workflow_sequences.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('019_questions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('020_workflow_item_results.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('021_documents_add_filename.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('022_document_types_description_locale.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('023_series_requirements_to_general.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('024_m026_review_workflow.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('025_document_type_names.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('026_doctype_jaen_labels.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('027_t487_workflow_review_status.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('028_project_modules.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('029_add_branch_to_documents.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('030_document_types_type_name_compat.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('031_rejection_history.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('031a_remove_unused_log_doctype.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('032_workflow_result_doc_id.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('033_drop_wsi_status.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('034_t824_backfill_null_doc_review_status.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('035_document_reviews.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('036_tokens_workflow_decide_scope.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('037_rejection_id_backfill.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('038_questions_attach_to_document.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('039_answers_allow_ai_author.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('040_retire_qav_document_types.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('041_remote_tool.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('042_project_messages.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('042a_tokens_review_scope.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('043_document_type_template_contents.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('043a_tokens_dry_run_count.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('044_document_type_templates_nullable_path.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('045_seed_global_design_templates.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('046_mention_copy_state.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('047_seed_conversation_doctype.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('048_group_events.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('049_notification_seen_state.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('050_tokens_continuation.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('051_tokens_continuation_locale.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('052_test_runs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('053_workflow_return_points.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('054_source_mode_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('055_project_test_commands.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('056_git_integration.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('057_engine_recipes.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('058_return_point_root_status.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('059_ai_provider_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('060_git_commit_message.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('061_git_untangle.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('062_git_finalize_actions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('062a_tokens_workflow_sequence_edit_scope.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('063_tokens_continuation_instruction_mode.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('063a_tokens_conflict_merge_id.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('064_tokens_resolve_conflict_scope.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('065_git_author.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('066_question_options.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('067_ai_invoke_paused_chains.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('067a_auth_sessions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('068_test_commands_verified_os.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('069_test_run_source_root.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('070_documents_events_perf_indexes.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('071_tr_scope_stage.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('072_ai_provider_doctype_map.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('073_remote_tool_op_log_patch_stat.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('074_conversation_turns.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('074a_test_run_cancel_status.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('074b_ai_invoke_chain_progress.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('074c_document_type_descriptions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('075_test_run_cases_fk_repair.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('075a_tokens_chat_scope.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('076_user_chat_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('076a_ai_invoke_paused_provider.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('076b_ai_invoke_runs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('077_group_ai_leases.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('078a_continuation_auto_approve.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('078b_seed_work_plan_doctype.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('079a_ai_invoke_step_timeout.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('079b_workflow_sequence_note_source.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('080a_ai_invoke_prompt_audit.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('081_document_origin_snapshot.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('081a_workflow_sequence_provider.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('082_document_origin_backfill.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('083_attachment_registry.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('084_ai_invoke_provider_pin.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('085_conversation_backward_page_audit.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('086_ai_invoke_paused_review.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('086a_ai_invoke_paused_provider_fk.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('086b_ai_invoke_restart_max_attempts.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('086c_ai_invoke_run_diagnostics.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('086d_tr_commit_ledger.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('087_tr_commit_reapply.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('088_tr_conflict_session.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('089_tokens_revoke_claim.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('089_user_ui_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('090_workflow_slot_result_doc_unique.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('091_ai_invoke_document_review_loops.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('092_ai_invoke_document_review_loop_live_run.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('093_openai_api_base_url_contract.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('094_ai_invoke_provider_selection.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('094_register_context_failures.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('095_ai_invoke_run_transport_diagnostics.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('096_ai_invoke_api_turn_trace.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('097_git_terminal_cleanup.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('098_project_ai_leases.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('099_test_runs_locale.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('100_group_initial_source_sync.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('101_ai_invoke_run_transport_fallback_diagnostics.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('102_ai_invoke_review_loop_card_dismissed.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('103_group_ai_lease_events.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('103_tr_commit_ledger_terminal_reopen.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('104_document_review_provider_provenance.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('105_ai_invoke_document_review_loop_hold_stop_reason.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('105_ai_invoke_run_write_plan.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('105_test_run_cases_assert_evidence.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('106_ai_invoke_document_review_loop_restart_orphaned.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('106_test_runs_failure_origin.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('107_ai_invoke_document_review_loop_review_stalled.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('107_tokens_failure_origin_review_scope.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('108_tokens_resolve_base_dirty_scope.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('108_user_chat_source_access.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('109_tokens_source_access.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('110_repair_tokens_after_base_dirty_rebuild.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('111_document_review_intent_provenance.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('112_review_dry_run_receipts.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('113_document_review_round_claims.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('113_question_answer_provider_provenance.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('113_seed_t2_tr2_doctypes.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('114_revision_failure_origin_provider_provenance.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('114_tr2_approval_attempts.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('115_ai_invoke_run_write_plan_bool_repair.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('115_final_approval_retry.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('115_rename_t2_tr2_labels.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('115_snapshot_requests.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('115_workflow_sequence_execution_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('116_ai_invoke_paused_work_executor_provider.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('116_snapshot_materialization.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('117_git_default_merge_target.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('117_scratch_ttl.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('117_snapshot_usages.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('118_snapshot_lineage.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('119_group_work_base_ref.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('120_snapshot_rejection_reason.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('121_agent_registry.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('121_snapshot_pending_owner_provenance.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('122_source_bundles.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('122_test_spec_results.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('123_git_merge_session_owner.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('123_source_bundle_cleanup_metrics.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('124_agent_jobs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('124_ai_evaluations_and_groups.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('125_ai_group_pause_roles.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('125_git_resolution_checkpoint.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('125_tr2_attempt_durable_ownership.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('126_tr2_test_command_origin.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('126_tr_history_recovery.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('127_tr_self_check_runs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('128_tr_self_check_default_on.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('129_ai_settings_semantics.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('129_group_work_base_sha.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('130_ai_settings_operator.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('130_git_concurrency_instance_gate.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('131_ai_owner_scope_project_policy.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('131_git_concurrency_operation_job.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('132_ai_evaluation_set_limits.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('132_git_concurrency_resource_lock.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('133_ai_provider_exec_location.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('133_git_project_lock_owner_instance.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('134_ai_user_default.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('134_group_git_state_approval_freeze.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('135_ai_project_split.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('135_operation_job_group_index.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('136_chat_command_execution.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('136_workspaces.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('137_chat_activity_anchor.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('138_workflow_sequence_card_id.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('139_source_bundle_pins.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('140_source_bundle_retirement.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('141_graph_layout_identity.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('141_tr_self_check_draft_owner.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('142_graph_definitions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('142_question_responder_state.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('143_graph_engine_assignment.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('144_graph_runs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('145_graph_node_documents.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('146_graph_node_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('147_graph_node_settings_after_review.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('148_graph_node_run_stage.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('149_graph_node_memos.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('150_graph_node_memos_body_mediumtext.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('151_graph_run_state_attempts.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('152_graph_attempt_runs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('153_graph_execution_limit.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('153a_graph_attempt_results.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('154_graph_run_token_map_kind.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('155_graph_node_title_states.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('156_documents_superseded_by_index.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('157_chat_command_output_truncation.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('158_gate_decision_persistence.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('158_tr_self_check_owner_marker.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('159_operation_job_gate_publish_kind.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('159_remote_tool_move.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('160_gate_decision_requests.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('161_operation_job_gate_cleanup_kind.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('162_tr_self_check_attempt_basis.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('163_ai_role_defaults_card_slots.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('163_tr_self_check_baseline.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('164_graph_stage_assignments.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('164_tr_self_check_host_capacity.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('165_ai_provider_tombstones.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('165_ai_role_invocations.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('166_ai_role_first_setup.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('167_attempt_report_baselines.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('168_ai_role_invocation_outputs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('169_ai_group_role_profiles.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('169_graph_card_completions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('170_group_flow_archive.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('170_personal_agents.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('171_ai_provider_target_agent.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('171_graph_document_decisions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('172_agent_job_ai_run_link.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('172_graph_card_completion_decisions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('173_graph_document_recovery.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('174_agent_remote_workdir.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('174_gate_accept_wake.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('175_conversation_ai_display_name.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('176_ai_run_identity.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('177_group_chat_source_access.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('178_tr_self_check_progress.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('179_tr_self_check_owner_scopes.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('180_graph_run_command_requests.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('181_attachment_upload_requests.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('181_git_merge_session_claim.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('182_git_merge_request_binding.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('183_agent_claim_diagnostics.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('183_agent_workspace_cleanup.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('184_agent_soft_delete.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('185_chat_ai_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('185_chat_execute_mode.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('186_chat_context_checkpoint_mode.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('187_project_module_identifiers.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('188_drop_project_module_identifiers.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('189_user_question_policy.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('190_chat_card_roles.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('190_project_modules_archive.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('191_ai_group_role_profile_review_count.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('191_chat_card_settings_audit.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('192_ai_invoke_document_review_loop_review_count_range.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('193_ai_invoke_client_provider_origin.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('193_message_images.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('194_fk_reference_indexes.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('195_chat_context_recent.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('195_graph_recovery.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('196_chat_timeout.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('197_conversation_turn_mutations.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('198_agent_concurrency.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('199_agent_job_unlimited_timeout.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('200_ai_evaluation_task_package.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('200_server_logs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('201_chat_card_settings_audit_verify_fields.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('201_tr_self_check_queue.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('202_tr_self_check_quota.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('203_question_loop_waits.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('204_question_search_audits.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('205_review_count_exclusions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('206_user_designer_layout.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('207_user_designer_theme.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('207_user_voice_settings.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('208_message_audio.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('209_chat_ai_leases.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('210_project_message_quick_fields.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('211_graph_card_numbers.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('211_operation_job_git_execution_kind.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('212_graph_merge_auto_resolve.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('213_user_ai_preferences.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('214_rbac_fixed_roles_grants_versions.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('214_test_case_remarks.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('215_rbac_management.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('215_test_evidence.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('215a_graph_join_hold.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('216_card_settings_seconds.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('216_chat_execution_limits.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('216_graph_command_cards.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('216_graph_node_documents_brief_slot.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('216_os_users.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('217_agent_job_auth_header.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('217_chat_card_followup.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('217_workspace_teams.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('218_ai_group_owners.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('218_system_env_paths.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('219_commit_reflections.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('220_command_slots.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('220_user_policy_sections.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('221_command_runs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('221_graph_lines.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('221_user_card_run_defaults.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('222_command_runs_recovery.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('222_graph_join_card.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('223_command_queue_admission.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('223_graph_join_card_restore.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('224_chat_settings_scope.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('225_tokens_client_device.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('226_ai_evaluation_checks.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('226a_user_designer_font_scale.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('227_ai_evaluation_target_limit.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('227a_user_designer_view.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('228_user_card_layout.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('228a_user_designer_view_tabs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('228b_ai_evaluation_target_rounds.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('229_chat_card_layout_memory.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('230_remote_tool_op_log_history_ops.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('231_command_runs_duration.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('231a_group_ai_leases_edit_once_restore.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('232_command_runs_output_raw.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('233_test_runs_triggered_via_chat.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('233a_tr_self_check_copy_key.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('234_evidence_delete_requests.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('235_evidence_delete_bulk_runs.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('236_graph_node_settings_source.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('237_card_run_count_defaults.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('238_card_run_review_default.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('239_user_quick_messages.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('240_agent_seen_api_base.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('241_chat_card_settings_audit_review_fields.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('242_card_review_exhausted_defaults.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('243_test_scenarios.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('244_test_scenario_requests.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('245_test_scenario_approval_no_review.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `migrations` (`filename`, `applied_at`) VALUES ('246_card_run_review_test_default.sql', CURRENT_TIMESTAMP(6));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_document_approve', '문서 승인', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_document_create', '문서 생성', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_document_delete', '문서 삭제', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_document_read', '문서 조회', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_document_reject', '문서 반려', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_document_type_manage', '문서 타입 관리', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_document_update', '문서 수정', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_group_close', '그룹 종료', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_group_create', '그룹 생성', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_group_read', '그룹 조회', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_group_update', '그룹 수정', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_numbering_manage', '채번 관리', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_project_create', '프로젝트 생성', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_project_delete', '프로젝트 삭제', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_project_read', '프로젝트 조회', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_project_settings_read', 'perm_project_settings_read', '프로젝트 설정 조회', CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_project_settings_write', 'perm_project_settings_write', '프로젝트 설정 변경', CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_project_update', '프로젝트 수정', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_role_assign', '역할 부여', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_role_revoke', '역할 회수', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_settings_read', '설정 조회', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_settings_update', '설정 수정', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_storage_manage', '스토리지 관리', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_system_settings_read', 'perm_system_settings_read', '시스템 설정 조회', CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_system_settings_write', 'perm_system_settings_write', '시스템 설정 변경', CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_test_run', '테스트 실행', 'TS 문서의 원격 테스트 실행 권한', CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_tv_approve', 'TV/TVR 승인', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_tv_run', 'TV/TVR 실행', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_user_create', '사용자 생성', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_user_delete', '사용자 삭제', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_user_read', '사용자 조회', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('perm_user_update', '사용자 수정', NULL, CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.document.approve', 'project.document.approve', '승인·최종 승인·되돌리기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.document.create', 'project.document.create', '새 문서·대화 만들기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.document.delete', 'project.document.delete', '남의 문서·초안 아닌 문서 지우기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.document.read', 'project.document.read', '문서·대화·첨부 읽기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.document.reject', 'project.document.reject', '반려', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.document.update', 'project.document.update', '문서 고치기·대화 쓰기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.document_type.manage', 'project.document_type.manage', '문서 종류 추가·수정·삭제', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.git.merge', 'project.git.merge', '기준 브랜치로 합치기·충돌 정리', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.git.read', 'project.git.read', '브랜치·변경·diff 보기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.git.write', 'project.git.write', '작업 브랜치 커밋·작업 기준 바꾸기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.group.manage', 'project.group.manage', '플로우 만들기·고치기·보관·상태 전이', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.group.read', 'project.group.read', '플로우·타임라인 보기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.member.manage', 'project.member.manage', '사람·팀에게 프로젝트 역할 주기·빼기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.member.read', 'project.member.read', '프로젝트 멤버 목록 보기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.numbering.manage', 'project.numbering.manage', '번호 체계 이관·검증', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.run', 'project.run', 'AI 실행·Self-check·테스트 실행', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.settings.edit', 'project.settings.edit', '프로젝트 설정 고치기·보관/복원', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.settings.read', 'project.settings.read', '프로젝트 설정 보기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.storage.write', 'project.storage.write', '소스 폴더·파일 만들기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('project.view', 'project.view', '프로젝트·모듈·플로우 트리 보기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('system.settings.manage', 'system.settings.manage', '시스템 설정 고치기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('system.settings.read', 'system.settings.read', '시스템 설정 보기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('system.user.assign_admin', 'system.user.assign_admin', '시스템 관리자 지정·해제', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('system.user.create', 'system.user.create', '사용자 만들기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('system.user.disable', 'system.user.disable', '사용자 끄기·켜기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('system.user.read', 'system.user.read', '사용자 보기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('system.user.update', 'system.user.update', '사용자 고치기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('system.workspace.create', 'system.workspace.create', '워크스페이스 만들기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('workspace.admin', 'workspace.admin', '워크스페이스 이름·끄기·켜기·지우기·AI 정책', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('workspace.member.manage', 'workspace.member.manage', '워크스페이스 멤버·기본 접근값·예외 관리', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('workspace.project.create', 'workspace.project.create', '워크스페이스에 프로젝트 만들기(정책 따름)', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('workspace.team.manage', 'workspace.team.manage', '팀 만들기·지우기, 팀 멤버 넣기·빼기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions` (`permission_id`, `permission_name`, `description`, `created_at`) VALUES ('workspace.view', 'workspace.view', '워크스페이스와 그 멤버·프로젝트 목록 보기', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_document_approve');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_document_create');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_document_delete');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_document_read');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_document_reject');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_document_type_manage');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_document_update');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_group_close');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_group_create');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_group_read');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_group_update');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_numbering_manage');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_project_create');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_project_delete');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_project_read');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_project_settings_read');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_project_settings_write');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_project_update');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_role_assign');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_role_revoke');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_settings_read');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_settings_update');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_storage_manage');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_system_settings_read');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_system_settings_write');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_test_run');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_tv_approve');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_tv_run');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_user_create');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_user_delete');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_user_read');
--;;
INSERT INTO `permissions_legacy_0090` (`permission_id`) VALUES ('perm_user_update');
--;;
INSERT INTO `rbac_migrations` (`migration_id`, `status`, `attempt`, `started_at`, `finished_at`, `before_digest`, `after_digest`, `summary`, `diff`, `error`, `updated_at`) VALUES ('rbac_0090', 'completed', 0, DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'), DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'), NULL, NULL, '{"fresh_install": true}', NULL, NULL, DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `rbac_state` (`state_key`, `global_version`, `updated_at`) VALUES ('global', 0, DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `roles` (`role_id`, `role_name`, `description`, `is_system`, `created_at`, `updated_at`) VALUES ('role_admin', '관리자', '시스템 전체 관리', 1, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `roles` (`role_id`, `role_name`, `description`, `is_system`, `created_at`, `updated_at`) VALUES ('role_developer', '개발자', NULL, 1, DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'), DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `roles` (`role_id`, `role_name`, `description`, `is_system`, `created_at`, `updated_at`) VALUES ('role_manager', '매니저', '프로젝트 관리', 1, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `roles` (`role_id`, `role_name`, `description`, `is_system`, `created_at`, `updated_at`) VALUES ('role_reviewer', '리뷰어', NULL, 1, DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'), DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `roles` (`role_id`, `role_name`, `description`, `is_system`, `created_at`, `updated_at`) VALUES ('role_viewer', '뷰어', '읽기 전용', 1, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `roles` (`role_id`, `role_name`, `description`, `is_system`, `created_at`, `updated_at`) VALUES ('role_worker', '작업자', '일반 작업', 1, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'));
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_approve');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_create');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_delete');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_reject');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_type_manage');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_update');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_group_close');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_group_create');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_group_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_group_update');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_numbering_manage');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_create');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_delete');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_settings_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_settings_write');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_update');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_role_assign');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_role_revoke');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_settings_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_settings_update');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_storage_manage');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_system_settings_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_system_settings_write');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_test_run');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_tv_approve');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_tv_run');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_user_create');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_user_delete');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_user_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_user_update');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_approve');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_create');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_delete');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_reject');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_type_manage');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_update');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_group_close');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_group_create');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_group_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_group_update');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_numbering_manage');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_project_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_project_settings_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_project_settings_write');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_role_assign');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_role_revoke');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_settings_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_test_run');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_tv_approve');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_tv_run');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_user_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_document_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_group_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_project_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_project_settings_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_settings_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_document_create');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_document_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_document_update');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_group_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_project_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_settings_read');
--;;
INSERT INTO `role_permissions_legacy_0090` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_tv_run');
--;;
INSERT INTO `system_settings_lock` (`lock_id`, `updated_at`) VALUES ('commands', NULL);
--;;
INSERT INTO `system_settings_lock` (`lock_id`, `updated_at`) VALUES ('env_variables', NULL);
--;;
INSERT INTO `system_settings_lock` (`lock_id`, `updated_at`) VALUES ('system_paths', NULL);
--;;
INSERT INTO `tr_self_check_capacity_lock` (`lock_id`, `updated_at`) VALUES ('host_capacity', NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('jwt_expire_min', '30', 'integer', 'JWT 액세스 토큰 만료(분) 별칭', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('jwt_expiry_minutes', '30', 'integer', 'JWT 액세스 토큰 만료(분)', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('log_level', 'INFO', 'string', '로그 출력 레벨', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('log_retention_days', '90', 'integer', '로그 보존 기간(일)', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('refresh_expire_days', '14', 'integer', '리프레시 토큰 만료(일) 별칭', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('refresh_token_expiry_days', '7', 'integer', '리프레시 토큰 만료(일)', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('scratch_ttl_unit', 'day', 'string', 'Scratch retention unit', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('scratch_ttl_value', '7', 'integer', 'Scratch retention amount', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('source_mode', 'remote', 'string', 'Default project source access mode', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('storage_root', '', 'string', '스토리지 기본 루트 경로', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `system_settings` (`setting_key`, `setting_value`, `value_type`, `description`, `updated_at`, `updated_by`) VALUES ('support_email', '', 'string', '지원 문의 이메일 주소', CONCAT(UTC_TIMESTAMP(6), '+00'), NULL);
--;;
INSERT INTO `workspaces` (`workspace_id`, `name`, `name_key`, `status`, `is_default`, `ai_policy_mode`, `project_create_policy`, `default_access_owner`, `default_access_admin`, `default_access_member`, `created_by`, `created_at`, `updated_at`) VALUES ('ws_default', 'FlowGate Workspace', 'flowgate workspace', 'active', 1, 'off', 'all', 'admin', 'dev', 'none', NULL, DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'), DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%d %H:%i:%s'));
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('admin', 'workspace.member.manage');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('admin', 'workspace.project.create');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('admin', 'workspace.team.manage');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('admin', 'workspace.view');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('member', 'workspace.project.create');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('member', 'workspace.view');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('owner', 'workspace.admin');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('owner', 'workspace.member.manage');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('owner', 'workspace.project.create');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('owner', 'workspace.team.manage');
--;;
INSERT INTO `workspace_role_permissions` (`workspace_role`, `permission_id`) VALUES ('owner', 'workspace.view');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_approve');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_delete');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_reject');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_type_manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_document_update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_group_close');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_group_create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_group_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_group_update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_numbering_manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_delete');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_settings_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_settings_write');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_project_update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_role_assign');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_role_revoke');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_settings_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_settings_update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_storage_manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_system_settings_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_system_settings_write');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_test_run');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_tv_approve');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_tv_run');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_user_create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_user_delete');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_user_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'perm_user_update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.document.approve');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.document.create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.document.delete');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.document.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.document.reject');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.document.update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.document_type.manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.git.merge');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.git.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.git.write');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.group.manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.group.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.member.manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.member.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.numbering.manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.run');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.settings.edit');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.settings.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.storage.write');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_admin', 'project.view');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.document.create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.document.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.document.update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.git.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.git.write');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.group.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.member.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.run');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.settings.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.storage.write');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_developer', 'project.view');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_approve');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_delete');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_reject');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_type_manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_document_update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_group_close');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_group_create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_group_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_group_update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_numbering_manage');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_project_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_project_settings_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_project_settings_write');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_role_assign');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_role_revoke');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_settings_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_test_run');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_tv_approve');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_tv_run');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_manager', 'perm_user_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.document.approve');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.document.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.document.reject');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.git.merge');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.git.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.group.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.member.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.settings.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_reviewer', 'project.view');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_document_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_group_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_project_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_project_settings_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'perm_settings_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'project.document.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'project.git.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'project.group.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'project.member.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'project.settings.read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_viewer', 'project.view');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_document_create');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_document_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_document_update');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_group_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_project_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_settings_read');
--;;
INSERT INTO `role_permissions` (`role_id`, `permission_id`) VALUES ('role_worker', 'perm_tv_run');
--;;
INSERT INTO `projects` (`project_id`, `project_name`, `description`, `is_active`, `created_at`, `updated_at`, `color`, `source_path`, `workspace_id`) VALUES ('__SYSTEM__', '[시스템]', NULL, 1, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), NULL, NULL, NULL);
--;;
INSERT INTO `document_type_templates` (`id`, `project_id`, `type_code`, `template_path`, `is_active`, `uploaded_by`, `uploaded_at`) VALUES (1, NULL, 'D', NULL, 1, NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_templates` (`id`, `project_id`, `type_code`, `template_path`, `is_active`, `uploaded_by`, `uploaded_at`) VALUES (2, NULL, 'P', NULL, 1, NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_templates` (`id`, `project_id`, `type_code`, `template_path`, `is_active`, `uploaded_by`, `uploaded_at`) VALUES (3, NULL, 'L', NULL, 1, NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_templates` (`id`, `project_id`, `type_code`, `template_path`, `is_active`, `uploaded_by`, `uploaded_at`) VALUES (4, NULL, 'DB', NULL, 1, NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (1, NULL, 'R', 'general', 1, 1, 10, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#2563eb', '무엇을·왜 만들지를 정의하는 문서. 기능·비기능 요구사항을 정리한다.', 'R');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (2, NULL, 'M', 'general', 1, 1, 20, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#64748b', '결정사항·아이디어·중간 기록용 자유 형식 문서.', 'M');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (3, NULL, 'Q', 'general', 1, 0, 30, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#d97706', '불명확한 사항에 대한 질문 문서. A로 응답받는다.', 'Q');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (4, NULL, 'A', 'general', 1, 0, 40, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#16a34a', 'Q에 대한 답변 문서. Q와 1:1 매핑된다.', 'A');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (6, NULL, 'B', 'general', 1, 1, 60, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#dc2626', '버그 보고 문서. 재현 절차·기대 동작·실제 동작을 포함한다.', 'B');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (7, NULL, 'DS', 'instruction', 1, 1, 10, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#7c3aed', 'D(기본설계) 작성을 지시하는 문서.', 'DS');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (8, NULL, 'N', 'instruction', 1, 1, 20, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#0284c7', '조사를 지시하는 문서. NR(조사레포트)로 결과를 받는다.', 'N');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (9, NULL, 'T', 'instruction', 1, 1, 30, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#0891b2', '구현 작업을 지시하는 문서. TR(작업레포트)로 결과를 받는다.', 'T');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (10, NULL, 'TS', 'instruction', 1, 1, 40, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#db2777', '테스트 시나리오 작성을 지시하는 문서. TSR로 결과를 받는다.', 'TS');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (11, NULL, 'D', 'design', 1, 1, 10, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#ea580c', '컴포넌트 역할·판단 흐름·모듈 관계·입출력 항목·화면 구성을 정의. PM 가독성용. SQL·의사코드 X (→ L·P·DB로 위임).', 'D');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (12, NULL, 'P', 'design', 1, 1, 20, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#0d9488', 'API 엔드포인트·요청/응답 JSON 포맷·메시지 스키마·헤더 규약을 정의.', 'P');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (13, NULL, 'L', 'design', 1, 1, 30, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), NULL, '알고리즘·의사코드·수식·임계값·상태 전이표·결정 트리·경계 조건을 정의. 워커용.', 'L');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (14, NULL, 'DB', 'design', 1, 1, 40, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#ca8a04', 'CREATE TABLE·컬럼·인덱스·FK·마이그레이션 절차를 정의.', 'DB');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (15, NULL, 'NR', 'work', 1, 1, 10, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#6366f1', 'N(조사지시)의 결과 보고서.', 'NR');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (16, NULL, 'TR', 'work', 1, 1, 20, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#0284c7', 'T(작업지시)의 결과 보고서.', 'TR');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (17, NULL, 'TSR', 'work', 1, 1, 30, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#9333ea', 'TS(테스트시나리오지시)의 결과 보고서.', 'TSR');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (18, NULL, 'V', 'work', 1, 0, 40, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#f59e0b', '특정 산출물에 대한 검수·리뷰를 의뢰하는 문서. VR로 결과를 받는다.', 'V');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (19, NULL, 'C', 'work', 1, 1, 50, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#059669', '커밋 작업 지시 또는 기록.', 'C');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (20, NULL, 'AC', 'action', 1, 1, 10, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#16a34a', '산출물 승인 액션 기록.', 'AC');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (21, NULL, 'RJ', 'action', 1, 1, 20, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#dc2626', '산출물 반려 액션 기록.', 'RJ');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (22, NULL, 'CH', 'general', 1, 1, 25, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), NULL, NULL, '대화');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (23, NULL, 'WP', 'general', 1, 1, 30, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), NULL, NULL, '작업계획');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (24, NULL, 'T2', 'instruction', 1, 1, 35, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#0891b2', NULL, '반영지시');
--;;
INSERT INTO `document_types` (`id`, `project_id`, `type_code`, `series`, `is_system`, `is_active`, `sort_order`, `created_at`, `updated_at`, `color`, `description`, `type_name`) VALUES (25, NULL, 'TR2', 'work', 1, 1, 25, CONCAT(UTC_TIMESTAMP(6), '+00'), CONCAT(UTC_TIMESTAMP(6), '+00'), '#0284c7', NULL, '반영안');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (1, 'en', '# {module} Basic Design (D)

> This is the global standard Basic Design template. Fill each section to fit your project context.
> A D document is written **at a level a PM can read and understand**.
> Do not put algorithms, formulas, SQL, or math here. → delegate to the Logic design (L).
> Delegate data-structure / schema detail to the DB design.
> Delegate concrete data values / formats to the Protocol design (P).

---

## What may / may not go into a D

| May include | Must not include |
|---|---|
| Component names with a one-line role | SQL queries |
| Flow at the "A decides B" level | Formulas, algorithms, pseudocode |
| Arrow + box flow diagrams (text) | Concrete thresholds / numbers |
| Input/output item lists (name + description) | Data-format detail (JSON structure, etc.) |
| Decision criteria in natural language | Step-by-step processing code |
| Inter-module dependencies | CHECK constraints, index design |
| Screen layout description (UI modules) | Library / tech-stack detail decisions |
| DEFERRED items | |

---

## Document structure

```
# {module} Basic Design (D)

> Stage: Basic Design (D)
> References: {requirement no.}, {DB no.}

---

## Purpose

## 1. Module role summary
## 2. Component composition
## 3. Decision flow
## 4. Inter-module relations
## 5. I/O summary
(## 6. Screen layout — UI modules only)
## [DEFERRED]
```

---

## Per-section writing guide

### Purpose
- Explain in 2-4 sentences why this module exists.
- What problem it solves and what result it produces.

---

### 1. Module role summary
- One paragraph. A PM should grasp the module''s reason for existing.
- Minimize jargon; when unavoidable, gloss it in parentheses.

**Example (good):**
> The authentication module handles the step of verifying a user''s identity from a login request.
> If the credentials are valid it issues a session; otherwise it rejects the request.
> If failures repeat in a short window it temporarily blocks — a simple guiding rule.

**Example (bad — L level):**
> Call bcrypt.compare(pw, hash) to decide a match and read the threshold from the fail_count table.

---

### 2. Component composition
- List component names with a one-line role each.
- Table form recommended.

| Component | Role |
|---|---|
| {name} | {one-line role} |

- Add a simple text flow diagram if components depend on each other.
- Do not write code class structures or function lists.

---

### 3. Decision flow
- Describe, in natural language, the order in which the module makes decisions.
- For complex flows a text diagram (→, ↓, ├─) is allowed.
- State branch conditions as "in case X, do Y" — no numbers / formulas.
- SQL / pseudocode / algorithm → mark `→ see L-{no.}` next to the item and omit it.

**Example (good):**
> If the credentials are valid, issue a session.
> If invalid, reject the request.
> If failures pile up consecutively, block temporarily. (block criteria → L-{no.})

**Example (bad — L level):**
> fail_count < 5 → pass
> 5 ≤ fail_count → block 300s

---

### 4. Inter-module relations
- Data this module reads: from which module/DB, what.
- Data this module writes: to which module/DB, what.
- Table form recommended.

| Direction | Target | Content |
|---|---|---|
| read | DB-{no.} {name} | {what} |
| write | DB-{no.} {name} | {what} |

---

### 5. I/O summary
- List of the module''s input items (name + one-line description).
- List of the module''s output items (name + one-line description).
- Do not write the actual data format (JSON, types) here. → P document.

---

### 6. Screen layout (UI modules only)
Write only for modules that have a screen (UI).

- Screen list: which screens exist.
- Per-screen elements: what is shown, what is entered.
- Text wireframe (ASCII) or an item list.
- Do not write implementation tech (libraries, layout CSS, etc.).

---

### DEFERRED
- Items deferred rather than decided here.
- State the decision point and delegate target for each.

| Item | Decision point / delegate |
|---|---|
| {item} | L-{no.} / P-{no.} / decide after launch, etc. |

---

## Checklist (confirm before completion)

- [ ] No SQL queries included
- [ ] No formulas / algorithms / pseudocode included
- [ ] No concrete numbers (thresholds, weights) included
- [ ] No JSON or data-format detail included
- [ ] Each section is readable and understandable by a PM
- [ ] Items delegated to L/P carry a `→ L-{no.}` marker
- [ ] All DEFERRED items are recorded
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (1, 'ja', '# {モジュール名} 基本設計 (D)

> これはグローバル標準の基本設計テンプレートです。各節をプロジェクトの文脈に合わせて記入してください。
> D 文書は **PM が読んで理解できる水準** で記述します。
> アルゴリズム・数式・SQL・計算式はこの文書に書きません。→ ロジック設計書(L)へ委譲。
> データ構造・スキーマ詳細は DB 設計書へ委譲。
> 実際のデータ値・フォーマットはプロトコル設計書(P)へ委譲。

---

## 判断基準 — D に書けるもの / 書けないもの

| 書ける | 書いてはいけない |
|---|---|
| コンポーネント名と一行の役割 | SQL クエリ |
| 「A が B を判断する」程度の流れ | 数式・アルゴリズム・擬似コード |
| 矢印+ボックスのフロー図(テキスト) | 具体的な閾値・数値 |
| 入力/出力項目の一覧(名前と説明) | データフォーマット詳細(JSON 構造など) |
| 判断基準の説明(自然言語) | 段階的な処理順序コード |
| モジュール間の依存関係 | CHECK 制約・インデックス設計 |
| 画面構成の説明(UI モジュール) | ライブラリ・技術スタックの詳細決定 |
| DEFERRED 項目 | |

---

## 文書構造

```
# {モジュール名} 基本設計 (D)

> 段階: 基本設計(D)
> 参照: {要件番号}, {DB 番号}

---

## 目的

## 1. モジュール役割の要約
## 2. コンポーネント構成
## 3. 判断フロー
## 4. モジュール間の関係
## 5. 入出力の要約
(## 6. 画面構成 — UI モジュールのみ)
## [DEFERRED]
```

---

## 節ごとの記述基準

### 目的
- このモジュールがなぜ存在するのかを 2〜4 文で説明。
- どの問題を解決し、どの結果を出すのか。

---

### 1. モジュール役割の要約
- 一段落。PM が読んでモジュールの存在理由を理解できること。
- 技術用語は最小限。やむを得ない場合は括弧で説明。

**例(良い):**
> 認証モジュールはログイン要求を受け取り、ユーザーの身元を確認する段階を担う。
> 資格情報が有効ならセッションを発行し、無効なら要求を拒否する。
> 短時間に失敗が繰り返されると一時的にブロックする単純な原則で動作する。

**例(悪い — L レベル):**
> bcrypt.compare(pw, hash) の結果で一致を判断し、fail_count テーブルから閾値を取得する。

---

### 2. コンポーネント構成
- コンポーネント名の一覧と各役割を一行で記述。
- テーブル形式を推奨。

| コンポーネント | 役割 |
|---|---|
| {名前} | {一行の役割} |

- コンポーネント間に依存関係があれば簡単なフロー図(テキスト)を追加。
- コードのクラス構造や関数一覧は書かない。

---

### 3. 判断フロー
- モジュールがどの順序で判断を下すかを自然言語で記述。
- フローが複雑なときはテキストフロー図(→, ↓, ├─)を使用可。
- 分岐条件は「どの場合にどうする」を自然言語で。数値・数式なし。
- SQL・擬似コード・アルゴリズム → 該当項目の横に `→ L-{番号} 参照` と表記し省略。

**例(良い):**
> 資格情報が有効ならセッションを発行する。
> 無効なら要求を拒否する。
> 失敗が連続して積み重なると一時的にブロックする。(ブロック基準 → L-{番号})

**例(悪い — L レベル):**
> fail_count < 5 → 通過
> 5 ≤ fail_count → 300 秒ブロック

---

### 4. モジュール間の関係
- このモジュールが読むデータ:どのモジュール/DB から何を読むか。
- このモジュールが書くデータ:どのモジュール/DB に何を残すか。
- テーブル形式を推奨。

| 方向 | 対象 | 内容 |
|---|---|---|
| 読み | DB-{番号} {名前} | {何を} |
| 書き | DB-{番号} {名前} | {何を} |

---

### 5. 入出力の要約
- モジュールの入力項目一覧(名前 + 一行説明)。
- モジュールの出力項目一覧(名前 + 一行説明)。
- 実際のデータフォーマット(JSON・型など)はここに書かない。→ P 文書へ。

---

### 6. 画面構成 (UI モジュール専用)
画面(UI)があるモジュールのみ記述。

- 画面一覧:どんな画面があるか。
- 画面ごとの構成要素:何が表示され、何を入力するか。
- テキストワイヤーフレーム(ASCII)または項目列挙形式。
- 技術実装方式(ライブラリ、レイアウト CSS など)は書かない。

---

### DEFERRED
- この文書で決定せず先送りした項目。
- 各項目に決定時点と委譲先を明記。

| 項目 | 決定時点 / 委譲先 |
|---|---|
| {項目} | L-{番号} / P-{番号} / 運用後に判断 など |

---

## チェックリスト (記述完了前に確認)

- [ ] SQL クエリが含まれていないか
- [ ] 数式・アルゴリズム・擬似コードが含まれていないか
- [ ] 具体的な数値(閾値・重みなど)が含まれていないか
- [ ] JSON などデータフォーマット詳細が含まれていないか
- [ ] 各節を PM が読んで理解できるか
- [ ] L/P へ委譲した項目に `→ L-{番号}` 表記があるか
- [ ] DEFERRED 項目が漏れなく記載されているか
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (1, 'ko', '# {모듈명} 기본설계 (D)

> 이 문서는 전역 표준 기본설계 템플릿입니다. 각 절을 프로젝트 맥락에 맞게 채워 작성하세요.
> D 문서는 **PM이 읽고 이해할 수 있는 수준**으로 작성합니다.
> 알고리즘·공식·SQL·수식은 이 문서에 쓰지 않습니다. → 로직 설계서(L)로 위임.
> 데이터 구조·스키마 상세는 DB 설계서로 위임.
> 실제 데이터 값·포맷은 프로토콜 설계서(P)로 위임.

---

## 판단 기준 — D에 쓸 수 있는 것 / 없는 것

| 쓸 수 있음 | 쓰면 안 됨 |
|---|---|
| 컴포넌트 이름과 한 줄 역할 | SQL 쿼리 |
| "A가 B를 판단한다" 수준의 흐름 | 수식, 알고리즘, 의사코드(pseudocode) |
| 화살표+박스 흐름도 (텍스트) | 구체적 임계값, 수치 |
| 입력/출력 항목 목록 (이름과 설명) | 데이터 포맷 상세 (JSON 구조 등) |
| 판단 기준 설명 (자연어) | 단계별 처리 순서 코드 |
| 모듈 간 의존 관계 | CHECK 제약, 인덱스 설계 |
| 화면 구성 설명 (UI 모듈) | 라이브러리·기술 스택 세부 결정 |
| DEFERRED 항목 | |

---

## 문서 구조

```
# {모듈명} 기본설계 (D)

> 단계: 기본설계(D)
> 참조: {요건 번호}, {DB 번호}

---

## 목적

## 1. 모듈 역할 요약
## 2. 컴포넌트 구성
## 3. 판단 흐름
## 4. 모듈 간 관계
## 5. 입출력 요약
(## 6. 화면 구성 — UI 모듈만)
## [DEFERRED]
```

---

## 섹션별 작성 기준

### 목적
- 이 모듈이 왜 존재하는지 2~4문장으로 설명.
- 어떤 문제를 해결하는지, 어떤 결과를 내는지.

---

### 1. 모듈 역할 요약
- 한 문단. PM이 읽고 모듈의 존재 이유를 이해할 수 있어야 한다.
- 기술 용어 최소화. 불가피한 경우 괄호로 설명.

**예시 (좋음):**
> 인증 모듈은 로그인 요청을 받아 사용자의 신원을 확인하는 단계를 담당한다.
> 자격 증명이 유효하면 세션을 발급하고, 유효하지 않으면 요청을 거부한다.
> 짧은 시간에 실패가 반복되면 잠시 차단하는 간단한 원칙으로 작동한다.

**예시 (나쁨 — L 레벨):**
> bcrypt.compare(pw, hash) 결과로 일치를 판단하고 fail_count 테이블에서 임계값을 조회한다.

---

### 2. 컴포넌트 구성
- 컴포넌트 이름 목록과 각 역할을 한 줄로 기술.
- 테이블 형식 권장.

| 컴포넌트 | 역할 |
|---|---|
| {이름} | {한 줄 역할} |

- 컴포넌트 간 의존 관계가 있으면 간단한 흐름도(텍스트)로 추가.
- 코드 클래스 구조나 함수 목록은 쓰지 않는다.

---

### 3. 판단 흐름
- 모듈이 어떤 순서로 판단을 내리는지 자연어로 기술.
- 흐름이 복잡하면 텍스트 흐름도(→, ↓, ├─) 사용 가능.
- 분기 조건은 "어떤 경우에 어떻게 한다"를 자연어로. 수치/수식 없이.
- SQL·의사코드·알고리즘 → 해당 항목 옆에 `→ L-{번호} 참조` 표기하고 생략.

**예시 (좋음):**
> 자격 증명이 유효하면 세션을 발급한다.
> 유효하지 않으면 요청을 거부한다.
> 실패가 연속으로 쌓이면 일시적으로 차단한다. (차단 기준 → L-{번호})

**예시 (나쁨 — L 레벨):**
> fail_count < 5 → 통과
> 5 ≤ fail_count → 300초 차단

---

### 4. 모듈 간 관계
- 이 모듈이 읽는 데이터: 어느 모듈/DB에서 무엇을 읽는가.
- 이 모듈이 쓰는 데이터: 어느 모듈/DB에 무엇을 남기는가.
- 테이블 형식 권장.

| 방향 | 대상 | 내용 |
|---|---|---|
| 읽기 | DB-{번호} {이름} | {무엇을} |
| 쓰기 | DB-{번호} {이름} | {무엇을} |

---

### 5. 입출력 요약
- 모듈의 입력 항목 목록 (이름 + 한 줄 설명).
- 모듈의 출력 항목 목록 (이름 + 한 줄 설명).
- 실제 데이터 포맷(JSON, 타입 등)은 여기 쓰지 않는다. → P 문서로.

---

### 6. 화면 구성 (UI 모듈 전용)
화면(UI)이 있는 모듈만 작성.

- 화면 목록: 어떤 화면들이 있는가.
- 화면별 구성 요소: 무엇이 표시되고, 무엇을 입력하는가.
- 텍스트 와이어프레임(ASCII) 또는 항목 나열 형식.
- 기술 구현 방식(라이브러리, 레이아웃 CSS 등)은 쓰지 않는다.

---

### DEFERRED
- 이 문서에서 결정하지 않고 미룬 항목.
- 각 항목마다 결정 시점과 위임처 명시.

| 항목 | 결정 시점 / 위임처 |
|---|---|
| {항목} | L-{번호} / P-{번호} / 운영 후 판단 등 |

---

## 체크리스트 (작성 완료 전 확인)

- [ ] SQL 쿼리가 포함되어 있지 않은가
- [ ] 수식·알고리즘·의사코드가 포함되어 있지 않은가
- [ ] 구체적 수치(임계값, 가중치 등)가 포함되어 있지 않은가
- [ ] JSON 등 데이터 포맷 상세가 포함되어 있지 않은가
- [ ] 각 섹션을 PM이 읽고 이해할 수 있는가
- [ ] L/P 위임 항목에 `→ L-{번호}` 표기가 있는가
- [ ] DEFERRED 항목이 빠짐없이 기재되어 있는가
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (2, 'en', '# {scenario group} Protocol Design (P)

> This is the global standard Protocol Design template. Fill in the actual request/response data per scenario.

## Notation

```
S: data the server sends to the client
C: data the client sends to the server
(action): an action that only processes, carrying no data
```

---

## [scenario name]

```
C: { actual request data }
S: (processing action description)
S: { actual response data — include every field value }
C: (screen action description) actual displayed content
```

---

## Writing principles

- S/C notation is mandatory
- Include actual data values (concrete, even if illustrative)
- No `...` elision — list every field
- Mark processing actions with `(parentheses)`
- Separate by scenario (normal / failure / edge case)
- For client-related fields, confirm against the real client code first
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (2, 'ja', '# {シナリオ群名} プロトコル設計 (P)

> これはグローバル標準のプロトコル設計テンプレートです。実際の要求/応答データをシナリオごとに記入してください。

## 表記規則

```
S: サーバーがクライアントへ送るデータ
C: クライアントがサーバーへ送るデータ
(アクション): データなしで処理だけ行う動作
```

---

## [シナリオ名]

```
C: { 実際の要求データ }
S: (処理アクションの説明)
S: { 実際の応答データ — 全フィールドの値を含む }
C: (画面アクションの説明) 実際の表示内容
```

---

## 記述原則

- S/C 表記は必須
- 実際のデータ値を含める(例示値でも具体的に)
- `...` の省略禁止 — 全フィールドを明示
- 処理アクションは `(括弧)` で表記
- シナリオごとに分離(正常 / 失敗 / エッジケース)
- クライアント関連フィールドは実際のクライアントコードを確認してから記述
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (2, 'ko', '# {시나리오 묶음명} 프로토콜설계 (P)

> 이 문서는 전역 표준 프로토콜설계 템플릿입니다. 실제 요청/응답 데이터를 시나리오별로 채워 작성하세요.

## 표기 규칙

```
S: 서버가 클라이언트에게 보내는 데이터
C: 클라이언트가 서버에게 보내는 데이터
(액션): 데이터 없이 처리만 하는 동작
```

---

## [시나리오명]

```
C: { 실제 요청 데이터 }
S: (처리 액션 설명)
S: { 실제 응답 데이터 — 모든 필드 값 포함 }
C: (화면 액션 설명) 실제 표시 내용
```

---

## 작성 원칙

- S/C 표기 필수
- 실제 데이터 값 포함 (예시값이라도 구체적으로)
- `...` 생략 금지 — 모든 필드 명시
- 처리 액션은 `(괄호)` 로 표기
- 시나리오별로 분리 (정상 / 실패 / 엣지케이스)
- 클라이언트 관련 필드는 실제 클라 코드 확인 후 작성
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (3, 'en', '# {module} Logic Design (L)

> This is the global standard Logic Design template. Fill the algorithm and processing logic per section.
> An L document is the **reference an implementer (AI worker or developer) uses to write code**.
> Everything delegated from the D document via "→ see L" is finalized here.
> PM readability is not a concern; correctness and completeness come first.

---

## What may / may not go into an L

| May include | Must not include |
|---|---|
| Step-by-step algorithm description | Actual code (language-specific) |
| Formulas / equations (math notation) | Specific library API calls |
| Pseudocode | UI layout / screen description |
| Concrete thresholds / parameters | Infra config (ports, hosts, etc.) |
| State-transition tables / decision trees | Business-requirement narrative (→ D or requirement) |
| Boundary conditions / edge cases | |
| Data-transformation logic | |
| Operation-ordering specification | |

---

## Document structure

```
# {module} Logic Design (L)

> Stage: Logic Design (L)
> References: {requirement no.}, {D no.}, {P no.}

---

## Purpose

## 1. Parameter definitions
## 2. Algorithm / processing logic
## 3. State transitions (if a state machine exists)
## 4. Decision tree / branch conditions
## 5. Boundary conditions and exception handling
## [DEFERRED]
```

---

## Per-section writing guide

### Purpose
- State in 1-2 sentences the scope of logic this document finalizes.
- Note which D-document section delegated it.

---

### 1. Parameter definitions
Collect every numeric parameter used by this module in one place.
At implementation time this section is the single source of truth.

| Parameter | Value | Unit | Description | Source |
|---|---|---|---|---|
| {name} | {value} | {unit} | {description} | requirement_{no.} or design decision |

> If a value is undecided, mark it `TBD` and include it in DEFERRED.
> If the value differs per environment/target, add a distinguishing column.

---

### 2. Algorithm / processing logic
Describe the module''s core logic as pseudocode or formulas.

#### Pseudocode rules
- No language-specific syntax (avoid Python/Java/Dart grammar)
- Delimit blocks by indentation
- Use snake_case for function and variable names
- Write external calls as `{module}.{action}({args})`

**Example:**
```
function resolve_retry_delay(attempt, base_delay, max_delay):
    raw = base_delay * (2 ^ attempt)
    return clamp(raw, base_delay, max_delay)
```

#### Formula rules
- Fractions as `numerator / denominator`
- Use `Σ` for summation
- Range clamping as `clamp(value, low, high)`

**Example:**
```
score      = Σ (weight_i × signal_i)
total      = score_a + score_b + score_c
ratio_a    = score_a / total
```

---

### 3. State transitions (if a state machine exists)
Write only for modules that have state. Omit otherwise.

#### State list
| State | Description | Entry condition |
|---|---|---|
| {state} | {what this state means} | {under what condition it is entered} |

#### Transition table
| Current state | Event/condition | Next state | Side effect |
|---|---|---|---|
| {state} | {trigger} | {state} | {action on entry} |

#### State diagram (text)
```
[State A] --cond1--> [State B]
[State B] --cond2--> [State C]
[State B] --cond3--> [State A]  (if reverse transition is allowed)
```

---

### 4. Decision tree / branch conditions
Describe input-dependent branching as a tree.

```
if condA:
    if condB:
        → result1
    else:
        → result2
elif condC:
    → result3
else:
    → result4 (default)
```

- Every branch states a default (else/default).
- Conditions use concrete numbers (reference section 1 parameters).
- Number the conditions when evaluation order matters.

---

### 5. Boundary conditions and exception handling
Define every case that departs from the normal flow.

| Situation | Trigger condition | Handling | Note |
|---|---|---|---|
| {case} | {when it occurs} | {how it is handled} | {logged or not, etc.} |

Must cover:
- Input out of range
- Missing reference data (no DB row, no cache key)
- Denominator becomes 0 (any division logic)
- Timeout / connection failure (when there is an external call)

---

### DEFERRED
Items this document could not finalize.

| Item | Why undecided | Decision point |
|---|---|---|
| {item} | {reason} | {when it can be decided} |

---

## Checklist (confirm before completion)

- [ ] Section 1 gathers every numeric parameter
- [ ] The algorithm has no language-specific syntax
- [ ] Every branch has a default (else)
- [ ] A zero-denominator case is handled in section 5
- [ ] Every item delegated by the D document is finalized here
- [ ] Any TBD parameter is included in DEFERRED
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (3, 'ja', '# {モジュール名} ロジック設計 (L)

> これはグローバル標準のロジック設計テンプレートです。アルゴリズムと処理ロジックを節ごとに記入してください。
> L 文書は **実装者(AI ワーカーまたは開発者)がコードを書くための基準文書** です。
> D 文書で「→ L 参照」と委譲された項目をここで全て確定します。
> PM の可読性は考慮しません。正確性と完結性を優先します。

---

## 判断基準 — L に書けるもの / 書けないもの

| 書ける | 書いてはいけない |
|---|---|
| アルゴリズムの段階的記述 | 実際のコード(言語依存) |
| 数式・公式(数学表記) | 特定ライブラリの API 呼び出し |
| 擬似コード(pseudocode) | UI レイアウト・画面説明 |
| 具体的な閾値・パラメータ | インフラ設定(ポート・ホストなど) |
| 状態遷移表・決定木 | ビジネス要件の説明(→ D または要件) |
| 境界条件・エッジケース | |
| データ変換ロジック | |
| 演算順序の明細 | |

---

## 文書構造

```
# {モジュール名} ロジック設計 (L)

> 段階: ロジック設計(L)
> 参照: {要件番号}, {D 番号}, {P 番号}

---

## 目的

## 1. パラメータ定義
## 2. アルゴリズム / 処理ロジック
## 3. 状態遷移(状態機械がある場合)
## 4. 決定木 / 分岐条件
## 5. 境界条件および例外処理
## [DEFERRED]
```

---

## 節ごとの記述基準

### 目的
- この文書が確定するロジックの範囲を 1〜2 文で記述。
- D 文書のどの節から委譲されたかを参照で明記。

---

### 1. パラメータ定義
このモジュールで使う全ての数値パラメータを一箇所に集める。
実装時にこの節が単一の真実の源(source of truth)になる。

| パラメータ | 値 | 単位 | 説明 | 出所 |
|---|---|---|---|---|
| {名前} | {値} | {単位} | {説明} | 要件_{番号} または設計判断 |

> 値が未確定なら `TBD` と表記し DEFERRED に含める。
> 環境/対象ごとに値が異なる場合はテーブルに区分列を追加。

---

### 2. アルゴリズム / 処理ロジック
モジュールの中核処理ロジックを擬似コードまたは数式で記述する。

#### 擬似コードの作成規則
- 言語依存の文法を使わない(Python/Java/Dart 文法を避ける)
- インデントでブロックを区切る
- 関数名・変数名は snake_case に統一
- 外部モジュール呼び出しは `{モジュール名}.{動作}({引数})` 形式

**例:**
```
function resolve_retry_delay(attempt, base_delay, max_delay):
    raw = base_delay * (2 ^ attempt)
    return clamp(raw, base_delay, max_delay)
```

#### 数式の作成規則
- 分数は `分子 / 分母` 形式
- 合算は `Σ` 記号を使用
- 範囲クランプは `clamp(値, 下限, 上限)` と表記

**例:**
```
score      = Σ (weight_i × signal_i)
total      = score_a + score_b + score_c
ratio_a    = score_a / total
```

---

### 3. 状態遷移(状態機械がある場合)
状態が存在するモジュールのみ記述。無ければ省略。

#### 状態一覧
| 状態 | 説明 | 進入条件 |
|---|---|---|
| {状態名} | {この状態の意味} | {どの条件でこの状態になるか} |

#### 遷移表
| 現在状態 | イベント/条件 | 次状態 | 付随処理 |
|---|---|---|---|
| {状態} | {トリガー} | {状態} | {進入時に実行する処理} |

#### 状態遷移図(テキスト)
```
[状態A] --条件1--> [状態B]
[状態B] --条件2--> [状態C]
[状態B] --条件3--> [状態A]  (逆遷移が可能な場合)
```

---

### 4. 決定木 / 分岐条件
入力値によって別経路へ分岐するロジックを木構造で記述。

```
if 条件A:
    if 条件B:
        → 結果1
    else:
        → 結果2
elif 条件C:
    → 結果3
else:
    → 結果4 (デフォルト)
```

- 全ての分岐にデフォルト(else/default)を明記する。
- 条件には具体的な数値を用いる(1 節のパラメータを参照)。
- 条件評価の順序が重要な場合は番号で明示。

---

### 5. 境界条件および例外処理
正常フローから外れる全てのケースを定義する。

| 状況 | 発生条件 | 処理方法 | 備考 |
|---|---|---|---|
| {ケース名} | {いつ発生するか} | {どう処理するか} | {ログの有無など} |

必須の含有項目:
- 入力値が範囲を外れる場合
- 参照データが無い場合(DB 取得結果なし、キャッシュキーなし)
- 分母が 0 になる場合(除算を含むロジック)
- タイムアウト / 接続失敗(外部呼び出しがある場合)

---

### DEFERRED
この文書で確定できなかった項目。

| 項目 | 未確定の理由 | 決定時点 |
|---|---|---|
| {項目} | {理由} | {いつ決定できるか} |

---

## チェックリスト (記述完了前に確認)

- [ ] 1 節に全ての数値パラメータが集まっているか
- [ ] アルゴリズムに言語依存の文法が無いか
- [ ] 全ての分岐にデフォルト(else)があるか
- [ ] 分母が 0 になる場合が 5 節で処理されているか
- [ ] D 文書で委譲した項目が全てこの文書で確定したか
- [ ] TBD パラメータがあれば DEFERRED に含まれているか
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (3, 'ko', '# {모듈명} 로직설계 (L)

> 이 문서는 전역 표준 로직설계 템플릿입니다. 알고리즘과 처리 로직을 절별로 채워 작성하세요.
> L 문서는 **구현자(AI 워커 또는 개발자)가 코드를 작성하기 위한 기준 문서**입니다.
> D 문서에서 "→ L 참조"로 위임된 항목들을 여기서 전부 확정합니다.
> PM 가독성은 고려하지 않습니다. 정확성과 완결성이 우선입니다.

---

## 판단 기준 — L에 쓸 수 있는 것 / 없는 것

| 쓸 수 있음 | 쓰면 안 됨 |
|---|---|
| 알고리즘 단계별 기술 | 실제 코드 (언어 종속) |
| 수식·공식 (수학 표기) | 특정 라이브러리 API 호출 |
| 의사코드 (pseudocode) | UI 레이아웃·화면 설명 |
| 구체적 임계값·파라미터 | 인프라 설정 (포트, 호스트 등) |
| 상태 전이표·결정 트리 | 비즈니스 요건 설명 (→ D 또는 요건) |
| 경계 조건·엣지 케이스 | |
| 데이터 변환 로직 | |
| 연산 순서 명세 | |

---

## 문서 구조

```
# {모듈명} 로직설계 (L)

> 단계: 로직설계(L)
> 참조: {요건 번호}, {D 번호}, {P 번호}

---

## 목적

## 1. 파라미터 정의
## 2. 알고리즘 / 처리 로직
## 3. 상태 전이 (상태머신이 있는 경우)
## 4. 결정 트리 / 분기 조건
## 5. 경계 조건 및 예외 처리
## [DEFERRED]
```

---

## 섹션별 작성 기준

### 목적
- 이 문서가 확정하는 로직의 범위를 1~2문장으로 기술.
- D 문서의 어느 섹션에서 위임받은 것인지 참조 명시.

---

### 1. 파라미터 정의
이 모듈에서 사용하는 모든 수치 파라미터를 한곳에 모은다.
구현 시 이 섹션이 단일 진실 공급원(source of truth)이 된다.

| 파라미터 | 값 | 단위 | 설명 | 출처 |
|---|---|---|---|---|
| {이름} | {값} | {단위} | {설명} | 요건_{번호} 또는 설계 결정 |

> 값이 아직 미확정이면 `TBD`로 표기하고 DEFERRED에 포함.
> 환경/대상별로 값이 다른 경우 테이블에 구분 열을 추가.

---

### 2. 알고리즘 / 처리 로직
모듈의 핵심 처리 로직을 의사코드 또는 수식으로 기술한다.

#### 의사코드 작성 규칙
- 언어 종속 문법 사용 금지 (Python/Java/Dart 문법 지양)
- 들여쓰기로 블록 구분
- 함수명·변수명은 snake_case로 통일
- 외부 모듈 호출은 `{모듈명}.{동작}({인자})` 형식

**예시:**
```
function resolve_retry_delay(attempt, base_delay, max_delay):
    raw = base_delay * (2 ^ attempt)
    return clamp(raw, base_delay, max_delay)
```

#### 수식 작성 규칙
- 분수는 `분자 / 분모` 형식
- 합산은 `Σ` 기호 사용
- 범위 클램프는 `clamp(값, 하한, 상한)` 표기

**예시:**
```
score      = Σ (weight_i × signal_i)
total      = score_a + score_b + score_c
ratio_a    = score_a / total
```

---

### 3. 상태 전이 (상태머신이 있는 경우)
상태가 존재하는 모듈만 작성. 없으면 생략.

#### 상태 목록
| 상태 | 설명 | 진입 조건 |
|---|---|---|
| {상태명} | {이 상태의 의미} | {어떤 조건에서 이 상태가 됨} |

#### 전이 표
| 현재 상태 | 이벤트/조건 | 다음 상태 | 부수 처리 |
|---|---|---|---|
| {상태} | {트리거} | {상태} | {진입 시 실행할 처리} |

#### 상태 전이도 (텍스트)
```
[상태A] --조건1--> [상태B]
[상태B] --조건2--> [상태C]
[상태B] --조건3--> [상태A]  (역전환 가능한 경우)
```

---

### 4. 결정 트리 / 분기 조건
입력값에 따라 다른 경로로 분기되는 로직을 트리 형태로 기술.

```
if 조건A:
    if 조건B:
        → 결과1
    else:
        → 결과2
elif 조건C:
    → 결과3
else:
    → 결과4 (기본값)
```

- 모든 분기에 기본값(else/default)을 명시한다.
- 조건에는 구체적 수치를 사용한다 (1절 파라미터 참조).
- 조건 평가 순서가 중요한 경우 번호로 명시.

---

### 5. 경계 조건 및 예외 처리
정상 흐름에서 벗어나는 모든 케이스를 정의한다.

| 상황 | 발생 조건 | 처리 방법 | 비고 |
|---|---|---|---|
| {케이스명} | {언제 발생하는가} | {어떻게 처리하는가} | {로그 여부 등} |

필수 포함 항목:
- 입력값이 범위를 벗어나는 경우
- 참조 데이터가 없는 경우 (DB 조회 결과 없음, 캐시 키 없음)
- 분모가 0이 되는 경우 (나눗셈 포함 로직)
- 타임아웃 / 연결 실패 (외부 호출이 있는 경우)

---

### DEFERRED
이 문서에서 확정하지 못한 항목.

| 항목 | 미확정 이유 | 결정 시점 |
|---|---|---|
| {항목} | {이유} | {언제 결정 가능한가} |

---

## 체크리스트 (작성 완료 전 확인)

- [ ] 1절에 모든 수치 파라미터가 모여 있는가
- [ ] 알고리즘에 언어 종속 문법이 없는가
- [ ] 모든 분기에 기본값(else)이 있는가
- [ ] 분모가 0이 되는 경우가 5절에 처리되어 있는가
- [ ] D 문서에서 위임한 항목이 전부 이 문서에서 확정되었는가
- [ ] TBD 파라미터가 있으면 DEFERRED에 포함되어 있는가
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (4, 'en', '# {target area} DB Design (DB)

> This is the global standard DB Design template. Fill the schema change per section.
> A DB document is the **single source of truth for data structure, schema, and migrations**.
> Delegate business intent to D, algorithms to L, and actual data values/formats to P.

---

## What may / may not go into a DB

| May include | Must not include |
|---|---|
| Table / column / type definitions | Business-requirement narrative (→ D) |
| PK/FK, unique, CHECK constraints | Algorithms / pseudocode (→ L) |
| Index design and rationale | Library / ORM code |
| Migration order and reversibility | UI / screen description |
| Read/write hot-path queries | Infra config (ports, hosts) |
| Integrity invariants / rollback steps | |

---

## Document structure

```
# {target area} DB Design (DB)

> Stage: DB Design (DB)
> References: {requirement no.}, {D no.}

---

## Purpose

## 1. Target tables
## 2. Columns, keys, constraints
## 3. Migration
## 4. Read/write queries
## 5. Integrity & rollback
## [DEFERRED]
```

---

## Per-section writing guide

### Purpose
- 1-2 sentences on what this schema change enables.
- Reference which D-document requirement it stems from.

---

### 1. Target tables
List new/changed tables and their purpose.

| Table | New/Changed | Purpose |
|---|---|---|
| {name} | {new/changed} | {what it holds} |

---

### 2. Columns, keys, constraints
| Column | Type | NULL | Default | Constraint (PK/FK/UQ/CHECK) | Description |
|---|---|---|---|---|---|
| {name} | {type} | {Y/N} | {value} | {constraint} | {description} |

- For FKs, state the referenced table and the ON DELETE behavior.
- Spell out partial-unique / composite keys separately.

---

### 3. Migration
- Apply order (number) and the role of each file.
- Reversibility: rollback SQL, or the reason rollback is impossible.
- Data-preservation / backfill strategy (how existing rows are handled).
- State whether it is additive (add-only) or destructive (recreate).

---

### 4. Read/write queries
- Hot-path queries and the indexes they use.
- Expected access pattern per query (key lookup / range scan).
- Note any required transaction boundaries.

---

### 5. Integrity & rollback
- Invariants to uphold (e.g., at most one global row per type).
- Behavior on violation and the defense (constraint / index).
- Rollback procedure and side effects (CASCADE scope, etc.).

---

### DEFERRED
| Item | Why undecided | Decision point |
|---|---|---|
| {item} | {reason} | {when} |

---

## Checklist (confirm before completion)

- [ ] Every FK states its ON DELETE behavior
- [ ] The migration is reversible (state the reason if not)
- [ ] Hot-path queries have matching indexes
- [ ] Each integrity invariant maps 1:1 to an enforcement mechanism
- [ ] No business narrative (→ D) / algorithm (→ L) is mixed in
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (4, 'ja', '# {対象領域} DB設計 (DB)

> これはグローバル標準の DB 設計テンプレートです。スキーマ変更を節ごとに記入してください。
> DB 文書は **データ構造・スキーマ・マイグレーションの単一の真実の源** です。
> ビジネス意図は D へ、アルゴリズムは L へ、実際のデータ値/フォーマットは P へ委譲します。

---

## 判断基準 — DB に書けるもの / 書けないもの

| 書ける | 書いてはいけない |
|---|---|
| テーブル・カラム・型定義 | ビジネス要件の叙述(→ D) |
| PK/FK・ユニーク・CHECK 制約 | アルゴリズム・擬似コード(→ L) |
| インデックス設計と根拠 | ライブラリ/ORM コード |
| マイグレーション順序・可逆性 | UI・画面説明 |
| 読み/書きホットパスのクエリ | インフラ設定(ポート・ホスト) |
| 整合性不変条件・ロールバック手順 | |

---

## 文書構造

```
# {対象領域} DB設計 (DB)

> 段階: DB設計(DB)
> 参照: {要件番号}, {D 番号}

---

## 目的

## 1. 対象テーブル
## 2. カラム・キー・制約
## 3. マイグレーション
## 4. 読み/書きクエリ
## 5. 整合性・ロールバック
## [DEFERRED]
```

---

## 節ごとの記述基準

### 目的
- このスキーマ変更が何を可能にするかを 1〜2 文。
- D 文書のどの要求に由来するかを参照。

---

### 1. 対象テーブル
新設/変更テーブルと目的を表で整理。

| テーブル | 新設/変更 | 目的 |
|---|---|---|
| {名前} | {新設/変更} | {何を保持するか} |

---

### 2. カラム・キー・制約
| カラム | 型 | NULL | デフォルト | 制約(PK/FK/UQ/CHECK) | 説明 |
|---|---|---|---|---|---|
| {名前} | {型} | {Y/N} | {値} | {制約} | {説明} |

- FK は参照テーブルと ON DELETE 動作を明記。
- 部分ユニーク/複合キーは個別に分けて記述。

---

### 3. マイグレーション
- 適用順序(番号)と各ファイルの役割。
- 可逆性:ロールバック SQL またはロールバック不可の理由。
- データ保存/バックフィル戦略(既存行の扱い)。
- 加算(追加のみ)か、破壊的変更(recreate)かを明記。

---

### 4. 読み/書きクエリ
- ホットパスのクエリと使用インデックス。
- クエリごとの想定アクセスパターン(キー取得/範囲スキャン)。
- トランザクション境界が必要な場合は明記。

---

### 5. 整合性・ロールバック
- 守るべき不変条件(例:型ごとのグローバル行 ≤ 1)。
- 違反時の動作と防御手段(制約/インデックス)。
- ロールバック手順と副作用(CASCADE の範囲など)。

---

### DEFERRED
| 項目 | 未確定の理由 | 決定時点 |
|---|---|---|
| {項目} | {理由} | {いつ} |

---

## チェックリスト (記述完了前に確認)

- [ ] 全ての FK に ON DELETE 動作が明記されているか
- [ ] マイグレーションが可逆か(不可なら理由を記載)
- [ ] ホットパスのクエリに対応するインデックスがあるか
- [ ] 整合性不変条件とその強制手段が 1:1 で対応しているか
- [ ] ビジネス叙述(→ D)・アルゴリズム(→ L)が混ざっていないか
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_template_contents` (`template_id`, `locale`, `content`, `updated_by`, `updated_at`) VALUES (4, 'ko', '# {대상 영역} DB설계 (DB)

> 이 문서는 전역 표준 DB설계 템플릿입니다. 스키마 변경을 절별로 채워 작성하세요.
> DB 문서는 **데이터 구조·스키마·마이그레이션의 단일 진실 공급원**입니다.
> 비즈니스 의도는 D로, 알고리즘은 L로, 실제 데이터 값/포맷은 P로 위임합니다.

---

## 판단 기준 — DB에 쓸 수 있는 것 / 없는 것

| 쓸 수 있음 | 쓰면 안 됨 |
|---|---|
| 테이블·컬럼·타입 정의 | 비즈니스 요건 서술 (→ D) |
| PK/FK·유니크·CHECK 제약 | 알고리즘·의사코드 (→ L) |
| 인덱스 설계와 근거 | 라이브러리/ORM 코드 |
| 마이그레이션 순서·가역성 | UI·화면 설명 |
| 읽기/쓰기 핫패스 쿼리 | 인프라 설정 (포트·호스트) |
| 무결성 불변식·롤백 절차 | |

---

## 문서 구조

```
# {대상 영역} DB설계 (DB)

> 단계: DB설계(DB)
> 참조: {요건 번호}, {D 번호}

---

## 목적

## 1. 대상 테이블
## 2. 컬럼·키·제약
## 3. 마이그레이션
## 4. 읽기/쓰기 쿼리
## 5. 무결성·롤백
## [DEFERRED]
```

---

## 섹션별 작성 기준

### 목적
- 이 스키마 변경이 무엇을 가능하게 하는지 1~2문장.
- D 문서의 어느 요구에서 비롯됐는지 참조.

---

### 1. 대상 테이블
신설/변경 테이블과 목적을 표로 정리.

| 테이블 | 신설/변경 | 목적 |
|---|---|---|
| {이름} | {신설/변경} | {무엇을 담는가} |

---

### 2. 컬럼·키·제약
| 컬럼 | 타입 | NULL | 기본값 | 제약(PK/FK/UQ/CHECK) | 설명 |
|---|---|---|---|---|---|
| {이름} | {타입} | {Y/N} | {값} | {제약} | {설명} |

- FK는 참조 테이블과 ON DELETE 동작을 명시.
- 부분 유니크/복합 키는 별도로 풀어서 기술.

---

### 3. 마이그레이션
- 적용 순서(번호)와 각 파일의 역할.
- 가역성: 롤백 SQL 또는 롤백 불가 사유.
- 데이터 보존/백필 전략 (기존 행 처리).
- 가산(추가만)인지, 파괴적 변경(recreate)인지 명시.

---

### 4. 읽기/쓰기 쿼리
- 핫패스 쿼리와 사용 인덱스.
- 쿼리당 예상 접근 패턴(키 조회/범위 스캔).
- 트랜잭션 경계가 필요한 경우 명시.

---

### 5. 무결성·롤백
- 지켜야 할 불변식 (예: 타입당 전역행 ≤ 1).
- 위반 시 동작과 방어 수단(제약/인덱스).
- 롤백 절차와 부작용(CASCADE 범위 등).

---

### DEFERRED
| 항목 | 미확정 이유 | 결정 시점 |
|---|---|---|
| {항목} | {이유} | {언제} |

---

## 체크리스트 (작성 완료 전 확인)

- [ ] 모든 FK에 ON DELETE 동작이 명시되어 있는가
- [ ] 마이그레이션이 가역적인가(불가 시 사유 기재)
- [ ] 핫패스 쿼리에 대응하는 인덱스가 있는가
- [ ] 무결성 불변식과 그 강제 수단이 1:1로 매칭되는가
- [ ] 비즈니스 서술(→ D)·알고리즘(→ L)이 섞여 있지 않은가
', NULL, '2026-06-14T00:00:00+09:00');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (1, 'en', 'Defines what to build and why. Captures functional and non-functional requirements.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (1, 'ja', '何を・なぜ作るかを定義する文書。機能・非機能要件を整理する。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (1, 'ko', '무엇을·왜 만들지를 정의하는 문서. 기능·비기능 요구사항을 정리한다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (2, 'en', 'Free-form document for decisions, ideas, and interim notes.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (2, 'ja', '決定事項・アイデア・中間記録用の自由形式の文書。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (2, 'ko', '결정사항·아이디어·중간 기록용 자유 형식 문서.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (3, 'en', 'Question document for unclear points. Answered via an A document.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (3, 'ja', '不明点についての質問文書。Aで回答を受ける。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (3, 'ko', '불명확한 사항에 대한 질문 문서. A로 응답받는다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (4, 'en', 'Answer document for a Q. Maps 1:1 to its Q.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (4, 'ja', 'Qに対する回答文書。Qと1対1で対応する。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (4, 'ko', 'Q에 대한 답변 문서. Q와 1:1 매핑된다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (6, 'en', 'Bug report document. Includes reproduction steps, expected behavior, and actual behavior.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (6, 'ja', 'バグ報告文書。再現手順・期待動作・実際の動作を含む。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (6, 'ko', '버그 보고 문서. 재현 절차·기대 동작·실제 동작을 포함한다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (7, 'en', 'Instructs the writing of a D (Basic Design) document.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (7, 'ja', 'D(基本設計)の作成を指示する文書。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (7, 'ko', 'D(기본설계) 작성을 지시하는 문서.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (8, 'en', 'Instructs an investigation. Results come back as an NR (Investigation Report).');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (8, 'ja', '調査を指示する文書。結果はNR(調査レポート)で受け取る。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (8, 'ko', '조사를 지시하는 문서. NR(조사레포트)로 결과를 받는다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (9, 'en', 'Instructs an implementation task. Results come back as a TR (Task Report).');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (9, 'ja', '実装作業を指示する文書。結果はTR(作業レポート)で受け取る。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (9, 'ko', '구현 작업을 지시하는 문서. TR(작업레포트)로 결과를 받는다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (10, 'en', 'Instructs the writing of test scenarios. Results come back as a TSR.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (10, 'ja', 'テストシナリオの作成を指示する文書。結果はTSRで受け取る。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (10, 'ko', '테스트 시나리오 작성을 지시하는 문서. TSR로 결과를 받는다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (11, 'en', 'Defines component roles, decision flow, module relationships, input/output items, and screen composition. Written for PM readability. No SQL or pseudocode (delegated to L/P/DB).');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (11, 'ja', 'コンポーネントの役割・判断フロー・モジュール関係・入出力項目・画面構成を定義。PMの可読性向け。SQL・疑似コードは含まない(→L・P・DBに委譲)。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (11, 'ko', '컴포넌트 역할·판단 흐름·모듈 관계·입출력 항목·화면 구성을 정의. PM 가독성용. SQL·의사코드 X (→ L·P·DB로 위임).');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (12, 'en', 'Defines API endpoints, request/response JSON formats, message schemas, and header conventions.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (12, 'ja', 'APIエンドポイント・リクエスト/レスポンスJSON形式・メッセージスキーマ・ヘッダー規約を定義。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (12, 'ko', 'API 엔드포인트·요청/응답 JSON 포맷·메시지 스키마·헤더 규약을 정의.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (13, 'en', 'Defines algorithms, pseudocode, formulas, thresholds, state transition tables, decision trees, and boundary conditions. For workers.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (13, 'ja', 'アルゴリズム・疑似コード・数式・閾値・状態遷移表・決定木・境界条件を定義。ワーカー向け。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (13, 'ko', '알고리즘·의사코드·수식·임계값·상태 전이표·결정 트리·경계 조건을 정의. 워커용.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (14, 'en', 'Defines CREATE TABLE statements, columns, indexes, foreign keys, and migration procedures.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (14, 'ja', 'CREATE TABLE・カラム・インデックス・外部キー・マイグレーション手順を定義。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (14, 'ko', 'CREATE TABLE·컬럼·인덱스·FK·마이그레이션 절차를 정의.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (15, 'en', 'Result report for an N (Investigation Instruction).');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (15, 'ja', 'N(調査指示)の結果報告書。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (15, 'ko', 'N(조사지시)의 결과 보고서.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (16, 'en', 'Result report for a T (Task Instruction).');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (16, 'ja', 'T(作業指示)の結果報告書。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (16, 'ko', 'T(작업지시)의 결과 보고서.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (17, 'en', 'Result report for a TS (Test Scenario Instruction).');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (17, 'ja', 'TS(テストシナリオ指示)の結果報告書。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (17, 'ko', 'TS(테스트시나리오지시)의 결과 보고서.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (18, 'en', 'Requests inspection/review of a specific deliverable. Results come back as a VR.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (18, 'ja', '特定の成果物に対する検収・レビューを依頼する文書。結果はVRで受け取る。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (18, 'ko', '특정 산출물에 대한 검수·리뷰를 의뢰하는 문서. VR로 결과를 받는다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (19, 'en', 'Commit work instruction or record.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (19, 'ja', 'コミット作業の指示または記録。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (19, 'ko', '커밋 작업 지시 또는 기록.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (20, 'en', 'Record of a deliverable approval action.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (20, 'ja', '成果物承認アクションの記録。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (20, 'ko', '산출물 승인 액션 기록.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (21, 'en', 'Record of a deliverable rejection action.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (21, 'ja', '成果物却下アクションの記録。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (21, 'ko', '산출물 반려 액션 기록.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (22, 'en', 'Document recording real-time conversation / mention-based interactions.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (22, 'ja', 'リアルタイム会話・メンションベースのやり取りを記録する文書。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (22, 'ko', '실시간 대화·멘션 기반 상호작용 기록 문서.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (23, 'en', 'Plan document fixing design sheet counts, work set counts, and the provider for each step. Advisory only — it never forces execution.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (23, 'ja', '設計の枚数と作業セット数、段階ごとの提供者をあらかじめ決めておく計画文書。実行を強制しない助言型(advisory)の文書。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (23, 'ko', '설계 장수와 작업 세트수, 단계별 공급자를 미리 정해 두는 계획 문서. 실행을 강제하지 않는 자문형(advisory) 문서다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (24, 'en', 'Prepares an apply proposal before anything is applied.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (24, 'ja', '実際に反映する前に反映案を作成します。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (24, 'ko', '실제 반영 전에 반영안을 작성합니다.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (25, 'en', 'When approved, this content is applied to the actual work.');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (25, 'ja', '承認すると、この内容が実際の作業物に反映されます。');
--;;
INSERT INTO `document_type_descriptions` (`document_type_id`, `locale`, `description`) VALUES (25, 'ko', '승인하면 이 내용이 실제 작업물에 반영됩니다.');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (1, 'en', 'Requirements');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (1, 'ja', '要件定義');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (1, 'ko', '요건정의');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (2, 'en', 'Memo');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (2, 'ja', 'メモ');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (2, 'ko', '메모');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (3, 'en', 'Question');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (3, 'ja', '質問');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (3, 'ko', '질의');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (4, 'en', 'Answer');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (4, 'ja', '回答');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (4, 'ko', '응답');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (6, 'en', 'Bug');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (6, 'ja', 'バグ');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (6, 'ko', '버그');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (7, 'en', 'Design Instruction');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (7, 'ja', '設計指示');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (7, 'ko', '설계지시');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (8, 'en', 'Investigation Instruction');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (8, 'ja', '調査指示');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (8, 'ko', '조사지시');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (9, 'en', 'Task Instruction');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (9, 'ja', 'タスク指示');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (9, 'ko', '작업지시');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (10, 'en', 'Test Scenario Instruction');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (10, 'ja', 'テストシナリオ指示');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (10, 'ko', '테스트시나리오지시');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (11, 'en', 'Basic Design');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (11, 'ja', '基本設計');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (11, 'ko', '기본설계');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (12, 'en', 'Protocol Design');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (12, 'ja', 'プロトコル');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (12, 'ko', '프로토콜');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (13, 'en', 'Logic Design');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (13, 'ja', 'ロジック');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (13, 'ko', '로직');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (14, 'en', 'Database Design');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (14, 'ja', 'データベース');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (14, 'ko', '데이터베이스');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (15, 'en', 'Investigation Report');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (15, 'ja', '調査レポート');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (15, 'ko', '조사레포트');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (16, 'en', 'Task Report');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (16, 'ja', 'タスクレポート');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (16, 'ko', '작업레포트');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (17, 'en', 'Test Report');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (17, 'ja', 'テストレポート');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (17, 'ko', '테스트레포트');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (18, 'en', 'Review Request');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (18, 'ja', 'レビュー依頼');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (18, 'ko', '리뷰의뢰');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (19, 'en', 'Commit');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (19, 'ja', 'コミット');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (19, 'ko', '커밋');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (20, 'en', 'Approval');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (20, 'ja', '承認');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (20, 'ko', '승인');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (21, 'en', 'Rejection');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (21, 'ja', '差し戻し');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (21, 'ko', '반려');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (22, 'en', 'Conversation');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (22, 'ja', '会話');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (22, 'ko', '대화');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (23, 'en', 'Work Plan');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (23, 'ja', '作業計画');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (23, 'ko', '작업계획');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (24, 'en', 'Apply Instruction');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (24, 'ja', '反映指示');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (24, 'ko', '반영지시');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (25, 'en', 'Apply Proposal');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (25, 'ja', '反映案');
--;;
INSERT INTO `document_type_names` (`document_type_id`, `locale`, `type_name`) VALUES (25, 'ko', '반영안');
