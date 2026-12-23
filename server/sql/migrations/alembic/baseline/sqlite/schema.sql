CREATE TABLE agent_credentials(credential_id TEXT PRIMARY KEY,agent_id TEXT NOT NULL REFERENCES agents(agent_id) ON DELETE RESTRICT,credential_digest TEXT NOT NULL UNIQUE CHECK(length(credential_digest)=64 AND credential_digest NOT GLOB '*[^0-9a-f]*'),pepper_id TEXT NOT NULL,issued_at TEXT NOT NULL,revoked_at TEXT CHECK(revoked_at IS NULL OR revoked_at>=issued_at),last_heartbeat_at TEXT);
--;;
CREATE TABLE agent_enrollments(enrollment_id TEXT PRIMARY KEY,agent_id TEXT NOT NULL REFERENCES agents(agent_id) ON DELETE CASCADE,token_digest TEXT NOT NULL UNIQUE CHECK(length(token_digest)=64 AND token_digest NOT GLOB '*[^0-9a-f]*'),pepper_id TEXT NOT NULL,created_at TEXT NOT NULL,expires_at TEXT NOT NULL CHECK(expires_at>created_at),consumed_at TEXT,revoked_at TEXT,CHECK(consumed_at IS NULL OR revoked_at IS NULL));
--;;
CREATE TABLE agent_jobs (
 job_id TEXT NOT NULL,
 attempt_id TEXT NOT NULL,
 execution_type TEXT NOT NULL CHECK(execution_type='remote_cli'),
 command_line TEXT NOT NULL,
 stdin_text TEXT NOT NULL,
 cwd TEXT NOT NULL,
 timeout_seconds INTEGER NOT NULL CHECK(timeout_seconds>0),
 status TEXT NOT NULL CHECK(status IN('NEW','CLAIMED','STARTED','DONE','FAILED','CANCELLED','TIMED_OUT','REJECTED')),
 target_agent_id TEXT,
 payload_digest TEXT NOT NULL,
 lease_owner_agent_id TEXT,
 lease_token TEXT,
 lease_expires_at TEXT,
 cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN(0,1)),
 child_exit_code INTEGER,
 stdout TEXT,
 stderr TEXT,
 stdout_truncated INTEGER NOT NULL DEFAULT 0 CHECK(stdout_truncated IN(0,1)),
 stderr_truncated INTEGER NOT NULL DEFAULT 0 CHECK(stderr_truncated IN(0,1)),
 diagnostics TEXT,
 end_reason TEXT,
 duration_seconds REAL,
 reported_at TEXT,
 result_digest TEXT,
 created_at TEXT NOT NULL,
 claimed_at TEXT,
 started_at TEXT,
 finished_at TEXT,
 updated_at TEXT NOT NULL, requested_by_user_id TEXT, project_id TEXT, ai_run_id TEXT, graph_exec_id TEXT, ai_group_id TEXT, ai_token_id TEXT, cancel_requested_at TEXT, terminal_cause TEXT, retrieval_state TEXT CHECK(retrieval_state IS NULL OR retrieval_state IN('pending','collected','handed_over')), retrieval_owner TEXT, retrieval_deadline_at TEXT, fenced_at TEXT, scrubbed_at TEXT, claim_wait_cause TEXT, capacity_wait_at TEXT, timeout_unlimited INTEGER NOT NULL DEFAULT FALSE CHECK(timeout_unlimited IN(FALSE,TRUE)), auth_header TEXT,
 PRIMARY KEY(job_id,attempt_id),
 CHECK((lease_owner_agent_id IS NULL AND lease_token IS NULL AND lease_expires_at IS NULL)
       OR(lease_owner_agent_id IS NOT NULL AND lease_token IS NOT NULL))
);
--;;
CREATE TABLE agents(agent_id TEXT PRIMARY KEY,name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 100),enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN(0,1)),location TEXT NOT NULL CHECK(location IN('local','remote')),connection_mode TEXT,local_executable_path TEXT,configured_ai_cli INTEGER NOT NULL DEFAULT 0 CHECK(configured_ai_cli IN(0,1)),configured_ai_api INTEGER NOT NULL DEFAULT 0 CHECK(configured_ai_api IN(0,1)),configured_storage INTEGER NOT NULL DEFAULT 0 CHECK(configured_storage IN(0,1)),reported_ai_cli INTEGER CHECK(reported_ai_cli IN(0,1)),reported_ai_api INTEGER CHECK(reported_ai_api IN(0,1)),reported_storage INTEGER CHECK(reported_storage IN(0,1)),last_seen_at TEXT,agent_version TEXT,protocol_version INTEGER,os TEXT,architecture TEXT,protocol_compatibility TEXT NOT NULL DEFAULT 'unknown' CHECK(protocol_compatibility IN('unknown','compatible','incompatible')),last_rejected_protocol_version INTEGER,last_protocol_rejection_at TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL, owner_user_id TEXT REFERENCES users(user_id) ON DELETE RESTRICT, remote_workdir TEXT, last_claim_poll_at TEXT, last_claim_refusal_code TEXT, last_claim_refusal_at TEXT, workspace_cleanup_enabled INTEGER NOT NULL DEFAULT 1 CHECK(workspace_cleanup_enabled IN(0,1)), workspace_cleanup_retention_hours INTEGER NOT NULL DEFAULT 24 CHECK(workspace_cleanup_retention_hours BETWEEN 1 AND 720), deleted_at TEXT, max_concurrent_jobs INTEGER NOT NULL DEFAULT 4 CHECK (max_concurrent_jobs BETWEEN 1 AND 32), seen_api_base TEXT,CHECK((reported_ai_cli IS NULL AND reported_ai_api IS NULL AND reported_storage IS NULL)OR(reported_ai_cli IS NOT NULL AND reported_ai_api IS NOT NULL AND reported_storage IS NOT NULL)),CHECK((protocol_compatibility='incompatible' AND last_rejected_protocol_version IS NOT NULL AND last_protocol_rejection_at IS NOT NULL)OR(protocol_compatibility<>'incompatible' AND last_rejected_protocol_version IS NULL AND last_protocol_rejection_at IS NULL)),CHECK((location='local' AND connection_mode IS NULL AND reported_ai_cli IS NULL AND reported_ai_api IS NULL AND reported_storage IS NULL AND last_seen_at IS NULL AND agent_version IS NULL AND protocol_version IS NULL AND os IS NULL AND architecture IS NULL AND protocol_compatibility='unknown')OR(location='remote' AND connection_mode='agent_pull' AND local_executable_path IS NULL)));
--;;
CREATE TABLE ai_evaluation_runs (
    evaluation_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    project_run_seq INTEGER NOT NULL CHECK (project_run_seq > 0),
    provider_id TEXT NOT NULL,
    provider_name_snapshot TEXT,
    subject_fingerprint TEXT NOT NULL CHECK (length(subject_fingerprint) = 64),
    subject_fingerprint_version INTEGER NOT NULL DEFAULT 1 CHECK (subject_fingerprint_version > 0),
    active_dedupe_key TEXT UNIQUE CHECK (active_dedupe_key IS NULL OR length(active_dedupe_key) = 64),
    lifecycle TEXT NOT NULL CHECK (lifecycle IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
    verdict TEXT CHECK (verdict IS NULL OR verdict IN ('suitable', 'unsuitable')),
    reason_code TEXT,
    diagnostic_summary TEXT,
    created_by TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (project_id, project_run_seq)
);
--;;
CREATE TABLE ai_evaluation_scores (
    evaluation_id TEXT NOT NULL REFERENCES ai_evaluations(evaluation_id) ON DELETE CASCADE,
    criterion_key TEXT NOT NULL,
    position INTEGER NOT NULL,
    criterion_description TEXT,
    score INTEGER CHECK (score IS NULL OR (score >= 0 AND score <= 100)),
    rationale TEXT,
    PRIMARY KEY (evaluation_id, criterion_key)
);
--;;
CREATE TABLE "ai_evaluation_sets" (
    set_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    name_key_hash TEXT NOT NULL UNIQUE CHECK (length(name_key_hash) = 64),
    instruction TEXT NOT NULL,
    constraints TEXT,
    created_by TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
, sample_files TEXT NULL, criteria TEXT NULL, revision INTEGER NOT NULL DEFAULT 1, checks TEXT NULL);
--;;
CREATE TABLE "ai_evaluations" (
    evaluation_id TEXT PRIMARY KEY,
    target_provider_id TEXT NOT NULL,
    target_provider_name TEXT,
    judge_provider_id TEXT NOT NULL,
    judge_provider_name TEXT,
    lifecycle TEXT NOT NULL CHECK (lifecycle IN
        ('pending', 'preparing', 'running', 'reviewing', 'completed', 'failed', 'cancelled')),
    active_dedupe_key TEXT UNIQUE CHECK (active_dedupe_key IS NULL OR length(active_dedupe_key) = 64),
    task_title TEXT,
    task_summary TEXT,
    task_instruction TEXT,
    target_report TEXT,
    artifacts TEXT,
    scratch_ref TEXT,
    total_score INTEGER CHECK (total_score IS NULL OR (total_score >= 0 AND total_score <= 100)),
    review_summary TEXT,
    failure_stage TEXT,
    reason_code TEXT,
    diagnostic_summary TEXT,
    created_by TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL,
    evaluation_set_id TEXT,
    evaluation_set_name TEXT,
    human_score INTEGER CHECK (human_score IS NULL OR (human_score >= 0 AND human_score <= 100)),
    human_comment TEXT,
    human_reviewer_id TEXT,
    human_reviewed_at TEXT, evaluation_set_revision INTEGER NULL, task_package TEXT NULL, check_run TEXT NULL, target_limit_sec INTEGER NULL, target_timing TEXT NULL, target_rounds TEXT NULL,
    CHECK (target_provider_id <> judge_provider_id)
);
--;;
CREATE TABLE ai_group_member_roles (
    member_id TEXT NOT NULL REFERENCES ai_group_members(member_id) ON DELETE CASCADE,
    role_id TEXT NOT NULL REFERENCES ai_group_roles(role_id) ON DELETE CASCADE,
    ai_group_id TEXT NOT NULL REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (member_id, role_id)
);
--;;
CREATE TABLE ai_group_members (
    member_id TEXT PRIMARY KEY,
    ai_group_id TEXT NOT NULL REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE,
    provider_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (ai_group_id, provider_id)
);
--;;
CREATE TABLE ai_group_role_profiles (
    ai_group_id TEXT NOT NULL,
    type_key VARCHAR(64) NOT NULL,
    position INTEGER NOT NULL CHECK (position >= 0),
    instruction_kind VARCHAR(16) NOT NULL,
    instruction_provider_id TEXT,
    instruction_provider_name TEXT,
    execution_kind VARCHAR(16) NOT NULL,
    execution_provider_id TEXT,
    execution_provider_name TEXT,
    review_kind VARCHAR(16) NOT NULL,
    review_provider_id TEXT,
    review_provider_name TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, review_count INTEGER,
    PRIMARY KEY (ai_group_id, type_key),
    FOREIGN KEY (ai_group_id) REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE,
    CHECK (type_key <> ''),
    CHECK ((type_key = 'common' AND position = 0) OR (type_key <> 'common' AND position > 0)),
    CHECK (((type_key = 'common' AND instruction_kind IN ('unset', 'not_used', 'assigned')) OR
            (type_key <> 'common' AND instruction_kind IN ('inherit', 'not_used', 'assigned'))) AND
           ((instruction_kind = 'assigned' AND instruction_provider_id IS NOT NULL AND instruction_provider_id <> '') OR
            (instruction_kind <> 'assigned' AND instruction_provider_id IS NULL AND instruction_provider_name IS NULL))),
    CHECK (((type_key = 'common' AND execution_kind IN ('unset', 'not_used', 'assigned')) OR
            (type_key <> 'common' AND execution_kind IN ('inherit', 'not_used', 'assigned'))) AND
           ((execution_kind = 'assigned' AND execution_provider_id IS NOT NULL AND execution_provider_id <> '') OR
            (execution_kind <> 'assigned' AND execution_provider_id IS NULL AND execution_provider_name IS NULL))),
    CHECK (((type_key = 'common' AND review_kind IN ('unset', 'not_used', 'assigned')) OR
            (type_key <> 'common' AND review_kind IN ('inherit', 'not_used', 'assigned'))) AND
           ((review_kind = 'assigned' AND review_provider_id IS NOT NULL AND review_provider_id <> '') OR
            (review_kind <> 'assigned' AND review_provider_id IS NULL AND review_provider_name IS NULL)))
);
--;;
CREATE TABLE ai_group_roles (
    role_id TEXT PRIMARY KEY,
    ai_group_id TEXT NOT NULL REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    name_key_hash TEXT NOT NULL CHECK (length(name_key_hash) = 64),
    description TEXT,
    position INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, criteria TEXT,
    UNIQUE (ai_group_id, name_key_hash)
);
--;;
CREATE TABLE ai_group_runtime_bindings (
    ai_group_id TEXT NOT NULL REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE,
    slot TEXT NOT NULL CHECK (slot IN ('work_executor', 'reviewer', 'reworker')),
    provider_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (ai_group_id, slot)
);
--;;
CREATE TABLE "ai_groups" (
    ai_group_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    name_key_hash TEXT NOT NULL CHECK (length(name_key_hash) = 64),
    description TEXT,
    work_executor_provider_id TEXT,
    reviewer_provider_id TEXT,
    reworker_provider_id TEXT,
    supervisor_member_id TEXT,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    default_key TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    group_type VARCHAR(16) NOT NULL DEFAULT 'general'
        CHECK (group_type IN ('general', 'role')),
    role_group_key VARCHAR(16)
        CHECK ((group_type = 'general' AND role_group_key IS NULL) OR
               (group_type = 'role' AND role_group_key IS NOT NULL AND role_group_key = 'role')),
    owner_user_id TEXT,
    owner_key TEXT NOT NULL DEFAULT 'system'
        CHECK ((owner_user_id IS NULL AND owner_key = 'system') OR
               (owner_user_id IS NOT NULL AND owner_key = 'user:' || owner_user_id))
);
--;;
CREATE TABLE "ai_invoke_document_review_loops" (
 run_id TEXT PRIMARY KEY,
 group_id TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
 doc_ref TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
 review_count INTEGER NOT NULL CHECK (review_count = -1 OR review_count >= 1),
 reviewer_provider_id TEXT NOT NULL REFERENCES ai_providers(provider_id) ON DELETE RESTRICT,
 review_criteria TEXT NOT NULL CHECK (review_criteria IN ('document_type_default','last_rejection_only')),
 rework_provider_id TEXT NOT NULL REFERENCES ai_providers(provider_id) ON DELETE RESTRICT,
 rework_timeout_sec INTEGER NOT NULL CHECK (rework_timeout_sec IN (1800,3600,7200)),
 rework_message TEXT NOT NULL DEFAULT '',
 failure_restart_max_attempts INTEGER NOT NULL CHECK (failure_restart_max_attempts IN (-1,0,1,2)),
 total_timeout_sec INTEGER NOT NULL CHECK (total_timeout_sec IN (3600,7200,14400)),
 review_baseline_id INTEGER NOT NULL DEFAULT 0 CHECK (review_baseline_id >= 0),
 baseline_revision_no INTEGER NOT NULL CHECK (baseline_revision_no >= 0),
 starts_with_rework INTEGER NOT NULL DEFAULT 0 CHECK (starts_with_rework IN (0,1)),
 started_at TEXT NOT NULL, deadline_at TEXT NOT NULL,
 round_no INTEGER NOT NULL DEFAULT 1 CHECK (round_no >= 1),
 current_stage TEXT NOT NULL CHECK (current_stage IN ('rework','review','stopped')),
 stop_reason TEXT CHECK (stop_reason IS NULL OR stop_reason IN ('review_passed','review_count_exhausted','retry_exhausted','total_timeout','review_verdict_hold','restart_orphaned','review_stalled')),
 stop_detail TEXT,
 last_hop_kind TEXT CHECK (last_hop_kind IS NULL OR last_hop_kind IN ('rework','review')),
 last_hop_outcome TEXT CHECK (last_hop_outcome IS NULL OR last_hop_outcome IN ('succeeded','failed')),
 attempts_used INTEGER NOT NULL DEFAULT 0 CHECK (attempts_used >= 0),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, card_dismissed_at TEXT,
 CHECK ((current_stage <> 'stopped' AND stop_reason IS NULL AND stop_detail IS NULL) OR (current_stage = 'stopped' AND stop_reason IS NOT NULL)),
 CHECK ((stop_reason IS NULL) OR (stop_reason='review_passed' AND stop_detail IS NULL) OR (stop_reason<>'review_passed' AND stop_detail IS NOT NULL)),
 CHECK ((last_hop_kind IS NULL) = (last_hop_outcome IS NULL))
);
--;;
CREATE TABLE ai_invoke_paused_chains (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id                TEXT    NOT NULL UNIQUE REFERENCES groups(group_id) ON DELETE CASCADE,
    doc_ref                 TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    mode                    TEXT    NOT NULL DEFAULT ('continuous') CHECK (mode = 'continuous'),
    paused_by               TEXT    NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    paused_at               TEXT    NOT NULL,
    continuation_target_seq INTEGER,
    docs_target             INTEGER,
    docs_reached            INTEGER NOT NULL DEFAULT 0,
    created_at              TEXT    NOT NULL,
    updated_at              TEXT    NOT NULL
, chain_id TEXT, chain_docs_target INTEGER, chain_docs_reached INTEGER NOT NULL DEFAULT 0, continuation_base_provider_id TEXT REFERENCES ai_providers(provider_id) ON DELETE SET NULL, continuation_provider_overrides TEXT, continuation_default_note TEXT, continuation_note_overrides TEXT, stop_kind TEXT, stop_code TEXT, stop_run_id TEXT, stop_last_message_excerpt TEXT, continuation_instruction_mode TEXT, continuation_auto_approve_item_seqs TEXT, continuation_step_timeout_sec INTEGER, continuation_provider_pinned INTEGER, continuation_review_count_overrides TEXT, continuation_reviewer_overrides TEXT, continuation_restart_max_attempts INTEGER, continuation_work_executor_provider_id TEXT REFERENCES ai_providers(provider_id) ON DELETE SET NULL, requested_ai_group_id TEXT, continuation_reworker_provider_id TEXT);
--;;
CREATE TABLE ai_invoke_runs (
    run_id               TEXT    PRIMARY KEY,
    group_id             TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    project_id           TEXT    NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    doc_ref              TEXT    NOT NULL,
    mode                 TEXT    NOT NULL CHECK (mode IN ('single', 'continuous')),
    status               TEXT    NOT NULL DEFAULT 'finished' CHECK (status = 'finished'),
    outcome              TEXT    CHECK (outcome IS NULL OR outcome IN ('complete', 'partial', 'none')),
    docs_reached         INTEGER NOT NULL DEFAULT 0 CHECK (docs_reached >= 0),
    docs_target          INTEGER CHECK (docs_target IS NULL OR docs_target >= 0),
    reached_doc_ids      TEXT,
    end_reason           TEXT,
    stop_code            TEXT,
    stop_reason          TEXT,
    resumable            INTEGER NOT NULL DEFAULT 0 CHECK (resumable IN (0, 1)),
    exit_code            INTEGER,
    last_message         TEXT,
    last_message_excerpt TEXT,
    provider_id          TEXT    REFERENCES ai_providers(provider_id) ON DELETE SET NULL,
    provider_name        TEXT,
    attempt_no           INTEGER NOT NULL DEFAULT 0 CHECK (attempt_no >= 0),
    attempts_used        INTEGER NOT NULL DEFAULT 0 CHECK (attempts_used >= 0),
    attempts_max         INTEGER CHECK (attempts_max IS NULL OR attempts_max >= 1 OR attempts_max = -1),
    fallback_history     TEXT,
    register_errors      TEXT,
    tool_call_misses     INTEGER NOT NULL DEFAULT 0 CHECK (tool_call_misses >= 0),
    turn_limit_exhausted INTEGER NOT NULL DEFAULT 0 CHECK (turn_limit_exhausted IN (0, 1)),
    oracle_mismatch      INTEGER NOT NULL DEFAULT 0 CHECK (oracle_mismatch IN (0, 1)),
    source_dirty         INTEGER CHECK (source_dirty IS NULL OR source_dirty IN (0, 1)),
    scratch_retained     TEXT,
    hop_item_seq         INTEGER CHECK (hop_item_seq IS NULL OR hop_item_seq >= 1),
    token_id             TEXT,
    issued_to            TEXT    REFERENCES users(user_id) ON DELETE SET NULL,
    started_at           TEXT    NOT NULL,
    finished_at          TEXT    NOT NULL,
    duration_ms          INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
    timeout_sec          INTEGER CHECK (timeout_sec IS NULL OR timeout_sec > 0),
    deadline_at          TEXT,
    worker_document_type TEXT,
    continuation_instruction_mode_requested TEXT,
    continuation_instruction_mode_normalized TEXT,
    continuation_instruction_mode_fallback_applied INTEGER NOT NULL DEFAULT 0,
    auto_handled_item_seqs TEXT,
    prompt_message_source TEXT,
    prompt_common_default_applied INTEGER NOT NULL DEFAULT 0,
    prompt_user_message_length INTEGER NOT NULL DEFAULT 0,
    prompt_user_message_sha256 TEXT,
    prompt_final_length  INTEGER NOT NULL DEFAULT 0,
    prompt_final_sha256  TEXT,
    created_at           TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL
, timeout_kind TEXT, timeout_diagnosis TEXT, stdout_tail TEXT, stderr_tail TEXT, source_dirty_files TEXT, selected_provider_source TEXT NULL, fallback_allowed INTEGER NULL DEFAULT 0, operator_api_base TEXT, transport_api_base TEXT, last_tool_name TEXT, last_tool_status INTEGER, last_tool_error TEXT, api_turns_used INTEGER, model_http_calls INTEGER, model_last_http_status INTEGER, tool_calls_received INTEGER, tool_calls_executed INTEGER, api_turn_trace TEXT, transport_fallback_kind TEXT, write_requested_by_human INTEGER, allow_test_edits INTEGER, write_plan_json TEXT, requested_ai_group_id TEXT, invocation_origin_kind TEXT, graph_exec_id TEXT, remote_job_json TEXT, execution_nonce VARCHAR(36), client_provider_origin TEXT NULL);
--;;
CREATE TABLE ai_provider_doctype_map (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    doc_type    TEXT NOT NULL,
    provider_id TEXT NOT NULL REFERENCES ai_providers(provider_id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (project_id, doc_type)
);
--;;
CREATE TABLE ai_providers (
    provider_id  TEXT PRIMARY KEY,
    project_id   TEXT REFERENCES projects(project_id) ON DELETE CASCADE,
    name         TEXT    NOT NULL,
    exec_type    TEXT    NOT NULL CHECK (exec_type IN ('cli', 'api')),
    kind         TEXT    NOT NULL,
    enabled      INTEGER NOT NULL DEFAULT 1,
    cli_command  TEXT,
    api_base_url TEXT,
    api_model    TEXT,
    api_key      TEXT,
    sort_order   INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL
, owner_scope TEXT NOT NULL DEFAULT 'system' CHECK (owner_scope IN ('system', 'user')), owner_user_id TEXT REFERENCES users(user_id) ON DELETE CASCADE, project_access TEXT NOT NULL DEFAULT 'all' CHECK (project_access IN ('all', 'listed')), exec_location TEXT NOT NULL DEFAULT 'local' CHECK (exec_location IN ('local', 'remote')), deleted_at TEXT, target_agent_id TEXT REFERENCES agents(agent_id) ON DELETE RESTRICT);
--;;
CREATE TABLE ai_remote_recovery_holds (
 run_id TEXT PRIMARY KEY,
 group_id TEXT,
 project_id TEXT,
 graph_exec_id TEXT,
 token_id TEXT,
 held_at TEXT NOT NULL,
 token_revoked_at TEXT,
 resumed_at TEXT,
 last_error TEXT,
 updated_at TEXT NOT NULL
);
--;;
CREATE TABLE ai_role_invocation_outputs (
    inv_id                TEXT NOT NULL PRIMARY KEY,
    ai_run_id             TEXT,
    launch_no             INTEGER,
    body                  TEXT,
    stderr_tail           TEXT,
    stdout_tail           TEXT,
    register_errors_json  TEXT,
    detail                TEXT,
    created_at            TEXT NOT NULL
);
--;;
CREATE TABLE ai_role_invocations (
    record_seq                      INTEGER PRIMARY KEY AUTOINCREMENT,
    inv_id                          TEXT NOT NULL,
    create_seq                      INTEGER NOT NULL CHECK (create_seq >= 1),
    ai_run_id                       TEXT,
    launch_no                       INTEGER CHECK (launch_no IS NULL OR launch_no >= 1),
    hop_no                          INTEGER CHECK (hop_no IS NULL OR hop_no >= 1),
    graph_exec_id                   TEXT,
    origin_kind                     TEXT NOT NULL CHECK (origin_kind IN ('card_assigned', 'card_legacy_attempt', 'card_qa', 'non_card')),
    inv_role                        TEXT CHECK (inv_role IS NULL OR inv_role IN ('instruction', 'execution', 'review', 'instruction_review', 'rework', 'qa_response')),
    purpose                         TEXT,
    target_group_id                 TEXT,
    target_graph_run_id             TEXT,
    target_node_key                 TEXT,
    target_attempt_id               TEXT,
    target_stage                    TEXT,
    target_seq                      INTEGER,
    target_doc_id                   TEXT,
    target_doc_revision_no          INTEGER,
    target_unresolved_reason        TEXT,
    qa_item_id                      TEXT,
    qa_question_id                  TEXT,
    qa_asker_ai_run_id              TEXT,
    qa_asker_inv_id                 TEXT,
    qa_card_class                   TEXT CHECK (qa_card_class IS NULL OR qa_card_class IN ('qa_legacy', 'qa_new')),
    round_no                        INTEGER CHECK (round_no IS NULL OR round_no >= 1),
    requested_ai_id                 TEXT,
    role_source                     TEXT,
    legacy_selected_provider_source TEXT,
    actual_ai_id                    TEXT,
    actual_ai_name                  TEXT,
    provider_exec_type              TEXT CHECK (provider_exec_type IS NULL OR provider_exec_type IN ('cli', 'api')),
    provider_kind                   TEXT,
    provider_shell_kind             TEXT,
    provider_fingerprint            TEXT CHECK (provider_fingerprint IS NULL
                                        OR (length(provider_fingerprint) = 64 AND provider_fingerprint NOT GLOB '*[^0-9a-f]*')),
    requested_model_state           TEXT NOT NULL CHECK (requested_model_state IN ('value', 'none', 'unreadable', 'not_parsed')),
    requested_model_value           TEXT,
    requested_model_reason          TEXT,
    confirmed_model_state           TEXT CHECK (confirmed_model_state IS NULL OR confirmed_model_state IN ('confirmed', 'unverifiable')),
    confirmed_model_values_json     TEXT,
    confirmed_model_truncated       INTEGER NOT NULL DEFAULT 0 CHECK (confirmed_model_truncated IN (0, 1)),
    confirmed_coverage              TEXT CHECK (confirmed_coverage IS NULL OR confirmed_coverage IN ('full', 'partial')),
    calls_total                     INTEGER CHECK (calls_total IS NULL OR calls_total >= 0),
    calls_reported                  INTEGER CHECK (calls_reported IS NULL OR calls_reported >= 0),
    calls_absent                    INTEGER CHECK (calls_absent IS NULL OR calls_absent >= 0),
    calls_unreadable                INTEGER CHECK (calls_unreadable IS NULL OR calls_unreadable >= 0),
    calls_failed                    INTEGER CHECK (calls_failed IS NULL OR calls_failed >= 0),
    bad_lines                       INTEGER CHECK (bad_lines IS NULL OR bad_lines >= 0),
    unverifiable_reason             TEXT,
    model_capability                TEXT,
    result                          TEXT NOT NULL CHECK (result IN ('running', 'succeeded', 'admission_refused', 'start_failed', 'call_failed', 'user_stopped')),
    result_detail                   TEXT,
    exit_code                       INTEGER,
    timeout_kind                    TEXT,
    model_call_failure_kind         TEXT,
    model_call_no                   INTEGER,
    model_turn_no                   INTEGER,
    model_http_status               INTEGER,
    run_end_reason                  TEXT,
    run_stop_code                   TEXT,
    link_kind                       TEXT NOT NULL,
    prev_inv_id                     TEXT,
    unit_kind                       TEXT NOT NULL CHECK (unit_kind IN ('assignment', 'legacy', 'qa', 'run')),
    unit_key_hash                   TEXT NOT NULL CHECK (length(unit_key_hash) = 64 AND unit_key_hash NOT GLOB '*[^0-9a-f]*'),
    chain_root_id                   TEXT,
    started_at                      TEXT,
    ended_at                        TEXT,
    created_at                      TEXT NOT NULL,
    updated_at                      TEXT NOT NULL,
    -- CK-V1 … CK-V9 (DB-1 §2.6), written out in full
    CHECK ((ai_run_id IS NULL AND launch_no IS NULL AND result = 'admission_refused')
        OR (ai_run_id IS NOT NULL AND launch_no IS NOT NULL AND result <> 'admission_refused')),
    CHECK ((origin_kind = 'non_card' AND inv_role IS NULL AND purpose IS NULL AND target_group_id IS NULL)
        OR (origin_kind <> 'non_card' AND inv_role IS NOT NULL AND purpose IS NOT NULL AND target_group_id IS NOT NULL)),
    CHECK (origin_kind <> 'card_assigned' OR (target_attempt_id IS NOT NULL AND target_stage IS NOT NULL AND target_seq IS NOT NULL)),
    CHECK ((origin_kind = 'card_qa' AND inv_role IS NOT NULL AND inv_role = 'qa_response'
            AND qa_item_id IS NOT NULL AND qa_card_class IS NOT NULL)
        OR (origin_kind <> 'card_qa' AND (inv_role IS NULL OR inv_role <> 'qa_response')
            AND qa_item_id IS NULL AND qa_question_id IS NULL AND qa_asker_ai_run_id IS NULL
            AND qa_asker_inv_id IS NULL AND qa_card_class IS NULL)),
    CHECK (result <> 'admission_refused'
        OR (actual_ai_id IS NULL AND requested_model_state = 'not_parsed'
            AND confirmed_model_state IS NOT NULL AND confirmed_model_state = 'unverifiable')),
    CHECK ((requested_model_state = 'value' AND requested_model_value IS NOT NULL AND requested_model_reason IS NULL)
        OR (requested_model_state <> 'value' AND requested_model_value IS NULL AND requested_model_reason IS NOT NULL)),
    CHECK ((result = 'running' AND confirmed_model_state IS NULL AND confirmed_model_values_json IS NULL
            AND confirmed_model_truncated = 0 AND confirmed_coverage IS NULL AND unverifiable_reason IS NULL
            AND calls_total IS NULL AND calls_reported IS NULL AND calls_absent IS NULL
            AND calls_unreadable IS NULL AND calls_failed IS NULL AND bad_lines IS NULL)
        OR (result <> 'running' AND confirmed_model_state IS NOT NULL AND confirmed_model_state = 'confirmed'
            AND confirmed_model_values_json IS NOT NULL AND confirmed_coverage IS NOT NULL AND unverifiable_reason IS NULL
            AND (confirmed_model_truncated = 0 OR confirmed_coverage = 'partial'))
        OR (result <> 'running' AND confirmed_model_state IS NOT NULL AND confirmed_model_state = 'unverifiable'
            AND confirmed_model_values_json IS NULL AND confirmed_model_truncated = 0 AND confirmed_coverage IS NULL
            AND unverifiable_reason IS NOT NULL AND TRIM(unverifiable_reason) <> '')),
    CHECK ((result = 'running' AND ended_at IS NULL) OR (result <> 'running' AND ended_at IS NOT NULL)),
    CHECK ((model_call_failure_kind IS NULL AND model_call_no IS NULL AND model_turn_no IS NULL AND model_http_status IS NULL)
        OR (model_call_failure_kind IS NOT NULL AND model_call_no IS NOT NULL AND model_turn_no IS NOT NULL))
);
--;;
CREATE TABLE ai_role_setup_requests (
    user_id      TEXT NOT NULL,
    request_id   TEXT NOT NULL,
    flow_id      TEXT NOT NULL,
    result_json  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (user_id, request_id)
);
--;;
CREATE TABLE ai_run_id_contract (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    version INTEGER NOT NULL
);
--;;
CREATE TABLE ai_run_id_counters (
    utc_date VARCHAR(8) PRIMARY KEY,
    serial INTEGER NOT NULL CHECK (serial >= 0 AND serial <= 999999)
);
--;;
CREATE TABLE ai_run_owners (
    run_id VARCHAR(32) PRIMARY KEY,
    execution_nonce VARCHAR(36) NOT NULL UNIQUE,
    project_id VARCHAR(255) NOT NULL,
    group_id VARCHAR(255) NOT NULL,
    started_at VARCHAR(64) NOT NULL
);
--;;
CREATE TABLE ai_run_source_changes (
    run_id         TEXT PRIMARY KEY,
    doc_id         TEXT NOT NULL,
    project_id     TEXT NOT NULL,
    group_id       TEXT NOT NULL,
    start_tree     TEXT NOT NULL,
    end_tree       TEXT NOT NULL,
    run_started_at TEXT NULL,
    run_finished_at TEXT NULL,
    files_changed  INTEGER NOT NULL CHECK (files_changed > 0),
    insertions     INTEGER NULL,
    deletions      INTEGER NULL,
    files_json     TEXT NOT NULL,
    created_at     TEXT NOT NULL
, run_start_seq INTEGER NULL, anchor_seq INTEGER NULL, anchor_position VARCHAR(8) NULL
    CHECK (anchor_position IS NULL OR anchor_position IN ('before', 'after')), anchor_state VARCHAR(16) NULL
    CHECK (anchor_state IS NULL OR anchor_state IN ('reply', 'run_start', 'ambiguous', 'unresolved')));
--;;
CREATE TABLE "answers" (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    question_item_id INTEGER NOT NULL REFERENCES question_items(id) ON DELETE CASCADE,
    body        TEXT    NOT NULL,
    author_kind TEXT    NOT NULL DEFAULT 'human'
                    CHECK (author_kind IN ('human','ai')),
    author_id   TEXT    REFERENCES users(user_id),      -- NULL allowed (author_kind='ai')
    is_accepted INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
, selected_options TEXT NOT NULL DEFAULT '[]', author_ai_run_id TEXT NULL, author_actual_provider_id TEXT NULL, author_actual_provider_name TEXT NULL, author_requested_provider_id TEXT NULL, author_provider_source TEXT NULL, author_fallback_used INTEGER NULL);
--;;
CREATE TABLE attachment_upload_requests (
    request_id          TEXT    PRIMARY KEY,
    project_id          TEXT    NOT NULL,
    group_id            TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    origin              TEXT    NOT NULL CHECK (origin IN ('chat', 'card')),
    source_doc_id       TEXT,
    target_flow_id      TEXT    NOT NULL,
    target_node_key     TEXT    NOT NULL,
    target_doc_id       TEXT,
    target_title        TEXT,
    ai_run_id           TEXT,
    graph_run_id        TEXT,
    token_id            TEXT,
    requested_by        TEXT,
    provider_name       TEXT,
    original_filename   TEXT    NOT NULL,
    filename            TEXT    NOT NULL,
    size                INTEGER NOT NULL CHECK (size >= 0),
    content_type        TEXT    NOT NULL,
    content_sha256      TEXT    NOT NULL CHECK (length(content_sha256) = 64),
    staging_path        TEXT    NOT NULL,
    note                TEXT,
    status              TEXT    NOT NULL CHECK (status IN ('pending', 'approving', 'approved', 'rejected', 'expired', 'failed')),
    decision            TEXT    CHECK (decision IS NULL OR decision IN ('keep_both', 'overwrite')),
    decided_by          TEXT,
    decided_at          TEXT,
    final_doc_id        TEXT,
    final_filename      TEXT,
    approve_phase       TEXT,
    approve_temp_name   TEXT,
    backup_path         TEXT,
    backup_expires_at   TEXT,
    error_code          TEXT,
    run_start_seq       INTEGER,
    expires_at          TEXT    NOT NULL,
    created_at          TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL
);
--;;
CREATE TABLE attachments (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id              TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    original_filename   TEXT    NOT NULL,
    filename            TEXT    NOT NULL,
    file_path           TEXT    NOT NULL,
    size                INTEGER NOT NULL CHECK (size >= 0),
    content_type        TEXT    NOT NULL DEFAULT 'application/octet-stream',
    content_sha256      TEXT    NOT NULL CHECK (length(content_sha256) = 64),
    uploaded_by         TEXT    REFERENCES users(user_id),
    uploaded_at         TEXT    NOT NULL,
    is_legacy_migrated  INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT    NOT NULL, test_evidence TEXT,
    CHECK (file_path NOT LIKE '/%')
);
--;;
CREATE TABLE auth_sessions (
  session_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  last_used_at TEXT NOT NULL,
  device_label TEXT,
  ip_display TEXT,
  revoked_at TEXT,
  revoke_reason TEXT CHECK (revoke_reason IN ('logout','remote','revoke_others','password_change','reuse_detected','admin'))
);
--;;
CREATE TABLE backup_codes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    code       TEXT NOT NULL,
    used_at    TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
--;;
CREATE TABLE card_run_default_apply_flows (
    user_id      TEXT NOT NULL,
    request_id   TEXT NOT NULL,
    flow_id      TEXT NOT NULL,
    result_json  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (user_id, request_id, flow_id)
);
--;;
CREATE TABLE card_run_default_apply_requests (
    user_id      TEXT NOT NULL,
    request_id   TEXT NOT NULL,
    result_json  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (user_id, request_id)
);
--;;
CREATE TABLE chat_ai_leases (
    doc_id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    run_id TEXT NOT NULL UNIQUE,
    chain_id TEXT,
    token_id TEXT,
    action_scope TEXT NOT NULL,
    worker_identity TEXT,
    state TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 1,
    acquired_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE chat_card_followups (
    group_id            VARCHAR(191) PRIMARY KEY,
    chat_doc_id         VARCHAR(191) NOT NULL,
    user_id             VARCHAR(191) NOT NULL,
    project_id          VARCHAR(191) NOT NULL,
    armed_mode          VARCHAR(16)  NOT NULL CHECK (armed_mode IN ('edit', 'edit_once')),
    state               VARCHAR(16)  NOT NULL CHECK (state IN ('armed', 'waking', 'done')),
    wakes_used          INTEGER      NOT NULL DEFAULT 0 CHECK (wakes_used >= 0),
    armed_ai_run_id     VARCHAR(191) NULL,
    last_wake_ai_run_id VARCHAR(191) NULL,
    armed_at            VARCHAR(64)  NOT NULL,
    updated_at          VARCHAR(64)  NOT NULL
);
--;;
CREATE TABLE chat_card_layout_marks (
    group_id          TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key          TEXT    NOT NULL,
    user_id           TEXT,
    anchor_key        TEXT,
    x                 REAL    NOT NULL,
    y                 REAL    NOT NULL,
    placed_at         TEXT    NOT NULL,
    sample_direction  TEXT,
    sample_gap        REAL,
    moved_at          TEXT,
    PRIMARY KEY (group_id, node_key)
);
--;;
CREATE TABLE chat_card_role_audit (
    audit_id          TEXT NOT NULL PRIMARY KEY,
    group_id          TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key          TEXT NOT NULL,
    role              TEXT NOT NULL CHECK (role IN ('instruction', 'execution', 'review')),
    before_json       TEXT,
    after_json        TEXT,
    changed           INTEGER NOT NULL CHECK (changed IN (0, 1)),
    settings_version  INTEGER,
    token_id          TEXT,
    ai_run_id         TEXT,
    chat_doc_id       TEXT NOT NULL,
    actor_user_id     TEXT NOT NULL,
    created_at        TEXT NOT NULL
);
--;;
CREATE TABLE "chat_card_setting_audit" (
    audit_id          TEXT NOT NULL PRIMARY KEY,
    group_id          TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key          TEXT NOT NULL,
    field             TEXT NOT NULL CHECK (field IN ('review_count', 'restart', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'auto_case_timeout_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs', 'review_basis', 'after_review_exhausted')),
    before_json       TEXT,
    after_json        TEXT,
    changed           INTEGER NOT NULL CHECK (changed IN (0, 1)),
    settings_version  INTEGER,
    token_id          TEXT,
    ai_run_id         TEXT,
    chat_doc_id       TEXT NOT NULL,
    actor_user_id     TEXT NOT NULL,
    created_at        TEXT NOT NULL
);
--;;
CREATE TABLE chat_command_requests (
    request_id       TEXT PRIMARY KEY,
    ai_run_id        TEXT NOT NULL,
    doc_id           TEXT NOT NULL,
    project_id       TEXT NOT NULL,
    group_id         TEXT NOT NULL,
    token_id         TEXT NULL,
    issued_to        TEXT NULL,
    provider_name    TEXT NULL,
    program          TEXT NOT NULL,
    args_json        TEXT NOT NULL,
    cwd_relative     TEXT NOT NULL,
    timeout_seconds  INTEGER NOT NULL CHECK (timeout_seconds >= 0),
    category         TEXT NOT NULL,
    policy           TEXT NOT NULL
                     CHECK (policy IN ('always_approve', 'user_approval', 'reject')),
    status           TEXT NOT NULL
                     CHECK (status IN ('pending_approval', 'approved', 'rejected', 'running', 'succeeded', 'failed', 'timed_out', 'cancelled')),
    decision_source  TEXT NULL,
    decided_by       TEXT NULL,
    decided_at       TEXT NULL,
    started_at       TEXT NULL,
    finished_at      TEXT NULL,
    duration_ms      INTEGER NULL,
    exit_code        INTEGER NULL,
    timed_out        INTEGER NOT NULL DEFAULT 0 CHECK (timed_out IN (0, 1)),
    stdout_tail      TEXT NULL,
    stderr_tail      TEXT NULL,
    stdout_truncated INTEGER NOT NULL DEFAULT 0 CHECK (stdout_truncated IN (0, 1)),
    stderr_truncated INTEGER NOT NULL DEFAULT 0 CHECK (stderr_truncated IN (0, 1)),
    error_code       TEXT NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    run_start_seq    INTEGER NULL,
    anchor_seq       INTEGER NULL,
    anchor_position  VARCHAR(8) NULL
                     CHECK (anchor_position IS NULL OR anchor_position IN ('before', 'after')),
    anchor_state     VARCHAR(16) NULL
                     CHECK (anchor_state IS NULL OR anchor_state IN ('reply', 'run_start', 'ambiguous', 'unresolved'))
);
--;;
CREATE TABLE chat_placed_cards (
    group_id     TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key     TEXT NOT NULL,
    chat_doc_id  TEXT NOT NULL,
    token_id     TEXT,
    ai_run_id    TEXT,
    placed_by    TEXT,
    placed_at    TEXT NOT NULL,
    PRIMARY KEY (group_id, node_key)
);
--;;
CREATE TABLE chat_run_observations (
    run_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    observed_during_card_run INTEGER NOT NULL DEFAULT 0
);
--;;
CREATE TABLE command_queue_lock (
    lock_id    TEXT NOT NULL,
    updated_at TEXT NULL,
    PRIMARY KEY (lock_id)
);
--;;
CREATE TABLE command_runs (
    run_id                     TEXT    PRIMARY KEY,
    cmd_line                   TEXT    NOT NULL,
    source_ref                 TEXT    NULL,
    host_node_key              TEXT    NOT NULL,
    argv_json                  TEXT    NOT NULL,
    cwd                        TEXT    NOT NULL,
    env_ref                    TEXT    NULL,
    summary                    TEXT    NOT NULL,
    timeout_seconds            INTEGER NOT NULL DEFAULT 0,
    status                     TEXT    NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    cancel_requested           INTEGER NOT NULL DEFAULT 0,
    exit_code                  INTEGER NULL,
    timed_out                  INTEGER NOT NULL DEFAULT 0,
    memory_exceeded            INTEGER NOT NULL DEFAULT 0,
    stdout_tail                TEXT    NULL,
    stderr_tail                TEXT    NULL,
    error_code                 TEXT    NULL,
    slot_id                    TEXT    NULL,
    lease_owner                TEXT    NULL,
    lease_until                TEXT    NULL,
    supervisor_pid             INTEGER NULL,
    supervisor_start_identity  TEXT    NULL,
    target_pid                 INTEGER NULL,
    target_start_identity      TEXT    NULL,
    requeue_count              INTEGER NOT NULL DEFAULT 0,
    queue_order                TEXT    NOT NULL,
    requested_by               TEXT    NULL,
    enqueued_at                TEXT    NOT NULL,
    started_at                 TEXT    NULL,
    finished_at                TEXT    NULL,
    created_at                 TEXT    NOT NULL,
    updated_at                 TEXT    NOT NULL
, owner_marker TEXT NULL, process_owner_kind TEXT NULL, spawn_started_at TEXT NULL, recovery_reason TEXT NULL, ram_mb INTEGER NOT NULL DEFAULT 0, duration_ms INTEGER NULL, stdout_raw_b64 TEXT NULL, stderr_raw_b64 TEXT NULL);
--;;
CREATE TABLE commands (
  command_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('system', 'user')),
  name TEXT NOT NULL,
  template TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (kind, name)
);
--;;
CREATE TABLE commit_reflection_files (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    reflection_id  INTEGER NOT NULL REFERENCES commit_reflections(id),
    path           TEXT    NOT NULL,
    path_b64       TEXT    NOT NULL,
    change_type    TEXT    NOT NULL CHECK (change_type IN ('M', 'A', 'D')),
    before_sha256  TEXT,
    before_size    INTEGER,
    after_sha256   TEXT,
    after_size     INTEGER,
    is_binary      INTEGER NOT NULL DEFAULT 0
);
--;;
CREATE TABLE commit_reflections (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id   TEXT    NOT NULL,
    group_id     TEXT    NOT NULL,
    node_key     TEXT    NOT NULL DEFAULT '',
    commit_sha   TEXT    NOT NULL,
    parent_sha   TEXT,
    commit_kind  TEXT    NOT NULL CHECK (commit_kind IN ('work', 'merge', 'conflict_resolution', 'revert')),
    status       TEXT    NOT NULL CHECK (status IN ('recorded', 'unrecorded')),
    error_code   TEXT,
    subject      TEXT,
    doc_id       TEXT,
    attempt_id   TEXT,
    file_count   INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT    NOT NULL
);
--;;
CREATE TABLE conversation_backward_page_audit (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id          TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    participant_key TEXT    NOT NULL,
    actor_kind      TEXT    NOT NULL,
    before_seq      INTEGER NOT NULL CHECK (before_seq >= 1),
    returned_count  INTEGER NOT NULL CHECK (returned_count >= 0),
    created_at      TEXT    NOT NULL
);
--;;
CREATE TABLE conversation_docs (
    doc_id           TEXT PRIMARY KEY REFERENCES documents(doc_id) ON DELETE CASCADE,
    migration_state  TEXT NOT NULL DEFAULT ('pending') CHECK (migration_state IN ('pending', 'in_progress', 'migrated', 'failed')),
    intro            TEXT,
    failure_reason   TEXT,
    turns_migrated   INTEGER NOT NULL DEFAULT 0 CHECK (turns_migrated >= 0),
    lock_owner       TEXT,
    lock_acquired_at TEXT,
    migrated_at      TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
--;;
CREATE TABLE conversation_participants (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id           TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    participant_key  TEXT    NOT NULL,
    kind             TEXT    NOT NULL CHECK (kind IN ('user', 'ai')),
    display_name     TEXT,
    first_seen_seq   INTEGER NOT NULL DEFAULT 0 CHECK (first_seen_seq >= 0),
    last_read_seq    INTEGER NOT NULL DEFAULT 0 CHECK (last_read_seq >= 0),
    last_viewed_seq  INTEGER NOT NULL DEFAULT 0 CHECK (last_viewed_seq >= 0),
    last_written_seq INTEGER NOT NULL DEFAULT 0 CHECK (last_written_seq >= 0),
    last_seen_at     TEXT    NOT NULL,
    CHECK (last_viewed_seq <= last_read_seq)
);
--;;
CREATE TABLE conversation_turns (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id           TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    seq              INTEGER NOT NULL CHECK (seq >= 1),
    speaker          TEXT    NOT NULL CHECK (speaker IN ('user', 'ai')),
    participant_key  TEXT    NOT NULL,
    display_name     TEXT,
    locale           TEXT    CHECK (locale IS NULL OR locale IN ('ko', 'en', 'ja')),
    body             TEXT    NOT NULL,
    body_hash        TEXT    NOT NULL CHECK (length(body_hash) = 64),
    based_on_seq     INTEGER NOT NULL DEFAULT 0 CHECK (based_on_seq >= 0),
    stale_since_seq  INTEGER CHECK (stale_since_seq IS NULL OR stale_since_seq >= 1),
    source_run_id    TEXT,
    idempotency_key  TEXT    NOT NULL,
    idempotency_hash TEXT    NOT NULL CHECK (length(idempotency_hash) = 64),
    created_at       TEXT    NOT NULL
, message_version INTEGER NOT NULL DEFAULT 1, edited_at VARCHAR(40) NULL, deleted_at VARCHAR(40) NULL, audio_id VARCHAR(64));
--;;
CREATE TABLE document_mention_copies (
    user_id       TEXT NOT NULL,
    doc_id        TEXT NOT NULL
                      REFERENCES documents(doc_id) ON DELETE CASCADE,
    mention_kind  TEXT NOT NULL,        -- stable code; client maps it to a localized label
    copied_at     TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, doc_id)
);
--;;
CREATE TABLE document_review_round_claims (
 review_run_id TEXT NOT NULL,
 doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
 revision_no INTEGER NOT NULL,
 token_id TEXT,
 claimed_at TEXT NOT NULL,
 created_at TEXT NOT NULL,
 PRIMARY KEY (review_run_id, doc_id, revision_no)
);
--;;
CREATE TABLE document_reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id       TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    revision_no  INTEGER NOT NULL DEFAULT 0,        -- Revision of the reviewed document
    reviewer_id  TEXT    NOT NULL,                   -- AI worker/system identifier
    verdict      TEXT    NOT NULL DEFAULT 'issues'
                     CHECK (verdict IN ('pass','issues','hold')),
    findings     TEXT    NOT NULL DEFAULT '[]',      -- JSON array: [{"locus":..,"note":..}]
    comment      TEXT,                               -- Overall feedback (free text)
    reviewed_at  TEXT    NOT NULL,
    created_at   TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at   TEXT    NOT NULL DEFAULT (datetime('now'))
, review_run_id TEXT NULL, requested_provider_id TEXT NULL, actual_provider_id TEXT NULL, actual_provider_name TEXT NULL, provider_source TEXT NULL, attempt_no INTEGER NULL, fallback_used INTEGER NULL CHECK (fallback_used IN (0, 1)), review_intent TEXT NULL CHECK (review_intent IN ('normal', 'rerun')), superseded_review_id INTEGER NULL);
--;;
CREATE TABLE document_revisions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id       TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    revision_no  INTEGER NOT NULL,
    backup_path  TEXT    NOT NULL,
    edit_reason  TEXT    NOT NULL
                     CHECK (edit_reason IN ('rejected','qna_followup','user_comment','worker_self')),
    linked_doc_id TEXT,
    created_by   TEXT    NOT NULL REFERENCES users(user_id),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now'))
);
--;;
CREATE TABLE document_type_descriptions (
    document_type_id INTEGER NOT NULL
        REFERENCES document_types(id) ON DELETE CASCADE,
    locale            TEXT    NOT NULL,   -- ISO 639-1: ko / ja / en
    description       TEXT    NOT NULL,
    PRIMARY KEY (document_type_id, locale)
);
--;;
CREATE TABLE document_type_names (
    document_type_id INTEGER NOT NULL
        REFERENCES document_types(id) ON DELETE CASCADE,
    locale           TEXT    NOT NULL,   -- ISO 639-1: ko / ja / en
    type_name        TEXT    NOT NULL,
    PRIMARY KEY (document_type_id, locale)
);
--;;
CREATE TABLE document_type_template_contents (
    template_id  INTEGER NOT NULL
        REFERENCES document_type_templates(id) ON DELETE CASCADE,
    locale       TEXT    NOT NULL,            -- ISO 639-1: ko / ja / en (fallback = ko)
    content      TEXT    NOT NULL,            -- markdown body; 1..512000 byte enforced by app (P0011 §5)
    updated_by   TEXT    REFERENCES users(user_id),   -- NULL allowed (system / AI ingest)
    updated_at   TEXT    NOT NULL,            -- ISO8601 string (matches existing *_at convention)
    PRIMARY KEY (template_id, locale)
);
--;;
CREATE TABLE "document_type_templates" (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      TEXT REFERENCES projects(project_id) ON DELETE CASCADE,
    type_code       TEXT NOT NULL,
    template_path   TEXT,                          -- was NOT NULL; now nullable (D option body lives in contents)
    is_active       INTEGER NOT NULL DEFAULT 1,
    uploaded_by     TEXT REFERENCES users(user_id),
    uploaded_at     TEXT NOT NULL,
    UNIQUE (project_id, type_code)
);
--;;
CREATE TABLE "document_types" (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id   TEXT REFERENCES projects(project_id) ON DELETE CASCADE,
    type_code    TEXT NOT NULL,
    series       TEXT NOT NULL
                     CHECK (series IN ('general', 'instruction', 'design', 'work', 'action')),
    is_system    INTEGER NOT NULL DEFAULT 0,
    is_active    INTEGER NOT NULL DEFAULT 1,
    sort_order   INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    color        TEXT,
    description  TEXT
    -- type_name and locale columns removed
, type_name TEXT);
--;;
CREATE TABLE "documents" (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id       TEXT    NOT NULL UNIQUE,
    project_id   TEXT    NOT NULL REFERENCES projects(project_id),
    module       TEXT    NOT NULL DEFAULT '__ALL__',
    group_id     TEXT    REFERENCES groups(group_id),
    sub_group_id TEXT    REFERENCES sub_groups(sub_group_id),
    type_code    TEXT    NOT NULL,
    seq          INTEGER NOT NULL,
    title        TEXT    NOT NULL,
    file_path    TEXT,
    filename     TEXT,
    status       TEXT    NOT NULL DEFAULT 'draft'
                     CHECK (status IN (
                         'draft','open','in_review','approved','rejected',
                         'cancelled','closed','archived','answered'
                     )),
    owner_id     TEXT    REFERENCES users(user_id),
    priority     TEXT,
    due_date     TEXT,
    direction    TEXT,
    review_required INTEGER NOT NULL DEFAULT 0,
    tv_type      TEXT,
    pass_criteria TEXT   DEFAULT 'all',
    worker_tier  TEXT,
    target_id    TEXT,
    triggered_by TEXT,
    superseded_by TEXT,
    previous_tv  TEXT,
    previous_t   TEXT,
    previous_ds  TEXT,
    created_at   TEXT    NOT NULL,
    meta         TEXT,
    updated_at   TEXT    NOT NULL,
    workflow_steps TEXT,
    revision_no  INTEGER NOT NULL DEFAULT 0,
    doc_review_status TEXT
                     CHECK (doc_review_status IN (
                         'pending_review','approved','rejected','revised',
                         'wf_in_progress','wf_done'
                     )),
    rejection_reason TEXT
, branch TEXT NOT NULL DEFAULT 'main', rejection_history TEXT NOT NULL DEFAULT '[]', commit_message TEXT, origin_provider_name TEXT DEFAULT NULL, origin_ai_run_id TEXT DEFAULT NULL);
--;;
CREATE TABLE engine_recipes (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    engine              TEXT    NOT NULL UNIQUE,            -- normalized (trim + lower + collapse ws)
    label               TEXT    NOT NULL DEFAULT '',
    setup               TEXT    NOT NULL,
    run_example         TEXT    NOT NULL DEFAULT '',
    notes               TEXT    NOT NULL DEFAULT '',
    origin              TEXT    NOT NULL DEFAULT 'worker'
                            CHECK (origin IN ('seed', 'auto', 'worker')),
    status              TEXT    NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'suppressed')),
    last_success_run_id TEXT,                               -- soft ref to test_runs.run_id (no FK)
    last_success_at     TEXT,
    updated_by          TEXT    NOT NULL DEFAULT '',        -- 'seed' | 'auto-learn' | token id | user id
    created_at          TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT    NOT NULL DEFAULT (datetime('now'))
);
--;;
CREATE TABLE env_variables (
  var_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('system', 'user')),
  name TEXT NOT NULL,
  value TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL, is_secret INTEGER NOT NULL DEFAULT 0,
  UNIQUE (kind, name)
);
--;;
CREATE TABLE events (
    event_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id           TEXT    NOT NULL REFERENCES documents(doc_id),
    event_type       TEXT    NOT NULL,
    actor_user_id    TEXT    REFERENCES users(user_id),
    memo_file        TEXT,
    file_hash        TEXT,
    reason           TEXT,
    related_doc_id   TEXT    REFERENCES documents(doc_id),
    related_target_id TEXT,
    note             TEXT,
    created_at       TEXT    NOT NULL
);
--;;
CREATE TABLE evidence_delete_bulk_runs (
    bulk_id         TEXT    PRIMARY KEY,
    source_doc_id   TEXT    NOT NULL,
    block_id        TEXT    NOT NULL,
    project_id      TEXT    NOT NULL,
    group_id        TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    decision        TEXT    NOT NULL CHECK (decision IN ('delete', 'reject')),
    state           TEXT    NOT NULL CHECK (state IN ('running', 'finished')),
    total           INTEGER NOT NULL DEFAULT 0,
    processed       INTEGER NOT NULL DEFAULT 0,
    done            INTEGER NOT NULL DEFAULT 0,
    skipped         INTEGER NOT NULL DEFAULT 0,
    failed          INTEGER NOT NULL DEFAULT 0,
    started_at      TEXT    NOT NULL,
    finished_at     TEXT,
    heartbeat_at    TEXT    NOT NULL
);
--;;
CREATE TABLE evidence_delete_claims (
    request_id      TEXT    PRIMARY KEY REFERENCES evidence_delete_requests(request_id) ON DELETE CASCADE,
    owner           TEXT    NOT NULL,
    heartbeat_at    TEXT    NOT NULL
);
--;;
CREATE TABLE evidence_delete_requests (
    request_id      TEXT    PRIMARY KEY,
    project_id      TEXT    NOT NULL,
    group_id        TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    source_doc_id   TEXT,
    ai_run_id       TEXT,
    token_id        TEXT,
    requested_by    TEXT,
    provider_name   TEXT,
    run_start_seq   INTEGER,
    note            TEXT,
    ts_doc_id       TEXT    NOT NULL,
    card_name       TEXT,
    case_id         TEXT,
    attempt         INTEGER,
    kind            TEXT,
    evidence_key    TEXT    NOT NULL,
    filename        TEXT,
    size            INTEGER NOT NULL DEFAULT 0 CHECK (size >= 0),
    content_type    TEXT,
    content_sha256  TEXT,
    status          TEXT    NOT NULL CHECK (status IN ('pending', 'deleting', 'deleted', 'skipped', 'rejected', 'expired', 'failed')),
    pending_slot    TEXT,
    result_code     TEXT,
    decided_by      TEXT,
    decided_at      TEXT,
    expires_at      TEXT    NOT NULL,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL
);
--;;
CREATE TABLE gate_archive_checkpoints (
    archive_id        TEXT NOT NULL PRIMARY KEY,
    decision_id       TEXT NOT NULL REFERENCES gate_decisions(decision_id) ON DELETE RESTRICT,
    group_id          TEXT NOT NULL,
    run_id            TEXT NOT NULL,
    node_key          TEXT NOT NULL,
    attempt_id        TEXT NOT NULL,
    source_sha        TEXT NOT NULL,
    applied_sha       TEXT NULL,
    ref_name          TEXT NOT NULL,
    applied_ref       TEXT NULL,
    restore_info      TEXT NULL,
    preserved_at      TEXT NOT NULL,
    last_restored_at  TEXT NULL
);
--;;
CREATE TABLE gate_cleanup_records (
    cleanup_id      TEXT NOT NULL PRIMARY KEY,
    group_id        TEXT NOT NULL,
    run_id          TEXT NULL,
    job_id          TEXT NULL,
    branch_name     TEXT NULL,
    end_head_sha    TEXT NOT NULL,
    basis_kind      TEXT NULL CHECK (basis_kind IS NULL OR basis_kind IN ('archive_checkpoint', 'recovery_ref', 'merged_target')),
    basis_ref       TEXT NULL,
    basis_sha       TEXT NULL,
    reachable       INTEGER NULL CHECK (reachable IS NULL OR reachable IN (0, 1)),
    keep_requested  INTEGER NOT NULL DEFAULT 0 CHECK (keep_requested IN (0, 1)),
    result          TEXT NOT NULL CHECK (result IN ('deleted', 'retained', 'retained_uncovered_head', 'failed')),
    result_reason   TEXT NULL,
    evidence_json   TEXT NULL,
    created_at      TEXT NOT NULL
);
--;;
CREATE TABLE gate_data_migrations (
    name        TEXT NOT NULL PRIMARY KEY,
    applied_at  TEXT NOT NULL
);
--;;
CREATE TABLE gate_decision_effects (
    decision_id               TEXT NOT NULL REFERENCES gate_decisions(decision_id) ON DELETE RESTRICT,
    phase                     TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN ('pending', 'succeeded', 'failed', 'unknown', 'skipped')),
    target_ref                TEXT NULL,
    sha_before                TEXT NULL,
    sha_after                 TEXT NULL,
    evidence_json             TEXT NULL,
    archive_id                TEXT NULL,
    error_code                TEXT NULL,
    recovery_state            TEXT NOT NULL DEFAULT 'none' CHECK (recovery_state IN ('none', 'required', 'confirmed', 'unknown', 'abandoned')),
    recovery_ref              TEXT NULL,
    attempt_count             INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    evidence_version          INTEGER NOT NULL DEFAULT 1 CHECK (evidence_version >= 1),
    reviewed_evidence_version INTEGER NULL,
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL,
    PRIMARY KEY (decision_id, phase)
);
--;;
CREATE TABLE gate_decision_requests (
    decision_id          TEXT NOT NULL,
    actor_user_id        TEXT NOT NULL,
    action               TEXT NOT NULL CHECK (action IN ('retry', 'cancel', 'resolve')),
    request_id           TEXT NOT NULL,
    request_fingerprint  CHAR(64) NOT NULL,
    http_status          INTEGER NOT NULL,
    response_json        TEXT NULL,
    created_at           TEXT NOT NULL,
    PRIMARY KEY (decision_id, actor_user_id, action, request_id)
);
--;;
CREATE TABLE gate_decisions (
    decision_id                TEXT NOT NULL PRIMARY KEY,
    group_id                   TEXT NOT NULL,
    run_id                     TEXT NOT NULL,
    node_key                   TEXT NOT NULL,
    attempt_id                 TEXT NOT NULL,
    valid_attempt_key          TEXT NULL,
    revision_no                INTEGER NOT NULL,
    policy_version             TEXT NULL,
    actor_user_id              TEXT NOT NULL,
    request_id                 TEXT NOT NULL,
    request_fingerprint        CHAR(64) NOT NULL,
    decision                   TEXT NOT NULL CHECK (decision IN ('confirm', 'reject')),
    decision_comment           TEXT NULL,
    status                     TEXT NOT NULL CHECK (status IN ('accepted', 'failed', 'recovery_required', 'succeeded', 'rejected', 'canceled', 'abandoned')),
    decision_version           INTEGER NOT NULL DEFAULT 1 CHECK (decision_version >= 1),
    settings_version           INTEGER NULL,
    settings_json              TEXT NULL,
    frozen_sha                 TEXT NULL,
    input_attempt_ref          TEXT NULL,
    target_remote              TEXT NULL,
    target_branch              TEXT NULL,
    target_sha                 TEXT NULL,
    job_id                     TEXT NULL,
    previous_decision_id       TEXT NULL,
    superseded_by_decision_id  TEXT NULL,
    time_machine_ref           TEXT NULL,
    last_error_code            TEXT NULL,
    close_kind                 TEXT NULL CHECK (close_kind IS NULL OR close_kind IN ('effects_confirmed', 'abandon')),
    closed_by                  TEXT NULL,
    close_reason               TEXT NULL,
    closed_at                  TEXT NULL,
    recovery_reset_required    INTEGER NOT NULL DEFAULT 0 CHECK (recovery_reset_required IN (0, 1)),
    accepted_at                TEXT NOT NULL,
    completed_at               TEXT NULL,
    updated_at                 TEXT NOT NULL, accept_wake INTEGER NOT NULL DEFAULT 0 CHECK (accept_wake IN (0, 1)), accept_event_seq BIGINT NULL,
    CHECK ((status = 'canceled' AND valid_attempt_key IS NULL) OR (status <> 'canceled' AND valid_attempt_key IS NOT NULL AND valid_attempt_key = attempt_id)),
    CHECK (close_kind IS NULL OR status IN ('succeeded', 'abandoned')),
    CHECK (recovery_reset_required = 0 OR status = 'abandoned')
);
--;;
CREATE TABLE git_merge_request_binding (
    kind VARCHAR(16) NOT NULL,
    request_id VARCHAR(128) NOT NULL,
    binding_digest VARCHAR(64) NOT NULL,
    merge_id BIGINT NOT NULL,
    group_id VARCHAR(255),
    created_at VARCHAR(40) NOT NULL,
    PRIMARY KEY (kind, request_id)
);
--;;
CREATE TABLE "git_merge_session" (
    merge_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id        TEXT REFERENCES group_git_state(group_id) ON DELETE CASCADE,  -- was NOT NULL
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','done','aborted')),
    created_at      TEXT NOT NULL,
    closed_at       TEXT,
    touched_at      TEXT,
    finalize_action TEXT,
    kind            TEXT,
    context         TEXT,
    owner_type      TEXT,
    project_id      TEXT
);
--;;
CREATE TABLE git_merge_session_claim (
    merge_id               INTEGER      NOT NULL PRIMARY KEY REFERENCES git_merge_session(merge_id) ON DELETE CASCADE,
    claim_token            VARCHAR(64)  NULL,
    owner_instance_id      VARCHAR(37)  NULL,
    purpose                VARCHAR(32)  NULL,
    claimed_at             VARCHAR(40)  NULL,
    lease_until            VARCHAR(40)  NULL,
    last_owner_instance_id VARCHAR(37)  NULL,
    last_purpose           VARCHAR(32)  NULL,
    last_outcome           VARCHAR(128) NULL,
    last_released_at       VARCHAR(40)  NULL
);
--;;
CREATE TABLE git_merge_session_file (
    merge_id    INTEGER NOT NULL REFERENCES git_merge_session(merge_id) ON DELETE CASCADE,
    path        TEXT    NOT NULL,
    resolved    INTEGER NOT NULL DEFAULT 0 CHECK (resolved IN (0,1)),
    resolved_at TEXT,
    PRIMARY KEY (merge_id, path)
);
--;;
CREATE TABLE git_project_lock (
    project_id  TEXT PRIMARY KEY REFERENCES projects(project_id) ON DELETE CASCADE,
    holder      TEXT NOT NULL,
    acquired_at TEXT NOT NULL
, owner_instance_id VARCHAR(37) NULL
    REFERENCES server_instance(instance_id) ON DELETE SET NULL);
