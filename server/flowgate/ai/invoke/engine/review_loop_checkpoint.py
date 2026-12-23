"""The document review loop's persistence: insert, restore and checkpoint of the loop
row, the late recheck of a review hop and the forced stops.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from flowgate.workspace.document.repository import document_reviews as db_reviews
from flowgate.workspace.document.repository import documents as db_docs

from flowgate.ai.invoke.engine.runtime import (
    REVIEW_HOP_KIND,
    REWORK_HOP_KIND,
    _svc,
    logger,
    review_submission_rejection_label,
)
from flowgate.ai.invoke.engine.review_gate import (
    _parse_rejection_history,
)
from flowgate.ai.invoke.engine.review_loop_gate import (
    _answer_rework_only,
    resolve_document_review_loop_gate,
    _loop_deadline,
)
from flowgate.ai.invoke.engine.review_loop_view import (
    _document_loop_review_view,
    loop_question_wait_sec,
    _loop_count_exclusions,
    cases_judged,
    check_expected_progress,
    scenario_anchor,
    scenario_reworked,
)
from flowgate.ai.invoke.engine.review_reject import (
    _review_already_rejected,
)


# The admission's mark on a loop that starts with the review of a rejected scenario anchor already reworked: the loop
# row and the document's status are written together.
REWORKED_KEY = "reworked_since_rejection"


def leave_rejected(doc_ref: str) -> None:
    """A test card's scenario anchor reworked through its API leaves ``rejected`` as a resubmitted revision does, so its
    next ``issues`` is a rejection (and a change number) of its own. Written in the caller's transaction."""
    from flowgate.infra.db.connection import now_iso

    if (db_docs.get_by_id(doc_ref) or {}).get("doc_review_status") == "rejected":
        db_docs.update(doc_ref, {"doc_review_status": "revised", "updated_at": now_iso()})


def _insert_document_review_loop(run: dict) -> None:
    loop = run.get("document_review_loop")
    if not loop:
        return
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
    reworked = loop.pop(REWORKED_KEY, False)
    with _svc().get_store().transaction():
        if reworked:
            leave_rejected(run["doc_ref"])
        db_loops.insert({
            **loop,
            "run_id": run["run_id"],
            "group_id": run["group_id"],
            "doc_ref": run["doc_ref"],
        })
    if run.get("graph_exec_id") and run.get("graph_review_run_ids"):
        # the run of a loop resumed after its questions takes the loop over; the parked
        # run's wait is resumed and its loop row closed as handed on (never raises).
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait
        question_loop_wait.on_successor_admitted(run)


def _restore_document_review_loop(run_id: str) -> dict | None:
    """The durable loop row for a run this process no longer holds, or None.

    Best-effort, like every other durable read `_run_detail_from_row` depends on
    (`_paused_row_stop_reason` is the same shape): a run that never carried a
    review loop, and a store this call cannot reach, both answer None. Raising
    here would turn a plain detail lookup for an ORDINARY run into a 500 just
    because the loop table could not be read.
    """
    try:
        from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops

        return db_loops.get(run_id)
    except Exception:  # noqa: BLE001 — a card is an aid, not the lookup
        logger.warning("document review-loop restore failed for %s", run_id, exc_info=True)
        return None


def _checkpoint_document_review_loop(run: dict) -> dict | None:
    """Atomically reject a non-pass review and reserve the durable successor stage."""
    with _svc().get_store().transaction():
        loop = _checkpoint_document_review_loop_tx(run)
    _classify_question_caused_review(run, loop)
    return loop


def _classify_question_caused_review(run: dict, loop: dict | None) -> None:
    """(A2): after the checkpoint committed, the first review of a run resumed from its
    rework's questions may be question-caused (``question_loop_wait.classify_answer_check_review``). Outside the
    checkpoint transaction on purpose: a marker that cannot be written leaves the verdict counted, never a failed
    checkpoint. Only Graph runs resumed from a wait have predecessors to look at; never raises."""
    if not loop or not run.get("graph_review_run_ids"):
        return
    try:
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait

        question_loop_wait.classify_answer_check_review(run, loop)
    except Exception:  # noqa: BLE001
        logger.warning("question-caused review classification failed for %s", run.get("run_id"), exc_info=True)


