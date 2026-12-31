"""No-output retry support: attempt state, retry token re-preparation and the run clocks
(moved out of `worker.py`).
"""

from __future__ import annotations

import time
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.workspace.question.repository import (
    question_items as db_question_items, questions as db_questions,
)
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.workspace.question import q as q_service
from flowgate.ai.source import register_binding
from flowgate.account.identity.tokens import service as token_service
from flowgate.flow.workplan.plan import attachment as work_plan_attachment_service
from flowgate.ai.invoke.engine import admission, carryover, oracle as oracle_module
from flowgate.ai.invoke.engine.runtime import (
    RETRY_MIN_REMAINING_SEC, REVIEW_HOP_KIND, REWORK_HOP_KIND, _absolute_remaining_sec,
    _note_issued_prompt, _note_issued_raw_token, _svc, excerpt, logger, prompt_digest,
)
from flowgate.ai.invoke.engine.worker_register import _adopt_continuation_token


# ── No-output retry ─────────────────────────────────

def _attempt_elapsed_sec(run: dict) -> int:
    started = run.get("attempt_started_mono") or run.get("started_mono") or time.monotonic()
    return max(0, int(time.monotonic() - started))


def _has_pending_question(doc_ref: Optional[str], asker_run_id: Optional[str] = None) -> bool:
    """Does doc_ref carry a query THIS run is still waiting on?

    An open
    container alone is not evidence. An older Q, a human's Q or another run's Q can keep
    the same anchor 'pending' indefinitely, and a new hop that then ends empty would park
    as question_pending with no item the responder dispatch may take (it only takes items
    ``asker_ai_run_id == this run``), so the chain stalled for good. The probe is now true
    only when an open item was AI-registered by ``asker_run_id`` — the same key the
    dispatch uses, so a question_pending park always has something to dispatch.

    q_service.add_questions/register_answer keep the container's status 'pending' for as
    long as any item has answer_count=0, and flip it to 'done' only once every item is
    answered — so 'pending' here means exactly "a Q was just registered and nobody has
    answered it yet", never a stale done container. An AI that registers a Q and exits
    (mention_service._REMINDER_TEXT explicitly tells it to) produced nothing on purpose;
    treating that hop the same as one that silently failed is the defect this guards.

    The registration router does not query doc_ref directly either — past the first hop
    it reanchors the container through q_service.resolve_question_anchor before touching
    it (q_tapi_routes.py). Querying doc_ref (the run's spine) here would silently miss
    every container the router actually wrote once that reanchoring moved off the spine.
    """
    if not doc_ref or not asker_run_id:
        return False
    try:
        anchor = q_service.resolve_question_anchor(doc_ref)
        container = db_questions.get_container_by_doc(anchor)
        if not container or container.get("status") != "pending":
            return False
        unanswered = db_question_items.list_unanswered(container["id"])
    except Exception:
        logger.warning("ai-invoke pending-question probe failed for %s", doc_ref, exc_info=True)
        return False
    return any(
        (row.get("asker_kind") or "") == "ai" and row.get("asker_ai_run_id") == asker_run_id
        for row in unanswered or []
    )


def _recheck_no_output(run: dict) -> bool:
    """Last gate before a retry: is the hop STILL empty? (the last guard against duplicate documents.)

    The judge already waited out the settle window, but a registration can land between that
    judgment and the moment a second worker would start. Two documents from one hop is worse
    than one wasted hop, so ask again and cancel the retry if anything appeared.
    """
    if oracle_module._scope_oracle_retry_run(run):
        # a rework run never creates a document, so the document query below
        # would answer "still empty" for it under every circumstance — turning the one guard
        # standing between a late write and a duplicate one into a constant True. Ask the
        # scope's own judge again instead, exactly as `_judge_hop` did.
        oracle = run.get("completion_oracle")
        if oracle is None:
            return False
        try:
            satisfied = bool(oracle())
        except Exception:
            logger.warning("ai-invoke scoped retry recheck failed for %s",
                           run["run_id"], exc_info=True)
            # Deliberately the opposite of the document path's fallback below: when the judge
            # cannot answer, a wasted hop is cheaper than a second revision written over the
            # worker's own.
            return False
        if not satisfied:
            return True
        # The same shape `_judge_hop` gives a satisfied scope oracle.
        run["docs_reached"] = 0
        run["reached_doc_ids"] = []
        run["outcome"] = "complete"
        run["oracle_mismatch"] = False
        return False
    try:
        new_docs = _svc()._oracle_new_docs(run)
    except Exception:
        logger.warning("ai-invoke retry recheck failed for %s", run["run_id"], exc_info=True)
        return True
    if not new_docs:
        return True
    hop_target = run.get("docs_target") or 1
    if run.get("mode") == "continuous" and _svc().peek_auto_resume(run.get("group_id")) is not None:
        hop_target = 1
    run["docs_reached"] = len(new_docs)
    run["reached_doc_ids"] = [d["doc_id"] for d in new_docs]
    run["outcome"] = "complete" if len(new_docs) >= hop_target else "partial"
    run["oracle_mismatch"] = False
    return False


