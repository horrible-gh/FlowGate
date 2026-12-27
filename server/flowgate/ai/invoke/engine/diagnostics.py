"""Run history and status read models (`diagnostics.py`).

Read-only projections over a run -- `GET /ai-invoke/runs`, `GET /ai-invoke/runs/{id}`,
the group's active-run status, `get_status`, and the stored-row -> API-shape mapping
they share. It answers "what happened / what is happening", and writes nothing: no
registry mutation, no lease, no spawn. Live rows come from `runtime`; finished rows come
from the durable `ai_invoke_runs` record `finalize` writes.

`get_status` used to live on `chain.py`, which made this module import `chain` for it
while `chain.py` imported this one back for `_run_detail_from_row` -- a direct cycle.
It is a live-run status projection with no chain-specific state (mode/cancel/handoff),
so the review's boundary puts it here instead: `chain.py` now reaches it the same
one-way `diagnostics.get_status` `_run_detail_from_row` was already reached the other
direction.
"""

from __future__ import annotations

import time
from typing import Optional

from fastapi import HTTPException
from flowgate.account.identity.tokens import chat_mode
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import projects as db_projects

from flowgate.ai.invoke.engine.runtime import (
    RUN_LIST_LIMIT_DEFAULT,
    RUN_LIST_LIMIT_MAX,
    _http_error,
    _svc,
    list_live_runs,
    logger,
)


# ── the earlier implementation~3: run lookup that survives a restart (bundle 4) ──────────
# Live runs never leave `_runs` (a process only forgets them on restart), so the
# DB fallback below is only ever consulted for a run that finished in an EARLIER
# process. Memory wins whenever both would answer — the moment right after
# finalize persists the row is the only overlap, and it is the freshest source.

_AI_RUN_SUCCESS_STOP_CODES = frozenset({"", "hop_handoff", "chain_completed"})
_AI_RUN_FAILURE_END_REASONS = frozenset({
    "cancelled", "canceled", "failed", "error", "stopped", "timeout",
})


def ai_run_succeeded(row: dict) -> bool:
    """Return the single terminal success verdict used by list and detail views.

    Only normal completion stop codes are accepted.  Unknown codes therefore remain
    fail-closed alongside explicit failure/interruption codes.
    """
    outcome = str(row.get("outcome") or "").strip().lower()
    stop_code = str(row.get("stop_code") or "").strip()
    end_reason = str(row.get("end_reason") or "").strip().lower()
    return (
        outcome == "complete"
        and stop_code in _AI_RUN_SUCCESS_STOP_CODES
        and end_reason not in _AI_RUN_FAILURE_END_REASONS
    )


def _execution_status(run: dict) -> dict:
    """Project remote execution separately from the invocation's lifecycle status.

    Retrieval pending is also set on NEW/STARTED jobs; only a terminal report proves
    the remote process ended. Never infer process exit from an answer being posted.
    """
    info = run.get("remote_job")
    if not info:
        return {"execution_phase": run.get("status", "unknown")}
    job_id, attempt_id = info.get("job_id"), info.get("attempt_id")
    if not job_id or not attempt_id:
        return {"execution_phase": "starting"}
    from flowgate.ai.agents.jobs import AgentJobService, TERMINAL
    from flowgate.ai.agents.registry import AgentService
    try:
        row = AgentJobService().get_ai_job(job_id, attempt_id)
        state = row["status"]
        phase = "unknown"
        if state == "NEW":
            phase = "queued"
            aid = row.get("target_agent_id")
            if aid:
                agent = AgentService().get(aid)
                if agent["online_status"] == "online" and agent["running_jobs"] >= agent["max_concurrent_jobs"]:
                    phase = "queued_capacity"
        elif state == "CLAIMED":
            phase = "starting"
        elif state == "STARTED":
            phase = "running"
        elif state in TERMINAL:
            phase = "retrieving" if row.get("terminal_cause") == "agent_report" else "settling"
        return {"execution_phase": phase, "agent_job_status": state,
                "agent_retrieval_state": row.get("retrieval_state")}
    except Exception:
        logger.debug("Remote execution status unavailable for %s", run.get("run_id"), exc_info=True)
        return {"execution_phase": "unknown"}


