"""Hop launch and settlement for the review gate: the review and rework hops, the
gate-pass settlement, the work-plan instruction check and `run_review_gate`.
"""

from __future__ import annotations

from typing import Optional

from flowgate.workspace.document.repository import document_reviews as db_reviews
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.shared import locale as request_locale

from flowgate.ai.invoke.engine.runtime import (
    HOP_HANDOFF_FAILED_STOP_CODE,
    REVIEW_HOP_KIND,
    REWORK_HOP_KIND,
    REWORKER_UNAVAILABLE_STOP_CODE,
    WORK_HOP_KIND,
    _http_error,
    _svc,
    logger,
)
from flowgate.ai.invoke.engine.review_answers import (
    REVIEW_HISTORY_UNREADABLE_STOP_CODE,
    AnswerRecordsUnreadable,
    _append_answered_questions,
)
from flowgate.ai.invoke.engine.review_gate import (
    resolve_review_gate,
)
from flowgate.ai.invoke.engine.review_providers import (
    db_wfseq,
    _provider_enabled,
    normalize_review_count,
    resolve_reviewer,
    resolve_step_executor,
)


def _latest_review_of(slot: dict) -> Optional[dict]:
    try:
        return db_reviews.get_latest_by_doc(slot["doc_id"])
    except Exception:  # noqa: BLE001
        logger.warning("review gate latest-review lookup failed for %s", slot["doc_id"],
                       exc_info=True)
        return None


def _user_pause_row_pending(group_id: Optional[str]) -> bool:
    """A user pause the engine must honour before it starts another hop.

    mark_user_paused cannot answer here: it needs a LIVE run tagged pause_requested, and by
    the time the gate runs the hop that carried that tag has already finished. The durable
    row is what survives, and it is the same row resume_chain consumes.
    """
    if not group_id:
        return False
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        row = db_paused.get_by_group(group_id)
    except Exception:  # noqa: BLE001 — fail open: a probe must not stall a healthy chain
        logger.warning("review gate user-pause probe failed for %s", group_id, exc_info=True)
        return False
    return row is not None and (row.get("stop_kind") or "user") == "user"


def _settle_gate_pass(group_id: str, slot: dict, bundle: dict, run: dict) -> str:
    """Everything that follows a step FINISHING — the SAME helper the inbox uses.

    A second implementation of "approve → target reached? → user pause? → continue" would
    drift from the first, so the reviewed path and the unreviewed path share one.

    Two things bring a gated step here: a `pass` verdict, and a finite budget
    whose last review+rework pair has closed. Both mean "this step is done", so both settle
    identically — the document the second one approves is the reworked revision.
    """
    from flowgate.workspace.document.inbox import routes as _inbox

    result = _inbox.settle_completed_step(
        project=str(group_id).split(".", 1)[0],
        group_id=group_id,
        doc_id=slot["doc_id"],
        doc_type=slot.get("doc_type") or "",
        actor_user_id=bundle.get("issued_to"),
        completed_seq=slot.get("item_seq"),
        target_seq=bundle.get("target_seq"),
        # a review round can span multiple hops, so the target this gated
        # step settles against is re-checked against the current sequence right here too
        # — the same lazy re-check settle_completed_step's inbox caller does, not a second
        # implementation of it.
        to_end=bool(bundle.get("to_end")),
        user_paused_probe=lambda: _user_pause_row_pending(group_id),
    )
    outcome = result.get("outcome")
    if outcome == "continue":
        return "continue"
    stop_code = result.get("stop_code") or "approve_failed"
    if outcome == "completed":
        # The chain reached its target with the last step reviewed AND approved. No card:
        # settle_completed_step already removed the paused row, so only the lease is left.
        _svc()._clear_handoff_row(group_id, run.get("run_id"))
        try:
            db_group_ai_leases.release(group_id, run["run_id"], reason="chain_completed")
        except Exception:  # noqa: BLE001
            logger.warning("review gate lease release failed for %s", group_id, exc_info=True)
        # nothing is left to hand off or park. Without this mark the worker's
        # terminal abandon_handoff re-parked the run as hop_handoff_failed (a system row on a
        # finished chain, and a failure on its record); chain._maybe_auto_resume_hop records
        # it as chain_completed instead.
        run["_chain_completed"] = True
        return outcome
    # user_paused keeps the human's own row (_write_handoff_row refuses to overwrite it);
    # approve_denied / approve_failed get a system row so the chain is pickable again.
    #
    # ONE storage contract for every stopped outcome this gate can
    # reach — the exception string when settle_completed_step names one (`detail`), and
    # otherwise the sentence it does carry (`reason`), so a stop is never parked with the
    # reason it knows thrown away. `_stop_reason_text` reads this key back for
    # approve_failed and advance_blocked alike; settle_completed_step is also the only
    # entry point through which this gate can reach either code, so no advance path is
    # left storing nothing.
    run["review_reject_detail"] = result.get("detail") or result.get("reason")
    _svc()._park_handoff(run, bundle, stop_code)
    return outcome


