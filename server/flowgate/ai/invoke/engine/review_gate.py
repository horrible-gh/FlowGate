"""The review gate's derived decision: the pending review slot, the expected-progress
check, the no-verdict excerpt and `resolve_review_gate`.
"""

from __future__ import annotations

import json
from typing import Optional

from flowgate.workspace.document.repository import document_reviews as db_reviews
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke.engine import oracle

from flowgate.ai.invoke.engine.runtime import (
    REVIEW_HOP_KIND,
    REVIEW_NO_VERDICT_STOP_CODE,
    REVIEW_STALLED_STOP_CODE,
    REVIEW_STALL_ROUNDS,
    REVIEW_VERDICT_HOLD_STOP_CODE,
    REWORK_HOP_KIND,
    WORK_HOP_KIND,
    _known_run_prompts,
    _known_run_raw_tokens,
    _redact_secrets,
    _svc,
    excerpt,
    logger,
    review_submission_rejection_label,
)
from flowgate.ai.invoke.engine.review_answers import (
    REVIEW_HISTORY_UNREADABLE_STOP_CODE,
    _answer_check_gate,
)
from flowgate.ai.invoke.engine.review_providers import (
    db_wfseq,
    resolve_review_count,
    resolve_round_limit,
    review_rounds_remain,
)
from flowgate.ai.invoke.engine.review_reject import (
    _review_already_rejected,
)


def _review_no_verdict_excerpt(run: Optional[dict]) -> Optional[str]:
    """The excerpt a human uses to judge WHY a review hop recorded no
    verdict, and it must show both the provider/attempt/exit context AND the actual failure
    core (a usage-limit message, stderr, stdout or a timeout diagnosis) together — neither
    alone is enough to act on.

    Returning "the first non-empty source" (the earlier shape of this function) is wrong
    here: `run["fallback_history"]` always has a truthy `detail` for every attempt this hop
    already retried past (`_no_output_detail` unconditionally constructs a generic "worker
    exited ... without registering a document" sentence, even with no message), so it would
    win over the CURRENT — final — attempt's own `stderr_tail`/`stdout_tail`, which is
    exactly where the incident's real usage-limit text lives. The core below is therefore
    picked from the LATEST attempt's own signals first, the archived (earlier-attempt)
    detail only as a last resort before the fully-generic sentence, and it is always
    composed onto the provider/attempt/exit head rather than substituted for it.

    `last_message`/`stderr_tail`/`stdout_tail` can all carry raw, unfiltered process output:
    `_recover_cli_last_message` sets `last_message` to the CLI's full trimmed
    stdout for a `claude`-kind attempt, not just a parsed "final answer" field, so a provider
    that echoes its own outgoing `Authorization: Bearer ...` call on failure lands that value
    in `last_message` exactly as readily as in `stderr_tail`/`stdout_tail`. All three are
    routed through `_redact_secrets` before `excerpt()`. The archived-attempt fallback below
    reads the SAME `last_message` back out — `_no_output_detail` embeds it verbatim into the
    `fallback_history[-1]["detail"]` sentence — so that value is redacted too;
    `timeout_diagnosis` is a watchdog-composed sentence (`_resolve_timeout_diagnostics`, pure
    f-strings over counters) that never carries process output, so it is left as-is.

    rev4: `_redact_secrets`'s two regexes only strip a token wearing an `Authorization:`/
    `Bearer ` label. The run's own raw task token rides to the provider process unlabeled
    (the `FLOWGATE_TOKEN` env var), so every core source below also gets the run's own known
    raw token(s) — this attempt's current one and every earlier attempt's, tracked by
    `_note_issued_raw_token` — for literal-value redaction, independent of any label.

    rev5: every prompt text this run has written to a provider's stdin — this attempt's
    current `run["mention"]` and every earlier (possibly already-rotated) attempt's, from
    `_note_issued_prompt` — redacts every core source below, plus the archived-attempt
    fallback (an earlier attempt's OWN prompt could just as easily be echoed into ITS
    archived detail), exactly like `known_tokens`.
    """
    run = run or {}
    known_tokens = _known_run_raw_tokens(run)
    known_prompts = _known_run_prompts(run)
    core = (
        excerpt(_redact_secrets(run.get("last_message"), known_tokens, known_prompts))
        or excerpt(_redact_secrets(run.get("stderr_tail"), known_tokens, known_prompts))
        or excerpt(_redact_secrets(run.get("stdout_tail"), known_tokens, known_prompts))
        or excerpt(run.get("timeout_diagnosis"))
    )
    if not core:
        history = run.get("fallback_history") or []
        if history:
            core = excerpt(_redact_secrets((history[-1] or {}).get("detail"),
                                           known_tokens, known_prompts))
    # `continuation_selected_provider_name` is the CHAIN HEAD picked before this
    # attempt ran and is never updated afterward. When an override-less review
    # hop's startup fell back past that head, `_execute_provider_chain` moved
    # `run["provider"]`/`run["provider_id"]` to whichever provider actually started
    # — that is the provider whose exit_code/attempts_used this sentence
    # describes, so it must win. The two only diverge on a startup fallback; with no
    # fallback `run["provider"]` is chain[0] too, so this reorder is a no-op
    # for every other shape.
    provider_name = (
        (run.get("provider") or {}).get("name")
        or run.get("continuation_selected_provider_name")
        or run.get("continuation_selected_provider_id")
        or "the reviewer"
    )
    # Never empty: even with no message, tail or diagnosis anywhere, the provider/attempt/
    # exit-code sentence the earlier implementation requires is always constructible.
    head = (
        f'"{provider_name}" exited {run.get("exit_code")} on attempt '
        f'{int(run.get("attempts_used") or 0)} without recording a review verdict.'
    )
    rejected_submission = review_submission_rejection_label(run)
    if rejected_submission:
        # it did submit; the server refused it. Leads the excerpt so truncation keeps it.
        head = f"The server rejected the review verdict submission ({rejected_submission}). {head}"
    if core and core not in head:
        return excerpt(f"{head} {core}")
    return excerpt(head)