def recheck_review_hop_before_retry(run: dict) -> dict | None:
    """Last look for this round's verdict before a second reviewer is launched.

    The checkpoint reserves another REVIEW stage when the hop it
    just judged left no durable verdict it owns. Between that judgement and the relaunch
    a verdict can still land -- the provider's own POST /inbox commits on a different
    connection, and the checkpoint read its snapshot before that commit. Launching
    anyway spends a second token and a second provider to write a second verdict for a
    round that already has one.

    So the same question is asked once more here, on a connection opened AFTER the
    checkpoint's, using the same ownership rule the checkpoint uses
    (``_document_loop_review_view`` -> ``check_expected_progress``, keyed on
    ``review_run_id`` + ``revision_no``). This is deliberately NOT a second re-read
    inside the checkpoint's own transaction: under MySQL's REPEATABLE READ a repeated
    SELECT there returns the same snapshot and could never see the late commit.

    Returns the updated loop row when the verdict turned up -- the caller continues with
    whatever stage the gate resolved from it (rework, or a terminal stop) -- and None
    when there is still nothing, which means the retry it was about to run is genuine
    and proceeds untouched. Nothing is written in the None case.

    A test card's reviewer that left the verdict out after judging every case is not retried either: the
    loop stops here and the card is approved at the run's end (``_stop_with_every_case_judged``).
    """
    with _svc().get_store().transaction():
        loop = _checkpoint_document_review_loop_tx(run, late_recheck=True)
    if loop is not None:
        _classify_question_caused_review(run, loop)
        return loop
    return _stop_with_every_case_judged(run)


EVERY_CASE_JUDGED_STOP_DETAIL = "every case was judged, no review verdict was submitted"


def _stop_with_every_case_judged(run: dict) -> dict | None:
    """Stop the loop instead of the reserved review retry when that retry has nothing to judge, under the existing
    ``retry_exhausted`` reason (no new stop_reason, no CHECK migration). The approval is not made here: the loop's
    consumer judges the cases again. None: the retry stands (a cancelled run's too). Outside the checkpoint's
    transaction, the cases' source is measured."""
    cancel = run.get("cancel_event")
    if (cancel is not None and cancel.is_set()) or not cases_judged(run.get("graph_exec_id")):
        return None
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops

    row = db_loops.get(run["run_id"])
    if row is None or row.get("current_stage") != REVIEW_HOP_KIND:
        return None
    stopped, latest = db_loops.checkpoint(
        run["run_id"], expected_round_no=int(row["round_no"]), expected_stage=REVIEW_HOP_KIND,
        expected_updated_at=row["updated_at"], current_stage="stopped", stop_reason="retry_exhausted",
        stop_detail=EVERY_CASE_JUDGED_STOP_DETAIL)
    if not stopped:
        return None
    logger.info("document review-loop stopped with every case judged for %s", run["run_id"])
    run["document_review_loop"] = latest
    return latest


CHECKPOINT_FAILURE_STOP_DETAIL = "loop checkpoint could not be written"


def force_stop_loop_after_checkpoint_failure(run: dict, error: BaseException | None = None) -> bool:
    """Close an active loop whose checkpoint refuses to be written.

    The worker calls the checkpoint without exception protection and `_finalize_run` retries
    it once; when BOTH fail, the loop row keeps `current_stage='review'` with no stop_reason
    while the group lease is released a few lines later. After that release the restart
    recovery path (`startup_recover_leases` -> `_record_orphaned_lease_run` ->
    `stop_for_restart_orphan`) has no lease to find, so the row is unreachable forever and
    only a human dismissing the card hides it -- the exact zombie the review called a FAIL,
    reappearing where the earlier implementation recovery cannot reach it.

    So the loop is brought to a terminal state HERE, before the release, with the existing
    `retry_exhausted` reason and a stop_detail naming the cause. Whatever unexpected value a
    future gate returns, the loop still ends; the write is a compare-and-swap, so a loop that
    quietly succeeded elsewhere is never relabelled, and every failure is swallowed -- this
    is a safety net, never a new way for finalize to raise.
    """
    loop = run.get("document_review_loop")
    if not loop or loop.get("current_stage") == "stopped":
        return False
    try:
        from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops

        detail = CHECKPOINT_FAILURE_STOP_DETAIL
        if error is not None:
            detail = f"{detail}: {error}"[:480]
        stopped = db_loops.stop_for_checkpoint_failure(run["run_id"], detail=detail)
        if stopped:
            logger.warning(
                "document review-loop closed as retry_exhausted after checkpoint failure for %s",
                run["run_id"],
            )
            latest = db_loops.get(run["run_id"])
            if latest is not None:
                run["document_review_loop"] = latest
        return stopped
    except Exception:  # noqa: BLE001 — the last line of defence never raises
        logger.exception(
            "document review-loop force stop failed for %s", run.get("run_id")
        )
        return False


