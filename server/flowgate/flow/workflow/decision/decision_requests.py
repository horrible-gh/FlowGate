"""Requests of the decision service: the review, workflow decision and sequence edit requests that
hand a worker its mention, and the kickoff of a continuous run right after a decision."""
from __future__ import annotations

from typing import Optional

from flowgate.ai.prompt import terminal_prompt
from flowgate.workspace.document.repository import documents as db_documents
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.flow.workflow.repository.workflow_sequences import protected_row_ids
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.prompt.mention import service as mention_service
from flowgate.flow.workflow.decision.service import (
    _log,
    _safe_label,
    normalize_continuation_instruction_mode,
)
from flowgate.flow.workflow.decision.continuation_options import (
    CONTINUATION_TO_END,
    normalize_continuation_auto_approve_item_seqs,
)
from flowgate.flow.workflow.decision.sequence_query import _normalized_sequence_note
from flowgate.flow.workflow.decision.advance import advance_workflow


def _scenario_review_round(doc: dict, ai_run_id: Optional[str], loop_start: Optional[dict]) -> Optional[dict]:
    """The round of the review count a test card's review is asked in (``review.review_round``), for its request to
    say whether cases can still be registered. None: another document, a review outside a loop, or rows that cannot be
    read (the server judges the registration itself)."""
    from flowgate.ai.invoke.engine import review

    if not ai_run_id or not review.scenario_anchor(doc):
        return None
    try:
        return review.review_round(ai_run_id, doc["doc_id"], loop_start)
    except Exception:  # noqa: BLE001
        _log.warning("review round not read for %s", doc["doc_id"], exc_info=True)
        return None


