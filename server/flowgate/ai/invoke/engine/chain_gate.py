"""Resume gating: stale system-pause detection, the question-park gate and the paused-row resume state.

Moved out of chain.py as is; chain.py re-exports every name defined here.
"""

from __future__ import annotations

from typing import Callable, Optional
from fastapi import HTTPException
from flowgate.account.settings.ai import service as ai_settings_service

from flowgate.ai.invoke.engine import admission
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    HOP_HANDOFF_FAILED_STOP_CODE,
    PROVIDER_UNAVAILABLE_CODE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    REVIEW_HOP_KIND,
    REWORK_HOP_KIND,
    WORK_HOP_KIND,
    _http_error,
    logger,
)
from flowgate.ai.invoke.engine.chain_hop import (
    QUESTION_PENDING_STOP_CODE,
)
from flowgate.ai.invoke.engine.chain_targets import (
    _group_workflow_finished,
    _resolve_continuation_target,
    _sequence_completion_state,
    db_wfseq,
    park_for_server_test_run,
)


def _system_pause_row_is_stale(row: dict, *, _read_context: Optional[dict] = None) -> bool:
    """Whether a system stop still describes work this group actually owes.

    ``_read_context``, when given, is active_all()'s ``doc_ref -> (sequence, items)``
    batch snapshot — step 2 below reuses it instead of re-reading
    the same sequence/items ``get_sequence_snapshots_for_member_docs`` already fetched.

    Judged in this order, most conclusive first:

      1. the group's R/B workflow root is ``wf_done`` — the group is over, so nothing it
         parked can still be waiting on anybody;
      2. a sequence WAS read and it has no incomplete slot left, or its next incomplete
         slot is past the row's own ``continuation_target_seq`` — the stored scope is
         finished, the same reading ``resume_chain`` calls ``nothing_to_resume``;
      3. only if neither piece of completion evidence exists, the original head test:
         the stop's ``hop_item_seq`` against the current next-incomplete slot.

    Step 3 is why steps 1 and 2 had to come first. Review and rework hops run
    ``mode="single"``, and only continuous runs record a ``hop_item_seq`` — so every card
    a review hop parked reached ``stopped_seq is None`` and returned "not stale" forever,
    which is the review's first defect (the 0457 ``approve_failed`` card).

    Scoped and conservative throughout: only ``stop_kind='system'`` rows carrying a
    ``stop_run_id`` are judged at all, a user pause is never touched, and an absent or
    unreadable sequence is NOT "everything finished" — it is no evidence, so the row is
    kept and a warning is logged. Never raises.
    """
    if (row.get("stop_kind") or "user") != "system" or not row.get("stop_run_id"):
        return False
    group_id = row.get("group_id") or ""

    # 1 — the whole group is finished.
    if _group_workflow_finished(group_id):
        return True

    # 2 — the stored scope is finished.
    doc_ref = row.get("doc_ref")
    try:
        if _read_context is not None and doc_ref in _read_context:
            sequence_read, next_seq = _sequence_completion_state(
                doc_ref, _snapshot=_read_context[doc_ref],
            )
        else:
            sequence_read, next_seq = _sequence_completion_state(doc_ref)
    except Exception:  # noqa: BLE001
        logger.warning(
            "system paused-row sequence lookup failed for %s",
            group_id, exc_info=True,
        )
        sequence_read, next_seq = False, None
    if sequence_read:
        if next_seq is None:
            return True
        target_seq = row.get("continuation_target_seq")
        if target_seq is not None:
            try:
                if int(next_seq) > int(target_seq):
                    return True
            except (TypeError, ValueError):
                pass
    else:
        # Neither wf_done nor a readable sequence: keep the card. A chain whose sequence
        # cannot be read is exactly the one a person still has to look at.
        logger.warning(
            "system paused-row kept for %s: no wf_done and no readable workflow sequence "
            "for %s", group_id, row.get("doc_ref"),
        )
        return False

    # 3 — the original head test, on the evidence it was written for.
    try:
        from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

        stopped = db_runs.get(row["stop_run_id"])
        stopped_seq = (stopped or {}).get("hop_item_seq")
    except Exception:  # noqa: BLE001
        logger.warning(
            "system paused-row staleness lookup failed for %s",
            group_id, exc_info=True,
        )
        return False
    if stopped_seq is None:
        # A single-hop stop with no completion evidence above: real outstanding work,
        # and nothing here can tell which slot it was. Missing evidence is not stale.
        return False
    if row.get("stop_code") == QUESTION_PENDING_STOP_CODE and (stopped or {}).get("outcome") == "complete":
        # parked at its hand-off (_park_on_own_open_question). That hop FILLED its
        # slot, so the head standing past it is the park's own shape, not someone else
        # having moved the chain on -- deleting the row here would strand the answer's resume.
        return False
    try:
        return int(next_seq) != int(stopped_seq)
    except (TypeError, ValueError):
        return False


