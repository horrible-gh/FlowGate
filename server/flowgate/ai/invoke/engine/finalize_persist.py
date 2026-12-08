"""Run finalization, the durable record and the payload (`finalize_persist.py`).

The `ai_invoke_runs` record, the register-context failure rows, the failure notification
and the finished payload the status API and the miniplayer render.

Moved out of finalize.py as is; finalize.py re-exports every name defined here.
"""

from __future__ import annotations

from typing import Optional

from flowgate.infra.db.connection import now_iso
from flowgate.ai.invoke.engine import oracle as oracle_module
from flowgate.ai.invoke.engine.runtime import (
    ENGINE_NOTIFY_STOP_CODES,
    _known_run_prompts,
    _known_run_raw_tokens,
    _redact_secrets,
    _svc,
    excerpt,
    logger,
)
from flowgate.ai.invoke.engine.finalize_workflow import (
    _anchor_document,
)


_REMOTE_JOB_RECORD_KEYS = ("provider_id", "target_agent_id", "claimed_agent_id", "job_id", "attempt_id",
                           "status", "terminal_cause", "failure_code", "cancel_reason")


def _remote_job_record(run: dict):
    """The durable part of ``run["remote_job"]`` (identifiers and states, never bodies)."""
    info = run.get("remote_job")
    if not isinstance(info, dict):
        return None
    return {key: info.get(key) for key in _REMOTE_JOB_RECORD_KEYS}