def request_review(
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    ref_doc_ids: Optional[list] = None,
    locale: str = "ko",
    # the AI run this review token belongs to. Without it the minted token
    # cannot name its own run, and the group lease that run holds refuses every mutation
    # the reviewing worker attempts — including the verdict submission itself.
    ai_run_id: Optional[str] = None,
    # the review loop as it starts (``review.loop_start``): a loop's first hop is asked before its row is stored.
    loop_start: Optional[dict] = None,
) -> dict:
    """Issue a review-request token + mention for an existing document.

    Unlike advance_workflow (which hands off CREATING the next document), this asks a
    worker to REVIEW doc_id itself and submit a verdict via inbox action:review. No
    sequence/next-step resolution is involved, so it works for any document type. The
    token is bound to doc_ref=doc_id so inbox _handle_review accepts the submission.

    Raises
    ------
    LookupError  "doc_not_found:{doc_id}"
    ValueError   "group_not_found:{doc_id}"
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")

    group_id: Optional[str] = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")

    project_id: str = doc.get("project_id") or ""

    # Review tokens are scoped "review" (not "edit"): the mention only authorises
    # an action:review submission, so the token must not double as an edit grant.
    # _handle_review enforces this scope, and _handle_edit/_handle_new reject it
    #. This matches the advertised action_scope below.
    issue_result = token_service.issue(
        project=project_id,
        group_id=group_id,
        action_scope="review",
        doc_ref=doc_id,
        issued_to=issued_to,
        ai_run_id=ai_run_id,
    )
    raw_token: str = issue_result["raw_token"]
    scratch_dir: str = issue_result["scratch_dir"]

    group_recent_docs = db_documents.fetch_recent_group_docs(
        group_id=group_id,
        before_seq=doc.get("seq", 0),
        limit=5,
    )
    mention = mention_service.build_review_mention(
        token_rec={"project": project_id, "group_id": group_id, "scratch_dir": scratch_dir},
        target_doc=doc,
        api_base_url=api_base_url,
        raw_token=raw_token,
        group_recent_docs=group_recent_docs if group_recent_docs else None,
        ref_doc_ids=ref_doc_ids,
        locale=locale,
        review_round=_scenario_review_round(doc, ai_run_id, loop_start),
    )

    return {
        "doc_ref": doc_id,
        "action_scope": "review",
        "group_id": group_id,
        "token": raw_token,
        "token_id": issue_result["token_id"],
        "expires_at": issue_result["expires_at"],
        "scratch_dir": scratch_dir,
        "mention": terminal_prompt.finalize(mention) if mention else "",
    }


def request_workflow_decision(
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    locale: str = "ko",
    continuous: bool = False,
    continuation_review_mode: bool = False,
    continuation_instruction_mode: Optional[str] = None,
    # same reason as request_review's parameter.
    ai_run_id: Optional[str] = None,
) -> dict:
    """Issue a document-bound token and prompt for AI workflow decision.

    Continuous (unmanned) work: when ``continuous`` is set, the
    continuous run is started *before* the workflow is decided ("starting from the workflow decision").
    The minted workflow_decide token carries the CONTINUATION_TO_END sentinel as its
    continuation_target_seq (the concrete last item_seq is unknown until the sequence is
    decided; it is resolved when the decide self-chain kicks off — see
    continuation_kickoff_after_decide). The decision mention swaps its Q-guard for the
    delegation/unmanned/no-stop/autonomous block so the worker decides autonomously and
    keeps going after the decision is saved.
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")
    if (doc.get("type_code") or "").upper() not in {"R", "B"}:
        raise ValueError(f"workflow_decision_requires_root:{doc_id}")
    if db_wfseq.get_sequence_by_doc_id(doc_id) is not None:
        raise ValueError(f"already_decided:{doc_id}")

    group_id: Optional[str] = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")

    project_id = doc.get("project_id") or ""
    instruction_mode = normalize_continuation_instruction_mode(continuation_instruction_mode)
    issue_result = token_service.issue(
        project=project_id,
        group_id=group_id,
        action_scope="workflow_decide",
        doc_ref=doc_id,
        issued_to=issued_to,
        continuation_target_seq=CONTINUATION_TO_END if continuous else None,
        continuation_review_mode=bool(continuous and continuation_review_mode),
        continuation_instruction_mode=instruction_mode if continuous else None,
        ai_run_id=ai_run_id,
    )
    recent_before_seq = db_documents.get_group_max_seq(group_id) or doc.get("seq", 0)
    recent_docs = db_documents.fetch_recent_group_docs(
        group_id=group_id,
        before_seq=recent_before_seq,
        limit=5,
    )
    mention = mention_service.build_workflow_decision_mention(
        token_rec={
            "project": project_id,
            "group_id": group_id,
            "scratch_dir": issue_result["scratch_dir"],
        },
        target_doc=doc,
        api_base_url=api_base_url,
        raw_token=issue_result["raw_token"],
        group_recent_docs=recent_docs or None,
        locale=locale,
        continuous=continuous,
        continuous_review_mode=bool(continuous and continuation_review_mode),
    )
    return {
        "doc_ref": doc_id,
        "action_scope": "workflow_decide",
        "group_id": group_id,
        "raw_token": issue_result["raw_token"],
        "token_id": issue_result["token_id"],
        "expires_at": issue_result["expires_at"],
        "scratch_dir": issue_result["scratch_dir"],
        "mention": terminal_prompt.finalize(mention),
        "continuous": continuous,
        "continuation_review_mode": bool(continuous and continuation_review_mode),
        "continuation_instruction_mode": instruction_mode if continuous else None,
    }