def _resumable_base_provider(project_id: str, provider_id: Optional[str]) -> Optional[str]:
    """The stored header pin, but only while it is still usable (0365 DB0004 §5-2).

    Called ONLY for an UNPINNED resume (resume_chain passes the pinned id straight
    through to start_run instead, so start_run's 422 provider_unavailable stays the
    sole authority over a pin — the earlier implementation). start_run rejects an explicit pin
    that is not in the project's enabled chain with a 422; for an unpinned resume there
    is no such guard, so a stored provider that was deleted or switched off degrades to
    "no pin" here — the resume then follows the normal doc-type assignment →
    default-chain order instead of the paused card becoming un-resumable.
    """
    if not provider_id:
        return None
    try:
        # a user's own AI stays pinned; start_run checks its owner.
        usable = ai_settings_service.provider_selectable_any_owner(project_id, provider_id)
    except Exception:  # noqa: BLE001 — start_run re-resolves and reports the real failure
        logger.warning("resume provider re-check failed for %s", project_id, exc_info=True)
        return None
    if usable:
        return provider_id
    logger.info(
        "paused chain %s pinned provider %s is no longer enabled — resuming unpinned",
        project_id, provider_id,
    )
    return None


def _question_park_has_gate_work(row: dict, target_seq: int) -> bool:
    """A hand-off question park whose resume settles the slot it filled.

    `docs_target` counts only UNFILLED worker slots. A hop parked at its hand-off on the
    LAST step leaves none -- its document is in, still unapproved -- yet the resume has real
    work: `resume_chain`'s cold gate reviews that slot, or settles it. the earlier implementation: that holds
    for an unreviewed step too (count 0) -- the inbox no longer approves a document whose
    hop left its own question open (`hop_left_own_question_open`), so the gate's answer
    check decides it after the answer. Only a question_pending row qualifies, and only while
    that slot is at or below the target.
    """
    if row.get("stop_code") != QUESTION_PENDING_STOP_CODE:
        return False
    try:
        slot = review._pending_review_slot(row.get("doc_ref"))
    except Exception:  # noqa: BLE001 -- unreadable means "no evidence", the old refusal
        logger.warning("question-park gate probe failed for %s", row.get("group_id"),
                       exc_info=True)
        return False
    return bool(
        slot is not None
        and slot.get("item_seq") is not None
        and int(slot["item_seq"]) <= target_seq
    )


def _question_handoff_requester(row: dict) -> Optional[dict]:
    """The hop a ``question_pending`` row parked AT ITS HAND-OFF, else None.

    Its durable run record says so: that hop completed (``outcome == "complete"``). A
    Q-only park, any other stop code or an unreadable record answers None, which keeps
    `resume_chain` on the resume it always had.
    """
    if row.get("stop_code") != QUESTION_PENDING_STOP_CODE or not row.get("stop_run_id"):
        return None
    try:
        from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

        requester = db_runs.get(row["stop_run_id"]) or {}
    except Exception:  # noqa: BLE001
        logger.warning("question-park requester lookup failed for %s", row.get("group_id"),
                       exc_info=True)
        return None
    return requester if requester.get("outcome") == "complete" else None