def _queue_gate_bundle(group_id: str, bundle: dict) -> None:
    """Record the next hop's intent BEFORE launching it.

    _finalize_run reads this queue to decide between begin_handoff and releasing the group
    lease. Launch first and the lease is gone by the time the successor asks for it, so the
    successor dies on 409 run_in_progress.
    """
    _svc().request_auto_resume(group_id, bundle)


def _start_graph_hop(*, graph_exec_id=None, **kwargs):
    """Keep the durable request consistent if the existing admission path refuses it."""
    if graph_exec_id and not kwargs.get("invocation_origin"):
        from flowgate.flow.graph.run.execution import service as execution
        origin = execution.request_origin(graph_exec_id).get("invocation_origin")
        if origin:
            origin = dict(origin)
            if origin.get("origin_kind") == "card_legacy_attempt":
                origin["requested_ai_id"] = kwargs.get("provider_id")
            kwargs["invocation_origin"] = origin
    try:
        return _svc().start_run(graph_exec_id=graph_exec_id, **kwargs)
    except Exception as exc:
        from flowgate.flow.graph.ports import graph_execution_hooks
        graph_execution_hooks.call("start_failed", graph_exec_id, exc)
        raise


def _spawn_review_hop(group_id: str, bundle: dict, gate: dict) -> dict:
    """Launch the review hop.

    mode="single" + action_scope="review" is not cosmetic: it is the combination that gives
    the run _probe_doc_reviews as its judge ("did a review row appear?"). Anything else falls
    back to the document oracle, which a review can never satisfy.

    The token carries NO continuation_target_seq, so _continuation_self_chain does not run
    for the verdict submission at all — a review structurally cannot approve its own target
    or advance the chain.
    """
    from flowgate.flow.workflow.decision import service as workflow_decision_service

    slot = gate["slot"]
    parts = group_id.split(".")
    project_id = parts[0]
    module = parts[1] if len(parts) > 2 and parts[1] != "none" else None
    locale = request_locale.normalize(bundle.get("locale"))
    api_base_url = bundle.get("api_base_url")
    issued_to = bundle.get("issued_to")
    reviewer_id = resolve_reviewer(
        bundle.get("reviewer_overrides"), slot["item_seq"], project_id,
        bundle.get("doc_ref"),
    )
    executor_id = resolve_step_executor(bundle, slot["item_seq"], project_id, bundle.get("doc_ref"))
    if reviewer_id and reviewer_id == executor_id:
        # Allowed — a person may deliberately pick it — but never silent.
        logger.warning(
            "review gate: item_seq %s is being self-reviewed (reviewer and executor are both %s)",
            slot["item_seq"], reviewer_id,
        )

    def _issue_review(ai_run_id: Optional[str] = None) -> dict:
        issued = workflow_decision_service.request_review(
            doc_id=slot["doc_id"],
            issued_to=issued_to,
            api_base_url=api_base_url,
            locale=locale,
            ai_run_id=ai_run_id,
        )
        from flowgate.flow.graph.ports import graph_execution_hooks
        graph_execution_hooks.call("map_token", graph_exec_id, issued["token_id"])
        mention = issued.get("mention") or ""
        return {
            "raw_token": issued["token"],
            "token_id": issued["token_id"],
            "scratch_dir": issued["scratch_dir"],
            # the answers this round must check the document against, recorded
            # under this run before it is launched (a failure raises: no hop).
            "mention": _append_answered_questions(
                _append_engine_review_clause(mention, gate), bundle, slot, REVIEW_HOP_KIND,
                group_id=group_id, run_id=ai_run_id),
        }

    # resume_chain's cold manual-resume path spawns this
    # same hop directly (not through run_review_gate), and its caller relays start_run's
    # own result dict back to the route the way every other start_run entry point does.
    # run_review_gate itself never reads the return value, so this is a pure addition.
    from flowgate.flow.graph.ports import graph_execution_hooks
    graph_exec_id = graph_execution_hooks.call("request_hop", group_id, bundle, gate, "review")
    return _start_graph_hop(
        graph_exec_id=graph_exec_id,
        project_id=project_id,
        module=module,
        group_id=group_id,
        doc_ref=slot["doc_id"],
        action_scope="review",
        mode="single",
        continuation_target_seq=None,
        continuation_review_mode=False,
        continuation_instruction_mode=bundle.get("instruction_mode"),
        continuation_locale=locale,
        issued_to=issued_to,
        api_base_url=api_base_url,
        mention_builder=lambda _raw, _scratch: None,
        issue_builder=_issue_review,
        provider_id=reviewer_id,
        requested_ai_group_id=bundle.get("requested_ai_group_id"),
        continuation_reworker_provider_id=bundle.get("reworker_provider_id"),
        chain_id=bundle.get("chain_id"),
        chain_docs_target=bundle.get("chain_docs_target"),
        chain_docs_reached=bundle.get("chain_docs_reached"),
        continuation_step_timeout_sec=bundle.get("step_timeout_sec"),
        continuation_restart_max_attempts=bundle.get("restart_max_attempts"),
        continuation_review_count_overrides=bundle.get("review_count_overrides"),
        continuation_reviewer_overrides=bundle.get("reviewer_overrides"),
        hop_kind=REVIEW_HOP_KIND,
    )