--;;
CREATE TABLE git_resolution_checkpoint (
    checkpoint_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    source_merge_id BIGINT NOT NULL,
    target_branch TEXT NOT NULL,
    source_branch TEXT NOT NULL,
    base_head VARCHAR(64) NOT NULL,
    merge_head VARCHAR(64) NOT NULL,
    expected_remote_head VARCHAR(64),
    resolved_paths TEXT NOT NULL,
    conflict_origins TEXT NOT NULL,
    provenance TEXT NOT NULL,
    state VARCHAR(16) NOT NULL CHECK (state IN ('active', 'consumed', 'invalidated')),
    replay_merge_id BIGINT,
    replay_result TEXT,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL
);
--;;
CREATE TABLE git_terminal_cleanup_snapshots (
    project_id VARCHAR(128) PRIMARY KEY,
    last_run_at VARCHAR(64) NOT NULL,
    last_run_status VARCHAR(16) NOT NULL CHECK (last_run_status IN ('ok','partial','failed')),
    last_cleaned_count INTEGER NOT NULL DEFAULT 0,
    pending_json TEXT NOT NULL DEFAULT '[]',
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
);
--;;
CREATE TABLE graph_assignments (
    group_id              TEXT PRIMARY KEY REFERENCES groups(group_id) ON DELETE CASCADE,
    assigned_revision_no  INTEGER NOT NULL CHECK (assigned_revision_no >= 1),
    assigned_at           TEXT NOT NULL,
    assigned_by           TEXT,
    FOREIGN KEY (group_id, assigned_revision_no)
        REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE
);
--;;
CREATE TABLE graph_attempt_report_baselines (
    attempt_id     TEXT NOT NULL PRIMARY KEY,
    run_id         TEXT NOT NULL,
    group_id       TEXT NOT NULL,
    node_key       TEXT NOT NULL,
    doc_id         TEXT,
    revision_no    INTEGER,
    body_sha256    TEXT,
    body_event_id  INTEGER,
    carried_from   TEXT,
    recorded_at    TEXT NOT NULL
);
--;;
CREATE TABLE graph_attempt_runs (
    exec_id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    lease_token TEXT,
    lease_expires_at TEXT,
    ai_run_id TEXT,
    cancel_requested_at TEXT,
    created_at TEXT NOT NULL,
    ended_at TEXT,
    -- A changed value even for same-timestamp renewals (MySQL affected-row CAS).
    lease_touch_seq INTEGER NOT NULL DEFAULT 0,
    request_json TEXT NOT NULL, assignment_stage TEXT, assignment_seq INTEGER,
    FOREIGN KEY (attempt_id) REFERENCES graph_node_attempts(attempt_id) ON DELETE CASCADE,
    FOREIGN KEY (run_id) REFERENCES graph_runs(run_id) ON DELETE CASCADE
);
--;;
CREATE TABLE graph_card_completion_decisions (
    completion_id TEXT NOT NULL PRIMARY KEY,
    decision_id TEXT NOT NULL
);
--;;
CREATE TABLE graph_card_completion_meta (
    meta_key    TEXT NOT NULL PRIMARY KEY,
    meta_value  TEXT NOT NULL
);
--;;
CREATE TABLE graph_card_completions (
    completion_id      TEXT NOT NULL PRIMARY KEY,
    run_id             TEXT NOT NULL,
    group_id           TEXT NOT NULL,
    node_key           TEXT NOT NULL,
    attempt_id         TEXT NOT NULL,
    result_doc_id      TEXT NOT NULL,
    generation         INTEGER NOT NULL DEFAULT 0,
    revision_no        INTEGER,
    cause              TEXT NOT NULL,
    actor_kind         TEXT NOT NULL,
    actor_id           TEXT,
    requested_by       TEXT,
    verdict_id         TEXT,
    status             TEXT NOT NULL,
    status_reason      TEXT,
    created_at         TEXT NOT NULL,
    applied_at         TEXT,
    applied_event_seq  INTEGER,
    status_changed_at  TEXT
);
--;;
CREATE TABLE graph_card_counters (
    group_id      TEXT PRIMARY KEY REFERENCES groups(group_id) ON DELETE CASCADE,
    next_card_no  INTEGER NOT NULL DEFAULT 1 CHECK (next_card_no >= 1),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
--;;
CREATE TABLE graph_card_numbers (
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key    TEXT NOT NULL,
    card_no     INTEGER NOT NULL CHECK (card_no >= 1),
    created_at  TEXT NOT NULL,
    PRIMARY KEY (group_id, node_key),
    CONSTRAINT uq_graph_card_numbers_no UNIQUE (group_id, card_no)
);
--;;
CREATE TABLE graph_document_decision_requests (
    request_id TEXT NOT NULL PRIMARY KEY,
    group_id TEXT NOT NULL,
    node_key TEXT NOT NULL,
    request_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    decision_version INTEGER NOT NULL,
    actor_id TEXT NOT NULL,
    context_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (group_id, node_key, request_key),
    UNIQUE (group_id, node_key, decision_version)
);
--;;
CREATE TABLE graph_document_decisions (
    decision_id TEXT NOT NULL PRIMARY KEY,
    request_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    node_key TEXT NOT NULL,
    slot TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    revision_no INTEGER NOT NULL,
    document_mark_json TEXT NOT NULL,
    decision_version INTEGER NOT NULL,
    action TEXT NOT NULL,
    before_state TEXT ,
    after_state TEXT NOT NULL,
    actor_kind TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    cause TEXT NOT NULL,
    reason TEXT ,
    request_key TEXT NOT NULL,
    cascade_from TEXT ,
    created_at TEXT NOT NULL,
    UNIQUE (group_id, node_key, slot, decision_version)
);
--;;
CREATE TABLE graph_document_recovery_items (
    operation_id VARCHAR(64) NOT NULL,
    group_id VARCHAR(255) NOT NULL,
    node_key VARCHAR(128) NOT NULL,
    generation INTEGER NOT NULL,
    item_kind VARCHAR(32) NOT NULL,
    item_id VARCHAR(255) NOT NULL,
    disposition VARCHAR(32) NOT NULL,
    detail_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    PRIMARY KEY (operation_id, item_kind, item_id)
);
--;;
CREATE TABLE graph_draft_edges (
    group_id         TEXT NOT NULL REFERENCES graph_drafts(group_id) ON DELETE CASCADE,
    edge_id          TEXT NOT NULL,
    ordinal          INTEGER NOT NULL CHECK (ordinal >= 0),
    source_node_key  TEXT NOT NULL,
    target_node_key  TEXT NOT NULL,
    condition_json   TEXT,
    PRIMARY KEY (group_id, edge_id),
    UNIQUE (group_id, ordinal)
);
--;;
CREATE TABLE "graph_draft_nodes" (
    group_id              TEXT NOT NULL REFERENCES graph_drafts(group_id) ON DELETE CASCADE,
    node_key              TEXT NOT NULL,
    ordinal               INTEGER NOT NULL CHECK (ordinal >= 0),
    node_type             TEXT NOT NULL CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join')),
    doc_type              TEXT,
    palette_item_id       TEXT,
    label                 TEXT NOT NULL,
    assignee_kind         TEXT CHECK (assignee_kind IS NULL OR assignee_kind IN ('human', 'ai')),
    assignee_user_id      TEXT,
    assignee_provider_id  TEXT,
    PRIMARY KEY (group_id, node_key),
    UNIQUE (group_id, ordinal),
    CHECK ((node_type = 'document' AND doc_type IS NOT NULL) OR (node_type <> 'document' AND doc_type IS NULL)),
    CHECK ((assignee_kind IS NULL AND assignee_user_id IS NULL AND assignee_provider_id IS NULL)
        OR (assignee_kind = 'human' AND assignee_user_id IS NOT NULL)
        OR (assignee_kind = 'ai' AND assignee_provider_id IS NOT NULL))
);
--;;
CREATE TABLE graph_drafts (
    group_id          TEXT PRIMARY KEY REFERENCES groups(group_id) ON DELETE CASCADE,
    draft_version     INTEGER NOT NULL CHECK (draft_version >= 1),
    base_revision_no  INTEGER CHECK (base_revision_no IS NULL OR base_revision_no >= 1),
    created_at        TEXT NOT NULL,
    created_by        TEXT,
    updated_at        TEXT NOT NULL,
    updated_by        TEXT
);
--;;
CREATE TABLE graph_flow_guards (
    group_id    TEXT PRIMARY KEY REFERENCES groups(group_id) ON DELETE CASCADE,
    guard_seq   INTEGER NOT NULL DEFAULT 0 CHECK (guard_seq >= 0),
    created_at  TEXT NOT NULL
);
--;;
CREATE TABLE graph_identity_records (
    group_id      TEXT PRIMARY KEY REFERENCES groups(group_id) ON DELETE CASCADE,
    sequence_tag  TEXT,
    recorded_at   TEXT NOT NULL,
    recorded_by   TEXT
);
--;;
CREATE TABLE graph_identity_rows (
    group_id          TEXT NOT NULL REFERENCES graph_identity_records(group_id) ON DELETE CASCADE,
    node_key          TEXT NOT NULL,
    identity_source   TEXT NOT NULL CHECK (identity_source IN ('document', 'sequence_row', 'sequence_slot')),
    item_id           INTEGER NOT NULL,
    item_seq          INTEGER NOT NULL,
    item_type         TEXT NOT NULL,
    label             TEXT NOT NULL,
    sort_order        INTEGER NOT NULL,
    source_wp_card_id TEXT,
    result_doc_id     TEXT,
    is_protected      INTEGER NOT NULL DEFAULT 0 CHECK (is_protected IN (0, 1)),
    PRIMARY KEY (group_id, node_key),
    CHECK (identity_source <> 'document' OR result_doc_id IS NOT NULL)
);
--;;
CREATE TABLE graph_layout_undo (
    undo_id     TEXT    NOT NULL PRIMARY KEY,
    group_id    TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    user_id     TEXT,
    positions   TEXT    NOT NULL,
    created_at  TEXT    NOT NULL,
    used_at     TEXT
);
--;;
CREATE TABLE graph_line_edge_order (
    group_id  TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    edge_id   TEXT NOT NULL,
    seq       INTEGER NOT NULL CHECK (seq >= 1),
    PRIMARY KEY (group_id, edge_id)
);
--;;
CREATE TABLE graph_line_mainlines (
    group_id         TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    source_node_key  TEXT NOT NULL,
    target_node_key  TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    updated_by       TEXT,
    PRIMARY KEY (group_id, source_node_key)
);
--;;
CREATE TABLE graph_line_pins (
    group_id       TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    line_no        INTEGER NOT NULL CHECK (line_no >= 1),
    head_node_key  TEXT NOT NULL,
    pinned_at      TEXT NOT NULL,
    PRIMARY KEY (group_id, line_no),
    CONSTRAINT uq_graph_line_pins_head UNIQUE (group_id, head_node_key)
);
--;;
CREATE TABLE graph_merge_auto_resolve (
    merge_id BIGINT PRIMARY KEY,
    attempt_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    node_key TEXT NOT NULL,
    run_id TEXT NOT NULL,
    state VARCHAR(32) NOT NULL,
    payload TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    owner VARCHAR(64),
    claim_until BIGINT NOT NULL DEFAULT 0
);
--;;
CREATE TABLE graph_node_attempts (
    attempt_id          TEXT PRIMARY KEY,
    run_id              TEXT NOT NULL REFERENCES graph_runs(run_id) ON DELETE CASCADE,
    node_key            TEXT NOT NULL,
    revision_no         INTEGER NOT NULL,
    status              TEXT NOT NULL,
    active_node_key     TEXT,
    invalidated_reason  TEXT,
    input_commit        TEXT,
    created_at          TEXT NOT NULL,
    ended_at            TEXT, result_commit TEXT NULL, integration_status TEXT NULL, integration_reason TEXT NULL, integrated_commit TEXT NULL, input_source TEXT NULL, input_attempt_ids TEXT NULL,
    CHECK (active_node_key IS NULL OR active_node_key = node_key)
);
--;;
CREATE TABLE graph_node_command_runs (
    command_run_id  TEXT PRIMARY KEY,
    group_id        TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key        TEXT NOT NULL,
    run_no          INTEGER NOT NULL,
    graph_run_id    TEXT,
    trigger_kind    TEXT NOT NULL,
    status          TEXT NOT NULL,
    total           INTEGER NOT NULL,
    succeeded       INTEGER NOT NULL,
    stopped_at      INTEGER,
    requested_by    TEXT,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    results_json    TEXT NOT NULL,
    UNIQUE (group_id, node_key, run_no)
);
--;;
CREATE TABLE graph_node_commands (
    group_id       TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key       TEXT NOT NULL,
    commands_json  TEXT NOT NULL,
    version        INTEGER NOT NULL,
    updated_at     TEXT NOT NULL,
    updated_by     TEXT,
    PRIMARY KEY (group_id, node_key)
);
--;;
CREATE TABLE "graph_node_documents" (
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key    TEXT NOT NULL,
    slot        TEXT NOT NULL CHECK (slot IN ('requirement', 'delegation', 'plan', 'deploy',
                                              'instruction', 'brief', 'scenario', 'report')),
    doc_type    TEXT NOT NULL,
    doc_id      TEXT NOT NULL,
    owned       INTEGER NOT NULL DEFAULT 1 CHECK (owned IN (0, 1)),
    ordinal     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    created_by  TEXT,
    PRIMARY KEY (group_id, node_key, slot, doc_type)
);
--;;
CREATE TABLE graph_node_memos (
    memo_id     TEXT PRIMARY KEY,
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key    TEXT NOT NULL,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    ai_ref      INTEGER NOT NULL DEFAULT 0 CHECK (ai_ref IN (0, 1)),
    created_by  TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    updated_by  TEXT
);
--;;
CREATE TABLE graph_node_positions (
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key    TEXT NOT NULL,
    x           REAL NOT NULL,
    y           REAL NOT NULL,
    updated_at  TEXT NOT NULL,
    updated_by  TEXT,
    PRIMARY KEY (group_id, node_key)
);
--;;
CREATE TABLE graph_node_role_init (
    group_id        TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key        TEXT NOT NULL,
    state           TEXT NOT NULL CHECK (state IN ('pending_init', 'initialized')),
    creator_id      TEXT,
    created_at      TEXT NOT NULL,
    initialized_at  TEXT,
    PRIMARY KEY (group_id, node_key),
    CHECK ((state = 'pending_init' AND initialized_at IS NULL) OR (state = 'initialized' AND initialized_at IS NOT NULL))
);
--;;
CREATE TABLE "graph_node_role_slots" (
    group_id       TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key       TEXT NOT NULL,
    role           TEXT NOT NULL CHECK (role IN ('instruction', 'execution', 'review')),
    kind           TEXT NOT NULL CHECK (kind IN ('assigned', 'not_used')),
    provider_id    TEXT,
    provider_name  TEXT,
    source         TEXT NOT NULL CHECK (source IN ('creation_copy', 'wp_plan', 'pending_fill', 'card_explicit', 'first_setup')),
    set_by         TEXT,
    set_at         TEXT NOT NULL,
    PRIMARY KEY (group_id, node_key, role),
    CHECK ((kind = 'assigned' AND provider_id IS NOT NULL AND TRIM(provider_id) <> '')
        OR (kind = 'not_used' AND provider_id IS NULL AND provider_name IS NULL)),
    CHECK ((source = 'pending_fill' AND set_by IS NULL) OR (source <> 'pending_fill' AND set_by IS NOT NULL))
);
--;;
CREATE TABLE graph_node_runs (
    run_id                 TEXT NOT NULL REFERENCES graph_runs(run_id) ON DELETE CASCADE,
    node_key               TEXT NOT NULL,
    status                 TEXT NOT NULL,
    result_doc_id          TEXT,
    root_bound             INTEGER NOT NULL DEFAULT 0 CHECK (root_bound IN (0, 1)),
    opened_at              TEXT,
    finished_at            TEXT,
    dispatch_token_issued  INTEGER CHECK (dispatch_token_issued IS NULL OR dispatch_token_issued IN (0, 1)),
    dispatch_issued_to     TEXT,
    dispatch_mention_id    TEXT,
    dispatch_error_code    TEXT,
    updated_at             TEXT NOT NULL, stage TEXT, instruction_doc_id TEXT, result_event_floor INTEGER,
    PRIMARY KEY (run_id, node_key),
    CHECK (dispatch_token_issued IS NOT NULL
        OR (dispatch_issued_to IS NULL AND dispatch_mention_id IS NULL AND dispatch_error_code IS NULL))
);
--;;
CREATE TABLE graph_node_settings (
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key    TEXT NOT NULL,
    field       TEXT NOT NULL,
    value_json  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    updated_by  TEXT, value_source TEXT NULL CHECK (value_source IN ('default', 'card')),
    PRIMARY KEY (group_id, node_key, field)
);
--;;
CREATE TABLE graph_node_settings_version (
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key    TEXT NOT NULL,
    version     INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (group_id, node_key)
);
--;;
CREATE TABLE graph_node_title_states (
    group_id           TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key           TEXT NOT NULL,
    title              TEXT,
    title_source       TEXT NOT NULL DEFAULT 'none',
    human_edited       INTEGER NOT NULL DEFAULT 0 CHECK (human_edited IN (0, 1)),
    opportunity_state  TEXT NOT NULL DEFAULT 'unused' CHECK (opportunity_state IN ('unused', 'claimed', 'closed')),
    close_reason       TEXT,
    claimed_token_id   TEXT,
    claimed_ai_run_id  TEXT,
    claimed_at         TEXT,
    closed_at          TEXT,
    version            INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    updated_by         TEXT,
    PRIMARY KEY (group_id, node_key),
    CONSTRAINT ck_gnts_title_len CHECK (title IS NULL OR (length(title) BETWEEN 1 AND 30)),
    CONSTRAINT ck_gnts_source CHECK (
        (title_source = 'none'  AND title IS NULL     AND human_edited = 0) OR
        (title_source = 'ai'    AND title IS NOT NULL AND human_edited = 0) OR
        (title_source = 'human' AND title IS NOT NULL AND human_edited = 1)),
    CONSTRAINT ck_gnts_opportunity CHECK (
        (opportunity_state = 'unused'  AND close_reason IS NULL     AND claimed_token_id IS NULL) OR
        (opportunity_state = 'claimed' AND close_reason IS NULL     AND claimed_token_id IS NOT NULL) OR
        (opportunity_state = 'closed'  AND close_reason IS NOT NULL AND closed_at IS NOT NULL))
);
--;;
CREATE TABLE graph_propagations (
    run_id            TEXT NOT NULL,
    source_event_seq  INTEGER NOT NULL,
    node_key          TEXT NOT NULL,
    outcome           TEXT NOT NULL CHECK (outcome IN ('approved', 'rejected')),
    status            TEXT NOT NULL CHECK (status IN ('pending', 'done')),
    created_at        TEXT NOT NULL,
    done_at           TEXT,
    PRIMARY KEY (run_id, source_event_seq),
    FOREIGN KEY (run_id, source_event_seq) REFERENCES graph_run_events(run_id, event_seq) ON DELETE CASCADE,
    FOREIGN KEY (run_id, node_key) REFERENCES graph_node_runs(run_id, node_key) ON DELETE CASCADE,
    CHECK ((status = 'pending' AND done_at IS NULL) OR (status = 'done' AND done_at IS NOT NULL))
);
--;;
CREATE TABLE graph_recovery_inputs (
    owner_id TEXT NOT NULL PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    input_json TEXT NOT NULL
);
--;;
CREATE TABLE graph_recovery_requests (
    group_id TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    operation VARCHAR(32) NOT NULL,
    previous_run_id TEXT NOT NULL,
    response_json TEXT NOT NULL,
    PRIMARY KEY (group_id, request_id)
);
--;;
CREATE TABLE graph_retired_node_keys (
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    node_key    TEXT NOT NULL,
    reason      TEXT NOT NULL CHECK (reason IN ('rematch', 'supersede', 'root_binding', 'draft_removed', 'revision_removed')),
    retired_at  TEXT NOT NULL,
    PRIMARY KEY (group_id, node_key)
);
--;;
CREATE TABLE graph_revision_edges (
    group_id         TEXT NOT NULL,
    revision_no      INTEGER NOT NULL,
    edge_id          TEXT NOT NULL,
    ordinal          INTEGER NOT NULL CHECK (ordinal >= 0),
    source_node_key  TEXT NOT NULL,
    target_node_key  TEXT NOT NULL,
    condition_json   TEXT,
    PRIMARY KEY (group_id, revision_no, edge_id),
    UNIQUE (group_id, revision_no, ordinal),
    FOREIGN KEY (group_id, revision_no) REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE,
    FOREIGN KEY (group_id, revision_no, source_node_key)
        REFERENCES graph_revision_nodes(group_id, revision_no, node_key) ON DELETE CASCADE,
    FOREIGN KEY (group_id, revision_no, target_node_key)
        REFERENCES graph_revision_nodes(group_id, revision_no, node_key) ON DELETE CASCADE
);
--;;
CREATE TABLE "graph_revision_nodes" (
    group_id              TEXT NOT NULL,
    revision_no           INTEGER NOT NULL,
    node_key              TEXT NOT NULL,
    ordinal               INTEGER NOT NULL CHECK (ordinal >= 0),
    node_type             TEXT NOT NULL CHECK (node_type IN ('document', 'gate', 'custom', 'exec', 'join')),
    doc_type              TEXT,
    palette_item_id       TEXT,
    label                 TEXT NOT NULL,
    assignee_kind         TEXT CHECK (assignee_kind IS NULL OR assignee_kind IN ('human', 'ai')),
    assignee_user_id      TEXT,
    assignee_provider_id  TEXT,
    PRIMARY KEY (group_id, revision_no, node_key),
    UNIQUE (group_id, revision_no, ordinal),
    FOREIGN KEY (group_id, revision_no) REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE,
    CHECK ((node_type = 'document' AND doc_type IS NOT NULL) OR (node_type <> 'document' AND doc_type IS NULL)),
    CHECK ((assignee_kind IS NULL AND assignee_user_id IS NULL AND assignee_provider_id IS NULL)
        OR (assignee_kind = 'human' AND assignee_user_id IS NOT NULL)
        OR (assignee_kind = 'ai' AND assignee_provider_id IS NOT NULL))
);
--;;
CREATE TABLE graph_revisions (
    group_id              TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    revision_no           INTEGER NOT NULL CHECK (revision_no >= 1),
    source_draft_version  INTEGER NOT NULL CHECK (source_draft_version >= 1),
    base_revision_no      INTEGER,
    confirmed_at          TEXT NOT NULL,
    confirmed_by          TEXT,
    PRIMARY KEY (group_id, revision_no)
);
--;;
CREATE TABLE graph_root_bindings (
    group_id              TEXT PRIMARY KEY REFERENCES graph_assignments(group_id) ON DELETE CASCADE,
    node_key              TEXT NOT NULL,
    doc_id                TEXT NOT NULL,
    doc_type              TEXT NOT NULL CHECK (doc_type IN ('R', 'B')),
    bound_at_revision_no  INTEGER NOT NULL CHECK (bound_at_revision_no >= 1),
    bound_at              TEXT NOT NULL,
    bound_by              TEXT,
    FOREIGN KEY (group_id, bound_at_revision_no, node_key)
        REFERENCES graph_revision_nodes(group_id, revision_no, node_key) ON DELETE CASCADE
);
--;;
CREATE TABLE graph_run_command_requests (
    group_id TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    command_request_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('accepted', 'void')),
    run_id TEXT,
    command_seq INTEGER,
    mode TEXT CHECK (mode IN ('step', 'full')),
    cause TEXT CHECK (cause IN ('user_start', 'user_command')),
    actor_user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (group_id, command_request_id),
    CHECK ((state = 'void' AND run_id IS NULL AND command_seq IS NULL AND mode IS NULL AND cause IS NULL)
        OR (state = 'accepted' AND run_id IS NOT NULL AND command_seq IS NOT NULL AND command_seq > 0 AND cause IS NOT NULL))
);
--;;
CREATE TABLE graph_run_events (
    run_id         TEXT NOT NULL REFERENCES graph_runs(run_id) ON DELETE CASCADE,
    event_seq      INTEGER NOT NULL CHECK (event_seq >= 1),
    event_type     TEXT NOT NULL CHECK (event_type IN ('graph_run_status_changed', 'graph_node_state_changed')),
    node_key       TEXT,
    from_status    TEXT,
    to_status      TEXT NOT NULL,
    cause          TEXT NOT NULL,
    result_doc_id  TEXT,
    canvas_state   TEXT,
    actor_user_id  TEXT,
    reason         TEXT,
    payload_json   TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    PRIMARY KEY (run_id, event_seq),
    CHECK ((event_type = 'graph_node_state_changed' AND node_key IS NOT NULL)
        OR (event_type = 'graph_run_status_changed' AND node_key IS NULL))
);
--;;
CREATE TABLE graph_run_policy_entries (
    run_id        TEXT NOT NULL REFERENCES graph_runs(run_id) ON DELETE CASCADE,
    policy_key    TEXT NOT NULL CHECK (policy_key IN ('start_node', 'edge_condition', 'parallelism', 'join',
                      'report_pair', 'rejection_path', 'completion', 'gate_node', 'custom_node')),
    policy_value  TEXT NOT NULL,
    impl_version  TEXT NOT NULL,
    PRIMARY KEY (run_id, policy_key)
);
--;;
CREATE TABLE graph_run_token_map (
    token_id   TEXT PRIMARY KEY,
    run_id     TEXT NOT NULL,
    node_key   TEXT NOT NULL,
    mapped_at  TEXT NOT NULL, stage TEXT, attempt_id TEXT, map_kind TEXT NULL
    CHECK (map_kind IS NULL OR map_kind IN ('dispatch', 'ai_start', 'attempt')),
    FOREIGN KEY (run_id, node_key) REFERENCES graph_node_runs(run_id, node_key) ON DELETE CASCADE
);
--;;
CREATE TABLE graph_runs (
    run_id              TEXT PRIMARY KEY,
    group_id            TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    revision_no         INTEGER NOT NULL,
    status              TEXT NOT NULL,
    active_group_id     TEXT,
    started_at          TEXT NOT NULL,
    started_by          TEXT,
    stopped_at          TEXT,
    finished_at         TEXT,
    last_event_seq      INTEGER NOT NULL DEFAULT 0 CHECK (last_event_seq >= 0),
    policy_source       TEXT NOT NULL CHECK (policy_source IN ('flow', 'system_default')),
    policy_set_id       TEXT NOT NULL,
    policy_set_version  TEXT NOT NULL,
    policy_digest       TEXT NOT NULL CHECK (length(policy_digest) = 64 AND policy_digest NOT GLOB '*[^0-9a-f]*'),
    updated_at          TEXT NOT NULL, run_mode TEXT, idle_reason TEXT, step_node_keys TEXT,
    FOREIGN KEY (group_id, revision_no) REFERENCES graph_revisions(group_id, revision_no) ON DELETE CASCADE,
    CHECK (active_group_id IS NULL OR active_group_id = group_id)
);
--;;
CREATE TABLE graph_stage_assignments (
    attempt_id              TEXT NOT NULL REFERENCES graph_node_attempts(attempt_id) ON DELETE CASCADE,
    stage                   TEXT NOT NULL CHECK (stage IN ('instruction', 'result', 'result_review', 'instruction_review')),
    seq                     INTEGER NOT NULL,
    run_id                  TEXT NOT NULL REFERENCES graph_runs(run_id) ON DELETE CASCADE,
    group_id                TEXT NOT NULL,
    node_key                TEXT NOT NULL,
    role                    TEXT NOT NULL CHECK (role IN ('instruction', 'execution', 'review')),
    actor                   TEXT NOT NULL CHECK (actor IN ('ai', 'person', 'no_review', 'wait_setup', 'wait_unavailable')),
    actor_reason            TEXT,
    provider_id             TEXT,
    provider_name           TEXT,
    role_value_kind         TEXT CHECK (role_value_kind IS NULL OR role_value_kind IN ('assigned', 'not_used')),
    role_value_provider_id  TEXT,
    source                  TEXT NOT NULL,
    cause                   TEXT,
    plan_instruction_type   TEXT,
    plan_result_type        TEXT,
    reused_doc_id           TEXT,
    review_rounds           INTEGER,
    rework_provider_id      TEXT,
    author                  TEXT CHECK (author IS NULL OR author IN ('ai', 'person', 'unknown')),
    author_provider_id      TEXT,
    basis_doc_id            TEXT,
    basis_revision_no       INTEGER,
    basis_rejection_count   INTEGER,
    decided_at              TEXT NOT NULL,
    stage_state             TEXT NOT NULL CHECK (stage_state IN ('active', 'waiting', 'done', 'failed')),
    fail_cause              TEXT,
    verdict                 TEXT,
    intent_kind             TEXT CHECK (intent_kind IS NULL OR intent_kind IN ('execution', 'approval')),
    intent_exec_id          TEXT,
    updated_at              TEXT NOT NULL,
    PRIMARY KEY (attempt_id, stage, seq),
    -- CK-G1 … CK-G14 (DB-1 §2.4), written out in full
    CHECK ((stage IN ('instruction', 'result') AND seq = 0) OR (stage IN ('result_review', 'instruction_review') AND seq >= 1)),
    CHECK ((stage = 'instruction' AND role = 'instruction') OR (stage = 'result' AND role = 'execution')
        OR (stage IN ('result_review', 'instruction_review') AND role = 'review')),
    CHECK ((actor = 'ai' AND provider_id IS NOT NULL AND TRIM(provider_id) <> '')
        OR (actor = 'wait_unavailable' AND provider_id IS NOT NULL)
        OR (actor NOT IN ('ai', 'wait_unavailable') AND provider_id IS NULL)),
    CHECK (actor <> 'wait_unavailable' OR cause IS NOT NULL),
    CHECK ((actor <> 'person' OR stage IN ('instruction', 'result'))
        AND (actor <> 'no_review' OR stage IN ('result_review', 'instruction_review'))),
    CHECK ((role_value_kind IS NULL AND role_value_provider_id IS NULL)
        OR (role_value_kind IS NOT NULL AND role_value_kind = 'assigned'
            AND role_value_provider_id IS NOT NULL AND TRIM(role_value_provider_id) <> '')
        OR (role_value_kind IS NOT NULL AND role_value_kind = 'not_used' AND role_value_provider_id IS NULL)),
    CHECK ((plan_result_type IS NULL AND plan_instruction_type IS NULL)
        OR (plan_result_type IS NOT NULL AND stage IN ('instruction', 'result'))),
    CHECK (reused_doc_id IS NULL OR stage = 'instruction'),
    CHECK ((stage IN ('result_review', 'instruction_review') AND actor = 'ai' AND review_rounds IS NOT NULL
            AND (review_rounds >= 1 OR review_rounds = -1))
        OR (NOT (stage IN ('result_review', 'instruction_review') AND actor = 'ai')
            AND review_rounds IS NULL AND rework_provider_id IS NULL)),
    CHECK ((stage IN ('result_review', 'instruction_review') AND author IS NOT NULL AND basis_doc_id IS NOT NULL)
        OR (stage IN ('instruction', 'result') AND author IS NULL AND author_provider_id IS NULL AND basis_doc_id IS NULL)),
    CHECK (author_provider_id IS NULL OR (author IS NOT NULL AND author = 'ai')),
    CHECK ((basis_doc_id IS NULL AND basis_revision_no IS NULL AND basis_rejection_count IS NULL)
        OR (basis_doc_id IS NOT NULL AND basis_revision_no IS NOT NULL AND basis_rejection_count IS NOT NULL
            AND basis_rejection_count >= 0)),
    CHECK ((stage_state = 'failed' AND fail_cause IS NOT NULL) OR (stage_state <> 'failed' AND fail_cause IS NULL)),
    CHECK (verdict IS NULL OR stage IN ('result_review', 'instruction_review')),
    CHECK ((intent_kind IS NULL AND intent_exec_id IS NULL)
        OR (intent_kind IS NOT NULL AND intent_kind = 'execution'
            AND intent_exec_id IS NOT NULL AND TRIM(intent_exec_id) <> '')
        OR (intent_kind IS NOT NULL AND intent_kind = 'approval' AND intent_exec_id IS NULL))
);
--;;
CREATE TABLE graph_viewports (
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    user_id     TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    x           REAL NOT NULL,
    y           REAL NOT NULL,
    zoom        REAL NOT NULL CHECK (zoom > 0),
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (group_id, user_id)
);
--;;
CREATE TABLE group_ai_lease_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id            TEXT    NOT NULL UNIQUE,
    event_type          TEXT    NOT NULL,
    group_id            TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    project_id          TEXT,
    run_id              TEXT,
    token_id            TEXT,
    chain_id            TEXT,
    action_scope        TEXT,
    lease_generation    INTEGER,
    reason              TEXT,
    requested_snapshot  TEXT,
    blocking_snapshot   TEXT,
    detail              TEXT,
    created_at          TEXT    NOT NULL
);
--;;
CREATE TABLE group_ai_leases (
    group_id       TEXT PRIMARY KEY REFERENCES groups(group_id) ON DELETE CASCADE,
    project_id     TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    run_id         TEXT NOT NULL,
    chain_id       TEXT,
    token_id       TEXT,
    action_scope   TEXT NOT NULL,
    worker_identity TEXT,
    state          TEXT NOT NULL CHECK (state IN ('acquiring', 'active', 'releasing')),
    generation     INTEGER NOT NULL DEFAULT 1 CHECK (generation >= 1),
    acquired_at    TEXT NOT NULL,
    heartbeat_at   TEXT NOT NULL,
    expires_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
, edit_once_user_id TEXT NULL, edit_once_committed_at TEXT NULL, cancel_requested_at TEXT NULL);
--;;
CREATE TABLE group_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id    TEXT    NOT NULL REFERENCES groups(group_id),
    event_type  TEXT    NOT NULL,        -- group_disposed | group_closed
    reason      TEXT,                    -- normalized reason option value
    note        TEXT,                    -- rendered action note (label / time / detail)
    created_at  TEXT    NOT NULL
);
--;;
CREATE TABLE group_git_state (
    group_id            TEXT PRIMARY KEY,
    project_id          TEXT    NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    branch              TEXT    NOT NULL,
    worktree_registered INTEGER NOT NULL DEFAULT 0 CHECK (worktree_registered IN (0,1)),
    status              TEXT    NOT NULL DEFAULT 'none'
        CHECK (status IN ('none','awaiting_choice','merging','conflict','merged','pushed','waiting')),
    merge_id            INTEGER REFERENCES git_merge_session(merge_id) ON DELETE SET NULL,
    merge_commit        TEXT,
    created_at          TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL
, provision_error TEXT, provision_failed_at TEXT, last_cancel_block_reason TEXT, last_cancel_block_sub    TEXT, last_cancel_block_at     TEXT, initial_source_sync_at  TEXT, initial_source_sync_sha TEXT, final_approval_retry TEXT, work_base_sha         TEXT, work_base_sync_sha    TEXT, work_base_state       TEXT, work_base_evidence    TEXT, work_base_recorded_at TEXT, approval_freeze_job_id VARCHAR(30) NULL
    REFERENCES operation_job(job_id) ON DELETE SET NULL, approval_freeze_state VARCHAR(16) NULL
    CHECK (approval_freeze_state IS NULL OR approval_freeze_state IN ('freezing', 'publish_wait')), approval_freeze_at VARCHAR(25) NULL, touch_seq INTEGER NOT NULL DEFAULT 0);