def _persist_run_record(run: dict) -> bool:
    """Write the one durable row for this hop.

    At finalize — while a run is alive, memory is the truth. the review: before this, a run
    that ended while the browser happened to be looking at another project left nothing behind
    at all; the only copy of the worker's explanation was a scratch file the server deletes
    after seven days.

    and once more from _resettle_stop_after_park when a post-finalize review
    gate overrules the stop this row was written with. The upsert is keyed on run_id, so the
    second write corrects the same row rather than adding one.
    """
    try:
        from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
        from flowgate.workspace.conversation.media import image_delivery as message_image_delivery

        stamp = now_iso()
        db_runs.upsert({
            "run_id": run["run_id"],
            "execution_nonce": run.get("execution_nonce"),
            "invocation_origin_kind": (run.get("invocation_origin") or {}).get("origin_kind"),
            "graph_exec_id": run.get("graph_exec_id"),
            "client_provider_origin": run.get("client_provider_origin"),
            "group_id": run["group_id"],
            "project_id": run["project_id"],
            "requested_ai_group_id": run.get("requested_ai_group_id"),
            "doc_ref": run["doc_ref"],
            "mode": run["mode"],
            "outcome": run.get("outcome"),
            "docs_reached": int(run.get("docs_reached") or 0),
            "docs_target": run.get("docs_target"),
            "reached_doc_ids": list(run.get("reached_doc_ids") or []),
            "end_reason": run.get("end_reason"),
            "stop_code": run.get("stop_code"),
            "stop_reason": run.get("stop_reason"),
            "resumable": bool(run.get("resumable")),
            "exit_code": run.get("exit_code"),
            "last_message": run.get("last_message"),
            "last_message_excerpt": excerpt(run.get("last_message")),
            "provider_id": run.get("provider_id"),
            "provider_name": (run.get("provider") or {}).get("name"),
            "selected_provider_source": run.get("selected_provider_source"),
            "fallback_allowed": bool(run.get("fallback_allowed")),
            "attempt_no": int(run.get("attempt_no") or 0),
            "attempts_used": int(run.get("attempts_used") or 0),
            "attempts_max": run.get("attempts_max"),
            # Keep diagnostics before attempts: readers use the last failure, and
            # the persistence cap drops entries from the head first.
            "fallback_history": message_image_delivery.diagnostic_history(run) + list(run.get("fallback_history") or []),
            "register_errors": list(run.get("register_errors") or []),
            "tool_call_misses": int(run.get("tool_call_misses") or 0),
            "turn_limit_exhausted": bool(run.get("turn_limit_exhausted")),
            "oracle_mismatch": bool(run.get("oracle_mismatch")),
            "source_dirty": run.get("source_dirty"),
            "scratch_retained": run.get("scratch_retained"),
            "hop_item_seq": run.get("hop_item_seq"),
            "token_id": run.get("token_id"),
            "issued_to": run.get("issued_to"),
            "started_at": run.get("started_at"),
            "finished_at": run.get("finished_at"),
            "duration_ms": run.get("duration_ms"),
            "timeout_sec": run.get("timeout_sec"),
            "deadline_at": run.get("deadline_at"),
            # ── the earlier implementation work items 3 and 5 ───────────────────────────────
            # the session-scoped handoff note and the final prompt were kept
            # nowhere, so "did the user's text really go in?" could not be decided later.
            # This fills that gap, in one row addressable by run_id.
            "worker_document_type": run.get("worker_document_type"),
            "continuation_instruction_mode_requested": run.get(
                "continuation_instruction_mode_requested"
            ),
            "continuation_instruction_mode_normalized": run.get(
                "continuation_instruction_mode_normalized"
            ),
            "continuation_instruction_mode_fallback_applied": bool(
                run.get("continuation_instruction_mode_fallback_applied")
            ),
            "auto_handled_item_seqs": list(run.get("auto_handled_item_seqs") or []),
            "prompt_message_source": run.get("prompt_message_source"),
            "prompt_common_default_applied": bool(run.get("prompt_common_default_applied")),
            "prompt_user_message_length": int(run.get("prompt_user_message_length") or 0),
            "prompt_user_message_sha256": run.get("prompt_user_message_sha256"),
            "prompt_final_length": int(run.get("prompt_final_length") or 0),
            "prompt_final_sha256": run.get("prompt_final_sha256"),
            # ── the earlier implementation (migration 086) ─────────────────────────────
            # The four exit diagnostics that were memory-only until now. Every one is read
            # with .get(): a spawn failure never opened a watchdog, an API-mode run has no
            # tails, and neither may turn a finished hop into an unsaved one.
            "timeout_kind": run.get("timeout_kind"),
            "timeout_diagnosis": run.get("timeout_diagnosis"),
            "stdout_tail": run.get("stdout_tail"),
            "stderr_tail": run.get("stderr_tail"),
            "source_dirty_files": list(run.get("source_dirty_files") or []),
            # -- the earlier implementation ( 3.3) -- API provider server-mediated self-HTTP
            # diagnostics. Read with .get() like the exit diagnostics above: a CLI run,
            # a spawn failure, or a row from before migration 095 has none of this and
            # stores NULL, not zero.
            "operator_api_base": run.get("operator_api_base"),
            "transport_api_base": run.get("transport_api_base"),
            "transport_fallback_kind": run.get("transport_fallback_kind"),
            "last_tool_name": run.get("last_tool_name"),
            "last_tool_status": run.get("last_tool_status"),
            "last_tool_error": run.get("last_tool_error"),
            "api_turns_used": run.get("api_turns_used"),
            "model_http_calls": run.get("model_http_calls"),
            "model_last_http_status": run.get("model_last_http_status"),
            "tool_calls_received": run.get("tool_calls_received"),
            "tool_calls_executed": run.get("tool_calls_executed"),
            "api_turn_trace": list(run.get("api_turn_trace") or []),
            # -- the earlier change the earlier implementation (migration 105) ---------
            # The anchored write-plan engine's bound contract (the earlier implementation,
            # Q&A on the earlier implementation): read with .get like every field above it, so a
            # run that was never a review-message write turn stores NULL on
            # all three, not False/{}.
            "write_requested_by_human": run.get("write_requested_by_human"),
            "allow_test_edits": run.get("allow_test_edits"),
            "write_plan": run.get("write_plan"),
            # the remote Job this run used -- target
            # and claiming Agent, job_id/attempt_id -- kept on success as well as failure.
            "remote_job": _remote_job_record(run),
            "created_at": stamp,
            "updated_at": stamp,
        })
        db_runs.maybe_purge()
        # a structured snapshot of the same
        # diagnostic values just persisted, so a hop that leaves an unread run detail
        # behind still leaves this in the process log. `last_tool_error` goes through
        # `_redact_secrets` here -- a log line is a "shown elsewhere" surface exactly
        # like `_no_output_detail`'s (DB0005 §2 masking) -- while the DB row above keeps
        # the raw text (same trust boundary as `register_errors.reason`).
        logger.info(
            "ai-invoke %s: diagnostics register_errors=%d tool_call_misses=%s "
            "turn_limit_exhausted=%s oracle_mismatch=%s last_tool_name=%s "
            "last_tool_status=%s api_turns_used=%s model_http_calls=%s "
            "model_last_http_status=%s tool_calls_received=%s tool_calls_executed=%s "
            "operator_api_base=%s transport_api_base=%s transport_fallback_kind=%s "
            "last_tool_error=%s",
            run["run_id"],
            len(run.get("register_errors") or []),
            run.get("tool_call_misses"),
            run.get("turn_limit_exhausted"),
            run.get("oracle_mismatch"),
            run.get("last_tool_name"),
            run.get("last_tool_status"),
            run.get("api_turns_used"),
            run.get("model_http_calls"),
            run.get("model_last_http_status"),
            run.get("tool_calls_received"),
            run.get("tool_calls_executed"),
            run.get("operator_api_base"),
            run.get("transport_api_base"),
            run.get("transport_fallback_kind"),
            _redact_secrets(
                run.get("last_tool_error"), _known_run_raw_tokens(run), _known_run_prompts(run)
            ),
        )
        _persist_register_context_failures(run, stamp)
        return True
    except Exception:
        # a storage failure must never turn a finished hop into a crashed one.
        logger.warning("ai-invoke run record persist failed for %s", run["run_id"], exc_info=True)
        return False