def _append_engine_review_clause(mention: str, gate: dict) -> str:
    """The one clause an ENGINE-driven review hop adds to build_review_mention.

    build_review_mention itself is never touched — the human copy-mention path shares it, and
    its body correctly tells that reader "a human decides afterward". On an unmanned chain
    that premise is false, so the reviewer has to be told the verdict wires straight into an
    automatic rejection and how many rounds are left. English, like the review instructions
    it extends (task 4: no new Korean literals in server modules).
    """
    if not mention:
        return mention
    count = gate.get("count")
    round_no = gate.get("round_no")
    limit = gate.get("limit")
    # the answer-check round past a finite budget (_answer_check_gate).
    extra_round = (
        count != -1 and isinstance(round_no, int) and isinstance(limit, int) and round_no > limit
    )
    budget = (
        "until the document passes"
        if count == -1
        else f"an extra answer-check round after the step's {limit} review round(s)"
        if extra_round
        else f"round {round_no} of {limit}"
    )
    # every round's findings are reworked, the last round's included, so the
    # clause no longer says "when a round remains". What the LAST reviewer of a finite budget
    # does need to know is that nobody reviews the fix its findings produce — the chain moves
    # on with it — so that round is told to name everything that still has to change.
    last_round = count != -1 and (round_no == limit or extra_round)
    return mention + (
        "\n\n## Automated follow-up\n---\n"
        "This review runs inside an unmanned continuous chain, so no human reads your verdict "
        "before it takes effect. 'issues' rejects the document automatically with your comment "
        "and findings as the rejection reason, and hands it back to the step's own worker to "
        f"fix — every round's findings get their fix, this round's included. This is {budget}"
        + (" — there is no round ceiling: review and fix repeat until you return "
           "'pass', so keep reviewing until the document is right."
           if count == -1 else ".")
        + (
            " This is the LAST round: after the fix your findings produce, the chain moves on "
            "to the next step without another review, so name everything that still has to "
            "change." if last_round else ""
        )
        + " 'pass' approves the document and lets the chain move on; 'hold' stops the chain "
        "for a human. Judge accordingly."
    )


def _reworker_unavailable_reason(project_id: Optional[str], provider_id: str) -> str:
    """Why the Start-time reworker cannot run now: deleted, disabled, or merely not effective."""
    try:
        from flowgate.ai.providers.repository import ai_providers
        stored = ai_providers.get_row(project_id, provider_id) or ai_providers.get_row(None, provider_id)
    except Exception:  # noqa: BLE001 - diagnostics must not mask the fail-closed stop
        return "provider_not_effective"
    if stored is None:
        return "provider_not_found"
    if not stored.get("enabled"):
        return "provider_disabled"
    return "provider_not_effective"