# doc_review_status values that mean "this output is not through the gate yet".
REVIEW_PENDING_DOC_STATUSES = frozenset({"pending_review", "revised", "rejected"})


def _pending_review_slot(doc_ref: Optional[str]) -> Optional[dict]:
    """The slot waiting on the gate — at most one per group.

    One running chain has one hop, which fills one document, so the search is simply "the
    most recently FILLED slot": if its document is still unapproved it is the waiting slot,
    and if it is already approved there is nothing waiting. Slots with no result document
    yet are skipped rather than ending the scan — an ai_direct N/T head can sit empty ahead
    of the report slot that was actually just filled.
    """
    if not doc_ref:
        return None
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        items = db_wfseq.get_sequence_items(seq["id"]) or []
    except Exception:  # noqa: BLE001 — an unreadable sequence falls back to the old flow
        logger.warning("review gate slot lookup failed for %s", doc_ref, exc_info=True)
        return None
    for item in sorted(items, key=lambda i: i.get("item_seq") or 0, reverse=True):
        result_doc_id = item.get("result_doc_id")
        if not result_doc_id:
            continue
        doc = db_docs.get_by_id(result_doc_id) or {}
        status = doc.get("doc_review_status") or ""
        if status not in REVIEW_PENDING_DOC_STATUSES:
            return None          # the newest filled slot is already approved → nothing waits
        return {
            "item_seq": item.get("item_seq"),
            "doc_id": doc.get("doc_id") or result_doc_id,
            "doc_type": (doc.get("type_code") or item.get("type") or "").upper(),
            "revision_no": int(doc.get("revision_no") or 0),
            "review_status": status,
            # 2.1.1: the accumulated FACT of which review rows were already turned
            # into an automatic rejection. `review_status` above is a momentary value a
            # landed rework overwrites (`rejected + submit -> revised`); this one only
            # grows, so it survives that transition and lets the gate tell "already
            # rejected once" from "not in rejected status right now".
            "rejection_history": _parse_rejection_history(doc.get("rejection_history")),
        }
    return None


def _parse_rejection_history(raw) -> list:
    """documents.rejection_history as a list of dict items.

    The column is free-form JSON text. Absent, unparseable, or not-a-list all mean the
    SAME thing here: an empty history. A malformed column degrades the review_id guard
    back to "nothing recorded yet" -- it must never break the gate.
    """
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, (str, bytes, bytearray)):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return []
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
    return []