--;;
CREATE TABLE group_work_base_sync_log (
    log_id       TEXT PRIMARY KEY,
    group_id     TEXT NOT NULL,
    project_id   TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('fork', 'reopen_fork', 'update', 'backfill', 'manual_confirm')),
    source_ref   TEXT NULL,
    source_sha   TEXT NULL,
    result_head  TEXT NULL,
    merge_id     INTEGER NULL,
    actor        TEXT NULL,
    evidence     TEXT NULL,
    created_at   TEXT NOT NULL
);
--;;
CREATE TABLE groups (
    group_id    TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(project_id),
    module      TEXT NOT NULL DEFAULT '__ALL__',
    parent_id   TEXT REFERENCES groups(group_id),
    title       TEXT NOT NULL,
    priority    TEXT,
    status      TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN (
                        'draft', 'in_progress', 'clarifying',
                        'approved', 'closed',
                        'OPEN', 'CLOSED', 'CANCELLED'
                    )),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    closed_at   TEXT
, deleted_at TEXT, work_base_ref TEXT, graph_execution_limit INTEGER NOT NULL DEFAULT 4 CHECK (graph_execution_limit > 0), archived_at TEXT NULL, archived_by TEXT NULL, archive_restored_at TEXT NULL);
--;;
CREATE TABLE "id_counter" (
    project_id    TEXT NOT NULL,
    module        TEXT NOT NULL DEFAULT '__ALL__',
    group_seq     TEXT NOT NULL DEFAULT '',
    sub_group_seq TEXT NOT NULL DEFAULT '',
    series        TEXT NOT NULL DEFAULT ''
                      CHECK (series IN ('', 'general', 'instruction', 'design', 'work', 'action')),
    type_code     TEXT NOT NULL DEFAULT '',
    last_seq      INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (project_id, module, group_seq, sub_group_seq, series, type_code)
);
--;;
CREATE TABLE legacy_admission_gate (
    project_id         TEXT PRIMARY KEY REFERENCES projects(project_id) ON DELETE CASCADE,
    legacy_holder      TEXT NULL,
    legacy_since       VARCHAR(25)  NULL,
    legacy_instance_id VARCHAR(37)  NULL REFERENCES server_instance(instance_id) ON DELETE RESTRICT,
    gate_version       INTEGER      NOT NULL DEFAULT 0,
    updated_at         VARCHAR(25)  NOT NULL
);
--;;
CREATE TABLE message_audio (
    audio_id VARCHAR(64) PRIMARY KEY,
    flow_id VARCHAR(200) NOT NULL,
    project_id VARCHAR(100) NOT NULL,
    uploaded_by VARCHAR(100) NOT NULL,
    sha256 VARCHAR(64) NOT NULL,
    size INTEGER NOT NULL,
    transcript TEXT NOT NULL,
    state VARCHAR(16) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    conversation_id VARCHAR(200),
    seq INTEGER
);
--;;
CREATE TABLE message_image_links (
    flow_id VARCHAR(200) NOT NULL,
    conversation_id VARCHAR(200) NOT NULL,
    seq INTEGER NOT NULL,
    image_id VARCHAR(64) NOT NULL UNIQUE,
    position INTEGER NOT NULL,
    PRIMARY KEY (conversation_id, seq, position)
);
--;;
CREATE TABLE message_images (
    image_id VARCHAR(64) PRIMARY KEY,
    flow_id VARCHAR(200) NOT NULL,
    project_id VARCHAR(100) NOT NULL,
    uploaded_by VARCHAR(100) NOT NULL,
    sha256 VARCHAR(64) NOT NULL,
    media_type VARCHAR(32) NOT NULL,
    size INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    file_path TEXT NOT NULL,
    state VARCHAR(16) NOT NULL CHECK (state IN ('temp', 'linked')),
    created_at VARCHAR(40) NOT NULL,
    linked_at VARCHAR(40)
);
--;;
CREATE TABLE migrations (filename TEXT PRIMARY KEY, applied_at DATETIME DEFAULT CURRENT_TIMESTAMP);
--;;
CREATE TABLE notification_seen (
    user_id       TEXT NOT NULL,
    project_id    TEXT NOT NULL
                      REFERENCES projects(project_id) ON DELETE CASCADE,
    last_seen_at  TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, project_id)
);
--;;
CREATE TABLE numbering_jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      TEXT    NOT NULL REFERENCES projects(project_id),
    requested_by    TEXT    NOT NULL REFERENCES users(user_id),
    target          TEXT    NOT NULL,
    from_width      INTEGER NOT NULL,
    to_width        INTEGER NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    affected_count  INTEGER,
    error_message   TEXT,
    created_at      TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at      TEXT,
    finished_at     TEXT
);
--;;
CREATE TABLE "operation_job" (
    job_id              VARCHAR(30)  NOT NULL PRIMARY KEY,
    kind                VARCHAR(32)  NOT NULL CHECK (kind IN ('final_approval_publish', 'branch_merge_publish', 'worktree_provision', 'worktree_cleanup', 'base_publish', 'archive_preserve', 'archive_restore', 'archive_purge', 'project_provision', 'gate_publish', 'gate_cleanup', 'git_execution')),
    project_id          TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    group_id            TEXT NULL,
    target_key          TEXT NULL,
    request_key         TEXT NOT NULL,
    request_key_hash    CHAR(64)     NOT NULL,
    request_fingerprint CHAR(64)     NOT NULL,
    has_freeze_phase    INTEGER      NOT NULL DEFAULT 0 CHECK (has_freeze_phase IN (0, 1)),
    status              VARCHAR(20)  NOT NULL CHECK (status IN ('freezing', 'freeze_wait', 'pending', 'running', 'blocked', 'retry_wait', 'recovery_required', 'succeeded', 'failed', 'cancelled')),
    phase               VARCHAR(40)  NULL,
    payload             TEXT NULL,
    evidence            TEXT NULL,
    freeze_record       TEXT NULL,
    freeze_completed    INTEGER      NOT NULL DEFAULT 0 CHECK (freeze_completed IN (0, 1)),
    frozen_sha          VARCHAR(64)  NULL,
    frozen_tree         VARCHAR(64)  NULL,
    pin_ref             VARCHAR(80)  NULL,
    attempt_count       INTEGER      NOT NULL DEFAULT 0,
    available_at        VARCHAR(25)  NOT NULL,
    lease_owner         VARCHAR(37)  NULL REFERENCES server_instance(instance_id) ON DELETE RESTRICT,
    lease_token         VARCHAR(35)  NULL,
    lease_until         VARCHAR(25)  NULL,
    claimed_from        VARCHAR(20)  NULL,
    blocked_domain      VARCHAR(1)   NULL CHECK (blocked_domain IS NULL OR blocked_domain IN ('P', 'G', 'W', 'B', 'R', 'M')),
    blocked_lock_key    VARCHAR(66)  NULL,
    blocked_holder      VARCHAR(120) NULL,
    blocked_operation   VARCHAR(32)  NULL,
    wait_started_at     VARCHAR(25)  NULL,
    last_error_code     VARCHAR(64)  NULL,
    retryable           INTEGER      NULL CHECK (retryable IS NULL OR retryable IN (0, 1)),
    cancel_requested    INTEGER      NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
    release_intent      TEXT NULL,
    reconcile_claimed   INTEGER      NOT NULL DEFAULT 0 CHECK (reconcile_claimed IN (0, 1)),
    reconcile_reason    VARCHAR(20)  NULL CHECK (reconcile_reason IS NULL OR reconcile_reason IN ('lease_expired', 'owner_dead')),
    recovery_since      VARCHAR(25)  NULL,
    phase_note          VARCHAR(40)  NULL,
    requested_by        TEXT NULL,
    result              TEXT NULL,
    created_at          VARCHAR(25)  NOT NULL,
    updated_at          VARCHAR(25)  NOT NULL,
    finished_at         VARCHAR(25)  NULL,
    touch_seq           INTEGER      NOT NULL DEFAULT 0,
    CHECK (freeze_completed = 0 OR (frozen_sha IS NOT NULL AND frozen_tree IS NOT NULL AND pin_ref IS NOT NULL))
);
--;;
CREATE TABLE permissions (
    permission_id   TEXT PRIMARY KEY,
    permission_name TEXT NOT NULL UNIQUE,
    description     TEXT,
    created_at      TEXT NOT NULL
);
--;;
CREATE TABLE permissions_legacy_0090 (
    permission_id TEXT NOT NULL PRIMARY KEY
);
--;;
CREATE TABLE project_ai_leases (
  project_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL CHECK (state IN ('acquiring','active')),
  acquired_at TEXT NOT NULL,
  heartbeat_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
--;;
CREATE TABLE project_attachment_request_settings (
    project_id      TEXT PRIMARY KEY REFERENCES projects(project_id) ON DELETE CASCADE,
    settings_json   TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    updated_by      TEXT
);
--;;
CREATE TABLE project_git_config (
    project_id              TEXT PRIMARY KEY REFERENCES projects(project_id) ON DELETE CASCADE,
    repo_url                TEXT    NOT NULL,
    provider                TEXT    NOT NULL DEFAULT 'generic'
        CHECK (provider IN ('github','gitlab','gitea','gitbucket','generic')),
    username                TEXT,
    secret_enc              TEXT,
    base_branch             TEXT    NOT NULL DEFAULT 'main',
    default_finalize_action TEXT    NOT NULL DEFAULT 'wait'
        CHECK (default_finalize_action IN ('merge','push','wait')),
    enabled                 INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0,1)),
    created_at              TEXT    NOT NULL,
    updated_at              TEXT    NOT NULL