def _spawn_rework_hop(group_id: str, bundle: dict, gate: dict) -> dict:
    """Launch the rework hop.

    A concrete reworker selection captured at Start takes this hop, and only it: if that
    Provider was deleted, disabled or is no longer effective the hop is refused with
    reworker_unavailable (409) rather than handed to another Provider - the user chose that
    Provider on purpose. Only an unspecified reworker (null/empty) falls back to the step's
    executor. The issuer is
    invoke_mention_service.issue_rework_request, also used by the human AI-rework button.
    """
    from flowgate.ai.prompt import invoke_mention as invoke_mention_service

    slot = gate["slot"]
    parts = group_id.split(".")
    project_id = parts[0]
    module = parts[1] if len(parts) > 2 and parts[1] != "none" else None
    locale = request_locale.normalize(bundle.get("locale"))
    api_base_url = bundle.get("api_base_url")
    issued_to = bundle.get("issued_to")
    executor_id = bundle.get("reworker_provider_id")
    if not executor_id:
        executor_id = resolve_step_executor(bundle, slot["item_seq"], project_id, bundle.get("doc_ref"))
    elif not _provider_enabled(project_id, executor_id):
        reason = _reworker_unavailable_reason(project_id, executor_id)
        logger.warning("ai-invoke reworker %s unavailable for %s (%s); refusing to substitute",
                       executor_id, group_id, reason)
        raise _http_error(
            409, REWORKER_UNAVAILABLE_STOP_CODE,
            "The reworker Provider chosen at Start is no longer available; no other Provider was substituted.",
            reworker_provider_id=executor_id, reason=reason)

    def _issue_rework(ai_run_id: Optional[str] = None) -> dict:
        issued = invoke_mention_service.issue_rework_request(
            doc_id=slot["doc_id"],
            issued_to=issued_to,
            api_base_url=api_base_url,
            locale=locale,
            ai_run_id=ai_run_id,
        )
        from flowgate.flow.graph.ports import graph_execution_hooks
        graph_execution_hooks.call("map_token", graph_exec_id, issued["token_id"])
        # the answers about this document the fix has to follow, recorded under
        # this run before it is launched (a failure raises: no hop).
        return {**issued, "mention": _append_answered_questions(
            issued.get("mention") or "", bundle, slot, REWORK_HOP_KIND,
            group_id=group_id, run_id=ai_run_id)}

    from flowgate.flow.graph.ports import graph_execution_hooks
    graph_exec_id = graph_execution_hooks.call("request_hop", group_id, bundle, gate, "rework")
    return _start_graph_hop(
        graph_exec_id=graph_exec_id,
        project_id=project_id,
        module=module,
        group_id=group_id,
        doc_ref=slot["doc_id"],
        # The TOKEN scope is what start_run receives (ai_invoke_routes maps rework->edit
        # before calling it), and it is also what picks _probe_doc_revision as the judge:
        # "did the revision number go up?" — the same fact used to detect review_stalled.
        action_scope="edit",
        mode="single",
        continuation_target_seq=None,
        continuation_review_mode=False,
        continuation_instruction_mode=bundle.get("instruction_mode"),
        continuation_locale=locale,
        issued_to=issued_to,
        api_base_url=api_base_url,
        mention_builder=lambda _raw, _scratch: None,
        issue_builder=_issue_rework,
        provider_id=executor_id,
        requested_ai_group_id=bundle.get("requested_ai_group_id"),
        continuation_reworker_provider_id=bundle.get("reworker_provider_id"),
        chain_id=bundle.get("chain_id"),
        chain_docs_target=bundle.get("chain_docs_target"),
        chain_docs_reached=bundle.get("chain_docs_reached"),
        continuation_step_timeout_sec=bundle.get("step_timeout_sec"),
        # defect1 / sibling hops (_spawn_auto_resume,
        # _write_handoff_row) already forward this; without it here every rework hop
        # silently fell back to RESTART_MAX_ATTEMPTS_DEFAULT regardless of the user's pick.
        continuation_restart_max_attempts=bundle.get("restart_max_attempts"),
        continuation_review_count_overrides=bundle.get("review_count_overrides"),
        continuation_reviewer_overrides=bundle.get("reviewer_overrides"),
        hop_kind=REWORK_HOP_KIND,
    )


