"""The merge review read and its conversation turns (moved from ``review``)."""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GitServiceError, MAX_CHAT_MESSAGE_CHARS, MAX_CHAT_TURNS, REVIEW_PENDING_STATES, REVIEW_STATE_COMPLETED,
    _session_owner_type, db_git, now_iso, review_messages, template_provision, tr_conflict_review,
)
from flowgate.delivery.gate.merge.review_common import (
    _owner_kw, _session_project,
)
from flowgate.delivery.gate.merge.review_session import (
    _branch_merge_review_fields, _is_tr_conflict_merge, _merge_review_session, _review_session_of_owner,
    _touch_review_activity,
)
from flowgate.delivery.gate.merge.review_write_plan import (
    _apply_write_plan_locked,
)


def get_merge_review(group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None) -> dict:
    """Approval-screen payload (GET .../review) assembled ENTIRELY from
    the frozen candidate — never a fresh worktree read.

    a TR conflict session is reviewed on the same screen; its payload comes
    from ``tr_conflict_review`` in the same shape.

    task 4(c): opening (reading) a review is NOT activity —
    a GET never calls ``touch_session``, so a screen left open (or polled) cannot keep
    pushing the sweep TTL forward. Only real operations count: a resolution submit and a
    review conversation turn (``send_review_message``)."""
    if _is_tr_conflict_merge(group_id, merge_id, project_id):
        return tr_conflict_review(group_id, merge_id)
    from flowgate.delivery.gate.merge.finalize import recovery
    row = _review_session_of_owner(group_id, merge_id, project_id)
    ctx = db_git.session_context(row)
    if recovery.supported(row) and recovery.needed(ctx):
        if ctx.get("review_state") == REVIEW_STATE_COMPLETED and ctx.get("pending_conversation_run_id"):
            # Approval can finish before its conversation worker. Preserve the
            # late answer, but never apply its stale write plan or require the
            # completed attempt's workspace to still exist.
            _materialize_pending_conversation_run(
                group_id, merge_id, _session_project(row), None, None, stale_only=True,
            )
            row = db_git.get_session(merge_id)
            ctx = db_git.session_context(row)
        return {"ok": True, "result": {
            "group_id": group_id, "merge_id": merge_id,
            "review_state": ctx.get("review_state"), "review_fingerprint": ctx.get("review_fingerprint"),
            "approval_attempt_id": ctx.get("approval_attempt_id"),
            "changes": ctx.get("changes") or [], "conflict_origins": ctx.get("conflict_origins") or [],
            "conversation": ctx.get("conversation") or [],
            "held_test_operations": ctx.get("held_test_operations") or [],
            "pending_conversation": _pending_conversation_view(ctx),
            "can_approve": False, "can_reject": False, "can_send": False,
            "reconciliation_kind": ctx.get("reconciliation_kind"),
            "last_error": recovery.clean(ctx.get("last_error")), "recovery": recovery.projection(row, probe=True),
        }}
    _session, _context, project_id, base_root, base_branch = _merge_review_session(
        group_id, merge_id, **_owner_kw(project_id),
    )
    _materialize_pending_conversation_run(group_id, merge_id, project_id, base_root, base_branch)
    session = db_git.get_session(merge_id)
    context = db_git.session_context(session)
    review_state = context.get("review_state")
    if not review_state:
        raise GitServiceError(409, "review_not_ready", "this merge has not reached review yet")
    pending = review_state in REVIEW_PENDING_STATES
    return {
        "ok": True,
        "result": {
            "group_id": group_id,
            "merge_id": merge_id,
            "review_state": review_state,
            "review_fingerprint": context.get("review_fingerprint"),
            "instruction_generation": int(context.get("instruction_generation") or 0),
            "base_head": context.get("base_head"),
            "merge_head": context.get("merge_head"),
            "snapshot_tree": context.get("snapshot_tree"),
            "changes": context.get("changes") or [],
            "conflict_origins": context.get("conflict_origins") or [],
            # resolver `supersede` declarations, shown in full.
            "conflict_supersedes": context.get("conflict_supersedes") or [],
            "companion_files": context.get("conflict_companions") or [],
            "conversation": context.get("conversation") or [],
            "held_test_operations": context.get("held_test_operations") or [],
            # non-null while a chat turn's run is still working, so
            # the approval screen can show the wait in place instead of sending the
            # operator out to the generic AI-run dialog to find out what is happening.
            "pending_conversation": _pending_conversation_view(context),
            "resolver_provider": context.get("resolver_provider"),
            "auto_authority": bool(context.get("auto_authority")),
            "reconciliation_kind": context.get("reconciliation_kind"),
            "last_error": context.get("last_error"),
            "approval_attempt_id": context.get("approval_attempt_id"),
            "recovery": recovery.projection(session) if recovery.supported(session) else None,
            "can_approve": pending,
            "can_reject": pending,
            "can_send": pending,
            # who owns this review, and for a branch merge the two branches,
            # the push choice frozen at start and who resolved it (ai | human | mixed).
            "owner_type": _session_owner_type(session),
            **_branch_merge_review_fields(session, context),
        },
    }


