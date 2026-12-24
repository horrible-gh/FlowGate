"""The document review loop's read side: the active review selection, the review
baseline, the author-revision loop, the loop's review view and its round counting.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from flowgate.workspace.document.repository import document_reviews as db_reviews
from flowgate.workspace.document.repository import documents as db_docs

from flowgate.ai.invoke.engine.runtime import (
    REVIEW_HOP_KIND,
    REVIEW_ROUNDS_NO_LIMIT,
    REWORK_HOP_KIND,
    _http_error,
    _svc,
    get_run_record,
    logger,
)
from flowgate.ai.invoke.engine.review_providers import (
    _provider_enabled,
    resolve_round_limit,
)


def active_review_selection(group_id: Optional[str]) -> tuple[Optional[dict], Optional[dict]]:
    """This group's live review selection, for the inbox boundary.

    The maps ride the RUN, not the token, so the inbox — which only ever sees a token —
    has to ask the engine. (None, None) when no engine run is driving this group, which is
    also the correct answer: a copy-mention chain has nothing to launch a review hop with.
    """
    run = _svc()._active_run_for_group(group_id)
    if run is None:
        return None, None
    return (
        run.get("continuation_review_count_overrides"),
        run.get("continuation_reviewer_overrides"),
    )


def _resumable_reviewer_overrides(
    project_id: str, reviewer_overrides: Optional[dict]
) -> Optional[dict]:
    """Drop reviewers the project no longer has, keep the rest ([edge] resume).

    The counterpart of _resumable_base_provider, and the opposite of the fresh-request rule:
    a NEW request naming a disabled reviewer is a visible 422, because the person is still
    at the screen and can pick again. A resume has nobody to ask, so it degrades that ONE
    entry to the project default reviewer and says so in the log — the review itself is
    never dropped, only the pick.
    """
    if not reviewer_overrides:
        return None
    kept = {
        item_seq: provider_id
        for item_seq, provider_id in reviewer_overrides.items()
        if _provider_enabled(project_id, provider_id)
    }
    dropped = sorted(set(reviewer_overrides) - set(kept))
    if dropped:
        logger.warning(
            "paused chain reviewer(s) %s are no longer enabled — resuming with the project "
            "default reviewer for item_seq %s",
            sorted({reviewer_overrides[k] for k in dropped}), ", ".join(dropped),
        )
    return kept or None


# Document-scoped review loop. Kept parallel to resolve_review_gate:
# the continuous workflow gate has deliberately not been changed.
DOCUMENT_NOT_SUBMITTED_CODE = "document_not_submitted"


def compute_review_baseline(doc_id: str) -> dict:
    from flowgate.workspace.document.repository import document_reviews as db_reviews
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise _http_error(404, "document_not_found", "Document disappeared before review-loop start.")
    if not (doc.get("doc_review_status") or ""):
        # No review status at all: the `('', 'submit')` transition never ran, so the
        # document is not in review. A loop started here can review it, but its `issues`
        # can never become a rejection (DOC_REVIEW_TRANSITIONS has no `('', 'reject')`),
        # and nothing the loop does can submit it. Refuse the start -- every new loop
        # (the AI invoke route and the Graph card's execution.request_loop) reads this.
        raise _http_error(
            409, DOCUMENT_NOT_SUBMITTED_CODE,
            "Document has no review status (not submitted); a review loop cannot start.",
        )
    reviews = db_reviews.list_by_doc(doc_id) or []
    latest_id = max((int(item.get("id") or 0) for item in reviews), default=0)
    # The document's current review status is the single source of truth for a
    # new loop's first stage. Historical findings remain available to later
    # prompt/history construction, but must not reopen a revised document in rework.
    starts_with_rework = doc.get("doc_review_status") == "rejected"
    return {"review_baseline_id": latest_id, "starts_with_rework": starts_with_rework, "baseline_revision_no": int(doc.get("revision_no") or 0)}


# WP-4 (a person's work plan reviewed by AI, the discussion seq 8): a document review loop asked for with no
# rework AI (``rework_provider_id`` None — the Graph card stage of a work plan a person writes) is the author's to
# revise: its review never hands the document to a rework hop. Each submission of the author is its own loop with one
# review (``review_count`` 1), so the loop's own rounds are those of that submission alone. No migration (the schema is
# unchanged): the loop row keeps ``rework_provider_id`` NOT NULL, so admission stores the reviewer there — never used,
# no rework hop is ever taken — and the run carries the fact (``review_loop_author_revision``); a Graph replay asks
# again from its execution journal, which keeps the loop as it was asked. The stop on ``issues`` is told by its
# ``stop_detail`` (as ``stop_for_checkpoint_failure`` tells its cause) under the existing ``review_count_exhausted``:
# the stop_reason CHECK (migration 107) lists no new value, and the submission's one review is indeed spent.
AUTHOR_REVISION_STOP_DETAIL = "awaiting_author_revision"
AUTHOR_REVISION_STOP_REASON = "review_count_exhausted"
AUTHOR_REVISION_REWORK_START_CODE = "review_loop_rework_without_reworker"


def author_revision_loop(loop: Optional[dict]) -> bool:
    """WP-4: a loop asked for with no rework AI — its author revises."""
    return loop is not None and not loop.get("rework_provider_id")


def admit_author_revision_loop(loop: dict, initial_stage: str) -> bool:
    """WP-4, at admission: True for a loop with no rework AI, whose stored row then takes its reviewer in the
    rework column (``loop`` is admission's own copy). Its start in rework — the document is rejected
    (``compute_review_baseline`` ``starts_with_rework``) — is refused (409): with no rework AI that first hop would be
    an AI rework of the author's document."""
    if not author_revision_loop(loop):
        return False
    if initial_stage == REWORK_HOP_KIND:
        raise _http_error(409, AUTHOR_REVISION_REWORK_START_CODE,
                          "A review loop with no rework AI does not start on a rejected document.")
    loop["rework_provider_id"] = loop["reviewer_provider_id"]
    return True


def resolve_loop_provider(bundle: dict, stage: str) -> str:
    if stage == REVIEW_HOP_KIND:
        return bundle["reviewer_provider_id"]
    if stage == REWORK_HOP_KIND:
        return bundle["rework_provider_id"]
    raise ValueError(f"unknown document review-loop stage: {stage}")


def _document_loop_review_view(bundle: dict, reviews: list[dict]) -> tuple[list[dict], dict | None]:
    """Return this loop's review ROUNDS (newest first) and the newest verdict it owns.

    Ownership is the run id: a verdict written by another run -- a restart orphan's zombie
    worker, a human-triggered review -- never stands in for this loop's own round, however
    new it is. The baseline-only branch stays limited to cold restores of legacy loop
    rows/bundles that predate review provenance.

    The ROUND key is `revision_no`, never `attempt_no`. `attempt_no` cannot
    be a round key: `_execute_provider_chain` recomputes it as `len(fallback_history) + 1` on
    every provider launch, so a run whose provider starts normally snapshots the SAME
    `attempt_no = 1` onto every review row it ever writes. Collapsing by it folded every
    round into one, `rounds_used` was pinned at 1, and `review_count` 2/3 could never be
    reached -- the loop ran until the total timeout. `revision_no` IS the round: the gate
    only leaves a rework hop once `doc.revision_no` has moved past the last review's, so two
    review rows share a revision exactly when they belong to the same round (a duplicate
    delivery, or a retried hop) and differ whenever a real round boundary was crossed.

    A review row's `revision_no` is the round revision its registration recorded
    (`document_review_rounds.round_revision`: the document's revision plus the change number
    of the test card scenario it anchors, 0 for any other document). A scenario anchor is
    reworked through the scenario API and keeps its revision, so its rounds differ by the
    change number alone; every other document's round is its plain revision, as before.

    That same-revision collapse is READ-SIDE TOLERANCE, not a licence (the earlier implementation section
    6). Writing two verdicts into one round is not normal and is no longer possible: the
    registration barrier (`db/document_review_rounds.py`) refuses the second INSERT for a
    given (review_run_id, doc_id, revision_no). What survives here is the ability to read
    a database that already contains such rows -- every deployment predating that barrier
    does, and a restart must not walk into a broken state machine over history it cannot
    change. So the collapse stays, and stays tested; it just no longer describes anything
    this server writes.
    """
    baseline = int(bundle.get("review_baseline_id") or 0)
    after_baseline = [
        review for review in reviews if int(review.get("id") or 0) > baseline
    ]
    run_id = bundle.get("review_run_id")
    legacy_shape = bool(after_baseline) and all(
        "review_run_id" not in review and "attempt_no" not in review
        for review in after_baseline
    )
    if not run_id or legacy_shape:
        history = sorted(after_baseline, key=lambda item: int(item.get("id") or 0), reverse=True)
        return history, (history[0] if history else None)

    # Only Graph replay supplies predecessor identities from its durable execution journal.
    # Ordinary loops retain their single-run provenance filter.
    owners = {run_id, *(bundle.get("graph_review_run_ids") or [])}
    owned = [review for review in after_baseline if review.get("review_run_id") in owners]
    # Newest round first. Inside one round the highest attempt (then the newest row) is the
    # verdict that round ended on, so a late verdict from an earlier attempt of the SAME
    # round can never displace it.
    owned.sort(
        key=lambda item: (
            int(item.get("revision_no") or 0),
            int(item.get("attempt_no") or 0),
            int(item.get("id") or 0),
        ),
        reverse=True,
    )
    history = []
    seen_revisions = set()
    for review in owned:
        revision = int(review.get("revision_no") or 0)
        if revision in seen_revisions:
            continue
        seen_revisions.add(revision)
        history.append(review)
    return history, (history[0] if history else None)


def _document_loop_counted_rounds(current: list[dict], excluded_review_ids) -> int:
    """How many of the loop's review ROUNDS (``_document_loop_review_view``) count against its review_count.

    (A2, R A-3 "rejections caused by questions do not count toward the review budget"): a round whose verdict
    carries an explicit question-wait cause marker (``db.review_count_exclusions``, written when that verdict's hop
    ended -- ``question_loop_wait.classify_parked_review`` / ``classify_answer_check_review``) is left out of the COUNT
    only. It stays in ``current``: it is still its round's verdict for the rejection and the rework, the stall check,
    the progress check (``check_expected_progress`` keeps ``len(current)``) and ``round_no``. No marker -- every legacy
    row, every verdict with a defect of its own -- counts exactly as before."""
    excluded = {int(i) for i in excluded_review_ids or ()}
    if not excluded:
        return len(current)
    return sum(1 for review in current if int(review.get("id") or 0) not in excluded)


def loop_question_wait_sec(loop_run_ids, now: datetime) -> int:
    """Seconds the loop carried by ``loop_run_ids`` (the run's Graph predecessors) waited for its questions -- moved out
    of its total deadline and stage timeouts. 0 when unknown (counted as before)."""
    if not loop_run_ids:
        return 0
    try:
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait

        return question_loop_wait.excluded_wait_seconds(loop_run_ids, now)
    except Exception:  # noqa: BLE001 — never a longer budget on what could not be read
        logger.warning("loop question wait time unreadable for %s", loop_run_ids, exc_info=True)
        return 0


def _loop_count_exclusions(doc_ref: Optional[str]) -> set[int]:
    """The ids of ``doc_ref``'s reviews marked question-caused; an unreadable / missing store marks nothing (every
    round counts, as before -- the loop can only stop earlier, never run past its review_count)."""
    if not doc_ref:
        return set()
    try:
        from flowgate.delivery.report.repository import review_count_exclusions as db_exclusions

        if not db_exclusions.available():
            return set()
        return db_exclusions.review_ids_by_doc(doc_ref)
    except Exception:  # noqa: BLE001
        logger.warning("review count exclusions unreadable for %s; every round counts", doc_ref, exc_info=True)
        return set()


def loop_start(run_id: str, loop: dict, predecessor_run_ids=None) -> dict:
    """What ``review_round`` needs of a loop whose row is not stored yet: the first hop's request is written before
    the row. An issue builder carries it (``loop_start``) from the start on, valid for every hop of the run."""
    return {"run_id": run_id, "review_count": loop.get("review_count"),
            "review_baseline_id": loop.get("review_baseline_id"),
            "graph_review_run_ids": list(predecessor_run_ids or [])}


def review_round(run_id: Optional[str], doc_id: str, start: Optional[dict] = None) -> Optional[dict]:
    """Where the review that ``run_id`` is at stands in its loop's review count, None when it runs no review loop.
    Counted as the exhaustion counts (``_document_loop_counted_rounds``: question-caused rounds left out).

    ``last``: the review now is the count's last one; ``next_last``: the one after it is (both False on an unlimited
    count). ``key`` names the round: the same after a retry, a restart or a changed scenario, another one once this
    review's verdict counts. Raises on rows that cannot be read."""
    if not run_id:
        return None
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops

    live = get_run_record(run_id) or {}
    loop = db_loops.get(run_id) or start
    if loop is None or loop.get("review_count") is None:
        return None
    baseline = int(loop.get("review_baseline_id") or 0)
    current, _latest = _document_loop_review_view({
        "review_run_id": run_id, "review_baseline_id": baseline,
        "graph_review_run_ids": live.get("graph_review_run_ids") or (start or {}).get("graph_review_run_ids")},
        db_reviews.list_by_doc(doc_id))
    counted = _document_loop_counted_rounds(current, _loop_count_exclusions(doc_id))
    limit = resolve_round_limit(int(loop["review_count"]))
    left = None if limit == REVIEW_ROUNDS_NO_LIMIT else limit - counted
    return {"key": f"{baseline}:{counted}", "last": left is not None and left <= 1, "next_last": left == 2}


def last_scenario_rejection(doc: Optional[dict]) -> Optional[dict]:
    """The latest rejection of a scenario anchor that recorded its scenario (``scenario_change_seq``), else None."""
    import json

    raw = (doc or {}).get("rejection_history")
    try:
        history = json.loads(raw) if isinstance(raw, str) else list(raw or [])
    except (TypeError, ValueError):
        history = []
    return next((item for item in reversed(history)
                 if isinstance(item, dict) and item.get("scenario_change_seq") is not None), None)


def scenario_reworked(doc: Optional[dict]) -> Optional[bool]:
    """A test card's scenario anchor is reworked through the scenario API, never in a new revision: its rework is
    done once the scenario's change number moved past the one its latest rejection recorded
    (``scenario_change_seq``). None: not an anchor (the revision rule)."""
    from flowgate.delivery.verify.repository import scenario_store

    scenario = scenario_store.scenario_of_anchor(doc)
    if scenario is None:
        return None
    rejection = last_scenario_rejection(doc)
    return rejection is not None and int(scenario["change_seq"]) > int(rejection["scenario_change_seq"])


def ask_graph(action: str, *args):
    """One question to the Graph's execution port (None when no Graph is wired)."""
    from flowgate.flow.graph.ports import graph_execution_hooks

    return graph_execution_hooks.call(action, *args)


def reworked_since_rejection(doc_id: str, *, after_rework: bool = False) -> bool:
    """``doc_id`` is a rejected scenario anchor whose rework is already done, whoever did it (the test card's own
    judgement, ``test_cycle.reworked_since_rejection``; ``after_rework``: asked of a rework hop that just ended). A
    failed read answers False: it is reworked first."""
    try:
        return bool(ask_graph("reworked_since_rejection", doc_id, after_rework))
    except Exception:  # noqa: BLE001
        logger.warning("rework since the rejection not judged for %s", doc_id, exc_info=True)
        return False


def cases_judged(exec_id: Optional[str]) -> bool:
    """The review hop of the Graph execution ``exec_id`` left no case of its test card to judge, only its verdict (the
    Graph's ``cases_judged``). False without a Graph execution or on a failed read: the review is retried as before."""
    try:
        return bool(exec_id and ask_graph("cases_judged", exec_id))
    except Exception:  # noqa: BLE001
        logger.warning("judged cases not read for %s", exec_id, exc_info=True)
        return False


def scenario_anchor(doc: Optional[dict]) -> bool:
    """``doc`` is a test card's scenario anchor: its loop runs the test card cycle (``review_loop_gate``,
    ``test_card_cycle``: every succeeded rework is reviewed)."""
    from flowgate.delivery.verify.repository import scenario_store

    return scenario_store.scenario_of_anchor(doc) is not None


def check_expected_progress(bundle: dict, doc: dict, reviews: list[dict]) -> bool:
    """Verify the just-finished hop, never progress left by an earlier round."""
    kind = bundle.get("last_hop_kind")
    current, latest = _document_loop_review_view(bundle, reviews)
    if kind == REVIEW_HOP_KIND:
        # This round's verdict must EXIST, and the rounds are counted rather than guessed.
        # `latest is not None` was satisfied by ANY earlier round's leftover row, so a review
        # hop that produced nothing at all still read as progress (the review F1, side
        # effect 1). One owned round per completed review round is the whole invariant.
        return len(current) >= max(1, int(bundle.get("round_no") or 1))
    if kind == REWORK_HOP_KIND:
        if not current and bundle.get("starts_with_rework") and doc.get("doc_review_status") != "rejected":
            # the writer's answer rework (a start in rework on a document no review rejected) read the
            # answers; a document it left unchanged is its answer too — done, never the same rework again
            return True
        reworked = scenario_reworked(doc)
        if reworked is not None:
            return reworked
        latest = latest or (current[0] if current else {})
        expected_revision = int(
            latest.get("revision_no") or bundle.get("baseline_revision_no") or 0
        )
        return int(doc.get("revision_no") or 0) > expected_revision
    return True
