"""Worker orchestration (`worker.py`).

Provider-neutral execution of one admitted run: the fallback loop over the provider
chain, the attempt loop, the no-output retry and its token re-preparation, the stall /
absolute-ceiling clocks, and the FlowGate tool dispatch the API agent loop calls back
into (register / read document / decide workflow / resolve conflict / conversation turn
/ question).

The transports themselves are NOT here -- HTTP/API in `provider_api.py`, subprocess/CLI
in `provider_cli.py` -- and neither is the end of the run: judging, stop
classification, persistence, notification and the finished payload are `finalize.py`
(§17). This module decides what to attempt next; those decide what it meant.
"""

from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from flowgate.workspace.conversation.repository import conversation_turns
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.workspace.question.repository import question_items as db_question_items
from flowgate.workspace.question.repository import questions as db_questions
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.ai.source.tools import api_server as api_server_tools
from flowgate.ai.invoke import chat_run_hooks
from flowgate.workspace.question import q as q_service
from flowgate.ai.prompt.blocks.blocks import submit as _submit_block
from flowgate.ai.source import register_binding
from flowgate.account.identity.tokens import service as token_service
from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.infra.crypto.api_key import ApiKeyCryptoError

# `oracle` is also a local variable name in this file, so that sibling module is
# imported under an unambiguous alias. `chain` is reached only through the `_svc()`
# seam (the documented worker<->chain cycle break -- see
# test_ai_invoke_svc_seam_scope_0501.py), never as a sibling import: chain.py already
# reaches admission/diagnostics/finalize/review, and finalize.py reaches admission, so a
# direct `worker -> chain` import would close a cycle back through either path.
from flowgate.ai.invoke.engine import admission
from flowgate.ai.invoke.engine import carryover
from flowgate.ai.invoke.engine import oracle as oracle_module
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.delivery.report.self_check import progress as selfcheck_progress
from flowgate.ai.invoke.engine.providers import remote as provider_remote
from flowgate.ai.invoke.engine.providers import remote_api as provider_remote_api
from flowgate.ai.invoke.engine.providers import personal_api as provider_personal_api
from flowgate.ai.invoke.engine import submission_ledger
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.provenance import effective_action_scope
from flowgate.ai.invoke.engine.runtime import (
    API_CALL_MAX_TIMEOUT_SEC,
    API_CONFLICT_MAX_TOKENS,
    API_CONFLICT_MAX_TURNS,
    API_CONFLICT_SOURCE_CALLS_PER_TURN,
    API_CONFLICT_TURNS_PER_CHUNK,
    API_TOOL_RESULT_MAX_CHARS,
    API_STARTUP_TRANSPORT_BACKOFF_SEC,
    API_STARTUP_TRANSPORT_MAX_RETRIES,
    HOP_HANDOFF_FAILED_STOP_CODE,
    HOP_HANDOFF_STOP_CODE,
    NO_OUTPUT_MAX_ATTEMPTS,
    POST_PROCESS_RECOVERY_SEC,
    RETRY_MIN_REMAINING_SEC,
    REVIEW_HOP_KIND,
    REWORK_HOP_KIND,
    # handoff-gate state names, aliased so a generic bare `OPEN`/`ABORT`
    # never shadows anything else in this module's namespace.
    ABORT as _GATE_ABORT,
    OPEN as _GATE_OPEN,
    PENDING as _GATE_PENDING,
    SEALED as _GATE_SEALED,
    _CHAT_TOOL_DESC,
    _CHAT_TOOL_NAME,
    _CHAT_TOOL_SCHEMA,
    _DECIDE_TOOL_DESC,
    _DECIDE_TOOL_NAME,
    _DECIDE_TOOL_SCHEMA,
    _REGISTER_TOOL_DESC,
    _REGISTER_TOOL_NAME,
    _REGISTER_TOOL_SCHEMA,
    _RESOLVE_TOOL_DESC,
    _RESOLVE_TOOL_NAME,
    _RESOLVE_TOOL_SCHEMA,
    _SEQUENCE_EDIT_TOOL_DESC,
    _SEQUENCE_EDIT_TOOL_NAME,
    _SEQUENCE_EDIT_TOOL_SCHEMA,
    _absolute_remaining_sec,
    _note_issued_prompt,
    _note_issued_raw_token,
    _svc,
    excerpt,
    logger,
    prompt_digest,
)