def _materialize_work_plan_instruction_before_gate(bundle: dict) -> list[int]:
    """Expose a server-materialized N/T to the review gate at this handoff boundary.

    The continuous handoff used to resolve the gate first and call advance_workflow
    afterwards. A WorkPlan-backed instruction with a reviewer was therefore created as
    pending_review only after the gate had concluded that there was nothing to review;
    the subsequent advance then stopped on head_in_progress. Materializing through the
    same production helper before gate resolution makes the pending instruction the current
    slot, while no-review instructions retain their existing auto-approve behaviour.
    """
    from flowgate.flow.workflow.decision import service as workflow_decision_service

    if not bundle.get("materialize_instruction_before_gate"):
        return []
    doc_ref = bundle.get("doc_ref")
    spine_doc = db_docs.get_by_id(doc_ref) if doc_ref else None
    seq = db_wfseq.get_sequence_for_member_doc(doc_ref) if doc_ref else None
    issued_to = bundle.get("issued_to")
    if not spine_doc or not seq or not issued_to:
        return []
    head = db_wfseq.get_effective_head(seq["id"])
    if not head or (head.get("type") or "").upper() not in workflow_decision_service.INSTRUCTION_AUTO_TYPES:
        return []
    if not head.get("source_doc_id") or head.get("source_revision_no") is None:
        return []
    # A WP head whose effective review_count is 0 auto-approves in the SAME breath
    # materialize_work_plan_instruction writes it (documents.py:
    # `_approve_immediately=normalize_review_count(head.get("review_count")) == 0`), so
    # advance_workflow's own internal _auto_complete_instruction_heads loop already carries
    # it straight through to the next real step with no gate decision involved — there is
    # no head_in_progress dead end to pre-empt here, and a WP head that a resumed hop is
    # still actively producing (start_run's very first hop never runs the materializer at
    # all — only advance_workflow does) must reach that worker unmodified. Only a head
    # whose effective review_count != 0 can strand the gate on "work" the way this helper
    # exists to prevent.
    #
    # reviewer_provider_id presence is NOT that signal (human rejection):
    # a WP row can validly carry review_count > 0 with reviewer_provider_id = null — "use
    # the project default reviewer" — which resolve_reviewer() already honours downstream
    # when the review hop is actually spawned. Gating this pre-materialize step on
    # reviewer_provider_id alone skipped instruction review entirely for that
    # configuration.
    if normalize_review_count(head.get("review_count")) == 0:
        return []

    return list(workflow_decision_service._auto_complete_instruction_heads(
        spine_doc=spine_doc,
        seq=seq,
        actor_user_id=issued_to,
        locale=request_locale.normalize(bundle.get("locale")),
        target_seq=bundle.get("target_seq"),
        instruction_mode=bundle.get("instruction_mode"),
        auto_approve_item_seqs=bundle.get("auto_approve_item_seqs"),
    ) or [])


# The hop-scoped progress markers the queue carries for the slot the LAST hop worked on
# (`_check_expected_progress`). They describe that slot only: judging a slot that
# appeared after it with them would read "the previous review left nothing" as this slot's
# own "review_no_verdict".
_SLOT_PROGRESS_KEYS = ("last_stage", "rounds_before", "revision_before", "last_stop_code")


def _gate_after_settled_step(bundle: dict, settled_slot: dict) -> Optional[tuple[dict, dict]]:
    """The gate for the slot the approval of ``settled_slot`` exposes.

    `_materialize_work_plan_instruction_before_gate` runs before the gate, so it only sees an
    N/T head that is ALREADY the head -- a step the inbox auto-approved (review_count 0). A
    step approved INSIDE the gate (`pass`, or a finite budget's last rework) makes the next
    WorkPlan N/T the head only after that settle, and a reviewed one is then created as
    `pending_review` by the plain path's advance_workflow, which stops on its own
    head_in_progress guard: the instruction's review hop was never decided.

    So after a settle that continues, the same materializer runs once more and the gate is
    derived again, cold (`_SLOT_PROGRESS_KEYS` belong to the settled slot). Returns
    ``(bundle, gate)`` when a DIFFERENT slot is now waiting on the gate, else None -- nothing
    new waits, and the caller's plain path is unchanged. Only a chain hand-off sets the
    materialize flag, so a direct gate call keeps its single derivation.
    """
    if not bundle.get("materialize_instruction_before_gate"):
        return None
    fresh = {key: value for key, value in bundle.items() if key not in _SLOT_PROGRESS_KEYS}
    _materialize_work_plan_instruction_before_gate(fresh)
    gate = resolve_review_gate(fresh)
    slot = gate.get("slot")
    if slot is None or slot.get("doc_id") == (settled_slot or {}).get("doc_id"):
        return None
    logger.info(
        "review gate: approving %s exposed %s (item_seq %s) to the gate as %s",
        (settled_slot or {}).get("doc_id"), slot.get("doc_id"), slot.get("item_seq"),
        gate.get("stage"),
    )
    return fresh, gate