def _token_reusable(row: dict) -> bool:
    """Can the dead attempt's work token simply be handed to the next provider?

    Not merely "is it alive": a token with two minutes left would expire mid-attempt, and
    handing a worker a token that dies under it is worse than minting a fresh one.
    """
    if row.get("consumed_at") or row.get("revoked_at"):
        return False
    expires_at = row.get("expires_at")
    if not expires_at:
        return False
    try:
        remaining = (
            datetime.fromisoformat(str(expires_at)) - datetime.now(timezone.utc)
        ).total_seconds()
    except Exception:
        return False
    return remaining >= RETRY_MIN_REMAINING_SEC


def _token_still_valid(row: dict) -> bool:
    """Could this token still authenticate? Neither consumed nor revoked, and not past expires_at.

    Unlike `_token_reusable` there is no safety margin: a token with one second left still
    authenticates for that second. An expiry that is missing or cannot be read counts as valid.
    """
    if row.get("consumed_at") or row.get("revoked_at"):
        return False
    expires_at = row.get("expires_at")
    if not expires_at:
        return True
    try:
        remaining = (
            datetime.fromisoformat(str(expires_at)) - datetime.now(timezone.utc)
        ).total_seconds()
    except Exception:
        return True
    return remaining > 0


# The token action_scope each document review loop stage submits under: a review hop posts
# its verdict with a review token, a rework hop posts its revision with an edit token.
_LOOP_STAGE_ACTION_SCOPE = {REVIEW_HOP_KIND: "review", REWORK_HOP_KIND: "edit"}


def _token_fits_loop_stage(row: dict, loop_stage: str) -> bool:
    """Does the token's action_scope match the review-loop stage it would be handed to?

    A rework hop that never submitted through /inbox (a test card reworks through the
    scenario API only) leaves its edit token unconsumed, so `_token_reusable` alone would
    hand it to the next review hop, whose verdict /inbox then refuses with a context
    binding mismatch. An unknown stage has no matching scope and is never a fit.
    """
    expected = _LOOP_STAGE_ACTION_SCOPE.get(loop_stage)
    return expected is not None and row.get("action_scope") == expected


def _retire_stage_mismatched_token(run: dict, token_id: str) -> bool:
    """Revoke the previous review-loop stage's token; True only once it can no longer authenticate.

    The revoke's own outcome is not trusted either way. The row is read again afterwards, and the
    next stage may start only when that row is consumed, revoked, past expires_at or gone. A token
    that is still valid, or a row that cannot be read, returns False: the caller then stops the
    stage switch instead of starting the next stage while the old token still works.
    """
    try:
        token_service.revoke(token_id, reason="document_review_loop_stage_scope_mismatch")
    except Exception:
        logger.warning("ai-invoke %s: stage-mismatched review-loop token revoke failed",
                       run["run_id"], exc_info=True)
    try:
        row = db_tokens.get_by_id(token_id)
    except Exception:
        logger.error("ai-invoke %s: stage-mismatched review-loop token %s could not be re-read "
                     "after its revoke", run["run_id"], token_id, exc_info=True)
        return False
    if row is not None and _token_still_valid(row):
        logger.error("ai-invoke %s: stage-mismatched review-loop token %s is still valid after "
                     "its revoke; the next stage does not start", run["run_id"], token_id)
        return False
    return True