def request_sequence_edit(
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    locale: str = "ko",
    # same reason as request_review's parameter.
    ai_run_id: Optional[str] = None,
) -> dict:
    """Issue a document-bound token + prompt for an AI worker to EDIT the pending sequence.

    Parallel of request_workflow_decision, for the post-decision sequence-edit path
   . The workflow is ALREADY decided, so instead of a decide token this
    mints a ``workflow_sequence_edit``-scoped token bound to the root doc plus a mention that
    hands the worker the current sequence (locked vs pending) and the edit contract. The
    worker applies the change autonomously via PATCH /workflow/sequence — the same endpoint
    the human edit modal uses — so locked/completed steps stay immutable and only the pending
    tail is replaced (the human path is unchanged; this just lets AI drive it too).

    Raises
    ------
    LookupError
        "doc_not_found:{doc_id}" — document not found
    ValueError
        "sequence_not_decided:{doc_id}" — workflow not yet decided (nothing to edit)
        "group_not_found:{doc_id}" — document has no group
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")

    seq = db_wfseq.get_sequence_by_doc_id(doc_id)
    if seq is None:
        raise ValueError(f"sequence_not_decided:{doc_id}")

    group_id: Optional[str] = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")

    project_id = doc.get("project_id") or ""
    issue_result = token_service.issue(
        project=project_id,
        group_id=group_id,
        action_scope="workflow_sequence_edit",
        doc_ref=doc_id,
        issued_to=issued_to,
        ai_run_id=ai_run_id,
    )

    items = db_wfseq.get_sequence_items(seq["id"])
    # the worker gets each row's id and whether it is protected, so a
    # row it sends back can be recognised by id — never by position or type.
    protected_ids = protected_row_ids(items)
    sequence_items = [
        {
            "item_id": it.get("id"),
            "protected": it.get("id") in protected_ids,
            "item_seq": it.get("item_seq"),
            "type": it["type"],
            "label": _safe_label(it["label"], it["type"], locale),
            "status": it["status"],
            "source_wp_card_id": it.get("source_wp_card_id"),
            "note": _normalized_sequence_note(it.get("note")),
            "source_doc_id": it.get("source_doc_id"),
            "source_revision_no": it.get("source_revision_no"),
            # the provider is part of what the worker is asked to
            # hand back. edit_workflow_pending() re-inserts the pending rows from the payload,
            # so a value this list never carries is a value the PATCH cannot preserve.
            "provider_id": it.get("provider_id"),
            "provider_display_name": it.get("provider_display_name"),
            "review_count": int(it.get("review_count") or 0),
            "reviewer_provider_id": it.get("reviewer_provider_id"),
            "reviewer_provider_display_name": it.get("reviewer_provider_display_name"),
            "pre_instruction_text": it.get("pre_instruction_text"),
            "pre_instruction_attachment": db_wfseq.decode_pre_instruction_attachment(
                it.get("pre_instruction_attachment_json")
            ),
        }
        for it in items
    ]

    mention = mention_service.build_sequence_edit_mention(
        token_rec={
            "project": project_id,
            "group_id": group_id,
            "scratch_dir": issue_result["scratch_dir"],
        },
        target_doc=doc,
        api_base_url=api_base_url,
        raw_token=issue_result["raw_token"],
        sequence_items=sequence_items,
        locale=locale,
    )
    return {
        "doc_ref": doc_id,
        "action_scope": "workflow_sequence_edit",
        "group_id": group_id,
        "raw_token": issue_result["raw_token"],
        "token_id": issue_result["token_id"],
        "expires_at": issue_result["expires_at"],
        "scratch_dir": issue_result["scratch_dir"],
        "mention": terminal_prompt.finalize(mention),
    }


# ── Continuous-work decide kickoff ───────────────────────────────

def continuation_kickoff_after_decide(
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    locale: str = "ko",
    continuation_target_seq: Optional[int] = None,
    continuation_review_mode: bool = False,
    continuation_instruction_mode: Optional[str] = None,
    ai_run_id: Optional[str] = None,
    # currently always empty in practice — request_workflow_decision (the
    # only issuer of a workflow_decide token) never accepts a per-item selection, since no
    # item_seq exists before the decision. Accepted + threaded here anyway so this function's
    # contract matches advance_workflow's and stays correct if a future caller supplies one.
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[dict]:
    """Mint the first real step after an unmanned-chain workflow decision is saved.

    Called by the decide endpoint once a workflow_decide token that carried continuation
    metadata (a continuous run started before the workflow was decided) has
    been consumed. Resolves the CONTINUATION_TO_END sentinel to the concrete last item_seq
    of the freshly-decided sequence, then advances to the head and returns a continuation
    envelope (next_token / next_mention / continuation_remaining) so the worker proceeds —
    from here the ordinary inbox self-chain (concrete target) carries the rest of the run.

    Returns None when the token was not a continuation token (ordinary decision). Mirrors
    inbox_routes._continuation_self_chain: it NEVER raises — any failure pauses the chain
    (continuation_paused) rather than breaking the already-saved decision.
    """
    if continuation_target_seq is None:
        return None  # ordinary workflow_decide token — not a continuation chain

    review_mode = bool(continuation_review_mode)
    instruction_mode = normalize_continuation_instruction_mode(continuation_instruction_mode)
    auto_approve_item_seqs = normalize_continuation_auto_approve_item_seqs(
        continuation_auto_approve_item_seqs
    )
    envelope: dict = {
        "continuation": True,
        "continuation_review_mode": review_mode,
        "continuation_instruction_mode": instruction_mode,
        "continuation_auto_approve_item_seqs": auto_approve_item_seqs,
    }

    def _stop(stop_code: str, *, detail: Optional[str] = None) -> dict:
        """the decide→first-step handoff is a step boundary too, so a
        stop here has to be named, tagged and (when a human must act) announced exactly like
        one in the inbox self-chain. Same stamper, so both paths cannot drift apart."""
        from flowgate.ai.invoke import service as _ai_invoke
        doc = {}
        try:
            doc = db_documents.get_by_id(doc_id) or {}
        except Exception:  # pragma: no cover - defensive, the stop matters more than the anchor
            _log.warning("kickoff stop anchor lookup failed (ignored)", exc_info=True)
        return _ai_invoke.stamp_chain_stop(
            envelope,
            stop_code,
            project_id=doc.get("project_id") or "",
            group_id=doc.get("group_id"),
            actor_user_id=issued_to,
            anchor_doc_id=doc_id,
            detail=detail,
        )

    # Resolve the TO_END sentinel against the now-decided sequence.
    target_seq = continuation_target_seq
    try:
        seq = db_wfseq.get_sequence_by_doc_id(doc_id)
        if seq is None:
            envelope["continuation_paused"] = True
            envelope["continuation_reason"] = "sequence not decided after decide"
            return _stop("advance_blocked", detail="sequence not decided after decide")
        if target_seq == CONTINUATION_TO_END:
            items = db_wfseq.get_sequence_items(seq["id"])
            if not items:
                envelope["continuation_paused"] = True
                envelope["continuation_reason"] = "decided sequence is empty"
                return _stop("advance_blocked", detail="decided sequence is empty")
            target_seq = max(it["item_seq"] for it in items)
    except Exception as exc:  # pragma: no cover - defensive
        envelope["continuation_paused"] = True
        envelope["continuation_reason"] = f"target resolution failed: {exc}"
        return _stop("advance_blocked", detail=f"target resolution failed: {exc}")

    envelope["continuation_target_seq"] = target_seq

    # Boundary pause check: the decide→first-step handoff is a
    # step boundary too — a pause accepted during the decision hop must withhold the
    # first real token here, exactly like the inbox self-chain does between steps.
    try:
        _doc = db_documents.get_by_id(doc_id) or {}
        _chain_group = _doc.get("group_id")
        if _chain_group:
            from flowgate.ai.invoke import service as _ai_invoke
            if _ai_invoke.mark_user_paused(_chain_group, ai_run_id):
                envelope["continuation_paused"] = True
                envelope["continuation_reason"] = (
                    "paused by user at the step boundary; resume from the miniplayer to continue."
                )
                return _stop("user_paused")
    except Exception:  # pragma: no cover - defensive, fail-open like the inbox probe
        _log.warning("kickoff boundary pause identity probe failed (ignored)", exc_info=True)

    try:
        adv = advance_workflow(
            doc_id=doc_id,
            issued_to=issued_to,
            api_base_url=api_base_url,
            locale=locale,
            continuous=True,
            continuation_target_seq=target_seq,
            continuation_review_mode=review_mode,
            continuation_instruction_mode=instruction_mode,
            continuation_auto_approve_item_seqs=auto_approve_item_seqs,
        )
    except Exception as exc:
        envelope["continuation_paused"] = True
        envelope["continuation_reason"] = f"advance blocked: {exc}"
        return _stop("advance_blocked", detail=str(exc))

    envelope.update(
        {
            "next_token": adv["token"],
            "next_token_id": adv["token_id"],
            "next_mention": adv["mention"],
            "next_expires_at": adv.get("expires_at"),
            "continuation_remaining": adv.get("continuation_remaining"),
            "continuation_instruction_mode": instruction_mode,
            "continuation_auto_approve_item_seqs": auto_approve_item_seqs,
        }
    )
    return envelope
