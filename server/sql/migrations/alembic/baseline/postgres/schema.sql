CREATE TABLE agent_credentials (
    credential_id text NOT NULL,
    agent_id text NOT NULL,
    credential_digest character(64) NOT NULL,
    pepper_id text NOT NULL,
    issued_at text NOT NULL,
    revoked_at text,
    last_heartbeat_at text,
    CONSTRAINT agent_credentials_check CHECK (((revoked_at IS NULL) OR (revoked_at >= issued_at))),
    CONSTRAINT agent_credentials_credential_digest_check CHECK ((credential_digest ~ '^[0-9a-f]{64}$'::text))
);
--;;
CREATE TABLE agent_enrollments (
    enrollment_id text NOT NULL,
    agent_id text NOT NULL,
    token_digest character(64) NOT NULL,
    pepper_id text NOT NULL,
    created_at text NOT NULL,
    expires_at text NOT NULL,
    consumed_at text,
    revoked_at text,
    CONSTRAINT agent_enrollments_check CHECK ((expires_at > created_at)),
    CONSTRAINT agent_enrollments_check1 CHECK (((consumed_at IS NULL) OR (revoked_at IS NULL))),
    CONSTRAINT agent_enrollments_token_digest_check CHECK ((token_digest ~ '^[0-9a-f]{64}$'::text))
);
--;;
CREATE TABLE agent_jobs (
    job_id text NOT NULL,
    attempt_id text NOT NULL,
    execution_type text NOT NULL,
    command_line text NOT NULL,
    stdin_text text NOT NULL,
    cwd text NOT NULL,
    timeout_seconds integer NOT NULL,
    status text NOT NULL,
    target_agent_id text,
    payload_digest character(64) NOT NULL,
    lease_owner_agent_id text,
    lease_token text,
    lease_expires_at text,
    cancel_requested boolean DEFAULT false NOT NULL,
    child_exit_code integer,
    stdout text,
    stderr text,
    stdout_truncated boolean DEFAULT false NOT NULL,
    stderr_truncated boolean DEFAULT false NOT NULL,
    diagnostics text,
    end_reason text,
    duration_seconds double precision,
    reported_at text,
    result_digest character(64),
    created_at text NOT NULL,
    claimed_at text,
    started_at text,
    finished_at text,
    updated_at text NOT NULL,
    requested_by_user_id text,
    project_id text,
    ai_run_id text,
    graph_exec_id text,
    ai_group_id text,
    ai_token_id text,
    cancel_requested_at text,
    terminal_cause text,
    retrieval_state text,
    retrieval_owner text,
    retrieval_deadline_at text,
    fenced_at text,
    scrubbed_at text,
    claim_wait_cause text,
    capacity_wait_at text,
    timeout_unlimited boolean DEFAULT false NOT NULL,
    auth_header text,
    CONSTRAINT agent_jobs_check CHECK ((((lease_owner_agent_id IS NULL) AND (lease_token IS NULL) AND (lease_expires_at IS NULL)) OR ((lease_owner_agent_id IS NOT NULL) AND (lease_token IS NOT NULL)))),
    CONSTRAINT agent_jobs_execution_type_check CHECK ((execution_type = 'remote_cli'::text)),
    CONSTRAINT agent_jobs_retrieval_state_check CHECK (((retrieval_state IS NULL) OR (retrieval_state = ANY (ARRAY['pending'::text, 'collected'::text, 'handed_over'::text])))),
    CONSTRAINT agent_jobs_status_check CHECK ((status = ANY (ARRAY['NEW'::text, 'CLAIMED'::text, 'STARTED'::text, 'DONE'::text, 'FAILED'::text, 'CANCELLED'::text, 'TIMED_OUT'::text, 'REJECTED'::text]))),
    CONSTRAINT agent_jobs_timeout_seconds_check CHECK ((timeout_seconds > 0))
);
--;;
CREATE TABLE agents (
    agent_id text NOT NULL,
    name text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    location text NOT NULL,
    connection_mode text,
    local_executable_path text,
    configured_ai_cli boolean DEFAULT false NOT NULL,
    configured_ai_api boolean DEFAULT false NOT NULL,
    configured_storage boolean DEFAULT false NOT NULL,
    reported_ai_cli boolean,
    reported_ai_api boolean,
    reported_storage boolean,
    last_seen_at text,
    agent_version text,
    protocol_version integer,
    os text,
    architecture text,
    protocol_compatibility text DEFAULT 'unknown'::text NOT NULL,
    last_rejected_protocol_version integer,
    last_protocol_rejection_at text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    owner_user_id text,
    remote_workdir text,
    last_claim_poll_at text,
    last_claim_refusal_code text,
    last_claim_refusal_at text,
    workspace_cleanup_enabled boolean DEFAULT true NOT NULL,
    workspace_cleanup_retention_hours integer DEFAULT 24 NOT NULL,
    deleted_at text,
    max_concurrent_jobs integer DEFAULT 4 NOT NULL,
    seen_api_base text,
    CONSTRAINT agents_check CHECK ((((reported_ai_cli IS NULL) AND (reported_ai_api IS NULL) AND (reported_storage IS NULL)) OR ((reported_ai_cli IS NOT NULL) AND (reported_ai_api IS NOT NULL) AND (reported_storage IS NOT NULL)))),
    CONSTRAINT agents_check1 CHECK ((((protocol_compatibility = 'incompatible'::text) AND (last_rejected_protocol_version IS NOT NULL) AND (last_protocol_rejection_at IS NOT NULL)) OR ((protocol_compatibility <> 'incompatible'::text) AND (last_rejected_protocol_version IS NULL) AND (last_protocol_rejection_at IS NULL)))),
    CONSTRAINT agents_check2 CHECK ((((location = 'local'::text) AND (connection_mode IS NULL) AND (reported_ai_cli IS NULL) AND (reported_ai_api IS NULL) AND (reported_storage IS NULL) AND (last_seen_at IS NULL) AND (agent_version IS NULL) AND (protocol_version IS NULL) AND (os IS NULL) AND (architecture IS NULL) AND (protocol_compatibility = 'unknown'::text)) OR ((location = 'remote'::text) AND (connection_mode = 'agent_pull'::text) AND (local_executable_path IS NULL)))),
    CONSTRAINT agents_location_check CHECK ((location = ANY (ARRAY['local'::text, 'remote'::text]))),
    CONSTRAINT agents_max_concurrent_jobs_check CHECK (((max_concurrent_jobs >= 1) AND (max_concurrent_jobs <= 32))),
    CONSTRAINT agents_name_check CHECK (((length(TRIM(BOTH FROM name)) >= 1) AND (length(TRIM(BOTH FROM name)) <= 100))),
    CONSTRAINT agents_protocol_compatibility_check CHECK ((protocol_compatibility = ANY (ARRAY['unknown'::text, 'compatible'::text, 'incompatible'::text]))),
    CONSTRAINT agents_workspace_cleanup_retention_hours_check CHECK (((workspace_cleanup_retention_hours >= 1) AND (workspace_cleanup_retention_hours <= 720)))
);
--;;
CREATE TABLE ai_evaluation_runs (
    evaluation_id text NOT NULL,
    project_id text NOT NULL,
    project_run_seq bigint NOT NULL,
    provider_id text NOT NULL,
    provider_name_snapshot text,
    subject_fingerprint character(64) NOT NULL,
    subject_fingerprint_version integer DEFAULT 1 NOT NULL,
    active_dedupe_key character(64),
    lifecycle text NOT NULL,
    verdict text,
    reason_code text,
    diagnostic_summary text,
    created_by text,
    created_at text NOT NULL,
    started_at text,
    finished_at text,
    updated_at text NOT NULL,
    CONSTRAINT ai_evaluation_runs_active_dedupe_key_check CHECK (((active_dedupe_key IS NULL) OR (length(active_dedupe_key) = 64))),
    CONSTRAINT ai_evaluation_runs_lifecycle_check CHECK ((lifecycle = ANY (ARRAY['pending'::text, 'running'::text, 'completed'::text, 'failed'::text, 'cancelled'::text]))),
    CONSTRAINT ai_evaluation_runs_project_run_seq_check CHECK ((project_run_seq > 0)),
    CONSTRAINT ai_evaluation_runs_subject_fingerprint_check CHECK ((length(subject_fingerprint) = 64)),
    CONSTRAINT ai_evaluation_runs_subject_fingerprint_version_check CHECK ((subject_fingerprint_version > 0)),
    CONSTRAINT ai_evaluation_runs_verdict_check CHECK (((verdict IS NULL) OR (verdict = ANY (ARRAY['suitable'::text, 'unsuitable'::text]))))
);
--;;
CREATE TABLE ai_evaluation_scores (
    evaluation_id text NOT NULL,
    criterion_key text NOT NULL,
    "position" integer NOT NULL,
    criterion_description text,
    score integer,
    rationale text,
    CONSTRAINT ai_evaluation_scores_score_check CHECK (((score IS NULL) OR ((score >= 0) AND (score <= 100))))
);
--;;
CREATE TABLE ai_evaluation_sets (
    set_id text NOT NULL,
    name text NOT NULL,
    name_key text NOT NULL,
    name_key_hash character(64) NOT NULL,
    instruction text NOT NULL,
    constraints text,
    created_by text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    sample_files text,
    criteria text,
    revision integer DEFAULT 1 NOT NULL,
    checks text,
    CONSTRAINT ai_evaluation_sets_name_key_hash_check CHECK ((length(name_key_hash) = 64))
);
--;;
CREATE TABLE ai_evaluations (
    evaluation_id text NOT NULL,
    target_provider_id text NOT NULL,
    target_provider_name text,
    judge_provider_id text NOT NULL,
    judge_provider_name text,
    lifecycle text NOT NULL,
    active_dedupe_key character(64),
    task_title text,
    task_summary text,
    task_instruction text,
    target_report text,
    artifacts text,
    scratch_ref text,
    total_score integer,
    review_summary text,
    failure_stage text,
    reason_code text,
    diagnostic_summary text,
    created_by text,
    created_at text NOT NULL,
    started_at text,
    finished_at text,
    updated_at text NOT NULL,
    evaluation_set_id text,
    evaluation_set_name text,
    human_score integer,
    human_comment text,
    human_reviewer_id text,
    human_reviewed_at text,
    evaluation_set_revision integer,
    task_package text,
    check_run text,
    target_limit_sec integer,
    target_timing text,
    target_rounds text,
    CONSTRAINT ai_evaluations_active_dedupe_key_check CHECK (((active_dedupe_key IS NULL) OR (length(active_dedupe_key) = 64))),
    CONSTRAINT ai_evaluations_check CHECK ((target_provider_id <> judge_provider_id)),
    CONSTRAINT ai_evaluations_human_score_check CHECK (((human_score IS NULL) OR ((human_score >= 0) AND (human_score <= 100)))),
    CONSTRAINT ai_evaluations_lifecycle_check CHECK ((lifecycle = ANY (ARRAY['pending'::text, 'preparing'::text, 'running'::text, 'reviewing'::text, 'completed'::text, 'failed'::text, 'cancelled'::text]))),
    CONSTRAINT ai_evaluations_total_score_check CHECK (((total_score IS NULL) OR ((total_score >= 0) AND (total_score <= 100))))
);
--;;
CREATE TABLE ai_group_member_roles (
    member_id text NOT NULL,
    role_id text NOT NULL,
    ai_group_id text NOT NULL,
    created_at text NOT NULL
);
--;;
CREATE TABLE ai_group_members (
    member_id text NOT NULL,
    ai_group_id text NOT NULL,
    provider_id text NOT NULL,
    created_at text NOT NULL
);
--;;
CREATE TABLE ai_group_role_profiles (
    ai_group_id text NOT NULL,
    type_key character varying(64) NOT NULL,
    "position" integer NOT NULL,
    instruction_kind character varying(16) NOT NULL,
    instruction_provider_id text,
    instruction_provider_name text,
    execution_kind character varying(16) NOT NULL,
    execution_provider_id text,
    execution_provider_name text,
    review_kind character varying(16) NOT NULL,
    review_provider_id text,
    review_provider_name text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    review_count integer,
    CONSTRAINT ai_group_role_profiles_check CHECK (((((type_key)::text = 'common'::text) AND ("position" = 0)) OR (((type_key)::text <> 'common'::text) AND ("position" > 0)))),
    CONSTRAINT ai_group_role_profiles_check1 CHECK ((((((type_key)::text = 'common'::text) AND ((instruction_kind)::text = ANY ((ARRAY['unset'::character varying, 'not_used'::character varying, 'assigned'::character varying])::text[]))) OR (((type_key)::text <> 'common'::text) AND ((instruction_kind)::text = ANY ((ARRAY['inherit'::character varying, 'not_used'::character varying, 'assigned'::character varying])::text[])))) AND ((((instruction_kind)::text = 'assigned'::text) AND (instruction_provider_id IS NOT NULL) AND (instruction_provider_id <> ''::text)) OR (((instruction_kind)::text <> 'assigned'::text) AND (instruction_provider_id IS NULL) AND (instruction_provider_name IS NULL))))),
    CONSTRAINT ai_group_role_profiles_check2 CHECK ((((((type_key)::text = 'common'::text) AND ((execution_kind)::text = ANY ((ARRAY['unset'::character varying, 'not_used'::character varying, 'assigned'::character varying])::text[]))) OR (((type_key)::text <> 'common'::text) AND ((execution_kind)::text = ANY ((ARRAY['inherit'::character varying, 'not_used'::character varying, 'assigned'::character varying])::text[])))) AND ((((execution_kind)::text = 'assigned'::text) AND (execution_provider_id IS NOT NULL) AND (execution_provider_id <> ''::text)) OR (((execution_kind)::text <> 'assigned'::text) AND (execution_provider_id IS NULL) AND (execution_provider_name IS NULL))))),
    CONSTRAINT ai_group_role_profiles_check3 CHECK ((((((type_key)::text = 'common'::text) AND ((review_kind)::text = ANY ((ARRAY['unset'::character varying, 'not_used'::character varying, 'assigned'::character varying])::text[]))) OR (((type_key)::text <> 'common'::text) AND ((review_kind)::text = ANY ((ARRAY['inherit'::character varying, 'not_used'::character varying, 'assigned'::character varying])::text[])))) AND ((((review_kind)::text = 'assigned'::text) AND (review_provider_id IS NOT NULL) AND (review_provider_id <> ''::text)) OR (((review_kind)::text <> 'assigned'::text) AND (review_provider_id IS NULL) AND (review_provider_name IS NULL))))),
    CONSTRAINT ai_group_role_profiles_position_check CHECK (("position" >= 0)),
    CONSTRAINT ai_group_role_profiles_type_key_check CHECK (((type_key)::text <> ''::text))
);
--;;
CREATE TABLE ai_group_roles (
    role_id text NOT NULL,
    ai_group_id text NOT NULL,
    name text NOT NULL,
    name_key text NOT NULL,
    name_key_hash character(64) NOT NULL,
    description text,
    "position" integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    criteria text,
    CONSTRAINT ai_group_roles_name_key_hash_check CHECK ((length(name_key_hash) = 64))
);
--;;
CREATE TABLE ai_group_runtime_bindings (
    ai_group_id text NOT NULL,
    slot text NOT NULL,
    provider_id text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT ai_group_runtime_bindings_slot_check CHECK ((slot = ANY (ARRAY['work_executor'::text, 'reviewer'::text, 'reworker'::text])))
);
--;;
CREATE TABLE ai_groups (
    ai_group_id text NOT NULL,
    name text NOT NULL,
    name_key text NOT NULL,
    name_key_hash character(64) NOT NULL,
    description text,
    work_executor_provider_id text,
    reviewer_provider_id text,
    reworker_provider_id text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    supervisor_member_id text,
    enabled integer DEFAULT 1 NOT NULL,
    default_key text,
    group_type character varying(16) DEFAULT 'general'::character varying NOT NULL,
    role_group_key character varying(16),
    owner_user_id text,
    owner_key text DEFAULT 'system'::text NOT NULL,
    CONSTRAINT ai_groups_enabled_check CHECK ((enabled = ANY (ARRAY[0, 1]))),
    CONSTRAINT ai_groups_group_type_check CHECK (((group_type)::text = ANY ((ARRAY['general'::character varying, 'role'::character varying])::text[]))),
    CONSTRAINT ai_groups_name_key_hash_check CHECK ((length(name_key_hash) = 64)),
    CONSTRAINT ck_ai_groups_owner_key CHECK ((((owner_user_id IS NULL) AND (owner_key = 'system'::text)) OR ((owner_user_id IS NOT NULL) AND (owner_key = ('user:'::text || owner_user_id))))),
    CONSTRAINT ck_ai_groups_role_type_key CHECK (((((group_type)::text = 'general'::text) AND (role_group_key IS NULL)) OR (((group_type)::text = 'role'::text) AND (role_group_key IS NOT NULL) AND ((role_group_key)::text = 'role'::text))))
);
--;;
CREATE TABLE ai_invoke_document_review_loops (
    run_id text NOT NULL,
    group_id text NOT NULL,
    doc_ref text NOT NULL,
    review_count integer NOT NULL,
    reviewer_provider_id text NOT NULL,
    review_criteria text NOT NULL,
    rework_provider_id text NOT NULL,
    rework_timeout_sec integer NOT NULL,
    rework_message text DEFAULT ''::text NOT NULL,
    failure_restart_max_attempts integer NOT NULL,
    total_timeout_sec integer NOT NULL,
    review_baseline_id bigint DEFAULT 0 NOT NULL,
    baseline_revision_no integer NOT NULL,
    starts_with_rework boolean DEFAULT false NOT NULL,
    started_at text NOT NULL,
    deadline_at text NOT NULL,
    round_no integer DEFAULT 1 NOT NULL,
    current_stage text NOT NULL,
    stop_reason text,
    stop_detail text,
    last_hop_kind text,
    last_hop_outcome text,
    attempts_used integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    card_dismissed_at text,
    CONSTRAINT ai_invoke_document_review_lo_failure_restart_max_attempts_check CHECK ((failure_restart_max_attempts = ANY (ARRAY['-1'::integer, 0, 1, 2]))),
    CONSTRAINT ai_invoke_document_review_loops_attempts_used_check CHECK ((attempts_used >= 0)),
    CONSTRAINT ai_invoke_document_review_loops_baseline_revision_no_check CHECK ((baseline_revision_no >= 0)),
    CONSTRAINT ai_invoke_document_review_loops_check CHECK ((((current_stage <> 'stopped'::text) AND (stop_reason IS NULL) AND (stop_detail IS NULL)) OR ((current_stage = 'stopped'::text) AND (stop_reason IS NOT NULL)))),
    CONSTRAINT ai_invoke_document_review_loops_check1 CHECK (((stop_reason IS NULL) OR ((stop_reason = 'review_passed'::text) AND (stop_detail IS NULL)) OR ((stop_reason <> 'review_passed'::text) AND (stop_detail IS NOT NULL)))),
    CONSTRAINT ai_invoke_document_review_loops_check2 CHECK (((last_hop_kind IS NULL) = (last_hop_outcome IS NULL))),
    CONSTRAINT ai_invoke_document_review_loops_current_stage_check CHECK ((current_stage = ANY (ARRAY['rework'::text, 'review'::text, 'stopped'::text]))),
    CONSTRAINT ai_invoke_document_review_loops_last_hop_kind_check CHECK (((last_hop_kind IS NULL) OR (last_hop_kind = ANY (ARRAY['rework'::text, 'review'::text])))),
    CONSTRAINT ai_invoke_document_review_loops_last_hop_outcome_check CHECK (((last_hop_outcome IS NULL) OR (last_hop_outcome = ANY (ARRAY['succeeded'::text, 'failed'::text])))),
    CONSTRAINT ai_invoke_document_review_loops_review_baseline_id_check CHECK ((review_baseline_id >= 0)),
    CONSTRAINT ai_invoke_document_review_loops_review_count_check CHECK (((review_count = '-1'::integer) OR (review_count >= 1))),
    CONSTRAINT ai_invoke_document_review_loops_review_criteria_check CHECK ((review_criteria = ANY (ARRAY['document_type_default'::text, 'last_rejection_only'::text]))),
    CONSTRAINT ai_invoke_document_review_loops_rework_timeout_sec_check CHECK ((rework_timeout_sec = ANY (ARRAY[1800, 3600, 7200]))),
    CONSTRAINT ai_invoke_document_review_loops_round_no_check CHECK ((round_no >= 1)),
    CONSTRAINT ai_invoke_document_review_loops_stop_reason_check CHECK (((stop_reason IS NULL) OR (stop_reason = ANY (ARRAY['review_passed'::text, 'review_count_exhausted'::text, 'retry_exhausted'::text, 'total_timeout'::text, 'review_verdict_hold'::text, 'restart_orphaned'::text, 'review_stalled'::text])))),
    CONSTRAINT ai_invoke_document_review_loops_total_timeout_sec_check CHECK ((total_timeout_sec = ANY (ARRAY[3600, 7200, 14400])))
);
--;;
CREATE TABLE ai_invoke_paused_chains (
    id integer NOT NULL,
    group_id text NOT NULL,
    doc_ref text NOT NULL,
    mode text DEFAULT 'continuous'::text NOT NULL,
    paused_by text NOT NULL,
    paused_at text NOT NULL,
    continuation_target_seq integer,
    docs_target integer,
    docs_reached integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    chain_id text,
    chain_docs_target integer,
    chain_docs_reached integer DEFAULT 0 NOT NULL,
    continuation_base_provider_id text,
    continuation_provider_overrides text,
    continuation_default_note text,
    continuation_note_overrides text,
    stop_kind text,
    stop_code text,
    stop_run_id text,
    stop_last_message_excerpt text,
    continuation_instruction_mode text,
    continuation_auto_approve_item_seqs text,
    continuation_step_timeout_sec integer,
    continuation_provider_pinned integer,
    continuation_review_count_overrides text,
    continuation_reviewer_overrides text,
    continuation_restart_max_attempts integer,
    continuation_work_executor_provider_id text,
    requested_ai_group_id text,
    continuation_reworker_provider_id text,
    CONSTRAINT ai_invoke_paused_chains_mode_check CHECK ((mode = 'continuous'::text))
);
--;;
CREATE SEQUENCE ai_invoke_paused_chains_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE ai_invoke_paused_chains_id_seq OWNED BY ai_invoke_paused_chains.id;
--;;
CREATE TABLE ai_invoke_runs (
    run_id text NOT NULL,
    group_id text NOT NULL,
    project_id text NOT NULL,
    doc_ref text NOT NULL,
    mode text NOT NULL,
    status text DEFAULT 'finished'::text NOT NULL,
    outcome text,
    docs_reached integer DEFAULT 0 NOT NULL,
    docs_target integer,
    reached_doc_ids text,
    end_reason text,
    stop_code text,
    stop_reason text,
    resumable integer DEFAULT 0 NOT NULL,
    exit_code integer,
    last_message text,
    last_message_excerpt text,
    provider_id text,
    provider_name text,
    attempt_no integer DEFAULT 0 NOT NULL,
    attempts_used integer DEFAULT 0 NOT NULL,
    attempts_max integer,
    fallback_history text,
    register_errors text,
    tool_call_misses integer DEFAULT 0 NOT NULL,
    turn_limit_exhausted integer DEFAULT 0 NOT NULL,
    oracle_mismatch integer DEFAULT 0 NOT NULL,
    source_dirty integer,
    scratch_retained text,
    hop_item_seq integer,
    token_id text,
    issued_to text,
    started_at text NOT NULL,
    finished_at text NOT NULL,
    duration_ms integer,
    timeout_sec integer,
    deadline_at text,
    worker_document_type text,
    continuation_instruction_mode_requested text,
    continuation_instruction_mode_normalized text,
    continuation_instruction_mode_fallback_applied integer DEFAULT 0 NOT NULL,
    auto_handled_item_seqs text,
    prompt_message_source text,
    prompt_common_default_applied integer DEFAULT 0 NOT NULL,
    prompt_user_message_length integer DEFAULT 0 NOT NULL,
    prompt_user_message_sha256 text,
    prompt_final_length integer DEFAULT 0 NOT NULL,
    prompt_final_sha256 text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    timeout_kind text,
    timeout_diagnosis text,
    stdout_tail text,
    stderr_tail text,
    source_dirty_files text,
    selected_provider_source text,
    fallback_allowed smallint DEFAULT 0,
    operator_api_base text,
    transport_api_base text,
    last_tool_name text,
    last_tool_status integer,
    last_tool_error text,
    api_turns_used integer,
    model_http_calls integer,
    model_last_http_status integer,
    tool_calls_received integer,
    tool_calls_executed integer,
    api_turn_trace text,
    transport_fallback_kind text,
    write_requested_by_human integer,
    allow_test_edits integer,
    write_plan_json text,
    requested_ai_group_id text,
    invocation_origin_kind text,
    graph_exec_id text,
    remote_job_json text,
    execution_nonce character varying(36),
    client_provider_origin text,
    CONSTRAINT ai_invoke_runs_allow_test_edits_check CHECK (((allow_test_edits IS NULL) OR (allow_test_edits = ANY (ARRAY[0, 1])))),
    CONSTRAINT ai_invoke_runs_attempt_no_check1 CHECK ((attempt_no >= 0)),
    CONSTRAINT ai_invoke_runs_attempts_max_check1 CHECK (((attempts_max IS NULL) OR (attempts_max >= 1) OR (attempts_max = '-1'::integer))),
    CONSTRAINT ai_invoke_runs_attempts_used_check1 CHECK ((attempts_used >= 0)),
    CONSTRAINT ai_invoke_runs_docs_reached_check1 CHECK ((docs_reached >= 0)),
    CONSTRAINT ai_invoke_runs_docs_target_check1 CHECK (((docs_target IS NULL) OR (docs_target >= 0))),
    CONSTRAINT ai_invoke_runs_duration_ms_check1 CHECK (((duration_ms IS NULL) OR (duration_ms >= 0))),
    CONSTRAINT ai_invoke_runs_hop_item_seq_check1 CHECK (((hop_item_seq IS NULL) OR (hop_item_seq >= 1))),
    CONSTRAINT ai_invoke_runs_mode_check1 CHECK ((mode = ANY (ARRAY['single'::text, 'continuous'::text]))),
    CONSTRAINT ai_invoke_runs_oracle_mismatch_check1 CHECK ((oracle_mismatch = ANY (ARRAY[0, 1]))),
    CONSTRAINT ai_invoke_runs_outcome_check1 CHECK (((outcome IS NULL) OR (outcome = ANY (ARRAY['complete'::text, 'partial'::text, 'none'::text])))),
    CONSTRAINT ai_invoke_runs_resumable_check1 CHECK ((resumable = ANY (ARRAY[0, 1]))),
    CONSTRAINT ai_invoke_runs_source_dirty_check1 CHECK (((source_dirty IS NULL) OR (source_dirty = ANY (ARRAY[0, 1])))),
    CONSTRAINT ai_invoke_runs_status_check1 CHECK ((status = 'finished'::text)),
    CONSTRAINT ai_invoke_runs_timeout_sec_check1 CHECK (((timeout_sec IS NULL) OR (timeout_sec > 0))),
    CONSTRAINT ai_invoke_runs_tool_call_misses_check1 CHECK ((tool_call_misses >= 0)),
    CONSTRAINT ai_invoke_runs_turn_limit_exhausted_check1 CHECK ((turn_limit_exhausted = ANY (ARRAY[0, 1]))),
    CONSTRAINT ai_invoke_runs_write_requested_by_human_check CHECK (((write_requested_by_human IS NULL) OR (write_requested_by_human = ANY (ARRAY[0, 1]))))
);
--;;
CREATE TABLE ai_provider_doctype_map (
    id integer NOT NULL,
    project_id text NOT NULL,
    doc_type text NOT NULL,
    provider_id text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE SEQUENCE ai_provider_doctype_map_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE ai_provider_doctype_map_id_seq OWNED BY ai_provider_doctype_map.id;
--;;
CREATE TABLE ai_providers (
    provider_id text NOT NULL,
    project_id text,
    name text NOT NULL,
    exec_type text NOT NULL,
    kind text NOT NULL,
    enabled integer DEFAULT 1 NOT NULL,
    cli_command text,
    api_base_url text,
    api_model text,
    api_key text,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    owner_scope text DEFAULT 'system'::text NOT NULL,
    owner_user_id text,
    project_access text DEFAULT 'all'::text NOT NULL,
    exec_location text DEFAULT 'local'::text NOT NULL,
    deleted_at text,
    target_agent_id text,
    CONSTRAINT ai_providers_exec_location_check CHECK ((exec_location = ANY (ARRAY['local'::text, 'remote'::text]))),
    CONSTRAINT ai_providers_exec_type_check CHECK ((exec_type = ANY (ARRAY['cli'::text, 'api'::text]))),
    CONSTRAINT ai_providers_owner_scope_check CHECK ((owner_scope = ANY (ARRAY['system'::text, 'user'::text]))),
    CONSTRAINT ai_providers_project_access_check CHECK ((project_access = ANY (ARRAY['all'::text, 'listed'::text])))
);
--;;
CREATE TABLE ai_remote_recovery_holds (
    run_id text NOT NULL,
    group_id text,
    project_id text,
    graph_exec_id text,
    token_id text,
    held_at text NOT NULL,
    token_revoked_at text,
    resumed_at text,
    last_error text,
    updated_at text NOT NULL
);
--;;
CREATE TABLE ai_role_invocation_outputs (
    inv_id text NOT NULL,
    ai_run_id text,
    launch_no integer,
    body text,
    stderr_tail text,
    stdout_tail text,
    register_errors_json text,
    detail text,
    created_at text NOT NULL
);
--;;
CREATE TABLE ai_role_invocations (
    record_seq bigint NOT NULL,
    inv_id text NOT NULL,
    create_seq bigint NOT NULL,
    ai_run_id text,
    launch_no integer,
    hop_no integer,
    graph_exec_id text,
    origin_kind text NOT NULL,
    inv_role text,
    purpose text,
    target_group_id text,
    target_graph_run_id text,
    target_node_key text,
    target_attempt_id text,
    target_stage text,
    target_seq integer,
    target_doc_id text,
    target_doc_revision_no integer,
    target_unresolved_reason text,
    qa_item_id text,
    qa_question_id text,
    qa_asker_ai_run_id text,
    qa_asker_inv_id text,
    qa_card_class text,
    round_no integer,
    requested_ai_id text,
    role_source text,
    legacy_selected_provider_source text,
    actual_ai_id text,
    actual_ai_name text,
    provider_exec_type text,
    provider_kind text,
    provider_shell_kind text,
    provider_fingerprint character varying(64),
    requested_model_state text NOT NULL,
    requested_model_value text,
    requested_model_reason text,
    confirmed_model_state text,
    confirmed_model_values_json text,
    confirmed_model_truncated integer DEFAULT 0 NOT NULL,
    confirmed_coverage text,
    calls_total integer,
    calls_reported integer,
    calls_absent integer,
    calls_unreadable integer,
    calls_failed integer,
    bad_lines integer,
    unverifiable_reason text,
    model_capability text,
    result text NOT NULL,
    result_detail text,
    exit_code integer,
    timeout_kind text,
    model_call_failure_kind text,
    model_call_no integer,
    model_turn_no integer,
    model_http_status integer,
    run_end_reason text,
    run_stop_code text,
    link_kind text NOT NULL,
    prev_inv_id text,
    unit_kind text NOT NULL,
    unit_key_hash character varying(64) NOT NULL,
    chain_root_id text,
    started_at text,
    ended_at text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT ai_role_invocations_bad_lines_check CHECK (((bad_lines IS NULL) OR (bad_lines >= 0))),
    CONSTRAINT ai_role_invocations_calls_absent_check CHECK (((calls_absent IS NULL) OR (calls_absent >= 0))),
    CONSTRAINT ai_role_invocations_calls_failed_check CHECK (((calls_failed IS NULL) OR (calls_failed >= 0))),
    CONSTRAINT ai_role_invocations_calls_reported_check CHECK (((calls_reported IS NULL) OR (calls_reported >= 0))),
    CONSTRAINT ai_role_invocations_calls_total_check CHECK (((calls_total IS NULL) OR (calls_total >= 0))),
    CONSTRAINT ai_role_invocations_calls_unreadable_check CHECK (((calls_unreadable IS NULL) OR (calls_unreadable >= 0))),
    CONSTRAINT ai_role_invocations_check CHECK ((((ai_run_id IS NULL) AND (launch_no IS NULL) AND (result = 'admission_refused'::text)) OR ((ai_run_id IS NOT NULL) AND (launch_no IS NOT NULL) AND (result <> 'admission_refused'::text)))),
    CONSTRAINT ai_role_invocations_check1 CHECK ((((origin_kind = 'non_card'::text) AND (inv_role IS NULL) AND (purpose IS NULL) AND (target_group_id IS NULL)) OR ((origin_kind <> 'non_card'::text) AND (inv_role IS NOT NULL) AND (purpose IS NOT NULL) AND (target_group_id IS NOT NULL)))),
    CONSTRAINT ai_role_invocations_check2 CHECK (((origin_kind <> 'card_assigned'::text) OR ((target_attempt_id IS NOT NULL) AND (target_stage IS NOT NULL) AND (target_seq IS NOT NULL)))),
    CONSTRAINT ai_role_invocations_check3 CHECK ((((origin_kind = 'card_qa'::text) AND (inv_role IS NOT NULL) AND (inv_role = 'qa_response'::text) AND (qa_item_id IS NOT NULL) AND (qa_card_class IS NOT NULL)) OR ((origin_kind <> 'card_qa'::text) AND ((inv_role IS NULL) OR (inv_role <> 'qa_response'::text)) AND (qa_item_id IS NULL) AND (qa_question_id IS NULL) AND (qa_asker_ai_run_id IS NULL) AND (qa_asker_inv_id IS NULL) AND (qa_card_class IS NULL)))),
    CONSTRAINT ai_role_invocations_check4 CHECK (((result <> 'admission_refused'::text) OR ((actual_ai_id IS NULL) AND (requested_model_state = 'not_parsed'::text) AND (confirmed_model_state IS NOT NULL) AND (confirmed_model_state = 'unverifiable'::text)))),
    CONSTRAINT ai_role_invocations_check5 CHECK ((((requested_model_state = 'value'::text) AND (requested_model_value IS NOT NULL) AND (requested_model_reason IS NULL)) OR ((requested_model_state <> 'value'::text) AND (requested_model_value IS NULL) AND (requested_model_reason IS NOT NULL)))),
    CONSTRAINT ai_role_invocations_check6 CHECK ((((result = 'running'::text) AND (confirmed_model_state IS NULL) AND (confirmed_model_values_json IS NULL) AND (confirmed_model_truncated = 0) AND (confirmed_coverage IS NULL) AND (unverifiable_reason IS NULL) AND (calls_total IS NULL) AND (calls_reported IS NULL) AND (calls_absent IS NULL) AND (calls_unreadable IS NULL) AND (calls_failed IS NULL) AND (bad_lines IS NULL)) OR ((result <> 'running'::text) AND (confirmed_model_state IS NOT NULL) AND (confirmed_model_state = 'confirmed'::text) AND (confirmed_model_values_json IS NOT NULL) AND (confirmed_coverage IS NOT NULL) AND (unverifiable_reason IS NULL) AND ((confirmed_model_truncated = 0) OR (confirmed_coverage = 'partial'::text))) OR ((result <> 'running'::text) AND (confirmed_model_state IS NOT NULL) AND (confirmed_model_state = 'unverifiable'::text) AND (confirmed_model_values_json IS NULL) AND (confirmed_model_truncated = 0) AND (confirmed_coverage IS NULL) AND (unverifiable_reason IS NOT NULL) AND (TRIM(BOTH FROM unverifiable_reason) <> ''::text)))),
    CONSTRAINT ai_role_invocations_check7 CHECK ((((result = 'running'::text) AND (ended_at IS NULL)) OR ((result <> 'running'::text) AND (ended_at IS NOT NULL)))),
    CONSTRAINT ai_role_invocations_check8 CHECK ((((model_call_failure_kind IS NULL) AND (model_call_no IS NULL) AND (model_turn_no IS NULL) AND (model_http_status IS NULL)) OR ((model_call_failure_kind IS NOT NULL) AND (model_call_no IS NOT NULL) AND (model_turn_no IS NOT NULL)))),
    CONSTRAINT ai_role_invocations_confirmed_coverage_check CHECK (((confirmed_coverage IS NULL) OR (confirmed_coverage = ANY (ARRAY['full'::text, 'partial'::text])))),
    CONSTRAINT ai_role_invocations_confirmed_model_state_check CHECK (((confirmed_model_state IS NULL) OR (confirmed_model_state = ANY (ARRAY['confirmed'::text, 'unverifiable'::text])))),
    CONSTRAINT ai_role_invocations_confirmed_model_truncated_check CHECK ((confirmed_model_truncated = ANY (ARRAY[0, 1]))),
    CONSTRAINT ai_role_invocations_create_seq_check CHECK ((create_seq >= 1)),
    CONSTRAINT ai_role_invocations_hop_no_check CHECK (((hop_no IS NULL) OR (hop_no >= 1))),
    CONSTRAINT ai_role_invocations_inv_role_check CHECK (((inv_role IS NULL) OR (inv_role = ANY (ARRAY['instruction'::text, 'execution'::text, 'review'::text, 'instruction_review'::text, 'rework'::text, 'qa_response'::text])))),
    CONSTRAINT ai_role_invocations_launch_no_check CHECK (((launch_no IS NULL) OR (launch_no >= 1))),
    CONSTRAINT ai_role_invocations_origin_kind_check CHECK ((origin_kind = ANY (ARRAY['card_assigned'::text, 'card_legacy_attempt'::text, 'card_qa'::text, 'non_card'::text]))),
    CONSTRAINT ai_role_invocations_provider_exec_type_check CHECK (((provider_exec_type IS NULL) OR (provider_exec_type = ANY (ARRAY['cli'::text, 'api'::text])))),
    CONSTRAINT ai_role_invocations_provider_fingerprint_check CHECK (((provider_fingerprint IS NULL) OR ((provider_fingerprint)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT ai_role_invocations_qa_card_class_check CHECK (((qa_card_class IS NULL) OR (qa_card_class = ANY (ARRAY['qa_legacy'::text, 'qa_new'::text])))),
    CONSTRAINT ai_role_invocations_requested_model_state_check CHECK ((requested_model_state = ANY (ARRAY['value'::text, 'none'::text, 'unreadable'::text, 'not_parsed'::text]))),
    CONSTRAINT ai_role_invocations_result_check CHECK ((result = ANY (ARRAY['running'::text, 'succeeded'::text, 'admission_refused'::text, 'start_failed'::text, 'call_failed'::text, 'user_stopped'::text]))),
    CONSTRAINT ai_role_invocations_round_no_check CHECK (((round_no IS NULL) OR (round_no >= 1))),
    CONSTRAINT ai_role_invocations_unit_key_hash_check CHECK (((unit_key_hash)::text ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT ai_role_invocations_unit_kind_check CHECK ((unit_kind = ANY (ARRAY['assignment'::text, 'legacy'::text, 'qa'::text, 'run'::text])))
);
--;;
CREATE SEQUENCE ai_role_invocations_record_seq_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE ai_role_invocations_record_seq_seq OWNED BY ai_role_invocations.record_seq;
--;;
CREATE TABLE ai_role_setup_requests (
    user_id text NOT NULL,
    request_id text NOT NULL,
    flow_id text NOT NULL,
    result_json text NOT NULL,
    created_at text NOT NULL
);
--;;
CREATE TABLE ai_run_id_contract (
    singleton integer NOT NULL,
    version integer NOT NULL,
    CONSTRAINT ai_run_id_contract_singleton_check CHECK ((singleton = 1))
);
--;;
CREATE TABLE ai_run_id_counters (
    utc_date character varying(8) NOT NULL,
    serial integer NOT NULL,
    CONSTRAINT ai_run_id_counters_serial_check CHECK (((serial >= 0) AND (serial <= 999999)))
);
--;;
CREATE TABLE ai_run_owners (
    run_id character varying(32) NOT NULL,
    execution_nonce character varying(36) NOT NULL,
    project_id character varying(255) NOT NULL,
    group_id character varying(255) NOT NULL,
    started_at character varying(64) NOT NULL
);
--;;
CREATE TABLE ai_run_source_changes (
    run_id text NOT NULL,
    doc_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    start_tree text NOT NULL,
    end_tree text NOT NULL,
    run_started_at text,
    run_finished_at text,
    files_changed integer NOT NULL,
    insertions integer,
    deletions integer,
    files_json text NOT NULL,
    created_at text NOT NULL,
    run_start_seq integer,
    anchor_seq integer,
    anchor_position character varying(8),
    anchor_state character varying(16),
    CONSTRAINT ai_run_source_changes_anchor_position_check CHECK (((anchor_position IS NULL) OR ((anchor_position)::text = ANY ((ARRAY['before'::character varying, 'after'::character varying])::text[])))),
    CONSTRAINT ai_run_source_changes_anchor_state_check CHECK (((anchor_state IS NULL) OR ((anchor_state)::text = ANY ((ARRAY['reply'::character varying, 'run_start'::character varying, 'ambiguous'::character varying, 'unresolved'::character varying])::text[])))),
    CONSTRAINT ai_run_source_changes_files_changed_check CHECK ((files_changed > 0))
);
--;;
CREATE TABLE answers (
    id integer NOT NULL,
    question_item_id integer NOT NULL,
    body text NOT NULL,
    author_kind text DEFAULT 'human'::text NOT NULL,
    author_id text,
    is_accepted integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    selected_options text DEFAULT '[]'::text NOT NULL,
    author_ai_run_id text,
    author_actual_provider_id text,
    author_actual_provider_name text,
    author_requested_provider_id text,
    author_provider_source text,
    author_fallback_used smallint,
    CONSTRAINT answers_new_author_kind_check CHECK ((author_kind = ANY (ARRAY['human'::text, 'ai'::text])))
);
--;;
CREATE SEQUENCE answers_new_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE answers_new_id_seq OWNED BY answers.id;
--;;
CREATE TABLE attachment_upload_requests (
    request_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    origin text NOT NULL,
    source_doc_id text,
    target_flow_id text NOT NULL,
    target_node_key text NOT NULL,
    target_doc_id text,
    target_title text,
    ai_run_id text,
    graph_run_id text,
    token_id text,
    requested_by text,
    provider_name text,
    original_filename text NOT NULL,
    filename text NOT NULL,
    size bigint NOT NULL,
    content_type text NOT NULL,
    content_sha256 text NOT NULL,
    staging_path text NOT NULL,
    note text,
    status text NOT NULL,
    decision text,
    decided_by text,
    decided_at text,
    final_doc_id text,
    final_filename text,
    approve_phase text,
    approve_temp_name text,
    backup_path text,
    backup_expires_at text,
    error_code text,
    run_start_seq integer,
    expires_at text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT attachment_upload_requests_content_sha256_check CHECK ((length(content_sha256) = 64)),
    CONSTRAINT attachment_upload_requests_decision_check CHECK (((decision IS NULL) OR (decision = ANY (ARRAY['keep_both'::text, 'overwrite'::text])))),
    CONSTRAINT attachment_upload_requests_origin_check CHECK ((origin = ANY (ARRAY['chat'::text, 'card'::text]))),
    CONSTRAINT attachment_upload_requests_size_check CHECK ((size >= 0)),
    CONSTRAINT attachment_upload_requests_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approving'::text, 'approved'::text, 'rejected'::text, 'expired'::text, 'failed'::text])))
);
--;;
CREATE TABLE attachments (
    id integer NOT NULL,
    doc_id text NOT NULL,
    original_filename text NOT NULL,
    filename text NOT NULL,
    file_path text NOT NULL,
    size bigint NOT NULL,
    content_type text DEFAULT 'application/octet-stream'::text NOT NULL,
    content_sha256 text NOT NULL,
    uploaded_by text,
    uploaded_at text NOT NULL,
    is_legacy_migrated integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    test_evidence text,
    CONSTRAINT attachments_content_sha256_check CHECK ((length(content_sha256) = 64)),
    CONSTRAINT attachments_file_path_check CHECK ((file_path !~~ '/%'::text)),
    CONSTRAINT attachments_size_check CHECK ((size >= 0))
);
--;;
CREATE SEQUENCE attachments_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE attachments_id_seq OWNED BY attachments.id;
--;;
CREATE TABLE auth_sessions (
    session_id text NOT NULL,
    user_id text NOT NULL,
    created_at text NOT NULL,
    last_used_at text NOT NULL,
    device_label text,
    ip_display text,
    revoked_at text,
    revoke_reason text,
    CONSTRAINT auth_sessions_revoke_reason_check CHECK ((revoke_reason = ANY (ARRAY['logout'::text, 'remote'::text, 'revoke_others'::text, 'password_change'::text, 'reuse_detected'::text, 'admin'::text])))
);
--;;
CREATE TABLE backup_codes (
    id integer NOT NULL,
    user_id text NOT NULL,
    code text NOT NULL,
    used_at text,
    created_at text DEFAULT CURRENT_TIMESTAMP NOT NULL
);
--;;
CREATE SEQUENCE backup_codes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE backup_codes_id_seq OWNED BY backup_codes.id;
--;;
CREATE TABLE card_run_default_apply_flows (
    user_id text NOT NULL,
    request_id text NOT NULL,
    flow_id text NOT NULL,
    result_json text NOT NULL,
    created_at text NOT NULL
);
--;;
CREATE TABLE card_run_default_apply_requests (
    user_id text NOT NULL,
    request_id text NOT NULL,
    result_json text NOT NULL,
    created_at text NOT NULL
);
--;;
CREATE TABLE chat_ai_leases (
    doc_id text NOT NULL,
    group_id text NOT NULL,
    project_id text NOT NULL,
    run_id text NOT NULL,
    chain_id text,
    token_id text,
    action_scope text NOT NULL,
    worker_identity text,
    state text NOT NULL,
    generation integer DEFAULT 1 NOT NULL,
    acquired_at text NOT NULL,
    heartbeat_at text NOT NULL,
    expires_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE chat_card_followups (
    group_id character varying(191) NOT NULL,
    chat_doc_id character varying(191) NOT NULL,
    user_id character varying(191) NOT NULL,
    project_id character varying(191) NOT NULL,
    armed_mode character varying(16) NOT NULL,
    state character varying(16) NOT NULL,
    wakes_used integer DEFAULT 0 NOT NULL,
    armed_ai_run_id character varying(191),
    last_wake_ai_run_id character varying(191),
    armed_at character varying(64) NOT NULL,
    updated_at character varying(64) NOT NULL,
    CONSTRAINT chat_card_followups_armed_mode_check CHECK (((armed_mode)::text = ANY ((ARRAY['edit'::character varying, 'edit_once'::character varying])::text[]))),
    CONSTRAINT chat_card_followups_state_check CHECK (((state)::text = ANY ((ARRAY['armed'::character varying, 'waking'::character varying, 'done'::character varying])::text[]))),
    CONSTRAINT chat_card_followups_wakes_used_check CHECK ((wakes_used >= 0))
);
--;;
CREATE TABLE chat_card_layout_marks (
    group_id text NOT NULL,
    node_key text NOT NULL,
    user_id text,
    anchor_key text,
    x double precision NOT NULL,
    y double precision NOT NULL,
    placed_at text NOT NULL,
    sample_direction text,
    sample_gap double precision,
    moved_at text
);
--;;
CREATE TABLE chat_card_role_audit (
    audit_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    role text NOT NULL,
    before_json text,
    after_json text,
    changed integer NOT NULL,
    settings_version integer,
    token_id text,
    ai_run_id text,
    chat_doc_id text NOT NULL,
    actor_user_id text NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT chat_card_role_audit_changed_check CHECK ((changed = ANY (ARRAY[0, 1]))),
    CONSTRAINT chat_card_role_audit_role_check CHECK ((role = ANY (ARRAY['instruction'::text, 'execution'::text, 'review'::text])))
);
--;;
CREATE TABLE chat_card_setting_audit (
    audit_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    field text NOT NULL,
    before_json text,
    after_json text,
    changed integer NOT NULL,
    settings_version integer,
    token_id text,
    ai_run_id text,
    chat_doc_id text NOT NULL,
    actor_user_id text NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT chat_card_setting_audit_changed_check CHECK ((changed = ANY (ARRAY[0, 1]))),
    CONSTRAINT chat_card_setting_audit_field_check CHECK ((field = ANY (ARRAY['review_count'::text, 'restart'::text, 'time_limit_sec'::text, 'verify_max_runs'::text, 'verify_run_sec'::text, 'auto_case_timeout_sec'::text, 'ai_judge_mode'::text, 'ai_judge_run_sec'::text, 'ai_judge_runs'::text, 'review_basis'::text, 'after_review_exhausted'::text])))
);
--;;
CREATE TABLE chat_command_requests (
    request_id text NOT NULL,
    ai_run_id text NOT NULL,
    doc_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    token_id text,
    issued_to text,
    provider_name text,
    program text NOT NULL,
    args_json text NOT NULL,
    cwd_relative text NOT NULL,
    timeout_seconds integer NOT NULL,
    category text NOT NULL,
    policy text NOT NULL,
    status text NOT NULL,
    decision_source text,
    decided_by text,
    decided_at text,
    started_at text,
    finished_at text,
    duration_ms integer,
    exit_code integer,
    timed_out integer DEFAULT 0 NOT NULL,
    stdout_tail text,
    stderr_tail text,
    error_code text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    run_start_seq integer,
    anchor_seq integer,
    anchor_position character varying(8),
    anchor_state character varying(16),
    stdout_truncated integer DEFAULT 0 NOT NULL,
    stderr_truncated integer DEFAULT 0 NOT NULL,
    CONSTRAINT chat_command_requests_anchor_position_check CHECK (((anchor_position IS NULL) OR ((anchor_position)::text = ANY ((ARRAY['before'::character varying, 'after'::character varying])::text[])))),
    CONSTRAINT chat_command_requests_anchor_state_check CHECK (((anchor_state IS NULL) OR ((anchor_state)::text = ANY ((ARRAY['reply'::character varying, 'run_start'::character varying, 'ambiguous'::character varying, 'unresolved'::character varying])::text[])))),
    CONSTRAINT chat_command_requests_policy_check CHECK ((policy = ANY (ARRAY['always_approve'::text, 'user_approval'::text, 'reject'::text]))),
    CONSTRAINT chat_command_requests_status_check CHECK ((status = ANY (ARRAY['pending_approval'::text, 'approved'::text, 'rejected'::text, 'running'::text, 'succeeded'::text, 'failed'::text, 'timed_out'::text, 'cancelled'::text]))),
    CONSTRAINT chat_command_requests_stderr_truncated_check CHECK ((stderr_truncated = ANY (ARRAY[0, 1]))),
    CONSTRAINT chat_command_requests_stdout_truncated_check CHECK ((stdout_truncated = ANY (ARRAY[0, 1]))),
    CONSTRAINT chat_command_requests_timed_out_check CHECK ((timed_out = ANY (ARRAY[0, 1]))),
    CONSTRAINT chat_command_requests_timeout_seconds_check CHECK ((timeout_seconds >= 0))
);
--;;
CREATE TABLE chat_placed_cards (
    group_id text NOT NULL,
    node_key text NOT NULL,
    chat_doc_id text NOT NULL,
    token_id text,
    ai_run_id text,
    placed_by text,
    placed_at text NOT NULL
);
--;;
CREATE TABLE chat_run_observations (
    run_id text NOT NULL,
    doc_id text NOT NULL,
    group_id text NOT NULL,
    observed_during_card_run integer DEFAULT 0 NOT NULL
);
--;;
CREATE TABLE command_queue_lock (
    lock_id text NOT NULL,
    updated_at text
);
--;;
CREATE TABLE command_runs (
    run_id text NOT NULL,
    cmd_line text NOT NULL,
    source_ref text,
    host_node_key text NOT NULL,
    argv_json text NOT NULL,
    cwd text NOT NULL,
    env_ref text,
    summary text NOT NULL,
    timeout_seconds integer DEFAULT 0 NOT NULL,
    status text NOT NULL,
    cancel_requested integer DEFAULT 0 NOT NULL,
    exit_code integer,
    timed_out integer DEFAULT 0 NOT NULL,
    memory_exceeded integer DEFAULT 0 NOT NULL,
    stdout_tail text,
    stderr_tail text,
    error_code text,
    slot_id text,
    lease_owner text,
    lease_until text,
    supervisor_pid integer,
    supervisor_start_identity text,
    target_pid integer,
    target_start_identity text,
    requeue_count integer DEFAULT 0 NOT NULL,
    queue_order text NOT NULL,
    requested_by text,
    enqueued_at text NOT NULL,
    started_at text,
    finished_at text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    owner_marker text,
    process_owner_kind text,
    spawn_started_at text,
    recovery_reason text,
    ram_mb integer DEFAULT 0 NOT NULL,
    duration_ms integer,
    stdout_raw_b64 text,
    stderr_raw_b64 text,
    CONSTRAINT command_runs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'failed'::text, 'cancelled'::text])))
);
--;;
CREATE TABLE commands (
    command_id text NOT NULL,
    kind text NOT NULL,
    name text NOT NULL,
    template text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT commands_kind_check CHECK ((kind = ANY (ARRAY['system'::text, 'user'::text])))
);
--;;
CREATE TABLE commit_reflection_files (
    id integer NOT NULL,
    reflection_id integer NOT NULL,
    path text NOT NULL,
    path_b64 text NOT NULL,
    change_type text NOT NULL,
    before_sha256 text,
    before_size bigint,
    after_sha256 text,
    after_size bigint,
    is_binary integer DEFAULT 0 NOT NULL,
    CONSTRAINT commit_reflection_files_change_type_check CHECK ((change_type = ANY (ARRAY['M'::text, 'A'::text, 'D'::text])))
);
--;;
CREATE SEQUENCE commit_reflection_files_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE commit_reflection_files_id_seq OWNED BY commit_reflection_files.id;
--;;
CREATE TABLE commit_reflections (
    id integer NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    node_key text DEFAULT ''::text NOT NULL,
    commit_sha text NOT NULL,
    parent_sha text,
    commit_kind text NOT NULL,
    status text NOT NULL,
    error_code text,
    subject text,
    doc_id text,
    attempt_id text,
    file_count integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT commit_reflections_commit_kind_check CHECK ((commit_kind = ANY (ARRAY['work'::text, 'merge'::text, 'conflict_resolution'::text, 'revert'::text]))),
    CONSTRAINT commit_reflections_status_check CHECK ((status = ANY (ARRAY['recorded'::text, 'unrecorded'::text])))
);
--;;
CREATE SEQUENCE commit_reflections_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE commit_reflections_id_seq OWNED BY commit_reflections.id;
--;;
CREATE TABLE conversation_backward_page_audit (
    id bigint NOT NULL,
    doc_id text NOT NULL,
    participant_key text NOT NULL,
    actor_kind text NOT NULL,
    before_seq integer NOT NULL,
    returned_count integer NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT conversation_backward_page_audit_before_seq_check CHECK ((before_seq >= 1)),
    CONSTRAINT conversation_backward_page_audit_returned_count_check CHECK ((returned_count >= 0))
);
--;;
CREATE SEQUENCE conversation_backward_page_audit_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE conversation_backward_page_audit_id_seq OWNED BY conversation_backward_page_audit.id;
--;;
CREATE TABLE conversation_docs (
    doc_id text NOT NULL,
    migration_state text DEFAULT 'pending'::text NOT NULL,
    intro text,
    failure_reason text,
    turns_migrated integer DEFAULT 0 NOT NULL,
    lock_owner text,
    lock_acquired_at text,
    migrated_at text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT conversation_docs_migration_state_check CHECK ((migration_state = ANY (ARRAY['pending'::text, 'in_progress'::text, 'migrated'::text, 'failed'::text]))),
    CONSTRAINT conversation_docs_turns_migrated_check CHECK ((turns_migrated >= 0))
);
--;;
CREATE TABLE conversation_participants (
    id integer NOT NULL,
    doc_id text NOT NULL,
    participant_key text NOT NULL,
    kind text NOT NULL,
    display_name text,
    first_seen_seq integer DEFAULT 0 NOT NULL,
    last_read_seq integer DEFAULT 0 NOT NULL,
    last_viewed_seq integer DEFAULT 0 NOT NULL,
    last_written_seq integer DEFAULT 0 NOT NULL,
    last_seen_at text NOT NULL,
    CONSTRAINT conversation_participants_check CHECK ((last_viewed_seq <= last_read_seq)),
    CONSTRAINT conversation_participants_first_seen_seq_check CHECK ((first_seen_seq >= 0)),
    CONSTRAINT conversation_participants_kind_check CHECK ((kind = ANY (ARRAY['user'::text, 'ai'::text]))),
    CONSTRAINT conversation_participants_last_read_seq_check CHECK ((last_read_seq >= 0)),
    CONSTRAINT conversation_participants_last_viewed_seq_check CHECK ((last_viewed_seq >= 0)),
    CONSTRAINT conversation_participants_last_written_seq_check CHECK ((last_written_seq >= 0))
);
--;;
CREATE SEQUENCE conversation_participants_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE conversation_participants_id_seq OWNED BY conversation_participants.id;
--;;
CREATE TABLE conversation_turns (
    id integer NOT NULL,
    doc_id text NOT NULL,
    seq integer NOT NULL,
    speaker text NOT NULL,
    participant_key text NOT NULL,
    display_name text,
    locale text,
    body text NOT NULL,
    body_hash text NOT NULL,
    based_on_seq integer DEFAULT 0 NOT NULL,
    stale_since_seq integer,
    source_run_id text,
    idempotency_key text NOT NULL,
    idempotency_hash text NOT NULL,
    created_at text NOT NULL,
    message_version integer DEFAULT 1 NOT NULL,
    edited_at character varying(40),
    deleted_at character varying(40),
    audio_id character varying(64),
    CONSTRAINT conversation_turns_based_on_seq_check CHECK ((based_on_seq >= 0)),
    CONSTRAINT conversation_turns_body_hash_check CHECK ((length(body_hash) = 64)),
    CONSTRAINT conversation_turns_idempotency_hash_check CHECK ((length(idempotency_hash) = 64)),
    CONSTRAINT conversation_turns_locale_check CHECK (((locale IS NULL) OR (locale = ANY (ARRAY['ko'::text, 'en'::text, 'ja'::text])))),
    CONSTRAINT conversation_turns_seq_check CHECK ((seq >= 1)),
    CONSTRAINT conversation_turns_speaker_check CHECK ((speaker = ANY (ARRAY['user'::text, 'ai'::text]))),
    CONSTRAINT conversation_turns_stale_since_seq_check CHECK (((stale_since_seq IS NULL) OR (stale_since_seq >= 1)))
);
--;;
CREATE SEQUENCE conversation_turns_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE conversation_turns_id_seq OWNED BY conversation_turns.id;
--;;
CREATE TABLE document_mention_copies (
    user_id text NOT NULL,
    doc_id text NOT NULL,
    mention_kind text NOT NULL,
    copied_at text DEFAULT CURRENT_TIMESTAMP NOT NULL
);
--;;
CREATE TABLE document_review_round_claims (
    review_run_id text NOT NULL,
    doc_id text NOT NULL,
    revision_no integer NOT NULL,
    token_id text,
    claimed_at text NOT NULL,
    created_at text NOT NULL
);
--;;
CREATE TABLE document_reviews (
    id integer NOT NULL,
    doc_id text NOT NULL,
    revision_no integer DEFAULT 0 NOT NULL,
    reviewer_id text NOT NULL,
    verdict text DEFAULT 'issues'::text NOT NULL,
    findings text DEFAULT '[]'::text NOT NULL,
    comment text,
    reviewed_at text NOT NULL,
    created_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    review_run_id text,
    requested_provider_id text,
    actual_provider_id text,
    actual_provider_name text,
    provider_source text,
    attempt_no integer,
    fallback_used boolean,
    review_intent text,
    superseded_review_id integer,
    CONSTRAINT document_reviews_review_intent_check CHECK ((review_intent = ANY (ARRAY['normal'::text, 'rerun'::text]))),
    CONSTRAINT document_reviews_verdict_check CHECK ((verdict = ANY (ARRAY['pass'::text, 'issues'::text, 'hold'::text])))
);
--;;
CREATE SEQUENCE document_reviews_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE document_reviews_id_seq OWNED BY document_reviews.id;
--;;
CREATE TABLE document_revisions (
    id integer NOT NULL,
    doc_id text NOT NULL,
    revision_no integer NOT NULL,
    backup_path text NOT NULL,
    edit_reason text NOT NULL,
    linked_doc_id text,
    created_by text NOT NULL,
    created_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT document_revisions_edit_reason_check CHECK ((edit_reason = ANY (ARRAY['rejected'::text, 'qna_followup'::text, 'user_comment'::text, 'worker_self'::text])))
);
--;;
CREATE SEQUENCE document_revisions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE document_revisions_id_seq OWNED BY document_revisions.id;
--;;
CREATE TABLE document_type_descriptions (
    document_type_id integer NOT NULL,
    locale text NOT NULL,
    description text NOT NULL
);
--;;
CREATE TABLE document_type_names (
    document_type_id integer NOT NULL,
    locale text NOT NULL,
    type_name text NOT NULL
);
--;;
CREATE TABLE document_type_template_contents (
    template_id integer NOT NULL,
    locale text NOT NULL,
    content text NOT NULL,
    updated_by text,
    updated_at text NOT NULL
);
--;;
CREATE TABLE document_type_templates (
    id integer NOT NULL,
    project_id text,
    type_code text NOT NULL,
    template_path text,
    is_active integer DEFAULT 1 NOT NULL,
    uploaded_by text,
    uploaded_at text NOT NULL
);
--;;
CREATE SEQUENCE document_type_templates__new_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE document_type_templates__new_id_seq OWNED BY document_type_templates.id;
--;;
CREATE TABLE document_types (
    id integer NOT NULL,
    project_id text,
    type_code text NOT NULL,
    series text NOT NULL,
    is_system integer DEFAULT 0 NOT NULL,
    is_active integer DEFAULT 1 NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    color text,
    description text,
    type_name text,
    CONSTRAINT document_types_new_series_check1 CHECK ((series = ANY (ARRAY['general'::text, 'instruction'::text, 'design'::text, 'work'::text, 'action'::text])))
);
--;;
CREATE SEQUENCE document_types_new_id_seq1
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE document_types_new_id_seq1 OWNED BY document_types.id;
--;;
CREATE TABLE documents (
    id integer NOT NULL,
    doc_id text NOT NULL,
    project_id text NOT NULL,
    module text DEFAULT '__ALL__'::text NOT NULL,
    group_id text,
    sub_group_id text,
    type_code text NOT NULL,
    seq integer NOT NULL,
    title text NOT NULL,
    file_path text,
    filename text,
    status text DEFAULT 'draft'::text NOT NULL,
    owner_id text,
    priority text,
    due_date text,
    direction text,
    review_required integer DEFAULT 0 NOT NULL,
    tv_type text,
    pass_criteria text DEFAULT 'all'::text,
    worker_tier text,
    target_id text,
    triggered_by text,
    superseded_by text,
    previous_tv text,
    previous_t text,
    previous_ds text,
    created_at text NOT NULL,
    meta text,
    updated_at text NOT NULL,
    workflow_steps text,
    revision_no integer DEFAULT 0 NOT NULL,
    doc_review_status text,
    rejection_reason text,
    branch text DEFAULT 'main'::text NOT NULL,
    rejection_history text DEFAULT '[]'::text NOT NULL,
    commit_message text,
    origin_provider_name character varying(191) DEFAULT NULL::character varying,
    origin_ai_run_id text,
    CONSTRAINT documents_new_doc_review_status_check CHECK ((doc_review_status = ANY (ARRAY['pending_review'::text, 'approved'::text, 'rejected'::text, 'revised'::text, 'wf_in_progress'::text, 'wf_done'::text]))),
    CONSTRAINT documents_new_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'open'::text, 'in_review'::text, 'approved'::text, 'rejected'::text, 'cancelled'::text, 'closed'::text, 'archived'::text, 'answered'::text])))
);
--;;
CREATE SEQUENCE documents_new_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE documents_new_id_seq OWNED BY documents.id;
--;;
CREATE TABLE engine_recipes (
    id bigint NOT NULL,
    engine text NOT NULL,
    label text DEFAULT ''::text NOT NULL,
    setup text NOT NULL,
    run_example text DEFAULT ''::text NOT NULL,
    notes text DEFAULT ''::text NOT NULL,
    origin text DEFAULT 'worker'::text NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    last_success_run_id text,
    last_success_at text,
    updated_by text DEFAULT ''::text NOT NULL,
    created_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT engine_recipes_origin_check CHECK ((origin = ANY (ARRAY['seed'::text, 'auto'::text, 'worker'::text]))),
    CONSTRAINT engine_recipes_status_check CHECK ((status = ANY (ARRAY['active'::text, 'suppressed'::text])))
);
--;;
CREATE SEQUENCE engine_recipes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE engine_recipes_id_seq OWNED BY engine_recipes.id;
--;;
CREATE TABLE env_variables (
    var_id text NOT NULL,
    kind text NOT NULL,
    name text NOT NULL,
    value text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    is_secret integer DEFAULT 0 NOT NULL,
    CONSTRAINT env_variables_kind_check CHECK ((kind = ANY (ARRAY['system'::text, 'user'::text])))
);
--;;
CREATE TABLE events (
    event_id integer NOT NULL,
    doc_id text NOT NULL,
    event_type text NOT NULL,
    actor_user_id text,
    memo_file text,
    file_hash text,
    reason text,
    related_doc_id text,
    related_target_id text,
    note text,
    created_at text NOT NULL
);
--;;
CREATE SEQUENCE events_event_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE events_event_id_seq OWNED BY events.event_id;
--;;
CREATE TABLE evidence_delete_bulk_runs (
    bulk_id text NOT NULL,
    source_doc_id text NOT NULL,
    block_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    decision text NOT NULL,
    state text NOT NULL,
    total integer DEFAULT 0 NOT NULL,
    processed integer DEFAULT 0 NOT NULL,
    done integer DEFAULT 0 NOT NULL,
    skipped integer DEFAULT 0 NOT NULL,
    failed integer DEFAULT 0 NOT NULL,
    started_at text NOT NULL,
    finished_at text,
    heartbeat_at text NOT NULL,
    CONSTRAINT evidence_delete_bulk_runs_decision_check CHECK ((decision = ANY (ARRAY['delete'::text, 'reject'::text]))),
    CONSTRAINT evidence_delete_bulk_runs_state_check CHECK ((state = ANY (ARRAY['running'::text, 'finished'::text])))
);
--;;
CREATE TABLE evidence_delete_claims (
    request_id text NOT NULL,
    owner text NOT NULL,
    heartbeat_at text NOT NULL
);
--;;
CREATE TABLE evidence_delete_requests (
    request_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    source_doc_id text,
    ai_run_id text,
    token_id text,
    requested_by text,
    provider_name text,
    run_start_seq integer,
    note text,
    ts_doc_id text NOT NULL,
    card_name text,
    case_id text,
    attempt integer,
    kind text,
    evidence_key text NOT NULL,
    filename text,
    size bigint DEFAULT 0 NOT NULL,
    content_type text,
    content_sha256 text,
    status text NOT NULL,
    pending_slot text,
    result_code text,
    decided_by text,
    decided_at text,
    expires_at text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT evidence_delete_requests_size_check CHECK ((size >= 0)),
    CONSTRAINT evidence_delete_requests_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'deleting'::text, 'deleted'::text, 'skipped'::text, 'rejected'::text, 'expired'::text, 'failed'::text])))
);
--;;
CREATE TABLE gate_archive_checkpoints (
    archive_id text NOT NULL,
    decision_id text NOT NULL,
    group_id text NOT NULL,
    run_id text NOT NULL,
    node_key text NOT NULL,
    attempt_id text NOT NULL,
    source_sha text NOT NULL,
    applied_sha text,
    ref_name text NOT NULL,
    applied_ref text,
    restore_info text,
    preserved_at text NOT NULL,
    last_restored_at text
);
--;;
CREATE TABLE gate_cleanup_records (
    cleanup_id text NOT NULL,
    group_id text NOT NULL,
    run_id text,
    job_id text,
    branch_name text,
    end_head_sha text NOT NULL,
    basis_kind text,
    basis_ref text,
    basis_sha text,
    reachable integer,
    keep_requested integer DEFAULT 0 NOT NULL,
    result text NOT NULL,
    result_reason text,
    evidence_json text,
    created_at text NOT NULL,
    CONSTRAINT gate_cleanup_records_basis_kind_check CHECK (((basis_kind IS NULL) OR (basis_kind = ANY (ARRAY['archive_checkpoint'::text, 'recovery_ref'::text, 'merged_target'::text])))),
    CONSTRAINT gate_cleanup_records_keep_requested_check CHECK ((keep_requested = ANY (ARRAY[0, 1]))),
    CONSTRAINT gate_cleanup_records_reachable_check CHECK (((reachable IS NULL) OR (reachable = ANY (ARRAY[0, 1])))),
    CONSTRAINT gate_cleanup_records_result_check CHECK ((result = ANY (ARRAY['deleted'::text, 'retained'::text, 'retained_uncovered_head'::text, 'failed'::text])))
);
--;;
CREATE TABLE gate_data_migrations (
    name text NOT NULL,
    applied_at text NOT NULL
);
--;;
CREATE TABLE gate_decision_effects (
    decision_id text NOT NULL,
    phase text NOT NULL,
    status text NOT NULL,
    target_ref text,
    sha_before text,
    sha_after text,
    evidence_json text,
    archive_id text,
    error_code text,
    recovery_state text DEFAULT 'none'::text NOT NULL,
    recovery_ref text,
    attempt_count integer DEFAULT 0 NOT NULL,
    evidence_version integer DEFAULT 1 NOT NULL,
    reviewed_evidence_version integer,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT gate_decision_effects_attempt_count_check CHECK ((attempt_count >= 0)),
    CONSTRAINT gate_decision_effects_evidence_version_check CHECK ((evidence_version >= 1)),
    CONSTRAINT gate_decision_effects_recovery_state_check CHECK ((recovery_state = ANY (ARRAY['none'::text, 'required'::text, 'confirmed'::text, 'unknown'::text, 'abandoned'::text]))),
    CONSTRAINT gate_decision_effects_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'succeeded'::text, 'failed'::text, 'unknown'::text, 'skipped'::text])))
);
--;;
CREATE TABLE gate_decision_requests (
    decision_id text NOT NULL,
    actor_user_id text NOT NULL,
    action text NOT NULL,
    request_id text NOT NULL,
    request_fingerprint character(64) NOT NULL,
    http_status integer NOT NULL,
    response_json text,
    created_at text NOT NULL,
    CONSTRAINT gate_decision_requests_action_check CHECK ((action = ANY (ARRAY['retry'::text, 'cancel'::text, 'resolve'::text])))
);
--;;
CREATE TABLE gate_decisions (
    decision_id text NOT NULL,
    group_id text NOT NULL,
    run_id text NOT NULL,
    node_key text NOT NULL,
    attempt_id text NOT NULL,
    valid_attempt_key text,
    revision_no integer NOT NULL,
    policy_version text,
    actor_user_id text NOT NULL,
    request_id text NOT NULL,
    request_fingerprint character(64) NOT NULL,
    decision text NOT NULL,
    decision_comment text,
    status text NOT NULL,
    decision_version integer DEFAULT 1 NOT NULL,
    settings_version integer,
    settings_json text,
    frozen_sha text,
    input_attempt_ref text,
    target_remote text,
    target_branch text,
    target_sha text,
    job_id text,
    previous_decision_id text,
    superseded_by_decision_id text,
    time_machine_ref text,
    last_error_code text,
    close_kind text,
    closed_by text,
    close_reason text,
    closed_at text,
    recovery_reset_required integer DEFAULT 0 NOT NULL,
    accepted_at text NOT NULL,
    completed_at text,
    updated_at text NOT NULL,
    accept_wake integer DEFAULT 0 NOT NULL,
    accept_event_seq bigint,
    CONSTRAINT gate_decisions_accept_wake_check CHECK ((accept_wake = ANY (ARRAY[0, 1]))),
    CONSTRAINT gate_decisions_check CHECK ((((status = 'canceled'::text) AND (valid_attempt_key IS NULL)) OR ((status <> 'canceled'::text) AND (valid_attempt_key IS NOT NULL) AND (valid_attempt_key = attempt_id)))),
    CONSTRAINT gate_decisions_check1 CHECK (((close_kind IS NULL) OR (status = ANY (ARRAY['succeeded'::text, 'abandoned'::text])))),
    CONSTRAINT gate_decisions_check2 CHECK (((recovery_reset_required = 0) OR (status = 'abandoned'::text))),
    CONSTRAINT gate_decisions_close_kind_check CHECK (((close_kind IS NULL) OR (close_kind = ANY (ARRAY['effects_confirmed'::text, 'abandon'::text])))),
    CONSTRAINT gate_decisions_decision_check CHECK ((decision = ANY (ARRAY['confirm'::text, 'reject'::text]))),
    CONSTRAINT gate_decisions_decision_version_check CHECK ((decision_version >= 1)),
    CONSTRAINT gate_decisions_recovery_reset_required_check CHECK ((recovery_reset_required = ANY (ARRAY[0, 1]))),
    CONSTRAINT gate_decisions_status_check CHECK ((status = ANY (ARRAY['accepted'::text, 'failed'::text, 'recovery_required'::text, 'succeeded'::text, 'rejected'::text, 'canceled'::text, 'abandoned'::text])))
);
--;;
CREATE TABLE git_merge_request_binding (
    kind character varying(16) NOT NULL,
    request_id character varying(128) NOT NULL,
    binding_digest character varying(64) NOT NULL,
    merge_id bigint NOT NULL,
    group_id character varying(255),
    created_at character varying(40) NOT NULL
);
--;;
CREATE TABLE git_merge_session (
    merge_id integer NOT NULL,
    group_id text,
    status text DEFAULT 'open'::text NOT NULL,
    created_at text NOT NULL,
    closed_at text,
    touched_at text,
    finalize_action text,
    kind text,
    context text,
    owner_type text,
    project_id text,
    CONSTRAINT git_merge_session_status_check CHECK ((status = ANY (ARRAY['open'::text, 'done'::text, 'aborted'::text])))
);
--;;
CREATE TABLE git_merge_session_claim (
    merge_id integer NOT NULL,
    claim_token character varying(64),
    owner_instance_id character varying(37),
    purpose character varying(32),
    claimed_at character varying(40),
    lease_until character varying(40),
    last_owner_instance_id character varying(37),
    last_purpose character varying(32),
    last_outcome character varying(128),
    last_released_at character varying(40)
);
--;;
CREATE TABLE git_merge_session_file (
    merge_id integer NOT NULL,
    path text NOT NULL,
    resolved integer DEFAULT 0 NOT NULL,
    resolved_at text,
    CONSTRAINT git_merge_session_file_resolved_check CHECK ((resolved = ANY (ARRAY[0, 1])))
);
--;;
CREATE SEQUENCE git_merge_session_merge_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE git_merge_session_merge_id_seq OWNED BY git_merge_session.merge_id;
--;;
CREATE TABLE git_project_lock (
    project_id text NOT NULL,
    holder text NOT NULL,
    acquired_at text NOT NULL,
    owner_instance_id character varying(37)
);
--;;
CREATE TABLE git_resolution_checkpoint (
    checkpoint_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    source_merge_id bigint NOT NULL,
    target_branch text NOT NULL,
    source_branch text NOT NULL,
    base_head character varying(64) NOT NULL,
    merge_head character varying(64) NOT NULL,
    expected_remote_head character varying(64),
    resolved_paths text NOT NULL,
    conflict_origins text NOT NULL,
    provenance text NOT NULL,
    state character varying(16) NOT NULL,
    replay_merge_id bigint,
    replay_result text,
    created_at character varying(40) NOT NULL,
    updated_at character varying(40) NOT NULL,
    CONSTRAINT git_resolution_checkpoint_state_check CHECK (((state)::text = ANY ((ARRAY['active'::character varying, 'consumed'::character varying, 'invalidated'::character varying])::text[])))
);
--;;
CREATE TABLE git_terminal_cleanup_snapshots (
    project_id character varying(128) NOT NULL,
    last_run_at character varying(64) NOT NULL,
    last_run_status character varying(16) NOT NULL,
    last_cleaned_count integer DEFAULT 0 NOT NULL,
    pending_json text DEFAULT '[]'::text NOT NULL,
    CONSTRAINT git_terminal_cleanup_snapshots_last_run_status_check CHECK (((last_run_status)::text = ANY ((ARRAY['ok'::character varying, 'partial'::character varying, 'failed'::character varying])::text[])))
);
--;;
CREATE TABLE graph_assignments (
    group_id text NOT NULL,
    assigned_revision_no integer NOT NULL,
    assigned_at text NOT NULL,
    assigned_by text,
    CONSTRAINT graph_assignments_assigned_revision_no_check CHECK ((assigned_revision_no >= 1))
);
--;;
CREATE TABLE graph_attempt_report_baselines (
    attempt_id text NOT NULL,
    run_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    doc_id text,
    revision_no integer,
    body_sha256 text,
    body_event_id integer,
    carried_from text,
    recorded_at text NOT NULL
);
--;;
CREATE TABLE graph_attempt_runs (
    exec_id text NOT NULL,
    attempt_id text NOT NULL,
    run_id text NOT NULL,
    kind text NOT NULL,
    status text NOT NULL,
    lease_token text,
    lease_expires_at text,
    ai_run_id text,
    cancel_requested_at text,
    created_at text NOT NULL,
    ended_at text,
    lease_touch_seq integer DEFAULT 0 NOT NULL,
    request_json text NOT NULL,
    assignment_stage text,
    assignment_seq integer
);
--;;
CREATE TABLE graph_card_completion_decisions (
    completion_id character varying(160) NOT NULL,
    decision_id character varying(160) NOT NULL
);
--;;
CREATE TABLE graph_card_completion_meta (
    meta_key text NOT NULL,
    meta_value text NOT NULL
);
--;;
CREATE TABLE graph_card_completions (
    completion_id text NOT NULL,
    run_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    attempt_id text NOT NULL,
    result_doc_id text NOT NULL,
    generation integer DEFAULT 0 NOT NULL,
    revision_no integer,
    cause text NOT NULL,
    actor_kind text NOT NULL,
    actor_id text,
    requested_by text,
    verdict_id text,
    status text NOT NULL,
    status_reason text,
    created_at text NOT NULL,
    applied_at text,
    applied_event_seq integer,
    status_changed_at text
);
--;;
CREATE TABLE graph_card_counters (
    group_id text NOT NULL,
    next_card_no integer DEFAULT 1 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT graph_card_counters_next_card_no_check CHECK ((next_card_no >= 1))
);
--;;
CREATE TABLE graph_card_numbers (
    group_id text NOT NULL,
    node_key text NOT NULL,
    card_no integer NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT graph_card_numbers_card_no_check CHECK ((card_no >= 1))
);
--;;
CREATE TABLE graph_document_decision_requests (
    request_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    request_key text NOT NULL,
    request_hash text NOT NULL,
    decision_version integer NOT NULL,
    actor_id text NOT NULL,
    context_json text NOT NULL,
    result_json text NOT NULL,
    created_at text NOT NULL
);
--;;
CREATE TABLE graph_document_decisions (
    decision_id text NOT NULL,
    request_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    slot text NOT NULL,
    doc_id text NOT NULL,
    revision_no integer NOT NULL,
    document_mark_json text NOT NULL,
    decision_version integer NOT NULL,
    action text NOT NULL,
    before_state text,
    after_state text NOT NULL,
    actor_kind text NOT NULL,
    actor_id text NOT NULL,
    cause text NOT NULL,
    reason text,
    request_key text NOT NULL,
    cascade_from text,
    created_at text NOT NULL
);
--;;
CREATE TABLE graph_document_recovery_items (
    operation_id character varying(64) NOT NULL,
    group_id character varying(255) NOT NULL,
    node_key character varying(128) NOT NULL,
    generation integer NOT NULL,
    item_kind character varying(32) NOT NULL,
    item_id character varying(255) NOT NULL,
    disposition character varying(32) NOT NULL,
    detail_json text NOT NULL,
    created_at character varying(40) NOT NULL
);
--;;
CREATE TABLE graph_draft_edges (
    group_id text NOT NULL,
    edge_id text NOT NULL,
    ordinal integer NOT NULL,
    source_node_key text NOT NULL,
    target_node_key text NOT NULL,
    condition_json text,
    CONSTRAINT graph_draft_edges_ordinal_check CHECK ((ordinal >= 0))
);
--;;
CREATE TABLE graph_draft_nodes (
    group_id text NOT NULL,
    node_key text NOT NULL,
    ordinal integer NOT NULL,
    node_type text NOT NULL,
    doc_type text,
    palette_item_id text,
    label text NOT NULL,
    assignee_kind text,
    assignee_user_id text,
    assignee_provider_id text,
    CONSTRAINT graph_draft_nodes_assignee_kind_check CHECK (((assignee_kind IS NULL) OR (assignee_kind = ANY (ARRAY['human'::text, 'ai'::text])))),
    CONSTRAINT graph_draft_nodes_check CHECK ((((node_type = 'document'::text) AND (doc_type IS NOT NULL)) OR ((node_type <> 'document'::text) AND (doc_type IS NULL)))),
    CONSTRAINT graph_draft_nodes_check1 CHECK ((((assignee_kind IS NULL) AND (assignee_user_id IS NULL) AND (assignee_provider_id IS NULL)) OR ((assignee_kind = 'human'::text) AND (assignee_user_id IS NOT NULL)) OR ((assignee_kind = 'ai'::text) AND (assignee_provider_id IS NOT NULL)))),
    CONSTRAINT graph_draft_nodes_node_type_check CHECK ((node_type = ANY (ARRAY['document'::text, 'gate'::text, 'custom'::text, 'exec'::text, 'join'::text]))),
    CONSTRAINT graph_draft_nodes_ordinal_check CHECK ((ordinal >= 0))
);
--;;
CREATE TABLE graph_drafts (
    group_id text NOT NULL,
    draft_version integer NOT NULL,
    base_revision_no integer,
    created_at text NOT NULL,
    created_by text,
    updated_at text NOT NULL,
    updated_by text,
    CONSTRAINT graph_drafts_base_revision_no_check CHECK (((base_revision_no IS NULL) OR (base_revision_no >= 1))),
    CONSTRAINT graph_drafts_draft_version_check CHECK ((draft_version >= 1))
);
--;;
CREATE TABLE graph_flow_guards (
    group_id text NOT NULL,
    guard_seq integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT graph_flow_guards_guard_seq_check CHECK ((guard_seq >= 0))
);
--;;
CREATE TABLE graph_identity_records (
    group_id text NOT NULL,
    sequence_tag text,
    recorded_at text NOT NULL,
    recorded_by text
);
--;;
CREATE TABLE graph_identity_rows (
    group_id text NOT NULL,
    node_key text NOT NULL,
    identity_source text NOT NULL,
    item_id integer NOT NULL,
    item_seq integer NOT NULL,
    item_type text NOT NULL,
    label text NOT NULL,
    sort_order integer NOT NULL,
    source_wp_card_id text,
    result_doc_id text,
    is_protected integer DEFAULT 0 NOT NULL,
    CONSTRAINT graph_identity_rows_check CHECK (((identity_source <> 'document'::text) OR (result_doc_id IS NOT NULL))),
    CONSTRAINT graph_identity_rows_identity_source_check CHECK ((identity_source = ANY (ARRAY['document'::text, 'sequence_row'::text, 'sequence_slot'::text]))),
    CONSTRAINT graph_identity_rows_is_protected_check CHECK ((is_protected = ANY (ARRAY[0, 1])))
);
--;;
CREATE TABLE graph_layout_undo (
    undo_id text NOT NULL,
    group_id text NOT NULL,
    user_id text,
    positions text NOT NULL,
    created_at text NOT NULL,
    used_at text
);
--;;
CREATE TABLE graph_line_edge_order (
    group_id text NOT NULL,
    edge_id text NOT NULL,
    seq integer NOT NULL,
    CONSTRAINT graph_line_edge_order_seq_check CHECK ((seq >= 1))
);
--;;
CREATE TABLE graph_line_mainlines (
    group_id text NOT NULL,
    source_node_key text NOT NULL,
    target_node_key text NOT NULL,
    updated_at text NOT NULL,
    updated_by text
);
--;;
CREATE TABLE graph_line_pins (
    group_id text NOT NULL,
    line_no integer NOT NULL,
    head_node_key text NOT NULL,
    pinned_at text NOT NULL,
    CONSTRAINT graph_line_pins_line_no_check CHECK ((line_no >= 1))
);
--;;
CREATE TABLE graph_merge_auto_resolve (
    merge_id bigint NOT NULL,
    attempt_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    run_id text NOT NULL,
    state character varying(32) NOT NULL,
    payload text NOT NULL,
    version integer DEFAULT 0 NOT NULL,
    owner character varying(64),
    claim_until bigint DEFAULT 0 NOT NULL
);
--;;
CREATE TABLE graph_node_attempts (
    attempt_id text NOT NULL,
    run_id text NOT NULL,
    node_key text NOT NULL,
    revision_no integer NOT NULL,
    status text NOT NULL,
    active_node_key text,
    invalidated_reason text,
    input_commit text,
    created_at text NOT NULL,
    ended_at text,
    result_commit text,
    integration_status text,
    integration_reason text,
    integrated_commit text,
    input_source text,
    input_attempt_ids text,
    CONSTRAINT graph_node_attempts_check CHECK (((active_node_key IS NULL) OR (active_node_key = node_key)))
);
--;;
CREATE TABLE graph_node_command_runs (
    command_run_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    run_no integer NOT NULL,
    graph_run_id text,
    trigger_kind text NOT NULL,
    status text NOT NULL,
    total integer NOT NULL,
    succeeded integer NOT NULL,
    stopped_at integer,
    requested_by text,
    started_at text NOT NULL,
    finished_at text,
    results_json text NOT NULL
);
--;;
CREATE TABLE graph_node_commands (
    group_id text NOT NULL,
    node_key text NOT NULL,
    commands_json text NOT NULL,
    version integer NOT NULL,
    updated_at text NOT NULL,
    updated_by text
);
--;;
CREATE TABLE graph_node_documents (
    group_id text NOT NULL,
    node_key text NOT NULL,
    slot text NOT NULL,
    doc_type text NOT NULL,
    doc_id text NOT NULL,
    owned integer DEFAULT 1 NOT NULL,
    ordinal integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    created_by text,
    CONSTRAINT graph_node_documents_owned_check CHECK ((owned = ANY (ARRAY[0, 1]))),
    CONSTRAINT graph_node_documents_slot_check CHECK ((slot = ANY (ARRAY['requirement'::text, 'delegation'::text, 'plan'::text, 'deploy'::text, 'instruction'::text, 'brief'::text, 'scenario'::text, 'report'::text])))
);
--;;
CREATE TABLE graph_node_memos (
    memo_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    title text NOT NULL,
    body text DEFAULT ''::text NOT NULL,
    ai_ref integer DEFAULT 0 NOT NULL,
    created_by text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    updated_by text,
    CONSTRAINT graph_node_memos_ai_ref_check CHECK ((ai_ref = ANY (ARRAY[0, 1])))
);
--;;
CREATE TABLE graph_node_positions (
    group_id text NOT NULL,
    node_key text NOT NULL,
    x double precision NOT NULL,
    y double precision NOT NULL,
    updated_at text NOT NULL,
    updated_by text
);
--;;
CREATE TABLE graph_node_role_init (
    group_id text NOT NULL,
    node_key text NOT NULL,
    state text NOT NULL,
    creator_id text,
    created_at text NOT NULL,
    initialized_at text,
    CONSTRAINT graph_node_role_init_check CHECK ((((state = 'pending_init'::text) AND (initialized_at IS NULL)) OR ((state = 'initialized'::text) AND (initialized_at IS NOT NULL)))),
    CONSTRAINT graph_node_role_init_state_check CHECK ((state = ANY (ARRAY['pending_init'::text, 'initialized'::text])))
);
--;;
CREATE TABLE graph_node_role_slots (
    group_id text NOT NULL,
    node_key text NOT NULL,
    role text NOT NULL,
    kind text NOT NULL,
    provider_id text,
    provider_name text,
    source text NOT NULL,
    set_by text,
    set_at text NOT NULL,
    CONSTRAINT graph_node_role_slots_check CHECK ((((kind = 'assigned'::text) AND (provider_id IS NOT NULL) AND (TRIM(BOTH FROM provider_id) <> ''::text)) OR ((kind = 'not_used'::text) AND (provider_id IS NULL) AND (provider_name IS NULL)))),
    CONSTRAINT graph_node_role_slots_kind_check CHECK ((kind = ANY (ARRAY['assigned'::text, 'not_used'::text]))),
    CONSTRAINT graph_node_role_slots_role_check CHECK ((role = ANY (ARRAY['instruction'::text, 'execution'::text, 'review'::text]))),
    CONSTRAINT graph_node_role_slots_setter_check CHECK ((((source = 'pending_fill'::text) AND (set_by IS NULL)) OR ((source <> 'pending_fill'::text) AND (set_by IS NOT NULL)))),
    CONSTRAINT graph_node_role_slots_source_check CHECK ((source = ANY (ARRAY['creation_copy'::text, 'wp_plan'::text, 'pending_fill'::text, 'card_explicit'::text, 'first_setup'::text])))
);
--;;
CREATE TABLE graph_node_runs (
    run_id text NOT NULL,
    node_key text NOT NULL,
    status text NOT NULL,
    result_doc_id text,
    root_bound integer DEFAULT 0 NOT NULL,
    opened_at text,
    finished_at text,
    dispatch_token_issued integer,
    dispatch_issued_to text,
    dispatch_mention_id text,
    dispatch_error_code text,
    updated_at text NOT NULL,
    stage text,
    instruction_doc_id text,
    result_event_floor bigint,
    CONSTRAINT graph_node_runs_check CHECK (((dispatch_token_issued IS NOT NULL) OR ((dispatch_issued_to IS NULL) AND (dispatch_mention_id IS NULL) AND (dispatch_error_code IS NULL)))),
    CONSTRAINT graph_node_runs_dispatch_token_issued_check CHECK (((dispatch_token_issued IS NULL) OR (dispatch_token_issued = ANY (ARRAY[0, 1])))),
    CONSTRAINT graph_node_runs_root_bound_check CHECK ((root_bound = ANY (ARRAY[0, 1])))
);
--;;
CREATE TABLE graph_node_settings (
    group_id text NOT NULL,
    node_key text NOT NULL,
    field text NOT NULL,
    value_json text NOT NULL,
    updated_at text NOT NULL,
    updated_by text,
    value_source text,
    CONSTRAINT graph_node_settings_value_source_check CHECK ((value_source = ANY (ARRAY['default'::text, 'card'::text])))
);
--;;
CREATE TABLE graph_node_settings_version (
    group_id text NOT NULL,
    node_key text NOT NULL,
    version integer DEFAULT 0 NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT graph_node_settings_version_version_check CHECK ((version >= 0))
);
--;;
CREATE TABLE graph_node_title_states (
    group_id text NOT NULL,
    node_key text NOT NULL,
    title text,
    title_source text DEFAULT 'none'::text NOT NULL,
    human_edited integer DEFAULT 0 NOT NULL,
    opportunity_state text DEFAULT 'unused'::text NOT NULL,
    close_reason text,
    claimed_token_id text,
    claimed_ai_run_id text,
    claimed_at text,
    closed_at text,
    version integer DEFAULT 1 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    updated_by text,
    CONSTRAINT ck_gnts_opportunity CHECK ((((opportunity_state = 'unused'::text) AND (close_reason IS NULL) AND (claimed_token_id IS NULL)) OR ((opportunity_state = 'claimed'::text) AND (close_reason IS NULL) AND (claimed_token_id IS NOT NULL)) OR ((opportunity_state = 'closed'::text) AND (close_reason IS NOT NULL) AND (closed_at IS NOT NULL)))),
    CONSTRAINT ck_gnts_source CHECK ((((title_source = 'none'::text) AND (title IS NULL) AND (human_edited = 0)) OR ((title_source = 'ai'::text) AND (title IS NOT NULL) AND (human_edited = 0)) OR ((title_source = 'human'::text) AND (title IS NOT NULL) AND (human_edited = 1)))),
    CONSTRAINT ck_gnts_title_len CHECK (((title IS NULL) OR ((char_length(title) >= 1) AND (char_length(title) <= 30)))),
    CONSTRAINT graph_node_title_states_human_edited_check CHECK ((human_edited = ANY (ARRAY[0, 1]))),
    CONSTRAINT graph_node_title_states_opportunity_state_check CHECK ((opportunity_state = ANY (ARRAY['unused'::text, 'claimed'::text, 'closed'::text]))),
    CONSTRAINT graph_node_title_states_version_check CHECK ((version >= 1))
);
--;;
CREATE TABLE graph_propagations (
    run_id text NOT NULL,
    source_event_seq integer NOT NULL,
    node_key text NOT NULL,
    outcome text NOT NULL,
    status text NOT NULL,
    created_at text NOT NULL,
    done_at text,
    CONSTRAINT graph_propagations_check CHECK ((((status = 'pending'::text) AND (done_at IS NULL)) OR ((status = 'done'::text) AND (done_at IS NOT NULL)))),
    CONSTRAINT graph_propagations_outcome_check CHECK ((outcome = ANY (ARRAY['approved'::text, 'rejected'::text]))),
    CONSTRAINT graph_propagations_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'done'::text])))
);
--;;
CREATE TABLE graph_recovery_inputs (
    owner_id text NOT NULL,
    group_id text NOT NULL,
    input_json text NOT NULL
);
--;;
CREATE TABLE graph_recovery_requests (
    group_id text NOT NULL,
    request_id text NOT NULL,
    fingerprint character varying(64) NOT NULL,
    operation character varying(32) NOT NULL,
    previous_run_id text NOT NULL,
    response_json text NOT NULL
);
--;;
CREATE TABLE graph_retired_node_keys (
    group_id text NOT NULL,
    node_key text NOT NULL,
    reason text NOT NULL,
    retired_at text NOT NULL,
    CONSTRAINT graph_retired_node_keys_reason_check CHECK ((reason = ANY (ARRAY['rematch'::text, 'supersede'::text, 'root_binding'::text, 'draft_removed'::text, 'revision_removed'::text])))
);
--;;
CREATE TABLE graph_revision_edges (
    group_id text NOT NULL,
    revision_no integer NOT NULL,
    edge_id text NOT NULL,
    ordinal integer NOT NULL,
    source_node_key text NOT NULL,
    target_node_key text NOT NULL,
    condition_json text,
    CONSTRAINT graph_revision_edges_ordinal_check CHECK ((ordinal >= 0))
);
--;;
CREATE TABLE graph_revision_nodes (
    group_id text NOT NULL,
    revision_no integer NOT NULL,
    node_key text NOT NULL,
    ordinal integer NOT NULL,
    node_type text NOT NULL,
    doc_type text,
    palette_item_id text,
    label text NOT NULL,
    assignee_kind text,
    assignee_user_id text,
    assignee_provider_id text,
    CONSTRAINT graph_revision_nodes_assignee_kind_check CHECK (((assignee_kind IS NULL) OR (assignee_kind = ANY (ARRAY['human'::text, 'ai'::text])))),
    CONSTRAINT graph_revision_nodes_check CHECK ((((node_type = 'document'::text) AND (doc_type IS NOT NULL)) OR ((node_type <> 'document'::text) AND (doc_type IS NULL)))),
    CONSTRAINT graph_revision_nodes_check1 CHECK ((((assignee_kind IS NULL) AND (assignee_user_id IS NULL) AND (assignee_provider_id IS NULL)) OR ((assignee_kind = 'human'::text) AND (assignee_user_id IS NOT NULL)) OR ((assignee_kind = 'ai'::text) AND (assignee_provider_id IS NOT NULL)))),
    CONSTRAINT graph_revision_nodes_node_type_check CHECK ((node_type = ANY (ARRAY['document'::text, 'gate'::text, 'custom'::text, 'exec'::text, 'join'::text]))),
    CONSTRAINT graph_revision_nodes_ordinal_check CHECK ((ordinal >= 0))
);
--;;
CREATE TABLE graph_revisions (
    group_id text NOT NULL,
    revision_no integer NOT NULL,
    source_draft_version integer NOT NULL,
    base_revision_no integer,
    confirmed_at text NOT NULL,
    confirmed_by text,
    CONSTRAINT graph_revisions_revision_no_check CHECK ((revision_no >= 1)),
    CONSTRAINT graph_revisions_source_draft_version_check CHECK ((source_draft_version >= 1))
);
--;;
CREATE TABLE graph_root_bindings (
    group_id text NOT NULL,
    node_key text NOT NULL,
    doc_id text NOT NULL,
    doc_type text NOT NULL,
    bound_at_revision_no integer NOT NULL,
    bound_at text NOT NULL,
    bound_by text,
    CONSTRAINT graph_root_bindings_bound_at_revision_no_check CHECK ((bound_at_revision_no >= 1)),
    CONSTRAINT graph_root_bindings_doc_type_check CHECK ((doc_type = ANY (ARRAY['R'::text, 'B'::text])))
);
--;;
CREATE TABLE graph_run_command_requests (
    group_id text NOT NULL,
    command_request_id text NOT NULL,
    state text NOT NULL,
    run_id text,
    command_seq integer,
    mode text,
    cause text,
    actor_user_id text NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT graph_run_command_requests_cause_check CHECK ((cause = ANY (ARRAY['user_start'::text, 'user_command'::text]))),
    CONSTRAINT graph_run_command_requests_check CHECK ((((state = 'void'::text) AND (run_id IS NULL) AND (command_seq IS NULL) AND (mode IS NULL) AND (cause IS NULL)) OR ((state = 'accepted'::text) AND (run_id IS NOT NULL) AND (command_seq IS NOT NULL) AND (command_seq > 0) AND (cause IS NOT NULL)))),
    CONSTRAINT graph_run_command_requests_mode_check CHECK ((mode = ANY (ARRAY['step'::text, 'full'::text]))),
    CONSTRAINT graph_run_command_requests_state_check CHECK ((state = ANY (ARRAY['accepted'::text, 'void'::text])))
);
--;;
CREATE TABLE graph_run_events (
    run_id text NOT NULL,
    event_seq integer NOT NULL,
    event_type text NOT NULL,
    node_key text,
    from_status text,
    to_status text NOT NULL,
    cause text NOT NULL,
    result_doc_id text,
    canvas_state text,
    actor_user_id text,
    reason text,
    payload_json text NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT graph_run_events_check CHECK ((((event_type = 'graph_node_state_changed'::text) AND (node_key IS NOT NULL)) OR ((event_type = 'graph_run_status_changed'::text) AND (node_key IS NULL)))),
    CONSTRAINT graph_run_events_event_seq_check CHECK ((event_seq >= 1)),
    CONSTRAINT graph_run_events_event_type_check CHECK ((event_type = ANY (ARRAY['graph_run_status_changed'::text, 'graph_node_state_changed'::text])))
);
--;;
CREATE TABLE graph_run_policy_entries (
    run_id text NOT NULL,
    policy_key text NOT NULL,
    policy_value text NOT NULL,
    impl_version text NOT NULL,
    CONSTRAINT graph_run_policy_entries_policy_key_check CHECK ((policy_key = ANY (ARRAY['start_node'::text, 'edge_condition'::text, 'parallelism'::text, 'join'::text, 'report_pair'::text, 'rejection_path'::text, 'completion'::text, 'gate_node'::text, 'custom_node'::text])))
);
--;;
CREATE TABLE graph_run_token_map (
    token_id text NOT NULL,
    run_id text NOT NULL,
    node_key text NOT NULL,
    mapped_at text NOT NULL,
    stage text,
    attempt_id text,
    map_kind text,
    CONSTRAINT graph_run_token_map_map_kind_check CHECK (((map_kind IS NULL) OR (map_kind = ANY (ARRAY['dispatch'::text, 'ai_start'::text, 'attempt'::text]))))
);
--;;
CREATE TABLE graph_runs (
    run_id text NOT NULL,
    group_id text NOT NULL,
    revision_no integer NOT NULL,
    status text NOT NULL,
    active_group_id text,
    started_at text NOT NULL,
    started_by text,
    stopped_at text,
    finished_at text,
    last_event_seq integer DEFAULT 0 NOT NULL,
    policy_source text NOT NULL,
    policy_set_id text NOT NULL,
    policy_set_version text NOT NULL,
    policy_digest character varying(64) NOT NULL,
    updated_at text NOT NULL,
    run_mode text,
    idle_reason text,
    step_node_keys text,
    CONSTRAINT graph_runs_check CHECK (((active_group_id IS NULL) OR (active_group_id = group_id))),
    CONSTRAINT graph_runs_last_event_seq_check CHECK ((last_event_seq >= 0)),
    CONSTRAINT graph_runs_policy_digest_check CHECK (((policy_digest)::text ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT graph_runs_policy_source_check CHECK ((policy_source = ANY (ARRAY['flow'::text, 'system_default'::text])))
);
--;;
CREATE TABLE graph_stage_assignments (
    attempt_id text NOT NULL,
    stage text NOT NULL,
    seq integer NOT NULL,
    run_id text NOT NULL,
    group_id text NOT NULL,
    node_key text NOT NULL,
    role text NOT NULL,
    actor text NOT NULL,
    actor_reason text,
    provider_id text,
    provider_name text,
    role_value_kind text,
    role_value_provider_id text,
    source text NOT NULL,
    cause text,
    plan_instruction_type text,
    plan_result_type text,
    reused_doc_id text,
    review_rounds integer,
    rework_provider_id text,
    author text,
    author_provider_id text,
    basis_doc_id text,
    basis_revision_no integer,
    basis_rejection_count integer,
    decided_at text NOT NULL,
    stage_state text NOT NULL,
    fail_cause text,
    verdict text,
    intent_kind text,
    intent_exec_id text,
    updated_at text NOT NULL,
    CONSTRAINT graph_stage_assignments_actor_check CHECK ((actor = ANY (ARRAY['ai'::text, 'person'::text, 'no_review'::text, 'wait_setup'::text, 'wait_unavailable'::text]))),
    CONSTRAINT graph_stage_assignments_author_check CHECK (((author IS NULL) OR (author = ANY (ARRAY['ai'::text, 'person'::text, 'unknown'::text])))),
    CONSTRAINT graph_stage_assignments_check CHECK ((((stage = ANY (ARRAY['instruction'::text, 'result'::text])) AND (seq = 0)) OR ((stage = ANY (ARRAY['result_review'::text, 'instruction_review'::text])) AND (seq >= 1)))),
    CONSTRAINT graph_stage_assignments_check1 CHECK ((((stage = 'instruction'::text) AND (role = 'instruction'::text)) OR ((stage = 'result'::text) AND (role = 'execution'::text)) OR ((stage = ANY (ARRAY['result_review'::text, 'instruction_review'::text])) AND (role = 'review'::text)))),
    CONSTRAINT graph_stage_assignments_check10 CHECK (((author_provider_id IS NULL) OR ((author IS NOT NULL) AND (author = 'ai'::text)))),
    CONSTRAINT graph_stage_assignments_check11 CHECK ((((basis_doc_id IS NULL) AND (basis_revision_no IS NULL) AND (basis_rejection_count IS NULL)) OR ((basis_doc_id IS NOT NULL) AND (basis_revision_no IS NOT NULL) AND (basis_rejection_count IS NOT NULL) AND (basis_rejection_count >= 0)))),
    CONSTRAINT graph_stage_assignments_check12 CHECK ((((stage_state = 'failed'::text) AND (fail_cause IS NOT NULL)) OR ((stage_state <> 'failed'::text) AND (fail_cause IS NULL)))),
    CONSTRAINT graph_stage_assignments_check13 CHECK (((verdict IS NULL) OR (stage = ANY (ARRAY['result_review'::text, 'instruction_review'::text])))),
    CONSTRAINT graph_stage_assignments_check14 CHECK ((((intent_kind IS NULL) AND (intent_exec_id IS NULL)) OR ((intent_kind IS NOT NULL) AND (intent_kind = 'execution'::text) AND (intent_exec_id IS NOT NULL) AND (TRIM(BOTH FROM intent_exec_id) <> ''::text)) OR ((intent_kind IS NOT NULL) AND (intent_kind = 'approval'::text) AND (intent_exec_id IS NULL)))),
    CONSTRAINT graph_stage_assignments_check2 CHECK ((((actor = 'ai'::text) AND (provider_id IS NOT NULL) AND (TRIM(BOTH FROM provider_id) <> ''::text)) OR ((actor = 'wait_unavailable'::text) AND (provider_id IS NOT NULL)) OR ((actor <> ALL (ARRAY['ai'::text, 'wait_unavailable'::text])) AND (provider_id IS NULL)))),
    CONSTRAINT graph_stage_assignments_check3 CHECK (((actor <> 'wait_unavailable'::text) OR (cause IS NOT NULL))),
    CONSTRAINT graph_stage_assignments_check4 CHECK ((((actor <> 'person'::text) OR (stage = ANY (ARRAY['instruction'::text, 'result'::text]))) AND ((actor <> 'no_review'::text) OR (stage = ANY (ARRAY['result_review'::text, 'instruction_review'::text]))))),
    CONSTRAINT graph_stage_assignments_check5 CHECK ((((role_value_kind IS NULL) AND (role_value_provider_id IS NULL)) OR ((role_value_kind IS NOT NULL) AND (role_value_kind = 'assigned'::text) AND (role_value_provider_id IS NOT NULL) AND (TRIM(BOTH FROM role_value_provider_id) <> ''::text)) OR ((role_value_kind IS NOT NULL) AND (role_value_kind = 'not_used'::text) AND (role_value_provider_id IS NULL)))),
    CONSTRAINT graph_stage_assignments_check6 CHECK ((((plan_result_type IS NULL) AND (plan_instruction_type IS NULL)) OR ((plan_result_type IS NOT NULL) AND (stage = ANY (ARRAY['instruction'::text, 'result'::text]))))),
    CONSTRAINT graph_stage_assignments_check7 CHECK (((reused_doc_id IS NULL) OR (stage = 'instruction'::text))),
    CONSTRAINT graph_stage_assignments_check8 CHECK ((((stage = ANY (ARRAY['result_review'::text, 'instruction_review'::text])) AND (actor = 'ai'::text) AND (review_rounds IS NOT NULL) AND ((review_rounds >= 1) OR (review_rounds = '-1'::integer))) OR ((NOT ((stage = ANY (ARRAY['result_review'::text, 'instruction_review'::text])) AND (actor = 'ai'::text))) AND (review_rounds IS NULL) AND (rework_provider_id IS NULL)))),
    CONSTRAINT graph_stage_assignments_check9 CHECK ((((stage = ANY (ARRAY['result_review'::text, 'instruction_review'::text])) AND (author IS NOT NULL) AND (basis_doc_id IS NOT NULL)) OR ((stage = ANY (ARRAY['instruction'::text, 'result'::text])) AND (author IS NULL) AND (author_provider_id IS NULL) AND (basis_doc_id IS NULL)))),
    CONSTRAINT graph_stage_assignments_intent_kind_check CHECK (((intent_kind IS NULL) OR (intent_kind = ANY (ARRAY['execution'::text, 'approval'::text])))),
    CONSTRAINT graph_stage_assignments_role_check CHECK ((role = ANY (ARRAY['instruction'::text, 'execution'::text, 'review'::text]))),
    CONSTRAINT graph_stage_assignments_role_value_kind_check CHECK (((role_value_kind IS NULL) OR (role_value_kind = ANY (ARRAY['assigned'::text, 'not_used'::text])))),
    CONSTRAINT graph_stage_assignments_stage_check CHECK ((stage = ANY (ARRAY['instruction'::text, 'result'::text, 'result_review'::text, 'instruction_review'::text]))),
    CONSTRAINT graph_stage_assignments_stage_state_check CHECK ((stage_state = ANY (ARRAY['active'::text, 'waiting'::text, 'done'::text, 'failed'::text])))
);
--;;
CREATE TABLE graph_viewports (
    group_id text NOT NULL,
    user_id text NOT NULL,
    x double precision NOT NULL,
    y double precision NOT NULL,
    zoom double precision NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT graph_viewports_zoom_check CHECK ((zoom > (0)::double precision))
);
--;;
CREATE TABLE group_ai_lease_events (
    id integer NOT NULL,
    event_id text NOT NULL,
    event_type text NOT NULL,
    group_id text NOT NULL,
    project_id text,
    run_id text,
    token_id text,
    chain_id text,
    action_scope text,
    lease_generation integer,
    reason text,
    requested_snapshot text,
    blocking_snapshot text,
    detail text,
    created_at text NOT NULL
);
--;;
CREATE SEQUENCE group_ai_lease_events_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE group_ai_lease_events_id_seq OWNED BY group_ai_lease_events.id;
--;;
CREATE TABLE group_ai_leases (
    group_id text NOT NULL,
    project_id text NOT NULL,
    run_id text NOT NULL,
    chain_id text,
    token_id text,
    action_scope text NOT NULL,
    worker_identity text,
    state text NOT NULL,
    generation integer DEFAULT 1 NOT NULL,
    acquired_at text NOT NULL,
    heartbeat_at text NOT NULL,
    expires_at text NOT NULL,
    updated_at text NOT NULL,
    edit_once_user_id text,
    edit_once_committed_at text,
    cancel_requested_at text,
    CONSTRAINT group_ai_leases_generation_check CHECK ((generation >= 1)),
    CONSTRAINT group_ai_leases_state_check CHECK ((state = ANY (ARRAY['acquiring'::text, 'active'::text, 'releasing'::text])))
);
--;;
CREATE TABLE group_events (
    event_id integer NOT NULL,
    group_id text NOT NULL,
    event_type text NOT NULL,
    reason text,
    note text,
    created_at text NOT NULL
);
--;;
CREATE SEQUENCE group_events_event_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE group_events_event_id_seq OWNED BY group_events.event_id;
--;;
CREATE TABLE group_git_state (
    group_id text NOT NULL,
    project_id text NOT NULL,
    branch text NOT NULL,
    worktree_registered integer DEFAULT 0 NOT NULL,
    status text DEFAULT 'none'::text NOT NULL,
    merge_id integer,
    merge_commit text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    provision_error text,
    provision_failed_at text,
    last_cancel_block_reason text,
    last_cancel_block_sub text,
    last_cancel_block_at text,
    initial_source_sync_at text,
    initial_source_sync_sha text,
    final_approval_retry text,
    work_base_sha text,
    work_base_sync_sha text,
    work_base_state text,
    work_base_evidence text,
    work_base_recorded_at text,
    approval_freeze_job_id character varying(30),
    approval_freeze_state character varying(16),
    approval_freeze_at character varying(25),
    touch_seq integer DEFAULT 0 NOT NULL,
    CONSTRAINT group_git_state_approval_freeze_state_check CHECK (((approval_freeze_state IS NULL) OR ((approval_freeze_state)::text = ANY ((ARRAY['freezing'::character varying, 'publish_wait'::character varying])::text[])))),
    CONSTRAINT group_git_state_status_check CHECK ((status = ANY (ARRAY['none'::text, 'awaiting_choice'::text, 'merging'::text, 'conflict'::text, 'merged'::text, 'pushed'::text, 'waiting'::text]))),
    CONSTRAINT group_git_state_worktree_registered_check CHECK ((worktree_registered = ANY (ARRAY[0, 1])))
);
--;;
CREATE TABLE group_work_base_sync_log (
    log_id text NOT NULL,
    group_id text NOT NULL,
    project_id text NOT NULL,
    kind text NOT NULL,
    source_ref text,
    source_sha text,
    result_head text,
    merge_id integer,
    actor text,
    evidence text,
    created_at text NOT NULL,
    CONSTRAINT group_work_base_sync_log_kind_check CHECK ((kind = ANY (ARRAY['fork'::text, 'reopen_fork'::text, 'update'::text, 'backfill'::text, 'manual_confirm'::text])))
);
--;;
CREATE TABLE groups (
    group_id text NOT NULL,
    project_id text NOT NULL,
    module text DEFAULT '__ALL__'::text NOT NULL,
    parent_id text,
    title text NOT NULL,
    priority text,
    status text DEFAULT 'draft'::text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    closed_at text,
    deleted_at text,
    work_base_ref text,
    graph_execution_limit integer DEFAULT 4 NOT NULL,
    archived_at text,
    archived_by text,
    archive_restored_at text,
    CONSTRAINT groups_graph_execution_limit_check CHECK ((graph_execution_limit > 0)),
    CONSTRAINT groups_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'in_progress'::text, 'clarifying'::text, 'approved'::text, 'closed'::text, 'OPEN'::text, 'CLOSED'::text, 'CANCELLED'::text])))
);
--;;
CREATE TABLE id_counter (
    project_id text NOT NULL,
    module text DEFAULT '__ALL__'::text NOT NULL,
    group_seq text DEFAULT ''::text NOT NULL,
    sub_group_seq text DEFAULT ''::text NOT NULL,
    series text DEFAULT ''::text NOT NULL,
    type_code text DEFAULT ''::text NOT NULL,
    last_seq integer DEFAULT 0 NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT id_counter_new_series_check CHECK ((series = ANY (ARRAY[''::text, 'general'::text, 'instruction'::text, 'design'::text, 'work'::text, 'action'::text])))
);
--;;
CREATE TABLE legacy_admission_gate (
    project_id text NOT NULL,
    legacy_holder text,
    legacy_since character varying(25),
    legacy_instance_id character varying(37),
    gate_version integer DEFAULT 0 NOT NULL,
    updated_at character varying(25) NOT NULL
);
--;;
CREATE TABLE message_audio (
    audio_id character varying(64) NOT NULL,
    flow_id character varying(200) NOT NULL,
    project_id character varying(100) NOT NULL,
    uploaded_by character varying(100) NOT NULL,
    sha256 character varying(64) NOT NULL,
    size integer NOT NULL,
    transcript text NOT NULL,
    state character varying(16) NOT NULL,
    created_at character varying(40) NOT NULL,
    conversation_id character varying(200),
    seq integer
);
--;;
CREATE TABLE message_image_links (
    flow_id character varying(200) NOT NULL,
    conversation_id character varying(200) NOT NULL,
    seq integer NOT NULL,
    image_id character varying(64) NOT NULL,
    "position" integer NOT NULL
);
--;;
CREATE TABLE message_images (
    image_id character varying(64) NOT NULL,
    flow_id character varying(200) NOT NULL,
    project_id character varying(100) NOT NULL,
    uploaded_by character varying(100) NOT NULL,
    sha256 character varying(64) NOT NULL,
    media_type character varying(32) NOT NULL,
    size integer NOT NULL,
    width integer NOT NULL,
    height integer NOT NULL,
    file_path text NOT NULL,
    state character varying(16) NOT NULL,
    created_at character varying(40) NOT NULL,
    linked_at character varying(40),
    CONSTRAINT message_images_state_check CHECK (((state)::text = ANY ((ARRAY['temp'::character varying, 'linked'::character varying])::text[])))
);
--;;
CREATE TABLE migrations (
    filename character varying(255) NOT NULL,
    applied_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP
);
--;;
CREATE TABLE notification_seen (
    user_id text NOT NULL,
    project_id text NOT NULL,
    last_seen_at text DEFAULT CURRENT_TIMESTAMP NOT NULL
);
--;;
CREATE TABLE numbering_jobs (
    id integer NOT NULL,
    project_id text NOT NULL,
    requested_by text NOT NULL,
    target text NOT NULL,
    from_width integer NOT NULL,
    to_width integer NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    affected_count integer,
    error_message text,
    created_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    started_at text,
    finished_at text,
    CONSTRAINT numbering_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text])))
);
--;;
CREATE SEQUENCE numbering_jobs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE numbering_jobs_id_seq OWNED BY numbering_jobs.id;
--;;
CREATE TABLE operation_job (
    job_id character varying(30) NOT NULL,
    kind character varying(32) NOT NULL,
    project_id text NOT NULL,
    group_id text,
    target_key text,
    request_key text NOT NULL,
    request_key_hash character(64) NOT NULL,
    request_fingerprint character(64) NOT NULL,
    has_freeze_phase integer DEFAULT 0 NOT NULL,
    status character varying(20) NOT NULL,
    phase character varying(40),
    payload text,
    evidence text,
    freeze_record text,
    freeze_completed integer DEFAULT 0 NOT NULL,
    frozen_sha character varying(64),
    frozen_tree character varying(64),
    pin_ref character varying(80),
    attempt_count integer DEFAULT 0 NOT NULL,
    available_at character varying(25) NOT NULL,
    lease_owner character varying(37),
    lease_token character varying(35),
    lease_until character varying(25),
    claimed_from character varying(20),
    blocked_domain character varying(1),
    blocked_lock_key character varying(66),
    blocked_holder character varying(120),
    blocked_operation character varying(32),
    wait_started_at character varying(25),
    last_error_code character varying(64),
    retryable integer,
    cancel_requested integer DEFAULT 0 NOT NULL,
    release_intent text,
    reconcile_claimed integer DEFAULT 0 NOT NULL,
    reconcile_reason character varying(20),
    recovery_since character varying(25),
    phase_note character varying(40),
    requested_by text,
    result text,
    created_at character varying(25) NOT NULL,
    updated_at character varying(25) NOT NULL,
    finished_at character varying(25),
    touch_seq integer DEFAULT 0 NOT NULL,
    CONSTRAINT operation_job_blocked_domain_check CHECK (((blocked_domain IS NULL) OR ((blocked_domain)::text = ANY ((ARRAY['P'::character varying, 'G'::character varying, 'W'::character varying, 'B'::character varying, 'R'::character varying, 'M'::character varying])::text[])))),
    CONSTRAINT operation_job_cancel_requested_check CHECK ((cancel_requested = ANY (ARRAY[0, 1]))),
    CONSTRAINT operation_job_check CHECK (((freeze_completed = 0) OR ((frozen_sha IS NOT NULL) AND (frozen_tree IS NOT NULL) AND (pin_ref IS NOT NULL)))),
    CONSTRAINT operation_job_freeze_completed_check CHECK ((freeze_completed = ANY (ARRAY[0, 1]))),
    CONSTRAINT operation_job_has_freeze_phase_check CHECK ((has_freeze_phase = ANY (ARRAY[0, 1]))),
    CONSTRAINT operation_job_kind_check CHECK (((kind)::text = ANY ((ARRAY['final_approval_publish'::character varying, 'branch_merge_publish'::character varying, 'worktree_provision'::character varying, 'worktree_cleanup'::character varying, 'base_publish'::character varying, 'archive_preserve'::character varying, 'archive_restore'::character varying, 'archive_purge'::character varying, 'project_provision'::character varying, 'gate_publish'::character varying, 'gate_cleanup'::character varying, 'git_execution'::character varying])::text[]))),
    CONSTRAINT operation_job_reconcile_claimed_check CHECK ((reconcile_claimed = ANY (ARRAY[0, 1]))),
    CONSTRAINT operation_job_reconcile_reason_check CHECK (((reconcile_reason IS NULL) OR ((reconcile_reason)::text = ANY ((ARRAY['lease_expired'::character varying, 'owner_dead'::character varying])::text[])))),
    CONSTRAINT operation_job_retryable_check CHECK (((retryable IS NULL) OR (retryable = ANY (ARRAY[0, 1])))),
    CONSTRAINT operation_job_status_check CHECK (((status)::text = ANY ((ARRAY['freezing'::character varying, 'freeze_wait'::character varying, 'pending'::character varying, 'running'::character varying, 'blocked'::character varying, 'retry_wait'::character varying, 'recovery_required'::character varying, 'succeeded'::character varying, 'failed'::character varying, 'cancelled'::character varying])::text[])))
);
--;;
CREATE TABLE permissions (
    permission_id text NOT NULL,
    permission_name text NOT NULL,
    description text,
    created_at text NOT NULL
);
--;;
CREATE TABLE permissions_legacy_0090 (
    permission_id text NOT NULL
);
--;;
CREATE TABLE project_ai_leases (
    project_id text NOT NULL,
    run_id text NOT NULL,
    state text NOT NULL,
    acquired_at text NOT NULL,
    heartbeat_at text NOT NULL,
    expires_at text NOT NULL,
    CONSTRAINT project_ai_leases_state_check CHECK ((state = ANY (ARRAY['acquiring'::text, 'active'::text])))
);
--;;
CREATE TABLE project_attachment_request_settings (
    project_id text NOT NULL,
    settings_json text NOT NULL,
    updated_at text NOT NULL,
    updated_by text
);
--;;
CREATE TABLE project_git_config (
    project_id text NOT NULL,
    repo_url text NOT NULL,
    provider text DEFAULT 'generic'::text NOT NULL,
    username text,
    secret_enc text,
    base_branch text DEFAULT 'main'::text NOT NULL,
    default_finalize_action text DEFAULT 'wait'::text NOT NULL,
    enabled integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    translate_url text,
    author_name text,
    author_email text,
    tr_scope_stage text DEFAULT 'observe'::text,
    default_merge_target text,
    CONSTRAINT project_git_config_default_finalize_action_check CHECK ((default_finalize_action = ANY (ARRAY['merge'::text, 'push'::text, 'wait'::text]))),
    CONSTRAINT project_git_config_enabled_check CHECK ((enabled = ANY (ARRAY[0, 1]))),
    CONSTRAINT project_git_config_provider_check CHECK ((provider = ANY (ARRAY['github'::text, 'gitlab'::text, 'gitea'::text, 'gitbucket'::text, 'generic'::text])))
);
--;;
CREATE TABLE project_messages (
    id integer NOT NULL,
    project text NOT NULL,
    doc_type text NOT NULL,
    message text NOT NULL,
    created_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    message_usage character varying(16) DEFAULT 'document'::character varying NOT NULL,
    title character varying(12) DEFAULT ''::character varying NOT NULL,
    kind character varying(16) DEFAULT 'once'::character varying NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL
);
--;;
CREATE SEQUENCE project_messages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE project_messages_id_seq OWNED BY project_messages.id;
--;;
CREATE TABLE project_modules (
    module_id text NOT NULL,
    project_id text NOT NULL,
    name text NOT NULL,
    title text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    archived_at text,
    archived_by text
);
--;;
CREATE TABLE project_settings (
    project_id text NOT NULL,
    group_structure integer DEFAULT 2 NOT NULL,
    digits_group integer DEFAULT 4 NOT NULL,
    digits_sub_group integer DEFAULT 3 NOT NULL,
    digits_type integer DEFAULT 4 NOT NULL,
    storage_root_override text,
    updated_at text NOT NULL,
    branch text DEFAULT 'main'::text NOT NULL,
    source_mode_override text,
    ai_mode text,
    ai_default_provider_id text,
    tr_self_check_enabled integer DEFAULT 1 NOT NULL,
    CONSTRAINT project_settings_group_structure_check CHECK ((group_structure = ANY (ARRAY[1, 2, 3, 4]))),
    CONSTRAINT project_settings_tr_self_check_enabled_check CHECK ((tr_self_check_enabled = ANY (ARRAY[0, 1])))
);
--;;
CREATE TABLE project_test_commands (
    id integer NOT NULL,
    project text NOT NULL,
    command text NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    origin text DEFAULT 'manual'::text NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    last_success_at text,
    created_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at text DEFAULT CURRENT_TIMESTAMP NOT NULL,
    verified_os text,
    CONSTRAINT project_test_commands_origin_check CHECK ((origin = ANY (ARRAY['manual'::text, 'auto'::text, 'tr2'::text]))),
    CONSTRAINT project_test_commands_status_check CHECK ((status = ANY (ARRAY['active'::text, 'suppressed'::text])))
);
--;;
CREATE SEQUENCE project_test_commands_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE project_test_commands_id_seq OWNED BY project_test_commands.id;
--;;
CREATE TABLE projects (
    project_id text NOT NULL,
    project_name text NOT NULL,
    description text,
    is_active integer DEFAULT 1 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    color text,
    source_path text,
    workspace_id text
);
--;;
CREATE TABLE question_items (
    id integer NOT NULL,
    question_id integer NOT NULL,
    seq integer NOT NULL,
    body text NOT NULL,
    answer_count integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    title text,
    asker_kind text DEFAULT 'human'::text NOT NULL,
    options text DEFAULT '[]'::text NOT NULL,
    asker_ai_run_id text,
    asker_actual_provider_id text,
    asker_actual_provider_name text,
    responder_state text,
    responder_run_id text,
    responder_requested_provider_id text,
    responder_provider_source text,
    responder_error_code text,
    responder_error_message text,
    responder_attempts integer DEFAULT 0 NOT NULL,
    responder_updated_at text,
    CONSTRAINT question_items_asker_kind_check CHECK ((asker_kind = ANY (ARRAY['human'::text, 'ai'::text])))
);
--;;
CREATE SEQUENCE question_items_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE question_items_id_seq OWNED BY question_items.id;
--;;
CREATE TABLE question_loop_waits (
    wait_id character varying(64) NOT NULL,
    group_id text NOT NULL,
    doc_ref text NOT NULL,
    loop_run_id text NOT NULL,
    graph_exec_id text,
    graph_attempt_id text,
    graph_run_id text,
    node_key text,
    assignment_stage text,
    assignment_seq integer,
    asked_hop_kind text NOT NULL,
    asker_inv_id text,
    asked_round_no integer NOT NULL,
    hop_outcome text,
    resume_stage text NOT NULL,
    resume_round_no integer NOT NULL,
    resume_attempts_used integer DEFAULT 0 NOT NULL,
    question_item_ids text NOT NULL,
    status text NOT NULL,
    waited_at text NOT NULL,
    answered_at text,
    resume_requested_at text,
    resume_exec_id text,
    resumed_at text,
    resumed_run_id text,
    ended_at text,
    end_reason text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT question_loop_waits_asked_hop_kind_check CHECK ((asked_hop_kind = ANY (ARRAY['review'::text, 'rework'::text]))),
    CONSTRAINT question_loop_waits_hop_outcome_check CHECK (((hop_outcome IS NULL) OR (hop_outcome = ANY (ARRAY['succeeded'::text, 'failed'::text])))),
    CONSTRAINT question_loop_waits_resume_stage_check CHECK ((resume_stage = ANY (ARRAY['review'::text, 'rework'::text]))),
    CONSTRAINT question_loop_waits_status_check CHECK ((status = ANY (ARRAY['waiting'::text, 'resuming'::text, 'resumed'::text, 'cancelled'::text])))
);
--;;
CREATE TABLE question_search_audits (
    precheck_id character varying(80) NOT NULL,
    doc_id character varying(255) NOT NULL,
    project_id character varying(255) NOT NULL,
    asker_run_id character varying(255),
    invocation_id character varying(255),
    fingerprint character varying(64) NOT NULL,
    query_text text NOT NULL,
    algorithm_version character varying(80) NOT NULL,
    status character varying(40) NOT NULL,
    found_count integer,
    returned_count integer NOT NULL,
    candidate_answer_ids text NOT NULL,
    reused_answer_id integer,
    rejection_reason text,
    added_item_ids text NOT NULL,
    result_json text NOT NULL,
    created_at character varying(40) NOT NULL
);
--;;
CREATE TABLE questions (
    id integer NOT NULL,
    q_id text NOT NULL,
    project_id text,
    title text NOT NULL,
    created_by text NOT NULL,
    pm_id text,
    related_doc text,
    status text DEFAULT 'pending'::text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    doc_id text,
    CONSTRAINT questions_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'done'::text])))
);
--;;
CREATE SEQUENCE questions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE questions_id_seq OWNED BY questions.id;
--;;
CREATE TABLE rbac_change_audit (
    change_id character varying(32) NOT NULL,
    actor_id character varying(255),
    operation character varying(80) NOT NULL,
    target_id character varying(512) NOT NULL,
    changed_at character varying(64) NOT NULL
);
--;;
CREATE TABLE rbac_migrations (
    migration_id text NOT NULL,
    status text NOT NULL,
    attempt integer DEFAULT 0 NOT NULL,
    started_at text,
    finished_at text,
    before_digest text,
    after_digest text,
    summary text,
    diff text,
    error text,
    updated_at text NOT NULL,
    CONSTRAINT rbac_migrations_status_check CHECK ((status = ANY (ARRAY['running'::text, 'completed'::text, 'failed'::text])))
);
--;;
CREATE TABLE rbac_state (
    state_key text NOT NULL,
    global_version integer DEFAULT 0 NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE refresh_tokens (
    jti text NOT NULL,
    user_id text NOT NULL,
    issued_at text NOT NULL,
    expires_at text NOT NULL,
    revoked_at text,
    replaced_by text,
    session_id text
);
--;;
CREATE TABLE register_context_failures (
    id bigint NOT NULL,
    recorded_at text NOT NULL,
    run_id text NOT NULL,
    correlation_id text NOT NULL,
    boundary text NOT NULL,
    action_scope_run text,
    action_scope_token text,
    action_scope_request text,
    project_run text NOT NULL,
    project_token text,
    group_run text NOT NULL,
    group_token_db text,
    group_token_resolved text,
    doc_ref_run text NOT NULL,
    doc_ref_token text,
    prev_doc_id_request text,
    target_doc_id_request text,
    ai_run_id text,
    axis_first_mismatch text,
    axes_all_mismatches text,
    token_id_hash text,
    expected_fingerprint text,
    actual_fingerprint text,
    binding_relaxed integer DEFAULT 0 NOT NULL,
    relaxed_axis text,
    status integer,
    code text,
    reason text,
    turn integer,
    notes text,
    CONSTRAINT ck_rcf_axis_pair CHECK (((axis_first_mismatch IS NULL) = (axes_all_mismatches IS NULL))),
    CONSTRAINT ck_rcf_live_rows_are_classified CHECK (((boundary = 'legacy_unclassified'::text) OR ((axis_first_mismatch IS NOT NULL) AND (action_scope_run IS NOT NULL) AND (action_scope_token IS NOT NULL) AND (project_token IS NOT NULL) AND (group_token_resolved IS NOT NULL) AND (doc_ref_token IS NOT NULL)))),
    CONSTRAINT ck_rcf_relaxed_axis_requires_flag CHECK (((relaxed_axis IS NULL) OR (relaxed_axis = 'doc'::text))),
    CONSTRAINT ck_rcf_relaxed_requires_axis CHECK (((binding_relaxed = 1) = (relaxed_axis IS NOT NULL))),
    CONSTRAINT register_context_failures_axis_first_mismatch_check CHECK (((axis_first_mismatch IS NULL) OR (axis_first_mismatch = ANY (ARRAY['action'::text, 'project'::text, 'group'::text, 'doc'::text])))),
    CONSTRAINT register_context_failures_binding_relaxed_check CHECK ((binding_relaxed = ANY (ARRAY[0, 1]))),
    CONSTRAINT register_context_failures_boundary_check CHECK ((boundary = ANY (ARRAY['register_dispatch'::text, 'inbox'::text, 'legacy_unclassified'::text])))
);
--;;
CREATE SEQUENCE register_context_failures_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE register_context_failures_id_seq OWNED BY register_context_failures.id;
--;;
CREATE TABLE remote_tool_grant (
    grant_id text NOT NULL,
    token_hash text NOT NULL,
    project text NOT NULL,
    module text NOT NULL,
    report_doc_id text,
    session_id text,
    status text DEFAULT 'active'::text NOT NULL,
    issued_at text NOT NULL,
    expires_at text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    group_id text,
    CONSTRAINT remote_tool_grant_status_check CHECK ((status = ANY (ARRAY['active'::text, 'revoked'::text, 'expired'::text])))
);
--;;
CREATE TABLE remote_tool_grant_scope (
    grant_id text NOT NULL,
    scope text NOT NULL,
    CONSTRAINT remote_tool_grant_scope_scope_check CHECK ((scope = ANY (ARRAY['read'::text, 'write'::text, 'grep'::text, 'remove'::text])))
);
--;;
CREATE TABLE remote_tool_op_log (
    log_id integer NOT NULL,
    grant_id text NOT NULL,
    op text NOT NULL,
    target_path text,
    target_pattern text,
    result text NOT NULL,
    error_code text,
    bytes_processed integer,
    occurred_at text NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT remote_tool_op_log_bytes_processed_check1 CHECK (((bytes_processed IS NULL) OR (bytes_processed >= 0))),
    CONSTRAINT remote_tool_op_log_check2 CHECK ((((result = 'success'::text) AND (error_code IS NULL)) OR ((result <> 'success'::text) AND (error_code IS NOT NULL)))),
    CONSTRAINT remote_tool_op_log_check3 CHECK (((result = 'success'::text) OR ((result = 'denied'::text) AND (error_code = 'forbidden'::text)) OR ((result = 'error'::text) AND (error_code = 'invalid_request'::text)) OR ((result = 'not_found'::text) AND (error_code = 'not_found'::text)) OR ((result = 'conflict'::text) AND (error_code = 'conflict'::text)) OR ((result = 'too_large'::text) AND (error_code = 'too_large'::text)) OR ((result = 'unavailable'::text) AND (error_code = 'unavailable'::text)))),
    CONSTRAINT remote_tool_op_log_error_code_check1 CHECK (((error_code IS NULL) OR (error_code = ANY (ARRAY['forbidden'::text, 'not_found'::text, 'conflict'::text, 'too_large'::text, 'invalid_request'::text, 'unavailable'::text])))),
    CONSTRAINT remote_tool_op_log_op_check_history_ops CHECK ((op = ANY (ARRAY['read'::text, 'write'::text, 'grep'::text, 'glob'::text, 'remove'::text, 'patch'::text, 'stat'::text, 'move'::text, 'diff'::text, 'log'::text, 'show'::text, 'merge_preview'::text, 'resolve_base_dirty'::text]))),
    CONSTRAINT remote_tool_op_log_result_check1 CHECK ((result = ANY (ARRAY['success'::text, 'denied'::text, 'not_found'::text, 'conflict'::text, 'too_large'::text, 'error'::text, 'unavailable'::text])))
);
--;;
CREATE SEQUENCE remote_tool_op_log_log_id_seq1
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE remote_tool_op_log_log_id_seq1 OWNED BY remote_tool_op_log.log_id;
--;;
CREATE TABLE resource_lock (
    lock_key character varying(66) NOT NULL,
    domain character varying(1) NOT NULL,
    project_id text NOT NULL,
    group_id text,
    target_key text,
    holder_ctx_id character varying(120) NOT NULL,
    holder_kind character varying(32) NOT NULL,
    job_id character varying(30),
    instance_id character varying(37) NOT NULL,
    lock_epoch character varying(27) NOT NULL,
    hold_class character varying(5) NOT NULL,
    acquired_at character varying(25) NOT NULL,
    heartbeat_until character varying(25),
    protected integer DEFAULT 0 NOT NULL,
    protect_reason character varying(40),
    protected_at character varying(25),
    exec_state character varying(8),
    exec_pid integer,
    exec_started_at character varying(25),
    exec_seq integer DEFAULT 0 NOT NULL,
    CONSTRAINT resource_lock_check CHECK ((((domain)::text <> 'G'::text) OR (group_id IS NOT NULL))),
    CONSTRAINT resource_lock_check1 CHECK ((((domain)::text <> 'W'::text) OR (target_key IS NOT NULL))),
    CONSTRAINT resource_lock_domain_check CHECK (((domain)::text = ANY ((ARRAY['P'::character varying, 'G'::character varying, 'W'::character varying, 'B'::character varying, 'R'::character varying, 'M'::character varying])::text[]))),
    CONSTRAINT resource_lock_exec_state_check CHECK (((exec_state IS NULL) OR ((exec_state)::text = ANY ((ARRAY['spawning'::character varying, 'running'::character varying])::text[])))),
    CONSTRAINT resource_lock_hold_class_check CHECK (((hold_class)::text = ANY ((ARRAY['short'::character varying, 'long'::character varying])::text[]))),
    CONSTRAINT resource_lock_holder_kind_check CHECK (((holder_kind)::text = ANY ((ARRAY['selfcheck'::character varying, 'run_prepare'::character varying, 'tr2_apply'::character varying, 'source_mutation'::character varying, 'tr_commit'::character varying, 'time_machine'::character varying, 'tr_conflict'::character varying, 'approval_freeze'::character varying, 'publish'::character varying, 'worktree_provision'::character varying, 'worktree_cleanup'::character varying, 'base_mutation'::character varying, 'branch_meta'::character varying, 'branch_merge'::character varying, 'archive'::character varying, 'rerere'::character varying, 'merge_resolve'::character varying, 'review_action'::character varying, 'project_provision'::character varying, 'sweeper'::character varying, 'legacy_bridge'::character varying])::text[]))),
    CONSTRAINT resource_lock_protected_check CHECK ((protected = ANY (ARRAY[0, 1])))
);
--;;
CREATE TABLE resource_reservation (
    lock_key character varying(66) NOT NULL,
    job_id character varying(30),
    first_reserved_at character varying(25),
    reserved_at character varying(25),
    expires_at character varying(25),
    cooldown_until character varying(25)
);
--;;
CREATE TABLE review_count_exclusions (
    exclusion_id character varying(64) NOT NULL,
    review_id integer NOT NULL,
    doc_ref text NOT NULL,
    review_run_id text,
    revision_no integer,
    cause text NOT NULL,
    wait_id text NOT NULL,
    basis text NOT NULL,
    question_item_ids text NOT NULL,
    created_at text NOT NULL,
    CONSTRAINT review_count_exclusions_basis_check CHECK ((basis = ANY (ARRAY['asked_with_verdict'::text, 'answer_contradicted'::text]))),
    CONSTRAINT review_count_exclusions_cause_check CHECK ((cause = 'question_wait'::text))
);
--;;
CREATE TABLE review_dry_run_receipts (
    receipt_id text NOT NULL,
    token_id text NOT NULL,
    project_id text NOT NULL,
    group_id text,
    doc_id text NOT NULL,
    revision_no integer NOT NULL,
    action_scope text NOT NULL,
    payload_identity text NOT NULL,
    issued_at text NOT NULL,
    expires_at text NOT NULL,
    used_at text,
    superseded_at text,
    encoding_provenance text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT review_dry_run_receipts_action_scope_check CHECK ((action_scope = 'review'::text))
);
--;;
CREATE TABLE role_permissions (
    role_id text NOT NULL,
    permission_id text NOT NULL
);
--;;
CREATE TABLE role_permissions_legacy_0090 (
    role_id text NOT NULL,
    permission_id text NOT NULL
);
--;;
CREATE TABLE roles (
    role_id text NOT NULL,
    role_name text NOT NULL,
    description text,
    is_system integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE server_instance (
    instance_id character varying(37) NOT NULL,
    node_key text NOT NULL,
    pid integer NOT NULL,
    process_started_at character varying(25),
    started_at character varying(25) NOT NULL,
    heartbeat_at character varying(25) NOT NULL,
    status character varying(8) DEFAULT 'alive'::character varying NOT NULL,
    stopped_at character varying(25),
    touch_seq integer DEFAULT 0 NOT NULL,
    CONSTRAINT server_instance_status_check CHECK (((status)::text = ANY ((ARRAY['alive'::character varying, 'stopped'::character varying, 'dead'::character varying])::text[])))
);
--;;
CREATE TABLE server_logs (
    id integer NOT NULL,
    first_seen_at text NOT NULL,
    last_seen_at text NOT NULL,
    level text NOT NULL,
    logger_name text NOT NULL,
    location text NOT NULL,
    func_name text,
    message text NOT NULL,
    exc_type text,
    exc_text text,
    request_id text,
    source text DEFAULT 'server'::text NOT NULL,
    repeat_count integer DEFAULT 1 NOT NULL,
    fingerprint text NOT NULL,
    extra_json text,
    CONSTRAINT server_logs_repeat_count_check CHECK ((repeat_count >= 1))
);
--;;
CREATE SEQUENCE server_logs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE server_logs_id_seq OWNED BY server_logs.id;
--;;
CREATE TABLE snapshot_requests (
    snapshot_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    run_id text NOT NULL,
    token_id text NOT NULL,
    provider_id text NOT NULL,
    reason text NOT NULL,
    scope text NOT NULL,
    requested_paths text NOT NULL,
    purpose text NOT NULL,
    source_kind text DEFAULT 'current_worktree'::text NOT NULL,
    status text DEFAULT 'requested'::text NOT NULL,
    requested_at text NOT NULL,
    approved_at text,
    approved_by text,
    rejected_at text,
    rejected_by text,
    source_revision text,
    source_fingerprint text,
    created_at text,
    expires_at text,
    deleted_at text,
    stale boolean DEFAULT false NOT NULL,
    stale_detected_at text,
    cleanup_failed boolean DEFAULT false NOT NULL,
    cleanup_attempts integer DEFAULT 0 NOT NULL,
    cleanup_last_error text,
    cleanup_next_at text,
    failure_code text,
    failure_reason text,
    copied_file_count integer,
    copied_byte_size bigint,
    chain_id text,
    rejection_reason text,
    requested_provider_id text,
    actual_provider_name text,
    provider_source text,
    attempt_no integer,
    fallback_used boolean,
    CONSTRAINT snapshot_requests_scope_check CHECK ((scope = ANY (ARRAY['single_file'::text, 'selected_files'::text, 'directory'::text, 'whole_source'::text]))),
    CONSTRAINT snapshot_requests_source_kind_check CHECK ((source_kind = 'current_worktree'::text)),
    CONSTRAINT snapshot_requests_status_check CHECK ((status = ANY (ARRAY['requested'::text, 'approved'::text, 'rejected'::text, 'created'::text, 'failed'::text, 'deleted'::text])))
);
--;;
CREATE TABLE snapshot_usages (
    usage_id text NOT NULL,
    snapshot_id text NOT NULL,
    run_id text NOT NULL,
    token_id text NOT NULL,
    access_kind text NOT NULL,
    operation text NOT NULL,
    task_kind text,
    success boolean DEFAULT true NOT NULL,
    stale_at_use boolean DEFAULT false NOT NULL,
    current_worktree_claim boolean DEFAULT false NOT NULL,
    detail text,
    used_at text NOT NULL,
    document_id text,
    CONSTRAINT snapshot_usages_access_kind_check CHECK ((access_kind = ANY (ARRAY['access'::text, 'execution'::text])))
);
--;;
CREATE TABLE sub_groups (
    sub_group_id text NOT NULL,
    group_id text NOT NULL,
    title text NOT NULL,
    status text DEFAULT 'OPEN'::text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT sub_groups_status_check CHECK ((status = ANY (ARRAY['OPEN'::text, 'CLOSED'::text])))
);
--;;
CREATE TABLE system_paths (
    path_id text NOT NULL,
    dir text NOT NULL,
    "position" integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE system_settings (
    setting_key text NOT NULL,
    setting_value text,
    value_type text DEFAULT 'string'::text NOT NULL,
    description text,
    updated_at text NOT NULL,
    updated_by text,
    CONSTRAINT system_settings_value_type_check CHECK ((value_type = ANY (ARRAY['string'::text, 'integer'::text, 'boolean'::text, 'json'::text])))
);
--;;
CREATE TABLE system_settings_lock (
    lock_id character varying(64) NOT NULL,
    updated_at text
);
--;;
CREATE TABLE team_members (
    team_id text NOT NULL,
    user_id text NOT NULL,
    added_by text,
    created_at text NOT NULL
);
--;;
CREATE TABLE team_project_roles (
    team_id text NOT NULL,
    project_id text NOT NULL,
    role_id text NOT NULL,
    granted_by text,
    granted_at text NOT NULL
);
--;;
CREATE TABLE teams (
    team_id text NOT NULL,
    name text NOT NULL,
    created_by text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    is_active integer DEFAULT 1 NOT NULL
);
--;;
CREATE TABLE test_case_evidence (
    evidence_id text NOT NULL,
    scenario_id text NOT NULL,
    case_id text NOT NULL,
    exec_id text,
    link_state text NOT NULL,
    attachment_id bigint NOT NULL,
    kind text NOT NULL,
    content_sha256 text,
    created_by_kind text NOT NULL,
    legacy_tag text,
    state text DEFAULT 'active'::text NOT NULL,
    created_by text,
    created_at text NOT NULL,
    CONSTRAINT test_case_evidence_check CHECK (((link_state = 'bound'::text) = (exec_id IS NOT NULL))),
    CONSTRAINT test_case_evidence_created_by_kind_check CHECK ((created_by_kind = ANY (ARRAY['server'::text, 'ai'::text, 'human'::text, 'external'::text]))),
    CONSTRAINT test_case_evidence_kind_check CHECK ((kind = ANY (ARRAY['input'::text, 'log'::text, 'output'::text, 'screenshot'::text, 'file'::text, 'url'::text, 'manual_note'::text]))),
    CONSTRAINT test_case_evidence_link_state_check CHECK ((link_state = ANY (ARRAY['bound'::text, 'unbound'::text]))),
    CONSTRAINT test_case_evidence_state_check CHECK ((state = ANY (ARRAY['active'::text, 'delete_requested'::text, 'deleted'::text])))
);
--;;
CREATE TABLE test_case_remarks (
    remark_id character varying(64) NOT NULL,
    doc_id character varying(191) NOT NULL,
    case_id character varying(191) NOT NULL,
    author_kind character varying(16) NOT NULL,
    author_name character varying(200) DEFAULT ''::character varying NOT NULL,
    phase character varying(16) NOT NULL,
    state character varying(16) DEFAULT 'open'::character varying NOT NULL,
    body text NOT NULL,
    ai_reply text,
    created_at character varying(64) NOT NULL,
    updated_at character varying(64) NOT NULL,
    resolved_at character varying(64),
    scenario_id text,
    scenario_case_id text
);
--;;
CREATE TABLE test_case_reviews (
    review_id text NOT NULL,
    case_id text NOT NULL,
    scenario_id text NOT NULL,
    exec_id text,
    definition_version integer NOT NULL,
    verdict text NOT NULL,
    note text,
    reviewer_kind text NOT NULL,
    reviewer_name text,
    review_round_ref text,
    legacy_record text,
    created_at text NOT NULL,
    CONSTRAINT test_case_reviews_definition_version_check CHECK ((definition_version >= 1)),
    CONSTRAINT test_case_reviews_reviewer_kind_check CHECK ((reviewer_kind = ANY (ARRAY['ai'::text, 'human'::text]))),
    CONSTRAINT test_case_reviews_verdict_check CHECK ((verdict = ANY (ARRAY['pass'::text, 'fail'::text])))
);
--;;
CREATE TABLE test_case_runs (
    exec_id text NOT NULL,
    case_id text NOT NULL,
    scenario_id text NOT NULL,
    definition_version integer NOT NULL,
    attempt_id text,
    actor_kind text NOT NULL,
    actor_name text,
    state text NOT NULL,
    outcome text,
    broken_reason text,
    skip_reason text,
    actual text,
    exit_code integer,
    duration_ms integer,
    output_tail text,
    source_commit text,
    source_dirty integer,
    basis_id text,
    basis_detail text,
    engine_job_id text,
    legacy_record text,
    idempotency_key text,
    started_at text NOT NULL,
    finished_at text,
    actor_ref text,
    CONSTRAINT test_case_runs_actor_kind_check CHECK ((actor_kind = ANY (ARRAY['ai'::text, 'human'::text, 'server'::text, 'external'::text]))),
    CONSTRAINT test_case_runs_check CHECK (((state = 'done'::text) = (outcome IS NOT NULL))),
    CONSTRAINT test_case_runs_definition_version_check CHECK ((definition_version >= 1)),
    CONSTRAINT test_case_runs_outcome_check CHECK ((outcome = ANY (ARRAY['pass'::text, 'fail'::text]))),
    CONSTRAINT test_case_runs_source_dirty_check CHECK ((source_dirty = ANY (ARRAY[0, 1]))),
    CONSTRAINT test_case_runs_state_check CHECK ((state = ANY (ARRAY['running'::text, 'done'::text, 'broken'::text, 'skipped'::text, 'cancelled'::text])))
);
--;;
CREATE TABLE test_case_versions (
    case_id text NOT NULL,
    definition_version integer NOT NULL,
    title text DEFAULT ''::text NOT NULL,
    required integer DEFAULT 1 NOT NULL,
    content text,
    case_procedure text,
    expected text,
    check_method text NOT NULL,
    checker text,
    run_command text,
    run_cwd text,
    automation_ref text,
    timeout_sec integer,
    input text,
    check_points text,
    test_assets text,
    changed_by text,
    changed_at text NOT NULL,
    change_note text,
    source_revision text,
    restored integer DEFAULT 1 NOT NULL,
    CONSTRAINT test_case_versions_check_method_check CHECK ((check_method = ANY (ARRAY['code'::text, 'manual'::text]))),
    CONSTRAINT test_case_versions_checker_check CHECK ((checker = ANY (ARRAY['ai'::text, 'human'::text, 'external'::text]))),
    CONSTRAINT test_case_versions_definition_version_check CHECK ((definition_version >= 1)),
    CONSTRAINT test_case_versions_required_check CHECK ((required = ANY (ARRAY[0, 1]))),
    CONSTRAINT test_case_versions_restored_check CHECK ((restored = ANY (ARRAY[0, 1])))
);
--;;
CREATE TABLE test_cases (
    case_id text NOT NULL,
    scenario_id text NOT NULL,
    case_label text NOT NULL,
    order_no integer DEFAULT 0 NOT NULL,
    title text DEFAULT ''::text NOT NULL,
    category text,
    content text,
    case_procedure text,
    expected text,
    check_method text NOT NULL,
    checker text,
    run_command text,
    run_cwd text,
    automation_ref text,
    timeout_sec integer,
    input text,
    check_points text,
    test_assets text,
    required integer DEFAULT 1 NOT NULL,
    definition_version integer DEFAULT 1 NOT NULL,
    state text DEFAULT 'active'::text NOT NULL,
    removed_at text,
    removed_by text,
    created_by text,
    created_at text NOT NULL,
    updated_by text,
    updated_at text NOT NULL,
    CONSTRAINT test_cases_check_method_check CHECK ((check_method = ANY (ARRAY['code'::text, 'manual'::text]))),
    CONSTRAINT test_cases_checker_check CHECK ((checker = ANY (ARRAY['ai'::text, 'human'::text, 'external'::text]))),
    CONSTRAINT test_cases_definition_version_check CHECK ((definition_version >= 1)),
    CONSTRAINT test_cases_required_check CHECK ((required = ANY (ARRAY[0, 1]))),
    CONSTRAINT test_cases_state_check CHECK ((state = ANY (ARRAY['active'::text, 'removed'::text])))
);
--;;
CREATE TABLE test_run_cases (
    id integer NOT NULL,
    run_id text NOT NULL,
    kind text DEFAULT 'case'::text NOT NULL,
    case_no text NOT NULL,
    case_title text NOT NULL,
    cmd text NOT NULL,
    expect text NOT NULL,
    result text,
    exit_code integer,
    duration_ms integer,
    output_tail text,
    finished_at text,
    assert_mode text,
    actual text,
    comparison_result text,
    case_status text,
    case_meta text,
    CONSTRAINT test_run_cases_kind_check CHECK ((kind = ANY (ARRAY['case'::text, 'setup'::text, 'service'::text, 'wait'::text, 'teardown'::text]))),
    CONSTRAINT test_run_cases_result_check CHECK ((result = ANY (ARRAY['pass'::text, 'fail'::text, 'timeout'::text])))
);
--;;
CREATE SEQUENCE test_run_cases_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE test_run_cases_id_seq OWNED BY test_run_cases.id;
--;;
CREATE TABLE test_runs (
    run_id text NOT NULL,
    doc_id text NOT NULL,
    revision_no integer NOT NULL,
    status text NOT NULL,
    triggered_via text NOT NULL,
    runner_id text NOT NULL,
    case_total integer DEFAULT 0 NOT NULL,
    case_passed integer DEFAULT 0 NOT NULL,
    case_failed integer DEFAULT 0 NOT NULL,
    error text,
    picked_at text,
    started_at text,
    finished_at text,
    port integer,
    tsr_doc_id text,
    created_at text NOT NULL,
    source_root text,
    source_root_kind text,
    locale text,
    failure_origin text,
    failure_origin_reviewer_id text,
    failure_origin_findings text,
    failure_origin_comment text,
    failure_origin_reviewed_at timestamp without time zone,
    failure_origin_ai_run_id text,
    failure_origin_actual_provider_id text,
    failure_origin_actual_provider_name text,
    contract_version integer,
    overall text,
    result_meta text,
    CONSTRAINT test_runs_status_check CHECK ((status = ANY (ARRAY['running'::text, 'passed'::text, 'failed'::text, 'cancelling'::text, 'cancelled'::text]))),
    CONSTRAINT test_runs_triggered_via_check CHECK ((triggered_via = ANY (ARRAY['ui'::text, 'token'::text, 'chat'::text])))
);
--;;
CREATE TABLE test_scenario_approvals (
    snapshot_id text NOT NULL,
    scenario_id text NOT NULL,
    change_seq integer NOT NULL,
    approval_kind text NOT NULL,
    cases text NOT NULL,
    approved_by text,
    approved_at text NOT NULL,
    CONSTRAINT test_scenario_approvals_approval_kind_check CHECK ((approval_kind = ANY (ARRAY['review_pass'::text, 'review_exhausted_continue'::text, 'no_review'::text, 'human'::text, 'migrated'::text]))),
    CONSTRAINT test_scenario_approvals_change_seq_check CHECK ((change_seq >= 0))
);
--;;
CREATE TABLE test_scenario_requests (
    scenario_id text NOT NULL,
    operation text NOT NULL,
    idempotency_key text NOT NULL,
    request_sha256 text NOT NULL,
    result text,
    created_at text NOT NULL,
    CONSTRAINT test_scenario_requests_operation_check CHECK ((operation = ANY (ARRAY['cases'::text, 'runs'::text, 'result'::text, 'evidence'::text])))
);
--;;
CREATE TABLE test_scenarios (
    scenario_id text NOT NULL,
    flow_id text NOT NULL,
    node_key text NOT NULL,
    anchor_doc_id text NOT NULL,
    title text DEFAULT ''::text NOT NULL,
    created_via text NOT NULL,
    change_seq integer DEFAULT 0 NOT NULL,
    approved_snapshot_id text,
    migrated_from text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT test_scenarios_change_seq_check CHECK ((change_seq >= 0)),
    CONSTRAINT test_scenarios_created_via_check CHECK ((created_via = ANY (ARRAY['card_cycle'::text, 'human'::text, 'migration'::text])))
);
--;;
CREATE TABLE token_blacklist (
    jti text NOT NULL,
    user_id text NOT NULL,
    revoked_at text NOT NULL,
    expires_at text NOT NULL
);
--;;
CREATE TABLE tokens (
    token_id text NOT NULL,
    hash text NOT NULL,
    pepper_id text NOT NULL,
    project text NOT NULL,
    group_id text,
    doc_ref text,
    action_scope text NOT NULL,
    issued_to text NOT NULL,
    created_at text NOT NULL,
    expires_at text NOT NULL,
    consumed_at text,
    revoked_at text,
    scratch_dir text,
    dry_run_count integer DEFAULT 0 NOT NULL,
    continuation_target_seq integer,
    continuation_review_mode integer DEFAULT 0 NOT NULL,
    continuation_locale text,
    merge_id integer,
    continuation_instruction_mode text,
    provider_id text,
    ai_run_id text,
    continuation_auto_approve_item_seqs text,
    revoke_claim text,
    source_access text,
    failure_origin_target_run_id text,
    failure_origin_before_marker timestamp without time zone,
    command_access text,
    client_device text,
    CONSTRAINT tokens_action_scope_check CHECK ((action_scope = ANY (ARRAY['new'::text, 'edit'::text, 'workflow_decide'::text, 'review'::text, 'test_run'::text, 'workflow_sequence_edit'::text, 'resolve_conflict'::text, 'chat'::text, 'failure_origin_review'::text, 'resolve_base_dirty'::text]))),
    CONSTRAINT tokens_command_access_check CHECK ((command_access = 'execute'::text)),
    CONSTRAINT tokens_source_access_check CHECK ((source_access = ANY (ARRAY['read'::text, 'read_write'::text])))
);
--;;
CREATE TABLE tr2_approval_attempts (
    id bigint NOT NULL,
    attempt_id character varying(64) NOT NULL,
    request_key character varying(64),
    tr2_doc_id character varying(191) NOT NULL,
    project_id character varying(191) NOT NULL,
    group_id character varying(191) NOT NULL,
    document_revision integer NOT NULL,
    document_etag text,
    approval_round integer NOT NULL,
    actor_user_id character varying(191) NOT NULL,
    spec_fingerprint character varying(64) NOT NULL,
    baseline_fingerprint character varying(71) NOT NULL,
    live_fingerprint character varying(71),
    state character varying(32) NOT NULL,
    phase character varying(32) NOT NULL,
    result_code character varying(64),
    error_code character varying(64),
    error_detail text,
    precheck_json text,
    apply_json text,
    validation_json text,
    commit_json text,
    ledger_json text,
    backup_bundle_id character varying(64),
    pre_apply_head_sha character varying(40),
    commit_sha character varying(40),
    ledger_row_id integer,
    started_at text NOT NULL,
    heartbeat_at text NOT NULL,
    finished_at text,
    updated_at text NOT NULL,
    CONSTRAINT tr2_approval_attempts_state_check CHECK (((state)::text = ANY ((ARRAY['in_progress'::character varying, 'succeeded'::character varying, 'failed'::character varying, 'recovery_required'::character varying])::text[])))
);
--;;
CREATE SEQUENCE tr2_approval_attempts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE tr2_approval_attempts_id_seq OWNED BY tr2_approval_attempts.id;
--;;
CREATE TABLE tr_commit_ledger (
    id integer NOT NULL,
    group_id text NOT NULL,
    doc_id text NOT NULL,
    state text DEFAULT 'no_commit'::text NOT NULL,
    commit_sha text,
    commit_subject text,
    skip_reason text,
    cancel_commit text,
    cancel_reason text,
    canceled_at text,
    cancel_attempt_log text DEFAULT '[]'::text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    restored_from_id integer,
    reopened_terminal_at text,
    attempt_id text,
    node_key text,
    CONSTRAINT tr_commit_ledger_cancel_reason_check CHECK (((cancel_reason IS NULL) OR (cancel_reason = 'empty_revert'::text))),
    CONSTRAINT tr_commit_ledger_check CHECK (((commit_sha IS NULL) = (state = 'no_commit'::text))),
    CONSTRAINT tr_commit_ledger_check1 CHECK (((skip_reason IS NULL) OR (state = 'no_commit'::text))),
    CONSTRAINT tr_commit_ledger_check2 CHECK (((cancel_commit IS NULL) OR (state = 'canceled'::text))),
    CONSTRAINT tr_commit_ledger_check3 CHECK (((cancel_reason IS NULL) OR (state = 'canceled'::text))),
    CONSTRAINT tr_commit_ledger_check4 CHECK (((canceled_at IS NULL) OR (state = 'canceled'::text))),
    CONSTRAINT tr_commit_ledger_skip_reason_check CHECK (((skip_reason IS NULL) OR (skip_reason = ANY (ARRAY['no_changes'::text, 'artifacts_only'::text, 'git_inactive'::text, 'no_worktree'::text, 'git_busy'::text, 'commit_failed'::text])))),
    CONSTRAINT tr_commit_ledger_state_check CHECK ((state = ANY (ARRAY['no_commit'::text, 'live'::text, 'canceled'::text])))
);
--;;
CREATE SEQUENCE tr_commit_ledger_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE tr_commit_ledger_id_seq OWNED BY tr_commit_ledger.id;
--;;
CREATE TABLE tr_history_recovery (
    id bigint NOT NULL,
    recovery_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    doc_id text NOT NULL,
    operation text NOT NULL,
    source_ledger_row_id bigint NOT NULL,
    phase text NOT NULL,
    pre_git_head_sha text,
    git_commit_sha text,
    resolution text,
    error_detail text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT tr_history_recovery_operation_check CHECK ((operation = 'reapply'::text)),
    CONSTRAINT tr_history_recovery_phase_check CHECK ((phase = ANY (ARRAY['prepared'::text, 'git_applied'::text, 'recovery_required'::text, 'resolved'::text]))),
    CONSTRAINT tr_history_recovery_resolution_check CHECK (((resolution IS NULL) OR (resolution = ANY (ARRAY['ledger_completed'::text, 'compensated'::text]))))
);
--;;
CREATE SEQUENCE tr_history_recovery_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE tr_history_recovery_id_seq OWNED BY tr_history_recovery.id;
--;;
CREATE TABLE tr_self_check_anchor_tokens (
    token_id text NOT NULL,
    anchor_id text NOT NULL,
    created_at text NOT NULL
);
--;;
CREATE TABLE tr_self_check_anchors (
    anchor_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    prev_doc_ref text,
    open_key character varying(64),
    tr_doc_id text,
    state character varying(16) NOT NULL,
    base_commit character varying(64),
    reason text,
    first_token_id text,
    created_at text NOT NULL,
    linked_at text,
    CONSTRAINT tr_self_check_anchors_check CHECK (((((state)::text = 'recorded'::text) AND (base_commit IS NOT NULL)) OR (((state)::text = 'none'::text) AND (base_commit IS NULL)))),
    CONSTRAINT tr_self_check_anchors_open_key_check CHECK (((open_key IS NULL) OR ((open_key)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT tr_self_check_anchors_state_check CHECK (((state)::text = ANY ((ARRAY['recorded'::character varying, 'none'::character varying])::text[])))
);
--;;
CREATE TABLE tr_self_check_capacity_lock (
    lock_id character varying(64) NOT NULL,
    updated_at text
);
--;;
CREATE TABLE tr_self_check_owner_scopes (
    scope_id text NOT NULL,
    ai_run_id text NOT NULL,
    hop_id text NOT NULL,
    provider_attempt_id text NOT NULL,
    owner_token_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    closed_at text,
    cancel_requested integer DEFAULT 0 NOT NULL,
    close_reason text
);
--;;
CREATE TABLE tr_self_check_run_progress (
    self_check_run_id character varying(191) NOT NULL,
    scope_id character varying(191) NOT NULL,
    ai_run_id character varying(191) NOT NULL,
    hop_id character varying(191) NOT NULL,
    provider_attempt_id character varying(191) NOT NULL,
    owner_token_id character varying(191) NOT NULL,
    project_id character varying(191) NOT NULL,
    group_id character varying(191) NOT NULL,
    progress_seq bigint DEFAULT 1 NOT NULL,
    output_bytes bigint DEFAULT 0 NOT NULL,
    state_rank integer DEFAULT 0 NOT NULL,
    status character varying(191) DEFAULT 'pending'::character varying NOT NULL,
    event_kind character varying(191) DEFAULT 'created'::character varying NOT NULL,
    progress_at character varying(191) NOT NULL
);
--;;
CREATE TABLE tr_self_check_runs (
    self_check_run_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    tr_doc_id text,
    requested_by text,
    policy_version text NOT NULL,
    program text NOT NULL,
    args_json text NOT NULL,
    resolved_executable_path text NOT NULL,
    resolved_executable_name text NOT NULL,
    executable_origin text NOT NULL,
    cwd_relative text NOT NULL,
    timeout_seconds integer NOT NULL,
    env_keys_json text NOT NULL,
    status text NOT NULL,
    active_key character varying(64),
    exit_code integer,
    timed_out integer DEFAULT 0 NOT NULL,
    cancel_requested integer DEFAULT 0 NOT NULL,
    stdout_tail text,
    stderr_tail text,
    source_head_before text,
    source_head_after text,
    source_branch_before text,
    source_branch_after text,
    source_refs_hash_before character varying(64),
    source_refs_hash_after character varying(64),
    source_index_hash_before character varying(64),
    source_index_hash_after character varying(64),
    source_status_hash_before character varying(64),
    source_status_hash_after character varying(64),
    index_lock_before integer,
    index_lock_after integer,
    source_changed_during_run integer DEFAULT 0 NOT NULL,
    worktree_state_changed integer DEFAULT 0 NOT NULL,
    source_lock_holder text,
    process_owner_kind text,
    target_pid bigint,
    target_start_identity text,
    supervisor_pid bigint,
    supervisor_start_identity text,
    recovery_state text DEFAULT 'none'::text NOT NULL,
    recovery_reason text,
    error_code text,
    cleanup_pending integer DEFAULT 0 NOT NULL,
    cleanup_error text,
    created_at text NOT NULL,
    started_at text,
    finished_at text,
    updated_at text NOT NULL,
    owner_token_id text,
    draft_doc_ref text,
    linked_at text,
    owner_instance_id text,
    owner_marker text,
    attempt_id text,
    input_commit text,
    result_summary text,
    environment_evidence text,
    host_node_key text,
    cpu_reservation integer,
    cpu_share_requested integer,
    enqueued_at text,
    snapshot_path text,
    queue_key text,
    queue_lease_owner text,
    queue_lease_until text,
    queue_requeue_count integer DEFAULT 0 NOT NULL,
    queue_order text,
    queue_claimed_at text,
    verify_stage_key text,
    verify_max_runs integer,
    verify_timeout_sec integer,
    verify_started_count integer DEFAULT 0 NOT NULL,
    command_ram_mb integer,
    copy_key text,
    CONSTRAINT ck_selfcheck_owner CHECK (((tr_doc_id IS NOT NULL) OR ((owner_token_id IS NOT NULL) AND (draft_doc_ref IS NOT NULL)))),
    CONSTRAINT tr_self_check_runs_active_key_check CHECK (((active_key IS NULL) OR ((active_key)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT tr_self_check_runs_cancel_requested_check CHECK ((cancel_requested = ANY (ARRAY[0, 1]))),
    CONSTRAINT tr_self_check_runs_cleanup_pending_check CHECK ((cleanup_pending = ANY (ARRAY[0, 1]))),
    CONSTRAINT tr_self_check_runs_index_lock_after_check CHECK (((index_lock_after IS NULL) OR (index_lock_after = ANY (ARRAY[0, 1])))),
    CONSTRAINT tr_self_check_runs_index_lock_before_check CHECK (((index_lock_before IS NULL) OR (index_lock_before = ANY (ARRAY[0, 1])))),
    CONSTRAINT tr_self_check_runs_queue_requeue_count_check CHECK ((queue_requeue_count >= 0)),
    CONSTRAINT tr_self_check_runs_recovery_state_check CHECK ((recovery_state = ANY (ARRAY['none'::text, 'recovering'::text, 'incomplete'::text, 'recovered'::text]))),
    CONSTRAINT tr_self_check_runs_source_changed_during_run_check CHECK ((source_changed_during_run = ANY (ARRAY[0, 1]))),
    CONSTRAINT tr_self_check_runs_source_index_hash_after_check CHECK (((source_index_hash_after IS NULL) OR ((source_index_hash_after)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT tr_self_check_runs_source_index_hash_before_check CHECK (((source_index_hash_before IS NULL) OR ((source_index_hash_before)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT tr_self_check_runs_source_refs_hash_after_check CHECK (((source_refs_hash_after IS NULL) OR ((source_refs_hash_after)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT tr_self_check_runs_source_refs_hash_before_check CHECK (((source_refs_hash_before IS NULL) OR ((source_refs_hash_before)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT tr_self_check_runs_source_status_hash_after_check CHECK (((source_status_hash_after IS NULL) OR ((source_status_hash_after)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT tr_self_check_runs_source_status_hash_before_check CHECK (((source_status_hash_before IS NULL) OR ((source_status_hash_before)::text ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT tr_self_check_runs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'pending'::text, 'running'::text, 'completed'::text, 'failed'::text, 'cancelled'::text]))),
    CONSTRAINT tr_self_check_runs_timed_out_check CHECK ((timed_out = ANY (ARRAY[0, 1]))),
    CONSTRAINT tr_self_check_runs_timeout_seconds_check CHECK ((timeout_seconds > 0)),
    CONSTRAINT tr_self_check_runs_worktree_state_changed_check CHECK ((worktree_state_changed = ANY (ARRAY[0, 1])))
);
--;;
CREATE TABLE tv_scenarios (
    id integer NOT NULL,
    tv_doc_id text NOT NULL,
    scenario_idx integer NOT NULL,
    source text DEFAULT 'worker'::text NOT NULL,
    title text NOT NULL,
    result text,
    note text,
    disabled integer DEFAULT 0 NOT NULL,
    disabled_reason text,
    meta text,
    updated_at text NOT NULL
);
--;;
CREATE SEQUENCE tv_scenarios_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE tv_scenarios_id_seq OWNED BY tv_scenarios.id;
--;;
CREATE TABLE user_ai_defaults (
    user_id text NOT NULL,
    provider_id text,
    updated_at text NOT NULL
);
--;;
CREATE TABLE user_ai_order (
    user_id text NOT NULL,
    provider_id text NOT NULL,
    sort_order integer NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE user_ai_preferences (
    user_id text NOT NULL,
    title_provider character varying(191) DEFAULT 'auto'::character varying NOT NULL,
    repeat_count_max integer,
    updated_at character varying(64) NOT NULL
);
--;;
CREATE TABLE user_ai_role_defaults (
    user_id text NOT NULL,
    instruction_kind text NOT NULL,
    instruction_provider_id text,
    instruction_provider_name text,
    execution_kind text NOT NULL,
    execution_provider_id text,
    execution_provider_name text,
    review_kind text NOT NULL,
    review_provider_id text,
    review_provider_name text,
    setup_completed_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT user_ai_role_defaults_check CHECK ((((instruction_kind = 'assigned'::text) AND (instruction_provider_id IS NOT NULL) AND (TRIM(BOTH FROM instruction_provider_id) <> ''::text)) OR ((instruction_kind = 'not_used'::text) AND (instruction_provider_id IS NULL) AND (instruction_provider_name IS NULL)))),
    CONSTRAINT user_ai_role_defaults_check1 CHECK ((((execution_kind = 'assigned'::text) AND (execution_provider_id IS NOT NULL) AND (TRIM(BOTH FROM execution_provider_id) <> ''::text)) OR ((execution_kind = 'not_used'::text) AND (execution_provider_id IS NULL) AND (execution_provider_name IS NULL)))),
    CONSTRAINT user_ai_role_defaults_check2 CHECK ((((review_kind = 'assigned'::text) AND (review_provider_id IS NOT NULL) AND (TRIM(BOTH FROM review_provider_id) <> ''::text)) OR ((review_kind = 'not_used'::text) AND (review_provider_id IS NULL) AND (review_provider_name IS NULL)))),
    CONSTRAINT user_ai_role_defaults_execution_kind_check CHECK ((execution_kind = ANY (ARRAY['assigned'::text, 'not_used'::text]))),
    CONSTRAINT user_ai_role_defaults_instruction_kind_check CHECK ((instruction_kind = ANY (ARRAY['assigned'::text, 'not_used'::text]))),
    CONSTRAINT user_ai_role_defaults_review_kind_check CHECK ((review_kind = ANY (ARRAY['assigned'::text, 'not_used'::text])))
);
--;;
CREATE TABLE user_canvas_width (
    user_id text NOT NULL,
    width double precision NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE user_card_layout (
    user_id text NOT NULL,
    preference text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE user_card_run_defaults (
    user_id text NOT NULL,
    time_limit_sec integer,
    verify_run_sec integer,
    ai_judge_run_sec integer,
    code_case_timeout_sec integer,
    updated_at character varying(64) NOT NULL,
    verify_max_runs integer,
    ai_judge_runs integer,
    restart integer,
    review_count integer,
    after_review_exhausted_run character varying(16),
    after_review_exhausted_test character varying(16),
    review_count_test integer
);
--;;
CREATE TABLE user_chat_command_policy (
    user_id text NOT NULL,
    command_policy text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT user_chat_command_policy_command_policy_check CHECK ((command_policy = ANY (ARRAY['always_approve'::text, 'user_approval'::text, 'reject'::text])))
);
--;;
CREATE TABLE user_chat_execution_limits (
    user_id text NOT NULL,
    timeout_seconds integer,
    command_timeout_seconds integer,
    card_followup_limit integer,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT user_chat_execution_limits_card_followup_limit_check CHECK (((card_followup_limit >= 0) AND (card_followup_limit <= 10))),
    CONSTRAINT user_chat_execution_limits_command_timeout_seconds_check CHECK (((command_timeout_seconds >= 0) AND (command_timeout_seconds <= 1800))),
    CONSTRAINT user_chat_execution_limits_timeout_seconds_check CHECK (((timeout_seconds >= 60) AND (timeout_seconds <= 604800)))
);
--;;
CREATE TABLE user_chat_flow_provider (
    user_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    provider_id text,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE user_chat_settings (
    user_id text NOT NULL,
    send_action text NOT NULL,
    context_mode text NOT NULL,
    context_turns integer NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    checkpoint_max_turns integer DEFAULT 10 NOT NULL,
    CONSTRAINT user_chat_settings_context_mode_check CHECK ((context_mode = ANY (ARRAY['recent'::text, 'all'::text, 'checkpoint'::text, 'checkpoint_recent'::text]))),
    CONSTRAINT user_chat_settings_context_turns_check CHECK ((context_turns >= 1)),
    CONSTRAINT user_chat_settings_send_action_check CHECK ((send_action = ANY (ARRAY['copy_mention'::text, 'invoke_ai'::text, 'none'::text])))
);
--;;
CREATE TABLE user_chat_source_access (
    user_id text NOT NULL,
    project_id text NOT NULL,
    group_id text NOT NULL,
    source_access_mode text NOT NULL,
    one_shot_token_id text,
    one_shot_claimed_at text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT ck_ucsa_group_marker CHECK (((one_shot_token_id IS NULL) = (one_shot_claimed_at IS NULL))),
    CONSTRAINT ck_ucsa_group_mode CHECK ((source_access_mode = ANY (ARRAY['read_only'::text, 'execute'::text, 'edit'::text, 'edit_once'::text])))
);
--;;
CREATE TABLE user_chat_source_access_legacy_177 (
    user_id text NOT NULL,
    source_access_mode text NOT NULL,
    one_shot_token_id text,
    one_shot_claimed_at text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT user_chat_source_access_check CHECK (((one_shot_token_id IS NULL) = (one_shot_claimed_at IS NULL))),
    CONSTRAINT user_chat_source_access_source_access_mode_check CHECK ((source_access_mode = ANY (ARRAY['read_only'::text, 'edit'::text, 'edit_once'::text])))
);
--;;
CREATE TABLE user_conversation_settings (
    user_id text NOT NULL,
    doc_id text NOT NULL,
    provider_id text,
    context_checkpoint_seq integer,
    updated_at text NOT NULL,
    context_checkpoint_kind text,
    timeout_minutes integer,
    timeout_seconds integer,
    command_timeout_seconds integer,
    card_followup_limit integer,
    CONSTRAINT user_conversation_settings_card_followup_limit_check CHECK (((card_followup_limit >= 0) AND (card_followup_limit <= 10))),
    CONSTRAINT user_conversation_settings_command_timeout_seconds_check CHECK (((command_timeout_seconds >= 0) AND (command_timeout_seconds <= 1800))),
    CONSTRAINT user_conversation_settings_timeout_minutes_check CHECK (((timeout_minutes >= 1) AND (timeout_minutes <= 10080))),
    CONSTRAINT user_conversation_settings_timeout_seconds_check CHECK (((timeout_seconds >= 60) AND (timeout_seconds <= 604800)))
);
--;;
CREATE TABLE user_designer_font_scale (
    user_id text NOT NULL,
    scale_all integer NOT NULL,
    scale_chat integer NOT NULL,
    scale_document integer NOT NULL,
    scale_panel integer NOT NULL,
    scale_code integer NOT NULL,
    scale_terminal integer NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE user_designer_layout (
    user_id text NOT NULL,
    left_width integer NOT NULL,
    right_width integer NOT NULL,
    bottom_height integer NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE user_designer_theme (
    user_id text NOT NULL,
    taskbar_style text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE user_designer_view (
    user_id text NOT NULL,
    hide_project integer NOT NULL,
    hide_file integer NOT NULL,
    hide_palette integer NOT NULL,
    hide_conversation integer NOT NULL,
    hide_git integer NOT NULL,
    start_density text NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    right_tab_order text DEFAULT 'conversation,palette,git,file'::text NOT NULL,
    right_tab_floating text DEFAULT 'file'::text NOT NULL
);
--;;
CREATE TABLE user_policy_sections (
    user_id text NOT NULL,
    section character varying(32) NOT NULL,
    body text NOT NULL,
    enabled integer,
    provider_id text,
    updated_at character varying(64) NOT NULL
);
--;;
CREATE TABLE user_project_roles (
    user_id text NOT NULL,
    project_id text NOT NULL,
    role_id text NOT NULL,
    granted_at text NOT NULL,
    granted_by text
);
--;;
CREATE TABLE user_project_roles_legacy_0090 (
    user_id text NOT NULL,
    project_id text NOT NULL,
    role_id text NOT NULL,
    granted_at text,
    granted_by text,
    copied_at text NOT NULL
);
--;;
CREATE TABLE user_question_policies (
    user_id text NOT NULL,
    body text NOT NULL,
    updated_at character varying(64) NOT NULL
);
--;;
CREATE TABLE user_quick_messages (
    id integer NOT NULL,
    user_id text NOT NULL,
    title text NOT NULL,
    message text NOT NULL,
    kind text NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE SEQUENCE user_quick_messages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE user_quick_messages_id_seq OWNED BY user_quick_messages.id;
--;;
CREATE TABLE user_ui_settings (
    user_id text NOT NULL,
    ai_finished_card_retention_minutes integer NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT user_ui_settings_ai_finished_card_retention_minutes_check CHECK ((ai_finished_card_retention_minutes = ANY (ARRAY['-1'::integer, 0, 30, 60, 120, 180, 360, 720, 1440])))
);
--;;
CREATE TABLE user_voice_settings (
    user_id text NOT NULL,
    voice_action text NOT NULL,
    voice_service text NOT NULL,
    voice_model text NOT NULL,
    voice_realtime integer NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE TABLE users (
    user_id text NOT NULL,
    username text NOT NULL,
    email text NOT NULL,
    password text NOT NULL,
    totp_secret text,
    is_active integer DEFAULT 1 NOT NULL,
    is_admin integer DEFAULT 0 NOT NULL,
    first_login_required integer DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    totp_failed_count integer DEFAULT 0 NOT NULL,
    totp_locked_until text,
    login_failed_count integer DEFAULT 0 NOT NULL,
    login_locked_until text,
    last_login_at text,
    invited_at text,
    invite_token_hash text,
    invite_expires_at text,
    authz_version integer DEFAULT 0 NOT NULL,
    auth_source character varying(8) DEFAULT 'local'::character varying NOT NULL,
    display_name character varying(100),
    CONSTRAINT users_auth_source_check CHECK (((auth_source)::text = ANY ((ARRAY['local'::character varying, 'os'::character varying])::text[])))
);
--;;
CREATE VIEW v_tv_progress AS
SELECT
    NULL::text AS doc_id,
    NULL::text AS project_id,
    NULL::text AS module,
    NULL::text AS group_id,
    NULL::text AS title,
    NULL::text AS status,
    NULL::text AS tv_type,
    NULL::text AS pass_criteria,
    NULL::text AS worker_tier,
    NULL::text AS tv_clear_scope,
    NULL::text AS tv_progress_note,
    NULL::text AS tv_baseline_doc_id,
    NULL::text AS tv_re_run_reason,
    NULL::bigint AS scenario_total,
    NULL::bigint AS scenario_active,
    NULL::bigint AS scenario_done,
    NULL::bigint AS scenario_pass,
    NULL::bigint AS scenario_fail,
    NULL::text AS owner_id,
    NULL::text AS created_at,
    NULL::text AS updated_at;
--;;
CREATE VIEW v_tv_open AS
 SELECT doc_id,
    project_id,
    module,
    group_id,
    title,
    status,
    tv_type,
    pass_criteria,
    worker_tier,
    tv_clear_scope,
    tv_progress_note,
    tv_baseline_doc_id,
    tv_re_run_reason,
    scenario_total,
    scenario_active,
    scenario_done,
    scenario_pass,
    scenario_fail,
    owner_id,
    created_at,
    updated_at
   FROM v_tv_progress
  WHERE (status <> ALL (ARRAY['approved'::text, 'closed'::text, 'archived'::text]));
--;;
CREATE TABLE workflow_events (
    id integer NOT NULL,
    event_type text NOT NULL,
    project_id text NOT NULL,
    group_id text,
    document_id integer,
    actor_user_id text NOT NULL,
    from_state text,
    to_state text,
    metadata text,
    created_at text DEFAULT CURRENT_TIMESTAMP NOT NULL
);
--;;
CREATE SEQUENCE workflow_events_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE workflow_events_id_seq OWNED BY workflow_events.id;
--;;
CREATE TABLE workflow_item_results (
    id integer NOT NULL,
    item_id integer NOT NULL,
    registered_path text NOT NULL,
    registered_doc_id text NOT NULL,
    status text DEFAULT 'pending_approval'::text NOT NULL,
    registered_at text NOT NULL,
    reviewed_at text,
    reviewed_by text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT workflow_item_results_status_check CHECK ((status = ANY (ARRAY['pending_approval'::text, 'approved'::text, 'rejected'::text])))
);
--;;
CREATE SEQUENCE workflow_item_results_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE workflow_item_results_id_seq OWNED BY workflow_item_results.id;
--;;
CREATE TABLE workflow_return_point_docs (
    return_point_id integer NOT NULL,
    doc_id text NOT NULL,
    seq integer NOT NULL,
    prev_status text NOT NULL,
    fingerprint text NOT NULL
);
--;;
CREATE TABLE workflow_return_points (
    id integer NOT NULL,
    group_id text NOT NULL,
    front_seq integer NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    root_prev_status text
);
--;;
CREATE SEQUENCE workflow_return_points_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE workflow_return_points_id_seq OWNED BY workflow_return_points.id;
--;;
CREATE TABLE workflow_sequence_items (
    id integer NOT NULL,
    sequence_id integer NOT NULL,
    item_seq integer NOT NULL,
    type text NOT NULL,
    label text NOT NULL,
    doc_class text NOT NULL,
    sort_order integer NOT NULL,
    result_doc_id text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    note text DEFAULT ''::text NOT NULL,
    source_doc_id text,
    source_revision_no integer,
    provider_id text,
    provider_display_name character varying(191) DEFAULT NULL::character varying,
    review_count integer DEFAULT 0 NOT NULL,
    reviewer_provider_id text,
    reviewer_provider_display_name character varying(191) DEFAULT NULL::character varying,
    pre_instruction_text text,
    pre_instruction_attachment_json text,
    source_wp_card_id character varying(128) DEFAULT NULL::character varying,
    CONSTRAINT ck_wfseq_items_provider_pair CHECK (((provider_display_name IS NULL) OR (provider_id IS NOT NULL))),
    CONSTRAINT ck_wfseq_items_reviewer_pair CHECK (((reviewer_provider_display_name IS NULL) OR (reviewer_provider_id IS NOT NULL))),
    CONSTRAINT ck_wfseq_items_source_revision CHECK (((source_revision_no IS NULL) OR (source_doc_id IS NOT NULL)))
);
--;;
CREATE SEQUENCE workflow_sequence_items_new_id_seq1
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE workflow_sequence_items_new_id_seq1 OWNED BY workflow_sequence_items.id;
--;;
CREATE TABLE workflow_sequences (
    id integer NOT NULL,
    doc_id text NOT NULL,
    head_advanced_at text,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
--;;
CREATE SEQUENCE workflow_sequences_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
--;;
ALTER SEQUENCE workflow_sequences_id_seq OWNED BY workflow_sequences.id;
--;;
CREATE TABLE workspace_ai_allowlist (
    workspace_id text NOT NULL,
    resource_type text NOT NULL,
    resource_id text NOT NULL,
    status text DEFAULT 'approved'::text NOT NULL,
    source text DEFAULT 'admin'::text NOT NULL,
    requested_by text,
    decided_by text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT workspace_ai_allowlist_resource_type_check CHECK ((resource_type = ANY (ARRAY['provider'::text, 'agent'::text]))),
    CONSTRAINT workspace_ai_allowlist_source_check CHECK ((source = ANY (ARRAY['admin'::text, 'request'::text]))),
    CONSTRAINT workspace_ai_allowlist_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text, 'revoked'::text])))
);
--;;
CREATE TABLE workspace_members (
    workspace_id text NOT NULL,
    user_id text NOT NULL,
    role text NOT NULL,
    added_by text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT workspace_members_role_check CHECK ((role = ANY (ARRAY['owner'::text, 'admin'::text, 'member'::text])))
);
--;;
CREATE TABLE workspace_project_access (
    project_id text NOT NULL,
    user_id text NOT NULL,
    workspace_id text NOT NULL,
    access text NOT NULL,
    updated_by text,
    updated_at text NOT NULL,
    CONSTRAINT workspace_project_access_access_check CHECK ((access = ANY (ARRAY['admin'::text, 'dev'::text, 'review'::text, 'none'::text])))
);
--;;
CREATE TABLE workspace_role_permissions (
    workspace_role text NOT NULL,
    permission_id text NOT NULL,
    CONSTRAINT workspace_role_permissions_workspace_role_check CHECK ((workspace_role = ANY (ARRAY['owner'::text, 'admin'::text, 'member'::text])))
);
--;;
CREATE TABLE workspace_teams (
    workspace_id text NOT NULL,
    team_id text NOT NULL,
    role text DEFAULT 'member'::text NOT NULL,
    added_by text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT workspace_teams_role_check CHECK ((role = ANY (ARRAY['admin'::text, 'member'::text])))
);
--;;
CREATE TABLE workspaces (
    workspace_id text NOT NULL,
    name text NOT NULL,
    name_key text NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    is_default integer DEFAULT 0 NOT NULL,
    ai_policy_mode text DEFAULT 'off'::text NOT NULL,
    project_create_policy text DEFAULT 'owner_admin'::text NOT NULL,
    default_access_owner text DEFAULT 'admin'::text NOT NULL,
    default_access_admin text DEFAULT 'dev'::text NOT NULL,
    default_access_member text DEFAULT 'none'::text NOT NULL,
    created_by text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT workspaces_ai_policy_mode_check CHECK ((ai_policy_mode = ANY (ARRAY['off'::text, 'allowlist'::text]))),
    CONSTRAINT workspaces_default_access_admin_check CHECK ((default_access_admin = ANY (ARRAY['admin'::text, 'dev'::text, 'review'::text, 'none'::text]))),
    CONSTRAINT workspaces_default_access_member_check CHECK ((default_access_member = ANY (ARRAY['admin'::text, 'dev'::text, 'review'::text, 'none'::text]))),
    CONSTRAINT workspaces_default_access_owner_check CHECK ((default_access_owner = ANY (ARRAY['admin'::text, 'dev'::text, 'review'::text, 'none'::text]))),
    CONSTRAINT workspaces_is_default_check CHECK ((is_default = ANY (ARRAY[0, 1]))),
    CONSTRAINT workspaces_project_create_policy_check CHECK ((project_create_policy = ANY (ARRAY['owner'::text, 'owner_admin'::text, 'all'::text]))),
    CONSTRAINT workspaces_status_check CHECK ((status = ANY (ARRAY['active'::text, 'disabled'::text])))
);
--;;
ALTER TABLE ONLY ai_invoke_paused_chains ALTER COLUMN id SET DEFAULT nextval('ai_invoke_paused_chains_id_seq'::regclass);
--;;
ALTER TABLE ONLY ai_provider_doctype_map ALTER COLUMN id SET DEFAULT nextval('ai_provider_doctype_map_id_seq'::regclass);
--;;
ALTER TABLE ONLY ai_role_invocations ALTER COLUMN record_seq SET DEFAULT nextval('ai_role_invocations_record_seq_seq'::regclass);
--;;
ALTER TABLE ONLY answers ALTER COLUMN id SET DEFAULT nextval('answers_new_id_seq'::regclass);
--;;
ALTER TABLE ONLY attachments ALTER COLUMN id SET DEFAULT nextval('attachments_id_seq'::regclass);
--;;
ALTER TABLE ONLY backup_codes ALTER COLUMN id SET DEFAULT nextval('backup_codes_id_seq'::regclass);
--;;
ALTER TABLE ONLY commit_reflection_files ALTER COLUMN id SET DEFAULT nextval('commit_reflection_files_id_seq'::regclass);
--;;
ALTER TABLE ONLY commit_reflections ALTER COLUMN id SET DEFAULT nextval('commit_reflections_id_seq'::regclass);
--;;
ALTER TABLE ONLY conversation_backward_page_audit ALTER COLUMN id SET DEFAULT nextval('conversation_backward_page_audit_id_seq'::regclass);
--;;
ALTER TABLE ONLY conversation_participants ALTER COLUMN id SET DEFAULT nextval('conversation_participants_id_seq'::regclass);
--;;
ALTER TABLE ONLY conversation_turns ALTER COLUMN id SET DEFAULT nextval('conversation_turns_id_seq'::regclass);
--;;
ALTER TABLE ONLY document_reviews ALTER COLUMN id SET DEFAULT nextval('document_reviews_id_seq'::regclass);
--;;
ALTER TABLE ONLY document_revisions ALTER COLUMN id SET DEFAULT nextval('document_revisions_id_seq'::regclass);
--;;
ALTER TABLE ONLY document_type_templates ALTER COLUMN id SET DEFAULT nextval('document_type_templates__new_id_seq'::regclass);
--;;
ALTER TABLE ONLY document_types ALTER COLUMN id SET DEFAULT nextval('document_types_new_id_seq1'::regclass);
--;;
ALTER TABLE ONLY documents ALTER COLUMN id SET DEFAULT nextval('documents_new_id_seq'::regclass);
--;;
ALTER TABLE ONLY engine_recipes ALTER COLUMN id SET DEFAULT nextval('engine_recipes_id_seq'::regclass);
--;;
ALTER TABLE ONLY events ALTER COLUMN event_id SET DEFAULT nextval('events_event_id_seq'::regclass);
--;;
ALTER TABLE ONLY git_merge_session ALTER COLUMN merge_id SET DEFAULT nextval('git_merge_session_merge_id_seq'::regclass);
--;;
ALTER TABLE ONLY group_ai_lease_events ALTER COLUMN id SET DEFAULT nextval('group_ai_lease_events_id_seq'::regclass);
--;;
ALTER TABLE ONLY group_events ALTER COLUMN event_id SET DEFAULT nextval('group_events_event_id_seq'::regclass);
--;;
ALTER TABLE ONLY numbering_jobs ALTER COLUMN id SET DEFAULT nextval('numbering_jobs_id_seq'::regclass);
--;;
ALTER TABLE ONLY project_messages ALTER COLUMN id SET DEFAULT nextval('project_messages_id_seq'::regclass);
--;;
ALTER TABLE ONLY project_test_commands ALTER COLUMN id SET DEFAULT nextval('project_test_commands_id_seq'::regclass);
--;;
ALTER TABLE ONLY question_items ALTER COLUMN id SET DEFAULT nextval('question_items_id_seq'::regclass);
--;;
ALTER TABLE ONLY questions ALTER COLUMN id SET DEFAULT nextval('questions_id_seq'::regclass);
--;;
ALTER TABLE ONLY register_context_failures ALTER COLUMN id SET DEFAULT nextval('register_context_failures_id_seq'::regclass);
--;;
ALTER TABLE ONLY remote_tool_op_log ALTER COLUMN log_id SET DEFAULT nextval('remote_tool_op_log_log_id_seq1'::regclass);
--;;
ALTER TABLE ONLY server_logs ALTER COLUMN id SET DEFAULT nextval('server_logs_id_seq'::regclass);
--;;
ALTER TABLE ONLY test_run_cases ALTER COLUMN id SET DEFAULT nextval('test_run_cases_id_seq'::regclass);
--;;
ALTER TABLE ONLY tr2_approval_attempts ALTER COLUMN id SET DEFAULT nextval('tr2_approval_attempts_id_seq'::regclass);
--;;
ALTER TABLE ONLY tr_commit_ledger ALTER COLUMN id SET DEFAULT nextval('tr_commit_ledger_id_seq'::regclass);
--;;
ALTER TABLE ONLY tr_history_recovery ALTER COLUMN id SET DEFAULT nextval('tr_history_recovery_id_seq'::regclass);
--;;
ALTER TABLE ONLY tv_scenarios ALTER COLUMN id SET DEFAULT nextval('tv_scenarios_id_seq'::regclass);
--;;
ALTER TABLE ONLY user_quick_messages ALTER COLUMN id SET DEFAULT nextval('user_quick_messages_id_seq'::regclass);
--;;
ALTER TABLE ONLY workflow_events ALTER COLUMN id SET DEFAULT nextval('workflow_events_id_seq'::regclass);
--;;
ALTER TABLE ONLY workflow_item_results ALTER COLUMN id SET DEFAULT nextval('workflow_item_results_id_seq'::regclass);
--;;
ALTER TABLE ONLY workflow_return_points ALTER COLUMN id SET DEFAULT nextval('workflow_return_points_id_seq'::regclass);
--;;
ALTER TABLE ONLY workflow_sequence_items ALTER COLUMN id SET DEFAULT nextval('workflow_sequence_items_new_id_seq1'::regclass);
--;;
ALTER TABLE ONLY workflow_sequences ALTER COLUMN id SET DEFAULT nextval('workflow_sequences_id_seq'::regclass);
--;;
ALTER TABLE ONLY agent_credentials
    ADD CONSTRAINT agent_credentials_credential_digest_key UNIQUE (credential_digest);
--;;
ALTER TABLE ONLY agent_credentials
    ADD CONSTRAINT agent_credentials_pkey PRIMARY KEY (credential_id);
--;;
ALTER TABLE ONLY agent_enrollments
    ADD CONSTRAINT agent_enrollments_pkey PRIMARY KEY (enrollment_id);
--;;
ALTER TABLE ONLY agent_enrollments
    ADD CONSTRAINT agent_enrollments_token_digest_key UNIQUE (token_digest);
--;;
ALTER TABLE ONLY agent_jobs
    ADD CONSTRAINT agent_jobs_pkey PRIMARY KEY (job_id, attempt_id);
--;;
ALTER TABLE ONLY agents
    ADD CONSTRAINT agents_pkey PRIMARY KEY (agent_id);
--;;
ALTER TABLE ONLY ai_evaluation_runs
    ADD CONSTRAINT ai_evaluation_runs_active_dedupe_key_key UNIQUE (active_dedupe_key);
--;;
ALTER TABLE ONLY ai_evaluation_runs
    ADD CONSTRAINT ai_evaluation_runs_pkey PRIMARY KEY (evaluation_id);
--;;
ALTER TABLE ONLY ai_evaluation_runs
    ADD CONSTRAINT ai_evaluation_runs_project_id_project_run_seq_key UNIQUE (project_id, project_run_seq);
--;;
ALTER TABLE ONLY ai_evaluation_scores
    ADD CONSTRAINT ai_evaluation_scores_pkey PRIMARY KEY (evaluation_id, criterion_key);
--;;
ALTER TABLE ONLY ai_evaluation_sets
    ADD CONSTRAINT ai_evaluation_sets_pkey PRIMARY KEY (set_id);
--;;
ALTER TABLE ONLY ai_evaluations
    ADD CONSTRAINT ai_evaluations_active_dedupe_key_key UNIQUE (active_dedupe_key);
--;;
ALTER TABLE ONLY ai_evaluations
    ADD CONSTRAINT ai_evaluations_pkey PRIMARY KEY (evaluation_id);
--;;
ALTER TABLE ONLY ai_group_member_roles
    ADD CONSTRAINT ai_group_member_roles_pkey PRIMARY KEY (member_id, role_id);
--;;
ALTER TABLE ONLY ai_group_members
    ADD CONSTRAINT ai_group_members_ai_group_id_provider_id_key UNIQUE (ai_group_id, provider_id);
--;;
ALTER TABLE ONLY ai_group_members
    ADD CONSTRAINT ai_group_members_pkey PRIMARY KEY (member_id);
--;;
ALTER TABLE ONLY ai_group_role_profiles
    ADD CONSTRAINT ai_group_role_profiles_pkey PRIMARY KEY (ai_group_id, type_key);
--;;
ALTER TABLE ONLY ai_group_roles
    ADD CONSTRAINT ai_group_roles_ai_group_id_name_key_hash_key UNIQUE (ai_group_id, name_key_hash);
--;;
ALTER TABLE ONLY ai_group_roles
    ADD CONSTRAINT ai_group_roles_pkey PRIMARY KEY (role_id);
--;;
ALTER TABLE ONLY ai_group_runtime_bindings
    ADD CONSTRAINT ai_group_runtime_bindings_pkey PRIMARY KEY (ai_group_id, slot);
--;;
ALTER TABLE ONLY ai_groups
    ADD CONSTRAINT ai_groups_pkey PRIMARY KEY (ai_group_id);
--;;
ALTER TABLE ONLY ai_invoke_document_review_loops
    ADD CONSTRAINT ai_invoke_document_review_loops_pkey PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY ai_invoke_paused_chains
    ADD CONSTRAINT ai_invoke_paused_chains_group_id_key UNIQUE (group_id);
--;;
ALTER TABLE ONLY ai_invoke_paused_chains
    ADD CONSTRAINT ai_invoke_paused_chains_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY ai_invoke_runs
    ADD CONSTRAINT ai_invoke_runs_pkey1 PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY ai_provider_doctype_map
    ADD CONSTRAINT ai_provider_doctype_map_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY ai_provider_doctype_map
    ADD CONSTRAINT ai_provider_doctype_map_project_id_doc_type_key UNIQUE (project_id, doc_type);
--;;
ALTER TABLE ONLY ai_providers
    ADD CONSTRAINT ai_providers_pkey PRIMARY KEY (provider_id);
--;;
ALTER TABLE ONLY ai_remote_recovery_holds
    ADD CONSTRAINT ai_remote_recovery_holds_pkey PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY ai_role_invocation_outputs
    ADD CONSTRAINT ai_role_invocation_outputs_pkey PRIMARY KEY (inv_id);
--;;
ALTER TABLE ONLY ai_role_invocations
    ADD CONSTRAINT ai_role_invocations_pkey PRIMARY KEY (record_seq);
--;;
ALTER TABLE ONLY ai_role_setup_requests
    ADD CONSTRAINT ai_role_setup_requests_pkey PRIMARY KEY (user_id, request_id);
--;;
ALTER TABLE ONLY ai_run_id_contract
    ADD CONSTRAINT ai_run_id_contract_pkey PRIMARY KEY (singleton);
--;;
ALTER TABLE ONLY ai_run_id_counters
    ADD CONSTRAINT ai_run_id_counters_pkey PRIMARY KEY (utc_date);
--;;
ALTER TABLE ONLY ai_run_owners
    ADD CONSTRAINT ai_run_owners_execution_nonce_key UNIQUE (execution_nonce);
--;;
ALTER TABLE ONLY ai_run_owners
    ADD CONSTRAINT ai_run_owners_pkey PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY ai_run_source_changes
    ADD CONSTRAINT ai_run_source_changes_pkey PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY answers
    ADD CONSTRAINT answers_new_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY attachment_upload_requests
    ADD CONSTRAINT attachment_upload_requests_pkey PRIMARY KEY (request_id);
--;;
ALTER TABLE ONLY attachments
    ADD CONSTRAINT attachments_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY auth_sessions
    ADD CONSTRAINT auth_sessions_pkey PRIMARY KEY (session_id);
--;;
ALTER TABLE ONLY backup_codes
    ADD CONSTRAINT backup_codes_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY card_run_default_apply_flows
    ADD CONSTRAINT card_run_default_apply_flows_pkey PRIMARY KEY (user_id, request_id, flow_id);
--;;
ALTER TABLE ONLY card_run_default_apply_requests
    ADD CONSTRAINT card_run_default_apply_requests_pkey PRIMARY KEY (user_id, request_id);
--;;
ALTER TABLE ONLY chat_ai_leases
    ADD CONSTRAINT chat_ai_leases_pkey PRIMARY KEY (doc_id);
--;;
ALTER TABLE ONLY chat_ai_leases
    ADD CONSTRAINT chat_ai_leases_run_id_key UNIQUE (run_id);
--;;
ALTER TABLE ONLY chat_card_followups
    ADD CONSTRAINT chat_card_followups_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY chat_card_layout_marks
    ADD CONSTRAINT chat_card_layout_marks_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY chat_card_role_audit
    ADD CONSTRAINT chat_card_role_audit_pkey PRIMARY KEY (audit_id);
--;;
ALTER TABLE ONLY chat_card_setting_audit
    ADD CONSTRAINT chat_card_setting_audit_pkey PRIMARY KEY (audit_id);
--;;
ALTER TABLE ONLY chat_command_requests
    ADD CONSTRAINT chat_command_requests_pkey PRIMARY KEY (request_id);
--;;
ALTER TABLE ONLY chat_placed_cards
    ADD CONSTRAINT chat_placed_cards_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY chat_run_observations
    ADD CONSTRAINT chat_run_observations_pkey PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY command_queue_lock
    ADD CONSTRAINT command_queue_lock_pkey PRIMARY KEY (lock_id);
--;;
ALTER TABLE ONLY command_runs
    ADD CONSTRAINT command_runs_pkey PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY commands
    ADD CONSTRAINT commands_kind_name_key UNIQUE (kind, name);
--;;
ALTER TABLE ONLY commands
    ADD CONSTRAINT commands_pkey PRIMARY KEY (command_id);
--;;
ALTER TABLE ONLY commit_reflection_files
    ADD CONSTRAINT commit_reflection_files_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY commit_reflections
    ADD CONSTRAINT commit_reflections_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY conversation_backward_page_audit
    ADD CONSTRAINT conversation_backward_page_audit_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY conversation_docs
    ADD CONSTRAINT conversation_docs_pkey PRIMARY KEY (doc_id);
--;;
ALTER TABLE ONLY conversation_participants
    ADD CONSTRAINT conversation_participants_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY conversation_turns
    ADD CONSTRAINT conversation_turns_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY document_mention_copies
    ADD CONSTRAINT document_mention_copies_pkey PRIMARY KEY (user_id, doc_id);
--;;
ALTER TABLE ONLY document_review_round_claims
    ADD CONSTRAINT document_review_round_claims_pkey PRIMARY KEY (review_run_id, doc_id, revision_no);
--;;
ALTER TABLE ONLY document_reviews
    ADD CONSTRAINT document_reviews_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY document_revisions
    ADD CONSTRAINT document_revisions_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY document_type_descriptions
    ADD CONSTRAINT document_type_descriptions_pkey PRIMARY KEY (document_type_id, locale);
--;;
ALTER TABLE ONLY document_type_names
    ADD CONSTRAINT document_type_names_pkey PRIMARY KEY (document_type_id, locale);
--;;
ALTER TABLE ONLY document_type_template_contents
    ADD CONSTRAINT document_type_template_contents_pkey PRIMARY KEY (template_id, locale);
--;;
ALTER TABLE ONLY document_type_templates
    ADD CONSTRAINT document_type_templates__new_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY document_type_templates
    ADD CONSTRAINT document_type_templates__new_project_id_type_code_key UNIQUE (project_id, type_code);
--;;
ALTER TABLE ONLY document_types
    ADD CONSTRAINT document_types_new_pkey1 PRIMARY KEY (id);
--;;
ALTER TABLE ONLY documents
    ADD CONSTRAINT documents_new_doc_id_key UNIQUE (doc_id);
--;;
ALTER TABLE ONLY documents
    ADD CONSTRAINT documents_new_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY engine_recipes
    ADD CONSTRAINT engine_recipes_engine_key UNIQUE (engine);
--;;
ALTER TABLE ONLY engine_recipes
    ADD CONSTRAINT engine_recipes_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY env_variables
    ADD CONSTRAINT env_variables_kind_name_key UNIQUE (kind, name);
--;;
ALTER TABLE ONLY env_variables
    ADD CONSTRAINT env_variables_pkey PRIMARY KEY (var_id);
--;;
ALTER TABLE ONLY events
    ADD CONSTRAINT events_pkey PRIMARY KEY (event_id);
--;;
ALTER TABLE ONLY evidence_delete_bulk_runs
    ADD CONSTRAINT evidence_delete_bulk_runs_pkey PRIMARY KEY (bulk_id);
--;;
ALTER TABLE ONLY evidence_delete_claims
    ADD CONSTRAINT evidence_delete_claims_pkey PRIMARY KEY (request_id);
--;;
ALTER TABLE ONLY evidence_delete_requests
    ADD CONSTRAINT evidence_delete_requests_pkey PRIMARY KEY (request_id);
--;;
ALTER TABLE ONLY gate_archive_checkpoints
    ADD CONSTRAINT gate_archive_checkpoints_pkey PRIMARY KEY (archive_id);
--;;
ALTER TABLE ONLY gate_cleanup_records
    ADD CONSTRAINT gate_cleanup_records_pkey PRIMARY KEY (cleanup_id);
--;;
ALTER TABLE ONLY gate_data_migrations
    ADD CONSTRAINT gate_data_migrations_pkey PRIMARY KEY (name);
--;;
ALTER TABLE ONLY gate_decision_effects
    ADD CONSTRAINT gate_decision_effects_pkey PRIMARY KEY (decision_id, phase);
--;;
ALTER TABLE ONLY gate_decision_requests
    ADD CONSTRAINT gate_decision_requests_pkey PRIMARY KEY (decision_id, actor_user_id, action, request_id);
--;;
ALTER TABLE ONLY gate_decisions
    ADD CONSTRAINT gate_decisions_pkey PRIMARY KEY (decision_id);
--;;
ALTER TABLE ONLY git_merge_request_binding
    ADD CONSTRAINT git_merge_request_binding_pkey PRIMARY KEY (kind, request_id);
--;;
ALTER TABLE ONLY git_merge_session_claim
    ADD CONSTRAINT git_merge_session_claim_pkey PRIMARY KEY (merge_id);
--;;
ALTER TABLE ONLY git_merge_session_file
    ADD CONSTRAINT git_merge_session_file_pkey PRIMARY KEY (merge_id, path);
--;;
ALTER TABLE ONLY git_merge_session
    ADD CONSTRAINT git_merge_session_pkey PRIMARY KEY (merge_id);
--;;
ALTER TABLE ONLY git_project_lock
    ADD CONSTRAINT git_project_lock_pkey PRIMARY KEY (project_id);
--;;
ALTER TABLE ONLY git_resolution_checkpoint
    ADD CONSTRAINT git_resolution_checkpoint_pkey PRIMARY KEY (checkpoint_id);
--;;
ALTER TABLE ONLY git_terminal_cleanup_snapshots
    ADD CONSTRAINT git_terminal_cleanup_snapshots_pkey PRIMARY KEY (project_id);
--;;
ALTER TABLE ONLY graph_assignments
    ADD CONSTRAINT graph_assignments_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY graph_attempt_report_baselines
    ADD CONSTRAINT graph_attempt_report_baselines_pkey PRIMARY KEY (attempt_id);
--;;
ALTER TABLE ONLY graph_attempt_runs
    ADD CONSTRAINT graph_attempt_runs_pkey PRIMARY KEY (exec_id);
--;;
ALTER TABLE ONLY graph_card_completion_decisions
    ADD CONSTRAINT graph_card_completion_decisions_pkey PRIMARY KEY (completion_id);
--;;
ALTER TABLE ONLY graph_card_completion_meta
    ADD CONSTRAINT graph_card_completion_meta_pkey PRIMARY KEY (meta_key);
--;;
ALTER TABLE ONLY graph_card_completions
    ADD CONSTRAINT graph_card_completions_pkey PRIMARY KEY (completion_id);
--;;
ALTER TABLE ONLY graph_card_counters
    ADD CONSTRAINT graph_card_counters_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY graph_card_numbers
    ADD CONSTRAINT graph_card_numbers_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_document_decision_requests
    ADD CONSTRAINT graph_document_decision_reque_group_id_node_key_decision_ve_key UNIQUE (group_id, node_key, decision_version);
--;;
ALTER TABLE ONLY graph_document_decision_requests
    ADD CONSTRAINT graph_document_decision_reque_group_id_node_key_request_key_key UNIQUE (group_id, node_key, request_key);
--;;
ALTER TABLE ONLY graph_document_decision_requests
    ADD CONSTRAINT graph_document_decision_requests_pkey PRIMARY KEY (request_id);
--;;
ALTER TABLE ONLY graph_document_decisions
    ADD CONSTRAINT graph_document_decisions_group_id_node_key_slot_decision_ve_key UNIQUE (group_id, node_key, slot, decision_version);
--;;
ALTER TABLE ONLY graph_document_decisions
    ADD CONSTRAINT graph_document_decisions_pkey PRIMARY KEY (decision_id);
--;;
ALTER TABLE ONLY graph_document_recovery_items
    ADD CONSTRAINT graph_document_recovery_items_pkey PRIMARY KEY (operation_id, item_kind, item_id);
--;;
ALTER TABLE ONLY graph_draft_edges
    ADD CONSTRAINT graph_draft_edges_group_id_ordinal_key UNIQUE (group_id, ordinal);
--;;
ALTER TABLE ONLY graph_draft_edges
    ADD CONSTRAINT graph_draft_edges_pkey PRIMARY KEY (group_id, edge_id);
--;;
ALTER TABLE ONLY graph_draft_nodes
    ADD CONSTRAINT graph_draft_nodes_group_id_ordinal_key UNIQUE (group_id, ordinal);
--;;
ALTER TABLE ONLY graph_draft_nodes
    ADD CONSTRAINT graph_draft_nodes_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_drafts
    ADD CONSTRAINT graph_drafts_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY graph_flow_guards
    ADD CONSTRAINT graph_flow_guards_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY graph_identity_records
    ADD CONSTRAINT graph_identity_records_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY graph_identity_rows
    ADD CONSTRAINT graph_identity_rows_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_layout_undo
    ADD CONSTRAINT graph_layout_undo_pkey PRIMARY KEY (undo_id);
--;;
ALTER TABLE ONLY graph_line_edge_order
    ADD CONSTRAINT graph_line_edge_order_pkey PRIMARY KEY (group_id, edge_id);
--;;
ALTER TABLE ONLY graph_line_mainlines
    ADD CONSTRAINT graph_line_mainlines_pkey PRIMARY KEY (group_id, source_node_key);
--;;
ALTER TABLE ONLY graph_line_pins
    ADD CONSTRAINT graph_line_pins_pkey PRIMARY KEY (group_id, line_no);
--;;
ALTER TABLE ONLY graph_merge_auto_resolve
    ADD CONSTRAINT graph_merge_auto_resolve_pkey PRIMARY KEY (merge_id);
--;;
ALTER TABLE ONLY graph_node_attempts
    ADD CONSTRAINT graph_node_attempts_pkey PRIMARY KEY (attempt_id);
--;;
ALTER TABLE ONLY graph_node_command_runs
    ADD CONSTRAINT graph_node_command_runs_group_id_node_key_run_no_key UNIQUE (group_id, node_key, run_no);
--;;
ALTER TABLE ONLY graph_node_command_runs
    ADD CONSTRAINT graph_node_command_runs_pkey PRIMARY KEY (command_run_id);
--;;
ALTER TABLE ONLY graph_node_commands
    ADD CONSTRAINT graph_node_commands_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_node_documents
    ADD CONSTRAINT graph_node_documents_pkey PRIMARY KEY (group_id, node_key, slot, doc_type);
--;;
ALTER TABLE ONLY graph_node_memos
    ADD CONSTRAINT graph_node_memos_pkey PRIMARY KEY (memo_id);
--;;
ALTER TABLE ONLY graph_node_positions
    ADD CONSTRAINT graph_node_positions_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_node_role_init
    ADD CONSTRAINT graph_node_role_init_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_node_role_slots
    ADD CONSTRAINT graph_node_role_slots_pkey PRIMARY KEY (group_id, node_key, role);
--;;
ALTER TABLE ONLY graph_node_runs
    ADD CONSTRAINT graph_node_runs_pkey PRIMARY KEY (run_id, node_key);
--;;
ALTER TABLE ONLY graph_node_settings
    ADD CONSTRAINT graph_node_settings_pkey PRIMARY KEY (group_id, node_key, field);
--;;
ALTER TABLE ONLY graph_node_settings_version
    ADD CONSTRAINT graph_node_settings_version_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_node_title_states
    ADD CONSTRAINT graph_node_title_states_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_propagations
    ADD CONSTRAINT graph_propagations_pkey PRIMARY KEY (run_id, source_event_seq);
--;;
ALTER TABLE ONLY graph_recovery_inputs
    ADD CONSTRAINT graph_recovery_inputs_pkey PRIMARY KEY (owner_id);
--;;
ALTER TABLE ONLY graph_recovery_requests
    ADD CONSTRAINT graph_recovery_requests_pkey PRIMARY KEY (group_id, request_id);
--;;
ALTER TABLE ONLY graph_retired_node_keys
    ADD CONSTRAINT graph_retired_node_keys_pkey PRIMARY KEY (group_id, node_key);
--;;
ALTER TABLE ONLY graph_revision_edges
    ADD CONSTRAINT graph_revision_edges_group_id_revision_no_ordinal_key UNIQUE (group_id, revision_no, ordinal);
--;;
ALTER TABLE ONLY graph_revision_edges
    ADD CONSTRAINT graph_revision_edges_pkey PRIMARY KEY (group_id, revision_no, edge_id);
--;;
ALTER TABLE ONLY graph_revision_nodes
    ADD CONSTRAINT graph_revision_nodes_group_id_revision_no_ordinal_key UNIQUE (group_id, revision_no, ordinal);
--;;
ALTER TABLE ONLY graph_revision_nodes
    ADD CONSTRAINT graph_revision_nodes_pkey PRIMARY KEY (group_id, revision_no, node_key);
--;;
ALTER TABLE ONLY graph_revisions
    ADD CONSTRAINT graph_revisions_pkey PRIMARY KEY (group_id, revision_no);
--;;
ALTER TABLE ONLY graph_root_bindings
    ADD CONSTRAINT graph_root_bindings_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY graph_run_command_requests
    ADD CONSTRAINT graph_run_command_requests_pkey PRIMARY KEY (group_id, command_request_id);
--;;
ALTER TABLE ONLY graph_run_events
    ADD CONSTRAINT graph_run_events_pkey PRIMARY KEY (run_id, event_seq);
--;;
ALTER TABLE ONLY graph_run_policy_entries
    ADD CONSTRAINT graph_run_policy_entries_pkey PRIMARY KEY (run_id, policy_key);
--;;
ALTER TABLE ONLY graph_run_token_map
    ADD CONSTRAINT graph_run_token_map_pkey PRIMARY KEY (token_id);
--;;
ALTER TABLE ONLY graph_runs
    ADD CONSTRAINT graph_runs_pkey PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY graph_stage_assignments
    ADD CONSTRAINT graph_stage_assignments_pkey PRIMARY KEY (attempt_id, stage, seq);
--;;
ALTER TABLE ONLY graph_viewports
    ADD CONSTRAINT graph_viewports_pkey PRIMARY KEY (group_id, user_id);
--;;
ALTER TABLE ONLY group_ai_lease_events
    ADD CONSTRAINT group_ai_lease_events_event_id_key UNIQUE (event_id);
--;;
ALTER TABLE ONLY group_ai_lease_events
    ADD CONSTRAINT group_ai_lease_events_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY group_ai_leases
    ADD CONSTRAINT group_ai_leases_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY group_events
    ADD CONSTRAINT group_events_pkey PRIMARY KEY (event_id);
--;;
ALTER TABLE ONLY group_git_state
    ADD CONSTRAINT group_git_state_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY group_work_base_sync_log
    ADD CONSTRAINT group_work_base_sync_log_pkey PRIMARY KEY (log_id);
--;;
ALTER TABLE ONLY groups
    ADD CONSTRAINT groups_pkey PRIMARY KEY (group_id);
--;;
ALTER TABLE ONLY id_counter
    ADD CONSTRAINT id_counter_new_pkey PRIMARY KEY (project_id, module, group_seq, sub_group_seq, series, type_code);
--;;
ALTER TABLE ONLY legacy_admission_gate
    ADD CONSTRAINT legacy_admission_gate_pkey PRIMARY KEY (project_id);
--;;
ALTER TABLE ONLY message_audio
    ADD CONSTRAINT message_audio_pkey PRIMARY KEY (audio_id);
--;;
ALTER TABLE ONLY message_image_links
    ADD CONSTRAINT message_image_links_image_id_key UNIQUE (image_id);
--;;
ALTER TABLE ONLY message_image_links
    ADD CONSTRAINT message_image_links_pkey PRIMARY KEY (conversation_id, seq, "position");
--;;
ALTER TABLE ONLY message_images
    ADD CONSTRAINT message_images_pkey PRIMARY KEY (image_id);
--;;
ALTER TABLE ONLY migrations
    ADD CONSTRAINT migrations_pkey PRIMARY KEY (filename);
--;;
ALTER TABLE ONLY notification_seen
    ADD CONSTRAINT notification_seen_pkey PRIMARY KEY (user_id, project_id);
--;;
ALTER TABLE ONLY numbering_jobs
    ADD CONSTRAINT numbering_jobs_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY operation_job
    ADD CONSTRAINT operation_job_pkey PRIMARY KEY (job_id);
--;;
ALTER TABLE ONLY permissions_legacy_0090
    ADD CONSTRAINT permissions_legacy_0090_pkey PRIMARY KEY (permission_id);
--;;
ALTER TABLE ONLY permissions
    ADD CONSTRAINT permissions_permission_name_key UNIQUE (permission_name);
--;;
ALTER TABLE ONLY permissions
    ADD CONSTRAINT permissions_pkey PRIMARY KEY (permission_id);
--;;
ALTER TABLE ONLY user_chat_source_access
    ADD CONSTRAINT pk_ucsa_group PRIMARY KEY (user_id, project_id, group_id);
--;;
ALTER TABLE ONLY project_ai_leases
    ADD CONSTRAINT project_ai_leases_pkey PRIMARY KEY (project_id);
--;;
ALTER TABLE ONLY project_ai_leases
    ADD CONSTRAINT project_ai_leases_run_id_key UNIQUE (run_id);
--;;
ALTER TABLE ONLY project_attachment_request_settings
    ADD CONSTRAINT project_attachment_request_settings_pkey PRIMARY KEY (project_id);
--;;
ALTER TABLE ONLY project_git_config
    ADD CONSTRAINT project_git_config_pkey PRIMARY KEY (project_id);
--;;
ALTER TABLE ONLY project_messages
    ADD CONSTRAINT project_messages_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY project_modules
    ADD CONSTRAINT project_modules_pkey PRIMARY KEY (module_id);
--;;
ALTER TABLE ONLY project_modules
    ADD CONSTRAINT project_modules_project_id_name_key UNIQUE (project_id, name);
--;;
ALTER TABLE ONLY project_settings
    ADD CONSTRAINT project_settings_pkey PRIMARY KEY (project_id);
--;;
ALTER TABLE ONLY project_test_commands
    ADD CONSTRAINT project_test_commands_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY project_test_commands
    ADD CONSTRAINT project_test_commands_project_command_key UNIQUE (project, command);
--;;
ALTER TABLE ONLY projects
    ADD CONSTRAINT projects_pkey PRIMARY KEY (project_id);
--;;
ALTER TABLE ONLY question_items
    ADD CONSTRAINT question_items_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY question_items
    ADD CONSTRAINT question_items_question_id_seq_key UNIQUE (question_id, seq);
--;;
ALTER TABLE ONLY question_loop_waits
    ADD CONSTRAINT question_loop_waits_pkey PRIMARY KEY (wait_id);
--;;
ALTER TABLE ONLY question_search_audits
    ADD CONSTRAINT question_search_audits_pkey PRIMARY KEY (precheck_id);
--;;
ALTER TABLE ONLY questions
    ADD CONSTRAINT questions_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY questions
    ADD CONSTRAINT questions_q_id_key UNIQUE (q_id);
--;;
ALTER TABLE ONLY rbac_change_audit
    ADD CONSTRAINT rbac_change_audit_pkey PRIMARY KEY (change_id);
--;;
ALTER TABLE ONLY rbac_migrations
    ADD CONSTRAINT rbac_migrations_pkey PRIMARY KEY (migration_id);
--;;
ALTER TABLE ONLY rbac_state
    ADD CONSTRAINT rbac_state_pkey PRIMARY KEY (state_key);
--;;
ALTER TABLE ONLY refresh_tokens
    ADD CONSTRAINT refresh_tokens_pkey PRIMARY KEY (jti);
--;;
ALTER TABLE ONLY register_context_failures
    ADD CONSTRAINT register_context_failures_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY remote_tool_grant
    ADD CONSTRAINT remote_tool_grant_pkey PRIMARY KEY (grant_id);
--;;
ALTER TABLE ONLY remote_tool_grant_scope
    ADD CONSTRAINT remote_tool_grant_scope_pkey PRIMARY KEY (grant_id, scope);
--;;
ALTER TABLE ONLY remote_tool_grant
    ADD CONSTRAINT remote_tool_grant_token_hash_key UNIQUE (token_hash);
--;;
ALTER TABLE ONLY remote_tool_op_log
    ADD CONSTRAINT remote_tool_op_log_pkey1 PRIMARY KEY (log_id);
--;;
ALTER TABLE ONLY resource_lock
    ADD CONSTRAINT resource_lock_pkey PRIMARY KEY (lock_key);
--;;
ALTER TABLE ONLY resource_reservation
    ADD CONSTRAINT resource_reservation_pkey PRIMARY KEY (lock_key);
--;;
ALTER TABLE ONLY review_count_exclusions
    ADD CONSTRAINT review_count_exclusions_pkey PRIMARY KEY (exclusion_id);
--;;
ALTER TABLE ONLY review_dry_run_receipts
    ADD CONSTRAINT review_dry_run_receipts_pkey PRIMARY KEY (receipt_id);
--;;
ALTER TABLE ONLY role_permissions_legacy_0090
    ADD CONSTRAINT role_permissions_legacy_0090_pkey PRIMARY KEY (role_id, permission_id);
--;;
ALTER TABLE ONLY role_permissions
    ADD CONSTRAINT role_permissions_pkey PRIMARY KEY (role_id, permission_id);
--;;
ALTER TABLE ONLY roles
    ADD CONSTRAINT roles_pkey PRIMARY KEY (role_id);
--;;
ALTER TABLE ONLY roles
    ADD CONSTRAINT roles_role_name_key UNIQUE (role_name);
--;;
ALTER TABLE ONLY server_instance
    ADD CONSTRAINT server_instance_pkey PRIMARY KEY (instance_id);
--;;
ALTER TABLE ONLY server_logs
    ADD CONSTRAINT server_logs_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY snapshot_requests
    ADD CONSTRAINT snapshot_requests_pkey PRIMARY KEY (snapshot_id);
--;;
ALTER TABLE ONLY snapshot_usages
    ADD CONSTRAINT snapshot_usages_pkey PRIMARY KEY (usage_id);
--;;
ALTER TABLE ONLY sub_groups
    ADD CONSTRAINT sub_groups_pkey PRIMARY KEY (sub_group_id);
--;;
ALTER TABLE ONLY system_paths
    ADD CONSTRAINT system_paths_dir_key UNIQUE (dir);
--;;
ALTER TABLE ONLY system_paths
    ADD CONSTRAINT system_paths_pkey PRIMARY KEY (path_id);
--;;
ALTER TABLE ONLY system_settings_lock
    ADD CONSTRAINT system_settings_lock_pkey PRIMARY KEY (lock_id);
--;;
ALTER TABLE ONLY system_settings
    ADD CONSTRAINT system_settings_pkey PRIMARY KEY (setting_key);
--;;
ALTER TABLE ONLY team_members
    ADD CONSTRAINT team_members_pkey PRIMARY KEY (team_id, user_id);
--;;
ALTER TABLE ONLY team_project_roles
    ADD CONSTRAINT team_project_roles_pkey PRIMARY KEY (team_id, project_id);
--;;
ALTER TABLE ONLY teams
    ADD CONSTRAINT teams_pkey PRIMARY KEY (team_id);
--;;
ALTER TABLE ONLY test_case_evidence
    ADD CONSTRAINT test_case_evidence_pkey PRIMARY KEY (evidence_id);
--;;
ALTER TABLE ONLY test_case_remarks
    ADD CONSTRAINT test_case_remarks_pkey PRIMARY KEY (remark_id);
--;;
ALTER TABLE ONLY test_case_reviews
    ADD CONSTRAINT test_case_reviews_pkey PRIMARY KEY (review_id);
--;;
ALTER TABLE ONLY test_case_runs
    ADD CONSTRAINT test_case_runs_pkey PRIMARY KEY (exec_id);
--;;
ALTER TABLE ONLY test_case_versions
    ADD CONSTRAINT test_case_versions_pkey PRIMARY KEY (case_id, definition_version);
--;;
ALTER TABLE ONLY test_cases
    ADD CONSTRAINT test_cases_pkey PRIMARY KEY (case_id);
--;;
ALTER TABLE ONLY test_run_cases
    ADD CONSTRAINT test_run_cases_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY test_run_cases
    ADD CONSTRAINT test_run_cases_run_id_case_no_key UNIQUE (run_id, case_no);
--;;
ALTER TABLE ONLY test_runs
    ADD CONSTRAINT test_runs_pkey PRIMARY KEY (run_id);
--;;
ALTER TABLE ONLY test_scenario_approvals
    ADD CONSTRAINT test_scenario_approvals_pkey PRIMARY KEY (snapshot_id);
--;;
ALTER TABLE ONLY test_scenario_requests
    ADD CONSTRAINT test_scenario_requests_pkey PRIMARY KEY (scenario_id, operation, idempotency_key);
--;;
ALTER TABLE ONLY test_scenarios
    ADD CONSTRAINT test_scenarios_pkey PRIMARY KEY (scenario_id);
--;;
ALTER TABLE ONLY token_blacklist
    ADD CONSTRAINT token_blacklist_pkey PRIMARY KEY (jti);
--;;
ALTER TABLE ONLY tokens
    ADD CONSTRAINT tokens_hash_key UNIQUE (hash);
--;;
ALTER TABLE ONLY tokens
    ADD CONSTRAINT tokens_pkey PRIMARY KEY (token_id);
--;;
ALTER TABLE ONLY tr2_approval_attempts
    ADD CONSTRAINT tr2_approval_attempts_attempt_id_key UNIQUE (attempt_id);
--;;
ALTER TABLE ONLY tr2_approval_attempts
    ADD CONSTRAINT tr2_approval_attempts_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY tr2_approval_attempts
    ADD CONSTRAINT tr2_approval_attempts_request_key_key UNIQUE (request_key);
--;;
ALTER TABLE ONLY tr_commit_ledger
    ADD CONSTRAINT tr_commit_ledger_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY tr_history_recovery
    ADD CONSTRAINT tr_history_recovery_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY tr_history_recovery
    ADD CONSTRAINT tr_history_recovery_recovery_id_key UNIQUE (recovery_id);
--;;
ALTER TABLE ONLY tr_self_check_anchor_tokens
    ADD CONSTRAINT tr_self_check_anchor_tokens_pkey PRIMARY KEY (token_id);
--;;
ALTER TABLE ONLY tr_self_check_anchors
    ADD CONSTRAINT tr_self_check_anchors_open_key_key UNIQUE (open_key);
--;;
ALTER TABLE ONLY tr_self_check_anchors
    ADD CONSTRAINT tr_self_check_anchors_pkey PRIMARY KEY (anchor_id);
--;;
ALTER TABLE ONLY tr_self_check_anchors
    ADD CONSTRAINT tr_self_check_anchors_tr_doc_id_key UNIQUE (tr_doc_id);
--;;
ALTER TABLE ONLY tr_self_check_capacity_lock
    ADD CONSTRAINT tr_self_check_capacity_lock_pkey PRIMARY KEY (lock_id);
--;;
ALTER TABLE ONLY tr_self_check_owner_scopes
    ADD CONSTRAINT tr_self_check_owner_scopes_pkey PRIMARY KEY (scope_id);
--;;
ALTER TABLE ONLY tr_self_check_run_progress
    ADD CONSTRAINT tr_self_check_run_progress_pkey PRIMARY KEY (self_check_run_id);
--;;
ALTER TABLE ONLY tr_self_check_runs
    ADD CONSTRAINT tr_self_check_runs_active_key_key UNIQUE (active_key);
--;;
ALTER TABLE ONLY tr_self_check_runs
    ADD CONSTRAINT tr_self_check_runs_pkey PRIMARY KEY (self_check_run_id);
--;;
ALTER TABLE ONLY tv_scenarios
    ADD CONSTRAINT tv_scenarios_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY tv_scenarios
    ADD CONSTRAINT tv_scenarios_tv_doc_id_scenario_idx_key UNIQUE (tv_doc_id, scenario_idx);
--;;
ALTER TABLE ONLY graph_card_numbers
    ADD CONSTRAINT uq_graph_card_numbers_no UNIQUE (group_id, card_no);
--;;
ALTER TABLE ONLY graph_line_pins
    ADD CONSTRAINT uq_graph_line_pins_head UNIQUE (group_id, head_node_key);
--;;
ALTER TABLE ONLY register_context_failures
    ADD CONSTRAINT uq_rcf_correlation_boundary UNIQUE (correlation_id, boundary);
--;;
ALTER TABLE ONLY user_ai_defaults
    ADD CONSTRAINT user_ai_defaults_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_ai_order
    ADD CONSTRAINT user_ai_order_pkey PRIMARY KEY (user_id, provider_id);
--;;
ALTER TABLE ONLY user_ai_preferences
    ADD CONSTRAINT user_ai_preferences_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_ai_role_defaults
    ADD CONSTRAINT user_ai_role_defaults_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_canvas_width
    ADD CONSTRAINT user_canvas_width_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_card_layout
    ADD CONSTRAINT user_card_layout_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_card_run_defaults
    ADD CONSTRAINT user_card_run_defaults_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_chat_command_policy
    ADD CONSTRAINT user_chat_command_policy_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_chat_execution_limits
    ADD CONSTRAINT user_chat_execution_limits_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_chat_flow_provider
    ADD CONSTRAINT user_chat_flow_provider_pkey PRIMARY KEY (user_id, project_id, group_id);
--;;
ALTER TABLE ONLY user_chat_settings
    ADD CONSTRAINT user_chat_settings_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_chat_source_access_legacy_177
    ADD CONSTRAINT user_chat_source_access_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_conversation_settings
    ADD CONSTRAINT user_conversation_settings_pkey PRIMARY KEY (user_id, doc_id);
--;;
ALTER TABLE ONLY user_designer_font_scale
    ADD CONSTRAINT user_designer_font_scale_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_designer_layout
    ADD CONSTRAINT user_designer_layout_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_designer_theme
    ADD CONSTRAINT user_designer_theme_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_designer_view
    ADD CONSTRAINT user_designer_view_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_policy_sections
    ADD CONSTRAINT user_policy_sections_pkey PRIMARY KEY (user_id, section);
--;;
ALTER TABLE ONLY user_project_roles_legacy_0090
    ADD CONSTRAINT user_project_roles_legacy_0090_pkey PRIMARY KEY (user_id, project_id);
--;;
ALTER TABLE ONLY user_project_roles
    ADD CONSTRAINT user_project_roles_pkey PRIMARY KEY (user_id, project_id);
--;;
ALTER TABLE ONLY user_question_policies
    ADD CONSTRAINT user_question_policies_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_quick_messages
    ADD CONSTRAINT user_quick_messages_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY user_ui_settings
    ADD CONSTRAINT user_ui_settings_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY user_voice_settings
    ADD CONSTRAINT user_voice_settings_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY users
    ADD CONSTRAINT users_email_key UNIQUE (email);
--;;
ALTER TABLE ONLY users
    ADD CONSTRAINT users_pkey PRIMARY KEY (user_id);
--;;
ALTER TABLE ONLY users
    ADD CONSTRAINT users_username_key UNIQUE (username);
--;;
ALTER TABLE ONLY workflow_events
    ADD CONSTRAINT workflow_events_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY workflow_item_results
    ADD CONSTRAINT workflow_item_results_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY workflow_return_point_docs
    ADD CONSTRAINT workflow_return_point_docs_pkey PRIMARY KEY (return_point_id, doc_id);
--;;
ALTER TABLE ONLY workflow_return_points
    ADD CONSTRAINT workflow_return_points_group_id_key UNIQUE (group_id);
--;;
ALTER TABLE ONLY workflow_return_points
    ADD CONSTRAINT workflow_return_points_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY workflow_sequence_items
    ADD CONSTRAINT workflow_sequence_items_new_pkey1 PRIMARY KEY (id);
--;;
ALTER TABLE ONLY workflow_sequence_items
    ADD CONSTRAINT workflow_sequence_items_new_sequence_id_item_seq_key1 UNIQUE (sequence_id, item_seq);
--;;
ALTER TABLE ONLY workflow_sequences
    ADD CONSTRAINT workflow_sequences_doc_id_key UNIQUE (doc_id);
--;;
ALTER TABLE ONLY workflow_sequences
    ADD CONSTRAINT workflow_sequences_pkey PRIMARY KEY (id);
--;;
ALTER TABLE ONLY workspace_ai_allowlist
    ADD CONSTRAINT workspace_ai_allowlist_pkey PRIMARY KEY (workspace_id, resource_type, resource_id);
--;;
ALTER TABLE ONLY workspace_members
    ADD CONSTRAINT workspace_members_pkey PRIMARY KEY (workspace_id, user_id);
--;;
ALTER TABLE ONLY workspace_project_access
    ADD CONSTRAINT workspace_project_access_pkey PRIMARY KEY (project_id, user_id);
--;;
ALTER TABLE ONLY workspace_role_permissions
    ADD CONSTRAINT workspace_role_permissions_pkey PRIMARY KEY (workspace_role, permission_id);
--;;
ALTER TABLE ONLY workspace_teams
    ADD CONSTRAINT workspace_teams_pkey PRIMARY KEY (workspace_id, team_id);
--;;
ALTER TABLE ONLY workspaces
    ADD CONSTRAINT workspaces_name_key_key UNIQUE (name_key);
--;;
ALTER TABLE ONLY workspaces
    ADD CONSTRAINT workspaces_pkey PRIMARY KEY (workspace_id);
--;;
CREATE INDEX idx_agent_credentials_agent ON agent_credentials USING btree (agent_id);
--;;
CREATE INDEX idx_agent_enrollments_agent ON agent_enrollments USING btree (agent_id);
--;;
CREATE INDEX idx_agent_jobs_ai_graph_exec ON agent_jobs USING btree (graph_exec_id);
--;;
CREATE INDEX idx_agent_jobs_ai_run ON agent_jobs USING btree (ai_run_id);
--;;
CREATE INDEX idx_agent_jobs_claim ON agent_jobs USING btree (status, target_agent_id, created_at);
--;;
CREATE INDEX idx_agent_jobs_lease ON agent_jobs USING btree (status, lease_expires_at);
--;;
CREATE INDEX idx_agent_jobs_requester ON agent_jobs USING btree (status, requested_by_user_id, created_at);
--;;
CREATE INDEX idx_agents_owner ON agents USING btree (owner_user_id);
--;;
CREATE INDEX idx_ai_evaluation_current ON ai_evaluation_runs USING btree (project_id, provider_id, subject_fingerprint_version, subject_fingerprint, project_run_seq DESC);
--;;
CREATE INDEX idx_ai_evaluation_project_history ON ai_evaluation_runs USING btree (project_id, project_run_seq DESC);
--;;
CREATE INDEX idx_ai_evaluation_provider_history ON ai_evaluation_runs USING btree (project_id, provider_id, project_run_seq DESC);
--;;
CREATE INDEX idx_ai_evaluations_created ON ai_evaluations USING btree (created_at, evaluation_id);
--;;
CREATE INDEX idx_ai_evaluations_set ON ai_evaluations USING btree (evaluation_set_id, created_at);
--;;
CREATE INDEX idx_ai_evaluations_target ON ai_evaluations USING btree (target_provider_id, created_at);
--;;
CREATE INDEX idx_ai_group_member_roles_group ON ai_group_member_roles USING btree (ai_group_id);
--;;
CREATE INDEX idx_ai_groups_updated ON ai_groups USING btree (updated_at, ai_group_id);
--;;
CREATE INDEX idx_ai_invoke_paused_chains_doc_ref ON ai_invoke_paused_chains USING btree (doc_ref);
--;;
CREATE INDEX idx_ai_providers_owner ON ai_providers USING btree (owner_scope, owner_user_id);
--;;
CREATE INDEX idx_ai_providers_project ON ai_providers USING btree (project_id);
--;;
CREATE INDEX idx_ai_providers_target_agent ON ai_providers USING btree (target_agent_id);
--;;
CREATE INDEX idx_ai_role_invocation_outputs_run ON ai_role_invocation_outputs USING btree (ai_run_id, launch_no);
--;;
CREATE INDEX idx_aidrl_doc_updated ON ai_invoke_document_review_loops USING btree (doc_ref, updated_at);
--;;
CREATE INDEX idx_aidrl_group_updated ON ai_invoke_document_review_loops USING btree (group_id, updated_at);
--;;
CREATE INDEX idx_aipc_paused_by ON ai_invoke_paused_chains USING btree (paused_by);
--;;
CREATE INDEX idx_aipdm_project ON ai_provider_doctype_map USING btree (project_id);
--;;
CREATE INDEX idx_air_finished_at ON ai_invoke_runs USING btree (finished_at);
--;;
CREATE INDEX idx_air_graph_exec ON ai_invoke_runs USING btree (graph_exec_id);
--;;
CREATE INDEX idx_air_group_started ON ai_invoke_runs USING btree (group_id, started_at DESC, run_id DESC);
--;;
CREATE INDEX idx_air_project_started ON ai_invoke_runs USING btree (project_id, started_at DESC, run_id DESC);
--;;
CREATE INDEX idx_answers_author ON answers USING btree (author_id, created_at);
--;;
CREATE INDEX idx_answers_question_item_id ON answers USING btree (question_item_id, created_at);
--;;
CREATE INDEX idx_ari_exec ON ai_role_invocations USING btree (graph_exec_id, create_seq);
--;;
CREATE INDEX idx_ari_target_node ON ai_role_invocations USING btree (target_group_id, target_node_key, create_seq);
--;;
CREATE INDEX idx_ari_unit ON ai_role_invocations USING btree (unit_key_hash, create_seq, inv_id);
--;;
CREATE INDEX idx_attachment_upload_requests_group_id ON attachment_upload_requests USING btree (group_id);
--;;
CREATE INDEX idx_attachments_doc_sha ON attachments USING btree (doc_id, content_sha256);
--;;
CREATE INDEX idx_attachments_doc_uploaded ON attachments USING btree (doc_id, uploaded_at, filename);
--;;
CREATE INDEX idx_attachments_uploaded_by ON attachments USING btree (uploaded_by);
--;;
CREATE INDEX idx_aur_backup_expires ON attachment_upload_requests USING btree (backup_expires_at);
--;;
CREATE INDEX idx_aur_graph_run ON attachment_upload_requests USING btree (graph_run_id, status);
--;;
CREATE INDEX idx_aur_project_status ON attachment_upload_requests USING btree (project_id, status);
--;;
CREATE INDEX idx_aur_source_doc ON attachment_upload_requests USING btree (source_doc_id, created_at);
--;;
CREATE INDEX idx_aur_status_expires ON attachment_upload_requests USING btree (status, expires_at);
--;;
CREATE INDEX idx_aur_target_node ON attachment_upload_requests USING btree (target_flow_id, target_node_key, status);
--;;
CREATE INDEX idx_auth_sessions_user ON auth_sessions USING btree (user_id, revoked_at);
--;;
CREATE INDEX idx_backup_codes_user ON backup_codes USING btree (user_id);
--;;
CREATE INDEX idx_chat_card_layout_marks_user ON chat_card_layout_marks USING btree (user_id);
--;;
CREATE INDEX idx_chat_card_role_audit_card ON chat_card_role_audit USING btree (group_id, node_key, created_at);
--;;
CREATE INDEX idx_chat_card_setting_audit_card ON chat_card_setting_audit USING btree (group_id, node_key, created_at);
--;;
CREATE INDEX idx_chat_cmd_anchor ON chat_command_requests USING btree (doc_id, anchor_seq);
--;;
CREATE INDEX idx_chat_cmd_doc ON chat_command_requests USING btree (doc_id, created_at);
--;;
CREATE INDEX idx_chat_cmd_run ON chat_command_requests USING btree (ai_run_id, created_at);
--;;
CREATE INDEX idx_chat_cmd_status ON chat_command_requests USING btree (status);
--;;
CREATE INDEX idx_chat_placed_cards_chat ON chat_placed_cards USING btree (group_id, chat_doc_id);
--;;
CREATE INDEX idx_command_runs_finished ON command_runs USING btree (finished_at);
--;;
CREATE INDEX idx_command_runs_queue ON command_runs USING btree (status, cmd_line, host_node_key, queue_order);
--;;
CREATE INDEX idx_commands_kind ON commands USING btree (kind);
--;;
CREATE INDEX idx_commit_reflection_files_reflection ON commit_reflection_files USING btree (reflection_id);
--;;
CREATE INDEX idx_conversation_backward_audit_doc_created ON conversation_backward_page_audit USING btree (doc_id, created_at DESC);
--;;
CREATE INDEX idx_conversation_docs_state ON conversation_docs USING btree (migration_state);
--;;
CREATE INDEX idx_conversation_turns_created_at ON conversation_turns USING btree (created_at DESC);
--;;
CREATE INDEX idx_conversation_turns_doc_participant ON conversation_turns USING btree (doc_id, participant_key);
--;;
CREATE INDEX idx_conversation_turns_run ON conversation_turns USING btree (source_run_id);
--;;
CREATE INDEX idx_doc_revisions_created_at ON document_revisions USING btree (created_at);
--;;
CREATE INDEX idx_doc_revisions_doc_id ON document_revisions USING btree (doc_id, revision_no DESC);
--;;
CREATE INDEX idx_doc_types_active ON document_types USING btree (is_active);
--;;
CREATE INDEX idx_doc_types_project ON document_types USING btree (project_id);
--;;
CREATE INDEX idx_doc_types_series ON document_types USING btree (series);
--;;
CREATE INDEX idx_document_mention_copies_doc_id ON document_mention_copies USING btree (doc_id);
--;;
CREATE INDEX idx_document_reviews_doc ON document_reviews USING btree (doc_id, created_at DESC);
--;;
CREATE INDEX idx_document_reviews_run ON document_reviews USING btree (review_run_id);
--;;
CREATE INDEX idx_documents_doc_type_status ON documents USING btree (type_code, status);
--;;
CREATE INDEX idx_documents_group_seq ON documents USING btree (group_id, seq);
--;;
CREATE INDEX idx_documents_group_type_review ON documents USING btree (group_id, type_code, doc_review_status);
--;;
CREATE INDEX idx_documents_owner ON documents USING btree (owner_id);
--;;
CREATE INDEX idx_documents_prj_group_updated ON documents USING btree (project_id, group_id, updated_at DESC);
--;;
CREATE INDEX idx_documents_prj_mod_grp_status ON documents USING btree (project_id, module, group_id, status);
--;;
CREATE INDEX idx_documents_prj_type_status ON documents USING btree (project_id, type_code, status);
--;;
CREATE INDEX idx_documents_sub_group ON documents USING btree (sub_group_id);
--;;
CREATE INDEX idx_documents_superseded_by ON documents USING btree (superseded_by);
--;;
CREATE INDEX idx_documents_target ON documents USING btree (target_id, type_code);
--;;
CREATE INDEX idx_documents_updated ON documents USING btree (updated_at DESC);
--;;
CREATE INDEX idx_dtd_locale ON document_type_descriptions USING btree (locale);
--;;
CREATE INDEX idx_dtn_locale ON document_type_names USING btree (locale);
--;;
CREATE INDEX idx_dtt_project_type ON document_type_templates USING btree (project_id, type_code);
--;;
CREATE INDEX idx_dttc_locale ON document_type_template_contents USING btree (locale);
--;;
CREATE INDEX idx_edb_group ON evidence_delete_bulk_runs USING btree (group_id);
--;;
CREATE INDEX idx_edc_owner ON evidence_delete_claims USING btree (owner);
--;;
CREATE INDEX idx_edr_group ON evidence_delete_requests USING btree (group_id);
--;;
CREATE INDEX idx_edr_project_status ON evidence_delete_requests USING btree (project_id, status);
--;;
CREATE INDEX idx_edr_source_doc ON evidence_delete_requests USING btree (source_doc_id, created_at);
--;;
CREATE INDEX idx_edr_status_expires ON evidence_delete_requests USING btree (status, expires_at);
--;;
CREATE INDEX idx_edr_ts_status ON evidence_delete_requests USING btree (ts_doc_id, status);
--;;
CREATE INDEX idx_engine_recipes_lookup ON engine_recipes USING btree (status, engine);
--;;
CREATE INDEX idx_env_vars_kind ON env_variables USING btree (kind);
--;;
CREATE INDEX idx_events_actor ON events USING btree (actor_user_id);
--;;
CREATE INDEX idx_events_created ON events USING btree (created_at);
--;;
CREATE INDEX idx_events_doc_created ON events USING btree (doc_id, created_at DESC);
--;;
CREATE INDEX idx_events_related_doc_id ON events USING btree (related_doc_id);
--;;
CREATE INDEX idx_events_type ON events USING btree (event_type);
--;;
CREATE INDEX idx_events_type_doc_event ON events USING btree (event_type, doc_id, event_id);
--;;
CREATE UNIQUE INDEX idx_gate_archive_decision ON gate_archive_checkpoints USING btree (decision_id);
--;;
CREATE INDEX idx_gate_archive_group ON gate_archive_checkpoints USING btree (group_id, preserved_at);
--;;
CREATE UNIQUE INDEX idx_gate_archive_ref ON gate_archive_checkpoints USING btree (ref_name);
--;;
CREATE INDEX idx_gate_cleanup_group ON gate_cleanup_records USING btree (group_id, created_at);
--;;
CREATE INDEX idx_gate_decision_requests_decision ON gate_decision_requests USING btree (decision_id, created_at);
--;;
CREATE UNIQUE INDEX idx_gate_decisions_attempt ON gate_decisions USING btree (valid_attempt_key);
--;;
CREATE INDEX idx_gate_decisions_node ON gate_decisions USING btree (group_id, node_key, accepted_at, decision_id);
--;;
CREATE UNIQUE INDEX idx_gate_decisions_request ON gate_decisions USING btree (run_id, node_key, actor_user_id, request_id);
--;;
CREATE INDEX idx_gate_decisions_run ON gate_decisions USING btree (run_id, node_key, status);
--;;
CREATE INDEX idx_gate_legacy_holder ON legacy_admission_gate USING btree (legacy_holder);
--;;
CREATE INDEX idx_git_merge_session_project_status ON git_merge_session USING btree (project_id, status);
--;;
CREATE INDEX idx_git_project_lock_owner ON git_project_lock USING btree (owner_instance_id);
--;;
CREATE INDEX idx_git_resolution_checkpoint_owner ON git_resolution_checkpoint USING btree (project_id, group_id, state);
--;;
CREATE INDEX idx_git_resolution_checkpoint_replay ON git_resolution_checkpoint USING btree (replay_merge_id, state);
--;;
CREATE INDEX idx_graph_attempt_report_baselines_node ON graph_attempt_report_baselines USING btree (run_id, node_key, recorded_at);
--;;
CREATE INDEX idx_graph_card_completions_node ON graph_card_completions USING btree (run_id, node_key, status);
--;;
CREATE UNIQUE INDEX idx_graph_exec_active ON graph_attempt_runs USING btree (attempt_id) WHERE (status = ANY (ARRAY['requested'::text, 'running'::text]));
--;;
CREATE INDEX idx_graph_exec_ai ON graph_attempt_runs USING btree (ai_run_id);
--;;
CREATE INDEX idx_graph_exec_assignment ON graph_attempt_runs USING btree (attempt_id, assignment_stage, assignment_seq);
--;;
CREATE INDEX idx_graph_exec_run ON graph_attempt_runs USING btree (run_id, status);
--;;
CREATE INDEX idx_graph_layout_undo_group ON graph_layout_undo USING btree (group_id);
--;;
CREATE UNIQUE INDEX idx_graph_node_attempts_active ON graph_node_attempts USING btree (run_id, active_node_key);
--;;
CREATE INDEX idx_graph_node_attempts_node ON graph_node_attempts USING btree (run_id, node_key, created_at);
--;;
CREATE INDEX idx_graph_node_command_runs_status ON graph_node_command_runs USING btree (status, group_id);
--;;
CREATE INDEX idx_graph_node_documents_doc ON graph_node_documents USING btree (doc_id);
--;;
CREATE INDEX idx_graph_node_memos_card ON graph_node_memos USING btree (group_id, node_key);
--;;
CREATE UNIQUE INDEX idx_graph_node_runs_result_doc ON graph_node_runs USING btree (run_id, result_doc_id);
--;;
CREATE INDEX idx_graph_propagations_drain ON graph_propagations USING btree (run_id, status, source_event_seq);
--;;
CREATE INDEX idx_graph_rev_edges_source ON graph_revision_edges USING btree (group_id, revision_no, source_node_key);
--;;
CREATE INDEX idx_graph_rev_edges_target ON graph_revision_edges USING btree (group_id, revision_no, target_node_key);
--;;
CREATE INDEX idx_graph_run_policy_impl ON graph_run_policy_entries USING btree (policy_key, policy_value, impl_version);
--;;
CREATE UNIQUE INDEX idx_graph_runs_active ON graph_runs USING btree (active_group_id);
--;;
CREATE INDEX idx_graph_runs_group_started ON graph_runs USING btree (group_id, started_at, run_id);
--;;
CREATE INDEX idx_graph_token_map_attempt ON graph_run_token_map USING btree (attempt_id);
--;;
CREATE INDEX idx_graph_token_map_node ON graph_run_token_map USING btree (run_id, node_key);
--;;
CREATE INDEX idx_graph_viewports_user ON graph_viewports USING btree (user_id);
--;;
CREATE INDEX idx_group_ai_lease_events_group_created ON group_ai_lease_events USING btree (group_id, created_at);
--;;
CREATE INDEX idx_group_ai_lease_events_run ON group_ai_lease_events USING btree (run_id);
--;;
CREATE INDEX idx_group_ai_lease_events_token ON group_ai_lease_events USING btree (token_id);
--;;
CREATE INDEX idx_group_ai_lease_events_type_created ON group_ai_lease_events USING btree (event_type, created_at);
--;;
CREATE INDEX idx_group_ai_leases_expiry ON group_ai_leases USING btree (expires_at);
--;;
CREATE INDEX idx_group_ai_leases_project ON group_ai_leases USING btree (project_id, expires_at);
--;;
CREATE UNIQUE INDEX idx_group_ai_leases_run ON group_ai_leases USING btree (run_id);
--;;
CREATE INDEX idx_group_events_group ON group_events USING btree (group_id, event_id DESC);
--;;
CREATE INDEX idx_group_git_state_freeze ON group_git_state USING btree (approval_freeze_job_id);
--;;
CREATE INDEX idx_group_git_state_project ON group_git_state USING btree (project_id, status);
--;;
CREATE INDEX idx_groups_deleted ON groups USING btree (deleted_at);
--;;
CREATE INDEX idx_groups_parent ON groups USING btree (parent_id);
--;;
CREATE INDEX idx_groups_project_module ON groups USING btree (project_id, module);
--;;
CREATE INDEX idx_groups_status ON groups USING btree (status);
--;;
CREATE INDEX idx_gsa_intent ON graph_stage_assignments USING btree (intent_exec_id);
--;;
CREATE INDEX idx_gsa_run_node ON graph_stage_assignments USING btree (run_id, node_key, attempt_id);
--;;
CREATE INDEX idx_gwbsl_group ON group_work_base_sync_log USING btree (group_id, created_at);
--;;
CREATE INDEX idx_instance_liveness ON server_instance USING btree (status, heartbeat_at);
--;;
CREATE INDEX idx_job_blocked ON operation_job USING btree (blocked_lock_key, status, created_at);
--;;
CREATE INDEX idx_job_claim ON operation_job USING btree (status, available_at, project_id, created_at);
--;;
CREATE INDEX idx_job_group ON operation_job USING btree (group_id, kind, status);
--;;
CREATE INDEX idx_job_lease ON operation_job USING btree (status, lease_until);
--;;
CREATE INDEX idx_job_lease_owner ON operation_job USING btree (lease_owner);
--;;
CREATE UNIQUE INDEX idx_job_request ON operation_job USING btree (project_id, kind, request_key_hash);
--;;
CREATE INDEX idx_numbering_jobs_project_status ON numbering_jobs USING btree (project_id, status);
--;;
CREATE INDEX idx_oplog_grant_time ON remote_tool_op_log USING btree (grant_id, occurred_at);
--;;
CREATE INDEX idx_oplog_result ON remote_tool_op_log USING btree (result);
--;;
CREATE INDEX idx_oplog_time ON remote_tool_op_log USING btree (occurred_at);
--;;
CREATE INDEX idx_project_ai_leases_expiry ON project_ai_leases USING btree (expires_at);
--;;
CREATE INDEX idx_project_messages_lookup ON project_messages USING btree (project, doc_type);
--;;
CREATE INDEX idx_project_messages_message_usage_order ON project_messages USING btree (project, message_usage, sort_order, id);
--;;
CREATE INDEX idx_project_modules_project ON project_modules USING btree (project_id);
--;;
CREATE INDEX idx_project_test_commands_lookup ON project_test_commands USING btree (project, status);
--;;
CREATE INDEX idx_projects_active ON projects USING btree (is_active);
--;;
CREATE INDEX idx_projects_workspace ON projects USING btree (workspace_id);
--;;
CREATE INDEX idx_question_items_question_id ON question_items USING btree (question_id, seq);
--;;
CREATE INDEX idx_question_items_responder_run ON question_items USING btree (responder_run_id);
--;;
CREATE INDEX idx_question_items_unanswered ON question_items USING btree (question_id, answer_count) WHERE (answer_count = 0);
--;;
CREATE INDEX idx_question_loop_waits_group_status ON question_loop_waits USING btree (group_id, status);
--;;
CREATE INDEX idx_question_loop_waits_resume_exec ON question_loop_waits USING btree (resume_exec_id);
--;;
CREATE INDEX idx_question_search_audits_doc ON question_search_audits USING btree (doc_id, created_at);
--;;
CREATE INDEX idx_questions_created_by ON questions USING btree (created_by, created_at);
--;;
CREATE INDEX idx_questions_doc_status ON questions USING btree (doc_id, status, created_at);
--;;
CREATE INDEX idx_questions_pm_id ON questions USING btree (pm_id, status);
--;;
CREATE INDEX idx_questions_project_id ON questions USING btree (project_id, status, created_at);
--;;
CREATE UNIQUE INDEX idx_questions_q_id ON questions USING btree (q_id);
--;;
CREATE INDEX idx_questions_status ON questions USING btree (status) WHERE (status = 'pending'::text);
--;;
CREATE INDEX idx_rcf_boundary_axis ON register_context_failures USING btree (boundary, axis_first_mismatch);
--;;
CREATE INDEX idx_rcf_recorded ON register_context_failures USING btree (recorded_at DESC);
--;;
CREATE INDEX idx_rcf_run_time ON register_context_failures USING btree (run_id, recorded_at DESC);
--;;
CREATE INDEX idx_refresh_tokens_expires ON refresh_tokens USING btree (expires_at);
--;;
CREATE INDEX idx_refresh_tokens_session ON refresh_tokens USING btree (session_id);
--;;
CREATE INDEX idx_refresh_tokens_user ON refresh_tokens USING btree (user_id);
--;;
CREATE INDEX idx_reservation_job ON resource_reservation USING btree (job_id);
--;;
CREATE INDEX idx_resource_lock_instance ON resource_lock USING btree (instance_id);
--;;
CREATE INDEX idx_resource_lock_job ON resource_lock USING btree (job_id);
--;;
CREATE INDEX idx_resource_lock_scope ON resource_lock USING btree (project_id, group_id);
--;;
CREATE INDEX idx_resource_lock_sweep_long ON resource_lock USING btree (hold_class, protected, heartbeat_until);
--;;
CREATE INDEX idx_resource_lock_sweep_short ON resource_lock USING btree (hold_class, protected, acquired_at);
--;;
CREATE INDEX idx_review_count_exclusions_doc ON review_count_exclusions USING btree (doc_ref);
--;;
CREATE INDEX idx_review_dry_run_receipts_group_id ON review_dry_run_receipts USING btree (group_id);
--;;
CREATE INDEX idx_review_receipts_expiry ON review_dry_run_receipts USING btree (expires_at);
--;;
CREATE INDEX idx_review_receipts_target ON review_dry_run_receipts USING btree (doc_id, revision_no);
--;;
CREATE INDEX idx_review_receipts_token ON review_dry_run_receipts USING btree (token_id);
--;;
CREATE INDEX idx_review_round_claims_target ON document_review_round_claims USING btree (doc_id, revision_no);
--;;
CREATE INDEX idx_role_permissions_permission ON role_permissions USING btree (permission_id);
--;;
CREATE INDEX idx_run_changes_anchor ON ai_run_source_changes USING btree (doc_id, anchor_seq);
--;;
CREATE INDEX idx_run_changes_doc ON ai_run_source_changes USING btree (doc_id, created_at);
--;;
CREATE INDEX idx_selfcheck_anchor_group ON tr_self_check_anchors USING btree (project_id, group_id);
--;;
CREATE INDEX idx_selfcheck_anchor_tokens_anchor ON tr_self_check_anchor_tokens USING btree (anchor_id);
--;;
CREATE INDEX idx_selfcheck_doc_created ON tr_self_check_runs USING btree (tr_doc_id, created_at DESC, self_check_run_id DESC);
--;;
CREATE INDEX idx_selfcheck_finished ON tr_self_check_runs USING btree (finished_at);
--;;
CREATE INDEX idx_selfcheck_owner_created ON tr_self_check_runs USING btree (owner_token_id, created_at DESC, self_check_run_id DESC);
--;;
CREATE INDEX idx_selfcheck_owner_parent ON tr_self_check_owner_scopes USING btree (ai_run_id, hop_id, provider_attempt_id);
--;;
CREATE INDEX idx_selfcheck_owner_token ON tr_self_check_owner_scopes USING btree (owner_token_id);
--;;
CREATE INDEX idx_selfcheck_progress_scope ON tr_self_check_run_progress USING btree (scope_id);
--;;
CREATE INDEX idx_selfcheck_project_group_status ON tr_self_check_runs USING btree (project_id, group_id, status);
--;;
CREATE INDEX idx_selfcheck_queue ON tr_self_check_runs USING btree (status, queue_order);
--;;
CREATE INDEX idx_selfcheck_queue_key ON tr_self_check_runs USING btree (queue_key, status);
--;;
CREATE INDEX idx_selfcheck_recovery ON tr_self_check_runs USING btree (recovery_state, project_id);
--;;
CREATE INDEX idx_selfcheck_verify_stage ON tr_self_check_runs USING btree (verify_stage_key);
--;;
CREATE INDEX idx_server_logs_fingerprint ON server_logs USING btree (fingerprint, first_seen_at);
--;;
CREATE INDEX idx_server_logs_last_seen ON server_logs USING btree (last_seen_at);
--;;
CREATE INDEX idx_server_logs_level_seen ON server_logs USING btree (level, last_seen_at);
--;;
CREATE INDEX idx_snapshot_requests_cleanup ON snapshot_requests USING btree (status, expires_at, cleanup_next_at);
--;;
CREATE INDEX idx_snapshot_requests_lineage ON snapshot_requests USING btree (project_id, group_id, chain_id, status);
--;;
CREATE INDEX idx_snapshot_requests_pending ON snapshot_requests USING btree (project_id, group_id, status, requested_at);
--;;
CREATE INDEX idx_snapshot_usages_document ON snapshot_usages USING btree (document_id, used_at);
--;;
CREATE INDEX idx_snapshot_usages_run ON snapshot_usages USING btree (run_id, used_at);
--;;
CREATE INDEX idx_snapshot_usages_snapshot ON snapshot_usages USING btree (snapshot_id, used_at);
--;;
CREATE INDEX idx_sub_groups_group ON sub_groups USING btree (group_id);
--;;
CREATE INDEX idx_system_paths_position ON system_paths USING btree ("position");
--;;
CREATE INDEX idx_team_members_user ON team_members USING btree (user_id);
--;;
CREATE INDEX idx_team_project_roles_project ON team_project_roles USING btree (project_id);
--;;
CREATE INDEX idx_test_case_evidence_att ON test_case_evidence USING btree (attachment_id);
--;;
CREATE INDEX idx_test_case_evidence_case ON test_case_evidence USING btree (case_id, link_state);
--;;
CREATE INDEX idx_test_case_evidence_run ON test_case_evidence USING btree (exec_id, content_sha256);
--;;
CREATE INDEX idx_test_case_remarks_doc ON test_case_remarks USING btree (doc_id, case_id);
--;;
CREATE INDEX idx_test_case_remarks_scenario ON test_case_remarks USING btree (scenario_id, scenario_case_id);
--;;
CREATE INDEX idx_test_case_reviews_case ON test_case_reviews USING btree (case_id, created_at);
--;;
CREATE INDEX idx_test_case_reviews_run ON test_case_reviews USING btree (exec_id);
--;;
CREATE INDEX idx_test_case_reviews_scenario ON test_case_reviews USING btree (scenario_id, created_at);
--;;
CREATE INDEX idx_test_case_runs_case ON test_case_runs USING btree (case_id, definition_version, started_at);
--;;
CREATE INDEX idx_test_case_runs_job ON test_case_runs USING btree (engine_job_id);
--;;
CREATE INDEX idx_test_case_runs_scenario ON test_case_runs USING btree (scenario_id, started_at);
--;;
CREATE INDEX idx_test_run_cases_run ON test_run_cases USING btree (run_id, id);
--;;
CREATE INDEX idx_test_runs_doc ON test_runs USING btree (doc_id, created_at DESC);
--;;
CREATE INDEX idx_test_runs_tsr_doc_id ON test_runs USING btree (tsr_doc_id);
--;;
CREATE INDEX idx_test_scenario_approvals_scenario ON test_scenario_approvals USING btree (scenario_id, approved_at);
--;;
CREATE INDEX idx_token_blacklist_expires ON token_blacklist USING btree (expires_at);
--;;
CREATE INDEX idx_token_blacklist_user ON token_blacklist USING btree (user_id);
--;;
CREATE INDEX idx_tokens_expires_at ON tokens USING btree (expires_at);
--;;
CREATE INDEX idx_tokens_group_id ON tokens USING btree (group_id);
--;;
CREATE INDEX idx_tokens_issued_to ON tokens USING btree (issued_to);
--;;
CREATE INDEX idx_tokens_project ON tokens USING btree (project);
--;;
CREATE INDEX idx_tr2_attempt_doc ON tr2_approval_attempts USING btree (tr2_doc_id, id DESC);
--;;
CREATE INDEX idx_tr2_attempt_group_state ON tr2_approval_attempts USING btree (group_id, state);
--;;
CREATE INDEX idx_tr2_attempt_stale ON tr2_approval_attempts USING btree (state, heartbeat_at);
--;;
CREATE INDEX idx_tr_history_recovery_group_phase ON tr_history_recovery USING btree (group_id, phase);
--;;
CREATE INDEX idx_tr_history_recovery_source ON tr_history_recovery USING btree (source_ledger_row_id, id);
--;;
CREATE INDEX idx_tr_self_check_runs_group_id ON tr_self_check_runs USING btree (group_id);
--;;
CREATE UNIQUE INDEX idx_trl_attempt ON tr_commit_ledger USING btree (attempt_id);
--;;
CREATE INDEX idx_trl_doc ON tr_commit_ledger USING btree (doc_id, id DESC);
--;;
CREATE INDEX idx_trl_group ON tr_commit_ledger USING btree (group_id, id DESC);
--;;
CREATE INDEX idx_tv_scenarios_tv_doc ON tv_scenarios USING btree (tv_doc_id);
--;;
CREATE UNIQUE INDEX idx_ucsa_group_one_shot_token_id ON user_chat_source_access USING btree (one_shot_token_id);
--;;
CREATE INDEX idx_ucsa_one_shot_token_id ON user_chat_source_access_legacy_177 USING btree (one_shot_token_id);
--;;
CREATE INDEX idx_upr_role ON user_project_roles USING btree (role_id);
--;;
CREATE INDEX idx_user_chat_flow_provider_group_id ON user_chat_flow_provider USING btree (group_id);
--;;
CREATE INDEX idx_user_chat_source_access_group_id ON user_chat_source_access USING btree (group_id);
--;;
CREATE INDEX idx_user_quick_messages_user ON user_quick_messages USING btree (user_id);
--;;
CREATE INDEX idx_users_active ON users USING btree (is_active);
--;;
CREATE INDEX idx_wf_item_results_item_id ON workflow_item_results USING btree (item_id);
--;;
CREATE INDEX idx_wf_item_results_status ON workflow_item_results USING btree (item_id, status);
--;;
CREATE UNIQUE INDEX idx_wfseq_doc_id ON workflow_sequences USING btree (doc_id);
--;;
CREATE INDEX idx_wfseq_head_advanced ON workflow_sequences USING btree (head_advanced_at) WHERE (head_advanced_at IS NULL);
--;;
CREATE INDEX idx_wfseq_items_seq_order ON workflow_sequence_items USING btree (sequence_id, sort_order);
--;;
CREATE INDEX idx_workflow_events_document_created ON workflow_events USING btree (document_id, created_at DESC);
--;;
CREATE INDEX idx_workflow_events_group_created ON workflow_events USING btree (group_id, created_at DESC);
--;;
CREATE INDEX idx_workflow_events_project_created ON workflow_events USING btree (project_id, created_at DESC);
--;;
CREATE INDEX idx_workflow_events_type_created ON workflow_events USING btree (event_type, created_at DESC);
--;;
CREATE INDEX idx_workflow_return_point_docs_doc_id ON workflow_return_point_docs USING btree (doc_id);
--;;
CREATE INDEX idx_workflow_sequence_items_source_doc_id ON workflow_sequence_items USING btree (source_doc_id);
--;;
CREATE INDEX idx_workspace_members_user ON workspace_members USING btree (user_id);
--;;
CREATE INDEX idx_workspace_project_access_ws ON workspace_project_access USING btree (workspace_id, user_id);
--;;
CREATE INDEX idx_workspace_teams_team ON workspace_teams USING btree (team_id);
--;;
CREATE INDEX idx_wrpd_rp_seq ON workflow_return_point_docs USING btree (return_point_id, seq);
--;;
CREATE INDEX ix_message_audio_expiry ON message_audio USING btree (state, created_at);
--;;
CREATE INDEX ix_message_audio_flow ON message_audio USING btree (flow_id);
--;;
CREATE INDEX ix_message_images_expiry ON message_images USING btree (state, created_at);
--;;
CREATE INDEX ix_message_images_flow ON message_images USING btree (flow_id);
--;;
CREATE UNIQUE INDEX uq_agent_credentials_active ON agent_credentials USING btree (agent_id) WHERE (revoked_at IS NULL);
--;;
CREATE UNIQUE INDEX uq_agent_enrollments_pending ON agent_enrollments USING btree (agent_id) WHERE ((consumed_at IS NULL) AND (revoked_at IS NULL));
--;;
CREATE UNIQUE INDEX uq_agent_jobs_active ON agent_jobs USING btree (job_id) WHERE (status = ANY (ARRAY['NEW'::text, 'CLAIMED'::text, 'STARTED'::text]));
--;;
CREATE UNIQUE INDEX uq_ai_evaluation_sets_name_hash ON ai_evaluation_sets USING btree (name_key_hash);
--;;
CREATE UNIQUE INDEX uq_ai_groups_owner_default_key ON ai_groups USING btree (owner_key, default_key);
--;;
CREATE UNIQUE INDEX uq_ai_groups_owner_name_hash ON ai_groups USING btree (owner_key, name_key_hash);
--;;
CREATE UNIQUE INDEX uq_ai_groups_owner_role_group_key ON ai_groups USING btree (owner_key, role_group_key);
--;;
CREATE UNIQUE INDEX uq_dtt_global_type ON document_type_templates USING btree (type_code) WHERE (project_id IS NULL);
--;;
CREATE UNIQUE INDEX uq_edb_block ON evidence_delete_bulk_runs USING btree (source_doc_id, block_id);
--;;
CREATE UNIQUE INDEX uq_edr_pending_slot ON evidence_delete_requests USING btree (pending_slot);
--;;
CREATE UNIQUE INDEX uq_git_merge_session_open ON git_merge_session USING btree (group_id) WHERE (status = 'open'::text);
--;;
CREATE UNIQUE INDEX uq_question_loop_waits_loop_run ON question_loop_waits USING btree (loop_run_id);
--;;
CREATE UNIQUE INDEX uq_review_count_exclusions_review ON review_count_exclusions USING btree (review_id);
--;;
CREATE UNIQUE INDEX uq_snapshot_pending_owner ON snapshot_requests USING btree (project_id, group_id, COALESCE(NULLIF(chain_id, ''::text), run_id)) WHERE (status = 'requested'::text);
--;;
CREATE UNIQUE INDEX uq_test_case_runs_idem ON test_case_runs USING btree (case_id, idempotency_key);
--;;
CREATE UNIQUE INDEX uq_test_cases_label ON test_cases USING btree (scenario_id, case_label);
--;;
CREATE UNIQUE INDEX uq_test_scenarios_anchor ON test_scenarios USING btree (anchor_doc_id);
--;;
CREATE UNIQUE INDEX uq_test_scenarios_card ON test_scenarios USING btree (flow_id, node_key);
--;;
CREATE UNIQUE INDEX uq_wfseq_items_result_doc ON workflow_sequence_items USING btree (result_doc_id) WHERE (result_doc_id IS NOT NULL);
--;;
CREATE UNIQUE INDEX ux_ai_providers_system_name ON ai_providers USING btree (name) WHERE ((owner_scope = 'system'::text) AND (deleted_at IS NULL));
--;;
CREATE UNIQUE INDEX ux_ai_providers_user_name ON ai_providers USING btree (owner_user_id, name) WHERE ((owner_scope = 'user'::text) AND (deleted_at IS NULL));
--;;
CREATE UNIQUE INDEX ux_ari_inv ON ai_role_invocations USING btree (inv_id);
--;;
CREATE UNIQUE INDEX ux_ari_run_launch ON ai_role_invocations USING btree (ai_run_id, launch_no);
--;;
CREATE UNIQUE INDEX ux_attachments_doc_filename ON attachments USING btree (doc_id, filename);
--;;
CREATE UNIQUE INDEX ux_attachments_file_path ON attachments USING btree (file_path);
--;;
CREATE UNIQUE INDEX ux_commit_reflections_card_commit ON commit_reflections USING btree (group_id, node_key, commit_sha);
--;;
CREATE UNIQUE INDEX ux_conversation_participants_doc_key ON conversation_participants USING btree (doc_id, participant_key);
--;;
CREATE UNIQUE INDEX ux_conversation_turns_doc_seq ON conversation_turns USING btree (doc_id, seq);
--;;
CREATE UNIQUE INDEX ux_conversation_turns_idem ON conversation_turns USING btree (doc_id, idempotency_hash);
--;;
CREATE UNIQUE INDEX ux_doc_types_global ON document_types USING btree (series, type_code) WHERE (project_id IS NULL);
--;;
CREATE UNIQUE INDEX ux_doc_types_project ON document_types USING btree (project_id, series, type_code) WHERE (project_id IS NOT NULL);
--;;
CREATE UNIQUE INDEX ux_documents_doc_id ON documents USING btree (doc_id);
--;;
CREATE UNIQUE INDEX ux_graph_card_completions_key ON graph_card_completions USING btree (run_id, node_key, attempt_id, result_doc_id, generation);
--;;
CREATE UNIQUE INDEX ux_projects_project_name ON projects USING btree (project_name);
--;;
CREATE UNIQUE INDEX ux_questions_doc ON questions USING btree (doc_id) WHERE (doc_id IS NOT NULL);
--;;
CREATE UNIQUE INDEX ux_roles_name ON roles USING btree (role_name);
--;;
CREATE UNIQUE INDEX ux_teams_name ON teams USING btree (name);
--;;
CREATE UNIQUE INDEX ux_tokens_hash ON tokens USING btree (hash);
--;;
CREATE UNIQUE INDEX ux_upr_user_project ON user_project_roles USING btree (user_id, project_id);
--;;
CREATE UNIQUE INDEX ux_users_email ON users USING btree (email);
--;;
CREATE UNIQUE INDEX ux_users_username ON users USING btree (username);
--;;
CREATE OR REPLACE VIEW v_tv_progress AS
 SELECT d.doc_id,
    d.project_id,
    d.module,
    d.group_id,
    d.title,
    d.status,
    d.tv_type,
    d.pass_criteria,
    d.worker_tier,
    ((d.meta)::jsonb ->> 'tv_clear_scope'::text) AS tv_clear_scope,
    ((d.meta)::jsonb ->> 'tv_progress'::text) AS tv_progress_note,
    ((d.meta)::jsonb ->> 'tv_baseline_doc_id'::text) AS tv_baseline_doc_id,
    ((d.meta)::jsonb ->> 'tv_re_run_reason'::text) AS tv_re_run_reason,
    count(ts.id) AS scenario_total,
    sum(
        CASE
            WHEN (ts.disabled = 0) THEN 1
            ELSE 0
        END) AS scenario_active,
    sum(
        CASE
            WHEN ((ts.result IS NOT NULL) AND (ts.disabled = 0)) THEN 1
            ELSE 0
        END) AS scenario_done,
    sum(
        CASE
            WHEN ((ts.result = 'pass'::text) AND (ts.disabled = 0)) THEN 1
            ELSE 0
        END) AS scenario_pass,
    sum(
        CASE
            WHEN ((ts.result = 'fail'::text) AND (ts.disabled = 0)) THEN 1
            ELSE 0
        END) AS scenario_fail,
    d.owner_id,
    d.created_at,
    d.updated_at
   FROM (documents d
     LEFT JOIN tv_scenarios ts ON ((ts.tv_doc_id = d.doc_id)))
  WHERE (d.tv_type IS NOT NULL)
  GROUP BY d.id;
--;;
ALTER TABLE ONLY agent_credentials
    ADD CONSTRAINT agent_credentials_agent_id_fkey FOREIGN KEY (agent_id) REFERENCES agents(agent_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY agent_enrollments
    ADD CONSTRAINT agent_enrollments_agent_id_fkey FOREIGN KEY (agent_id) REFERENCES agents(agent_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY agents
    ADD CONSTRAINT agents_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES users(user_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY ai_evaluation_runs
    ADD CONSTRAINT ai_evaluation_runs_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY ai_evaluation_runs
    ADD CONSTRAINT ai_evaluation_runs_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_evaluation_scores
    ADD CONSTRAINT ai_evaluation_scores_evaluation_id_fkey FOREIGN KEY (evaluation_id) REFERENCES ai_evaluations(evaluation_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_evaluation_sets
    ADD CONSTRAINT ai_evaluation_sets_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY ai_evaluations
    ADD CONSTRAINT ai_evaluations_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY ai_group_member_roles
    ADD CONSTRAINT ai_group_member_roles_ai_group_id_fkey FOREIGN KEY (ai_group_id) REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_group_member_roles
    ADD CONSTRAINT ai_group_member_roles_member_id_fkey FOREIGN KEY (member_id) REFERENCES ai_group_members(member_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_group_member_roles
    ADD CONSTRAINT ai_group_member_roles_role_id_fkey FOREIGN KEY (role_id) REFERENCES ai_group_roles(role_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_group_members
    ADD CONSTRAINT ai_group_members_ai_group_id_fkey FOREIGN KEY (ai_group_id) REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_group_role_profiles
    ADD CONSTRAINT ai_group_role_profiles_ai_group_id_fkey FOREIGN KEY (ai_group_id) REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_group_roles
    ADD CONSTRAINT ai_group_roles_ai_group_id_fkey FOREIGN KEY (ai_group_id) REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_group_runtime_bindings
    ADD CONSTRAINT ai_group_runtime_bindings_ai_group_id_fkey FOREIGN KEY (ai_group_id) REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_invoke_document_review_loops
    ADD CONSTRAINT ai_invoke_document_review_loops_doc_ref_fkey FOREIGN KEY (doc_ref) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_invoke_document_review_loops
    ADD CONSTRAINT ai_invoke_document_review_loops_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_invoke_document_review_loops
    ADD CONSTRAINT ai_invoke_document_review_loops_reviewer_provider_id_fkey FOREIGN KEY (reviewer_provider_id) REFERENCES ai_providers(provider_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY ai_invoke_document_review_loops
    ADD CONSTRAINT ai_invoke_document_review_loops_rework_provider_id_fkey FOREIGN KEY (rework_provider_id) REFERENCES ai_providers(provider_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY ai_invoke_paused_chains
    ADD CONSTRAINT ai_invoke_paused_chains_continuation_base_provider_id_fkey FOREIGN KEY (continuation_base_provider_id) REFERENCES ai_providers(provider_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY ai_invoke_paused_chains
    ADD CONSTRAINT ai_invoke_paused_chains_continuation_work_executor_provide_fkey FOREIGN KEY (continuation_work_executor_provider_id) REFERENCES ai_providers(provider_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY ai_invoke_paused_chains
    ADD CONSTRAINT ai_invoke_paused_chains_doc_ref_fkey FOREIGN KEY (doc_ref) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_invoke_paused_chains
    ADD CONSTRAINT ai_invoke_paused_chains_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_invoke_paused_chains
    ADD CONSTRAINT ai_invoke_paused_chains_paused_by_fkey FOREIGN KEY (paused_by) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_invoke_runs
    ADD CONSTRAINT ai_invoke_runs_group_id_fkey1 FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_invoke_runs
    ADD CONSTRAINT ai_invoke_runs_issued_to_fkey1 FOREIGN KEY (issued_to) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY ai_invoke_runs
    ADD CONSTRAINT ai_invoke_runs_project_id_fkey1 FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_invoke_runs
    ADD CONSTRAINT ai_invoke_runs_provider_id_fkey1 FOREIGN KEY (provider_id) REFERENCES ai_providers(provider_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY ai_provider_doctype_map
    ADD CONSTRAINT ai_provider_doctype_map_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_provider_doctype_map
    ADD CONSTRAINT ai_provider_doctype_map_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES ai_providers(provider_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_providers
    ADD CONSTRAINT ai_providers_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_providers
    ADD CONSTRAINT ai_providers_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY ai_providers
    ADD CONSTRAINT ai_providers_target_agent_id_fkey FOREIGN KEY (target_agent_id) REFERENCES agents(agent_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY answers
    ADD CONSTRAINT answers_new_author_id_fkey FOREIGN KEY (author_id) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY answers
    ADD CONSTRAINT answers_new_question_item_id_fkey FOREIGN KEY (question_item_id) REFERENCES question_items(id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY attachment_upload_requests
    ADD CONSTRAINT attachment_upload_requests_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY attachments
    ADD CONSTRAINT attachments_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY attachments
    ADD CONSTRAINT attachments_uploaded_by_fkey FOREIGN KEY (uploaded_by) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY auth_sessions
    ADD CONSTRAINT auth_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY backup_codes
    ADD CONSTRAINT backup_codes_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY chat_card_layout_marks
    ADD CONSTRAINT chat_card_layout_marks_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY chat_card_role_audit
    ADD CONSTRAINT chat_card_role_audit_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY chat_card_setting_audit
    ADD CONSTRAINT chat_card_setting_audit_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY chat_placed_cards
    ADD CONSTRAINT chat_placed_cards_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY commit_reflection_files
    ADD CONSTRAINT commit_reflection_files_reflection_id_fkey FOREIGN KEY (reflection_id) REFERENCES commit_reflections(id);
--;;
ALTER TABLE ONLY conversation_backward_page_audit
    ADD CONSTRAINT conversation_backward_page_audit_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY conversation_docs
    ADD CONSTRAINT conversation_docs_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY conversation_participants
    ADD CONSTRAINT conversation_participants_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY conversation_turns
    ADD CONSTRAINT conversation_turns_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_mention_copies
    ADD CONSTRAINT document_mention_copies_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_review_round_claims
    ADD CONSTRAINT document_review_round_claims_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_reviews
    ADD CONSTRAINT document_reviews_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_revisions
    ADD CONSTRAINT document_revisions_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY document_revisions
    ADD CONSTRAINT document_revisions_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_type_descriptions
    ADD CONSTRAINT document_type_descriptions_document_type_id_fkey FOREIGN KEY (document_type_id) REFERENCES document_types(id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_type_names
    ADD CONSTRAINT document_type_names_document_type_id_fkey FOREIGN KEY (document_type_id) REFERENCES document_types(id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_type_template_contents
    ADD CONSTRAINT document_type_template_contents_template_id_fkey FOREIGN KEY (template_id) REFERENCES document_type_templates(id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_type_template_contents
    ADD CONSTRAINT document_type_template_contents_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY document_type_templates
    ADD CONSTRAINT document_type_templates__new_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY document_type_templates
    ADD CONSTRAINT document_type_templates__new_uploaded_by_fkey FOREIGN KEY (uploaded_by) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY document_types
    ADD CONSTRAINT document_types_new_project_id_fkey1 FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY documents
    ADD CONSTRAINT documents_new_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id);
--;;
ALTER TABLE ONLY documents
    ADD CONSTRAINT documents_new_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY documents
    ADD CONSTRAINT documents_new_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id);
--;;
ALTER TABLE ONLY documents
    ADD CONSTRAINT documents_new_sub_group_id_fkey FOREIGN KEY (sub_group_id) REFERENCES sub_groups(sub_group_id);
--;;
ALTER TABLE ONLY events
    ADD CONSTRAINT events_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY events
    ADD CONSTRAINT events_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id);
--;;
ALTER TABLE ONLY events
    ADD CONSTRAINT events_related_doc_id_fkey FOREIGN KEY (related_doc_id) REFERENCES documents(doc_id);
--;;
ALTER TABLE ONLY evidence_delete_bulk_runs
    ADD CONSTRAINT evidence_delete_bulk_runs_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY evidence_delete_claims
    ADD CONSTRAINT evidence_delete_claims_request_id_fkey FOREIGN KEY (request_id) REFERENCES evidence_delete_requests(request_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY evidence_delete_requests
    ADD CONSTRAINT evidence_delete_requests_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY group_git_state
    ADD CONSTRAINT fk_group_git_state_merge FOREIGN KEY (merge_id) REFERENCES git_merge_session(merge_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY user_chat_source_access
    ADD CONSTRAINT fk_ucsa_group_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_chat_source_access
    ADD CONSTRAINT fk_ucsa_group_token FOREIGN KEY (one_shot_token_id) REFERENCES tokens(token_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY user_chat_source_access
    ADD CONSTRAINT fk_ucsa_group_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY gate_archive_checkpoints
    ADD CONSTRAINT gate_archive_checkpoints_decision_id_fkey FOREIGN KEY (decision_id) REFERENCES gate_decisions(decision_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY gate_decision_effects
    ADD CONSTRAINT gate_decision_effects_decision_id_fkey FOREIGN KEY (decision_id) REFERENCES gate_decisions(decision_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY git_merge_session_claim
    ADD CONSTRAINT git_merge_session_claim_merge_id_fkey FOREIGN KEY (merge_id) REFERENCES git_merge_session(merge_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY git_merge_session_file
    ADD CONSTRAINT git_merge_session_file_merge_id_fkey FOREIGN KEY (merge_id) REFERENCES git_merge_session(merge_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY git_merge_session
    ADD CONSTRAINT git_merge_session_group_id_fkey FOREIGN KEY (group_id) REFERENCES group_git_state(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY git_project_lock
    ADD CONSTRAINT git_project_lock_owner_instance_id_fkey FOREIGN KEY (owner_instance_id) REFERENCES server_instance(instance_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY git_project_lock
    ADD CONSTRAINT git_project_lock_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY git_terminal_cleanup_snapshots
    ADD CONSTRAINT git_terminal_cleanup_snapshots_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_assignments
    ADD CONSTRAINT graph_assignments_group_id_assigned_revision_no_fkey FOREIGN KEY (group_id, assigned_revision_no) REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_assignments
    ADD CONSTRAINT graph_assignments_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_attempt_runs
    ADD CONSTRAINT graph_attempt_runs_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES graph_node_attempts(attempt_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_attempt_runs
    ADD CONSTRAINT graph_attempt_runs_run_id_fkey FOREIGN KEY (run_id) REFERENCES graph_runs(run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_card_counters
    ADD CONSTRAINT graph_card_counters_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_card_numbers
    ADD CONSTRAINT graph_card_numbers_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_draft_edges
    ADD CONSTRAINT graph_draft_edges_group_id_fkey FOREIGN KEY (group_id) REFERENCES graph_drafts(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_draft_nodes
    ADD CONSTRAINT graph_draft_nodes_group_id_fkey FOREIGN KEY (group_id) REFERENCES graph_drafts(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_drafts
    ADD CONSTRAINT graph_drafts_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_flow_guards
    ADD CONSTRAINT graph_flow_guards_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_identity_records
    ADD CONSTRAINT graph_identity_records_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_identity_rows
    ADD CONSTRAINT graph_identity_rows_group_id_fkey FOREIGN KEY (group_id) REFERENCES graph_identity_records(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_layout_undo
    ADD CONSTRAINT graph_layout_undo_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_line_edge_order
    ADD CONSTRAINT graph_line_edge_order_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_line_mainlines
    ADD CONSTRAINT graph_line_mainlines_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_line_pins
    ADD CONSTRAINT graph_line_pins_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_attempts
    ADD CONSTRAINT graph_node_attempts_run_id_fkey FOREIGN KEY (run_id) REFERENCES graph_runs(run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_command_runs
    ADD CONSTRAINT graph_node_command_runs_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_commands
    ADD CONSTRAINT graph_node_commands_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_documents
    ADD CONSTRAINT graph_node_documents_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_memos
    ADD CONSTRAINT graph_node_memos_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_positions
    ADD CONSTRAINT graph_node_positions_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_role_init
    ADD CONSTRAINT graph_node_role_init_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_role_slots
    ADD CONSTRAINT graph_node_role_slots_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_runs
    ADD CONSTRAINT graph_node_runs_run_id_fkey FOREIGN KEY (run_id) REFERENCES graph_runs(run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_settings
    ADD CONSTRAINT graph_node_settings_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_settings_version
    ADD CONSTRAINT graph_node_settings_version_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_node_title_states
    ADD CONSTRAINT graph_node_title_states_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_propagations
    ADD CONSTRAINT graph_propagations_run_id_node_key_fkey FOREIGN KEY (run_id, node_key) REFERENCES graph_node_runs(run_id, node_key) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_propagations
    ADD CONSTRAINT graph_propagations_run_id_source_event_seq_fkey FOREIGN KEY (run_id, source_event_seq) REFERENCES graph_run_events(run_id, event_seq) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_recovery_inputs
    ADD CONSTRAINT graph_recovery_inputs_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_recovery_requests
    ADD CONSTRAINT graph_recovery_requests_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_retired_node_keys
    ADD CONSTRAINT graph_retired_node_keys_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_revision_edges
    ADD CONSTRAINT graph_revision_edges_group_id_revision_no_fkey FOREIGN KEY (group_id, revision_no) REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_revision_edges
    ADD CONSTRAINT graph_revision_edges_group_id_revision_no_source_node_key_fkey FOREIGN KEY (group_id, revision_no, source_node_key) REFERENCES graph_revision_nodes(group_id, revision_no, node_key) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_revision_edges
    ADD CONSTRAINT graph_revision_edges_group_id_revision_no_target_node_key_fkey FOREIGN KEY (group_id, revision_no, target_node_key) REFERENCES graph_revision_nodes(group_id, revision_no, node_key) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_revision_nodes
    ADD CONSTRAINT graph_revision_nodes_group_id_revision_no_fkey FOREIGN KEY (group_id, revision_no) REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_revisions
    ADD CONSTRAINT graph_revisions_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_root_bindings
    ADD CONSTRAINT graph_root_bindings_group_id_bound_at_revision_no_node_key_fkey FOREIGN KEY (group_id, bound_at_revision_no, node_key) REFERENCES graph_revision_nodes(group_id, revision_no, node_key) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_root_bindings
    ADD CONSTRAINT graph_root_bindings_group_id_fkey FOREIGN KEY (group_id) REFERENCES graph_assignments(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_run_command_requests
    ADD CONSTRAINT graph_run_command_requests_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_run_events
    ADD CONSTRAINT graph_run_events_run_id_fkey FOREIGN KEY (run_id) REFERENCES graph_runs(run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_run_policy_entries
    ADD CONSTRAINT graph_run_policy_entries_run_id_fkey FOREIGN KEY (run_id) REFERENCES graph_runs(run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_run_token_map
    ADD CONSTRAINT graph_run_token_map_run_id_node_key_fkey FOREIGN KEY (run_id, node_key) REFERENCES graph_node_runs(run_id, node_key) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_runs
    ADD CONSTRAINT graph_runs_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_runs
    ADD CONSTRAINT graph_runs_group_id_revision_no_fkey FOREIGN KEY (group_id, revision_no) REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_stage_assignments
    ADD CONSTRAINT graph_stage_assignments_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES graph_node_attempts(attempt_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_stage_assignments
    ADD CONSTRAINT graph_stage_assignments_run_id_fkey FOREIGN KEY (run_id) REFERENCES graph_runs(run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_viewports
    ADD CONSTRAINT graph_viewports_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY graph_viewports
    ADD CONSTRAINT graph_viewports_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY group_ai_lease_events
    ADD CONSTRAINT group_ai_lease_events_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY group_ai_leases
    ADD CONSTRAINT group_ai_leases_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY group_ai_leases
    ADD CONSTRAINT group_ai_leases_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY group_events
    ADD CONSTRAINT group_events_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id);
--;;
ALTER TABLE ONLY group_git_state
    ADD CONSTRAINT group_git_state_approval_freeze_job_id_fkey FOREIGN KEY (approval_freeze_job_id) REFERENCES operation_job(job_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY group_git_state
    ADD CONSTRAINT group_git_state_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY groups
    ADD CONSTRAINT groups_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES groups(group_id);
--;;
ALTER TABLE ONLY groups
    ADD CONSTRAINT groups_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id);
--;;
ALTER TABLE ONLY legacy_admission_gate
    ADD CONSTRAINT legacy_admission_gate_legacy_instance_id_fkey FOREIGN KEY (legacy_instance_id) REFERENCES server_instance(instance_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY legacy_admission_gate
    ADD CONSTRAINT legacy_admission_gate_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY notification_seen
    ADD CONSTRAINT notification_seen_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY numbering_jobs
    ADD CONSTRAINT numbering_jobs_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id);
--;;
ALTER TABLE ONLY numbering_jobs
    ADD CONSTRAINT numbering_jobs_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY operation_job
    ADD CONSTRAINT operation_job_lease_owner_fkey FOREIGN KEY (lease_owner) REFERENCES server_instance(instance_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY operation_job
    ADD CONSTRAINT operation_job_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY project_attachment_request_settings
    ADD CONSTRAINT project_attachment_request_settings_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY project_git_config
    ADD CONSTRAINT project_git_config_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY project_messages
    ADD CONSTRAINT project_messages_project_fkey FOREIGN KEY (project) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY project_modules
    ADD CONSTRAINT project_modules_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id);
--;;
ALTER TABLE ONLY project_settings
    ADD CONSTRAINT project_settings_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY project_test_commands
    ADD CONSTRAINT project_test_commands_project_fkey FOREIGN KEY (project) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY projects
    ADD CONSTRAINT projects_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id);
--;;
ALTER TABLE ONLY question_items
    ADD CONSTRAINT question_items_question_id_fkey FOREIGN KEY (question_id) REFERENCES questions(id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY questions
    ADD CONSTRAINT questions_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY questions
    ADD CONSTRAINT questions_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY questions
    ADD CONSTRAINT questions_pm_id_fkey FOREIGN KEY (pm_id) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY questions
    ADD CONSTRAINT questions_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY refresh_tokens
    ADD CONSTRAINT refresh_tokens_replaced_by_fkey FOREIGN KEY (replaced_by) REFERENCES refresh_tokens(jti);
--;;
ALTER TABLE ONLY refresh_tokens
    ADD CONSTRAINT refresh_tokens_session_id_fkey FOREIGN KEY (session_id) REFERENCES auth_sessions(session_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY refresh_tokens
    ADD CONSTRAINT refresh_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY register_context_failures
    ADD CONSTRAINT register_context_failures_run_id_fkey FOREIGN KEY (run_id) REFERENCES ai_invoke_runs(run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY remote_tool_grant_scope
    ADD CONSTRAINT remote_tool_grant_scope_grant_id_fkey FOREIGN KEY (grant_id) REFERENCES remote_tool_grant(grant_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY remote_tool_op_log
    ADD CONSTRAINT remote_tool_op_log_grant_id_fkey1 FOREIGN KEY (grant_id) REFERENCES remote_tool_grant(grant_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY resource_lock
    ADD CONSTRAINT resource_lock_instance_id_fkey FOREIGN KEY (instance_id) REFERENCES server_instance(instance_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY resource_lock
    ADD CONSTRAINT resource_lock_job_id_fkey FOREIGN KEY (job_id) REFERENCES operation_job(job_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY resource_lock
    ADD CONSTRAINT resource_lock_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY resource_reservation
    ADD CONSTRAINT resource_reservation_job_id_fkey FOREIGN KEY (job_id) REFERENCES operation_job(job_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY review_dry_run_receipts
    ADD CONSTRAINT review_dry_run_receipts_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY review_dry_run_receipts
    ADD CONSTRAINT review_dry_run_receipts_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id);
--;;
ALTER TABLE ONLY review_dry_run_receipts
    ADD CONSTRAINT review_dry_run_receipts_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id);
--;;
ALTER TABLE ONLY review_dry_run_receipts
    ADD CONSTRAINT review_dry_run_receipts_token_id_fkey FOREIGN KEY (token_id) REFERENCES tokens(token_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY role_permissions
    ADD CONSTRAINT role_permissions_permission_id_fkey FOREIGN KEY (permission_id) REFERENCES permissions(permission_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY role_permissions
    ADD CONSTRAINT role_permissions_role_id_fkey FOREIGN KEY (role_id) REFERENCES roles(role_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY sub_groups
    ADD CONSTRAINT sub_groups_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY system_settings
    ADD CONSTRAINT system_settings_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY team_members
    ADD CONSTRAINT team_members_added_by_fkey FOREIGN KEY (added_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY team_members
    ADD CONSTRAINT team_members_team_id_fkey FOREIGN KEY (team_id) REFERENCES teams(team_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY team_members
    ADD CONSTRAINT team_members_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY team_project_roles
    ADD CONSTRAINT team_project_roles_granted_by_fkey FOREIGN KEY (granted_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY team_project_roles
    ADD CONSTRAINT team_project_roles_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY team_project_roles
    ADD CONSTRAINT team_project_roles_role_id_fkey FOREIGN KEY (role_id) REFERENCES roles(role_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY team_project_roles
    ADD CONSTRAINT team_project_roles_team_id_fkey FOREIGN KEY (team_id) REFERENCES teams(team_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY teams
    ADD CONSTRAINT teams_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY test_case_evidence
    ADD CONSTRAINT test_case_evidence_case_id_fkey FOREIGN KEY (case_id) REFERENCES test_cases(case_id);
--;;
ALTER TABLE ONLY test_case_evidence
    ADD CONSTRAINT test_case_evidence_exec_id_fkey FOREIGN KEY (exec_id) REFERENCES test_case_runs(exec_id);
--;;
ALTER TABLE ONLY test_case_evidence
    ADD CONSTRAINT test_case_evidence_scenario_id_fkey FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id);
--;;
ALTER TABLE ONLY test_case_reviews
    ADD CONSTRAINT test_case_reviews_case_id_fkey FOREIGN KEY (case_id) REFERENCES test_cases(case_id);
--;;
ALTER TABLE ONLY test_case_reviews
    ADD CONSTRAINT test_case_reviews_exec_id_fkey FOREIGN KEY (exec_id) REFERENCES test_case_runs(exec_id);
--;;
ALTER TABLE ONLY test_case_reviews
    ADD CONSTRAINT test_case_reviews_scenario_id_fkey FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id);
--;;
ALTER TABLE ONLY test_case_runs
    ADD CONSTRAINT test_case_runs_case_id_fkey FOREIGN KEY (case_id) REFERENCES test_cases(case_id);
--;;
ALTER TABLE ONLY test_case_runs
    ADD CONSTRAINT test_case_runs_scenario_id_fkey FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id);
--;;
ALTER TABLE ONLY test_case_versions
    ADD CONSTRAINT test_case_versions_case_id_fkey FOREIGN KEY (case_id) REFERENCES test_cases(case_id);
--;;
ALTER TABLE ONLY test_cases
    ADD CONSTRAINT test_cases_scenario_id_fkey FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id);
--;;
ALTER TABLE ONLY test_run_cases
    ADD CONSTRAINT test_run_cases_run_id_fkey FOREIGN KEY (run_id) REFERENCES test_runs(run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY test_runs
    ADD CONSTRAINT test_runs_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY test_runs
    ADD CONSTRAINT test_runs_tsr_doc_id_fkey FOREIGN KEY (tsr_doc_id) REFERENCES documents(doc_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY test_scenario_approvals
    ADD CONSTRAINT test_scenario_approvals_scenario_id_fkey FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id);
--;;
ALTER TABLE ONLY test_scenario_requests
    ADD CONSTRAINT test_scenario_requests_scenario_id_fkey FOREIGN KEY (scenario_id) REFERENCES test_scenarios(scenario_id);
--;;
ALTER TABLE ONLY token_blacklist
    ADD CONSTRAINT token_blacklist_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY tokens
    ADD CONSTRAINT tokens_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id);
--;;
ALTER TABLE ONLY tokens
    ADD CONSTRAINT tokens_issued_to_fkey FOREIGN KEY (issued_to) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY tokens
    ADD CONSTRAINT tokens_project_fkey FOREIGN KEY (project) REFERENCES projects(project_id);
--;;
ALTER TABLE ONLY tokens
    ADD CONSTRAINT tokens_provider_id_fkey1 FOREIGN KEY (provider_id) REFERENCES ai_providers(provider_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY tr2_approval_attempts
    ADD CONSTRAINT tr2_approval_attempts_ledger_row_id_fkey FOREIGN KEY (ledger_row_id) REFERENCES tr_commit_ledger(id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY tr_commit_ledger
    ADD CONSTRAINT tr_commit_ledger_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY tr_commit_ledger
    ADD CONSTRAINT tr_commit_ledger_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY tr_self_check_run_progress
    ADD CONSTRAINT tr_self_check_run_progress_self_check_run_id_fkey FOREIGN KEY (self_check_run_id) REFERENCES tr_self_check_runs(self_check_run_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY tr_self_check_runs
    ADD CONSTRAINT tr_self_check_runs_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY tr_self_check_runs
    ADD CONSTRAINT tr_self_check_runs_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY tr_self_check_runs
    ADD CONSTRAINT tr_self_check_runs_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY tr_self_check_runs
    ADD CONSTRAINT tr_self_check_runs_tr_doc_id_fkey FOREIGN KEY (tr_doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY tv_scenarios
    ADD CONSTRAINT tv_scenarios_tv_doc_id_fkey FOREIGN KEY (tv_doc_id) REFERENCES documents(doc_id);
--;;
ALTER TABLE ONLY user_ai_defaults
    ADD CONSTRAINT user_ai_defaults_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES ai_providers(provider_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY user_ai_defaults
    ADD CONSTRAINT user_ai_defaults_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_ai_order
    ADD CONSTRAINT user_ai_order_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES ai_providers(provider_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_ai_order
    ADD CONSTRAINT user_ai_order_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_ai_preferences
    ADD CONSTRAINT user_ai_preferences_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_ai_role_defaults
    ADD CONSTRAINT user_ai_role_defaults_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_canvas_width
    ADD CONSTRAINT user_canvas_width_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_card_layout
    ADD CONSTRAINT user_card_layout_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_card_run_defaults
    ADD CONSTRAINT user_card_run_defaults_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_chat_command_policy
    ADD CONSTRAINT user_chat_command_policy_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_chat_execution_limits
    ADD CONSTRAINT user_chat_execution_limits_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_chat_flow_provider
    ADD CONSTRAINT user_chat_flow_provider_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_chat_flow_provider
    ADD CONSTRAINT user_chat_flow_provider_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES ai_providers(provider_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY user_chat_flow_provider
    ADD CONSTRAINT user_chat_flow_provider_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_chat_settings
    ADD CONSTRAINT user_chat_settings_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_chat_source_access_legacy_177
    ADD CONSTRAINT user_chat_source_access_one_shot_token_id_fkey FOREIGN KEY (one_shot_token_id) REFERENCES tokens(token_id) ON DELETE RESTRICT;
--;;
ALTER TABLE ONLY user_chat_source_access_legacy_177
    ADD CONSTRAINT user_chat_source_access_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_conversation_settings
    ADD CONSTRAINT user_conversation_settings_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES ai_providers(provider_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY user_conversation_settings
    ADD CONSTRAINT user_conversation_settings_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_designer_font_scale
    ADD CONSTRAINT user_designer_font_scale_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_designer_layout
    ADD CONSTRAINT user_designer_layout_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_designer_theme
    ADD CONSTRAINT user_designer_theme_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_designer_view
    ADD CONSTRAINT user_designer_view_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_policy_sections
    ADD CONSTRAINT user_policy_sections_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_project_roles
    ADD CONSTRAINT user_project_roles_granted_by_fkey FOREIGN KEY (granted_by) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY user_project_roles
    ADD CONSTRAINT user_project_roles_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_project_roles
    ADD CONSTRAINT user_project_roles_role_id_fkey FOREIGN KEY (role_id) REFERENCES roles(role_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_project_roles
    ADD CONSTRAINT user_project_roles_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_question_policies
    ADD CONSTRAINT user_question_policies_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_quick_messages
    ADD CONSTRAINT user_quick_messages_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_ui_settings
    ADD CONSTRAINT user_ui_settings_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY user_voice_settings
    ADD CONSTRAINT user_voice_settings_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workflow_events
    ADD CONSTRAINT workflow_events_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES users(user_id);
--;;
ALTER TABLE ONLY workflow_events
    ADD CONSTRAINT workflow_events_document_id_fkey FOREIGN KEY (document_id) REFERENCES documents(id);
--;;
ALTER TABLE ONLY workflow_events
    ADD CONSTRAINT workflow_events_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id);
--;;
ALTER TABLE ONLY workflow_events
    ADD CONSTRAINT workflow_events_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id);
--;;
ALTER TABLE ONLY workflow_item_results
    ADD CONSTRAINT workflow_item_results_item_id_fkey FOREIGN KEY (item_id) REFERENCES workflow_sequence_items(id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workflow_return_point_docs
    ADD CONSTRAINT workflow_return_point_docs_doc_id_fkey FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workflow_return_point_docs
    ADD CONSTRAINT workflow_return_point_docs_return_point_id_fkey FOREIGN KEY (return_point_id) REFERENCES workflow_return_points(id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workflow_return_points
    ADD CONSTRAINT workflow_return_points_group_id_fkey FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workflow_sequence_items
    ADD CONSTRAINT workflow_sequence_items_new_result_doc_id_fkey FOREIGN KEY (result_doc_id) REFERENCES documents(doc_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY workflow_sequence_items
    ADD CONSTRAINT workflow_sequence_items_new_sequence_id_fkey1 FOREIGN KEY (sequence_id) REFERENCES workflow_sequences(id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workflow_sequence_items
    ADD CONSTRAINT workflow_sequence_items_source_doc_id_fkey FOREIGN KEY (source_doc_id) REFERENCES documents(doc_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY workspace_ai_allowlist
    ADD CONSTRAINT workspace_ai_allowlist_decided_by_fkey FOREIGN KEY (decided_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY workspace_ai_allowlist
    ADD CONSTRAINT workspace_ai_allowlist_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY workspace_ai_allowlist
    ADD CONSTRAINT workspace_ai_allowlist_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspace_members
    ADD CONSTRAINT workspace_members_added_by_fkey FOREIGN KEY (added_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY workspace_members
    ADD CONSTRAINT workspace_members_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspace_members
    ADD CONSTRAINT workspace_members_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspace_project_access
    ADD CONSTRAINT workspace_project_access_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspace_project_access
    ADD CONSTRAINT workspace_project_access_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY workspace_project_access
    ADD CONSTRAINT workspace_project_access_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspace_project_access
    ADD CONSTRAINT workspace_project_access_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspace_role_permissions
    ADD CONSTRAINT workspace_role_permissions_permission_id_fkey FOREIGN KEY (permission_id) REFERENCES permissions(permission_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspace_teams
    ADD CONSTRAINT workspace_teams_added_by_fkey FOREIGN KEY (added_by) REFERENCES users(user_id) ON DELETE SET NULL;
--;;
ALTER TABLE ONLY workspace_teams
    ADD CONSTRAINT workspace_teams_team_id_fkey FOREIGN KEY (team_id) REFERENCES teams(team_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspace_teams
    ADD CONSTRAINT workspace_teams_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE;
--;;
ALTER TABLE ONLY workspaces
    ADD CONSTRAINT workspaces_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(user_id) ON DELETE SET NULL;