def _conversation_run_detail(run_id: str) -> tuple[Optional[dict], bool]:
    """Read a review-conversation run's detail. Returns ``(detail, lost)``.

    ``lost`` is True ONLY when the run id itself is gone (``get_run_detail``
    answers 404 ``run_not_found``): the process that owned it restarted before
    finalize wrote a row, so no later poll can ever observe it finishing. Any
    other failure (a transient DB error, an import problem) returns
    ``(None, False)`` — "ask again next poll" — because treating a hiccup as a
    lost run would throw away an answer that is still coming.
    """
    try:
        from flowgate.ai.invoke.engine import diagnostics as ai_diagnostics

        return ai_diagnostics.get_run_detail(run_id), False
    except Exception as exc:  # HTTPException(404) is the only *decidable* failure
        return None, getattr(exc, "status_code", None) == 404


def _pending_conversation_view(context: dict) -> Optional[dict]:
    """the in-flight chat turn, as the approval screen sees it.

    The review screen's chat used to be fire-and-forget: ``send_review_message``
    starts a run and nothing in the payload said one was in flight, so the only
    surface that could tell the operator whether the AI was working at all was
    the generic AI-run dialog — "it leaves the dialog entirely and shows the default
    AI-run dialog" (2026-09-08 rejection). This block is what lets the operator stay
    in the dialog and wait: it names the run, its live status, its provider and
    how long it has been going, so the screen can show the wait in place and keep
    polling until the answer lands. ``None`` means "no turn is in flight", which
    is also the signal the client stops waiting on.
    """
    run_id = context.get("pending_conversation_run_id")
    if not run_id:
        return None
    detail, lost = _conversation_run_detail(run_id)
    detail = detail or {}
    provider = detail.get("provider")
    if isinstance(provider, dict):
        provider_name = provider.get("name") or provider.get("id")
    else:
        provider_name = detail.get("provider_name") or detail.get("provider_id") or (
            provider if isinstance(provider, str) else None
        )
    return {
        "run_id": run_id,
        "status": "lost" if lost else (str(detail.get("status") or "unknown").lower() or "unknown"),
        "provider": provider_name,
        "started_at": detail.get("started_at"),
        "elapsed_ms": detail.get("elapsed_ms"),
        "write_requested": bool(context.get("pending_conversation_write_requested")),
        "allow_test_edits": bool(context.get("pending_conversation_allow_test_edits")),
    }