, translate_url  TEXT, author_name  TEXT, author_email TEXT, tr_scope_stage TEXT DEFAULT 'observe', default_merge_target TEXT);
--;;
CREATE TABLE project_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project     TEXT    NOT NULL
                    REFERENCES projects(project_id) ON DELETE CASCADE,
    doc_type    TEXT    NOT NULL,                       -- document-type code or '*' ([All])
    message     TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT    NOT NULL DEFAULT (datetime('now'))
, message_usage VARCHAR(16) NOT NULL DEFAULT 'document', title VARCHAR(12) NOT NULL DEFAULT '', kind VARCHAR(16) NOT NULL DEFAULT 'once', sort_order INTEGER NOT NULL DEFAULT 0);
--;;
CREATE TABLE project_modules (
    module_id   TEXT PRIMARY KEY,              -- "{project_id}:{name}"
    project_id  TEXT NOT NULL REFERENCES projects(project_id),
    name        TEXT NOT NULL,                 -- Slug (matches the groups.module column value)
    title       TEXT,                          -- Display name (same as name when unspecified)
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL, archived_at TEXT, archived_by TEXT,
    UNIQUE (project_id, name)
);
--;;
CREATE TABLE project_settings (
    project_id          TEXT PRIMARY KEY REFERENCES projects(project_id) ON DELETE CASCADE,
    group_structure     INTEGER NOT NULL DEFAULT 2
                            CHECK (group_structure IN (1, 2, 3, 4)),
    digits_group        INTEGER NOT NULL DEFAULT 4,
    digits_sub_group    INTEGER NOT NULL DEFAULT 3,
    digits_type         INTEGER NOT NULL DEFAULT 4,
    storage_root_override TEXT,
    updated_at          TEXT NOT NULL
, branch TEXT NOT NULL DEFAULT 'main', source_mode_override TEXT, ai_mode TEXT, ai_default_provider_id TEXT, tr_self_check_enabled INTEGER NOT NULL DEFAULT 0
CHECK (tr_self_check_enabled IN (0, 1)));
--;;
CREATE TABLE "project_test_commands" (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    command TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'manual' CHECK (origin IN ('manual', 'auto', 'tr2')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suppressed')),
    last_success_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    verified_os TEXT,
    UNIQUE(project, command)
);
--;;
CREATE TABLE projects (
    project_id   TEXT PRIMARY KEY,
    project_name TEXT NOT NULL,
    description  TEXT,
    is_active    INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
, color TEXT, source_path TEXT, workspace_id TEXT REFERENCES workspaces(workspace_id));
--;;
CREATE TABLE question_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    -- FK to the questions table (auto-deleted when the Q is deleted)

    seq         INTEGER NOT NULL,
    -- Question order within the Q (1-based)

    body        TEXT    NOT NULL,
    -- Question body (Markdown)

    answer_count INTEGER NOT NULL DEFAULT 0,
    -- Number of answers for this question (0 = unanswered, for quick filtering)

    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')), title TEXT, asker_kind TEXT NOT NULL DEFAULT 'human'
    CHECK (asker_kind IN ('human','ai')), options TEXT NOT NULL DEFAULT '[]', asker_ai_run_id TEXT NULL, asker_actual_provider_id TEXT NULL, asker_actual_provider_name TEXT NULL, responder_state TEXT NULL, responder_run_id TEXT NULL, responder_requested_provider_id TEXT NULL, responder_provider_source TEXT NULL, responder_error_code TEXT NULL, responder_error_message TEXT NULL, responder_attempts INTEGER NOT NULL DEFAULT 0, responder_updated_at TEXT NULL,

    UNIQUE (question_id, seq)
);
--;;
CREATE TABLE question_loop_waits (
    wait_id TEXT NOT NULL PRIMARY KEY,
    group_id TEXT NOT NULL,
    doc_ref TEXT NOT NULL,
    loop_run_id TEXT NOT NULL,
    graph_exec_id TEXT,
    graph_attempt_id TEXT,
    graph_run_id TEXT,
    node_key TEXT,
    assignment_stage TEXT,
    assignment_seq INTEGER,
    asked_hop_kind TEXT NOT NULL CHECK (asked_hop_kind IN ('review', 'rework')),
    asker_inv_id TEXT,
    asked_round_no INTEGER NOT NULL,
    hop_outcome TEXT CHECK (hop_outcome IS NULL OR hop_outcome IN ('succeeded', 'failed')),
    resume_stage TEXT NOT NULL CHECK (resume_stage IN ('review', 'rework')),
    resume_round_no INTEGER NOT NULL,
    resume_attempts_used INTEGER NOT NULL DEFAULT 0,
    question_item_ids TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('waiting', 'resuming', 'resumed', 'cancelled')),
    waited_at TEXT NOT NULL,
    answered_at TEXT,
    resume_requested_at TEXT,
    resume_exec_id TEXT,
    resumed_at TEXT,
    resumed_run_id TEXT,
    ended_at TEXT,
    end_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE question_search_audits (
    precheck_id VARCHAR(80) PRIMARY KEY,
    doc_id VARCHAR(255) NOT NULL,
    project_id VARCHAR(255) NOT NULL,
    asker_run_id VARCHAR(255),
    invocation_id VARCHAR(255),
    fingerprint VARCHAR(64) NOT NULL,
    query_text TEXT NOT NULL,
    algorithm_version VARCHAR(80) NOT NULL,
    status VARCHAR(40) NOT NULL,
    found_count INTEGER,
    returned_count INTEGER NOT NULL,
    candidate_answer_ids TEXT NOT NULL,
    reused_answer_id INTEGER,
    rejection_reason TEXT,
    added_item_ids TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL
);
--;;
CREATE TABLE questions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    q_id        TEXT    NOT NULL UNIQUE,
    -- Numbering format: Q0001, Q0002, ...

    project_id  TEXT    REFERENCES projects(project_id) ON DELETE SET NULL,
    -- For project-specific Q lookups (NULL = global)

    title       TEXT    NOT NULL,
    -- Overall Q title/summary

    created_by  TEXT    NOT NULL REFERENCES users(user_id),
    -- Worker who registered the question

    pm_id       TEXT    REFERENCES users(user_id),
    -- Assigned PM (NULL = unassigned)

    related_doc TEXT,
    -- Related document ID (T/D/P, etc., informational only)

    status      TEXT    NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'done')),
    -- pending: at least one unanswered question exists, done: all questions answered

    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