def _persist_register_context_failures(run: dict, stamp: str) -> None:
    """Flush this run's axis-classified binding failures to their own table.

    Called from the finalize flow, after ai_invoke_runs.upsert() has put the row the FK
    points at in place. A LIVE run has no such row — which is exactly why the in-memory
    register_errors list is the SSOT until this moment, not a second store racing it.

    Idempotent on (correlation_id, boundary): a re-settled run upserts twice and still
    leaves one row per failure. Storage trouble is logged, never raised — telemetry must
    not be able to turn a finished hop into a crashed one.

    : the source is the run's WHOLE ledger, not only the
    last attempt's register_errors. worker._reset_attempt_state empties that list between
    attempts and on every review-loop stage switch, after moving its binding failures to
    run["register_failures_carried"]; register_binding.run_failures joins the two and keeps
    each (correlation_id, boundary) once, so an earlier hop's 403 reaches the table exactly
    once as well (the DB's ON CONFLICT stays the second guard across re-settlements).
    """
    try:
        from flowgate.workspace.document.repository import register_context_failures as db_register_failures
        from flowgate.ai.source import register_binding

        rows = db_register_failures.rows_from_run_errors(
            run["run_id"], register_binding.run_failures(run),
            recorded_at=stamp,
            fallback={
                "project_id": run.get("project_id"),
                "group_id": run.get("group_id"),
                "doc_ref": run.get("doc_ref"),
            },
        )
        if rows:
            db_register_failures.insert_many(rows)
    except Exception:
        logger.warning("register context telemetry persist failed for %s",
                       run.get("run_id"), exc_info=True)


