"""Run admission (`admission.py`).

One question: **may this AI run start, and with what?** Provider resolution and
capability/pin checks, the group worktree guard, the group AI lease (acquire at start,
orphan reclamation at boot, manual force-release), token issue, the run object's
initialization, and `start_run` itself -- plus the per-hop policy `start_run` needs to
answer that question for a continuation hop: which provider this hop gets, which
override/note applies to it, how long it may run, how many restarts it may spend.

`start_run` knew all of this before too; the review's point is that it knew it *mixed
into* the registry, the oracles and the worker. Those are now separate modules this one
calls, so the file reads as one policy instead of a service prologue.
"""

from __future__ import annotations

import json
import threading
from flowgate.ai.providers.lifecycle import guard as provider_lifecycle_guard
import time
from pathlib import Path
from datetime import datetime, timedelta
from typing import Callable, Optional

from fastapi import HTTPException
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.ai.invoke.repository import ai_run_identity
# Initialize recovery DB dependencies before callers can temporarily override connection.get_store.
from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.infra.db import connection as db_connection
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.document.repository import document_reviews as db_document_reviews
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.ai.invoke.repository import chat_ai_leases as db_chat_ai_leases
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.interaction.chat.repository import user_chat_source_access as db_source_access
from flowgate.infra.db.connection import now_iso
from flowgate.delivery.gate.merge import review as git_service
from flowgate.ai.prompt import invoke_mention as invoke_mention_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.ai.invoke import chat_run_hooks
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.infra.storage import paths as storage_paths

# Neither `chain` nor `worker` is imported as a sibling module here (both are also
# local variable names in this file): chain.py itself reaches admission, and finalize.py
# (which chain.py reaches) reaches worker, so an admission -> chain or admission ->
# worker import would close a cycle. The one function this module used to reach on each
# (`_provider_brief`, `_absolute_cap_sec`) now lives on their real owner -- `oracle`
# (a pure formatter, §16) and `runtime` (the parameter block, §13) -- neither of which
# admission's own callers create a path back through.
from flowgate.ai.invoke.engine import carryover
from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    CHAIN_MEMBER_HOP_KINDS,
    HOP_TIMEOUT_SEC,
    PROVIDER_UNAVAILABLE_CODE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    RESTART_MAX_ATTEMPTS_DEFAULT,
    REVIEW_HOP_KIND,
    REVIEW_LOOP_SWEEP_GRACE_SEC,
    REVIEW_LOOP_ORPHAN_TTL_SEC,
    REWORK_HOP_KIND,
    STEP_TIMEOUT_MAX_SEC,
    STEP_TIMEOUT_MIN_SEC,
    WORK_HOP_KIND,
    HandoffGate,
    _absolute_cap_sec,
    _http_error,
    _note_issued_prompt,
    _note_issued_raw_token,
    _runs_lock,
    _svc,
    admission_run_id,
    logger,
    prompt_digest,
)

from flowgate.ai.invoke.engine.admission_guards import (
    CONFLICT_MENTION_MAX_CHARS,
    _WORKTREE_UNAVAILABLE_COPY,
    _RUN_ID_COLLISION_COPY,
    _GATE_LOST_MESSAGE,
    _abort_handoff,
    _is_group_worktree,
    PROJECT_SCOPED_ACTION_SCOPES,
    _is_project_scoped_run,
    _require_group_worktree,
    _INITIAL_SYNC_SAFE_SKIP_REASONS,
    _INITIAL_SOURCE_SYNC_FAILED_COPY,
    _worker_source_kind,
    _ensure_initial_source_sync,
)
from flowgate.ai.invoke.engine.admission_recovery import (
    _record_orphaned_lease_run,
    _reclaim_orphan_lease_token,
    _recover_graph_lease_row,
    _startup_recover_graph_leases,
    _recover_orphan_group_lease_row,
    _restart_held_run_ids,
    startup_recovery_started_at,
    _utc_instant,
    review_loop_owner,
    review_loop_owner_evidence,
    _review_loop_sweep_lock,
    sweep_unowned_review_loops,
    _close_orphan_review_loop,
    _startup_recover_orphan_review_loops,
    resume_remote_held_recovery,
    startup_recover_leases,
    force_release_group_lease,
)
from flowgate.ai.invoke.engine.admission_register import (
    resolve_pinned_provider_name,
    _record_lease_admission_rejected,
    _write_lease_admission_rejected,
    _refuse_frozen_group,
    _card_register_refusal,
    _register_run,
    _bind_review_loop_first_hop,
    _card_refusal_detail,
)
from flowgate.ai.invoke.engine.admission_hops import (
    db_wfseq,
    work_plan_attachment_service,
    _continuation_docs_target,
    _normalized_instruction_mode,
    _instruction_mode_fallback_applied,
    _resolve_timeout_sec,
    _deadline_iso,
    _call_issue_builder,
    _hop_item_seq_or_none,
    _inject_hop_notes,
    _sequence_item_by_seq,
    resolve_stored_step_note,
    _resolve_continuation_hop_provider,
    _paired_report_row,
    _hop_worker_item_seq,
    _hop_worker_rows,
    continuation_hop_item_seq,
    stored_hop_provider,
    _resolve_continuation_hop_override,
    _resolve_continuation_hop_note,
    _chat_start_seq,
    _chat_start_tree,
)
from flowgate.ai.invoke.engine import admission_recovery
from flowgate.ai.invoke.engine.admission_start_admit import _start_select_provider, _start_acquire_lease
from flowgate.ai.invoke.engine.admission_start_launch import (
    _start_issue_token,
    _start_prepare_run,
    _start_launch_run,
)