def _check_expected_progress(
    bundle: dict, slot: dict, reviews: list[dict]
) -> Optional[str]:
    """Did the hop that just ran leave what it was supposed to leave?

    Without this the gate re-reads `rounds_used == 0` after a review hop that recorded
    nothing and launches another review hop — forever. This is the only thing standing
    between the gate and that loop.

    Skipped entirely on a COLD start (`last_stage` absent): a human resuming the chain by hand
    after a restart has no previous hop to hold to account, and the DB derivation alone is
    already correct for them.
    """
    last_stage = bundle.get("last_stage")
    if not last_stage:
        return None
    if bundle.get("last_stop_code") == "question_pending":
        return "question_pending"          # waiting on a human answer — do not spin the loop
    if last_stage == REVIEW_HOP_KIND and len(reviews) <= int(bundle.get("rounds_before") or 0):
        return REVIEW_NO_VERDICT_STOP_CODE
    if last_stage == REWORK_HOP_KIND and int(slot.get("revision_no") or 0) <= int(
        bundle.get("revision_before") or 0
    ):
        return REVIEW_STALLED_STOP_CODE
    if (
        len(reviews) >= REVIEW_STALL_ROUNDS
        and (reviews[0].get("verdict") or "").lower() == "issues"
        and oracle.review_finding_digest(reviews[0]) == oracle.review_finding_digest(reviews[1])
    ):
        return REVIEW_STALLED_STOP_CODE
    return None


def _log_review_annotation_failure(kind: str, slot: dict, bundle: dict, error) -> None:
    """Best-effort durable signal; observability must not replace the original outcome."""
    try:
        from flowgate.flow.workflow.pipeline import event_logger

        doc = db_docs.get_by_id(slot["doc_id"]) or {}
        group_id = bundle.get("group_id") or doc.get("group_id")
        project_id = doc.get("project_id") or (str(group_id).split(".", 1)[0] if group_id else "__SYSTEM__")
        event_logger.log_review_annotation_failed(
            kind=kind, project_id=project_id,
            actor_user_id=bundle.get("issued_to") or "u-system", group_id=group_id,
            document_id=doc.get("id"), doc_id=slot["doc_id"], error=error,
        )
    except Exception:  # noqa: BLE001
        logger.warning("review gate could not persist annotation %s failure", kind, exc_info=True)


def resolve_review_gate(bundle: dict) -> dict:
    """What happens next for the slot this chain is standing on.

    `_derive_review_gate` is the gate as it always was. Every approval it decides
    -- a step that is not reviewed, a `pass`, a finite budget whose last rework landed --
    goes through `_answer_check_gate` first, so a document is never approved while an answer
    to a question about it is newer than every review it has had.
    """
    gate = _derive_review_gate(bundle)
    if (
        gate.get("stage") != WORK_HOP_KIND
        or not gate.get("approve_first")
        or gate.get("slot") is None
    ):
        return gate
    return _answer_check_gate(gate, bundle)