ABANDONED_RUN_STOP_DETAIL = "run abandoned by post-process recovery"
UNOWNED_LOOP_STOP_DETAIL = "review loop has no live run, lease or hand-off"
UNOWNED_LOOP_DEADLINE_STOP_DETAIL = "document review loop deadline reached with no live run, lease or hand-off"


def force_stop_loop_after_abandon(run: dict, *, stop_code: str | None = None) -> bool:
    """Close the loop of a run the worker's post-process recovery abandoned.

    `worker._start_post_process_recovery` finishes such a run and releases its lease, but
    nothing closed its loop row: `review_loop_active` kept answering True (card locked,
    shown as running) and, with the lease gone, restart recovery could not reach it
    either. Same safety-net shape as force_stop_loop_after_checkpoint_failure: a CAS that
    never relabels a terminal loop, and every failure is swallowed.

    Ownership comes first, exactly as terminal.cleanup checks it: when this process cannot
    confirm it still owns the run id, the row may belong to another execution and is left
    alone (cleanup then records `terminal_cleanup_errors.identity` for the operator).
    """
    loop = run.get("document_review_loop")
    if not loop or loop.get("current_stage") == "stopped":
        return False
    try:
        from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
        from flowgate.ai.invoke.repository.ai_run_identity import assert_owner

        try:
            assert_owner(run)
        except Exception:  # noqa: BLE001 — not ours to close
            return False

        detail = ABANDONED_RUN_STOP_DETAIL
        if stop_code:
            detail = f"{detail}: {stop_code}"[:480]
        stopped = db_loops.stop_for_abandoned_run(run["run_id"], detail=detail)
        if stopped:
            logger.warning(
                "document review-loop closed as retry_exhausted after run abandon for %s",
                run["run_id"],
            )
            latest = db_loops.get(run["run_id"])
            if latest is not None:
                run["document_review_loop"] = latest
        return stopped
    except Exception:  # noqa: BLE001 — the last line of defence never raises
        logger.exception(
            "document review-loop abandon stop failed for %s", run.get("run_id")
        )
        return False


def _hop_left_open_questions(run: dict) -> bool:
    """a Graph loop's run that still has questions it asked open (the hop that just ended
    will park, ``question_loop_wait.park``). Only Graph loops park; a failed read answers False (counted as before)."""
    if not run.get("graph_exec_id") or not run.get("group_id") or not run.get("run_id"):
        return False
    try:
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait
        if not question_loop_wait.available():
            return False
        from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run
        return bool(open_questions_raised_by_run(run["group_id"], run["run_id"]))
    except Exception:  # noqa: BLE001
        logger.warning("loop checkpoint question read failed for %s", run.get("run_id"), exc_info=True)
        return False