def get_status(run_id: str, *, pending_q_doc_ids: Optional[list[str]] = None) -> dict:
    run = _svc().get_run_record(run_id)
    if run is None:
        raise _http_error(404, "run_not_found", "Unknown or expired run id.")
    if run["status"] == "finished":
        return {"ok": True, "run_id": run_id, "status": "finished", "mode": run["mode"],
                **_svc().finished_payload(run),
                "lease_scope": run.get("lease_scope", "group"),
                "observed_during_card_run": bool(run.get("observed_during_card_run"))}
    # count run-attributed documents (the same oracle filter the
    # final judge uses) instead of the raw group max-seq delta, which inflated the
    # live counter with drafts (auto-created N/T) and documents outside this run.
    docs_so_far = 0
    if run.get("completion_oracle") is None:
        # A scoped-oracle run targets 0 documents; counting group documents here would
        # report progress like 1/0 against work it does not measure.
        try:
            docs_so_far = len(_svc()._oracle_new_docs(run))
        except Exception:
            pass
    # S4: surface the accepted pause request so a reload/poll does not
    # silently revert the card from "stop scheduled" back to plain running.
    status = run["status"]
    if status == "running" and run.get("pause_requested"):
        status = "pause_requested"
    return {
        "ok": True,
        "run_id": run_id,
        "status": status,
        **_execution_status(run),
        "lease_scope": run.get("lease_scope", "group"),
        "observed_during_card_run": bool(run.get("observed_during_card_run")),
        "mode": run["mode"],
        "group_id": run["group_id"],
        # the `ai_invoke_started` SSE frame already ships both of
        # these, and the browser reads them (`payloadGroupKey` files a
        # resolve_base_dirty card under `project:<id>`; the document column keeps
        # a resolve_conflict run's own screen mounted instead of covering it).
        # This endpoint is the SAME registry read on the reload/poll path — the
        # store rebuilds every live entry from it every 5s — so leaving them out
        # here made both facts survive exactly until the first poll and then
        # vanish. Ship them from both places or neither.
        "project_id": run.get("project_id"),
        "requested_ai_group_id": run.get("requested_ai_group_id"),
        "action_scope": run.get("action_scope"),
        "docs_target": run["docs_target"],
        "docs_reached_so_far": docs_so_far,
        "chain_id": run.get("chain_id"),
        "question_resume_trace": run.get("question_resume_trace"),
        "chain_docs_target": int(run.get("chain_docs_target") or 0),
        "chain_docs_reached": (
            int(run.get("chain_docs_reached") or 0)
            + (0 if run.get("chain_docs_accounted") else docs_so_far)
        ),
        "provider": run["provider"],
        "attempt_no": run["attempt_no"],
        "started_at": run["started_at"],
        "elapsed_ms": int((time.monotonic() - run["started_mono"]) * 1000),
        # status response — the same review facts a live card needs mid-hop.
        "hop_item_seq": run.get("hop_item_seq"),
        "hop_kind": run.get("hop_kind"),
        "hop_review_count": run.get("hop_review_count"),
        "hop_reviewer_provider_id": run.get("hop_reviewer_provider_id"),
        "hop_reviewer_provider_name": run.get("hop_reviewer_provider_name"),
        "continuation_review_count_overrides": run.get("continuation_review_count_overrides"),
        "continuation_reviewer_overrides": run.get("continuation_reviewer_overrides"),
        # [hop budget]: a live card can now say how much of the budget is gone
        # without anyone re-deriving the formula from the server log.
        "timeout_sec": run.get("timeout_sec"),
        "deadline_at": run.get("deadline_at"),
        "attempts_used": int(run.get("attempts_used") or 0),
        "attempts_max": run.get("attempts_max"),
        # the watchdog (provider_cli._progress_watchdog_loop) already writes
        # these onto `run` every poll -- this is a pure read-model exposure, no new
        # storage. A run the watchdog has not polled yet reads back as None/0, same as
        # any other field this run has not reached.
        "last_progress_at": run.get("last_progress_at"),
        "last_progress_signal": run.get("last_progress_signal"),
        "stall_basis": run.get("stall_basis") or "attempt_start",
        "last_document_progress": run.get("last_document_progress"),
        "last_source_progress": run.get("last_source_progress"),
        "last_self_check_progress": run.get("last_self_check_progress"),
        "last_test_record_progress": run.get("last_test_record_progress"),
        "self_check_observation": run.get("self_check_observation", "none"),
        "progress_observations": int(run.get("progress_observations") or 0),
        # the weaker liveness watermark (document/source progress OR subprocess
        # churn) -- a run whose process snapshot is unsupported still gets this from
        # document/source alone, same as `last_progress_at` above.
        "last_activity_at": run.get("last_activity_at"),
        "last_activity_signal": run.get("last_activity_signal"),
        "activity_observations": int(run.get("activity_observations") or 0),
        # Server truth: an explicit empty array clears stale client state on the next poll.
        "pending_q_doc_ids": (
            _svc()._open_q_doc_ids(run["group_id"])
            if pending_q_doc_ids is None else pending_q_doc_ids
        ),
        "document_review_loop": _svc().document_review_loop_payload(run),
    }