def _prepare_retry_token(run: dict, *, loop_stage: Optional[str] = None) -> Optional[dict]:
    """A usable work token + prompt for the next attempt.

    Reuse first. A dead hop's token is normally neither consumed nor revoked — the review found
    24 of them sitting in the tokens table, one being this incident's own tok_20260730_000032 —
    so the next provider can just be handed the same one. Reissue only when it is spent, revoked
    or about to expire: advance_workflow re-opens the SAME head (this hop registered nothing, so
    the effective head has not moved) and revokes the stale token itself, which is why this can
    neither double-issue nor skip a slot. No reissue path at all means no retry.

    ``loop_stage`` is the stage a document review loop is switching to. When given, a token
    that is neither consumed nor revoked and whose action_scope does not fit that stage is
    revoked instead of reused, however long it has left, and the reissue below mints one for
    the stage. If that token cannot be confirmed as revoked (or consumed, or expired), None is
    returned and no new token is issued, so the caller stops the switch. Without ``loop_stage``
    (a same-stage retry, or an ordinary run) reuse is decided exactly as before.
    """
    token_id = run.get("token_id")
    row = None
    if token_id:
        try:
            row = db_tokens.get_by_id(token_id)
        except Exception:
            logger.warning("ai-invoke retry token lookup failed for %s",
                           run["run_id"], exc_info=True)
            row = None
    stage_switch = loop_stage is not None and bool(run.get("document_review_loop"))
    if stage_switch and token_id and (row is None or (
            not _token_fits_loop_stage(row, loop_stage)
            and not row.get("consumed_at") and not row.get("revoked_at"))):
        # The previous stage's token is retired before the next stage's token is minted,
        # however long it has left: the reissue below never revokes it, so one skipped here
        # would stay valid next to the new token until it expired. A row that could not be
        # read is retired the same way, since nothing says it is not still valid.
        if not _retire_stage_mismatched_token(run, token_id):
            return None
    elif row is not None and _token_reusable(row):
        return {"mention": run.get("mention"), "token_id": token_id,
                "token_id_before": token_id, "reissued": False}

    issue_builder = run.get("issue_builder")
    if issue_builder is None:
        return None
    try:
        issue = admission._call_issue_builder(issue_builder, run["run_id"])
    except work_plan_attachment_service.PreInstructionAttachmentError:
        # A rework issue_builder
        # (issue_rework_request) that raises this directly has already revoked the token
        # it minted before re-raising (invoke_mention_service.issue_rework_request). The
        # broad `except Exception` below used to catch this too, folding it into the
        # generic "reissue failed" log + None — which erased the specific code and, at
        # the review-loop call site, surfaced only as a generic
        # document_review_loop_transition_failed. Re-raising here lets it reach the
        # same fail-closed handling every other mid-run PreInstructionAttachmentError
        # gets: propagate out of _worker's outer try/except (end_reason="worker_error",
        # full exception logged) rather than a new bespoke stop_reason.
        raise
    except Exception:
        logger.warning("ai-invoke retry token reissue failed for %s",
                       run["run_id"], exc_info=True)
        return None
    mention = issue.get("mention")
    if not mention:
        return None
    if run.get("mode") == "continuous" or (
        run.get("mode") == "single" and run.get("action_scope") == "new"
    ):
        retry_audit: dict = {}
        try:
            mention = admission._inject_hop_notes(
                mention,
                run["doc_ref"],
                default_note=run.get("continuation_default_note"),
                note_overrides=run.get("continuation_note_overrides"),
                instruction_mode=run.get("continuation_instruction_mode"),
                auto_approve_item_seqs=run.get("continuation_auto_approve_item_seqs"),
                fold_worker_item_seq=(run.get("mode") == "continuous"),
                locale=run.get("continuation_locale"),
                audit=retry_audit,
            )
        except work_plan_attachment_service.PreInstructionAttachmentError:
            # (review finding 2): unlike issue_rework_request above, this
            # builder (a plain 'new'-scope issuer) already minted and returned a live
            # token before this call ever runs, and run["token_id"]/run["raw_token"] are
            # not updated to it until AFTER this block succeeds (below). Without this
            # revoke the new token would never be recorded on the run and never revoked
            # either — an orphan the finalizer can't see because it only knows the OLD
            # token_id. Revoke it by its own id (never `token_id`, the stale variable
            # still bound to the PREVIOUS attempt's token) before propagating.
            new_token_id = issue.get("token_id")
            if new_token_id:
                try:
                    token_service.revoke(
                        new_token_id, reason="ai_invoke_pre_instruction_attachment_invalid"
                    )
                except Exception:
                    logger.warning(
                        "orphaned retry token revoke failed for %s (run %s)",
                        new_token_id, run["run_id"], exc_info=True,
                    )
            raise
        # a retry rebuilds the prompt from scratch, so the audit must
        # point at THAT prompt — otherwise attempt 1's hash gets attached to attempt 2's
        # run while still claiming "the note went in".
        run.update(retry_audit)
    before = token_id
    # (self-review of the earlier implementation): both halves of the run's token identity land
    # HERE, adjacent, before anything that can fail runs. They used to straddle the group
    # lease block below -- token_id first, raw_token only after it -- so a lease-DB write,
    # or the document_review_loop token lookup inside it, that raised left the run holding a
    # NEW token_id next to the OLD raw_token. Neither caller (worker.py:137/169) wraps this
    # function in try/except, so that half-updated pair is what the finalize path persists
    # and what the next hop would have sent: a 401 "Token is invalid" of exactly the kind
    # The review reported. `_note_issued_raw_token` moves up with them for the same reason --
    # the new raw token exists in the tokens table the instant issue_builder returns, so
    # `_redact_secrets` must already know it before any code that can fail and log.
    run["token_id"] = issue.get("token_id")
    run["raw_token"] = issue.get("raw_token") or run.get("raw_token")
    # a reissued token's scratch must travel
    # WITH it -- required key, no `or run.get(...)` fallback. The production
    # issue_builder contract (chain.py/review.py/qa_routes.py, and start_run's own
    # inline token_service.issue() call) always returns "scratch_dir"; falling back to
    # the previous hop's run["token_scratch_dir"] would let FLOWGATE_TOKEN (new issue)
    # and FLOWGATE_SCRATCH (stale issue) point at two different token grants the
    # instant a mock or a future issuer ever omitted the key -- exactly the invariant
    # this field exists to protect.
    previous_token_scratch = run.get("token_scratch_dir")
    run["token_scratch_dir"] = issue["scratch_dir"]
    _note_issued_raw_token(run, run.get("raw_token"))
    if run.get("document_review_loop") and not _adopt_continuation_token(
        run, run.get("raw_token"), pinned_doc=str(run.get("doc_ref") or ""),
    ):
        # a review loop's reissued token --
        # a stage switch (review <-> edit, worker.py transition block) or a same-stage retry --
        # moves register_context and current_token_id with it, so the /inbox edit boundary and
        # the API provider dispatch compare against THIS token, not the run's start scope or the
        # previous hop's token. run["action_scope"] (oracle/judge) is left as it was. A token the
        # run may not adopt -- unverifiable, outside its project/group, or naming another
        # document than the loop's own (run["doc_ref"]) -- is revoked and the reissue
        # fails explicitly: both callers already stop on None
        # (document_review_loop_transition_failed / retry_block_reason=token_unavailable), so
        # no next hop starts on a half-moved token/context pair. This runs BEFORE the group
        # lease is re-pointed below, so a refused token never reaches the lease either: the
        # lease, register_context and current_token_id all still name the previous token.
        logger.error("ai-invoke %s: reissued review-loop token could not be bound to the run",
                     run["run_id"])
        try:
            token_service.revoke(run["token_id"], reason="document_review_loop_context_adopt_failed")
        except Exception:
            logger.warning("ai-invoke %s: unbound review-loop token revoke failed",
                           run["run_id"], exc_info=True)
        return None
    if run.get("group_id"):
        # a document_review_loop hop's reissued token can carry a DIFFERENT
        # action_scope than the run started with (review <-> edit as the loop alternates
        # stages) — refresh the lease's recorded scope to match, or mutation_policy's
        # owner-match check 403s the very next real call this token makes. Every other
        # (non-loop) run keeps one scope for its whole lifetime, so this lookup is skipped
        # for them and update_token's action_scope stays None (no behavior change).
        reissued_action_scope = None
        if run.get("document_review_loop") and run["token_id"]:
            reissued_token = db_tokens.get_by_id(run["token_id"])
            reissued_action_scope = reissued_token.get("action_scope") if reissued_token else None
        db_group_ai_leases.update_token(
            run["group_id"], run["run_id"], run["token_id"], action_scope=reissued_action_scope,
        )
    # the run scratch's owner record lists every token this run held, so a
    # later run can prove the retained directory belongs to the row that names it (0138).
    carryover.bind_run_token(run, issue.get("token_id"))
    # (R2): the new token cannot submit files from the old
    # token's scratch or the run's cwd. Copy those drafts into the new token's scratch and
    # say so in the prompt; never moves, deletes or submits anything (carryover.py). After
    # the token is fully adopted (lease re-pointed), so a refused reissue copies nothing.
    mention = carryover.carry_into_reissued_token(
        run, previous_token_id=before, previous_token_scratch=previous_token_scratch,
        issue=issue, mention=mention,
    )
    run["mention"] = mention
    _note_issued_prompt(run, mention)
    run["prompt_final_length"], run["prompt_final_sha256"] = prompt_digest(mention)
    if issue.get("worker_document_type"):
        run["worker_document_type"] = issue.get("worker_document_type")
    if issue.get("auto_handled_item_seqs") is not None:
        # a retry re-enters the SAME hop's issuer after its first attempt already
        # expanded the instruction head, so the retry's own advance finds nothing left and
        # reports []. Overwriting erased the only record that the server expanded that T/N in
        # this run; keep what earlier attempts handled and append anything new.
        handled = list(run.get("auto_handled_item_seqs") or [])
        for item_seq in issue.get("auto_handled_item_seqs") or []:
            if item_seq not in handled:
                handled.append(item_seq)
        run["auto_handled_item_seqs"] = handled
    return {"mention": mention, "token_id": issue.get("token_id"),
            "token_id_before": before, "reissued": True}