# The rest of the worker lives in sibling modules split by responsibility; every name is
# re-exported here so `flowgate.ai.invoke.engine.worker.<name>` keeps resolving as before.
from flowgate.ai.roles import invocations as role_invocations  # noqa: F401
from flowgate.ai.invoke.engine.worker_register import (  # noqa: F401
    _adopt_continuation_token,
    _attach_document_probe,
    _bind_register_context,
    _inbox_register,
    _oracle_new_docs,
    _post_inbox_json,
    _register_envelope,
    _REGISTER_MODEL_FIELDS,
    _REGISTER_SCOPES,
    _RegisterBindingRejected,
    _review_submission_diagnostic,
    _run_register_context,
)
from flowgate.ai.invoke.engine.worker_attempt import (  # noqa: F401
    _archive_attempt,
    _attempt_elapsed_sec,
    _has_pending_question,
    _no_output_detail,
    _now_mono,
    _prepare_retry_token,
    _recheck_no_output,
    _remaining_sec,
    _reset_attempt_state,
    _retry_remaining_sec,
    _stall_remaining_sec,
    _token_reusable,
    work_plan_attachment_service,
)
from flowgate.ai.invoke.engine.worker_launch import (  # noqa: F401
    _apply_post_process_result,
    _await_handoff_gate,
    _classify_end_reason,
    _CLI_REVIEW_FILE_FIRST,
    _execute_provider_chain,
    _post_process_recovery_lock,
    _prepare_chat_start_tree,
    _provider_prompt,
    _REMOTE_CLI_CHAT_TRANSPORT,
    _REMOTE_CLI_TRANSPORT,
    _start_post_process_recovery,
    _stop_post_process_recovery,
    node_title_hooks,
)
from flowgate.ai.invoke.engine.worker_tools import (  # noqa: F401
    _absorb_binding_failure,
    _api_bound_request,
    _api_create_question,
    _API_TRACE_MAX_TOOLS,
    _API_TRACE_MAX_TURNS,
    _api_trace_tool,
    _api_trace_turn,
    _CHAT_COMMAND_WITHHELD,
    _CHAT_HISTORY_TOOL_NAME,
    _CHAT_HISTORY_TOOL_SCHEMA,
    _chat_model_call,
    _chat_tool_definitions,
    _completion_tool_name,
    _CONFLICT_READ_ELIDED,
    _conflict_tool_result_well_formed,
    _conflict_turn_budget,
    _conversation_context,
    _conversation_history_read,
    _conversation_turn_register,
    _elide_conflict_reads,
    _registration_error_summary,
    _resolve_conflict,
    _sequence_edit_register,
    _tool_result_msg,
    _workflow_decide,
    chat_command_service,
    chat_doc_settings_service,
    chat_settings_service,
)
from flowgate.ai.invoke.engine.worker_api import (  # noqa: F401
    _api_execute,
)


# ── Worker: provider fallback loop ──────────────────────────────

_JUDGMENT_FIELDS = ("docs_reached", "reached_doc_ids", "outcome", "oracle_mismatch",
                   "docs_target", "chain_docs_target")