# Rebound module state of admission_recovery, read live there rather than as a stale copy.
_LIVE_RECOVERY_STATE = ("_startup_recovery_before", "_review_loop_sweep_candidates")


def __getattr__(name: str):
    if name in _LIVE_RECOVERY_STATE:
        return getattr(admission_recovery, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ── Start ───────────────────────────────────────────────────────

def list_runtime_providers(project_id: str, user_id: Optional[str] = None) -> dict:
    """Safe effective-provider view for ordinary document readers. The default is the
    caller's own default AI when this project can run it (the earlier change the discussion )."""
    effective = (ai_settings_service.resolve_effective(project_id, user_id) if user_id
                 else ai_settings_service.resolve_effective(project_id))
    # the caller's own runnable (remote CLI, Agent-assigned) AI are
    # offered after the system AI -- the chat composer, card settings and start dialogs all
    # read this list. The caller's default may be one of them.
    personal = ai_settings_service.personal_selectable(user_id)
    # flowgate.v02test.0025: in the caller's display order (AI 관리 list) when they saved one. Only
    # the order of this list changes -- the default and every fallback chain stay as they were.
    providers = ai_settings_service.apply_user_order(user_id, (effective.get("providers") or []) + personal)
    # flowgate.v02test.0096: each brief says whose AI it is ("user" = the caller's own, "system" = a system AI), so
    # the composer's AI picker can group 내 AI / 시스템 AI. Display only; nothing secret rides on it.
    personal_ids = {p.get("id") for p in personal}
    return {
        "ok": True,
        "project": project_id,
        "providers": [{**oracle._provider_brief(provider),
                       "owner": "user" if provider.get("id") in personal_ids else "system"}
                      for provider in providers],
        "default_provider_id": (ai_settings_service.personal_default_id(user_id, personal)
                                or effective.get("default_provider_id")),
        # the only metadata endpoint every execution
        # dialog already calls, so this is the SSOT for the client-side max/min instead of
        # a screen fetching /system/settings (system.settings.manage-gated, out of reach
        # for an ordinary document reader).
        "execution_policy": ai_execution_policy_service.execution_policy_payload(user_id),
    }


from flowgate.ai.roles import invocations as role_invocations


def _refuse_unavailable_stored_provider(provider_id, doc_ref, item_seq, origin, graph_exec_id, card_reason=None):
    # F138: a card run's refused personal AI names its owner's cause (owner_no_project_access, ...) instead of
    # the generic stored_provider_not_selectable, so the card [상세] tells the real reason.
    detail = {
        "requested_provider_id": provider_id,
        "stored_provider_id": provider_id,
        "selected_provider_source": "stored_sequence",
        "doc_ref": doc_ref,
        "stored_provider_item_seq": item_seq,
        "reason": card_reason or "stored_provider_not_selectable",
    }
    exc = _http_error(422, PROVIDER_UNAVAILABLE_CODE, PROVIDER_UNAVAILABLE_MESSAGE, **detail)
    logger.warning("stored provider admission refused: %s", detail, extra=detail)
    refusal_origin = dict(origin or {})
    refusal_origin["requested_ai_id"] = provider_id
    # The journal stores the refusal message, so include its structured context there.
    # Keep the public unavailable message unchanged and use the existing dedup marker.
    role_invocations.refused(
        refusal_origin,
        _http_error(422, PROVIDER_UNAVAILABLE_CODE, json.dumps(exc.detail, ensure_ascii=False)),
        graph_exec_id,
    )
    exc._role_refusal_recorded = True
    raise exc


@role_invocations.admission
@graph_execution_hooks.admission
def start_run(
    *,
    project_id: str,
    module: Optional[str],
    group_id: str,
    doc_ref: str,
    action_scope: str,
    mode: str,
    continuation_target_seq: Optional[int],
    continuation_review_mode: bool,
    continuation_instruction_mode: Optional[str],
    continuation_locale: Optional[str],
    issued_to: str,
    api_base_url: str,
    mention_builder: Callable[[str, str], Optional[str]],
    continuation_to_end: bool = False,
    provider_id: Optional[str] = None,
    requested_ai_group_id: Optional[str] = None,
    continuation_reworker_provider_id: Optional[str] = None,
    provider_pinned: Optional[bool] = None,
    issue_builder: Optional[Callable[[], dict]] = None,
    merge_id: Optional[int] = None,
    completion_oracle: Optional[Callable[[], bool]] = None,
    # Internal Q-answer policy only: bounded independent startup candidates and an
    # item-owner CAS probe. Ordinary explicit provider choices stay single-provider.
    responder_startup_policy: Optional[dict] = None,
    # item_seq (as str, JSON-body keys) -> provider_id, chosen in
    # ContinuousWorkDialog's per-step override table. Session-scoped — this run's start
    # request is the only place it lives; never persisted (Q&A: session-scoped o1).
    continuation_provider_overrides: Optional[dict] = None,
    # handoff-note tab values — a common note for every hop and/or item_seq -> note
    # overrides for individual hops. Never persisted (the design: session-scoped, like the
    # provider overrides above).
    continuation_default_note: Optional[str] = None,
    continuation_note_overrides: Optional[dict] = None,
    # an unmanned continuous chain is made of a fresh run per hop.
    # These internal handoff values keep display progress at chain lifetime while
    # docs_target/docs_reached retain their existing per-run judging semantics.
    chain_id: Optional[str] = None,
    chain_docs_target: Optional[int] = None,
    chain_docs_reached: Optional[int] = None,
    # the ai_direct chain's per-item_seq N/T auto-approve selection. Rides
    # the run (session-scoped, like the provider/note overrides above) so every hop's
    # provider resolution / docs_target counting / worker item_seq folding agrees with the
    # SAME selection the user made once at the start of the chain.
    continuation_auto_approve_item_seqs: Optional[list] = None,
    # + the earlier implementation: THIS RUN's wall-clock budget in seconds,
    # picked either in ContinuousWorkDialog's duration section (a continuous hop) or in
    # AiInvokeDialog's time section (a single rejection rework). The `continuation_` prefix is
    # a misnomer kept on purpose — renaming it would move a route field, this argument, an
    # ai_invoke_paused_chains column and a client prop at once, which the earlier implementation rules out of
    # scope. Read it as "the run's budget pick", not as "continuous only".
    # Session-scoped like the provider/note overrides above — never persisted outside the
    # paused-chain row a continuous pause snapshots it into. None (or a value outside
    # STEP_TIMEOUT_MIN_SEC..STEP_TIMEOUT_MAX_SEC) falls back to the mode's own default:
    # HOP_TIMEOUT_SEC for continuous, the per-document formula for single.
    continuation_step_timeout_sec: Optional[int] = None,
    # flowgate.default.0443 T0002 (R0001): the dialog's "재시작 횟수" pick — how many times
    # a no-output hop retries on the SAME step-assigned provider (never a different one).
    # Session-scoped like the fields above; None or an unrecognized value falls back to
    # RESTART_MAX_ATTEMPTS_DEFAULT.
    continuation_restart_max_attempts: Optional[int] = None,
    # a Graph node's card setting (restarts) for its single 'new' run --
    # the no-output restarts on the SAME provider, resolved exactly like the continuous pick
    # above. None (every other caller) keeps a single run one-shot, as before.
    node_restart_max_attempts: Optional[int] = None,
    graph_exec_id: Optional[str] = None,
    graph_attempt_id: Optional[str] = None,
    # (P-1): a card call's origin (purpose, role, assignment target) kept on the run memory
    # for the role invocation record. Internal only; no route passes it.
    invocation_origin: Optional[dict] = None,
    # 0414 P0007: the [검수] tab's two session-scoped maps — mode-aware worker item_seq ->
    # review count, and -> reviewer provider_id. They ride the RUN (never a token), exactly
    # like the provider/note maps, and are snapshotted into the paused row so a resume or a
    # hop handoff keeps reviewing with the same selection (DB0009).
    continuation_review_count_overrides: Optional[dict] = None,
    continuation_reviewer_overrides: Optional[dict] = None,
    document_review_loop: Optional[dict] = None,
    # Present only for a fresh top-level review route request. Internal review-loop hops
    # omit it, which keeps their REVIEW<->REWORK handoff semantics outside this gate.
    review_intent: Optional[str] = None,
    # A single-request acknowledgement. It is intentionally never persisted or forwarded.
    capability_warning_ack: Optional[bool] = None,
    # a chat call's own account of how the browser picked provider_id
    # (user_pick / stored / last_answered / default_fallback; validated by the route). Recorded
    # on the run only -- provider selection never reads it.
    client_provider_origin: Optional[str] = None,
    # a chat call's screen (mobile / desktop; validated by the route). Fixed on the chat token and kept on
    # the run record; flowgate.account.identity.tokens.client_device reads it.
    client_device: Optional[str] = None,
    # F175-11: the mode the chat screen showed (validated by the route). Admission takes the narrower of it and the
    # stored mode (token_service.narrow_chat_mode); it never widens the grant. Chat only.
    client_source_access_mode: Optional[str] = None,
    # only meaningful for
    # action_scope="resolve_conflict" — whether THIS hop is the merge review's
    # explicit [수정 적용] conversation turn (vs. the ordinary resolve/[반려] retry/
    # propose-only question runs that share the same action_scope), and whether
    # the human additionally chose [테스트 편집 포함 재지시]. Both ride the run the
    # same way merge_id already does (never persisted outside this row), and are
    # the run-start half of the bound write-plan contract (Q&A on the earlier implementation) — the
    # other half, `write_plan` itself, arrives later via `record_run_write_plan`
    # once the worker's write-plan submission endpoint is called.
    write_requested_by_human: bool = False,
    allow_test_edits: bool = False,
    # work / review / rework. A review or rework hop makes no document, so
    # the chain counters do not move for it — this is what lets a card say WHAT is running
    # instead of reporting a frozen progress number.
    hop_kind: str = WORK_HOP_KIND,
    # True only for the call interaction.chat.runtime.card_followup makes when a card run stops: while a card
    # holds the Flow it is refused (and retried) instead of being taken as a read chat. Internal only.
    chat_followup: bool = False,
) -> dict:
    """Admit and launch a run. mention_builder(raw_token, scratch_dir) builds the
    worker mention through the exact token_routes path so the prompt the AI reads
    is byte-identical to the copy-mention flow (the raw token never leaves the
    server — it is consumed only as the run's FLOWGATE_TOKEN env).

    completion_oracle (0248 B0001): a caller-supplied "did the work land?" predicate for
    runs whose result is NOT a new document, so the document-reach oracle cannot see it.
    The Q&A [Request AI answer] run writes an answer row onto an existing document — under
    the document oracle it would settle as outcome='none' (docs_reached 0 < docs_target 1)
    no matter how well the worker did. Supplying an oracle switches the run to that scoped
    judge and pins docs_target to 0, mirroring the resolve_conflict branch below.

    0259 B0001: that opt-in is now only an OVERRIDE. A scope that produces no document gets
    its default judge from `_SCOPE_PROBES` here in the engine, so forgetting to pass one no
    longer silently falls back to the unreachable document oracle."""
    # The body runs as phases (admission_start_admit, admission_start_launch). Each takes the
    # locals so far and returns its own; the run record below is built from what they leave.
    _ns = dict(locals(), graph_execution_hooks=graph_execution_hooks, db_source_access=db_source_access,
               _refuse_unavailable_stored_provider=_refuse_unavailable_stored_provider)
    for _phase in (_start_select_provider, _start_acquire_lease, _start_issue_token, _start_prepare_run):
        _ns.update(_phase(**_ns))
    (
        provider_id, provider_pinned, document_review_loop, continuation_instruction_mode,
        continuation_auto_approve_item_seqs, graph_attempt_id, chain_id, chain_docs_target,
        chain_docs_reached, completion_oracle, requested_continuation_instruction_mode,
        graph_loop_state, author_revision, initial_stage, chain, chain_source, selected_provider_source,
        read_chat, execution_nonce, started_at, run_id, baseline_seq, target_to_end, scope_oracle_run,
        docs_target, issue, mention, review_admission_superseded_review_id, message_image_context,
        prompt_audit, carryover_record, _prompt_final_length, _prompt_final_sha256, oracle_scope,
        scratch, source_root, review_count_overrides, reviewer_overrides, hop_item_seq,
        hop_review_count, hop_reviewer_provider_id, timeout_sec, test_execution_budget,
        chat_timeout_sec, node_restart_open,
    ) = map(_ns.get, (
        "provider_id", "provider_pinned", "document_review_loop", "continuation_instruction_mode",
        "continuation_auto_approve_item_seqs", "graph_attempt_id", "chain_id", "chain_docs_target",
        "chain_docs_reached", "completion_oracle", "requested_continuation_instruction_mode",
        "graph_loop_state", "author_revision", "initial_stage", "chain", "chain_source",
        "selected_provider_source", "read_chat", "execution_nonce", "started_at", "run_id",
        "baseline_seq", "target_to_end", "scope_oracle_run", "docs_target", "issue", "mention",
        "review_admission_superseded_review_id", "message_image_context", "prompt_audit",
        "carryover_record", "_prompt_final_length", "_prompt_final_sha256", "oracle_scope", "scratch",
        "source_root", "review_count_overrides", "reviewer_overrides", "hop_item_seq",
        "hop_review_count", "hop_reviewer_provider_id", "timeout_sec", "test_execution_budget",
        "chat_timeout_sec", "node_restart_open",
    ))
    run = {
        "test_execution_budget": test_execution_budget,
        "graph_exec_id": graph_exec_id,
        "graph_attempt_id": graph_attempt_id,
        "invocation_origin": dict(invocation_origin) if invocation_origin else None,
        "graph_review_run_ids": (graph_loop_state or {}).get("review_run_ids") or [],
        "run_id": run_id,
        "execution_nonce": execution_nonce,
        "status": "running",
        "mode": mode,
        "project_id": project_id,
        "requested_ai_group_id": requested_ai_group_id,
        "continuation_reworker_provider_id": continuation_reworker_provider_id,
        "module": module,
        "group_id": group_id,
        "doc_ref": doc_ref,
        "docs_target": docs_target,
        # chain-lifetime progress, carried across the per-hop runs an
        # unmanned continuous chain is made of (docs_* stay per-hop judging values).
        "chain_id": chain_id,
        "chain_docs_target": int(chain_docs_target or 0),
        "chain_docs_reached": int(chain_docs_reached or 0),
        "chain_docs_accounted": False,
        "baseline_seq": baseline_seq,
        "timeout_sec": timeout_sec,
        "chat_timeout_policy": action_scope == "chat",
        "chat_timeout_sec": chat_timeout_sec,
        # [hop budget]: the wall-clock the budget actually lands on. Until now the
        # limit appeared in NO response at all, so "did it die on the clock?" could only be
        # answered by re-deriving the formula from logs — which is exactly the work the review had
        # to do (and got wrong on its first pass).
        "deadline_at": _deadline_iso(started_at, timeout_sec) if timeout_sec else None,
        # ── the earlier implementation: two clocks, kept apart by name ───────────────────────
        # `timeout_sec` / `deadline_at` above keep their exact stored meaning and are
        # read from here on as the NO-PROGRESS threshold: the EARLIEST this run may be
        # stopped, and only if it shows nothing new for that long. The ceiling below is
        # the latest it can possibly run, progress or not. Both live in memory on
        # purpose — the column and the migration belong to the earlier implementation.
        "absolute_cap_sec": chat_timeout_sec if action_scope == "chat" else _absolute_cap_sec(),
        "absolute_deadline_at": (_deadline_iso(started_at, chat_timeout_sec) if chat_timeout_sec else None) if action_scope == "chat" else _deadline_iso(started_at, _absolute_cap_sec()),
        "stall_anchor_mono": None,     # start of the current no-progress window
        "last_progress_mono": None,    # None = nothing was ever observed to move
        "last_progress_at": None,
        "last_progress_signal": None,
        "progress_observations": 0,
        # a separate, weaker liveness watermark -- document/source progress
        # AND subprocess churn both write here, but only document/source resets
        # `stall_anchor_mono` above. Diagnostics/UI read this, never the watchdog gate.
        "last_activity_at": None,
        "last_activity_signal": None,
        "activity_observations": 0,
        "watchdog_kill": None,         # raw, monotonic, process-local
        # 3-1: the durable reading of the above, resolved once at finalize.
        # These two are what the row, the detail response and the next rework prompt read.
        "timeout_kind": None,
        "timeout_diagnosis": None,
        "stdout_tail": None,
        "stderr_tail": None,
        "provider": None,
        "provider_id": None,
        # Immutable selection evidence. provider_id/provider may move during fallback.
        "requested_provider_id": chain[0].get("id") if chain else None,
        "attempt_no": 0,
        "fallback_history": [],
        "register_errors": [],
        "tool_call_misses": 0,
        "turn_limit_exhausted": False,
        "oracle_mismatch": False,
        "started_at": started_at,
        "started_mono": time.monotonic(),
        "attempt_started_mono": time.monotonic(),
        "cancel_event": threading.Event(),
        "proc": None,
        "timed_out": False,
        "end_reason": None,
        "exit_code": None,
        "last_message": None,
        "last_message_received": False,
        "outcome": None,
        "docs_reached": 0,
        "reached_doc_ids": [],
        "source_dirty": None,
        "source_dirty_files": [],
        "scratch_dir": str(scratch),
        # the token-owned scratch this hop's own token issue was
        # minted with -- the SSOT the CLI worker's FLOWGATE_SCRATCH env and any /inbox
        # doc_path submission must agree on. Distinct from "scratch_dir" above (the
        # run-internal scratch: TMP/TEMP/TMPDIR, provider output, retained diagnostics),
        # which keeps its existing meaning untouched.
        "token_scratch_dir": issue["scratch_dir"],
        "message_image_context": message_image_context,
        "scratch_retained": None,
        "duration_ms": None,
        "finished_at": None,
        "dirty_baseline": _svc()._git_status_paths(source_root),
        "source_root": str(source_root) if source_root else None,
        # a chat run's start content as an isolated-index Git
        # tree. finalize diffs it against the end tree, so the run's change summary is
        # measured by FlowGate -- never reported by the model. None for every other scope.
        # no longer taken here. Hashing the whole worktree inside this
        # request (twice: here and again in the chat start hook) kept /ai-invoke/start from
        # answering within the browser's 30s on a cold file cache; the browser reported
        # "could not call the AI" and the run went on unseen. The worker takes it after the
        # gate opens and before any provider starts (worker._prepare_chat_start_tree).
        "source_start_tree": None,
        # the conversation head this chat run started from. Its command
        # and change rows are anchored after it until the run's reply turn lands, and
        # stay there when the run ends without one. None for every other scope.
        "chat_start_seq": _chat_start_seq(action_scope, doc_ref),
        "lease_scope": "conversation" if read_chat else "group",
        "observed_during_card_run": db_chat_ai_leases.observation(run_id) if read_chat else False,
        "api_base_url": api_base_url,
        # ( 2/3.3): operator_api_base is a one-time sanitized snapshot
        # of this same value, taken here at run start. transport_api_base starts empty
        # -- it is filled once, by whichever of the six mediated self-HTTP calls opens
        # first inside THIS hop (ai_invoke/provider_api.py's _sanitize_diagnostic_base).
        "operator_api_base": provider_api._sanitize_diagnostic_base(api_base_url),
        "transport_api_base": None,
        # which _resolve_transport_api_base branch produced
        # transport_api_base above -- set together with it, at the same hop-first-wins
        # call sites in worker.py.
        "transport_fallback_kind": None,
        "last_tool_name": None,
        "last_tool_status": None,
        "last_tool_error": None,
        "api_turns_used": None,
        "model_http_calls": 0,
        "model_last_http_status": None,
        "tool_calls_received": 0,
        "tool_calls_executed": 0,
        "chain_source": chain_source,
        "selected_provider_source": selected_provider_source,
        "client_provider_origin": client_provider_origin,
        "client_device": client_device if action_scope == "chat" else None,
        "fallback_allowed": selected_provider_source == "project_default",
        "action_scope": action_scope,
        # The settings marker is cleared before the worker starts. Keep the winning
        # token's identity so Graph reads can report the mode after that commit.
        "chat_edit_once_token_id": issue["token_id"] if issue.get("one_shot_claimed") else None,
        # Top-level review provenance while the run is live. Finished review provenance
        # remains append-only in document_reviews via review_run_id and row ordering.
        "review_intent": review_intent,
        "review_admission_superseded_review_id": review_admission_superseded_review_id,
        # did the ENGINE plant this run's completion oracle, or did the
        # caller hand one in? Computed at the top of start_run and, until now, discarded —
        # which left `completion_oracle is not None` an unconditional retry block for every
        # scoped run. That is the fourth gate the review did not name.
        "scope_oracle_run": scope_oracle_run,
        # which judge the CURRENT hop is measured by and
        # for which token it took its baseline. The worker re-makes the judge at each loop
        # hop (oracle.refresh_hop_oracle) and finalize reads these to tell a hop-fresh
        # verdict from a stale one before it lets a run scratch be deleted.
        "oracle_scope": oracle_scope,
        "oracle_hop_kind": (
            initial_stage if document_review_loop is not None else hop_kind
        ) if scope_oracle_run else None,
        "oracle_token_id": issue.get("token_id") if scope_oracle_run else None,
        # what was (or was not, and why) carried into this
        # run's token scratch — counts and reasons only, never file contents.
        "carryovers": [carryover_record] if carryover_record else [],
        "target_to_end": target_to_end,
        "continuation_instruction_mode": (
            continuation_instruction_mode if mode == "continuous" else None
        ),
        # the per-item_seq N/T auto-approve selection rides the run the same
        # way instruction_mode does, so every hop's provider/note/docs-target logic re-reads
        # the SAME selection the user made once at the start of the chain.
        "continuation_auto_approve_item_seqs": (
            continuation_auto_approve_item_seqs if mode == "continuous" else None
        ),
        # ── the earlier implementation items 2/3/5: values for judging this hop after the fact ───────
        # The mode as the request sent it / as the server read it / whether normalisation
        # actually fired. Keeping the three apart is what separates "the user picked
        # auto_approved" from "the entry point omitted it and the server chose instead".
        "continuation_instruction_mode_requested": (
            requested_continuation_instruction_mode if mode == "continuous" else None
        ),
        "continuation_instruction_mode_normalized": (
            continuation_instruction_mode if mode == "continuous" else None
        ),
        "continuation_instruction_mode_fallback_applied": bool(
            mode == "continuous"
            and _instruction_mode_fallback_applied(requested_continuation_instruction_mode)
        ),
        # The document type of the slot this hop's worker actually filled, plus the item_seq
        # of N/T the server auto-handled. advance_workflow reports it (not every builder does).
        "worker_document_type": issue.get("worker_document_type"),
        "auto_handled_item_seqs": list(issue.get("auto_handled_item_seqs") or []),
        # How the handoff note resolved, plus its length/hash. The text is not stored.
        **prompt_audit,
        "prompt_final_length": _prompt_final_length,
        "prompt_final_sha256": _prompt_final_sha256,
        # the retry rebuilds this hop's prompt from scratch when the token
        # has to be reissued, and a prompt is only correct in the locale the chain chose.
        "continuation_locale": (
            continuation_locale
            if (mode == "continuous" or action_scope == "resolve_conflict")
            else None
        ),
        # (Q153 opt-1): the per-step override map rides on the run so each
        # re-spawned hop can re-apply it (it never touches a token; it is session-scoped).
        "continuation_provider_overrides": (
            continuation_provider_overrides if mode == "continuous" else None
        ),
        # retry code never replays the priority tiers. The finalized chain head is
        # the single source of truth for this hop, regardless of whether it came from a step
        # override, a human pin, a stored row, a header default, or a doc-type assignment.
        # a scope-oracle rework run needs the same head on the record, or
        # `_retry_provider_chain` returns [] and the loop ends as
        # "providers_exhausted_for_retry" with every gate above it already open. The 0435
        # contract is untouched: attempt 1 retries exactly once on THIS provider and
        # never switches to another. `_stop_reason_text` reads the name back for the human
        # sentence.
        "continuation_selected_provider_id": (
            chain[0].get("id")
            if chain and (
                mode == "continuous"
                or oracle._scope_oracle_retry_open(mode, action_scope, scope_oracle_run)
                or oracle._review_hop_recovery_open(mode, action_scope, scope_oracle_run, hop_kind)
                or node_restart_open
            )
            else None
        ),
        "continuation_selected_provider_name": (
            chain[0].get("name")
            if chain and (
                mode == "continuous"
                or oracle._scope_oracle_retry_open(mode, action_scope, scope_oracle_run)
                or oracle._review_hop_recovery_open(mode, action_scope, scope_oracle_run, hop_kind)
                or node_restart_open
            )
            else None
        ),
        # the handoff-note bundle rides the run forward the same way the
        # provider override map does, so a re-spawned hop (_maybe_auto_resume_hop ->
        # _spawn_auto_resume) can re-apply it. Session-scoped — never persisted on a token.
        "continuation_note_overrides": (
            continuation_note_overrides if mode == "continuous" else None
        ),
        "continuation_default_note": (
            continuation_default_note if mode == "continuous" else None
        ),
        # the budget PICK rides the run forward the same way the
        # provider/note selections do, so a re-spawned hop (auto-resume, or a resume after a
        # user pause) re-applies the same choice instead of silently falling back to
        # HOP_TIMEOUT_SEC. Session-scoped — never persisted outside a paused-chain snapshot.
        #
        # no longer blanked on a single run. This read
        # `continuation_step_timeout_sec if mode == "continuous" else None`, so a single run
        # forgot the ORIGIN of its own budget the instant it started — get_run_record showed
        # a 4-hour timeout_sec with nothing to say where it came from. The value only ever
        # LEAVES this dict through continuous-chain code (_maybe_auto_resume_hop /
        # _spawn_auto_resume / _apply_stop_row), and _apply_stop_row returns on
        # `mode != "continuous"` at its first line, so a single run still writes no
        # ai_invoke_paused_chains row and still queues no auto-resume hop. Keeping the value
        # is a record of the user's pick, not a new execution path.
        "continuation_step_timeout_sec": continuation_step_timeout_sec,
        # flowgate.default.0443 T0002 (R0001): the dialog's "재시작 횟수" pick, carried
        # the same way the budget pick above is — read by attempts_max below and by every
        # pause/resume/handoff snapshot that already threads continuation_step_timeout_sec.
        "continuation_restart_max_attempts": (
            continuation_restart_max_attempts if mode == "continuous" else None
        ),
        # defect ③: the header default provider pin rides the run too. Without it a
        # re-spawned hop that has NO per-step override lost the user's chosen default and fell
        # back to the doc-type assignment / project default chain — contradicting the
        # "default: <name>" tag every ContinuousWorkDialog row promises. Session-scoped like the
        # override map; never persisted on a token.
        "continuation_base_provider_id": (provider_id if mode == "continuous" else None),
        "continuation_provider_pinned": (
            bool(provider_pinned and provider_id) if mode == "continuous" else False
        ),
        # keep the requester on the record so the global active list
        # (active_all) can filter runs per user, and §2.1: the continuation target for
        # the paused-row snapshot (None = to-end, resolved again at resume time).
        "issued_to": issued_to,
        "continuation_target_seq": (
            None if target_to_end or mode != "continuous" else continuation_target_seq
        ),
        "pause_requested": False,
        "user_paused": False,
        "raw_token": issue["raw_token"],
        "merge_id": merge_id,
        "write_requested_by_human": (
            bool(write_requested_by_human) if action_scope == "resolve_conflict" else None
        ),
        "allow_test_edits": (
            bool(allow_test_edits) if action_scope == "resolve_conflict" else None
        ),
        "write_plan": None,
        "completion_oracle": completion_oracle,
        "responder_startup_policy": responder_startup_policy,
        # ── the earlier implementation /: what the no-output retry loop needs to open attempt 2 ──
        # The token ID (was: only the raw token, so the retry could not ask whether the token
        # was still usable), the mention it was handed, and the builder that can mint a fresh
        # one for the SAME head when the old token is spent.
        "token_id": issue.get("token_id"),
        "mention": mention,
        "issue_builder": issue_builder,
        # Which workflow slot this hop is filling — rides the run into the record, the
        # notification and the stop row so "where did the chain die?" has an answer.
        "hop_item_seq": hop_item_seq,
        # 0414 P0007 / L0008 §2.9: the two [검수] maps ride the run hop to hop, exactly like
        # the provider/note maps above. Dropped at ANY carrier, the chain reviews its first
        # step and then silently stops reviewing — the failure shape the earlier implementation names.
        "continuation_review_count_overrides": review_count_overrides,
        "continuation_reviewer_overrides": reviewer_overrides,
        "document_review_loop": document_review_loop,
        "review_loop_author_revision": author_revision,      # WP-4: read by the loop's checkpoint
        "hop_kind": hop_kind,
        "hop_review_count": hop_review_count,
        "hop_reviewer_provider_id": hop_reviewer_provider_id,
        "hop_reviewer_provider_name": review._provider_name_of(project_id, hop_reviewer_provider_id),
        "attempts_used": 0,
        # a continuous hop resolves the user's
        # "재시작 횟수" pick via _resolve_restart_max_attempts instead of the fixed
        # NO_OUTPUT_MAX_ATTEMPTS constant.
        # a record/display value — the real ceiling is the
        # `attempts_used >= NO_OUTPUT_MAX_ATTEMPTS` comparison in `_retry_eligible`. Leaving
        # this at 1 for a scope-oracle rework run would make `ai_invoke_runs` and the screen
        # say one thing while the engine does another. continuation_restart_max_attempts is
        # None outside continuous mode, so _resolve_restart_max_attempts falls back to
        # reproducing the previous fixed NO_OUTPUT_MAX_ATTEMPTS(2) behavior for it.
        # an engine-spawned review hop follows the
        # same restart pick as work and rework. With no pick, the resolver still returns 2,
        # preserving the earlier implementation's first-attempt-plus-one-retry default. A pick of -1 remains
        # bounded by the retry budget/recheck guards; a pick of 0 makes the hop one-shot.
        "attempts_max": (
            _resolve_restart_max_attempts(node_restart_max_attempts) if node_restart_open
            else _resolve_restart_max_attempts(continuation_restart_max_attempts)
            if mode == "continuous"
            or oracle._scope_oracle_retry_open(mode, action_scope, scope_oracle_run)
            or oracle._review_hop_recovery_open(mode, action_scope, scope_oracle_run, hop_kind)
            else 1
        ),
        "retry_block_reason": None,
        # read by worker._retry_eligible (a Graph node's restart pick).
        "node_restart_open": node_restart_open,
        "last_message_seen": None,
        "stop_code": None,
        "stop_reason": None,
        "resumable": False,
        # Tagged by the inbox self-chain (mark_chain_stop) when IT is the one that stopped
        # the chain; the engine's own classification still wins for cancel/timeout/pause.
        "inbox_stop_code": None,
        "failure_signal_sent": False,
        # the chat commit point. The AI's reply turn records the
        # message (chat_commit_service.record_message); the run end writes the outcome.
        "chat_commit_message": None,
        "chat_commit": None,
    }
    return _start_launch_run(run=run, **_ns)


def _resolve_restart_max_attempts(continuation_restart_max_attempts: Optional[int]) -> int:
    """Total attempts allowed for one hop (0443 R0001 "재시작 횟수").

    The dialog picks a RESTART count, not a total-attempts count — this converts it: N
    restarts == N+1 total attempts, and -1 stays -1 (the "될 때까지" unlimited sentinel
    _retry_eligible/_retry_provider_chain both check for explicitly). An unset or
    unrecognized value falls back to RESTART_MAX_ATTEMPTS_DEFAULT, which reproduces the
    fixed NO_OUTPUT_MAX_ATTEMPTS(2) behavior this feature replaces. The bound is read from
    ai_execution_policy_service (SSOT) instead of a frozen literal, so raising the setting
    also widens what a read accepts — the earlier change the earlier implementation
    """
    restart_count = continuation_restart_max_attempts
    choices = ai_execution_policy_service.stored_repeat_count_choices(allow_zero=True)
    if isinstance(restart_count, bool) or restart_count not in choices:
        restart_count = RESTART_MAX_ATTEMPTS_DEFAULT
    if restart_count == -1:
        return -1
    return int(restart_count) + 1