def _materialize_pending_conversation_run(
    group_id: str, merge_id: int, project_id: str, base_root: Optional[Path], base_branch: Optional[str], *, stale_only: bool = False,
) -> None:
    """Lazily folds a finished conversation run's answer into ``conversation`` the
    next time the review screen is read (the earlier implementation — this process starts runs
    asynchronously; nothing else calls back into this module when one finishes).

    A propose-only run (or a write turn whose run finished without ever
    submitting a plan) just appends its ``last_message`` — the earlier implementation's "on run
    success without plan" branch. A write turn whose run DID submit a plan
    (``get_run_detail(run_id).write_plan`` — the bound contract from the Q&A on
    ) is applied here via ``_apply_write_plan_locked``, and its outcome
    (new fingerprint / held_only / apply_failed / rollback_verification_failed)
    becomes the AI turn instead of the run's raw last_message. Whenever the
    plan is actually recorded against the session (``re_review`` or
    ``held_only`` — i.e. the plan passed the fingerprint/identity checks), any
    ``held_test_operations`` it carried are persisted onto the
    session (``get_merge_review``'s ``held_test_operations``) so they stay
    visible for the human's second explicit [Reissue instructions including test edits] action;
    a rejected plan (``apply_failed``/``rollback_verification_failed``)
    changes nothing about the session's prior held-operations display.

    Before any of the above: if the review this run was bound to at launch
    (``pending_conversation_start_fingerprint``/``_start_generation``, and
    implicitly its pending ``review_state``) is no longer the one on screen —
    approved, rejected, or superseded by an earlier write turn's new candidate
    while this run was in flight — the result is discarded as ``stale_run``
    instead, regardless of whether it carried a write plan.

    (AI review finding): that decision and everything it authorizes
    happen inside ONE hold of the project git lock — the same lock every review
    state transition (``approve_merge_review``, ``reject_merge_review``,
    ``_apply_write_plan_locked``) takes before it moves the session — so nothing
    can approve, reject or refreeze between "this run is not stale" and the
    result being applied or appended. Clearing the pending bookkeeping under
    that hold is also the CLAIM on the run: two review screens polling at the
    same instant materialize it exactly once. The lock is taken non-blocking
    (``wait_sec=0``) because this is the read path — when another git operation
    owns the project, the honest thing is to leave the run pending and fold it
    in on the next poll against whatever state that operation leaves behind,
    never against a state nobody re-checked."""
    session = db_git.get_session(merge_id)
    context = db_git.session_context(session) if session else {}
    run_id = context.get("pending_conversation_run_id")
    if not run_id:
        return
    detail, lost = _conversation_run_detail(run_id)
    if detail is None and not lost:
        return
    if detail is not None and (detail.get("status") or "").lower() not in ("finished", "done", "completed", "failed", "error"):
        return  # still running

    # unit 8b: the session target's G/W/B, one attempt and no wait (see above),
    # instead of the project mutex.
    from flowgate.delivery.gate.publish import branch_merge as _bmp
    try:
        lock_ctx, lock_held = _bmp.session_lock(session, project_id, holder_kind="review_action",
                                           mode=_bmp.locks.NO_WAIT)
    except GitServiceError:
        return
    try:
        context = db_git.session_context(db_git.get_session(merge_id))
        if context.get("pending_conversation_run_id") != run_id:
            return  # a concurrent poll already claimed and materialized this run

        # the RUN row is re-read inside the hold too, not just the
        # session. `detail` above was fetched BEFORE the lock, and
        # `submit_review_write_plan` (the worker-token window, which takes no git
        # lock) can still attach a newer plan to this run right up until the claim
        # below — the run's LAST submission is the one that counts
        # (`test_review_gate_write_plan_submission_overwrites_the_runs_own_prior_plan`),
        # so applying the pre-lock copy would silently drop a submission the worker
        # was told was `accepted`. EVERY input to the decision below has to come
        # from inside this hold, not just the session state.
        detail, lost = _conversation_run_detail(run_id)
        if detail is None and not lost:
            return
        if detail is not None and (detail.get("status") or "").lower() not in ("finished", "done", "completed", "failed", "error"):
            return  # went back to running under the lock: leave it pending
        detail = detail or {}

        # Only fold this run's result in if the review it started against is
        # STILL the one on screen — same pending review_state, same
        # review_fingerprint, same instruction_generation as when
        # `send_review_message` launched it (start values persisted there). A
        # human can approve, reject, or (via an EARLIER write turn) already
        # refreeze a new candidate while this run was in flight; in every one of
        # those cases the run's answer/plan describes a target that no longer
        # exists and must be discarded as `stale_run` — never
        # applied, never appended as if it still answered the current candidate.
        # Checking `review_state` in addition to fingerprint/generation matters
        # because approval does NOT change either of those.
        start_fingerprint = context.get("pending_conversation_start_fingerprint")
        start_generation = int(context.get("pending_conversation_start_generation") or 0)
        stale_run = (
            context.get("review_state") not in REVIEW_PENDING_STATES
            or context.get("review_fingerprint") != start_fingerprint
            or int(context.get("instruction_generation") or 0) != start_generation
        )

        if stale_only and not stale_run:
            return  # a concurrent state change must not turn this read into an apply

        write_requested = bool(context.get("pending_conversation_write_requested"))
        succeeded = bool(detail.get("succeeded"))
        plan = detail.get("write_plan") if (write_requested and succeeded and not stale_run) else None

        # The claim is persisted BEFORE the plan is applied: should this process
        # die mid-apply, the next poll must not apply the same plan a second
        # time on top of the candidate this one already changed.
        # work item 3-6: capture the start locale BEFORE the pop below, and
        # before `_apply_write_plan_locked` makes this function re-read `context` from the
        # session -- after either of those it is unreachable, and the turn appended at the
        # bottom would have no `source_locale` to record.
        pending_locale = template_provision.normalize_locale(
            context.get("pending_conversation_locale")
        )
        for key in (
            "pending_conversation_run_id", "pending_conversation_write_requested",
            "pending_conversation_allow_test_edits",
            "pending_conversation_start_fingerprint", "pending_conversation_start_generation",
            "pending_conversation_locale",
        ):
            context.pop(key, None)
        db_git.set_session_context(merge_id, context)

        apply_result: Optional[dict] = None
        if plan:
            try:
                apply_result = _apply_write_plan_locked(
                    group_id, merge_id, plan, base_root, base_branch,
                )
            except GitServiceError as exc:
                # code and diagnostic sentence stay separate fields so the
                # screen's diagnostic area can show the cause without the body quoting it.
                apply_result = {
                    "status": "apply_failed",
                    "errors": [{"code": exc.code, "message": exc.message}],
                }
            # _apply_write_plan_locked persisted its own context changes (under
            # this same hold) — re-read so the turn appended below lands on top
            # of them instead of a stale copy that would silently undo them.
            context = db_git.session_context(db_git.get_session(merge_id))

        conversation = context.get("conversation") or []
        if stale_run:
            # (rejection 3): the answer is KEPT. Until this branch
            # replaced whatever the run had said with one sentence -- "the approval target
            # changed, so the result was discarded (stale_run). Instruct again." -- and the
            # operator, who had asked "what was the problem this time?", got that instead of
            # the answer, twice, with no way to tell WHICH of the three identity checks
            # fired. The plan-discard rule is unchanged and `plan` above still
            # enforces it: nothing a stale run submitted is ever applied. But an ANSWER is
            # text about a candidate one revision behind, not a danger, so it is appended
            # under a line that says exactly what moved underneath it.
            #
            # the three checks and the plan-discard rule are UNCHANGED --
            # only their outcome is stored differently. The sentence used to be assembled
            # here, in Korean, and frozen into `message` forever; now the
            # WHICH-check-fired verdict travels as reason codes and the surface picks the
            # words. `message` carries the AI's own answer and nothing else.
            changed = []
            stale_params: dict = {}
            if context.get("review_state") not in REVIEW_PENDING_STATES:
                changed.append(review_messages.STALE_APPROVAL_SETTLED)
                settled_state = context.get("review_state")
                if isinstance(settled_state, str) and settled_state:
                    stale_params["review_state"] = settled_state
            if context.get("review_fingerprint") != start_fingerprint:
                changed.append(review_messages.STALE_CANDIDATE_REFROZEN)
            if int(context.get("instruction_generation") or 0) != start_generation:
                changed.append(review_messages.STALE_INSTRUCTION_GENERATION_BUMPED)
            stale_params["changed"] = changed
            stale_params["plan_discarded"] = bool(write_requested and detail.get("write_plan"))
            answer = (detail.get("last_message") or "").strip()
            conversation.append({
                "turn_id": str(uuid.uuid4()), "role": "ai",
                "message": answer,
                "message_code": review_messages.CODE_STALE_RUN,
                "message_params": stale_params,
                "source_locale": pending_locale,
                "provider_id": detail.get("provider_id"), "status": "stale_run",
                "created_at": now_iso(),
            })
        elif lost:
            # the run id is gone for good, so no later poll can ever
            # fold an answer in. Before this branch the pending bookkeeping stayed set
            # forever and every further message was refused with `re_instruction_busy`
            # — the operator waited in the approval screen for a reply that could not
            # arrive, and had nowhere to go but the generic AI-run dialog to find out.
            # Say so in the conversation and free the chat for another turn.
            conversation.append({
                "turn_id": str(uuid.uuid4()), "role": "ai",
                "message": "",
                "message_code": review_messages.CODE_RUN_LOST,
                "message_params": {},
                "source_locale": pending_locale,
                "provider_id": None, "status": "run_lost",
                "created_at": now_iso(),
            })
        elif apply_result is not None:
            status = apply_result.get("status")
            # (AI review finding 2): held test operations must be
            # OBSERVABLE, not just structurally accepted — surface them in the same
            # AI turn that reports the apply outcome, in addition to the structured
            # `held_test_operations` context field `get_merge_review` now exposes.
            held = apply_result.get("held_test_operations") or []
            errors = apply_result.get("errors") or []
            # held operations stay OBSERVABLE (TR 's point) but as
            # a COUNT, not a sentence -- the paths and purposes are already on the session's
            # own `held_test_operations`, which the screen lists in full. §2.3: the causes of
            # a failed apply go to `apply_errors` verbatim; `json.dumps(errors)` is never
            # spliced into the body again.
            apply_params: dict = {"held_count": len(held)}
            if status == "re_review":
                code = review_messages.CODE_APPLY_RE_REVIEW
                paths = list(apply_result.get("changed_paths") or [])
                apply_params["paths"] = paths
                apply_params["path_count"] = len(paths)
            elif status == "held_only":
                code = review_messages.CODE_APPLY_HELD_ONLY
                apply_params = {"held_count": len(held)}
            elif status == "rollback_verification_failed":
                code = review_messages.CODE_APPLY_ROLLBACK_VERIFICATION_FAILED
                apply_params = {}
            else:
                code = review_messages.CODE_APPLY_FAILED
                apply_params["error_count"] = len(errors)
            turn = {
                "turn_id": str(uuid.uuid4()), "role": "ai", "message": "",
                "message_code": code, "message_params": apply_params,
                "source_locale": pending_locale,
                "provider_id": detail.get("provider_id"),
                "status": "accepted" if status in ("re_review", "held_only") else "failed",
                "created_at": now_iso(),
            }
            if errors and status not in ("re_review", "held_only"):
                turn["apply_errors"] = errors
            conversation.append(turn)
        elif detail.get("end_reason") == "cancelled":
            # a run the human stopped with the
            # STOP button must not fold into the conversation looking like an
            # ordinary run failure -- name it as a cancellation instead.
            conversation.append({
                "turn_id": str(uuid.uuid4()), "role": "ai",
                "message": "",
                "message_code": review_messages.CODE_CANCELLED,
                "message_params": {},
                "source_locale": pending_locale,
                "provider_id": detail.get("provider_id"), "status": "cancelled",
                "created_at": now_iso(),
            })
        else:
            # a real answer is content and stays verbatim in `message`.
            # "no answer"/"run failed" were never the model's words -- they were this
            # function's, in English, for a ko screen -- so they become codes instead.
            answer = detail.get("last_message") or ""
            turn = {
                "turn_id": str(uuid.uuid4()), "role": "ai", "message": answer,
                "source_locale": pending_locale,
                "provider_id": detail.get("provider_id"), "status": "accepted" if succeeded else "failed",
                "created_at": now_iso(),
            }
            if not answer:
                turn["message_code"] = (
                    review_messages.CODE_NO_ANSWER if succeeded else review_messages.CODE_RUN_FAILED
                )
                turn["message_params"] = {}
            conversation.append(turn)
        context["conversation"] = conversation[-MAX_CHAT_TURNS:]
        db_git.set_session_context(merge_id, context)
    finally:
        _bmp.session_unlock(lock_ctx, lock_held)