def _worker(run: dict, chain: list[dict], prompt: str) -> None:
    """One hop — one or more attempts.

    Before 0359 this ran `provider loop → classify exit reason → judge+close` with judgment welded onto
    finalize, so there was no seam where "the hop ran and produced NOTHING" could be turned
    back into another attempt. the review is the consequence: the loop had one forward edge
    ("a document was registered") and no other edge at all, so a single wasted lap ended the
    whole chain — silently, with 11 untried providers still on the bench. Judgment and finalize
    are separated here, and the no-output retry lives in the seam between them.

    the handoff gate is awaited BEFORE the try block below -- in
    particular before the `ai_invoke_started` broadcast, which must never fire ahead of
    OPEN (§11 "broadcasting ai_invoke_started before the gate is OPEN is a failure"). A gate that
    never opens ends this function here, with no broadcast, no provider call, and no use
    of `run`'s token/prompt at all.
    """
    if not _await_handoff_gate(run):
        return
    post_process_completed: Optional[threading.Event] = None
    post_process_timer: Optional[threading.Timer] = None
    try:
        current_chain = chain
        current_prompt = prompt
        run["provider"] = oracle_module._provider_brief(current_chain[0])
        run["provider_id"] = current_chain[0].get("id")
        run["attempt_no"] = 1
        # Exactly once per run, however many attempts follow (the plan appendix D: no new event
        # types — a retry is reported as a provider switch, which the UI already draws).
        _svc()._broadcast(run, "ai_invoke_started", {
            "run_id": run["run_id"],
            "group_id": run["group_id"],
            # #1: a project-scoped run (resolve_base_dirty) carries a synthetic
            # `<project>.none.0000` group so its rows have a key, but the browser files its
            # card under `project:<id>`. Ship both identities or the live card, the button's
            # busy state and the post-finish status refresh all key on a group nobody watches.
            "project_id": run["project_id"],
            "action_scope": run.get("action_scope"),
            "doc_ref": run["doc_ref"],
            "mode": run["mode"],
            "started_at": run["started_at"],
            "docs_target": run["docs_target"],
            "chain_id": run["chain_id"],
            "chain_docs_target": run["chain_docs_target"],
            "chain_docs_reached": run["chain_docs_reached"],
            "provider_id": current_chain[0].get("id"),
            "provider_name": current_chain[0].get("name"),
            "attempt_no": 1,
            # the miniplayer builds its card from this payload. Without
            # these the live card has no real worker type until after the run finishes.
            "hop_item_seq": run.get("hop_item_seq"),
            "worker_document_type": run.get("worker_document_type"),
            "auto_handled_item_seqs": list(run.get("auto_handled_item_seqs") or []),
        })
        # a chat run's start tree, taken here instead of inside the
        # /ai-invoke/start request -- before the first provider starts, so it is still the
        # content the AI found.
        _prepare_chat_start_tree(run)

        while True:
            # A hop may retry.  Its preceding attempt's recovery window covers only
            # post-process work, never the next provider execution.  Cancel under the
            # same lock used by recovery so a callback already waiting cannot win after
            # this check and terminalize a live subsequent attempt.
            if post_process_completed is not None:
                with _post_process_recovery_lock:
                    if run.get("post_process_recovered"):
                        return
                    _stop_post_process_recovery(post_process_completed, post_process_timer)
                post_process_completed = None
                post_process_timer = None

            run["_provider_active"] = True
            try:
                started_ok = _svc()._execute_provider_chain(run, current_chain, current_prompt)
            finally:
                run["_provider_active"] = False
            post_process_completed, post_process_timer = _start_post_process_recovery(run)
            run["post_process_phase"] = "classify"
            if not _apply_post_process_result(run, _svc()._classify_end_reason,
                                              ("end_reason",), started_ok):
                return
            run["post_process_phase"] = "judge"
            if not _apply_post_process_result(run, _svc()._judge_hop, _JUDGMENT_FIELDS):
                return
            run["attempts_used"] = int(run.get("attempts_used") or 0) + 1

            # A document review loop owns the hop boundary. Checkpoint the durable effect,
            # then either stop or mint the next stage token and continue under its fixed provider.
            if run.get("document_review_loop"):
                loop = review._checkpoint_document_review_loop(run)
                run["document_review_loop_checkpointed"] = True
                if run.get("remote_final_failure"):
                    # no next/same review-loop stage after a remote
                    # final failure inside this run.
                    break
                # the gate reserves the review stage AGAIN only
                # when the hop it just judged left no verdict this run owns. Before a
                # second reviewer is launched -- second token, second provider, second
                # durable verdict for one round -- ask once more on a connection opened
                # after the checkpoint's own read. `late` is None when there is still
                # nothing, and the retry below then proceeds exactly as before.
                if (
                    loop
                    and loop.get("current_stage") == REVIEW_HOP_KIND
                    and loop.get("last_hop_kind") == REVIEW_HOP_KIND
                    and loop.get("last_hop_outcome") == "failed"
                ):
                    late = review.recheck_review_hop_before_retry(run)
                    if late is not None:
                        loop = late
                if not loop or loop.get("current_stage") == "stopped":
                    break
                # (A1): questions this run asked are still open -- the next
                # hop does not start. The wait is stored with the stage the checkpoint reserved and the
                # run ends here (finalize, execution end, lease release); the card's responder answers
                # and the loop goes on from that stage exactly once (question_loop_wait). Judged after
                # the checkpoint and before every effect of the next hop (transition, token, provider).
                # Only a successful read that found nothing open lets the next hop start: a failed read
                # or a wait that could not be stored is a hold (the loop stopped with a
                # question_wait_unconfirmed detail, the diagnosis on the run) and the run ends here too.
                from flowgate.flow.card.settings.wait import question_loop as question_loop_wait
                if question_loop_wait.park(run, loop) is not None:
                    break
                # the reissue inside _prepare_retry_token calls this SAME
                # issue_builder the run started with — without this, a rework hop's reissued
                # token kept the prior review-scope, and POST /inbox action=edit 403'd
                # ("Context binding mismatch") on every rework attempt, so the loop could
                # never reach review_passed. See ai_invoke_routes._issue_review.
                from flowgate.flow.graph.ports import graph_execution_hooks
                selfcheck_progress.end_owned(run, boundary="hop", reason="hop_transition")
                graph_execution_hooks.call("transition", run, loop)
                loop_issue_builder = run.get("issue_builder")
                if loop_issue_builder is not None:
                    loop_issue_builder.loop_stage = loop["current_stage"]
                prepared = _svc()._prepare_retry_token(run)
                selected_id = review.resolve_loop_provider(loop, loop["current_stage"])
                # the run's requester may have picked their own AI.
                selected = ai_settings_service.run_selectable_provider(run, selected_id)
                if prepared is None or selected is None:
                    run["outcome"] = "none"
                    run["end_reason"] = "document_review_loop_transition_failed"
                    run["last_message"] = "next review-loop stage could not be scheduled"
                    run["document_review_loop_checkpointed"] = False
                    break
                _svc()._reset_attempt_state(run)
                run["hop_kind"] = loop["current_stage"]
                # the admission-time judge measured the FIRST
                # hop's scope from the FIRST hop's baseline, so a failed rework after a review
                # verdict still read `complete`. Re-make it for this stage and this token now,
                # after the token is issued and before the worker starts. run["action_scope"]
                # stays the admission scope on purpose (oracle.refresh_hop_oracle).
                oracle_module.refresh_hop_oracle(
                    run, loop["current_stage"], prepared.get("token_id") or run.get("token_id"))
                # submissions from here on belong to THIS hop; finalize settles
                # the scratch on this hop's ordered outcomes only (submission_ledger).
                submission_ledger.start_hop(run)
                run["provider"] = oracle_module._provider_brief(selected)
                run["provider_id"] = selected_id
                # requested_provider_id is set once at admission (the
                # FIRST stage's own provider) and never touched again by this transition --
                # left alone, a provenance snapshot taken on stage 2+ would compare stage
                # 2's actual provider against stage 1's requested one and report a fallback
                # that never happened. A loop stage is a single-candidate chain
                # (resolve_loop_provider names the only provider this hop will run), so the
                # requested and actual provider for THIS hop are, by construction, the same.
                run["requested_provider_id"] = selected_id
                run["attempt_no"] = int(run.get("attempt_no") or 0) + 1
                run["document_review_loop_checkpointed"] = False
                # a stage switch is a new HOP, so its
                # execution budget is recomputed here from the loop's own contract
                # (rework_timeout_sec, clamped to the loop's total_timeout_sec deadline)
                # instead of staying pinned to whatever the FIRST hop of this run
                # happened to start with. `stall_anchor_mono` -- what the no-progress
                # watchdog actually measures `timeout_sec` against -- is re-anchored to
                # "now" per attempt by `_start_progress_watchdog`, so updating
                # `timeout_sec` here is enough for the new stage's budget to take effect
                # from its first attempt onward.
                stage_started_at = admission.now_iso()
                stage_now = datetime.fromisoformat(stage_started_at)
                # (A2): the time this loop spent parked for its questions (in
                # the Graph predecessors this run was resumed from) is not loop time.
                run["timeout_sec"] = review.loop_stage_timeout_sec(
                    loop, loop["current_stage"], stage_now,
                    question_wait_sec=review.loop_question_wait_sec(run.get("graph_review_run_ids"), stage_now),
                )
                run["deadline_at"] = admission._deadline_iso(stage_started_at, run["timeout_sec"])
                current_chain = [selected]
                stage_message = (
                    loop.get("rework_message") if loop["current_stage"] == REWORK_HOP_KIND
                    else f"Review {run['doc_ref']} using {loop.get('review_criteria')}."
                )
                current_prompt = f"{stage_message}\n\n{prepared['mention']}" if stage_message else prepared["mention"]
                continue

            if not _retry_eligible(run):
                break
            if not _recheck_no_output(run):
                break
            next_chain = _retry_provider_chain(run)
            if not next_chain:
                run["retry_block_reason"] = "providers_exhausted_for_retry"
                break
            prepared = _svc()._prepare_retry_token(run)
            if prepared is None:
                run["retry_block_reason"] = "token_unavailable"
                break

            previous = run.get("provider") or {}
            _archive_attempt(run, "no_output", prepared["token_id_before"])
            _svc()._reset_attempt_state(run)
            current_chain = next_chain
            current_prompt = prepared["mention"]
            run["provider"] = oracle_module._provider_brief(current_chain[0])
            run["provider_id"] = current_chain[0].get("id")
            run["attempt_no"] = len(run["fallback_history"]) + 1
            _svc()._broadcast(run, "ai_invoke_provider_switched", {
                "run_id": run["run_id"],
                "group_id": run["group_id"],
                "from_provider_id": previous.get("id"),
                "from_provider_name": previous.get("name"),
                "to_provider_id": current_chain[0].get("id"),
                "to_provider_name": current_chain[0].get("name"),
                # [core] 3: the fourth switch reason. The existing three all mean
                # "it never started"; this one means "it started, finished politely and left
                # nothing" — the shape this incident actually had, and the more common one.
                "reason": "no_output",
                "detail": run["fallback_history"][-1].get("detail"),
                "attempt_no": run["attempt_no"],
                "retry_kind": "no_output",
                "hop_item_seq": run.get("hop_item_seq"),
                "token_id": prepared["token_id"],
                "token_reissued": prepared["reissued"],
            })

        if run.get("post_process_recovered"):
            return
        run["post_process_phase"] = "finalize"
        _svc()._finalize_run(run)
        if run.get("post_process_recovered"):
            return
        run["post_process_phase"] = "handoff"
        # (Q153 opt-1): the run is now finished, so start_run's active-run guard
        # is clear — re-spawn the next hop's worker if the self-chain flagged a boundary.
        _svc()._maybe_auto_resume_hop(run)
    except Exception:
        logger.exception("ai-invoke worker crashed for %s", run["run_id"])
        run["_terminal_abandoned"] = True
        if not run.get("post_process_recovered"):
            run["end_reason"] = (
                "cancelled" if run["cancel_event"].is_set() else "worker_error"
            )
        if post_process_completed is None:
            post_process_completed, post_process_timer = _start_post_process_recovery(run)
        # Judge and finalize are independent: a secondary judge exception must
        # never remove the finalizer, nor the low-level cleanup in finally.
        for name in ("_judge_hop", "_finalize_run"):
            if run.get("post_process_recovered"):
                break
            try:
                if name == "_judge_hop":
                    _apply_post_process_result(run, _svc()._judge_hop, _JUDGMENT_FIELDS)
                else:
                    _svc()._finalize_run(run)
            except Exception:
                logger.exception("ai-invoke %s failed for %s", name, run["run_id"])
    finally:
        try:
            if not run.get("_handoff_succeeded"):
                code = run.get("stop_code") or HOP_HANDOFF_FAILED_STOP_CODE
                if code == HOP_HANDOFF_STOP_CODE:
                    code = HOP_HANDOFF_FAILED_STOP_CODE
                terminal.abandon_handoff(run, stop_code=code)
        except Exception:
            logger.exception("ai-invoke terminal handoff cleanup failed for %s", run["run_id"])
        finally:
            # This boundary does not call finalize. It also runs when finalize
            # was replaced, failed before entry, or failed in its own cleanup.
            for _ in range(2):
                if terminal.cleanup(
                    run, handoff=bool(run.get("_handoff_succeeded")),
                    reason="worker_terminal",
                ):
                    break
            _stop_post_process_recovery(post_process_completed, post_process_timer)