def _notify_chain_failure_if_needed(
    run: dict,
    *,
    notify_codes: frozenset = ENGINE_NOTIFY_STOP_CODES,
    error_text: Optional[str] = None,
) -> None:
    """Put the stop somewhere a human will still find it tomorrow.

    the worker's explanation existed and was even delivered — over SSE, to a browser
    that was looking at a different project in that second, with no way to look back. This
    writes the same fact to the notification feed, which survives not watching.

    `notify_codes` names which stops this speaker owns. It stays
    ENGINE_NOTIFY_STOP_CODES for the finalize call — the §2.11 split (engine set vs inbox set,
    disjoint by construction) is what keeps a double notification impossible there. The one
    caller that widens it is _resettle_stop_after_park, and only because the stop it announces
    (`approve_failed` / `advance_blocked` raised by the engine's own review gate) reaches nobody
    else: the inbox owns those two codes but never sees this branch — no request arrives, the
    engine settled the step itself. `failure_signal_sent` still caps a run at one notification
    however many speakers look at it. `error_text` replaces the attempts-and-last-message
    sentence for a stop whose real explanation is the §4.3 one in `stop_reason`.
    """
    # scope-oracle rework runs speak here too. `question_pending` is still
    # absent from ENGINE_NOTIFY_STOP_CODES, so a hop waiting on a human answer stays silent.
    if run.get("mode") != "continuous" and not oracle_module._scope_oracle_retry_run(run):
        return
    if run.get("stop_code") not in notify_codes:
        return
    if run.get("failure_signal_sent"):
        return
    run["failure_signal_sent"] = True
    try:
        from flowgate.flow.workflow.pipeline import event_logger

        document_pk, document_doc_id = _anchor_document(run)
        event_logger.log_continuous_work_failed(
            project_id=run["project_id"],
            actor_user_id=run.get("issued_to"),
            document_id=document_pk,
            doc_id=document_doc_id,
            group_id=run["group_id"],
            run_id=run["run_id"],
            target_seq=run.get("continuation_target_seq"),
            error=error_text or _failure_error_text(run),
            extra={
                "stop_code": run.get("stop_code"),
                # the sentence rides along, so the feed carries the same
                # exception detail the card shows instead of a bare code.
                "stop_reason": run.get("stop_reason"),
                "token_id": run.get("token_id"),
                "item_seq": run.get("hop_item_seq"),
                "provider_id": run.get("provider_id"),
                "attempts_used": int(run.get("attempts_used") or 0),
                # the event TYPE stays `continuous_work_failed` — it is the
                # only one `dashboard_service._NOTIFICATION_EVENT_TYPES` carries to the 🔔
                # feed, and `test_run_service` already fires it from a non-continuous context.
                # These two fields are how a reader tells a dead continuous chain apart from a
                # dead single rework run.
                "mode": run.get("mode"),
                "action_scope": run.get("action_scope"),
            },
        )
    except Exception:
        # Same best-effort contract as continuous_work_ended.
        logger.warning("ai-invoke failure signal failed for %s", run["run_id"], exc_info=True)


def _failure_error_text(run: dict) -> str:
    return (f"{int(run.get('attempts_used') or 0)} attempts produced no document; "
            f"last worker message: {excerpt(run.get('last_message')) or '(none)'}")