def get_run_detail(run_id: str) -> dict:
    """Detail lookup for GET /ai-invoke/{run_id}.

    A live or same-process-finished run answers exactly as :func:`get_status`
    always has — only ``persisted`` is added, so no existing caller's response
    shape moves. A run this process never saw falls back to the `ai_invoke_runs`
    row  kept for it. the earlier change D adds ``source_access`` (both
    halves) and ``requested_provider_id`` (live half), additive like the rest.
    """
    record = _svc().get_run_record(run_id)
    if record is not None:
        payload = get_status(run_id)
        payload["persisted"] = False
        token_id = record.get("token_id")
        # D: a live detail names its provider only once it spawned one;
        # the chat's own pinned choice is the name to show until then (no fallback in a chat).
        payload["requested_provider_id"] = record.get("requested_provider_id")
    else:
        from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

        row = db_runs.get(run_id)
        if row is None:
            raise _http_error(404, "run_not_found", "Unknown or expired run id.")
        payload = _run_detail_from_row(row)
        payload["persisted"] = True
        token_id = row.get("token_id")

    project_id = str(payload.get("project_id") or payload.get("group_id") or "").split(".", 1)[0]
    payload["project_id"] = project_id
    payload["succeeded"] = ai_run_succeeded(payload)
    answering = record is not None and record.get("status") != "finished"
    payload["source_access"] = chat_source_access(token_id, now=answering)
    payload["command_access"] = chat_command_access(token_id, now=answering)
    # Read-only marker of a run that was sent to a remote Agent (it carried a
    # `remote_job`, live or persisted). A server-local CLI run and an API run never have one,
    # so the chat shows the dying-message box for the remote CLI path only.
    payload["remote_cli"] = isinstance((record if record is not None else row).get("remote_job"), dict)
    from flowgate.ai.invoke.repository import chat_ai_leases
    payload["observed_during_card_run"] = chat_ai_leases.observation(run_id)
    payload["doc_title"] = None
    if payload.get("doc_ref"):
        try:
            doc = db_docs.get_by_id(payload["doc_ref"])
            if doc and doc.get("project_id") == project_id:
                payload["doc_title"] = doc.get("title")
        except Exception:
            logger.debug("AI detail document enrichment skipped", exc_info=True)
    return payload