def _question_park_gate_progress(bundle: dict, requester: dict) -> dict:
    """The gate progress a review/rework hop parked on its own question had queued.

    ``last_stage`` / ``rounds_before`` / ``revision_before`` live only in the memory queue
    , so a cold resume would skip `_check_expected_progress` (no-verdict /
    stalled) for the hop that just ran. Both are facts of the slot it worked on: a rework
    is what moved the slot's revision past its latest review (that review's revision is the
    baseline), a review is what added the latest review row (one row fewer is the
    baseline). A continuous work hop, a slot that is not the hop's own document or an
    unreadable history answers {} -- the cold derivation, as before.
    """
    if (requester.get("mode") or "") != "single":
        return {}
    try:
        slot = review._pending_review_slot(bundle.get("doc_ref"))
        if slot is None or slot.get("doc_id") != requester.get("doc_ref"):
            return {}
        reviews = review.db_reviews.list_by_doc(slot["doc_id"]) or []
    except Exception:  # noqa: BLE001 -- resolve_review_gate reports an unreadable history
        logger.warning("question-park gate progress lookup failed for %s",
                       bundle.get("doc_ref"), exc_info=True)
        return {}
    if not reviews:
        return {}
    latest_revision = int(reviews[0].get("revision_no") or 0)
    if int(slot.get("revision_no") or 0) > latest_revision:
        return {"last_stage": REWORK_HOP_KIND, "revision_before": latest_revision}
    return {"last_stage": REVIEW_HOP_KIND, "rounds_before": len(reviews) - 1}


def _settle_question_park_gate(
    group_id: str, gate: dict, bundle: dict, restore_row: Callable[..., None],
) -> Optional[dict]:
    """Act on the gate outcomes only `run_review_gate` used to take (review).

    The hand-off a question park held was about to run `run_review_gate`; its resume has to
    reach the same outcome. The review/rework spawn and the plain next work hop are already
    `resume_chain`'s own paths, and None sends the resume on to them. Three are not:

      * ``reject_first`` -- the same `_auto_reject`, before the rework hop is spawned;
      * ``stop`` -- the chain re-parks on that stop code instead of the answered question;
      * ``approve_first`` -- e.g. the LAST round of a finite review budget, whose rework
        just landed -- the same `settle_completed_step` `_settle_gate_pass` calls. Without
        it the slot stays unapproved and the plain path dies on ``head_in_progress``.
        ``continue`` returns None (the caller then hands the chain to a waiting server test
        run, `_park_question_resume_on_server_test`, or the plain path starts the next hop
        on the approved slot); ``completed`` ends the chain here; anything else re-parks on
        its stop code.

    Runs after the paused-row CAS, so a second answer's resume never gets this far.
    A stop raises 409 ``resume_gate_stopped`` with the row restored on that stop.
    """
    slot = gate.get("slot")

    def _stopped(stop_code: str, message: Optional[str]) -> HTTPException:
        restore_row(stop_code)
        extra = (
            # which answered questions held the slot, for the caller's trace.
            {"answer_check_item_ids": gate["answer_check_item_ids"]}
            if gate.get("answer_check_item_ids") else {}
        )
        return _http_error(409, "resume_gate_stopped", message or stop_code,
                           group_id=group_id, stop_code=stop_code, restored=True, **extra)

    if gate.get("reject_first") and slot is not None:
        result = review._auto_reject(slot, review._latest_review_of(slot), bundle)
        if not result.get("ok"):
            raise _stopped(result.get("stop_code") or HOP_HANDOFF_FAILED_STOP_CODE,
                           result.get("detail"))
    stage = gate.get("stage")
    if stage == "stop":
        raise _stopped(gate.get("stop_code") or HOP_HANDOFF_FAILED_STOP_CODE, gate.get("detail"))
    if stage != WORK_HOP_KIND or not gate.get("approve_first") or slot is None:
        return None

    from flowgate.workspace.document.inbox import routes as _inbox

    result = _inbox.settle_completed_step(
        project=str(group_id).split(".", 1)[0],
        group_id=group_id,
        doc_id=slot["doc_id"],
        doc_type=slot.get("doc_type") or "",
        actor_user_id=bundle.get("issued_to"),
        completed_seq=slot.get("item_seq"),
        target_seq=bundle.get("target_seq"),
        to_end=bool(bundle.get("to_end")),
        user_paused_probe=lambda: review._user_pause_row_pending(group_id),
    )
    outcome = result.get("outcome")
    if outcome == "continue":
        return None
    if outcome == "completed":
        logger.info("question-park resume of %s approved %s and completed the chain",
                    group_id, slot["doc_id"])
        return {"ok": True, "status": "chain_completed", "run_id": None,
                "group_id": group_id, "chain_id": bundle.get("chain_id"),
                "approved_doc_id": slot["doc_id"]}
    raise _stopped(result.get("stop_code") or "approve_failed",
                   result.get("detail") or result.get("reason"))