def _retry_eligible(run: dict) -> bool:
    """May this hop open ANOTHER attempt? (this exact order.)

    Condition 3 is the axis the whole fix turns on. The existing provider-switch test is
    "exit code != 0 within 15 seconds", which the incident's worker passed cleanly: it ran for
    145 seconds, reported that it could not work, and exited 0. That is not a startup failure —
    it is a completed attempt with nothing to show, and it needs an edge of its own.
    """
    if run.get("remote_final_failure"):
        # a remote final failure is never retried
        # inside the same run, on any connection.
        return False
    scope_retry = oracle_module._scope_oracle_retry_run(run)
    # a Graph node's single 'new' run whose card picked restarts
    # (admission `node_restart_open`) retries like a continuous hop; other single runs do not.
    if run.get("mode") != "continuous" and not scope_retry and not run.get("node_restart_open"):
        return False
    cancel_event = run.get("cancel_event")
    if cancel_event is not None and cancel_event.is_set():
        return False
    if run.get("end_reason") != "exited":
        # cancelled / timeout / user_paused are human or clock decisions — reviving them would
        # override the person who made them. all_providers_failed is already the provider
        # walk's own verdict, reached inside the attempt.
        return False
    if run.get("pause_requested"):
        return False
    if run.get("completion_oracle") is not None and not scope_retry:
        # the ENGINE's own scope default judge is re-askable —
        # `_recheck_no_output` below does exactly that before a second worker starts. A
        # caller's override is not, so it keeps the original block.
        return False
    if run.get("action_scope") in ("workflow_decide", "resolve_conflict"):
        return False
    if int(run.get("docs_target") or 0) < 1 and not scope_retry:
        # start_run pins a scope-oracle run's docs_target to 0 because its
        # token cannot register a document at all. For that run the count is not a low
        # number — it is not a measurement.
        return False
    review_hop_recovery = oracle_module._review_hop_recovery_open(
        run.get("mode"), run.get("action_scope"), run.get("scope_oracle_run"),
        run.get("hop_kind"),
    )
    rework_no_output_recovery = oracle_module._rework_hop_no_output_recovery_open(
        run.get("mode"), run.get("action_scope"), run.get("scope_oracle_run"),
        run.get("hop_kind"), run.get("outcome"),
    )
    if (_svc().peek_auto_resume(run.get("group_id")) is not None
            and not review_hop_recovery and not rework_no_output_recovery):
        # The review gate queues its next intent before spawning either kind of hop.
        # That pre-spawn entry does not prove an empty gate-owned hop handed off.
        # A rework with output still keeps this guard: its edit token can revise the
        # document mid-run, and another attempt could write a second revision.
        return False        # this hop DID hand off; the next hop is already queued
    # (review rej_01M4HRWSVP3M0BSH finding 2): the question probe sits ABOVE
    # the partial-output and scoped-success guards below. A hop that landed part of its
    # documents and then registered a Q is still waiting on an answer; before this it left
    # through "partial output is still output" with no stop code, so the chain was neither
    # parked on question_pending nor handed to the responder. Only a hop that did NOT
    # complete qualifies, and only for a Q this very run registered (`_has_pending_question`
    # keys on asker_ai_run_id) — an older or foreign open Q never relabels a hop.
    if run.get("outcome") != "complete" and _svc()._has_pending_question(
            run.get("doc_ref"), run.get("run_id")):
        # follow-up proposal 1: this hop stopped to wait for a human answer, not because
        # it failed — spending another attempt (and another provider) on a question the
        # human has not even seen yet would waste both without ever getting a different
        # outcome. _resolve_stop_code below reads this back into "question_pending" instead
        # of "no_output_exhausted" so the false-failure notification never fires.
        run["retry_block_reason"] = "question_pending"
        return False
    if int(run.get("docs_reached") or 0) >= 1:
        return False        # partial output is still output — a rerun would double-write
    if scope_retry and run.get("outcome") != "none":
        # the guard directly above cannot see a scope-oracle SUCCESS —
        # `_judge_hop` pins docs_reached to 0 for every scoped run, satisfied or not. Without
        # this line a rework that correctly raised the document's revision would qualify for a
        # retry and write a SECOND revision over its own work. The scoped equivalent of
        # "output is output" is the judge's own verdict, so require it explicitly.
        return False
    # Reached with outcome == "none" and no open Q of this run: the question probe above
    # already told a Q-only hop apart from one that died (§3-2).
    # 0443 T0002 (R0001): the cap is now the run's own resolved "재시작 횟수" pick
    # (attempts_max), not always the fixed constant — -1 means unlimited.
    attempts_max = run.get("attempts_max")
    if attempts_max is None:
        attempts_max = NO_OUTPUT_MAX_ATTEMPTS
    if attempts_max != -1 and int(run.get("attempts_used") or 0) >= attempts_max:
        return False
    if _retry_remaining_sec(run) < RETRY_MIN_REMAINING_SEC:
        # the reading, not the gate, changed — `_retry_remaining_sec` is
        # min(no-progress clock, absolute ceiling). A hop that ran 90 productive minutes on
        # a 60-minute threshold has a NEGATIVE `_remaining_sec` and would have been refused
        # a retry for a budget it never actually exhausted. With no watchdog anchor recorded
        # the two readings are identical, so every case below still decides as it did.
        # the hole the earlier implementation / the earlier implementation explicitly left to R5. This gate
        # blocked the retry and said nothing. `_stop_reason_text` already listed "a budget too
        # far spent" among the reasons no further attempt opened, but no code ever SET that
        # reason, so the only durable field (stop_reason) read "produced no document in N
        # attempts" and the real cause never left the process. No new stop_code: the reason
        # rides the existing "No further attempt was opened: <reason>." tail on
        # no_output_exhausted. Ordered BELOW the question_pending probe on purpose — a Q stop
        # is not a failure and must keep its own name.
        run["retry_block_reason"] = "budget_exhausted"
        return False
    # register_errors / tool_call_misses / turn_limit_exhausted deliberately do NOT block:
    # "tried to register and failed" is still zero documents, and another AI may get through.
    return True