def _no_output_detail(run: dict) -> Optional[str]:
    """The sentence that finally reaches a human.

    In the incident this text existed, was precise, and even named its own fix — and lived only
    in a scratch file the server deletes after the retention period.

    API providers branch to diagnosis by category (exit_code / register_errors /
    tool_call_misses / turn_limit_exhausted) instead of generic "worker exited"; CLI providers
    keep the generic form for backward compat.

    API provider exit None now shows status by category (completed/failed) rather
    than generic "worker exited None".
    """
    provider = run.get("provider") or {}
    is_api_provider = provider.get("exec_type") == "api"

    if is_api_provider:
        # API provider: return diagnostic category first
        register_errors = run.get("register_errors") or []
        if register_errors:
            reasons = []
            for err in register_errors:
                reason = err.get("reason", "registration error")
                status = err.get("status")
                reasons.append(f"{reason}{'/' + str(status) if status else ''}")
            return f"register failed: {'; '.join(reasons)}"

        if run.get("turn_limit_exhausted"):
            return "worker stopped: turn limit exhausted"

        tool_misses = run.get("tool_call_misses") or 0
        if tool_misses > 0:
            return f"worker stopped: tool not called {tool_misses} time(s)"

        if run.get("oracle_mismatch"):
            return "worker stopped: oracle mismatch detected"

        # Fallback: check exit status to determine completed vs failed
        exit_code = run.get("exit_code")
        if exit_code is None:
            return "completed: no output to register"
        else:
            head = (
                f"failed: worker exited {exit_code} after {_attempt_elapsed_sec(run)}s "
                "without registering a document"
            )
            message = excerpt(run.get("last_message"))
            return head if not message else f"{head}; last message: {message}"
    else:
        # CLI provider: keep generic form for backward compat
        head = (
            f"worker exited {run.get('exit_code')} after {_attempt_elapsed_sec(run)}s "
            "without registering a document"
        )
        message = excerpt(run.get("last_message"))
        return head if not message else f"{head}; last message: {message}"