def chat_source_access(token_id: Optional[str], *, now: bool = False) -> Optional[str]:
    """D: the read/edit access a chat run actually got.

    ``tokens.source_access`` is fixed when the run's token is issued from the user's stored
    mode (an edit_once that lost its claim is ``read``), so it is the applied value, not the
    button state. ``now`` (a run still answering) tells what the run may do at this moment
    instead: ``read`` once the user narrowed the mode. ``read`` / ``read_write`` for a chat
    token; None for any other run, for a token row that is gone, or when the lookup fails --
    never a guess.
    """
    token = _chat_token(token_id)
    value = None
    if token:
        value = chat_mode.source_access(token) if now else token.get("source_access")
    return value if value in ("read", "read_write") else None


def chat_command_access(token_id: Optional[str], *, now: bool = False) -> Optional[str]:
    """(CH): ``execute`` when a chat run got the execute mode, else None.

    An execute-mode token keeps ``source_access="read"`` and carries ``command_access="execute"``
    (token_service), so ``source_access`` alone made the run line say "read". Any other token,
    a token row that is gone or a failed lookup is None -- never a guess. ``now`` as above.
    """
    token = _chat_token(token_id)
    if token and now:
        return chat_mode.command_access(token)
    if not token or token.get("source_access") != "read":
        return None
    return "execute" if token.get("command_access") == "execute" else None


def _chat_token(token_id: Optional[str]) -> Optional[dict]:
    if not token_id:
        return None
    try:
        from flowgate.account.identity.repository import tokens as db_tokens

        token = db_tokens.get_by_id(str(token_id))
    except Exception:
        logger.debug("chat source access lookup skipped", exc_info=True)
        return None
    return token if token and token.get("action_scope") == "chat" else None


def _persisted_register_failures(run_id: str) -> list:
    """Structured binding failures for a finished run, or [] when it predates them."""
    try:
        from flowgate.workspace.document.repository import register_context_failures as db_register_failures

        return db_register_failures.list_by_run(run_id)
    except Exception:
        logger.debug("register context failure lookup skipped", exc_info=True)
        return []