def _retry_provider_chain(run: dict) -> list[dict]:
    """Return the same selected provider for this hop's no-output retry.

    replaces both older schedules — individual -> individual -> common and
    configured-order fallback — with one contract for every origin tier: a retry NEVER
    replays the priority tiers or falls back to another provider, only the finalized chain
    head. 0443 T0002 (R0001) makes how MANY retries fire a per-run pick ("재시작 횟수")
    instead of a fixed one-shot — `attempts_max` (see _resolve_restart_max_attempts) is
    the same cap `_retry_eligible` already checked before calling this, re-checked here
    as a second line of defense; -1 means unlimited.
    """
    attempts_used = int(run.get("attempts_used") or 0)
    attempts_max = run.get("attempts_max")
    if attempts_max is None:
        attempts_max = NO_OUTPUT_MAX_ATTEMPTS
    if attempts_max != -1 and attempts_used >= attempts_max:
        return []
    if oracle_module._review_hop_recovery_run(run):
        # retry the provider that ACTUALLY STARTED this attempt
        # (`run["provider_id"]`, set by `_execute_provider_chain` even when it had to walk
        # past an earlier startup failure in the SAME attempt), never the original
        # priority-tier head. A reviewer-override hop's chain is already a single provider
        # so this is a no-op for it; an unpinned review hop's chain can hold several, and
        # the no-verdict retry must not re-walk that tier a second time.
        selected_provider_id = (
            run.get("provider_id") or run.get("continuation_selected_provider_id")
        )
    else:
        selected_provider_id = run.get("continuation_selected_provider_id")
    if not selected_provider_id:
        return []
    try:
        # same provider, including the requester's own AI.
        selected = ai_settings_service.run_selectable_provider(run, selected_provider_id)
    except Exception:
        logger.warning("ai-invoke retry chain lookup failed for %s", run["run_id"], exc_info=True)
        return []
    return [selected] if selected else []