def _archive_attempt(run: dict, reason: str, token_id: Optional[str]) -> None:
    """Fold the attempt that just ended into the history."""
    run["fallback_history"].append({
        "provider_id": run.get("provider_id"),
        "provider_name": (run.get("provider") or {}).get("name"),
        "reason": reason,
        "detail": _no_output_detail(run),
        "token_id": token_id,
        "attempt_no": run.get("attempt_no"),
        "exit_code": run.get("exit_code"),
        "duration_sec": _attempt_elapsed_sec(run),
    })
    # Keep the most recent NON-EMPTY message: a later attempt may say nothing at all, and the
    # sentence that explains the failure is usually the one an earlier attempt left behind.
    if run.get("last_message"):
        run["last_message_seen"] = run["last_message"]


def _reset_attempt_state(run: dict) -> None:
    """Clear the per-ATTEMPT observations, keep the per-HOP identity.

    run_id / started_mono / timeout_sec / deadline_at / baseline_seq all survive: one hop gets
    one budget and one baseline no matter how many attempts it spends inside them.
    """
    run["exit_code"] = None
    run["timed_out"] = False
    run["last_message"] = None
    run["last_message_received"] = False
    run["stdout_tail"] = None
    run["stderr_tail"] = None
    # : register_errors stays the per-ATTEMPT list the
    # judges read (_no_output_detail, the API diagnosis, finalize's ending), so it is still
    # emptied here. The axis-classified binding rejections it holds (1st-stage inbox and
    # 2nd-stage register_dispatch records) are a per-RUN diagnosis, though, and finalize
    # flushes them to register_context_failures only once, at the end -- so a review loop's
    # stage switch or a same-stage retry used to drop every earlier hop's 403s before they
    # reached the DB. They move to the run-lifetime register_failures_carried list first.
    register_binding.carry_failures(run)
    run["register_errors"] = []
    run["tool_call_misses"] = 0
    run["turn_limit_exhausted"] = False
    # ( 3.3): "this attempt's last mediated self-HTTP call", not a
    # cross-attempt history -- reset alongside the three siblings above.
    run["last_tool_name"] = None
    run["last_tool_status"] = None
    run["last_tool_error"] = None
    # re-derive next attempt's transport base rather than trust a value
    # cached from a prior attempt -- the recompute is cheap and this keeps the cache
    # from ever outliving the per-attempt state it was read alongside.
    run["_transport_api_base_resolved"] = None
    # the fallback-kind cache is computed alongside the transport
    # base above and must not outlive it either.
    run["_transport_fallback_kind_resolved"] = None
    run["attempt_started_mono"] = time.monotonic()
    # the previous attempt's watchdog verdict is not this one's. The
    # no-progress window is re-anchored when the next watchdog starts; the absolute
    # ceiling is not, because started_mono survives this reset by the contract above.
    run["watchdog_kill"] = None
    # codex writes its final message to a file in the run scratch. Leaving the previous
    # attempt's file behind would let the next attempt inherit words it never said.
    try:
        stale = Path(run["scratch_dir"]) / "last_message.txt"
        if stale.is_file():
            stale.unlink()
    except Exception:
        logger.warning("ai-invoke stale last-message cleanup failed for %s",
                       run["run_id"], exc_info=True)