def send_review_message(
    group_id: Optional[str], merge_id: int, *, message: str, provider_id: Optional[str],
    provider_pinned: bool, apply_requested: bool,
    start_run: "Callable[[], Optional[str]]",
    allow_test_edits: bool = False,
    locale: Optional[str] = None,
    project_id: Optional[str] = None,
) -> dict:
    """``send_review_message``. A propose-only turn
    (``apply_requested=False``) asks a question against the frozen candidate and
    never touches the source tree. An explicit-write turn (``apply_requested=True``,
    ) starts the SAME kind of run but marks the
    session as waiting for an anchored write plan (Q&A on the earlier implementation's bound
    contract); the run's AI has no write tool at all and can only submit that plan
    to ``POST .../write-plan-token`` (``submit_review_write_plan``). Nothing is
    applied synchronously here — ``_materialize_pending_conversation_run`` calls
    ``_apply_write_plan_locked`` once the run is later observed finished, exactly like the
    propose-only turn's answer is folded in lazily today. This launch also
    freezes ``pending_conversation_start_fingerprint``/``_start_generation`` from
    the CURRENT (already-validated-pending) ``review_fingerprint``/
    ``instruction_generation``, so materialization can later tell a `stale_run`
    apart from one still answering the review on screen. Both that
    freeze and the human turn are written from a session re-read INSIDE the
    project git lock (TR), so this turn can never write back over an
    approval/rejection that landed while the run was starting."""
    session, context, project_id, _base_root, _base_branch = _merge_review_session(
        group_id, merge_id, **_owner_kw(project_id),
    )
    if context.get("review_state") not in REVIEW_PENDING_STATES:
        raise GitServiceError(409, "review_not_ready", f"session is in state {context.get('review_state')!r}")
    if context.get("pending_conversation_run_id"):
        raise GitServiceError(409, "re_instruction_busy", "a review conversation run is already active")
    if not (message or "").strip():
        raise GitServiceError(400, "invalid_message", "message must not be blank")
    if len(message) > MAX_CHAT_MESSAGE_CHARS:
        raise GitServiceError(400, "invalid_message", f"message exceeds {MAX_CHAT_MESSAGE_CHARS} characters")
    if not provider_pinned:
        raise GitServiceError(422, "provider_not_pinned", "provider_pinned must be true")

    # Starting the run stays OUTSIDE the project git lock (the same shape
    # `reject_merge_review` uses): `start_run` reaches into the AI-invoke stack,
    # which is not this module's critical section and must never run while the
    # non-reentrant git lock is held. That makes the checks above advisory — a
    # human can approve or reject while the run is starting — so NOTHING is
    # written from the context read above. Everything below re-reads the session
    # inside the lock and re-checks the same conditions, so this turn can never
    # overwrite (or resurrect) a state transition that won the race; the run it
    # started is simply left unrecorded, and that run's own write-plan
    # submission is refused by `submit_review_write_plan`'s pending-run check.
    run_id = start_run()
    # unit 8b: the session target's G/W/B instead of the project mutex.
    from flowgate.delivery.gate.publish import branch_merge as _bmp
    lock_ctx, lock_held = _bmp.session_lock(session, project_id, holder_kind="review_action")
    try:
        context = db_git.session_context(db_git.get_session(merge_id))
        if context.get("abort_progress"):
            raise GitServiceError(409, "recovery_aborting", "the preservation abort is incomplete")
        if context.get("review_state") not in REVIEW_PENDING_STATES:
            raise GitServiceError(409, "review_not_ready", f"session is in state {context.get('review_state')!r}")
        if context.get("pending_conversation_run_id"):
            raise GitServiceError(409, "re_instruction_busy", "a review conversation run is already active")
        conversation = context.get("conversation") or []
        conversation.append({
            "turn_id": str(uuid.uuid4()), "role": "human", "message": message,
            "provider_id": provider_id, "status": "accepted", "created_at": now_iso(),
        })
        context["conversation"] = conversation[-MAX_CHAT_TURNS:]
        if apply_requested:
            context["pending_conversation_write_requested"] = True
            context["pending_conversation_allow_test_edits"] = bool(allow_test_edits)
        # stale_run guard: freeze the review identity THIS run is bound to
        # at launch, so `_materialize_pending_conversation_run` can tell — once the
        # run finishes, possibly much later — whether the review it answered is
        # still the one on screen.
        context["pending_conversation_start_fingerprint"] = context.get("review_fingerprint")
        context["pending_conversation_start_generation"] = int(context.get("instruction_generation") or 0)
        # work item 3-5 / the design: the locale this turn STARTED in, pinned
        # beside the other pending bookkeeping and written under the same hold. A status
        # poll, a cancel, or the screen switching language later must not move it.
        context["pending_conversation_locale"] = template_provision.normalize_locale(locale)
        context["pending_conversation_run_id"] = run_id
        db_git.set_session_context(merge_id, context)
        # task 4(c): a conversation turn is a real
        # operation on the review, so it — not opening the screen — is activity.
        _touch_review_activity(merge_id)
    finally:
        _bmp.session_unlock(lock_ctx, lock_held)
    return {"ok": True, "result": {
        "status": "accepted", "review_state": context.get("review_state"),
        "run_id": run_id, "review_fingerprint": context.get("review_fingerprint"),
        "instruction_generation": int(context.get("instruction_generation") or 0),
    }}