def finished_payload(run: dict) -> dict:
    payload = {
        "run_id": run["run_id"],
        "group_id": run["group_id"],
        # #1 — see the ai_invoke_started payload: both identities travel together
        # so a project-scoped run's card finishes where it started.
        "project_id": run.get("project_id"),
        "requested_ai_group_id": run.get("requested_ai_group_id"),
        "action_scope": run.get("action_scope"),
        "doc_ref": run.get("doc_ref"),
        "outcome": run["outcome"],
        "docs_reached": run["docs_reached"],
        "docs_target": run["docs_target"],
        "chain_id": run.get("chain_id"),
        "question_resume_trace": run.get("question_resume_trace"),
        "chain_docs_target": int(run.get("chain_docs_target") or 0),
        "chain_docs_reached": int(run.get("chain_docs_reached") or 0),
        "reached_doc_ids": run["reached_doc_ids"],
        "end_reason": run["end_reason"],
        "exit_code": run["exit_code"],
        "last_message_received": run["last_message_received"],
        "last_message": run["last_message"],
        "provider_id": run["provider_id"],
        "provider_name": (run.get("provider") or {}).get("name"),
        "selected_provider_source": run.get("selected_provider_source"),
        "fallback_allowed": bool(run.get("fallback_allowed")),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "attempt_no": run["attempt_no"],
        "fallback_history": run["fallback_history"],
        "register_errors": run.get("register_errors", []),
        "tool_call_misses": run.get("tool_call_misses", 0),
        "turn_limit_exhausted": bool(run.get("turn_limit_exhausted")),
        "oracle_mismatch": bool(run.get("oracle_mismatch")),
        # ( 3.3): same names as the durable row above, same names
        # _run_detail_from_row uses to restore a finished run after a restart -- one
        # path renders both a live finish and a persisted one.
        "operator_api_base": run.get("operator_api_base"),
        "transport_api_base": run.get("transport_api_base"),
        "transport_fallback_kind": run.get("transport_fallback_kind"),
        "last_tool_name": run.get("last_tool_name"),
        "last_tool_status": run.get("last_tool_status"),
        "last_tool_error": run.get("last_tool_error"),
        "api_turns_used": run.get("api_turns_used"),
        "model_http_calls": run.get("model_http_calls"),
        "model_last_http_status": run.get("model_last_http_status"),
        "tool_calls_received": run.get("tool_calls_received"),
        "tool_calls_executed": run.get("tool_calls_executed"),
        "api_turn_trace": list(run.get("api_turn_trace") or []),
        # -- the earlier change the earlier implementation: same names as the durable row
        # above and `_run_detail_from_row` below, so a live finish and a
        # restart-restored one answer `GET /ai-invoke/{run_id}` identically.
        "write_requested_by_human": run.get("write_requested_by_human"),
        "allow_test_edits": run.get("allow_test_edits"),
        "write_plan": run.get("write_plan"),
        "source_dirty": run["source_dirty"],
        # the live half of the restart pair. `source_dirty_files` keeps its
        # existing conditional place at the bottom of this function.
        "timeout_kind": run.get("timeout_kind"),
        "timeout_diagnosis": run.get("timeout_diagnosis"),
        "stdout_tail": run.get("stdout_tail"),
        "stderr_tail": run.get("stderr_tail"),
        "duration_ms": run["duration_ms"],
        # [stop confirmed]: why it stopped, whether it can be picked up again, how many
        # attempts it cost and against what budget. All additive — no existing field moved.
        "stop_code": run.get("stop_code"),
        "stop_reason": run.get("stop_reason"),
        "resumable": bool(run.get("resumable")),
        # refusals this run's lease handed to OTHER actors. Live signal
        # only (there is no column for it), but it is what tells a reader that the lease was
        # actually in force while this run was going.
        "lease_blocked_others": list(run.get("lease_blocked_others") or []),
        "hop_item_seq": run.get("hop_item_seq"),
        # which KIND of hop this was. A review or rework hop registers no
        # document, so without this a card can only report "0 documents" for a hop that did
        # exactly what it was asked to do.
        "hop_kind": run.get("hop_kind"),
        "hop_review_count": run.get("hop_review_count"),
        "hop_reviewer_provider_id": run.get("hop_reviewer_provider_id"),
        "hop_reviewer_provider_name": run.get("hop_reviewer_provider_name"),
        "token_id": run.get("token_id"),
        "attempts_used": int(run.get("attempts_used") or 0),
        "attempts_max": run.get("attempts_max"),
        "timeout_sec": run.get("timeout_sec"),
        "deadline_at": run.get("deadline_at"),
        "document_review_loop": _svc().document_review_loop_payload(run),
        # items 3 and 5: values that let a finished hop's card tell "the N/T
        # vanished" apart from "the TR worker ran fine". Same names on a live run.
        "worker_document_type": run.get("worker_document_type"),
        "continuation_instruction_mode": run.get("continuation_instruction_mode"),
        "continuation_instruction_mode_requested": run.get(
            "continuation_instruction_mode_requested"
        ),
        "continuation_instruction_mode_normalized": run.get(
            "continuation_instruction_mode_normalized"
        ),
        "continuation_instruction_mode_fallback_applied": bool(
            run.get("continuation_instruction_mode_fallback_applied")
        ),
        "auto_handled_item_seqs": list(run.get("auto_handled_item_seqs") or []),
        "prompt_message_source": run.get("prompt_message_source"),
        "prompt_common_default_applied": bool(run.get("prompt_common_default_applied")),
        "prompt_user_message_length": run.get("prompt_user_message_length"),
        "prompt_user_message_sha256": run.get("prompt_user_message_sha256"),
        "prompt_final_length": run.get("prompt_final_length"),
        "prompt_final_sha256": run.get("prompt_final_sha256"),
        # what the chat commit point did at the run end (None: no Git,
        # or no message and nothing left uncommitted). Live finish only.
        "chat_commit": run.get("chat_commit"),
    }
    if run["source_dirty"]:
        payload["source_dirty_files"] = run["source_dirty_files"]
    if run["scratch_retained"]:
        payload["scratch_retained"] = run["scratch_retained"]
    return payload