def _run_detail_from_row(row: dict) -> dict:
    """Shape a persisted `ai_invoke_runs` row like the live `finished_payload` (same
    field names) so a client renders both through one path."""
    payload = {
        "ok": True,
        "run_id": row["run_id"],
        "status": "finished",
        "mode": row["mode"],
        "group_id": row["group_id"],
        "project_id": row.get("project_id"),
        "requested_ai_group_id": row.get("requested_ai_group_id"),
        "doc_ref": row.get("doc_ref"),
        "outcome": row.get("outcome"),
        "docs_reached": row.get("docs_reached"),
        "docs_target": row.get("docs_target"),
        "reached_doc_ids": row.get("reached_doc_ids"),
        "end_reason": row.get("end_reason"),
        "exit_code": row.get("exit_code"),
        "last_message_received": row.get("last_message") is not None,
        "last_message": row.get("last_message"),
        "last_message_excerpt": row.get("last_message_excerpt"),
        "provider_id": row.get("provider_id"),
        "provider_name": row.get("provider_name"),
        "selected_provider_source": row.get("selected_provider_source"),
        "fallback_allowed": bool(row.get("fallback_allowed")),
        "attempt_no": row.get("attempt_no"),
        "fallback_history": row.get("fallback_history"),
        "register_errors": row.get("register_errors"),
        # the axis-classified form of the same failures, when this run
        # has one. `register_errors` above is deliberately left as it was — every existing
        # reader still uses it, and it is both the backfill source and the rollback safety
        # net. A run from before migration 094 has no rows here and keeps answering out of
        # the legacy array alone.
        "register_context_failures": _persisted_register_failures(row["run_id"]),
        "tool_call_misses": row.get("tool_call_misses"),
        "turn_limit_exhausted": bool(row.get("turn_limit_exhausted")),
        "oracle_mismatch": bool(row.get("oracle_mismatch")),
        # ( 3.3): same names, same restart-half contract as the four
        # exit diagnostics below -- a run from before migration 095 has none of this
        # and reads back as None on every one of these ten keys. transport_fallback_kind
        # is the eleventh, on migration 101, and reads back the same
        # way for any run that predates it.
        "operator_api_base": row.get("operator_api_base"),
        "transport_api_base": row.get("transport_api_base"),
        "transport_fallback_kind": row.get("transport_fallback_kind"),
        "last_tool_name": row.get("last_tool_name"),
        "last_tool_status": row.get("last_tool_status"),
        "last_tool_error": row.get("last_tool_error"),
        "api_turns_used": row.get("api_turns_used"),
        "model_http_calls": row.get("model_http_calls"),
        "model_last_http_status": row.get("model_last_http_status"),
        "tool_calls_received": row.get("tool_calls_received"),
        "tool_calls_executed": row.get("tool_calls_executed"),
        "api_turn_trace": row.get("api_turn_trace") or [],
        # -- same three names `finished_payload`
        # answers with for a live finish, read here off the already-parsed
        # `db.ai_invoke_runs._row_to_payload` shape (`write_plan` is the decoded
        # dict, not the raw `write_plan_json` column).
        "write_requested_by_human": row.get("write_requested_by_human"),
        "allow_test_edits": row.get("allow_test_edits"),
        "write_plan": row.get("write_plan"),
        "source_dirty": row.get("source_dirty"),
        "scratch_retained": row.get("scratch_retained"),
        "duration_ms": row.get("duration_ms"),
        "stop_code": row.get("stop_code"),
        "stop_reason": row.get("stop_reason"),
        "resumable": bool(row.get("resumable")),
        "hop_item_seq": row.get("hop_item_seq"),
        "token_id": row.get("token_id"),
        "issued_to": row.get("issued_to"),
        "attempts_used": row.get("attempts_used"),
        "attempts_max": row.get("attempts_max"),
        "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"),
        "timeout_sec": row.get("timeout_sec"),
        "deadline_at": row.get("deadline_at"),
        "document_review_loop": _svc().document_review_loop_payload({
            "document_review_loop": _svc()._restore_document_review_loop(row["run_id"])
        }),
        # items 3 and 5: the same questions must stay answerable after the run
        # ends: who ran this hop, what the server handled, whether a handoff note went in.
        "worker_document_type": row.get("worker_document_type"),
        "continuation_instruction_mode_requested": row.get(
            "continuation_instruction_mode_requested"
        ),
        "continuation_instruction_mode_normalized": row.get(
            "continuation_instruction_mode_normalized"
        ),
        "continuation_instruction_mode_fallback_applied": bool(
            row.get("continuation_instruction_mode_fallback_applied")
        ),
        "auto_handled_item_seqs": row.get("auto_handled_item_seqs") or [],
        "prompt_message_source": row.get("prompt_message_source"),
        "prompt_common_default_applied": bool(row.get("prompt_common_default_applied")),
        "prompt_user_message_length": row.get("prompt_user_message_length"),
        "prompt_user_message_sha256": row.get("prompt_user_message_sha256"),
        "prompt_final_length": row.get("prompt_final_length"),
        "prompt_final_sha256": row.get("prompt_final_sha256"),
        # same names, same meaning as `finished_payload` — this is the
        # restart half of the pair, and a field that reads differently here than it did in
        # memory is exactly the divergence that section forbids.
        "timeout_kind": row.get("timeout_kind"),
        "timeout_diagnosis": row.get("timeout_diagnosis"),
        "stdout_tail": row.get("stdout_tail"),
        "stderr_tail": row.get("stderr_tail"),
    }
    # `finished_payload` carries the path list only when something actually spilled. Mirror
    # that, so the key's PRESENCE means the same thing on both sides of a restart.
    if row.get("source_dirty"):
        payload["source_dirty_files"] = list(row.get("source_dirty_files") or [])
    return payload