def _now_mono() -> float:
    """The monotonic clock behind ONE name, so the watchdog's 30-minute and 4-hour
    edges can be exercised without waiting for them. Nothing else
    about it differs from calling time.monotonic() directly."""
    return time.monotonic()


def _remaining_sec(run: dict) -> float:
    """The hop's nominal budget measured from hop START — unchanged, and still exactly
    what the `timeout_sec` / `deadline_at` of every response and stored row means.

    that deadline is now the EARLIEST this run may be stopped rather
    than the latest, and it lands only if the run shows nothing new for the whole
    budget. The two helpers below are the ones the watchdog and the retry gate ask.
    """
    if run.get("chat_timeout_policy"):
        return _absolute_remaining_sec(run)
    return run["timeout_sec"] - (time.monotonic() - run["started_mono"])


def _stall_remaining_sec(run: dict) -> float:
    """Seconds left on the NO-PROGRESS clock.

    The same budget with a different anchor: it runs from the last point this run was
    known to be moving (`stall_anchor_mono` — set when an attempt launches, moved
    forward by every observed document or source change) instead of from hop start.
    With no anchor recorded this is precisely `_remaining_sec`, which is why a run that
    never had a watchdog keeps its previous behaviour to the second.
    """
    if run.get("chat_timeout_policy"):
        return float("inf")
    anchor = run.get("stall_anchor_mono")
    if anchor is None:
        anchor = run["started_mono"]
    return run["timeout_sec"] - (_svc()._now_mono() - anchor)


def _retry_remaining_sec(run: dict) -> float:
    """The budget the retry gate asks about: how long could another attempt run?

    `_remaining_sec` alone would answer "none" for every hop that
    legitimately outlived its no-progress threshold BY WORKING, and `_retry_eligible`
    would then report `budget_exhausted` for a run with hours of ceiling left. Both
    limits are real, so the smaller one is the answer.
    """
    return min(_stall_remaining_sec(run), _absolute_remaining_sec(run))