class _BearerOnlyRequest:
    """Request stand-in for direct in-process calls (0505 T0018).

    `conversation_routes._authenticate`/`auth_outbound.verify_bearer` never read
    anything off a live Request except this header, so a full ASGI Request is
    unnecessary for the two sites that no longer dial self-HTTP.
    """

    __slots__ = ("headers",)

    def __init__(self, raw_token: str) -> None:
        self.headers = {"Authorization": f"Bearer {raw_token}"}


def _api_read_document(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    """in-process call, not self-HTTP -- same GET-skips-the-lease-middleware
    reasoning as _conversation_context above. `_api_bound_request`/`_api_create_question`
    keep dialing self-HTTP unchanged; this is the only call inside the shared dispatch
    branch (1707-1719) that no longer does.

    document_routes.get_document/get_document_section are FastAPI route functions whose
    Query(...)-typed parameters must all be passed explicitly here -- calling one without
    a value falls back to the raw `Query` sentinel object, not the default it wraps.
    `_BearerOnlyRequest` stands in for the real Request: verify_bearer, reused unchanged,
    only ever reads `request.headers`, and neither route reads anything else off it.

    transport_api_base is still resolved here even though it is no longer dialed, so
    DB0005 2's "first opener wins" diagnostic keeps reporting the same per-hop value
    regardless of which of the seven sites happens to run first (the earlier implementation judgment:
    last_tool_name/transport_api_base semantics are left unchanged for this site).
    """
    if run.get("transport_api_base") is None:
        run["transport_api_base"] = provider_api._sanitize_diagnostic_base(provider_api._resolve_transport_api_base(run))
        run["transport_fallback_kind"] = run.get("_transport_fallback_kind_resolved")
    from flowgate.workspace.document.core import v1_routes as document_routes
    fake_request = _BearerOnlyRequest(raw_token)
    try:
        if not tool_input:
            response = document_routes.get_document(fake_request, run["doc_ref"])
        else:
            query = {}
            for key in ("section", "section_id"):
                if key in tool_input:
                    query[key] = tool_input[key]
            for key in ("lines", "chars"):
                if key in tool_input:
                    # Public schemas use typed ranges; the document HTTP contract is a-b.
                    value = tool_input[key]
                    query[key] = f"{value['start']}-{value['end']}"
            response = document_routes.get_document_section(
                fake_request, run["doc_ref"],
                section=query.get("section"), section_id=query.get("section_id"),
                lines=query.get("lines"), chars=query.get("chars"),
                include_children=True, max_chars=None, revision_no=None,
            )
    except Exception as exc:
        return 0, {"error": str(exc)}
    return response.status_code, json.loads(response.body)