def _run_list_item_stored(row: dict) -> dict:
    return {
        "run_id": row["run_id"],
        "group_id": row["group_id"],
        "project_id": row.get("project_id"),
        "requested_ai_group_id": row.get("requested_ai_group_id"),
        "doc_ref": row.get("doc_ref"),
        "mode": row["mode"],
        "status": "finished",
        "action_scope": row.get("action_scope"),
        "exit_code": row.get("exit_code"),
        "succeeded": ai_run_succeeded(row),
        "provider_id": row.get("provider_id"),
        "provider_name": row.get("provider_name"),
        "docs_target": row.get("docs_target"),
        "attempts_used": row.get("attempts_used"),
        "hop_item_seq": row.get("hop_item_seq"),
        "started_at": row.get("started_at"),
        "outcome": row.get("outcome"),
        "docs_reached": row.get("docs_reached"),
        "end_reason": row.get("end_reason"),
        "stop_code": row.get("stop_code"),
        "resumable": bool(row.get("resumable")),
        "finished_at": row.get("finished_at"),
        "duration_ms": row.get("duration_ms"),
        "last_message_excerpt": row.get("last_message_excerpt"),
    }


def list_runs(*, group_id: Optional[str] = None, project: Optional[str] = None,
               limit: Optional[int] = None, cursor: Optional[str] = None,
               doc_ref: Optional[str] = None) -> dict:
    """GET /ai-invoke/runs: live runs (memory) merged with finished
    runs (`ai_invoke_runs`), newest first. Exactly one of group_id/project
    scopes the query — the route layer validates format and permission; this
    function still enforces the XOR and existence checks so a direct caller gets
    the same contract.
    """
    if (group_id is None) == (project is None):
        raise HTTPException(status_code=422, detail={
            "code": "validation_failed",
            "errors": [{"loc": "group_id",
                        "msg": "exactly one of group_id or project is required"}],
        })
    limit_value = limit if limit else RUN_LIST_LIMIT_DEFAULT
    limit_value = max(1, min(limit_value, RUN_LIST_LIMIT_MAX))
    project_id = project if project is not None else group_id.split(".", 1)[0]
    if db_projects.get_by_id(project_id) is None:
        raise _http_error(404, "project_not_found", f"Project not found: {project_id}")

    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

    if doc_ref is not None or cursor is not None:
        import base64
        import json
        before = None
        if cursor:
            try:
                before = json.loads(base64.urlsafe_b64decode(cursor).decode("utf-8"))
                if not isinstance(before, list) or len(before) != 2 or not all(isinstance(v, str) for v in before):
                    raise ValueError("invalid cursor")
            except Exception as exc:
                raise HTTPException(422, "Invalid run history cursor") from exc
        live = list_live_runs(group_id=group_id) if group_id is not None else list_live_runs(project_id=project_id)
        live = [item for item in live if (doc_ref is None or item.get("doc_ref") == doc_ref)
                and (before is None or (item.get("started_at") or "", item["run_id"]) < tuple(before))]
        rows = db_runs.list_history_page(group_id, project_id, doc_ref, before, limit_value + len(live) + 1)
        by_id = {row["run_id"]: _run_list_item_stored(row) for row in rows}
        by_id.update({item["run_id"]: item for item in live})
        merged = sorted(by_id.values(), key=lambda item: (item.get("started_at") or "", item["run_id"]), reverse=True)
        items = merged[:limit_value]
        has_more = len(merged) > limit_value
        next_cursor = None
        if has_more:
            last = items[-1]
            next_cursor = base64.urlsafe_b64encode(json.dumps([last.get("started_at") or "", last["run_id"]]).encode()).decode()
        return {"ok": True, "limit": limit_value, "total": None, "has_more": has_more,
                "next_cursor": next_cursor, "items": items, "group_id": group_id, "project": project_id}

    if group_id is not None:
        live_items = list_live_runs(group_id=group_id)
        fetch_limit = limit_value + len(live_items)
        stored_rows = db_runs.list_by_group(group_id, fetch_limit)
        total = db_runs.count_by_group(group_id)
    else:
        live_items = list_live_runs(project_id=project_id)
        fetch_limit = limit_value + len(live_items)
        stored_rows = db_runs.list_by_project(project_id, fetch_limit)
        total = db_runs.count_by_project(project_id)

    live_ids = {item["run_id"] for item in live_items}
    stored_ids = {row["run_id"] for row in stored_rows}
    stored_items = [_run_list_item_stored(row) for row in stored_rows if row["run_id"] not in live_ids]
    merged = live_items + stored_items
    merged.sort(key=lambda item: (item.get("started_at") or "", item["run_id"]), reverse=True)
    # A live run has no stored row yet (it has not finished) — it inflates `total`
    # by exactly one over what the table can currently count.
    unstored_live = sum(1 for item in live_items if item["run_id"] not in stored_ids)
    total = total + unstored_live
    items = merged[:limit_value]
    has_more = total > len(items)

    result = {"ok": True, "limit": limit_value, "total": total, "has_more": has_more, "items": items}
    if group_id is not None:
        result["group_id"] = group_id
    else:
        result["project"] = project_id
    return result