, doc_id TEXT
    REFERENCES documents(doc_id) ON DELETE CASCADE);
--;;
CREATE TABLE rbac_change_audit (
    change_id VARCHAR(32) NOT NULL PRIMARY KEY,
    actor_id VARCHAR(255),
    operation VARCHAR(80) NOT NULL,
    target_id VARCHAR(512) NOT NULL,
    changed_at VARCHAR(64) NOT NULL
);
--;;
CREATE TABLE rbac_migrations (
    migration_id TEXT NOT NULL PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
    attempt INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NULL,
    finished_at TEXT NULL,
    before_digest TEXT NULL,
    after_digest TEXT NULL,
    summary TEXT NULL,
    diff TEXT NULL,
    error TEXT NULL,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE rbac_state (
    state_key TEXT NOT NULL PRIMARY KEY,
    global_version INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE refresh_tokens (
    jti         TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    issued_at   TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    revoked_at  TEXT,
    replaced_by TEXT REFERENCES refresh_tokens(jti)
, session_id TEXT REFERENCES auth_sessions(session_id) ON DELETE SET NULL);
--;;
CREATE TABLE register_context_failures (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at           TEXT    NOT NULL,
    run_id                TEXT    NOT NULL REFERENCES ai_invoke_runs(run_id) ON DELETE CASCADE,
    correlation_id        TEXT    NOT NULL,
    -- 'legacy_unclassified' is the honest label for a backfilled register_errors element
    -- that never carried axis information. Inventing an axis for it would fabricate the
    -- one fact this table exists to record.
    boundary              TEXT    NOT NULL CHECK (boundary IN ('register_dispatch', 'inbox', 'legacy_unclassified')),
    action_scope_run      TEXT,
    action_scope_token    TEXT,
    action_scope_request  TEXT,
    project_run           TEXT    NOT NULL,
    project_token         TEXT,
    group_run             TEXT    NOT NULL,
    group_token_db        TEXT,
    group_token_resolved  TEXT,
    doc_ref_run           TEXT    NOT NULL,
    doc_ref_token         TEXT,
    prev_doc_id_request   TEXT,
    target_doc_id_request TEXT,
    ai_run_id             TEXT,
    axis_first_mismatch   TEXT    CHECK (axis_first_mismatch IS NULL OR axis_first_mismatch IN ('action', 'project', 'group', 'doc')),
    axes_all_mismatches   TEXT,
    token_id_hash         TEXT,
    expected_fingerprint  TEXT,
    actual_fingerprint    TEXT,
    binding_relaxed       INTEGER NOT NULL DEFAULT 0 CHECK (binding_relaxed IN (0, 1)),
    relaxed_axis          TEXT,
    status                INTEGER,
    code                  TEXT,
    reason                TEXT,
    turn                  INTEGER,
    notes                 TEXT,
    CONSTRAINT uq_rcf_correlation_boundary UNIQUE (correlation_id, boundary),
    CONSTRAINT ck_rcf_axis_pair CHECK ((axis_first_mismatch IS NULL) = (axes_all_mismatches IS NULL)),
    -- A row written by a live boundary must be fully classified; only the legacy label may
    -- leave the axis columns empty. This is what enforces "new writes carry all four axes".
    CONSTRAINT ck_rcf_live_rows_are_classified CHECK (
        boundary = 'legacy_unclassified' OR (
            axis_first_mismatch IS NOT NULL
            AND action_scope_run IS NOT NULL AND action_scope_token IS NOT NULL
            AND project_token IS NOT NULL AND group_token_resolved IS NOT NULL
            AND doc_ref_token IS NOT NULL
        )
    ),
    -- Stated as two NULL-free equivalences on purpose. The obvious spelling
    --   CHECK (binding_relaxed = 0 OR relaxed_axis = 'doc')
    -- evaluates to NULL for (1, NULL) and SQL treats a NULL CHECK as satisfied, so the one
    -- row it exists to stop -- relaxed with no axis recorded -- went straight in. Measured
    -- on the live PostgreSQL (T0018 rollback run), not reasoned about.
    CONSTRAINT ck_rcf_relaxed_requires_axis CHECK ((binding_relaxed = 1) = (relaxed_axis IS NOT NULL)),
    CONSTRAINT ck_rcf_relaxed_axis_requires_flag CHECK (relaxed_axis IS NULL OR relaxed_axis = 'doc')
);
--;;
CREATE TABLE remote_tool_grant (
  grant_id      TEXT PRIMARY KEY,
  token_hash    TEXT NOT NULL UNIQUE,
  project       TEXT NOT NULL,
  module        TEXT NOT NULL,
  report_doc_id TEXT,
  session_id    TEXT,
  status        TEXT NOT NULL DEFAULT 'active'
                  CHECK (status IN ('active', 'revoked', 'expired')),
  issued_at     TEXT NOT NULL,
  expires_at    TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
, group_id TEXT);
--;;
CREATE TABLE remote_tool_grant_scope (
  grant_id TEXT NOT NULL
             REFERENCES remote_tool_grant(grant_id) ON DELETE CASCADE,
  scope    TEXT NOT NULL CHECK (scope IN ('read', 'write', 'grep', 'remove')),
  PRIMARY KEY (grant_id, scope)
);
--;;
CREATE TABLE remote_tool_op_log (
  log_id          INTEGER PRIMARY KEY AUTOINCREMENT,
  grant_id        TEXT NOT NULL
                    REFERENCES remote_tool_grant(grant_id) ON DELETE RESTRICT,
  op              TEXT NOT NULL
                    CHECK (op IN ('read', 'write', 'grep', 'glob', 'remove', 'patch', 'stat', 'move',
                                  'diff', 'log', 'show', 'merge_preview', 'resolve_base_dirty')),
  target_path     TEXT,
  target_pattern  TEXT,
  result          TEXT NOT NULL
                    CHECK (result IN ('success', 'denied', 'not_found',
                                      'conflict', 'too_large', 'error', 'unavailable')),
  error_code      TEXT
                    CHECK (error_code IS NULL OR error_code IN
                      ('forbidden', 'not_found', 'conflict',
                       'too_large', 'invalid_request', 'unavailable')),
  bytes_processed INTEGER CHECK (bytes_processed IS NULL OR bytes_processed >= 0),
  occurred_at     TEXT NOT NULL,
  created_at      TEXT NOT NULL,
  CHECK ((result =  'success' AND error_code IS NULL) OR
         (result <> 'success' AND error_code IS NOT NULL)),
  CHECK (result = 'success'
         OR (result = 'denied'      AND error_code = 'forbidden')
         OR (result = 'error'       AND error_code = 'invalid_request')
         OR (result = 'not_found'   AND error_code = 'not_found')
         OR (result = 'conflict'    AND error_code = 'conflict')
         OR (result = 'too_large'   AND error_code = 'too_large')
         OR (result = 'unavailable' AND error_code = 'unavailable'))
);
--;;
CREATE TABLE resource_lock (
    lock_key        VARCHAR(66)  NOT NULL PRIMARY KEY,
    domain          VARCHAR(1)   NOT NULL CHECK (domain IN ('P', 'G', 'W', 'B', 'R', 'M')),
    project_id      TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    group_id        TEXT NULL,
    target_key      TEXT NULL,
    holder_ctx_id   VARCHAR(120) NOT NULL,
    holder_kind     VARCHAR(32)  NOT NULL CHECK (holder_kind IN ('selfcheck', 'run_prepare', 'tr2_apply', 'source_mutation', 'tr_commit', 'time_machine', 'tr_conflict', 'approval_freeze', 'publish', 'worktree_provision', 'worktree_cleanup', 'base_mutation', 'branch_meta', 'branch_merge', 'archive', 'rerere', 'merge_resolve', 'review_action', 'project_provision', 'sweeper', 'legacy_bridge')),
    job_id          VARCHAR(30)  NULL REFERENCES operation_job(job_id) ON DELETE RESTRICT,
    instance_id     VARCHAR(37)  NOT NULL REFERENCES server_instance(instance_id) ON DELETE RESTRICT,
    lock_epoch      VARCHAR(27)  NOT NULL,
    hold_class      VARCHAR(5)   NOT NULL CHECK (hold_class IN ('short', 'long')),
    acquired_at     VARCHAR(25)  NOT NULL,
    heartbeat_until VARCHAR(25)  NULL,
    protected       INTEGER      NOT NULL DEFAULT 0 CHECK (protected IN (0, 1)),
    protect_reason  VARCHAR(40)  NULL,
    protected_at    VARCHAR(25)  NULL,
    exec_state      VARCHAR(8)   NULL CHECK (exec_state IS NULL OR exec_state IN ('spawning', 'running')),
    exec_pid        INTEGER      NULL,
    exec_started_at VARCHAR(25)  NULL,
    exec_seq        INTEGER      NOT NULL DEFAULT 0,
    CHECK (domain <> 'G' OR group_id IS NOT NULL),
    CHECK (domain <> 'W' OR target_key IS NOT NULL)
);
--;;
CREATE TABLE resource_reservation (
    lock_key          VARCHAR(66) NOT NULL PRIMARY KEY,
    job_id            VARCHAR(30) NULL REFERENCES operation_job(job_id) ON DELETE RESTRICT,
    first_reserved_at VARCHAR(25) NULL,
    reserved_at       VARCHAR(25) NULL,
    expires_at        VARCHAR(25) NULL,
    cooldown_until    VARCHAR(25) NULL
);
--;;
CREATE TABLE review_count_exclusions (
    exclusion_id TEXT NOT NULL PRIMARY KEY,
    review_id INTEGER NOT NULL,
    doc_ref TEXT NOT NULL,
    review_run_id TEXT,
    revision_no INTEGER,
    cause TEXT NOT NULL CHECK (cause IN ('question_wait')),
    wait_id TEXT NOT NULL,
    basis TEXT NOT NULL CHECK (basis IN ('asked_with_verdict', 'answer_contradicted')),
    question_item_ids TEXT NOT NULL,
    created_at TEXT NOT NULL
);
--;;
CREATE TABLE review_dry_run_receipts (
 receipt_id TEXT PRIMARY KEY,
 token_id TEXT NOT NULL REFERENCES tokens(token_id) ON DELETE CASCADE,
 project_id TEXT NOT NULL REFERENCES projects(project_id),
 group_id TEXT REFERENCES groups(group_id),
 doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
 revision_no INTEGER NOT NULL,
 action_scope TEXT NOT NULL CHECK (action_scope = 'review'),
 payload_identity TEXT NOT NULL,
 issued_at TEXT NOT NULL,
 expires_at TEXT NOT NULL,
 used_at TEXT,
 superseded_at TEXT,
 encoding_provenance TEXT,
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL
);
--;;
CREATE TABLE role_permissions (
    role_id       TEXT NOT NULL REFERENCES roles(role_id) ON DELETE CASCADE,
    permission_id TEXT NOT NULL REFERENCES permissions(permission_id) ON DELETE CASCADE,
    PRIMARY KEY (role_id, permission_id)
);
--;;
CREATE TABLE role_permissions_legacy_0090 (
    role_id TEXT NOT NULL,
    permission_id TEXT NOT NULL,
    PRIMARY KEY (role_id, permission_id)
);
--;;
CREATE TABLE roles (
    role_id     TEXT PRIMARY KEY,
    role_name   TEXT NOT NULL UNIQUE,
    description TEXT,
    is_system   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
--;;
CREATE TABLE server_instance (
    instance_id        VARCHAR(37)  NOT NULL PRIMARY KEY,
    node_key           TEXT NOT NULL,
    pid                INTEGER      NOT NULL,
    process_started_at VARCHAR(25)  NULL,
    started_at         VARCHAR(25)  NOT NULL,
    heartbeat_at       VARCHAR(25)  NOT NULL,
    status             VARCHAR(8)   NOT NULL DEFAULT 'alive' CHECK (status IN ('alive', 'stopped', 'dead')),
    stopped_at         VARCHAR(25)  NULL,
    touch_seq          INTEGER      NOT NULL DEFAULT 0
);
--;;
CREATE TABLE server_logs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    first_seen_at  TEXT    NOT NULL,
    last_seen_at   TEXT    NOT NULL,
    level          TEXT    NOT NULL,
    logger_name    TEXT    NOT NULL,
    location       TEXT    NOT NULL,
    func_name      TEXT,
    message        TEXT    NOT NULL,
    exc_type       TEXT,
    exc_text       TEXT,
    request_id     TEXT,
    source         TEXT    NOT NULL DEFAULT 'server',
    repeat_count   INTEGER NOT NULL DEFAULT 1 CHECK (repeat_count >= 1),
    fingerprint    TEXT    NOT NULL,
    extra_json     TEXT
);
--;;
CREATE TABLE snapshot_requests (
 snapshot_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, group_id TEXT NOT NULL,
 run_id TEXT NOT NULL, token_id TEXT NOT NULL, provider_id TEXT NOT NULL,
 reason TEXT NOT NULL, scope TEXT NOT NULL CHECK (scope IN ('single_file','selected_files','directory','whole_source')),
 requested_paths TEXT NOT NULL, purpose TEXT NOT NULL,
 source_kind TEXT NOT NULL DEFAULT 'current_worktree' CHECK (source_kind='current_worktree'),
 status TEXT NOT NULL DEFAULT 'requested' CHECK (status IN ('requested','approved','rejected','created','failed','deleted')),
 requested_at TEXT NOT NULL, approved_at TEXT NULL, approved_by TEXT NULL,
 rejected_at TEXT NULL, rejected_by TEXT NULL, source_revision TEXT NULL, source_fingerprint TEXT NULL
, created_at TEXT NULL, expires_at TEXT NULL, deleted_at TEXT NULL, stale INTEGER NOT NULL DEFAULT 0 CHECK (stale IN (0,1)), stale_detected_at TEXT NULL, cleanup_failed INTEGER NOT NULL DEFAULT 0 CHECK (cleanup_failed IN (0,1)), cleanup_attempts INTEGER NOT NULL DEFAULT 0, cleanup_last_error TEXT NULL, cleanup_next_at TEXT NULL, failure_code TEXT NULL, failure_reason TEXT NULL, copied_file_count INTEGER NULL, copied_byte_size INTEGER NULL, chain_id TEXT NULL, rejection_reason TEXT NULL, requested_provider_id TEXT NULL, actual_provider_name TEXT NULL, provider_source TEXT NULL, attempt_no INTEGER NULL, fallback_used INTEGER NULL);
--;;
CREATE TABLE snapshot_usages (
 usage_id TEXT PRIMARY KEY,
 snapshot_id TEXT NOT NULL,
 run_id TEXT NOT NULL,
 token_id TEXT NOT NULL,
 access_kind TEXT NOT NULL CHECK (access_kind IN ('access','execution')),
 operation TEXT NOT NULL,
 task_kind TEXT NULL,
 success INTEGER NOT NULL DEFAULT 1 CHECK (success IN (0,1)),
 stale_at_use INTEGER NOT NULL DEFAULT 0 CHECK (stale_at_use IN (0,1)),
 current_worktree_claim INTEGER NOT NULL DEFAULT 0 CHECK (current_worktree_claim IN (0,1)),
 detail TEXT NULL,
 used_at TEXT NOT NULL,
 document_id TEXT NULL
);
--;;
CREATE TABLE sub_groups (
    sub_group_id TEXT PRIMARY KEY,
    group_id     TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    title        TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'OPEN'
                     CHECK (status IN ('OPEN', 'CLOSED')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
--;;
CREATE TABLE system_paths (
  path_id TEXT PRIMARY KEY,
  dir TEXT NOT NULL UNIQUE,
  position INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
--;;
CREATE TABLE system_settings (
    setting_key   TEXT PRIMARY KEY,
    setting_value TEXT,
    value_type    TEXT NOT NULL DEFAULT 'string'
                      CHECK (value_type IN ('string', 'integer', 'boolean', 'json')),
    description   TEXT,
    updated_at    TEXT NOT NULL,
    updated_by    TEXT REFERENCES users(user_id)
);
--;;
CREATE TABLE system_settings_lock (
  lock_id TEXT PRIMARY KEY,
  updated_at TEXT NULL
);
--;;
CREATE TABLE team_members (
    team_id TEXT NOT NULL REFERENCES teams(team_id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    added_by TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (team_id, user_id)
);
--;;
CREATE TABLE team_project_roles (
    team_id TEXT NOT NULL REFERENCES teams(team_id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    role_id TEXT NOT NULL REFERENCES roles(role_id) ON DELETE CASCADE,
    granted_by TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    granted_at TEXT NOT NULL,
    PRIMARY KEY (team_id, project_id)
);
--;;
CREATE TABLE "teams" (
    team_id TEXT NOT NULL PRIMARY KEY,
    name TEXT NOT NULL,
    created_by TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);
--;;
CREATE TABLE test_case_evidence (
    evidence_id      TEXT    PRIMARY KEY,
    scenario_id      TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    case_id          TEXT    NOT NULL REFERENCES test_cases(case_id),
    exec_id          TEXT    REFERENCES test_case_runs(exec_id),
    link_state       TEXT    NOT NULL CHECK (link_state IN ('bound', 'unbound')),
    attachment_id    INTEGER NOT NULL,
    kind             TEXT    NOT NULL CHECK (kind IN ('input', 'log', 'output', 'screenshot', 'file', 'url', 'manual_note')),
    content_sha256   TEXT,
    created_by_kind  TEXT    NOT NULL CHECK (created_by_kind IN ('server', 'ai', 'human', 'external')),
    legacy_tag       TEXT,
    state            TEXT    NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'delete_requested', 'deleted')),
    created_by       TEXT,
    created_at       TEXT    NOT NULL,
    CHECK ((link_state = 'bound') = (exec_id IS NOT NULL))
);
--;;
CREATE TABLE test_case_remarks (
    remark_id VARCHAR(64) PRIMARY KEY,
    doc_id VARCHAR(191) NOT NULL,
    case_id VARCHAR(191) NOT NULL,
    author_kind VARCHAR(16) NOT NULL,
    author_name VARCHAR(200) NOT NULL DEFAULT '',
    phase VARCHAR(16) NOT NULL,
    state VARCHAR(16) NOT NULL DEFAULT 'open',
    body TEXT NOT NULL,
    ai_reply TEXT NULL,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL,
    resolved_at VARCHAR(64) NULL
, scenario_id TEXT, scenario_case_id TEXT);
--;;
CREATE TABLE test_case_reviews (
    review_id           TEXT    PRIMARY KEY,
    case_id             TEXT    NOT NULL REFERENCES test_cases(case_id),
    scenario_id         TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    exec_id             TEXT    REFERENCES test_case_runs(exec_id),
    definition_version  INTEGER NOT NULL CHECK (definition_version >= 1),
    verdict             TEXT    NOT NULL CHECK (verdict IN ('pass', 'fail')),
    note                TEXT,
    reviewer_kind       TEXT    NOT NULL CHECK (reviewer_kind IN ('ai', 'human')),
    reviewer_name       TEXT,
    review_round_ref    TEXT,
    legacy_record       TEXT,
    created_at          TEXT    NOT NULL
);
--;;
CREATE TABLE test_case_runs (
    exec_id             TEXT    PRIMARY KEY,
    case_id             TEXT    NOT NULL REFERENCES test_cases(case_id),
    scenario_id         TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    definition_version  INTEGER NOT NULL CHECK (definition_version >= 1),
    attempt_id          TEXT,
    actor_kind          TEXT    NOT NULL CHECK (actor_kind IN ('ai', 'human', 'server', 'external')),
    actor_name          TEXT,
    state               TEXT    NOT NULL CHECK (state IN ('running', 'done', 'broken', 'skipped', 'cancelled')),
    outcome             TEXT    CHECK (outcome IN ('pass', 'fail')),
    broken_reason       TEXT,
    skip_reason         TEXT,
    actual              TEXT,
    exit_code           INTEGER,
    duration_ms         INTEGER,
    output_tail         TEXT,
    source_commit       TEXT,
    source_dirty        INTEGER CHECK (source_dirty IN (0, 1)),
    basis_id            TEXT,
    basis_detail        TEXT,
    engine_job_id       TEXT,
    legacy_record       TEXT,
    idempotency_key     TEXT,
    started_at          TEXT    NOT NULL,
    finished_at         TEXT, actor_ref TEXT,
    CHECK ((state = 'done') = (outcome IS NOT NULL))
);
--;;
CREATE TABLE test_case_versions (
    case_id             TEXT    NOT NULL REFERENCES test_cases(case_id),
    definition_version  INTEGER NOT NULL CHECK (definition_version >= 1),
    title               TEXT    NOT NULL DEFAULT '',
    required            INTEGER NOT NULL DEFAULT 1 CHECK (required IN (0, 1)),
    content             TEXT,
    case_procedure      TEXT,
    expected            TEXT,
    check_method        TEXT    NOT NULL CHECK (check_method IN ('code', 'manual')),
    checker             TEXT    CHECK (checker IN ('ai', 'human', 'external')),
    run_command         TEXT,
    run_cwd             TEXT,
    automation_ref      TEXT,
    timeout_sec         INTEGER,
    input               TEXT,
    check_points        TEXT,
    test_assets         TEXT,
    changed_by          TEXT,
    changed_at          TEXT    NOT NULL,
    change_note         TEXT,
    source_revision     TEXT,
    restored            INTEGER NOT NULL DEFAULT 1 CHECK (restored IN (0, 1)),
    PRIMARY KEY (case_id, definition_version)
);
--;;
CREATE TABLE test_cases (
    case_id             TEXT    PRIMARY KEY,
    scenario_id         TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    case_label          TEXT    NOT NULL,
    order_no            INTEGER NOT NULL DEFAULT 0,
    title               TEXT    NOT NULL DEFAULT '',
    category            TEXT,
    content             TEXT,
    case_procedure      TEXT,
    expected            TEXT,
    check_method        TEXT    NOT NULL CHECK (check_method IN ('code', 'manual')),
    checker             TEXT    CHECK (checker IN ('ai', 'human', 'external')),
    run_command         TEXT,
    run_cwd             TEXT,
    automation_ref      TEXT,
    timeout_sec         INTEGER,
    input               TEXT,
    check_points        TEXT,
    test_assets         TEXT,
    required            INTEGER NOT NULL DEFAULT 1 CHECK (required IN (0, 1)),
    definition_version  INTEGER NOT NULL DEFAULT 1 CHECK (definition_version >= 1),
    state               TEXT    NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'removed')),
    removed_at          TEXT,
    removed_by          TEXT,
    created_by          TEXT,
    created_at          TEXT    NOT NULL,
    updated_by          TEXT,
    updated_at          TEXT    NOT NULL
);
--;;
CREATE TABLE "test_run_cases" (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       TEXT    NOT NULL REFERENCES test_runs(run_id) ON DELETE CASCADE,
    kind         TEXT    NOT NULL DEFAULT 'case'
                         CHECK (kind IN ('case','setup','service','wait','teardown')),
    case_no      TEXT    NOT NULL,
    case_title   TEXT    NOT NULL,
    cmd          TEXT    NOT NULL,
    expect       TEXT    NOT NULL,
    result       TEXT    CHECK (result IN ('pass','fail','timeout')),
    exit_code    INTEGER,
    duration_ms  INTEGER,
    output_tail  TEXT,
    finished_at  TEXT, assert_mode TEXT, actual TEXT, comparison_result TEXT, case_status TEXT, case_meta TEXT,
    UNIQUE(run_id, case_no)
);
--;;
CREATE TABLE "test_runs" (
    run_id       TEXT PRIMARY KEY,
    doc_id       TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    revision_no  INTEGER NOT NULL,
    status       TEXT    NOT NULL
                     CHECK (status IN ('running','passed','failed','cancelling','cancelled')),
    triggered_via TEXT   NOT NULL CHECK (triggered_via IN ('ui','token','chat')),
    runner_id    TEXT    NOT NULL,
    case_total   INTEGER NOT NULL DEFAULT 0,
    case_passed  INTEGER NOT NULL DEFAULT 0,
    case_failed  INTEGER NOT NULL DEFAULT 0,
    error        TEXT,
    picked_at    TEXT,
    started_at   TEXT,
    finished_at  TEXT,
    port         INTEGER,
    tsr_doc_id   TEXT REFERENCES documents(doc_id) ON DELETE SET NULL,
    created_at   TEXT    NOT NULL,
    source_root  TEXT,
    source_root_kind TEXT,
    locale       TEXT,
    failure_origin TEXT,
    failure_origin_reviewer_id TEXT,
    failure_origin_findings TEXT,
    failure_origin_comment TEXT,
    failure_origin_reviewed_at TEXT,
    failure_origin_ai_run_id TEXT,
    failure_origin_actual_provider_id TEXT,
    failure_origin_actual_provider_name TEXT,
    contract_version INTEGER,
    overall      TEXT,
    result_meta  TEXT
);
--;;
CREATE TABLE "test_scenario_approvals" (
    snapshot_id    TEXT    PRIMARY KEY,
    scenario_id    TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    change_seq     INTEGER NOT NULL CHECK (change_seq >= 0),
    approval_kind  TEXT    NOT NULL CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review',
                                                             'human', 'migrated')),
    cases          TEXT    NOT NULL,
    approved_by    TEXT,
    approved_at    TEXT    NOT NULL
);
--;;
CREATE TABLE test_scenario_requests (
    scenario_id      TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    operation        TEXT    NOT NULL CHECK (operation IN ('cases', 'runs', 'result', 'evidence')),
    idempotency_key  TEXT    NOT NULL,
    request_sha256   TEXT    NOT NULL,
    result           TEXT,
    created_at       TEXT    NOT NULL,
    PRIMARY KEY (scenario_id, operation, idempotency_key)
);
--;;
CREATE TABLE test_scenarios (
    scenario_id           TEXT    PRIMARY KEY,
    flow_id               TEXT    NOT NULL,
    node_key              TEXT    NOT NULL,
    anchor_doc_id         TEXT    NOT NULL,
    title                 TEXT    NOT NULL DEFAULT '',
    created_via           TEXT    NOT NULL CHECK (created_via IN ('card_cycle', 'human', 'migration')),
    change_seq            INTEGER NOT NULL DEFAULT 0 CHECK (change_seq >= 0),
    approved_snapshot_id  TEXT,
    migrated_from         TEXT,
    created_at            TEXT    NOT NULL,
    updated_at            TEXT    NOT NULL
);
--;;
CREATE TABLE token_blacklist (
    jti         TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    revoked_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
--;;
CREATE TABLE tokens (
 token_id TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, pepper_id TEXT NOT NULL,
 project TEXT NOT NULL REFERENCES projects(project_id), group_id TEXT REFERENCES groups(group_id), doc_ref TEXT,
 action_scope TEXT NOT NULL CHECK (action_scope IN ('new','edit','workflow_decide','review','test_run','workflow_sequence_edit','resolve_conflict','chat','failure_origin_review','resolve_base_dirty')),
 issued_to TEXT NOT NULL REFERENCES users(user_id), created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
 consumed_at TEXT, revoked_at TEXT, scratch_dir TEXT, dry_run_count INTEGER NOT NULL DEFAULT 0,
 continuation_target_seq INTEGER, continuation_review_mode INTEGER NOT NULL DEFAULT 0, continuation_locale TEXT,
 merge_id INTEGER, continuation_instruction_mode TEXT, provider_id TEXT REFERENCES ai_providers(provider_id) ON DELETE SET NULL,
 ai_run_id TEXT, continuation_auto_approve_item_seqs TEXT, revoke_claim TEXT,
 failure_origin_target_run_id TEXT, failure_origin_before_marker TEXT,
 source_access TEXT CHECK (source_access IN ('read','read_write'))
, command_access TEXT CHECK (command_access IN ('execute')), client_device TEXT NULL);
--;;
CREATE TABLE tr2_approval_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id TEXT NOT NULL UNIQUE,
    request_key TEXT UNIQUE,
    tr2_doc_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    document_revision INTEGER NOT NULL,
    document_etag TEXT,
    approval_round INTEGER NOT NULL,
    actor_user_id TEXT NOT NULL,
    spec_fingerprint TEXT NOT NULL,
    baseline_fingerprint TEXT NOT NULL,
    live_fingerprint TEXT,
    state TEXT NOT NULL CHECK (state IN ('in_progress','succeeded','failed','recovery_required')),
    phase TEXT NOT NULL,
    result_code TEXT,
    error_code TEXT,
    error_detail TEXT,
    precheck_json TEXT,
    apply_json TEXT,
    validation_json TEXT,
    commit_json TEXT,
    ledger_json TEXT,
    backup_bundle_id TEXT,
    pre_apply_head_sha TEXT,
    commit_sha TEXT,
    ledger_row_id INTEGER REFERENCES tr_commit_ledger(id) ON DELETE SET NULL,
    started_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    finished_at TEXT,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE tr_commit_ledger (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id           TEXT    NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    doc_id             TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    state              TEXT    NOT NULL DEFAULT 'no_commit'
        CHECK (state IN ('no_commit','live','canceled')),
    commit_sha         TEXT,
    commit_subject     TEXT,
    skip_reason        TEXT
        CHECK (skip_reason IS NULL OR skip_reason IN
            ('no_changes','artifacts_only','git_inactive','no_worktree','git_busy','commit_failed')),
    cancel_commit      TEXT,
    cancel_reason      TEXT CHECK (cancel_reason IS NULL OR cancel_reason = 'empty_revert'),
    canceled_at        TEXT,
    cancel_attempt_log TEXT NOT NULL DEFAULT '[]',
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL, restored_from_id INTEGER, reopened_terminal_at TEXT, attempt_id TEXT NULL, node_key TEXT NULL,
    CHECK ((commit_sha IS NULL) = (state = 'no_commit')),
    CHECK (skip_reason    IS NULL OR state = 'no_commit'),
    CHECK (cancel_commit  IS NULL OR state = 'canceled'),
    CHECK (cancel_reason  IS NULL OR state = 'canceled'),
    CHECK (canceled_at    IS NULL OR state = 'canceled')
);
--;;
CREATE TABLE tr_history_recovery (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recovery_id TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('reapply')),
    source_ledger_row_id INTEGER NOT NULL,
    phase TEXT NOT NULL CHECK (phase IN ('prepared','git_applied','recovery_required','resolved')),
    pre_git_head_sha TEXT,
    git_commit_sha TEXT,
    resolution TEXT CHECK (resolution IS NULL OR resolution IN ('ledger_completed','compensated')),
    error_detail TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE tr_self_check_anchor_tokens (
    token_id TEXT PRIMARY KEY,
    anchor_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);
--;;
CREATE TABLE tr_self_check_anchors (
    anchor_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    prev_doc_ref TEXT NULL,
    open_key TEXT NULL UNIQUE CHECK (open_key IS NULL OR (length(open_key) = 64 AND open_key NOT GLOB '*[^0-9a-f]*')),
    tr_doc_id TEXT NULL UNIQUE,
    state TEXT NOT NULL CHECK (state IN ('recorded', 'none')),
    base_commit TEXT NULL,
    reason TEXT NULL,
    first_token_id TEXT NULL,
    created_at TEXT NOT NULL,
    linked_at TEXT NULL,
    CHECK ((state = 'recorded' AND base_commit IS NOT NULL) OR (state = 'none' AND base_commit IS NULL))
);
--;;
CREATE TABLE tr_self_check_capacity_lock (
    lock_id TEXT PRIMARY KEY,
    updated_at TEXT NULL
);
--;;
CREATE TABLE tr_self_check_owner_scopes (
    scope_id TEXT PRIMARY KEY,
    ai_run_id TEXT NOT NULL,
    hop_id TEXT NOT NULL,
    provider_attempt_id TEXT NOT NULL,
    owner_token_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    closed_at TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    close_reason TEXT
);
--;;
CREATE TABLE tr_self_check_run_progress (
    self_check_run_id TEXT PRIMARY KEY,
    scope_id TEXT NOT NULL,
    ai_run_id TEXT NOT NULL,
    hop_id TEXT NOT NULL,
    provider_attempt_id TEXT NOT NULL,
    owner_token_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    progress_seq BIGINT NOT NULL DEFAULT 1,
    output_bytes BIGINT NOT NULL DEFAULT 0,
    state_rank INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    event_kind TEXT NOT NULL DEFAULT 'created',
    progress_at TEXT NOT NULL,
    FOREIGN KEY (self_check_run_id) REFERENCES tr_self_check_runs(self_check_run_id) ON DELETE CASCADE
);
--;;
CREATE TABLE "tr_self_check_runs" (
    self_check_run_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    group_id TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    tr_doc_id TEXT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    owner_token_id TEXT NULL,
    draft_doc_ref TEXT NULL,
    linked_at TEXT NULL,
    requested_by TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    policy_version TEXT NOT NULL,
    program TEXT NOT NULL,
    args_json TEXT NOT NULL,
    resolved_executable_path TEXT NOT NULL,
    resolved_executable_name TEXT NOT NULL,
    executable_origin TEXT NOT NULL,
    cwd_relative TEXT NOT NULL,
    timeout_seconds INTEGER NOT NULL CHECK (timeout_seconds > 0),
    env_keys_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'pending', 'running', 'completed', 'failed', 'cancelled')),
    active_key TEXT NULL UNIQUE CHECK (active_key IS NULL OR (length(active_key) = 64 AND active_key NOT GLOB '*[^0-9a-f]*')),
    exit_code INTEGER NULL,
    timed_out INTEGER NOT NULL DEFAULT 0 CHECK (timed_out IN (0, 1)),
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
    stdout_tail TEXT NULL,
    stderr_tail TEXT NULL,
    source_head_before TEXT NULL,
    source_head_after TEXT NULL,
    source_branch_before TEXT NULL,
    source_branch_after TEXT NULL,
    source_refs_hash_before TEXT NULL CHECK (source_refs_hash_before IS NULL OR (length(source_refs_hash_before) = 64 AND source_refs_hash_before NOT GLOB '*[^0-9a-f]*')),
    source_refs_hash_after TEXT NULL CHECK (source_refs_hash_after IS NULL OR (length(source_refs_hash_after) = 64 AND source_refs_hash_after NOT GLOB '*[^0-9a-f]*')),
    source_index_hash_before TEXT NULL CHECK (source_index_hash_before IS NULL OR (length(source_index_hash_before) = 64 AND source_index_hash_before NOT GLOB '*[^0-9a-f]*')),
    source_index_hash_after TEXT NULL CHECK (source_index_hash_after IS NULL OR (length(source_index_hash_after) = 64 AND source_index_hash_after NOT GLOB '*[^0-9a-f]*')),
    source_status_hash_before TEXT NULL CHECK (source_status_hash_before IS NULL OR (length(source_status_hash_before) = 64 AND source_status_hash_before NOT GLOB '*[^0-9a-f]*')),
    source_status_hash_after TEXT NULL CHECK (source_status_hash_after IS NULL OR (length(source_status_hash_after) = 64 AND source_status_hash_after NOT GLOB '*[^0-9a-f]*')),
    index_lock_before INTEGER NULL CHECK (index_lock_before IS NULL OR index_lock_before IN (0, 1)),
    index_lock_after INTEGER NULL CHECK (index_lock_after IS NULL OR index_lock_after IN (0, 1)),
    source_changed_during_run INTEGER NOT NULL DEFAULT 0 CHECK (source_changed_during_run IN (0, 1)),
    worktree_state_changed INTEGER NOT NULL DEFAULT 0 CHECK (worktree_state_changed IN (0, 1)),
    source_lock_holder TEXT NULL,
    process_owner_kind TEXT NULL,
    target_pid INTEGER NULL,
    target_start_identity TEXT NULL,
    supervisor_pid INTEGER NULL,
    supervisor_start_identity TEXT NULL,
    recovery_state TEXT NOT NULL DEFAULT 'none' CHECK (recovery_state IN ('none', 'recovering', 'incomplete', 'recovered')),
    recovery_reason TEXT NULL,
    error_code TEXT NULL,
    cleanup_pending INTEGER NOT NULL DEFAULT 0 CHECK (cleanup_pending IN (0, 1)),
    cleanup_error TEXT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT NULL,
    finished_at TEXT NULL,
    updated_at TEXT NOT NULL,
    owner_instance_id TEXT NULL,
    owner_marker TEXT NULL,
    attempt_id TEXT NULL,
    input_commit TEXT NULL,
    result_summary TEXT NULL,
    environment_evidence TEXT NULL,
    host_node_key TEXT NULL,
    cpu_reservation INTEGER NULL,
    cpu_share_requested INTEGER NULL,
    enqueued_at TEXT NULL,
    snapshot_path TEXT NULL,
    queue_key TEXT NULL,
    queue_lease_owner TEXT NULL,
    queue_lease_until TEXT NULL,
    queue_requeue_count INTEGER NOT NULL DEFAULT 0 CHECK (queue_requeue_count >= 0),
    queue_order TEXT NULL,
    queue_claimed_at TEXT NULL, verify_stage_key TEXT NULL, verify_max_runs INTEGER NULL, verify_timeout_sec INTEGER NULL, verify_started_count INTEGER NOT NULL DEFAULT 0, command_ram_mb INTEGER NULL, copy_key TEXT NULL,
    CONSTRAINT ck_selfcheck_owner CHECK (tr_doc_id IS NOT NULL OR (owner_token_id IS NOT NULL AND draft_doc_ref IS NOT NULL))
);
--;;
CREATE TABLE tv_scenarios (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tv_doc_id       TEXT    NOT NULL REFERENCES documents(doc_id),
    scenario_idx    INTEGER NOT NULL,
    source          TEXT    NOT NULL DEFAULT 'worker',
    title           TEXT    NOT NULL,
    result          TEXT,
    note            TEXT,
    disabled        INTEGER NOT NULL DEFAULT 0,
    disabled_reason TEXT,
    meta            TEXT,
    updated_at      TEXT    NOT NULL,
    UNIQUE (tv_doc_id, scenario_idx)
);
--;;
CREATE TABLE user_ai_defaults (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    provider_id TEXT REFERENCES ai_providers(provider_id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE user_ai_order (
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    provider_id TEXT NOT NULL REFERENCES ai_providers(provider_id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, provider_id)
);
--;;
CREATE TABLE user_ai_preferences (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    title_provider VARCHAR(191) NOT NULL DEFAULT 'auto',
    repeat_count_max INTEGER NULL,
    updated_at VARCHAR(64) NOT NULL
);
--;;
CREATE TABLE user_ai_role_defaults (
    user_id                    TEXT NOT NULL PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    instruction_kind           TEXT NOT NULL CHECK (instruction_kind IN ('assigned', 'not_used')),
    instruction_provider_id    TEXT,
    instruction_provider_name  TEXT,
    execution_kind             TEXT NOT NULL CHECK (execution_kind IN ('assigned', 'not_used')),
    execution_provider_id      TEXT,
    execution_provider_name    TEXT,
    review_kind                TEXT NOT NULL CHECK (review_kind IN ('assigned', 'not_used')),
    review_provider_id         TEXT,
    review_provider_name       TEXT,
    setup_completed_at         TEXT NOT NULL,
    updated_at                 TEXT NOT NULL,
    CHECK ((instruction_kind = 'assigned' AND instruction_provider_id IS NOT NULL AND TRIM(instruction_provider_id) <> '')
        OR (instruction_kind = 'not_used' AND instruction_provider_id IS NULL AND instruction_provider_name IS NULL)),
    CHECK ((execution_kind = 'assigned' AND execution_provider_id IS NOT NULL AND TRIM(execution_provider_id) <> '')
        OR (execution_kind = 'not_used' AND execution_provider_id IS NULL AND execution_provider_name IS NULL)),
    CHECK ((review_kind = 'assigned' AND review_provider_id IS NOT NULL AND TRIM(review_provider_id) <> '')
        OR (review_kind = 'not_used' AND review_provider_id IS NULL AND review_provider_name IS NULL))
);
--;;
CREATE TABLE user_canvas_width (
    user_id     TEXT    NOT NULL PRIMARY KEY
                       REFERENCES users(user_id) ON DELETE CASCADE,
    width       REAL    NOT NULL,
    updated_at  TEXT    NOT NULL
);
--;;
CREATE TABLE user_card_layout (
    user_id     TEXT    NOT NULL PRIMARY KEY
                       REFERENCES users(user_id) ON DELETE CASCADE,
    preference  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);
--;;
CREATE TABLE user_card_run_defaults (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    time_limit_sec INTEGER NULL,
    verify_run_sec INTEGER NULL,
    ai_judge_run_sec INTEGER NULL,
    code_case_timeout_sec INTEGER NULL,
    updated_at VARCHAR(64) NOT NULL
, verify_max_runs INTEGER NULL, ai_judge_runs INTEGER NULL, restart INTEGER NULL, review_count INTEGER NULL, after_review_exhausted_run TEXT NULL, after_review_exhausted_test TEXT NULL, review_count_test INTEGER NULL);
--;;
CREATE TABLE user_chat_command_policy (
    user_id        TEXT NOT NULL PRIMARY KEY
                   REFERENCES users(user_id) ON DELETE CASCADE,
    command_policy TEXT NOT NULL
                   CHECK (command_policy IN ('always_approve', 'user_approval', 'reject')),
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
--;;
CREATE TABLE user_chat_execution_limits (
    user_id                 TEXT NOT NULL PRIMARY KEY
                            REFERENCES users(user_id) ON DELETE CASCADE,
    timeout_seconds         INTEGER NULL CHECK (timeout_seconds BETWEEN 60 AND 604800),
    command_timeout_seconds INTEGER NULL CHECK (command_timeout_seconds BETWEEN 0 AND 1800),
    card_followup_limit     INTEGER NULL CHECK (card_followup_limit BETWEEN 0 AND 10),
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL
);
--;;
CREATE TABLE user_chat_flow_provider (
    user_id     TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    project_id  TEXT NOT NULL,
    group_id    TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    provider_id TEXT NULL REFERENCES ai_providers(provider_id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (user_id, project_id, group_id)
);
--;;
CREATE TABLE "user_chat_settings" (
    user_id       TEXT    NOT NULL PRIMARY KEY
                          REFERENCES users(user_id) ON DELETE CASCADE,
    send_action   TEXT    NOT NULL
                          CHECK (send_action IN ('copy_mention', 'invoke_ai', 'none')),
    context_mode  TEXT    NOT NULL
                          CHECK (context_mode IN ('recent', 'all', 'checkpoint', 'checkpoint_recent')),
    context_turns INTEGER NOT NULL
                          CHECK (context_turns >= 1),
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL
, checkpoint_max_turns INTEGER NOT NULL DEFAULT 10);
--;;
CREATE TABLE "user_chat_source_access" (
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    source_access_mode TEXT NOT NULL,
    one_shot_token_id TEXT,
    one_shot_claimed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT pk_ucsa_group PRIMARY KEY (user_id, project_id, group_id),
    CONSTRAINT ck_ucsa_group_mode CHECK (source_access_mode IN ('read_only', 'execute', 'edit', 'edit_once')),
    CONSTRAINT ck_ucsa_group_marker CHECK ((one_shot_token_id IS NULL) = (one_shot_claimed_at IS NULL)),
    CONSTRAINT fk_ucsa_group_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT fk_ucsa_group_token FOREIGN KEY (one_shot_token_id) REFERENCES tokens(token_id) ON DELETE RESTRICT,
    CONSTRAINT fk_ucsa_group_group FOREIGN KEY (group_id) REFERENCES groups(group_id) ON DELETE CASCADE
);
--;;
CREATE TABLE "user_chat_source_access_legacy_177" (
    user_id             TEXT NOT NULL PRIMARY KEY
                             REFERENCES users(user_id) ON DELETE CASCADE,
    source_access_mode  TEXT NOT NULL
                             CHECK (source_access_mode IN ('read_only', 'edit', 'edit_once')),
    one_shot_token_id   TEXT
                             REFERENCES tokens(token_id) ON DELETE RESTRICT,
    one_shot_claimed_at TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    CHECK ((one_shot_token_id IS NULL) = (one_shot_claimed_at IS NULL))
);
--;;
CREATE TABLE user_conversation_settings (
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL,
    provider_id TEXT REFERENCES ai_providers(provider_id) ON DELETE SET NULL,
    context_checkpoint_seq INTEGER,
    updated_at TEXT NOT NULL, context_checkpoint_kind TEXT, timeout_minutes INTEGER NULL CHECK (timeout_minutes BETWEEN 1 AND 10080), timeout_seconds INTEGER NULL CHECK (timeout_seconds BETWEEN 60 AND 604800), command_timeout_seconds INTEGER NULL CHECK (command_timeout_seconds BETWEEN 0 AND 1800), card_followup_limit INTEGER NULL CHECK (card_followup_limit BETWEEN 0 AND 10),
    PRIMARY KEY (user_id, doc_id)
);
--;;
CREATE TABLE user_designer_font_scale (
    user_id        TEXT    NOT NULL PRIMARY KEY
                           REFERENCES users(user_id) ON DELETE CASCADE,
    scale_all      INTEGER NOT NULL,
    scale_chat     INTEGER NOT NULL,
    scale_document INTEGER NOT NULL,
    scale_panel    INTEGER NOT NULL,
    scale_code     INTEGER NOT NULL,
    scale_terminal INTEGER NOT NULL,
    created_at     TEXT    NOT NULL,
    updated_at     TEXT    NOT NULL
);
--;;
CREATE TABLE user_designer_layout (
    user_id       TEXT    NOT NULL PRIMARY KEY
                           REFERENCES users(user_id) ON DELETE CASCADE,
    left_width    INTEGER NOT NULL,
    right_width   INTEGER NOT NULL,
    bottom_height INTEGER NOT NULL,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL
);
--;;
CREATE TABLE user_designer_theme (
    user_id TEXT NOT NULL PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    taskbar_style TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE user_designer_view (
    user_id           TEXT    NOT NULL PRIMARY KEY
                              REFERENCES users(user_id) ON DELETE CASCADE,
    hide_project      INTEGER NOT NULL,
    hide_file         INTEGER NOT NULL,
    hide_palette      INTEGER NOT NULL,
    hide_conversation INTEGER NOT NULL,
    hide_git          INTEGER NOT NULL,
    start_density     TEXT    NOT NULL,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL
, right_tab_order TEXT NOT NULL DEFAULT 'conversation,palette,git,file', right_tab_floating TEXT NOT NULL DEFAULT 'file');
--;;
CREATE TABLE user_policy_sections (
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    section VARCHAR(32) NOT NULL,
    body TEXT NOT NULL,
    enabled INTEGER,
    provider_id TEXT,
    updated_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (user_id, section)
);
--;;
CREATE TABLE user_project_roles (
    user_id    TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    role_id    TEXT NOT NULL REFERENCES roles(role_id) ON DELETE CASCADE,
    granted_at TEXT NOT NULL,
    granted_by TEXT REFERENCES users(user_id),
    PRIMARY KEY (user_id, project_id)
);
--;;
CREATE TABLE user_project_roles_legacy_0090 (
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    role_id TEXT NOT NULL,
    granted_at TEXT NULL,
    granted_by TEXT NULL,
    copied_at TEXT NOT NULL,
    PRIMARY KEY (user_id, project_id)
);
--;;
CREATE TABLE user_question_policies (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    updated_at VARCHAR(64) NOT NULL
);
--;;
CREATE TABLE user_quick_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL
                        REFERENCES users(user_id) ON DELETE CASCADE,
    title       TEXT    NOT NULL,
    message     TEXT    NOT NULL,
    kind        TEXT    NOT NULL,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);
--;;
CREATE TABLE user_ui_settings (
    user_id                            TEXT    NOT NULL PRIMARY KEY
                                                REFERENCES users(user_id) ON DELETE CASCADE,
    ai_finished_card_retention_minutes INTEGER NOT NULL
                                                CHECK (ai_finished_card_retention_minutes IN
                                                    (-1, 0, 30, 60, 120, 180, 360, 720, 1440)),
    created_at                         TEXT    NOT NULL,
    updated_at                         TEXT    NOT NULL
);
--;;
CREATE TABLE user_voice_settings (
    user_id TEXT NOT NULL PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    voice_action TEXT NOT NULL,
    voice_service TEXT NOT NULL,
    voice_model TEXT NOT NULL,
    voice_realtime INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
--;;
CREATE TABLE users (
    user_id     TEXT PRIMARY KEY,
    username    TEXT NOT NULL UNIQUE,
    email       TEXT NOT NULL UNIQUE,
    password    TEXT NOT NULL,
    totp_secret TEXT,
    is_active   INTEGER NOT NULL DEFAULT 1,
    is_admin    INTEGER NOT NULL DEFAULT 0,
    first_login_required INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
, totp_failed_count INTEGER NOT NULL DEFAULT 0, totp_locked_until TEXT, login_failed_count INTEGER NOT NULL DEFAULT 0, login_locked_until TEXT, last_login_at TEXT, invited_at TEXT, invite_token_hash TEXT, invite_expires_at TEXT, authz_version INTEGER NOT NULL DEFAULT 0, auth_source VARCHAR(8) NOT NULL DEFAULT 'local' CHECK (auth_source IN ('local', 'os')), display_name VARCHAR(100));
--;;
CREATE TABLE workflow_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type      TEXT    NOT NULL,
    project_id      TEXT    NOT NULL REFERENCES projects(project_id),
    group_id        TEXT    REFERENCES groups(group_id),
    document_id     INTEGER REFERENCES documents(id),
    actor_user_id   TEXT    NOT NULL REFERENCES users(user_id),
    from_state      TEXT,
    to_state        TEXT,
    metadata        TEXT,
    created_at      TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
--;;
CREATE TABLE workflow_item_results (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id           INTEGER NOT NULL REFERENCES workflow_sequence_items(id) ON DELETE CASCADE,
    registered_path   TEXT    NOT NULL,   -- Canonical storage path (absolute path based on docs_root)
    registered_doc_id TEXT    NOT NULL,   -- doc_number from the YAML header (example: L003)
    status            TEXT    NOT NULL DEFAULT 'pending_approval'
                          CHECK (status IN ('pending_approval', 'approved', 'rejected')),
    registered_at     TEXT    NOT NULL,   -- Submission timestamp (ISO 8601 UTC)
    reviewed_at       TEXT             DEFAULT NULL,   -- AC/RJ processing time
    reviewed_by       TEXT             DEFAULT NULL,   -- User ID that processed AC/RJ
    created_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
--;;
CREATE TABLE workflow_return_point_docs (
    return_point_id INTEGER NOT NULL REFERENCES workflow_return_points(id) ON DELETE CASCADE,
    doc_id          TEXT    NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    prev_status     TEXT    NOT NULL,
    fingerprint     TEXT    NOT NULL,
    PRIMARY KEY (return_point_id, doc_id)
);
--;;
CREATE TABLE workflow_return_points (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id   TEXT    NOT NULL UNIQUE REFERENCES groups(group_id) ON DELETE CASCADE,
    front_seq  INTEGER NOT NULL,
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
, root_prev_status TEXT);
--;;
CREATE TABLE "workflow_sequence_items" (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sequence_id   INTEGER NOT NULL REFERENCES workflow_sequences(id) ON DELETE CASCADE,
    item_seq      INTEGER NOT NULL,
    type          TEXT    NOT NULL,
    label         TEXT    NOT NULL,
    doc_class     TEXT    NOT NULL,
    sort_order    INTEGER NOT NULL,
    result_doc_id TEXT    DEFAULT NULL
                      REFERENCES documents(doc_id) ON DELETE SET NULL,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')), note TEXT NOT NULL DEFAULT '', source_doc_id TEXT DEFAULT NULL
        REFERENCES documents(doc_id) ON DELETE SET NULL, source_revision_no INTEGER DEFAULT NULL, provider_id TEXT DEFAULT NULL, provider_display_name TEXT DEFAULT NULL, review_count INTEGER NOT NULL DEFAULT 0, reviewer_provider_id TEXT DEFAULT NULL, reviewer_provider_display_name TEXT DEFAULT NULL, pre_instruction_text TEXT DEFAULT NULL, pre_instruction_attachment_json TEXT DEFAULT NULL, source_wp_card_id TEXT DEFAULT NULL,
    UNIQUE (sequence_id, item_seq)
);
--;;
CREATE TABLE workflow_sequences (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id           TEXT    NOT NULL UNIQUE,
    head_advanced_at TEXT             DEFAULT NULL,  -- PM AC (group approval) time. NULL = incomplete (ISO 8601 UTC)
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
--;;
CREATE TABLE workspace_ai_allowlist (
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    resource_type TEXT NOT NULL CHECK (resource_type IN ('provider', 'agent')),
    resource_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'approved' CHECK (status IN ('pending', 'approved', 'rejected', 'revoked')),
    source TEXT NOT NULL DEFAULT 'admin' CHECK (source IN ('admin', 'request')),
    requested_by TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    decided_by TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, resource_type, resource_id)
);
--;;
CREATE TABLE workspace_members (
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
    added_by TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, user_id)
);
--;;
CREATE TABLE workspace_project_access (
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    access TEXT NOT NULL CHECK (access IN ('admin', 'dev', 'review', 'none')),
    updated_by TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project_id, user_id)
);
--;;
CREATE TABLE workspace_role_permissions (
    workspace_role TEXT NOT NULL CHECK (workspace_role IN ('owner', 'admin', 'member')),
    permission_id TEXT NOT NULL REFERENCES permissions(permission_id) ON DELETE CASCADE,
    PRIMARY KEY (workspace_role, permission_id)
);
--;;
CREATE TABLE workspace_teams (
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    team_id TEXT NOT NULL REFERENCES teams(team_id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
    added_by TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, team_id)
);
--;;
CREATE TABLE workspaces (
    workspace_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    ai_policy_mode TEXT NOT NULL DEFAULT 'off' CHECK (ai_policy_mode IN ('off', 'allowlist')),
    project_create_policy TEXT NOT NULL DEFAULT 'owner_admin'
        CHECK (project_create_policy IN ('owner', 'owner_admin', 'all')),
    default_access_owner TEXT NOT NULL DEFAULT 'admin'
        CHECK (default_access_owner IN ('admin', 'dev', 'review', 'none')),
    default_access_admin TEXT NOT NULL DEFAULT 'dev'
        CHECK (default_access_admin IN ('admin', 'dev', 'review', 'none')),
    default_access_member TEXT NOT NULL DEFAULT 'none'
        CHECK (default_access_member IN ('admin', 'dev', 'review', 'none')),
    created_by TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
--;;
CREATE INDEX idx_agent_credentials_agent ON agent_credentials(agent_id);
--;;
CREATE INDEX idx_agent_enrollments_agent ON agent_enrollments(agent_id);
--;;
CREATE INDEX idx_agent_jobs_ai_graph_exec ON agent_jobs(graph_exec_id);
--;;
CREATE INDEX idx_agent_jobs_ai_run ON agent_jobs(ai_run_id);
--;;
CREATE INDEX idx_agent_jobs_claim ON agent_jobs(status,target_agent_id,created_at);
--;;
CREATE INDEX idx_agent_jobs_lease ON agent_jobs(status,lease_expires_at);
--;;
CREATE INDEX idx_agent_jobs_requester ON agent_jobs(status,requested_by_user_id,created_at);
--;;
CREATE INDEX idx_agents_owner ON agents(owner_user_id);
--;;
CREATE INDEX idx_ai_evaluation_current ON ai_evaluation_runs(project_id, provider_id, subject_fingerprint_version, subject_fingerprint, project_run_seq DESC);
--;;
CREATE INDEX idx_ai_evaluation_project_history ON ai_evaluation_runs(project_id, project_run_seq DESC);
--;;
CREATE INDEX idx_ai_evaluation_provider_history ON ai_evaluation_runs(project_id, provider_id, project_run_seq DESC);
--;;
CREATE INDEX idx_ai_evaluations_created ON ai_evaluations(created_at, evaluation_id);
--;;
CREATE INDEX idx_ai_evaluations_set ON ai_evaluations(evaluation_set_id, created_at);
--;;
CREATE INDEX idx_ai_evaluations_target ON ai_evaluations(target_provider_id, created_at);
--;;
CREATE INDEX idx_ai_group_member_roles_group ON ai_group_member_roles(ai_group_id);
--;;
CREATE INDEX idx_ai_groups_updated ON ai_groups(updated_at, ai_group_id);
--;;
CREATE INDEX idx_ai_invoke_paused_chains_doc_ref ON ai_invoke_paused_chains (doc_ref);
--;;
CREATE INDEX idx_ai_providers_owner ON ai_providers(owner_scope, owner_user_id);
--;;
CREATE INDEX idx_ai_providers_project ON ai_providers(project_id);
--;;
CREATE INDEX idx_ai_providers_target_agent ON ai_providers(target_agent_id);
--;;
CREATE INDEX idx_ai_role_invocation_outputs_run
    ON ai_role_invocation_outputs (ai_run_id, launch_no);
--;;
CREATE INDEX idx_aidrl_doc_updated ON ai_invoke_document_review_loops(doc_ref, updated_at);
--;;
CREATE INDEX idx_aidrl_group_updated ON ai_invoke_document_review_loops(group_id, updated_at);
--;;
CREATE INDEX idx_aipc_paused_by
    ON ai_invoke_paused_chains(paused_by);
--;;
CREATE INDEX idx_aipdm_project ON ai_provider_doctype_map(project_id);
--;;
CREATE INDEX idx_air_finished_at
    ON ai_invoke_runs(finished_at);
--;;
CREATE INDEX idx_air_graph_exec ON ai_invoke_runs(graph_exec_id);
--;;
CREATE INDEX idx_air_group_started
    ON ai_invoke_runs(group_id, started_at DESC, run_id DESC);
--;;
CREATE INDEX idx_air_project_started
    ON ai_invoke_runs(project_id, started_at DESC, run_id DESC);
--;;
CREATE INDEX idx_answers_author
    ON answers(author_id, created_at);
--;;
CREATE INDEX idx_answers_question_item_id
    ON answers(question_item_id, created_at);
--;;
CREATE INDEX idx_ari_exec ON ai_role_invocations(graph_exec_id, create_seq);
--;;
CREATE INDEX idx_ari_target_node ON ai_role_invocations(target_group_id, target_node_key, create_seq);
--;;
CREATE INDEX idx_ari_unit ON ai_role_invocations(unit_key_hash, create_seq, inv_id);
--;;
CREATE INDEX idx_attachment_upload_requests_group_id ON attachment_upload_requests (group_id);
--;;
CREATE INDEX idx_attachments_doc_sha      ON attachments(doc_id, content_sha256);
--;;
CREATE INDEX idx_attachments_doc_uploaded ON attachments(doc_id, uploaded_at, filename);
--;;
CREATE INDEX idx_attachments_uploaded_by  ON attachments(uploaded_by);
--;;
CREATE INDEX idx_aur_backup_expires ON attachment_upload_requests(backup_expires_at);
--;;
CREATE INDEX idx_aur_graph_run      ON attachment_upload_requests(graph_run_id, status);
--;;
CREATE INDEX idx_aur_project_status ON attachment_upload_requests(project_id, status);
--;;
CREATE INDEX idx_aur_source_doc     ON attachment_upload_requests(source_doc_id, created_at);
--;;
CREATE INDEX idx_aur_status_expires ON attachment_upload_requests(status, expires_at);
--;;
CREATE INDEX idx_aur_target_node    ON attachment_upload_requests(target_flow_id, target_node_key, status);
--;;
CREATE INDEX idx_auth_sessions_user ON auth_sessions(user_id, revoked_at);
--;;
CREATE INDEX idx_backup_codes_user ON backup_codes(user_id);
--;;
CREATE INDEX idx_chat_card_layout_marks_user ON chat_card_layout_marks(user_id);
--;;
CREATE INDEX idx_chat_card_role_audit_card ON chat_card_role_audit(group_id, node_key, created_at);
--;;
CREATE INDEX idx_chat_card_setting_audit_card ON chat_card_setting_audit(group_id, node_key, created_at);
--;;
CREATE INDEX idx_chat_cmd_anchor ON chat_command_requests (doc_id, anchor_seq);
--;;
CREATE INDEX idx_chat_cmd_doc ON chat_command_requests (doc_id, created_at);
--;;
CREATE INDEX idx_chat_cmd_run ON chat_command_requests (ai_run_id, created_at);
--;;
CREATE INDEX idx_chat_cmd_status ON chat_command_requests (status);
--;;
CREATE INDEX idx_chat_placed_cards_chat ON chat_placed_cards(group_id, chat_doc_id);
--;;
CREATE INDEX idx_command_runs_finished ON command_runs (finished_at);
--;;
CREATE INDEX idx_command_runs_queue ON command_runs (status, cmd_line, host_node_key, queue_order);
--;;
CREATE INDEX idx_commands_kind ON commands(kind);
--;;
CREATE INDEX idx_commit_reflection_files_reflection ON commit_reflection_files(reflection_id);
--;;
CREATE INDEX idx_conversation_backward_audit_doc_created
    ON conversation_backward_page_audit(doc_id, created_at DESC);
--;;
CREATE INDEX idx_conversation_docs_state ON conversation_docs(migration_state);
--;;
CREATE INDEX idx_conversation_turns_created_at ON conversation_turns(created_at DESC);
--;;
CREATE INDEX idx_conversation_turns_doc_participant ON conversation_turns(doc_id, participant_key);
--;;
CREATE INDEX idx_conversation_turns_run ON conversation_turns(source_run_id);
--;;
CREATE INDEX idx_doc_revisions_created_at ON document_revisions(created_at);
--;;
CREATE INDEX idx_doc_revisions_doc_id     ON document_revisions(doc_id, revision_no DESC);
--;;
CREATE INDEX idx_doc_types_active   ON document_types(is_active);
--;;
CREATE INDEX idx_doc_types_project  ON document_types(project_id);
--;;
CREATE INDEX idx_doc_types_series   ON document_types(series);
--;;
CREATE INDEX idx_document_mention_copies_doc_id ON document_mention_copies (doc_id);
--;;
CREATE INDEX idx_document_reviews_doc
    ON document_reviews(doc_id, created_at DESC);
--;;
CREATE INDEX idx_document_reviews_run ON document_reviews(review_run_id);
--;;
CREATE INDEX idx_documents_doc_type_status
    ON documents(type_code, status);
--;;
CREATE INDEX idx_documents_group_seq
    ON documents(group_id, seq);
--;;
CREATE INDEX idx_documents_group_type_review
    ON documents(group_id, type_code, doc_review_status);
--;;
CREATE INDEX idx_documents_owner
    ON documents(owner_id);
--;;
CREATE INDEX idx_documents_prj_group_updated
    ON documents(project_id, group_id, updated_at DESC);
--;;
CREATE INDEX idx_documents_prj_mod_grp_status
    ON documents(project_id, module, group_id, status);
--;;
CREATE INDEX idx_documents_prj_type_status
    ON documents(project_id, type_code, status);
--;;
CREATE INDEX idx_documents_sub_group
    ON documents(sub_group_id);
--;;
CREATE INDEX idx_documents_superseded_by ON documents (superseded_by);
--;;
CREATE INDEX idx_documents_target
    ON documents(target_id, type_code);
--;;
CREATE INDEX idx_documents_updated
    ON documents(updated_at DESC);
--;;
CREATE INDEX idx_dtd_locale ON document_type_descriptions(locale);
--;;
CREATE INDEX idx_dtn_locale ON document_type_names(locale);
--;;
CREATE INDEX idx_dtt_project_type
    ON document_type_templates(project_id, type_code);
--;;
CREATE INDEX idx_dttc_locale
    ON document_type_template_contents(locale);
--;;
CREATE INDEX idx_edb_group ON evidence_delete_bulk_runs(group_id);
--;;
CREATE INDEX idx_edc_owner ON evidence_delete_claims(owner);
--;;
CREATE INDEX idx_edr_group          ON evidence_delete_requests(group_id);
--;;
CREATE INDEX idx_edr_project_status ON evidence_delete_requests(project_id, status);
--;;
CREATE INDEX idx_edr_source_doc     ON evidence_delete_requests(source_doc_id, created_at);
--;;
CREATE INDEX idx_edr_status_expires ON evidence_delete_requests(status, expires_at);
--;;
CREATE INDEX idx_edr_ts_status      ON evidence_delete_requests(ts_doc_id, status);
--;;
CREATE INDEX idx_engine_recipes_lookup
    ON engine_recipes(status, engine);
--;;
CREATE INDEX idx_env_vars_kind ON env_variables(kind);
--;;
CREATE INDEX idx_events_actor       ON events(actor_user_id);
--;;
CREATE INDEX idx_events_created     ON events(created_at);
--;;
CREATE INDEX idx_events_doc_created ON events(doc_id, created_at DESC);
--;;
CREATE INDEX idx_events_related_doc_id ON events (related_doc_id);
--;;
CREATE INDEX idx_events_type        ON events(event_type);
--;;
CREATE INDEX idx_events_type_doc_event
    ON events(event_type, doc_id, event_id);
--;;
CREATE UNIQUE INDEX idx_gate_archive_decision ON gate_archive_checkpoints (decision_id);
--;;
CREATE INDEX idx_gate_archive_group ON gate_archive_checkpoints (group_id, preserved_at);
--;;
CREATE UNIQUE INDEX idx_gate_archive_ref ON gate_archive_checkpoints (ref_name);
--;;
CREATE INDEX idx_gate_cleanup_group ON gate_cleanup_records (group_id, created_at);
--;;
CREATE INDEX idx_gate_decision_requests_decision ON gate_decision_requests (decision_id, created_at);
--;;
CREATE UNIQUE INDEX idx_gate_decisions_attempt ON gate_decisions (valid_attempt_key);
--;;
CREATE INDEX idx_gate_decisions_node ON gate_decisions (group_id, node_key, accepted_at, decision_id);
--;;
CREATE UNIQUE INDEX idx_gate_decisions_request ON gate_decisions (run_id, node_key, actor_user_id, request_id);
--;;
CREATE INDEX idx_gate_decisions_run ON gate_decisions (run_id, node_key, status);
--;;
CREATE INDEX idx_gate_legacy_holder ON legacy_admission_gate (legacy_holder);
--;;
CREATE INDEX idx_git_merge_session_project_status
    ON git_merge_session(project_id, status);
--;;
CREATE INDEX idx_git_project_lock_owner ON git_project_lock (owner_instance_id);
--;;
CREATE INDEX idx_git_resolution_checkpoint_owner
    ON git_resolution_checkpoint(project_id, group_id, state);
--;;
CREATE INDEX idx_git_resolution_checkpoint_replay
    ON git_resolution_checkpoint(replay_merge_id, state);
--;;
CREATE INDEX idx_graph_attempt_report_baselines_node
    ON graph_attempt_report_baselines (run_id, node_key, recorded_at);
--;;
CREATE INDEX idx_graph_card_completions_node
    ON graph_card_completions (run_id, node_key, status);
--;;
CREATE UNIQUE INDEX idx_graph_exec_active ON graph_attempt_runs(attempt_id)
    WHERE status IN ('requested', 'running');
--;;
CREATE INDEX idx_graph_exec_ai ON graph_attempt_runs(ai_run_id);
--;;
CREATE INDEX idx_graph_exec_assignment ON graph_attempt_runs(attempt_id, assignment_stage, assignment_seq);
--;;
CREATE INDEX idx_graph_exec_run ON graph_attempt_runs(run_id, status);
--;;
CREATE INDEX idx_graph_layout_undo_group ON graph_layout_undo(group_id);
--;;
CREATE UNIQUE INDEX idx_graph_node_attempts_active ON graph_node_attempts(run_id, active_node_key);
--;;
CREATE INDEX idx_graph_node_attempts_node ON graph_node_attempts(run_id, node_key, created_at);
--;;
CREATE INDEX idx_graph_node_command_runs_status ON graph_node_command_runs(status, group_id);
--;;
CREATE INDEX idx_graph_node_documents_doc ON graph_node_documents(doc_id);
--;;
CREATE INDEX idx_graph_node_memos_card ON graph_node_memos(group_id, node_key);
--;;
CREATE UNIQUE INDEX idx_graph_node_runs_result_doc ON graph_node_runs(run_id, result_doc_id);
--;;
CREATE INDEX idx_graph_propagations_drain ON graph_propagations(run_id, status, source_event_seq);
--;;
CREATE INDEX idx_graph_rev_edges_source ON graph_revision_edges(group_id, revision_no, source_node_key);
--;;
CREATE INDEX idx_graph_rev_edges_target ON graph_revision_edges(group_id, revision_no, target_node_key);
--;;
CREATE INDEX idx_graph_run_policy_impl ON graph_run_policy_entries(policy_key, policy_value, impl_version);
--;;
CREATE UNIQUE INDEX idx_graph_runs_active ON graph_runs(active_group_id);
--;;
CREATE INDEX idx_graph_runs_group_started ON graph_runs(group_id, started_at, run_id);
--;;
CREATE INDEX idx_graph_token_map_attempt ON graph_run_token_map(attempt_id);
--;;
CREATE INDEX idx_graph_token_map_node ON graph_run_token_map(run_id, node_key);
--;;
CREATE INDEX idx_graph_viewports_user ON graph_viewports(user_id);
--;;
CREATE INDEX idx_group_ai_lease_events_group_created
    ON group_ai_lease_events(group_id, created_at);
--;;
CREATE INDEX idx_group_ai_lease_events_run
    ON group_ai_lease_events(run_id);
--;;
CREATE INDEX idx_group_ai_lease_events_token
    ON group_ai_lease_events(token_id);
--;;
CREATE INDEX idx_group_ai_lease_events_type_created
    ON group_ai_lease_events(event_type, created_at);
--;;
CREATE INDEX idx_group_ai_leases_expiry ON group_ai_leases(expires_at);
--;;
CREATE INDEX idx_group_ai_leases_project ON group_ai_leases(project_id, expires_at);
--;;
CREATE UNIQUE INDEX idx_group_ai_leases_run ON group_ai_leases(run_id);
--;;
CREATE INDEX idx_group_events_group ON group_events(group_id, event_id DESC);
--;;
CREATE INDEX idx_group_git_state_freeze ON group_git_state (approval_freeze_job_id);
--;;
CREATE INDEX idx_group_git_state_project
    ON group_git_state(project_id, status);
--;;
CREATE INDEX idx_groups_deleted ON groups(deleted_at);
--;;
CREATE INDEX idx_groups_parent         ON groups(parent_id);
--;;
CREATE INDEX idx_groups_project_module ON groups(project_id, module);
--;;
CREATE INDEX idx_groups_status         ON groups(status);
--;;
CREATE INDEX idx_gsa_intent ON graph_stage_assignments(intent_exec_id);
--;;
CREATE INDEX idx_gsa_run_node ON graph_stage_assignments(run_id, node_key, attempt_id);
--;;
CREATE INDEX idx_gwbsl_group ON group_work_base_sync_log(group_id, created_at);
--;;
CREATE INDEX idx_instance_liveness ON server_instance (status, heartbeat_at);
--;;
CREATE INDEX idx_job_blocked ON operation_job (blocked_lock_key, status, created_at);
--;;
CREATE INDEX idx_job_claim ON operation_job (status, available_at, project_id, created_at);
--;;
CREATE INDEX idx_job_group ON operation_job (group_id, kind, status);
--;;
CREATE INDEX idx_job_lease ON operation_job (status, lease_until);
--;;
CREATE INDEX idx_job_lease_owner ON operation_job (lease_owner);
--;;
CREATE UNIQUE INDEX idx_job_request ON operation_job (project_id, kind, request_key_hash);
--;;
CREATE INDEX idx_numbering_jobs_project_status ON numbering_jobs(project_id, status);
--;;
CREATE INDEX idx_oplog_grant_time ON remote_tool_op_log (grant_id, occurred_at);
--;;
CREATE INDEX idx_oplog_result     ON remote_tool_op_log (result);
--;;
CREATE INDEX idx_oplog_time       ON remote_tool_op_log (occurred_at);
--;;
CREATE INDEX idx_project_ai_leases_expiry ON project_ai_leases(expires_at);
--;;
CREATE INDEX idx_project_messages_lookup
    ON project_messages(project, doc_type);
--;;
CREATE INDEX idx_project_messages_message_usage_order ON project_messages(project, message_usage, sort_order, id);
--;;
CREATE INDEX idx_project_modules_project ON project_modules(project_id);
--;;
CREATE INDEX idx_project_test_commands_lookup ON project_test_commands(project, status);
--;;
CREATE INDEX idx_projects_active ON projects(is_active);
--;;
CREATE INDEX idx_projects_workspace ON projects(workspace_id);
--;;
CREATE INDEX idx_question_items_question_id
    ON question_items (question_id, seq);
--;;
CREATE INDEX idx_question_items_responder_run ON question_items (responder_run_id);
--;;
CREATE INDEX idx_question_items_unanswered
    ON question_items (question_id, answer_count)
    WHERE answer_count = 0;
--;;
CREATE INDEX idx_question_loop_waits_group_status ON question_loop_waits (group_id, status);
--;;
CREATE INDEX idx_question_loop_waits_resume_exec ON question_loop_waits (resume_exec_id);
--;;
CREATE INDEX idx_question_search_audits_doc ON question_search_audits (doc_id, created_at);
--;;
CREATE INDEX idx_questions_created_by
    ON questions (created_by, created_at);
--;;
CREATE INDEX idx_questions_doc_status
    ON questions(doc_id, status, created_at);
--;;
CREATE INDEX idx_questions_pm_id
    ON questions (pm_id, status);
--;;
CREATE INDEX idx_questions_project_id
    ON questions (project_id, status, created_at);
--;;
CREATE UNIQUE INDEX idx_questions_q_id
    ON questions (q_id);
--;;
CREATE INDEX idx_questions_status
    ON questions (status)
    WHERE status = 'pending';
--;;
CREATE INDEX idx_rcf_boundary_axis ON register_context_failures(boundary, axis_first_mismatch);
--;;
CREATE INDEX idx_rcf_recorded ON register_context_failures(recorded_at DESC);
--;;
CREATE INDEX idx_rcf_run_time ON register_context_failures(run_id, recorded_at DESC);
--;;
CREATE INDEX idx_refresh_tokens_expires ON refresh_tokens(expires_at);
--;;
CREATE INDEX idx_refresh_tokens_session ON refresh_tokens(session_id);
--;;
CREATE INDEX idx_refresh_tokens_user    ON refresh_tokens(user_id);
--;;
CREATE INDEX idx_reservation_job ON resource_reservation (job_id);
--;;
CREATE INDEX idx_resource_lock_instance ON resource_lock (instance_id);
--;;
CREATE INDEX idx_resource_lock_job ON resource_lock (job_id);
--;;
CREATE INDEX idx_resource_lock_scope ON resource_lock (project_id, group_id);
--;;
CREATE INDEX idx_resource_lock_sweep_long ON resource_lock (hold_class, protected, heartbeat_until);
--;;
CREATE INDEX idx_resource_lock_sweep_short ON resource_lock (hold_class, protected, acquired_at);
--;;
CREATE INDEX idx_review_count_exclusions_doc ON review_count_exclusions (doc_ref);
--;;
CREATE INDEX idx_review_dry_run_receipts_group_id ON review_dry_run_receipts (group_id);
--;;
CREATE INDEX idx_review_receipts_expiry ON review_dry_run_receipts(expires_at);
--;;
CREATE INDEX idx_review_receipts_target ON review_dry_run_receipts(doc_id, revision_no);
--;;
CREATE INDEX idx_review_receipts_token ON review_dry_run_receipts(token_id);
--;;
CREATE INDEX idx_review_round_claims_target
 ON document_review_round_claims(doc_id, revision_no);
--;;
CREATE INDEX idx_role_permissions_permission ON role_permissions(permission_id);
--;;
CREATE INDEX idx_run_changes_anchor ON ai_run_source_changes (doc_id, anchor_seq);
--;;
CREATE INDEX idx_run_changes_doc ON ai_run_source_changes (doc_id, created_at);
--;;
CREATE INDEX idx_selfcheck_anchor_group ON tr_self_check_anchors (project_id, group_id);
--;;
CREATE INDEX idx_selfcheck_anchor_tokens_anchor ON tr_self_check_anchor_tokens (anchor_id);
--;;
CREATE INDEX idx_selfcheck_doc_created ON tr_self_check_runs (tr_doc_id, created_at DESC, self_check_run_id DESC);
--;;
CREATE INDEX idx_selfcheck_finished ON tr_self_check_runs (finished_at);
--;;
CREATE INDEX idx_selfcheck_owner_created ON tr_self_check_runs (owner_token_id, created_at DESC, self_check_run_id DESC);
--;;
CREATE INDEX idx_selfcheck_owner_parent ON tr_self_check_owner_scopes(ai_run_id, hop_id, provider_attempt_id);
--;;
CREATE INDEX idx_selfcheck_owner_token ON tr_self_check_owner_scopes(owner_token_id);
--;;
CREATE INDEX idx_selfcheck_progress_scope ON tr_self_check_run_progress(scope_id);
--;;
CREATE INDEX idx_selfcheck_project_group_status ON tr_self_check_runs (project_id, group_id, status);
--;;
CREATE INDEX idx_selfcheck_queue ON tr_self_check_runs (status, queue_order);
--;;
CREATE INDEX idx_selfcheck_queue_key ON tr_self_check_runs (queue_key, status);
--;;
CREATE INDEX idx_selfcheck_recovery ON tr_self_check_runs (recovery_state, project_id);
--;;
CREATE INDEX idx_selfcheck_verify_stage ON tr_self_check_runs (verify_stage_key);
--;;
CREATE INDEX idx_server_logs_fingerprint ON server_logs(fingerprint, first_seen_at);
--;;
CREATE INDEX idx_server_logs_last_seen   ON server_logs(last_seen_at);
--;;
CREATE INDEX idx_server_logs_level_seen  ON server_logs(level, last_seen_at);
--;;
CREATE INDEX idx_snapshot_requests_cleanup
 ON snapshot_requests(status, expires_at, cleanup_next_at);
--;;
CREATE INDEX idx_snapshot_requests_lineage
 ON snapshot_requests(project_id, group_id, chain_id, status);
--;;
CREATE INDEX idx_snapshot_requests_pending ON snapshot_requests(project_id,group_id,status,requested_at);
--;;
CREATE INDEX idx_snapshot_usages_document ON snapshot_usages(document_id, used_at);
--;;
CREATE INDEX idx_snapshot_usages_run ON snapshot_usages(run_id, used_at);
--;;
CREATE INDEX idx_snapshot_usages_snapshot ON snapshot_usages(snapshot_id, used_at);
--;;
CREATE INDEX idx_sub_groups_group ON sub_groups(group_id);
--;;
CREATE INDEX idx_system_paths_position ON system_paths(position);
--;;
CREATE INDEX idx_team_members_user ON team_members(user_id);
--;;
CREATE INDEX idx_team_project_roles_project ON team_project_roles(project_id);
--;;
CREATE INDEX idx_test_case_evidence_att  ON test_case_evidence(attachment_id);
--;;
CREATE INDEX idx_test_case_evidence_case ON test_case_evidence(case_id, link_state);
--;;
CREATE INDEX idx_test_case_evidence_run  ON test_case_evidence(exec_id, content_sha256);
--;;
CREATE INDEX idx_test_case_remarks_doc ON test_case_remarks (doc_id, case_id);
--;;
CREATE INDEX idx_test_case_remarks_scenario ON test_case_remarks(scenario_id, scenario_case_id);
--;;
CREATE INDEX idx_test_case_reviews_case     ON test_case_reviews(case_id, created_at);
--;;
CREATE INDEX idx_test_case_reviews_run      ON test_case_reviews(exec_id);
--;;
CREATE INDEX idx_test_case_reviews_scenario ON test_case_reviews(scenario_id, created_at);
--;;
CREATE INDEX idx_test_case_runs_case     ON test_case_runs(case_id, definition_version, started_at);
--;;
CREATE INDEX idx_test_case_runs_job      ON test_case_runs(engine_job_id);
--;;
CREATE INDEX idx_test_case_runs_scenario ON test_case_runs(scenario_id, started_at);
--;;
CREATE INDEX idx_test_run_cases_run
    ON test_run_cases(run_id, id);
--;;
CREATE INDEX idx_test_runs_doc
    ON test_runs(doc_id, created_at DESC);
--;;
CREATE INDEX idx_test_runs_tsr_doc_id ON test_runs (tsr_doc_id);
--;;
CREATE INDEX idx_test_scenario_approvals_scenario ON test_scenario_approvals(scenario_id, approved_at);
--;;
CREATE INDEX idx_token_blacklist_expires ON token_blacklist(expires_at);
--;;
CREATE INDEX idx_token_blacklist_user    ON token_blacklist(user_id);
--;;
CREATE INDEX idx_tokens_expires_at ON tokens(expires_at);
--;;
CREATE INDEX idx_tokens_group_id ON tokens (group_id);
--;;
CREATE INDEX idx_tokens_issued_to ON tokens(issued_to);
--;;
CREATE INDEX idx_tokens_project ON tokens(project);
--;;
CREATE INDEX idx_tr2_attempt_doc
    ON tr2_approval_attempts(tr2_doc_id, id DESC);
--;;
CREATE INDEX idx_tr2_attempt_group_state
    ON tr2_approval_attempts(group_id, state);
--;;
CREATE INDEX idx_tr2_attempt_stale
    ON tr2_approval_attempts(state, heartbeat_at);
--;;
CREATE INDEX idx_tr_history_recovery_group_phase
    ON tr_history_recovery(group_id, phase);
--;;
CREATE INDEX idx_tr_history_recovery_source
    ON tr_history_recovery(source_ledger_row_id, id);
--;;
CREATE INDEX idx_tr_self_check_runs_group_id ON tr_self_check_runs (group_id);
--;;
CREATE UNIQUE INDEX idx_trl_attempt ON tr_commit_ledger(attempt_id);
--;;
CREATE INDEX idx_trl_doc   ON tr_commit_ledger(doc_id, id DESC);
--;;
CREATE INDEX idx_trl_group ON tr_commit_ledger(group_id, id DESC);
--;;
CREATE INDEX idx_tv_scenarios_tv_doc ON tv_scenarios(tv_doc_id);
--;;
CREATE UNIQUE INDEX idx_ucsa_group_one_shot_token_id
    ON user_chat_source_access(one_shot_token_id);
--;;
CREATE INDEX idx_ucsa_one_shot_token_id
    ON "user_chat_source_access_legacy_177"(one_shot_token_id);
--;;
CREATE INDEX idx_upr_role              ON user_project_roles(role_id);
--;;
CREATE INDEX idx_user_chat_flow_provider_group_id ON user_chat_flow_provider (group_id);
--;;
CREATE INDEX idx_user_chat_source_access_group_id ON user_chat_source_access (group_id);
--;;
CREATE INDEX idx_user_quick_messages_user ON user_quick_messages(user_id);
--;;
CREATE INDEX idx_users_active  ON users(is_active);
--;;
CREATE INDEX idx_wf_item_results_item_id
    ON workflow_item_results (item_id);
--;;
CREATE INDEX idx_wf_item_results_status
    ON workflow_item_results (item_id, status);
--;;
CREATE UNIQUE INDEX idx_wfseq_doc_id
    ON workflow_sequences (doc_id);
--;;
CREATE INDEX idx_wfseq_head_advanced
    ON workflow_sequences (head_advanced_at)
    WHERE head_advanced_at IS NULL;
--;;
CREATE INDEX idx_wfseq_items_seq_order
    ON workflow_sequence_items (sequence_id, sort_order);
--;;
CREATE INDEX idx_workflow_events_document_created ON workflow_events(document_id, created_at DESC);
--;;
CREATE INDEX idx_workflow_events_group_created    ON workflow_events(group_id, created_at DESC);
--;;
CREATE INDEX idx_workflow_events_project_created  ON workflow_events(project_id, created_at DESC);
--;;
CREATE INDEX idx_workflow_events_type_created     ON workflow_events(event_type, created_at DESC);
--;;
CREATE INDEX idx_workflow_return_point_docs_doc_id ON workflow_return_point_docs (doc_id);
--;;
CREATE INDEX idx_workflow_sequence_items_source_doc_id ON workflow_sequence_items (source_doc_id);
--;;
CREATE INDEX idx_workspace_members_user ON workspace_members(user_id);
--;;
CREATE INDEX idx_workspace_project_access_ws ON workspace_project_access(workspace_id, user_id);
--;;
CREATE INDEX idx_workspace_teams_team ON workspace_teams(team_id);
--;;
CREATE INDEX idx_wrpd_rp_seq
    ON workflow_return_point_docs(return_point_id, seq);
--;;
CREATE INDEX ix_message_audio_expiry ON message_audio(state, created_at);
--;;
CREATE INDEX ix_message_audio_flow ON message_audio(flow_id);
--;;
CREATE INDEX ix_message_images_expiry ON message_images(state, created_at);
--;;
CREATE INDEX ix_message_images_flow ON message_images(flow_id);
--;;
CREATE UNIQUE INDEX uq_agent_credentials_active ON agent_credentials(agent_id) WHERE revoked_at IS NULL;
--;;
CREATE UNIQUE INDEX uq_agent_enrollments_pending ON agent_enrollments(agent_id) WHERE consumed_at IS NULL AND revoked_at IS NULL;
--;;
CREATE UNIQUE INDEX uq_agent_jobs_active ON agent_jobs(job_id) WHERE status IN('NEW','CLAIMED','STARTED');
--;;
CREATE UNIQUE INDEX uq_ai_groups_owner_default_key ON ai_groups(owner_key, default_key);
--;;
CREATE UNIQUE INDEX uq_ai_groups_owner_name_hash ON ai_groups(owner_key, name_key_hash);
--;;
CREATE UNIQUE INDEX uq_ai_groups_owner_role_group_key ON ai_groups(owner_key, role_group_key);
--;;
CREATE UNIQUE INDEX uq_dtt_global_type
    ON document_type_templates(type_code) WHERE project_id IS NULL;
--;;
CREATE UNIQUE INDEX uq_edb_block ON evidence_delete_bulk_runs(source_doc_id, block_id);
--;;
CREATE UNIQUE INDEX uq_edr_pending_slot ON evidence_delete_requests(pending_slot);
--;;
CREATE UNIQUE INDEX uq_git_merge_session_open
    ON git_merge_session(group_id) WHERE status = 'open';
--;;
CREATE UNIQUE INDEX uq_question_loop_waits_loop_run ON question_loop_waits (loop_run_id);
--;;
CREATE UNIQUE INDEX uq_review_count_exclusions_review ON review_count_exclusions (review_id);
--;;
CREATE UNIQUE INDEX uq_snapshot_pending_owner
 ON snapshot_requests(project_id,group_id,COALESCE(NULLIF(chain_id,''),run_id))
 WHERE status='requested';
--;;
CREATE UNIQUE INDEX uq_test_case_runs_idem ON test_case_runs(case_id, idempotency_key);
--;;
CREATE UNIQUE INDEX uq_test_cases_label ON test_cases(scenario_id, case_label);
--;;
CREATE UNIQUE INDEX uq_test_scenarios_anchor ON test_scenarios(anchor_doc_id);
--;;
CREATE UNIQUE INDEX uq_test_scenarios_card   ON test_scenarios(flow_id, node_key);
--;;
CREATE UNIQUE INDEX uq_wfseq_items_result_doc
    ON workflow_sequence_items (result_doc_id)
    WHERE result_doc_id IS NOT NULL;
--;;
CREATE UNIQUE INDEX ux_ai_providers_system_name
    ON ai_providers(name) WHERE owner_scope = 'system' AND deleted_at IS NULL;
--;;
CREATE UNIQUE INDEX ux_ai_providers_user_name
    ON ai_providers(owner_user_id, name) WHERE owner_scope = 'user' AND deleted_at IS NULL;
--;;
CREATE UNIQUE INDEX ux_ari_inv ON ai_role_invocations(inv_id);
--;;
CREATE UNIQUE INDEX ux_ari_run_launch ON ai_role_invocations(ai_run_id, launch_no);
--;;
CREATE UNIQUE INDEX ux_attachments_doc_filename  ON attachments(doc_id, filename);
--;;
CREATE UNIQUE INDEX ux_attachments_file_path     ON attachments(file_path);
--;;
CREATE UNIQUE INDEX ux_commit_reflections_card_commit ON commit_reflections(group_id, node_key, commit_sha);
--;;
CREATE UNIQUE INDEX ux_conversation_participants_doc_key ON conversation_participants(doc_id, participant_key);
--;;
CREATE UNIQUE INDEX ux_conversation_turns_doc_seq ON conversation_turns(doc_id, seq);
--;;
CREATE UNIQUE INDEX ux_conversation_turns_idem ON conversation_turns(doc_id, idempotency_hash);
--;;
CREATE UNIQUE INDEX ux_doc_types_global
    ON document_types(series, type_code)
    WHERE project_id IS NULL;
--;;
CREATE UNIQUE INDEX ux_doc_types_project
    ON document_types(project_id, series, type_code)
    WHERE project_id IS NOT NULL;
--;;
CREATE UNIQUE INDEX ux_documents_doc_id
    ON documents(doc_id);
--;;
CREATE UNIQUE INDEX ux_graph_card_completions_key
    ON graph_card_completions (run_id, node_key, attempt_id, result_doc_id, generation);
--;;
CREATE UNIQUE INDEX ux_projects_project_name ON projects(project_name);
--;;
CREATE UNIQUE INDEX ux_questions_doc
    ON questions(doc_id) WHERE doc_id IS NOT NULL;
--;;
CREATE UNIQUE INDEX ux_roles_name ON roles(role_name);
--;;
CREATE UNIQUE INDEX ux_teams_name ON teams(name);
--;;
CREATE UNIQUE INDEX ux_tokens_hash ON tokens(hash);
--;;
CREATE UNIQUE INDEX ux_upr_user_project ON user_project_roles(user_id, project_id);
--;;
CREATE UNIQUE INDEX ux_users_email    ON users(email);
--;;
CREATE UNIQUE INDEX ux_users_username ON users(username);
--;;
CREATE VIEW v_tv_open AS
SELECT *
FROM v_tv_progress
WHERE status NOT IN ('approved', 'closed', 'archived');
--;;
CREATE VIEW v_tv_progress AS
SELECT
    d.doc_id,
    d.project_id,
    d.module,
    d.group_id,
    d.title,
    d.status,
    d.tv_type,
    d.pass_criteria,
    d.worker_tier,
    json_extract(d.meta, '$.tv_clear_scope')     AS tv_clear_scope,
    json_extract(d.meta, '$.tv_progress')        AS tv_progress_note,
    json_extract(d.meta, '$.tv_baseline_doc_id') AS tv_baseline_doc_id,
    json_extract(d.meta, '$.tv_re_run_reason')   AS tv_re_run_reason,
    COUNT(ts.id)                                  AS scenario_total,
    SUM(CASE WHEN ts.disabled = 0 THEN 1 ELSE 0 END)
                                                  AS scenario_active,
    SUM(CASE WHEN ts.result IS NOT NULL AND ts.disabled = 0 THEN 1 ELSE 0 END)
                                                  AS scenario_done,
    SUM(CASE WHEN ts.result = 'pass' AND ts.disabled = 0 THEN 1 ELSE 0 END)
                                                  AS scenario_pass,
    SUM(CASE WHEN ts.result = 'fail' AND ts.disabled = 0 THEN 1 ELSE 0 END)
                                                  AS scenario_fail,
    d.owner_id,
    d.created_at,
    d.updated_at
FROM documents d
LEFT JOIN tv_scenarios ts ON ts.tv_doc_id = d.doc_id
WHERE d.tv_type IS NOT NULL
GROUP BY d.doc_id;
--;;
CREATE TRIGGER agent_credentials_no_delete BEFORE DELETE ON agent_credentials BEGIN SELECT RAISE(ABORT,'credential history cannot be deleted'); END;
--;;
CREATE TRIGGER agents_location_immutable BEFORE UPDATE OF location ON agents WHEN NEW.location<>OLD.location BEGIN SELECT RAISE(ABORT,'agent location is immutable'); END;
--;;
CREATE TRIGGER agents_owner_immutable BEFORE UPDATE OF owner_user_id ON agents
WHEN NEW.owner_user_id IS NOT OLD.owner_user_id
BEGIN SELECT RAISE(ABORT,'agent owner is immutable'); END;
--;;
CREATE TRIGGER trg_aur_group_deleted AFTER DELETE ON groups
BEGIN DELETE FROM attachment_upload_requests WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_chat_card_followups_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM chat_card_followups WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_chat_card_role_audit_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM chat_card_role_audit WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_chat_card_setting_audit_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM chat_card_setting_audit WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_chat_placed_cards_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM chat_placed_cards WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_edb_group_deleted AFTER DELETE ON groups
BEGIN DELETE FROM evidence_delete_bulk_runs WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_edc_request_deleted AFTER DELETE ON evidence_delete_requests
BEGIN DELETE FROM evidence_delete_claims WHERE request_id = OLD.request_id; END;
--;;
CREATE TRIGGER trg_edr_group_deleted AFTER DELETE ON groups
BEGIN DELETE FROM evidence_delete_requests WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_assignment_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_root_bindings WHERE group_id = OLD.group_id; DELETE FROM graph_assignments WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_card_numbers_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_card_numbers WHERE group_id = OLD.group_id; DELETE FROM graph_card_counters WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_command_group_deleted AFTER DELETE ON groups
BEGIN DELETE FROM graph_run_command_requests WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_definitions_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_draft_edges WHERE group_id = OLD.group_id; DELETE FROM graph_draft_nodes WHERE group_id = OLD.group_id; DELETE FROM graph_drafts WHERE group_id = OLD.group_id; DELETE FROM graph_revision_edges WHERE group_id = OLD.group_id; DELETE FROM graph_revision_nodes WHERE group_id = OLD.group_id; DELETE FROM graph_revisions WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_exec_attempt_deleted AFTER DELETE ON graph_node_attempts BEGIN DELETE FROM graph_attempt_runs WHERE attempt_id = OLD.attempt_id; END;
--;;
CREATE TRIGGER trg_graph_layout_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_identity_rows WHERE group_id = OLD.group_id; DELETE FROM graph_identity_records WHERE group_id = OLD.group_id; DELETE FROM graph_retired_node_keys WHERE group_id = OLD.group_id; DELETE FROM graph_viewports WHERE group_id = OLD.group_id; DELETE FROM graph_node_positions WHERE group_id = OLD.group_id; DELETE FROM graph_flow_guards WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_lines_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_line_mainlines WHERE group_id = OLD.group_id; DELETE FROM graph_line_pins WHERE group_id = OLD.group_id; DELETE FROM graph_line_edge_order WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_node_attempts_run_deleted AFTER DELETE ON graph_runs BEGIN DELETE FROM graph_node_attempts WHERE run_id = OLD.run_id; END;
--;;
CREATE TRIGGER trg_graph_node_commands_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_commands WHERE group_id = OLD.group_id; DELETE FROM graph_node_command_runs WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_node_documents_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_documents WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_node_memos_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_memos WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_node_role_init_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_role_init WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_node_role_slots_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_role_slots WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_node_settings_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_settings WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_node_settings_version_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_settings_version WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_node_title_states_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_node_title_states WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_recovery_group_deleted AFTER DELETE ON groups
BEGIN
    DELETE FROM graph_recovery_requests WHERE group_id = OLD.group_id;
    DELETE FROM graph_recovery_inputs WHERE group_id = OLD.group_id;
END;
--;;
CREATE TRIGGER trg_graph_runs_group_deleted AFTER DELETE ON groups BEGIN DELETE FROM graph_propagations WHERE run_id IN (SELECT run_id FROM graph_runs WHERE group_id = OLD.group_id); DELETE FROM graph_run_events WHERE run_id IN (SELECT run_id FROM graph_runs WHERE group_id = OLD.group_id); DELETE FROM graph_run_token_map WHERE run_id IN (SELECT run_id FROM graph_runs WHERE group_id = OLD.group_id); DELETE FROM graph_node_runs WHERE run_id IN (SELECT run_id FROM graph_runs WHERE group_id = OLD.group_id); DELETE FROM graph_run_policy_entries WHERE run_id IN (SELECT run_id FROM graph_runs WHERE group_id = OLD.group_id); DELETE FROM graph_runs WHERE group_id = OLD.group_id; END;
--;;
CREATE TRIGGER trg_graph_stage_assignments_attempt_deleted AFTER DELETE ON graph_node_attempts BEGIN DELETE FROM graph_stage_assignments WHERE attempt_id = OLD.attempt_id; END;
--;;
CREATE TRIGGER trg_graph_viewports_user_deleted AFTER DELETE ON users BEGIN DELETE FROM graph_viewports WHERE user_id = OLD.user_id; END;
--;;
CREATE TRIGGER trg_pars_project_deleted AFTER DELETE ON projects
BEGIN DELETE FROM project_attachment_request_settings WHERE project_id = OLD.project_id; END;