def _question_park_gate_after_settle(
    group_id: str, gate: dict, bundle: dict, restore_row: Callable[..., None],
) -> tuple[dict, Optional[dict]]:
    """The gate a question park's resume continues with after its settle (0504 F1).

    `_settle_question_park_gate` returned None, so when the replayed gate approved its slot
    the chain continues. That approval can make a reviewed WorkPlan N/T the head; the same
    re-derivation `run_review_gate` makes (`review._gate_after_settled_step`) exposes it,
    and its own reject / stop / approve outcomes settle through the same helper. Returns
    ``(gate, settled)``: the gate the resume goes on with (the original one when nothing
    new waits), and the resume's result when that second settle already ended it.
    """
    slot = gate.get("slot")
    if gate.get("stage") != WORK_HOP_KIND or not gate.get("approve_first") or slot is None:
        return gate, None
    try:
        after = review._gate_after_settled_step(bundle, slot)
    except Exception:
        restore_row()
        logger.exception("ai-invoke resume gate re-derivation failed for %s", group_id)
        raise _http_error(500, "resume_lookup_failed",
                          "Could not read the review gate to resume. Retry later.")
    if after is None:
        return gate, None
    _fresh, next_gate = after
    # `bundle` (resume_chain's gate bundle) carries no hop progress keys, so it already is
    # the cold bundle the re-derivation used.
    return next_gate, _settle_question_park_gate(group_id, next_gate, bundle, restore_row)


def _park_question_resume_on_server_test(
    group_id: str, bundle: dict, row: dict, restore_row: Callable[..., None],
    defer: Callable[[Callable[[], None]], None],
) -> Optional[dict]:
    """The server test hand-off `run_review_gate` takes on its work branch.

    A question park's resume replays the gate its hand-off held. When that gate reaches a
    work step whose head is a TSR waiting on its TS's server run -- e.g. a TS whose
    rework just got approved -- the live gate binds the chain to that run and waits on
    ``test_run_pending`` (`park_for_server_test_run`), starting no hop and issuing no
    hand-off token. The resume does the same through the same function: the row the CAS
    consumed goes back whole -- chain, provider picks, notes, budget, [검수] maps, the
    asking hop as ``stop_run_id`` -- on ``test_run_pending``, so the run's outcome resumes
    it exactly as it resumes a warm park (PASS, FAIL, manual/external entry). A run that
    has already ended is answered once the resume lock is released (``defer``). None when
    the head is not such a TSR: the plain path starts the next hop as before.
    """
    requester = {"run_id": row.get("stop_run_id"), "group_id": group_id}
    if not park_for_server_test_run(
            group_id, bundle, requester, park=restore_row, defer=defer):
        return None
    logger.info("question-park resume of %s handed the chain to the server test of %s",
                group_id, requester.get("test_gate_doc_id"))
    return {"ok": True, "status": "test_run_pending", "run_id": None,
            "group_id": group_id, "chain_id": row.get("chain_id"),
            "test_gate_doc_id": requester.get("test_gate_doc_id")}