def _group_mutation_locked(group_id: str) -> bool:
    """(CH): the fact the write guard refuses a person's change on (mutation_policy: an active group
    lease). `active` also counts a chat answer or an unfinished run that holds no lease, so a screen that locks
    writes on `active` refused uploads the server would have taken. An unreadable lease does not lock: the
    server still refuses on the same fact."""
    try:
        from flowgate.ai.invoke.repository import group_ai_leases
        return group_ai_leases.get_active(group_id) is not None
    except Exception:
        return False


def conflict_progress(status: dict) -> Optional[dict]:
    """How far a running conflict resolver is, for the
    Designer's Flow tab tooltip (AI resolving · n/m).

    ``status`` is a ``get_active_status`` answer. For a live ``resolve_conflict`` run the result is
    ``{"done": files with no conflict marker left, "total": session files}`` — the same count the
    Git panel's AI card makes from the conflicts answer (files whose ``conflict_count`` is 0 over
    all files). ``None`` for any other run, or when the session cannot be read: the caller then
    shows no number. Nothing is written and the merge session's TTL is not touched
    (``list_conflicts`` is not activity)."""
    if not status.get("active") or status.get("action_scope") != "resolve_conflict":
        return None
    try:
        run = _svc().get_run_record(status.get("run_id"))
        if not run or run.get("merge_id") is None:
            return None
        from flowgate.delivery.gate.merge import review as git_service
        owner_group, owner_project = git_service.merge_session_owner_args(run["merge_id"], run["group_id"])
        conflicts = git_service.list_conflicts(
            owner_group, int(run["merge_id"]), **({"project_id": owner_project} if owner_project else {}),
        )
        counts = [int(f.get("conflict_count") or 0) for f in conflicts.get("files") or []]
    except Exception:
        return None
    return {"done": sum(1 for n in counts if n == 0), "total": len(counts)}


def get_active_status(group_id: str) -> dict:
    """Return the live run for a group, if any, without exposing token/process state."""
    chat_runs = [{"run_id": item["run_id"], "doc_ref": item.get("doc_ref"), "status": item.get("status")}
                 for item in list_live_runs(group_id=group_id)
                 if str(item.get("doc_ref") or "").endswith("-CH")]
    run = _svc()._active_run_for_group(group_id)
    locked = _group_mutation_locked(group_id)
    if run is None:
        return {"ok": True, "active": False, "group_id": group_id, "chat_runs": chat_runs,
                "mutation_locked": locked}
    return {
        **get_status(run["run_id"]),
        "chat_runs": chat_runs,
        "active": True,
        "group_id": group_id,
        "doc_ref": run["doc_ref"],
        "mutation_locked": locked,
    }