def _checkpoint_document_review_loop_tx(run: dict, *, late_recheck: bool = False) -> dict | None:
    """Transaction body for one completed document-review-loop hop.

    ``late_recheck`` re-resolves the PREVIOUS review hop instead of a new one (0583
    entered through:func:`recheck_review_hop_before_retry`). It is not
    a hop of its own: nothing about the run changed, so no attempt is counted, and the
    only question asked is whether the verdict that hop was judged not to have produced
    has since become durable. When it still has not, the row is left exactly as the
    checkpoint wrote it and None says "the retry you were about to run is real".
    """
    loop = run.get("document_review_loop")
    if not loop or loop.get("current_stage") == "stopped":
        return loop
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
    from flowgate.workspace.document.repository import document_reviews as db_reviews

    persisted = db_loops.get(run["run_id"])
    if persisted is None:
        raise RuntimeError(f"missing document review loop row for {run['run_id']}")
    doc = db_docs.get_by_id(persisted["doc_ref"])
    reviews = db_reviews.list_by_doc(persisted["doc_ref"]) or []
    stage = persisted["current_stage"]
    succeeded = run.get("outcome") == "complete"
    attempts = int(persisted.get("attempts_used") or 0) + 1
    now = datetime.now(timezone.utc)
    deadline = _loop_deadline(persisted.get("deadline_at"))
    question_wait_sec = loop_question_wait_sec(run.get("graph_review_run_ids"), now) if deadline is not None else 0
    if late_recheck:
        if (
            persisted.get("current_stage") != REVIEW_HOP_KIND
            or persisted.get("last_hop_kind") != REVIEW_HOP_KIND
            or persisted.get("last_hop_outcome") != "failed"
        ):
            # Only the "review hop produced nothing, review reserved again" shape is a
            # retry this can pre-empt. Anything else is not this function's business.
            return None
        stage = REVIEW_HOP_KIND
        succeeded = True
        attempts = int(persisted.get("attempts_used") or 0)
    bundle = {
        **persisted,
        "doc": doc or {},
        "reviews": reviews,
        "document_missing": doc is None,
        "last_hop_kind": stage,
        "last_hop_outcome": "succeeded" if succeeded else "failed",
        "attempts_used": attempts,
        "failure_detail": run.get("last_message") or run.get("end_reason"),
        "remote_final_failure": run.get("remote_final_failure"),
        "now": now,
        # (A2): the time the loop spent parked for its questions is not loop time.
        "deadline_at": (deadline + timedelta(seconds=question_wait_sec)) if deadline is not None else None,
        "question_wait_sec": question_wait_sec,
        # The review registration snapshots this exact run id into document_reviews, so
        # carrying it here makes "the rows this loop owns" the same set on both sides.
        # `attempt_no` is deliberately NOT carried any more: it never changes inside a run,
        # so it can neither name a round nor a hop.
        "review_run_id": run["run_id"],
        "graph_review_run_ids": run.get("graph_review_run_ids") or [],
        "author_revision": bool(run.get("review_loop_author_revision")),     # WP-4
        # a no-review card's answer rework loop ends passed after its rework (``fields.answer_rework_loop``)
        "answer_rework_only": _answer_rework_only(run),
        # a test card's loop reviews every succeeded rework (``resolve_document_review_loop_gate``)
        "test_card_cycle": scenario_anchor(doc),
    }
    if succeeded and not check_expected_progress(bundle, doc or {}, reviews):
        if late_recheck:
            # Still nothing after a fresh read: the hop really did produce no verdict,
            # so the reserved retry stands and this call writes nothing at all.
            return None
        bundle["last_hop_outcome"] = "failed"
        bundle["failure_detail"] = f"{stage} hop produced no expected durable progress"
    if stage == REWORK_HOP_KIND and bundle["last_hop_outcome"] == "succeeded" and scenario_reworked(doc):
        bundle["scenario_reworked"] = True
        if (doc or {}).get("doc_review_status") == "rejected":
            leave_rejected(persisted["doc_ref"])
            doc = db_docs.get_by_id(persisted["doc_ref"])
            bundle["doc"] = doc or {}
    rejected_submission = review_submission_rejection_label(run)
    if stage == REVIEW_HOP_KIND and bundle["last_hop_outcome"] == "failed" and rejected_submission:
        # The reviewer did submit, the server refused it: say so instead of "no progress",
        # or a refused verdict reads exactly like a reviewer that never answered.
        bundle["failure_detail"] = f"review verdict submission rejected by the server ({rejected_submission})"
    if not late_recheck and bundle["last_hop_outcome"] == "failed" and _hop_left_open_questions(run):
        # a Graph hop that ended with questions it asked still open
        # and nothing else to show is a question wait, not a failed attempt: the same stage is reserved without
        # spending the stage retry budget, and the worker parks the loop before that stage starts
        # (question_loop_wait.park).
        bundle["attempts_used"] = int(persisted.get("attempts_used") or 0)
        bundle["failure_detail"] = f"{stage} hop waits for its questions"

    # A successful review with a new non-pass verdict must become a real document
    # rejection before the rework stage is made visible. Both writes share the outer
    # transaction, so a checkpoint failure rolls the rejection back as well.
    current_reviews, latest_review = _document_loop_review_view(bundle, reviews)
    slot = {
        "doc_id": persisted["doc_ref"],
        "revision_no": int((doc or {}).get("revision_no") or 0),
        "review_status": (doc or {}).get("doc_review_status") or "",
        # the sibling gate `resolve_review_gate` has always
        # ANDed the document's momentary status with THIS review row's identity, because
        # `('rejected','submit') -> 'revised'` erases the status a landed rework leaves
        # behind. The document-review loop read the status alone, so once the status had
        # moved on, the same review row was a rejection candidate all over again.
        "rejection_history": _parse_rejection_history((doc or {}).get("rejection_history")),
    }
    # only 'issues' is a real rejection. 'hold' must never reach _auto_reject --
    # it is a durable human stop, and rejecting the document out from under it would make
    # the next hop a rework nobody asked for.
    if (
        stage == REVIEW_HOP_KIND
        and bundle["last_hop_outcome"] == "succeeded"
        and latest_review is not None
        and (latest_review.get("verdict") or "").lower() == "issues"
        and slot["review_status"] != "rejected"
        and not _review_already_rejected(latest_review, slot, run.get("api_base_url"))
    ):
        rejection = _svc()._auto_reject(slot, latest_review, {
            "issued_to": run.get("issued_to"),
            "api_base_url": run.get("api_base_url"),
        })
        if not rejection.get("ok"):
            bundle["transition_failed"] = True
            bundle["last_hop_outcome"] = "failed"
            bundle["failure_detail"] = rejection.get("detail") or rejection.get("stop_code")
        else:
            doc = db_docs.get_by_id(persisted["doc_ref"])
            bundle["doc"] = doc or {}
            # the continuous-review auto-reject above writes
            # straight into documents.rejection_history via transition_document_review,
            # the SAME canonical writer the human reject button uses, but (unlike that
            # button's own route handler) never told any open tab. DocHeader's
            # fg:doc_review_status_changed listener is what applies a fresh
            # rejection_history onto the open document reactively (MainPanel/DocInfoPanel
            # read off that same doc object), so without this broadcast the sidebar's
            # AI review/rejection feed stayed exactly as it was until a manual refresh/reopen.
            # Queued through after_commit — this whole function runs inside the caller's
            # transaction() frame, and broadcasting before it actually commits would tell
            # an open tab about a rejection that a later failure in this same transaction
            # could still roll back.
            from flowgate.infra.db import connection as db_connection
            # this payload reaches DocHeader's fg:doc_review_status_changed
            # listener, which REPLACES the open tab's whole (already-enriched, from GET
            # /document) rejection_history array with whatever this carries -- the raw
            # parse below used to null out the just-recorded automatic rejection's own
            # provider (rejection_provider) until the next manual reload. Same enrichment
            # GET /document runs (pipeline_service.enrich_rejection_history_provenance).
            from flowgate.flow.workflow.pipeline.service import (
                enrich_rejection_history_provenance,
            )
            _reject_broadcast_payload = {
                "doc_id": persisted["doc_ref"],
                "prev_status": slot["review_status"],
                "next_status": (doc or {}).get("doc_review_status"),
                "rejection_reason": (doc or {}).get("rejection_reason"),
                "rejection_history": enrich_rejection_history_provenance(
                    _parse_rejection_history((doc or {}).get("rejection_history"))
                ),
            }

            def _broadcast_reject() -> None:
                _svc()._broadcast(run, "doc_review_status_changed", _reject_broadcast_payload)

            if not db_connection.after_commit(_broadcast_reject):
                _broadcast_reject()

    # (A2): the verdicts marked question-caused are left out of the review count only.
    bundle["count_excluded_review_ids"] = _loop_count_exclusions(persisted["doc_ref"])
    resolved = resolve_document_review_loop_gate(bundle)
    updates = {
        "round_no": resolved["round_no"],
        "current_stage": resolved["current_stage"],
        "stop_reason": resolved.get("stop_reason"),
        "stop_detail": resolved.get("stop_detail"),
        "last_hop_kind": stage,
        "last_hop_outcome": bundle["last_hop_outcome"],
        "attempts_used": int(resolved.get("attempts_used") or 0),
    }
    expected_round_no = int(persisted["round_no"])
    expected_updated_at = persisted["updated_at"]
    changed, latest = db_loops.checkpoint(
        run["run_id"],
        expected_round_no=expected_round_no,
        expected_stage=stage,
        expected_updated_at=expected_updated_at,
        **updates,
    )
    log_fields = {
        "run_id": run["run_id"],
        "expected_round_no": expected_round_no,
        "expected_stage": stage,
        "expected_updated_at": expected_updated_at,
        "latest_round_no": (latest or {}).get("round_no"),
        "latest_stage": (latest or {}).get("current_stage"),
        "latest_updated_at": (latest or {}).get("updated_at"),
    }
    if changed:
        logger.info("document review-loop checkpoint CAS hit", extra=log_fields)
    else:
        logger.warning("document review-loop checkpoint CAS miss", extra=log_fields)
    # On a miss, resolved belongs to the stale snapshot and is not authoritative.
    # Publish only the row returned by the CAS helper; if it vanished, preserve the
    # caller's existing observable state and the helper's established None return.
    if latest is not None:
        run["document_review_loop"] = latest
    return latest