def _paused_row_resume_state(
    project_id: str,
    row: dict,
    *,
    include_target: bool = False,
    _read_context: Optional[dict] = None,
) -> dict:
    """Evaluate deterministic pause->resume admission without changing state.

    active-all and resume_chain both call this evaluator. Only read-only facts that are
    stable enough to decide at lookup time belong here: the decided sequence, pending
    worker count, enabled provider chain, and an explicit provider pin. Lease admission,
    worktree repair and advance/start side effects remain launch-time checks.
    """
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

    def _state(
        available: bool,
        code: Optional[str] = None,
        reason: Optional[str] = None,
        provider_name: Optional[str] = None,
        target_seq: Optional[int] = None,
    ) -> dict:
        result = {
            "resume_available": available,
            "resume_block_code": code,
            "resume_block_reason": reason,
            "resume_provider_name": provider_name,
        }
        if include_target:
            result["_resume_target_seq"] = target_seq
        return result

    try:
        snapshot = (
            _read_context.get(row["doc_ref"])
            if _read_context is not None
            else None
        )
        if snapshot is None:
            sequence = db_wfseq.get_sequence_for_member_doc(row["doc_ref"])
            items = db_wfseq.get_sequence_items(sequence["id"]) if sequence is not None else []
            if _read_context is not None:
                _read_context[row["doc_ref"]] = (sequence, items)
        else:
            sequence, items = snapshot
    except Exception:  # noqa: BLE001 — active-all stays available on transient lookup failure
        logger.warning("resume-state sequence check failed for %s", row.get("group_id"), exc_info=True)
        if include_target:
            raise _http_error(
                500,
                "resume_lookup_failed",
                "Could not read the workflow sequence to resume. Retry later.",
            )
        return _state(True)
    if sequence is None:
        return _state(
            False,
            "sequence_unavailable",
            f"continuous run requires a decided workflow sequence on {row['doc_ref']}",
        )

    stored_target_seq = row.get("continuation_target_seq")
    try:
        target_seq = _resolve_continuation_target(
            row["doc_ref"],
            stored_target_seq,
            to_end=stored_target_seq is None,
            _sequence=sequence,
            _items=items,
        )
    except HTTPException:
        return _state(
            False,
            "sequence_unavailable",
            f"continuous run requires a decided workflow sequence on {row['doc_ref']}",
        )

    try:
        docs_target = admission._continuation_docs_target(
            row["doc_ref"],
            int(target_seq),
            continuation_instruction_mode=row.get("continuation_instruction_mode"),
            continuation_auto_approve_item_seqs=db_paused.load_json_list(
                row.get("continuation_auto_approve_item_seqs")
            ),
            _sequence=sequence,
            _items=items,
        )
    except Exception:  # noqa: BLE001 — same fail-open preview / fail-safe resume split
        logger.warning("resume-state worker-step check failed for %s", row.get("group_id"), exc_info=True)
        if include_target:
            raise _http_error(
                500,
                "resume_lookup_failed",
                "Could not read the workflow sequence to resume. Retry later.",
            )
        return _state(True, target_seq=int(target_seq))
    if docs_target is None:
        return _state(
            False,
            "sequence_unavailable",
            f"continuous run requires a decided workflow sequence on {row['doc_ref']}",
            target_seq=int(target_seq),
        )
    if docs_target <= 0 and not _question_park_has_gate_work(row, int(target_seq)):
        return _state(
            False,
            "no_pending_worker_steps",
            f"no pending worker step at or below workflow item_seq {int(target_seq)}",
            target_seq=int(target_seq),
        )

    try:
        chain = ai_settings_service.resolve_effective(project_id).get("providers") or []
    except Exception:  # noqa: BLE001 — start_run re-resolves and reports the real failure
        logger.warning("resume-state provider check failed for %s", project_id, exc_info=True)
        return _state(True, target_seq=int(target_seq))
    if not chain:
        return _state(
            False,
            "no_enabled_provider",
            "No enabled AI provider for this project. Configure providers in AI settings.",
            target_seq=int(target_seq),
        )

    provider_id = row.get("continuation_base_provider_id")
    if not bool(row.get("continuation_provider_pinned")) or not provider_id:
        return _state(True, target_seq=int(target_seq))
    active = next((provider for provider in chain if provider.get("id") == provider_id), None)
    if active is not None:
        return _state(True, provider_name=active.get("name"), target_seq=int(target_seq))

    name = None
    try:
        settings_view = ai_settings_service.get_project_settings(project_id, include_catalog=False)
        for provider in settings_view.get("providers") or []:
            if provider.get("id") == provider_id:
                name = provider.get("name")
                break
    except Exception:  # noqa: BLE001 — a missing display name is not a block on its own
        logger.warning("resume-state provider name lookup failed for %s", project_id, exc_info=True)
    return _state(
        False,
        PROVIDER_UNAVAILABLE_CODE,
        PROVIDER_UNAVAILABLE_MESSAGE,
        provider_name=name,
        target_seq=int(target_seq),
    )