def run_review_gate(group_id: str, bundle: dict, run: dict) -> bool:
    """Derive the gate and act on it. True when a next hop actually started.

    False means the chain was parked (a durable row + a released lease), so the caller must
    NOT clear the handoff row it wrote — that row is now the manual-resume card.

    a settle that continues derives the gate once more (`_gate_after_settled_step`),
    so a reviewed WorkPlan N/T the approval made the head gets its own review hop instead of
    stranding the plain path on head_in_progress. At most two passes: the second pass never
    re-derives again.
    """
    _materialize_work_plan_instruction_before_gate(bundle)
    gate = resolve_review_gate(bundle)
    rederived = False
    while True:
        slot = gate.get("slot")

        # 10-1: the rejection happens first and independently of what comes next, so a
        # "rounds exhausted" stop still leaves the reviewer's findings attached to the document.
        if gate.get("reject_first") and slot is not None:
            result = _svc()._auto_reject(slot, _latest_review_of(slot), bundle)
            if not result.get("ok"):
                run["review_reject_detail"] = result.get("detail")
                _svc()._park_handoff(run, bundle, result["stop_code"])
                return False

        stage = gate.get("stage")
        if stage == "stop":
            _svc()._park_handoff(run, bundle, gate.get("stop_code") or HOP_HANDOFF_FAILED_STOP_CODE)
            return False

        if stage == WORK_HOP_KIND and gate.get("approve_first") and slot is not None:
            if _svc()._settle_gate_pass(group_id, slot, bundle, run) != "continue":
                return False
            if not rederived:
                rederived = True
                after = _gate_after_settled_step(bundle, slot)
                if after is not None:
                    bundle, gate = after
                    continue
        break

    if stage == WORK_HOP_KIND:
        # a TSR head waits on its TS's server run -- no hop, no token.
        from flowgate.ai.invoke.engine.chain import park_for_server_test_run
        if park_for_server_test_run(group_id, bundle, run):
            return False
        # Deliberately NOT re-queued, unlike the two branches below: _finalize_run already
        # ran begin_handoff for this boundary, and the work hop's own inbox self-chain is
        # what queues the hop after it. Queueing here instead would leave a live entry
        # behind a hop that produced nothing, and the engine would re-spawn it forever
        # rather than stopping on no_output_exhausted.
        _svc()._spawn_auto_resume(group_id, {**bundle, "last_stage": WORK_HOP_KIND})
        return True


    if stage in (REVIEW_HOP_KIND, REWORK_HOP_KIND):
        # last_stage / rounds_before / revision_before live ONLY in the memory queue, never
        # in the paused row: a cold start after a restart must reach the DB
        # derivation path, where the absence of these is exactly the right answer.
        queued = {**bundle, "last_stage": stage}
        if stage == REVIEW_HOP_KIND:
            queued["rounds_before"] = int(gate.get("rounds_used") or 0)
        else:
            queued["revision_before"] = int((slot or {}).get("revision_no") or 0)
        _queue_gate_bundle(group_id, queued)
        try:
            if stage == REVIEW_HOP_KIND:
                _svc()._spawn_review_hop(group_id, queued, gate)
            else:
                _svc()._spawn_rework_hop(group_id, queued, gate)
        except AnswerRecordsUnreadable as exc:
            # the hop could not be given the answers it exists to check / apply
            # (or the delivery could not be recorded). Launching it anyway would hand the
            # gate a verdict or a fix that proves nothing about them: held, like the gate's
            # own unreadable history, and nothing was launched.
            _svc().clear_auto_resume(group_id)
            logger.warning("review gate held %s: %s", (slot or {}).get("doc_id"), exc)
            if slot is not None:
                _svc()._log_review_annotation_failure("read", slot, bundle, exc)
            run["review_reject_detail"] = str(exc)
            _svc()._park_handoff(run, bundle, REVIEW_HISTORY_UNREADABLE_STOP_CODE)
            return False
        except Exception:
            _svc().clear_auto_resume(group_id)     # take the intent back out; the caller parks it
            raise
        return True

    return False