def _derive_review_gate(bundle: dict) -> dict:
    """The review gate's own derivation, before the earlier implementation answer check.

    Returns {stage: work|review|rework|stop, ...}. Every fact it reads is re-derived here
    and now — rounds used is `len(document_reviews)`, "a rework landed" is
    `document.revision_no > the last review's revision_no`, "already rejected" is
    `doc_review_status`. Nothing about the loop's position is persisted, which is what makes
    a restart, an auto-handoff and a manual resume converge on one answer.
    """
    slot = _pending_review_slot(bundle.get("doc_ref"))
    if slot is None:
        return {"stage": WORK_HOP_KIND}                      # nothing to review — old flow

    count = resolve_review_count(
        bundle.get("review_count_overrides"), slot["item_seq"], bundle.get("doc_ref")
    )
    if count == 0:
        return {"stage": WORK_HOP_KIND, "approve_first": True, "slot": slot, "count": 0}

    limit = resolve_round_limit(count)
    try:
        reviews = db_reviews.list_by_doc(slot["doc_id"]) or []      # newest first
    except Exception as exc:  # noqa: BLE001
        logger.warning("review gate could not read reviews for %s", slot["doc_id"],
                       exc_info=True)
        _svc()._log_review_annotation_failure("read", slot, bundle, exc)
        return {"stage": "stop", "stop_code": REVIEW_HISTORY_UNREADABLE_STOP_CODE,
                "slot": slot, "count": count, "limit": limit, "detail": str(exc)}
    rounds_used = len(reviews)
    latest = reviews[0] if rounds_used else None
    common = {"slot": slot, "count": count, "limit": limit, "rounds_used": rounds_used}

    blocked = _check_expected_progress(bundle, slot, reviews)
    if blocked is not None:
        return {"stage": "stop", "stop_code": blocked, **common}

    if rounds_used == 0:
        return {"stage": REVIEW_HOP_KIND, "round_no": 1, **common}

    verdict = (latest.get("verdict") or "").lower()
    if verdict == "pass":
        return {"stage": WORK_HOP_KIND, "approve_first": True, **common}
    if verdict == "hold":
        return {"stage": "stop", "stop_code": REVIEW_VERDICT_HOLD_STOP_CODE, **common}

    # verdict == "issues" from here, and THREE facts gate the rejection. Two of them ask
    # the same idempotency question at different resolutions:
    #
    #   * the document is in `rejected` right now — by a human, or by an earlier pass of
    #     this gate — so there is nothing left to reject;
    #   * this exact review row is already in the rejection history. The status alone was
    #     not enough (I3): `rejected` still means "not again", but `revised` does NOT mean
    #     "not yet", because that is precisely the value a landed rework leaves behind.
    #
    # The third is revision match — the review's second defect. The complaint has to be
    # about the revision standing there NOW. `reject_first` used to read the status alone,
    # so a rework that had already landed (revision_no past the review's, status `revised`)
    # was pushed back to `rejected` just before the NEXT review round started. That round
    # then passed, and the pass tried to approve a `rejected` document — a combination
    # transition_rules deliberately does not list — so settle_completed_step returned
    # approve_failed BEFORE its target check and the chain parked one approval short of
    # `completed`. An old verdict does not reject a new revision, and `rejected + approve`
    # stays absent from the transition table.
    latest_revision = int(latest.get("revision_no") or 0)
    slot_revision = int(slot["revision_no"])
    # 2.1.4: a THIRD condition joins status and revision-match by AND — this exact
    # review row must not already have produced a rejection. Status alone is not enough
    # (I3: `rejected` still means "not again", but a landed rework leaves `revised` behind,
    # which does NOT mean "not yet" — that value is precisely what a fixed complaint looks
    # like right before the NEXT review round starts). Without this third term, a human
    # mark_revised back to `pending_review` at the SAME revision (A6) would pass both
    # existing checks and re-reject a review row already recorded in rejection_history.
    reject_first = (
        slot["review_status"] != "rejected"
        and slot_revision == latest_revision
        and not _review_already_rejected(latest, slot, bundle.get("api_base_url"))
    )

    if slot_revision > latest_revision:
        # The rework for this complaint already landed (I2). Reaching here IS the proof that
        # the complaint was rejected and then fixed, so this branch decides the NEXT round
        # only and carries no reject_first at all (option A). Carrying it was
        # what re-rejected the already-fixed review, drove `revised -> rejected`, and made
        # the following `pass` fail its own approval: the fresh revision keeps its `revised`
        # status into the next round, which is what lets a later `pass` settle through the
        # ordinary `revised + approve -> approved` transition and reach `completed`.
        if review_rounds_remain(rounds_used, limit):
            # -1 never leaves this branch: "until it passes" reviews the fresh revision
            # too, round after round, for as long as the reviewer keeps finding issues.
            return {"stage": REVIEW_HOP_KIND, "round_no": rounds_used + 1, **common}
        # a finite count is a budget of review+rework PAIRS, and the
        # last pair has just closed — every complaint this step produced was reworked, so
        # the step is done. The reworked revision is approved and the chain moves on.
        logger.info(
            "review gate: item_seq %s advances after %s review+rework round(s); the finite "
            "budget is spent and every finding was reworked",
            slot["item_seq"], rounds_used,
        )
        return {"stage": WORK_HOP_KIND, "approve_first": True, **common}

    # No rework has landed for this complaint yet. EVERY `issues` verdict earns its rework
    # hop, the LAST round's included — the earlier implementation "two reviews with findings require two reworks": a complaint
    # that is only recorded and never fixed is not a review. So count=1 runs
    # review → rework → advance, and count=2 runs review → rework → review → rework → advance.
    return {"stage": REWORK_HOP_KIND, "round_no": rounds_used,
            "reject_first": reject_first, **common}
