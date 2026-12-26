"""The review stage's v0.1 document review loop (started as the AI invoke route starts it, its review hops told the
card's review basis) and the v0.1 approval as the unmanned chain makes it, followed by the Graph contact a person's
approval reaches.

An AI card's automatic approval is made under the server's automatic approval authority
(``AUTOMATION_APPROVE_PERMISSIONS``: ``document.approve`` alone), not the run issuer's permissions; the issuer stays the
record's actor (a real user) and an empty issuer approves nothing. A person's work plan result keeps the issuer's
authority (0083 WP-4). Why an automatic approval was not made (``record_approval_wait``) and that the system's authority
made one (``record_approval_authority``) are added as run status events with the status unchanged, told by their cause
(as ``fencing.record``); existing records are never changed.
"""
from __future__ import annotations

import json
import logging
from typing import Callable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.store import run_store
from flowgate.flow.card.settings.runtime.run_reads import OPEN_NODE_STATUS, _module_of, active_attempt_id, active_run
from flowgate.flow.card.settings.runtime.run_steps import document_row, isolated
from flowgate.workspace.document.repository import document_review_rounds as review_rounds

__all__ = ["default_reviewer", "last_rejection", "start_review_loop", "approve", "AUTOMATION",
           "AUTOMATION_APPROVE_PERMISSIONS", "record_approval_wait", "record_approval_authority", "approval_waits",
           "approval_wait_reason"]

_log = logging.getLogger(__name__)
_d = tables.documents.c
_ev = tables.graph_run_events.c

LOCALE = "ko"
# what the result writer is told when it works again with its questions' answers
ANSWER_REWORK_NOTE = ("질의 답변 반영 재작업: 이 문서를 작성하며 올린 질의(Q)에 답이 달렸습니다. 아래 Q&A의 답을 읽고 "
                      "결과물과 이 문서에 반영해 수정 제출하십시오. 바꿀 것이 없으면 답을 확인한 근거를 문서에 적어 "
                      "제출하십시오. 이 재작업 뒤에 검수가 이어집니다.")
APPROVE_PERMISSION = "document.approve"
# (B-4): an AI card's automatic approval authority — approval alone, no other permission.
AUTOMATION = "automation"
AUTOMATION_APPROVE_PERMISSIONS = frozenset({APPROVE_PERMISSION})
SYSTEM_AUTHORITY = "system"
# (B-1): why an automatic approval was not made (the run event's reason; ``review_not_passed:`` and
# ``run_not_clean:`` take the loop's stop reason / the AI run's stop code or end reason after the colon).
ISSUER_LACKS_APPROVE = "issuer_lacks_approve"           # a person's work plan result only (0083 WP-4)
ISSUER_MISSING = "issuer_missing"
APPROVAL_REFUSED = "approval_refused"
REVISION_MOVED = "revision_moved"     # (K-6): ``approve``'s expected revision is not the document's any more
REVIEW_NOT_STARTED = "review_not_started"
REVIEW_NOT_PASSED = "review_not_passed:"
RUN_NOT_CLEAN = "run_not_clean:"
REVIEW_RESULT_UNKNOWN = "review_result_unknown"
# graph_run_events admits only the run / node status events (migration 144): a run status event, the status unchanged.
APPROVAL_WAIT_CAUSE = "auto_approval_skipped"
APPROVAL_AUTHORITY_CAUSE = "auto_approval_authority"


def default_reviewer(project_id: Optional[str]) -> Optional[str]:
    """The project default reviewer: the fallback of the v0.1 review gate (first enabled AI)."""
    from flowgate.ai.invoke.engine import review as v01_review  # noqa: PLC0415 — AI stack on use

    return v01_review.resolve_reviewer(None, None, project_id)


def last_rejection(doc_id: str) -> Optional[str]:
    """The reason of the document's last rejection (its rejection history, a review's rejection read from
    the review, else the latest reason column), or None when it was never rejected."""
    from flowgate.workspace.document.repository import documents as db_documents  # noqa: PLC0415
    from flowgate.flow.workflow.pipeline.service import parse_rejection_history, rejection_reason  # noqa: PLC0415

    doc = db_documents.get_by_id(doc_id) or {}
    history = parse_rejection_history(doc.get("rejection_history"))
    reason = (rejection_reason(history[-1]) if history else None) or doc.get("rejection_reason")
    return reason.strip() if isinstance(reason, str) and reason.strip() else None


def one_stage_scenario(flow_id: str, node_key: Optional[str], attempt_id: Optional[str],
                       doc: Optional[dict]) -> Optional[dict]:
    """The scenario (TS) a one-stage TEST card's report ``doc`` (TSR) was run from — the TS the attempt's
    result stage recorded as the node run's ``instruction_doc_id`` (``stage_assignment.one_stage_scenario``) — else
    None. A two-stage attempt (its plan has an instruction), a legacy ``scenario_omitted`` card (no TS recorded), any
    other document and an unreadable state have none."""
    if not node_key or (doc or {}).get("type_code") != "TSR":
        return None
    from flowgate.flow.card.settings.stages import assignment as stages  # noqa: PLC0415 — the stages use this module

    try:
        if attempt_id is None:
            run = active_run(flow_id)
            attempt_id = active_attempt_id(run["run_id"], node_key) if run else None
        first = stages.first_assignment(attempt_id)
        if (first is None or first.get("plan_instruction_type") or first.get("plan_result_type") != "TSR"
                or first.get("node_key") != node_key):
            return None
        from flowgate.flow.card.settings.runtime import run_reads  # noqa: PLC0415
        row = run_reads.node_run(first["run_id"], node_key) or {}
        scenario = document_row(row["instruction_doc_id"]) if row.get("instruction_doc_id") else None
    except Exception:  # noqa: BLE001 — not judged: the report goes on alone, as before
        _log.warning("one-stage scenario not read flow=%s node=%s", flow_id, node_key, exc_info=True)
        return None
    return scenario if scenario and scenario.get("type_code") == "TS" else None


# a v0.2 card moves on by its own stage results -- its work done, its review starts; its review
# answered ``issues``, its rework starts. The v0.1 document review loop it borrows still reads the document's review
# status alone (``review.compute_review_baseline``): no status at all is refused (``document_not_submitted``)
# and a status of ``rejected`` starts with the rework. A card document handed to its review with no status -- an AI's
# write, a card editor's save: nothing ran the v0.1 ``('', 'submit')`` step -- was refused on every try
# (``review_not_started``), and a review that finished on it could never become a rejection (no ``('', 'reject')``).
# The card's own review start now puts such a document in review first; the v0.1 routes keep their gate unchanged.
CARD_REVIEW_SUBMITTED_EVENT = "card_review_submitted"
CARD_REVIEW_SUBMIT_ACTION = "submit"
CARD_REVIEW_ANSWER_SAVEPOINT = "fg_card_review_answer"


class _RejectionRefused(RuntimeError):
    """The rejection of an unanswered ``issues`` review was refused (its savepoint is rolled back)."""


def submit_for_card_review(doc_id: Optional[str], requested_by: Optional[str], *,
                           answer_issues: bool = False) -> Optional[str]:
    """a card document with no review status is put in review by the system, as its card's
    review stage starts -- ``pending_review`` (and ``draft -> open``, as an inbox submission would), with a document
    event naming the system as the actor and the run's issuer as ``requested_by``. A document that has a review status
    already is left as it is (None).

    ``answer_issues`` (an AI author's submission whose loop has a rework AI): the document's latest review of its current
    revision whose ``issues`` verdict never became a rejection -- it finished while the document had no status, so the
    rejection was refused -- becomes that rejection now (``review._auto_reject``: the issuer's permissions, under its own
    savepoint), so the loop starts with the rework the finished review asked for instead of reviewing it again. A
    refused rejection leaves the document ``pending_review``.

    Returns the review status written (``pending_review`` / ``rejected``) or None. Runs in the caller's transaction when
    one is open (the card's review request commits or rolls back with it)."""
    from flowgate.workspace.document.repository import documents as db_documents  # noqa: PLC0415
    from flowgate.flow.workflow.repository import events as db_events  # noqa: PLC0415
    from flowgate.infra.db.connection import now_iso  # noqa: PLC0415
    from flowgate.flow.workflow.pipeline.transition_rules import get_doc_review_rule, get_doc_rule  # noqa: PLC0415

    if not doc_id:
        return None
    store = get_store()
    with store.transaction():
        row = store._fetch_one(
            sa.select(_d.revision_no, _d.status, _d.doc_review_status).where(_d.doc_id == doc_id))
        if row is None or (row.get("doc_review_status") or ""):
            return None
        status = get_doc_review_rule("", CARD_REVIEW_SUBMIT_ACTION) or "pending_review"
        fields = {"doc_review_status": status, "updated_at": now_iso()}
        rule = get_doc_rule(str(row.get("status") or ""), CARD_REVIEW_SUBMIT_ACTION)
        if rule is not None:
            fields["status"] = rule.next_state                      # draft -> open, as an inbox submission
        if not db_documents.update(doc_id, fields):
            return None
        revision = int(row.get("revision_no") or 0)
        db_events.insert_event(doc_id, CARD_REVIEW_SUBMITTED_EVENT, note=json.dumps({
            "actor": "system", "actor_kind": "system", "requested_by": requested_by, "revision_no": revision},
            ensure_ascii=False))
    _log.info("card review: %s submitted by the system (revision %s)", doc_id, revision)
    if answer_issues and requested_by and _answer_unanswered_issues(doc_id, revision, requested_by):
        return "rejected"
    return status


def _answer_unanswered_issues(doc_id: str, revision: int, issuer: str) -> bool:
    """The latest review of ``doc_id``'s current ``revision`` answered ``issues`` and no rejection was made of it: make
    it now (``submit_for_card_review``). True when the document is rejected by it."""
    from flowgate.workspace.document.repository import document_reviews as db_reviews  # noqa: PLC0415
    from flowgate.ai.invoke.engine import review as v01_review  # noqa: PLC0415 — AI stack on use
    from flowgate.flow.workflow.pipeline.service import parse_rejection_history  # noqa: PLC0415

    try:
        latest = db_reviews.get_latest_by_doc(doc_id)
    except Exception:  # noqa: BLE001 — no review read: the loop reviews the document
        _log.warning("card review: latest review of %s unreadable", doc_id, exc_info=True)
        return False
    doc = document_row(doc_id) or {}
    # a review row records its round revision (``document_review_rounds.round_revision``), the revision for any document
    # but a test card's scenario anchor
    if (not latest or str(latest.get("verdict") or "").lower() != "issues"
            or int(latest.get("revision_no") or 0) != review_rounds.round_revision({**doc, "revision_no": revision})):
        return False
    try:
        from flowgate.flow.graph.engine.nodes.ai_node_starter import api_base_url  # noqa: PLC0415
        base_url = api_base_url()
    except Exception:  # noqa: BLE001 — the reason's review link is relative then
        base_url = None
    slot = {"doc_id": doc_id, "revision_no": int(revision), "review_status": doc.get("doc_review_status") or "",
            "rejection_history": parse_rejection_history(doc.get("rejection_history"))}
    if slot["review_status"] != "pending_review" or v01_review._review_already_rejected(latest, slot, base_url):
        return False

    def reject() -> bool:
        result = v01_review._auto_reject(slot, latest, {"issued_to": issuer, "api_base_url": base_url})
        if not result.get("ok"):
            raise _RejectionRefused(str(result.get("detail") or result.get("stop_code") or "refused"))
        return True

    try:
        return bool(isolated(reject, CARD_REVIEW_ANSWER_SAVEPOINT))
    except Exception as exc:  # noqa: BLE001 — the document stays pending_review: the loop reviews it again
        _log.info("card review: issues of %s r%s not turned into a rejection: %s", doc_id, revision, exc)
        return False


def start_review_loop(project_id: Optional[str], flow_id: str, doc_id: str, issued_to: str,
                      loop: dict, basis_note: Callable[[Optional[str]], str],
                      node_key: Optional[str] = None, graph_exec_id: Optional[str] = None,
                      attempt_id: Optional[str] = None, failure: Optional[dict] = None) -> Optional[dict]:
    """Start the v0.1 document review loop on ``doc_id`` as the AI invoke route starts it (single
    run, ``action_scope`` review, its stage-aware issuer: a review token, an edit token for a
    rework hop). A refusal is logged and the result left to a person (returns None).

    Every review hop's mention -- the first one, a retry's reissue and the review after a rework all
    come from this issuer -- opens with ``basis_note(the document's last rejection)``: the review
    basis the card chose, said with the last rejection as it is when the hop is issued. The engine
    adds its own one-line criteria name only when it switches stages, never to the first hop.

    every hop, review and rework, also carries the memos of the card ``node_key`` turned
    on for AI reading (``card_memo_hooks``), read when the hop is issued.

    ``attempt_id`` — the attempt of the node's run whose end starts the loop — must still be
    the one the document's node is worked on by (``execution.request_loop`` refuses and records otherwise).

    (L-2, E-13): ``failure`` (an assigned review's caller) is told why a start that returns
    None failed — ``{"cause": "start_refused:<the admission's code>"}`` for an admission refusal, else
    ``{"cause": "start_failed"}``. a run_in_progress refusal of an execution another launcher
    owns instead reports ``{"duplicate_start": True}``: its assignment awaits that owner's verdict. The return value
    stays None in each case (no other AI is asked)."""
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.flow.card.identity import card_memo_hooks
    from flowgate.ai.prompt import invoke_mention as invoke_mention_service  # noqa: PLC0415
    from flowgate.flow.workflow.decision import service as workflow_decision_service  # noqa: PLC0415
    from flowgate.flow.graph.engine.nodes.ai_node_starter import api_base_url  # noqa: PLC0415

    # The review of a one-stage TEST card's report reads the scenario it was run from with it
    scenario = one_stage_scenario(flow_id, node_key, attempt_id, document_row(doc_id))
    refs = [scenario["doc_id"]] if scenario else None

    def _issue(ai_run_id: Optional[str] = None) -> dict:
        if _issue.loop_stage == ai_invoke_service.REWORK_HOP_KIND:
            from flowgate.flow.card.settings import test_cycle  # noqa: PLC0415
            broken = None if loop.get("answer_rework") else test_cycle.broken_return(document_row(doc_id))
            issued = invoke_mention_service.issue_rework_request(
                doc_id=doc_id, issued_to=issued_to, api_base_url=api_base_url(issued_to), locale=LOCALE,
                ai_run_id=ai_run_id, reject_reason=broken)
            from flowgate.flow.graph.ports import graph_execution_hooks
            live = ai_invoke_service.get_run_record(ai_run_id) if ai_run_id else None
            graph_execution_hooks.call("map_token", (live or {}).get("graph_exec_id") or graph_exec_id, issued["token_id"])
            mention = card_memo_hooks.prepend_memo_section(issued.get("mention") or "", flow_id, node_key=node_key)
            if loop.get("answer_rework") and mention and last_rejection(doc_id) is None:
                # the writer's rework that takes its questions' answers (no review rejected it yet)
                mention = invoke_mention_service.prepend_messages_section(mention, [ANSWER_REWORK_NOTE], LOCALE)
            return {**issued, "mention": mention}
        issued = workflow_decision_service.request_review(
            doc_id=doc_id, issued_to=issued_to, api_base_url=api_base_url(issued_to), ref_doc_ids=refs, locale=LOCALE,
            ai_run_id=ai_run_id, loop_start=_issue.loop_start)
        from flowgate.flow.graph.ports import graph_execution_hooks
        live = ai_invoke_service.get_run_record(ai_run_id) if ai_run_id else None
        graph_execution_hooks.call("map_token", (live or {}).get("graph_exec_id") or graph_exec_id, issued["token_id"])
        mention = issued.get("mention") or ""
        if mention:
            mention = card_memo_hooks.prepend_memo_section(mention, flow_id, node_key=node_key)
            mention = invoke_mention_service.prepend_messages_section(
                mention, [basis_note(last_rejection(doc_id))], LOCALE)
        return {"raw_token": issued["token"], "token_id": issued["token_id"],
                "scratch_dir": issued["scratch_dir"], "mention": mention}

    _issue.loop_stage = None                    # the loop sets the stage of its next hop here
    _issue.loop_start = None                    # and where it started from here
    from flowgate.flow.graph.run.execution import service as execution
    try:
        submit_for_card_review(doc_id, issued_to)          # the card's review, never a refusal
        graph_exec_id = execution.request_loop(project_id, flow_id, doc_id, issued_to, loop,
                                                basis_note(last_rejection(doc_id)), node_key, graph_exec_id,
                                                attempt_id=attempt_id)
        carried = execution.request_origin(graph_exec_id)     # (P-1): the run memory's origin
        extra = {"invocation_origin": carried["invocation_origin"]} if carried.get("invocation_origin") else {}
        return ai_invoke_service.start_run(**extra,
            graph_exec_id=graph_exec_id,
            project_id=project_id or "", module=_module_of(flow_id), group_id=flow_id, doc_ref=doc_id,
            action_scope="review", mode="single", continuation_target_seq=None, continuation_review_mode=False,
            continuation_instruction_mode=None, continuation_locale=None, issued_to=issued_to,
            api_base_url=api_base_url(issued_to), mention_builder=lambda _raw, _scratch: None, issue_builder=_issue,
            document_review_loop=dict(loop),
        )
    except Exception as exc:  # noqa: BLE001 -- the result stays in review for a person
        from flowgate.ai.roles.invocations import duplicate_start  # noqa: PLC0415

        # Same code + ledger judgment as the role journal. Admission has released the refused
        # launcher's claim; an owner here is the other start, whose verdict still belongs to the assignment.
        if duplicate_start(exc, graph_exec_id):
            if failure is not None:
                failure["duplicate_start"] = True
            _log.info("card review loop duplicate start flow=%s doc=%s exec=%s", flow_id, doc_id, graph_exec_id)
            return None
        if failure is not None:
            failure["cause"] = node_dispatch._start_failure(exc)
            info = node_dispatch._start_failure_info(exc)      # its safe detail too
            if info:
                failure["detail"] = info
        execution.start_failed(graph_exec_id, exc)
        _log.warning("card review loop start failed flow=%s doc=%s", flow_id, doc_id, exc_info=True)
        return None


AUTHOR_AI = "ai"                        # ``stage_assignment.AI``: the submission's author kind of an AI's result


def completion_cause(verdict: Optional[dict], author: Optional[str], automation: bool) -> str:
    """The completion's cause: ``ai_review_passed`` when the current revision's latest
    review passed it; otherwise from the submission's author kind (the review assignment's ``author``) —
    ``no_review_submitted`` for an AI's result, ``human_submitted`` for a person's. Only when the author kind is not known
    does the authority stand in for it (``AUTOMATION``: an AI card's result). The authority is never read as the author:
    a person's result approved under the system's authority is still a person's submission."""
    from flowgate.flow.card.completion import completion  # noqa: PLC0415

    if verdict is not None:
        return completion.AI_REVIEW_PASSED
    if author is not None:
        return completion.NO_REVIEW_SUBMITTED if author == AUTHOR_AI else completion.HUMAN_SUBMITTED
    return completion.NO_REVIEW_SUBMITTED if automation else completion.HUMAN_SUBMITTED


def approve(flow_id: str, doc_id: str, actor_user_id: str, authority: Optional[str] = None, *,
            node_key: Optional[str] = None, attempt_id: Optional[str] = None, mark: Optional[dict] = None,
            expected_revision: Optional[int] = None, cause: Optional[str] = None, author: Optional[str] = None,
            expected_round: Optional[int] = None):
    """The automatic completion of the node whose result in review is ``doc_id``: the v0.2
    completion record (``flowgate.flow.card.completion``) — the only source of the node's done — written with the document's
    status display (``approved``, by the system) in one transaction, then applied in the Flow guard (the node done, its
    attempt ended, the next cards opened). True when complete (the record applied, or recorded for the reconciliation /
    a code node's merge); any refusal is logged, its reason recorded (B-1, ``record_approval_wait``) and the result left
    as it is (False). A record that is not live — superseded by a newer verdict or revoked by a Time Machine rewind — is
    no completion (False).

    No v0.1 approval is taken: no ``transition_document_review``, no TR approval hook
    (``tr_commit_service.on_document_approved``: a code result's one commit is its attempt's result commit), no Graph
    contact (``after_review_decided``) and no person recorded as an approver. Before the record the document passes the
    read-only gates the v0.1 approval asked (a readable body, a TSR's test gate). A TS (the admission of its test run)
    and a TR2 (its source change) have an effect of their own: the v0.2 completion runs it itself
    (``card_completion.own_effects``), with the record in the effect's own transaction (TS) or its finalize hook (TR2),
    and writes a lost record again when the effect was made before (the recovery path of a retry or a restart).

    ``cause`` (``ai_review_passed`` / ``no_review_submitted`` / ``human_submitted``): when None, ``completion_cause``
    (a passing review of the current revision, else the submission's ``author`` kind — ``ai`` / ``person`` from the
    review assignment — else the authority). The actor: the provider the review actually ran on, the system, or the
    person who wrote the submission (``card_completion`` reads the author from the submission's own records). The
    record's ``requested_by`` is the Graph run's issuer (its ``started_by``) — not ``actor_user_id``, which is the
    authority's principal (a person card's token recipient may be its assignee). A repeated call (a review pass told
    twice, a retried job) finds the record its key already has and changes nothing.

    - Authority: ``authority`` ``AUTOMATION`` (an AI card's result, the earlier change the earlier implementation B-4, Q #511 o3 — the earlier implementation
      revision): the server's automatic approval authority (``AUTOMATION_APPROVE_PERMISSIONS``), never the issuer's
      permissions; an empty issuer approves nothing (``issuer_missing``) and the system's authority is recorded beside
      the completion. None (a person's work plan result, 0083 WP-4): the run issuer's own permissions, resolved as the
      approve button resolves them; without ``document.approve`` nothing is attempted (``issuer_lacks_approve``).
    - Revision: the document's revision as read here (``expected_revision``). the earlier change the earlier implementation (K-6):
      ``expected_revision`` — the revision a review passed (an assigned review's) — is the revision completed, or none:
      the completion write checks it in its own transaction before and after the write (``pinned``; a TS's in its
      effect's transaction, a TR2's in its apply). A document whose revision moved meanwhile is not completed and
      nothing is recorded: ``REVISION_MOVED`` (the caller hands the newer submission to its own review).
    - Review round: ``expected_round`` (``document_review_rounds.round_revision``: the revision plus the change number
      of the test card scenario the document anchors) is pinned the same way, before and in the write's transaction. A
      scenario anchor keeps its revision while its scenario changes, so a scenario changed since the reviewed round is
      ``REVISION_MOVED``. None pins the revision alone. The passing review is the latest one of the current round.
    """
    from flowgate.workspace.document.repository import documents as db_documents  # noqa: PLC0415
    from flowgate.account.identity.repository import users as db_users  # noqa: PLC0415
    from flowgate.flow.workflow.pipeline.routes import _get_user_permissions  # noqa: PLC0415
    from flowgate.flow.card.completion import completion, own_effects  # noqa: PLC0415 — the v0.2 completion service
    from flowgate.flow.card.completion import run_records as completion_records  # noqa: PLC0415

    automation = authority == AUTOMATION
    if automation:
        if not actor_user_id:
            _log.info("card approval left to a person flow=%s doc=%s: no run issuer", flow_id, doc_id)
            record_approval_wait(flow_id, node_key, doc_id, ISSUER_MISSING, attempt_id=attempt_id, mark=mark)
            return False
        permissions = set(AUTOMATION_APPROVE_PERMISSIONS)
    else:
        actor = db_users.get_by_id(actor_user_id) or {"user_id": actor_user_id, "is_admin": 0}
        permissions = _get_user_permissions(actor)
        if APPROVE_PERMISSION not in permissions:
            _log.info("card approval left to a person flow=%s doc=%s: the issuer lacks %s",
                      flow_id, doc_id, APPROVE_PERMISSION)
            record_approval_wait(flow_id, node_key, doc_id, ISSUER_LACKS_APPROVE, attempt_id=attempt_id)
            return False
    doc = db_documents.get_by_id(doc_id) or {}
    revision = int(doc.get("revision_no") or 0)
    if expected_revision is not None and int(expected_revision) != revision:
        _log.info("card approval not made flow=%s doc=%s: revision %s moved to %s", flow_id, doc_id,
                  expected_revision, revision)
        return REVISION_MOVED
    round_revision = review_rounds.round_revision(doc)
    if expected_round is not None and int(expected_round) != round_revision:
        _log.info("card approval not made flow=%s doc=%s: review round %s moved to %s", flow_id, doc_id,
                  expected_round, round_revision)
        return REVISION_MOVED
    own_effect = own_effects.has_effect(doc)
    found = completion.target_of(flow_id, doc_id, node_key)
    if found is None:
        done = [r for r in completion.repository.of_document(flow_id, doc_id) if r["status"] in completion.LIVE]
        if done:
            return True                         # its completion is recorded already (a repeated pass, a retried job)
        if own_effect:                          # no node takes it: the document's own effect alone, by the system
            return _effect_alone(flow_id, doc_id, doc, actor_user_id, permissions, revision, node_key, attempt_id, mark)
        _log.info("card completion not made flow=%s doc=%s: no node in review has it as its result", flow_id, doc_id)
        return False
    active = found["attempt_id"]
    if attempt_id and active and attempt_id != active:
        _log.info("card completion not made flow=%s doc=%s: attempt %s is not the node's active %s", flow_id, doc_id,
                  attempt_id, active)
        return False
    try:
        completion_gates(doc)
    except Exception:  # noqa: BLE001 — the document does not pass the gates the approval asked
        _log.warning("card completion refused flow=%s doc=%s", flow_id, doc_id, exc_info=True)
        record_approval_wait(flow_id, found["node_key"], doc_id, APPROVAL_REFUSED, attempt_id=attempt_id, mark=mark)
        return False
    verdict = completion.passing_verdict(doc_id, round_revision)
    cause = cause or completion_cause(verdict, author, automation)
    writer = completion_records.submission_author(doc) if cause == completion.HUMAN_SUBMITTED else None
    actor_kind, actor_id = completion.actor_of(cause, verdict, writer)
    fields = dict(cause=cause, actor_kind=actor_kind, actor_id=actor_id,
                  requested_by=completion.requested_by_of(found["run"]),
                  verdict_id=(verdict or {}).get("id"), revision_no=revision)
    run_id, key = found["run"]["run_id"], found["node_key"]
    scenario = _scenario_to_approve(flow_id, key, active, doc)

    def write():
        written, created = completion.record(flow_id, run_id, key, active, doc_id, **fields)
        if created and written["status"] in completion.LIVE:
            show_approved(doc_id, revision, written)
            if scenario:
                show_scenario_approved(scenario, doc_id, written)
        return written

    try:
        if own_effect:
            own_effects.run(doc, flow_id=flow_id, issuer=actor_user_id, permissions=permissions, revision=revision,
                            write=write)
        rec = pinned(doc_id, revision, write, expected_round)   # the effect's record read back, or written now
    except (RevisionMoved, own_effects.EffectRevisionMoved):
        _log.info("card completion not made flow=%s doc=%s: revision %s moved", flow_id, doc_id, revision)
        return REVISION_MOVED
    except Exception:  # noqa: BLE001 — nothing recorded: the result stays in review
        _log.warning("card completion not recorded flow=%s doc=%s", flow_id, doc_id, exc_info=True)
        record_approval_wait(flow_id, key, doc_id, APPROVAL_REFUSED, attempt_id=attempt_id, mark=mark)
        return False
    if rec["status"] not in completion.LIVE:
        _log.info("card completion not made flow=%s doc=%s: its record %s is %s (%s)", flow_id, doc_id,
                  rec["completion_id"], rec["status"], rec.get("status_reason"))
        return False
    if automation:
        record_approval_authority(flow_id, key, doc_id, actor_user_id, attempt_id=attempt_id)
    try:
        status = completion.apply(flow_id, rec["completion_id"])
    except Exception:  # noqa: BLE001 — ① committed: the next reconciliation applies the record (② again)
        _log.warning("card completion recorded, not applied yet flow=%s doc=%s completion=%s", flow_id, doc_id,
                     rec["completion_id"], exc_info=True)
        return True
    if status not in completion.LIVE:
        _log.info("card completion not made flow=%s doc=%s: its record %s turned %s", flow_id, doc_id,
                  rec["completion_id"], status)
        return False
    return True


COMPLETION_EVENT = "card_completion_recorded"


def completion_gates(doc: dict) -> None:
    """The read-only gates the v0.1 approval asked before approving: a readable, non-blank body and a TSR's test gate;
    raises when the document does not pass. the v0.2 completion's own judgement
    (``card_completion.gates``)."""
    from flowgate.flow.card.completion import gates  # noqa: PLC0415

    gates.require_gates(doc, LOCALE)


def show_approved(doc_id: str, revision: int, record: Optional[dict]) -> None:
    """The document's status display, written by the v0.2 completion as the system (inside its transaction): review status
    ``approved`` for the completed revision (nothing when it reads approved already), and a document event naming the
    completion (cause, actor, issuer) — or, with no ``record`` (a TS / TR2 that no node takes), its own effect."""
    from flowgate.flow.workflow.repository import events as db_events  # noqa: PLC0415
    from flowgate.infra.db.connection import now_iso  # noqa: PLC0415

    store = get_store()
    store._execute_affected(
        sa.update(tables.documents)
        .where(_d.doc_id == doc_id, _d.revision_no == int(revision),
               sa.func.coalesce(_d.doc_review_status, "").not_in(("approved", "wf_done")))
        .values(doc_review_status="approved", updated_at=now_iso()))
    rec = record or {}
    db_events.insert_event(doc_id, COMPLETION_EVENT, note=json.dumps({
        "completion_id": rec.get("completion_id"), "cause": rec.get("cause"), "actor": SYSTEM_AUTHORITY,
        "actor_kind": rec.get("actor_kind") or SYSTEM_AUTHORITY, "actor_id": rec.get("actor_id"),
        "requested_by": rec.get("requested_by"), "revision_no": revision}, ensure_ascii=False))


SCENARIO_CASCADE_EVENT = "card_scenario_approved_with_report"


def _scenario_to_approve(flow_id: str, node_key: str, attempt_id: Optional[str], report: dict) -> Optional[dict]:
    """The one-stage scenario (``one_stage_scenario``) the report's completion records approved with it — not
    approved yet and passing the gates a person's approval of it asks (``decisions._targets``) — else None."""
    from flowgate.flow.card.completion import gates  # noqa: PLC0415

    scenario = one_stage_scenario(flow_id, node_key, attempt_id, report)
    if not scenario or scenario.get("doc_review_status") in ("approved", "wf_done"):
        return None
    try:
        gates.require_body(scenario)
        gates.require_test_gate(scenario)
    except Exception:  # noqa: BLE001 — the report is completed alone; the scenario keeps its state
        _log.warning("one-stage scenario not approved with its report flow=%s doc=%s", flow_id, scenario["doc_id"],
                     exc_info=True)
        return None
    return scenario


def show_scenario_approved(scenario: dict, report_id: str, record: dict) -> None:
    """Inside the report's completion transaction, its one-stage scenario's status display — ``approved`` for
    the revision that was run (nothing when it reads approved already or its revision moved) — and a document event
    naming the report and its completion. No TS effect runs: the scenario was run already."""
    from flowgate.flow.workflow.repository import events as db_events  # noqa: PLC0415
    from flowgate.infra.db.connection import now_iso  # noqa: PLC0415

    revision = int(scenario.get("revision_no") or 0)
    changed = get_store()._execute_affected(
        sa.update(tables.documents)
        .where(_d.doc_id == scenario["doc_id"], _d.revision_no == revision,
               sa.func.coalesce(_d.doc_review_status, "").not_in(("approved", "wf_done")))
        .values(doc_review_status="approved", rejection_reason=None, updated_at=now_iso()))
    if not changed:
        return
    db_events.insert_event(scenario["doc_id"], SCENARIO_CASCADE_EVENT, note=json.dumps({
        "cascade_from": report_id, "completion_id": record.get("completion_id"), "cause": record.get("cause"),
        "actor": SYSTEM_AUTHORITY, "actor_kind": record.get("actor_kind") or SYSTEM_AUTHORITY,
        "actor_id": record.get("actor_id"), "requested_by": record.get("requested_by"), "revision_no": revision},
        ensure_ascii=False))


def _effect_alone(flow_id, doc_id, doc, actor_user_id, permissions, revision, node_key, attempt_id, mark):
    """A TS / TR2 that no node takes: its own effect alone, run by the system with the status display (no record, no
    v0.1 transition): True, False (refused, its reason recorded) or ``REVISION_MOVED``."""
    from flowgate.flow.card.completion import own_effects  # noqa: PLC0415

    try:
        completion_gates(doc)
        own_effects.run(doc, flow_id=flow_id, issuer=actor_user_id, permissions=permissions, revision=revision,
                        write=lambda: show_approved(doc_id, revision, None))
    except own_effects.EffectRevisionMoved:
        _log.info("card approval not made flow=%s doc=%s: revision %s moved", flow_id, doc_id, revision)
        return REVISION_MOVED
    except Exception:  # noqa: BLE001 — the result stays as it is
        _log.warning("card approval refused flow=%s doc=%s", flow_id, doc_id, exc_info=True)
        record_approval_wait(flow_id, node_key, doc_id, APPROVAL_REFUSED, attempt_id=attempt_id, mark=mark)
        return False
    return True


class RevisionMoved(RuntimeError):
    """``pinned``: the document's revision is not the expected one (its transaction is rolled back)."""


def pinned(doc_id: str, revision: int, write, round_revision: Optional[int] = None):
    """(K-6, L-2): ``write`` (an approval's transition) in one transaction with the
    document's revision checked before and after it — an edit committed before the write's end rolls the write back
    (``RevisionMoved``); one committed after it is a later edit of an approved document. The TR2 approval checks its
    own ``expected_revision``. ``round_revision`` (``document_review_rounds.round_revision``) is checked the same way
    when given: a change of the scenario the document anchors moves it."""
    store = get_store()

    def moved() -> bool:
        row = store._fetch_one(sa.select(_d.revision_no).where(_d.doc_id == doc_id))
        if row is None or int(row["revision_no"] or 0) != int(revision):
            return True
        return round_revision is not None and review_rounds.round_revision(document_row(doc_id)) != int(round_revision)

    with store.transaction():
        if moved():
            raise RevisionMoved(doc_id)
        result = write()
        if moved():
            raise RevisionMoved(doc_id)
        return result


# ── why an automatic approval was not made ──

def _run_event(flow_id: str, cause: str, reason: str, extra: dict) -> None:
    """A run status event of the Flow's active run with the status unchanged, told by ``cause`` (as ``fencing.record``):
    no node event, no SSE. Inside the caller's transaction when there is one, else in its own Flow guard. Added only —
    never raises, and a failed record changes nothing of the step it tells."""
    from flowgate.infra.db.connection import in_transaction  # noqa: PLC0415
    from flowgate.flow.graph.engine.run import events as run_events  # noqa: PLC0415

    def write() -> None:
        run_row = run_store.active_run(flow_id)
        if run_row is None:
            return
        seq = int(run_row["last_event_seq"]) + 1
        payload = {"flow_id": flow_id, "run_id": run_row["run_id"], "revision_no": run_row.get("revision_no"),
                   "event_seq": seq, "from": run_row["status"], "to": run_row["status"], "cause": cause,
                   "reason": reason, **extra}
        run_store.append_event(run_row["run_id"], seq, run_events.RUN_STATUS, payload, node_key=None,
                               from_status=run_row["status"], to_status=run_row["status"], cause=cause,
                               result_doc_id=None, canvas_state=None, actor_user_id=None, reason=reason)

    try:
        if in_transaction():
            write()
        else:
            with_flow_guard(flow_id, write)
    except Exception:  # noqa: BLE001
        _log.warning("card approval record not written flow=%s cause=%s reason=%s", flow_id, cause, reason,
                     exc_info=True)


def _node_key_of(flow_id: str, node_key: Optional[str], doc_id: Optional[str]) -> Optional[str]:
    """``node_key``, else the node of the Flow's active run whose result is ``doc_id``."""
    if node_key or not doc_id or not run_store.available():
        return node_key
    run_row = run_store.active_run(flow_id)
    row = run_store.node_run_by_result(run_row["run_id"], doc_id) if run_row else None
    return row["node_key"] if row else None


def record_approval_wait(flow_id: str, node_key: Optional[str], doc_id: Optional[str], reason: str, *,
                         attempt_id: Optional[str] = None, stage: str = "result", mark: Optional[dict] = None) -> None:
    """B-1: why the automatic approval of the node's ``doc_id`` (its result, or its instruction: ``stage``) was not made,
    added to the Flow's active run. Nothing when the document is no node's of that run. an
    assigned attempt's B-1 also carries its submission mark (``mark``, P-1 §7.1)."""
    key = _node_key_of(flow_id, node_key, doc_id)
    if not key or not doc_id:
        return
    extra = {"node_key": key, "doc_id": doc_id, "attempt_id": attempt_id, "stage": stage}
    if mark:
        extra["submission_mark"] = dict(mark)
    _run_event(flow_id, APPROVAL_WAIT_CAUSE, reason, extra)


def record_approval_authority(flow_id: str, node_key: Optional[str], doc_id: str, issuer: str, *,
                              attempt_id: Optional[str] = None, stage: str = "result") -> None:
    """B-4: the automatic approval of the node's ``doc_id`` was made under the system's authority, for ``issuer`` (the
    approval record's actor)."""
    key = _node_key_of(flow_id, node_key, doc_id)
    if not key:
        return
    _run_event(flow_id, APPROVAL_AUTHORITY_CAUSE, SYSTEM_AUTHORITY,
               {"node_key": key, "doc_id": doc_id, "attempt_id": attempt_id, "stage": stage,
                "auto_approval_authority": SYSTEM_AUTHORITY, "issuer": issuer})


def approval_waits(run_id: str, node_key: str, doc_id: Optional[str], attempt_id: Optional[str] = None) -> list[str]:
    """B-1 reasons recorded on the run for the node's ``doc_id``, oldest first — of ``attempt_id`` (a reason recorded for
    another attempt of the node is not this one's; one recorded with no attempt counts)."""
    from flowgate.flow.graph.engine.run import events as run_events  # noqa: PLC0415

    if not doc_id or not run_store.available():
        return []
    found = []
    for row in run_store._all(
            sa.select(_ev.payload_json)
            .where(_ev.run_id == run_id, _ev.event_type == run_events.RUN_STATUS, _ev.cause == APPROVAL_WAIT_CAUSE)
            .order_by(_ev.event_seq)):
        try:
            data = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("node_key") != node_key or data.get("doc_id") != doc_id:
            continue
        if attempt_id and data.get("attempt_id") and data["attempt_id"] != attempt_id:
            continue
        if isinstance(data.get("reason"), str) and data["reason"]:
            found.append(data["reason"])
    return found


def stage_document(row: dict) -> Optional[str]:
    """(T-2 rework): the document the node run ``row`` waits on now — its instruction while it is
    open in its instruction stage, else its result (the B-1 of either is recorded with that document)."""
    if row.get("status") == OPEN_NODE_STATUS and row.get("stage") == "instruction":
        return row.get("instruction_doc_id")
    return row.get("result_doc_id")


def approval_wait_reason(flow_id: str, row: dict) -> Optional[str]:
    """B-2: the latest B-1 reason of the node run ``row``'s current document (its current attempt), or None.
    (T-2 rework): the document of its current stage (``stage_document``) — its instruction while
    it is open in its instruction stage, else its result."""
    doc_id = stage_document(row)
    if not doc_id or not row.get("run_id"):
        return None
    reasons = approval_waits(row["run_id"], row["node_key"], doc_id, run_store.active_attempt_id(row["run_id"], row["node_key"]))
    return reasons[-1] if reasons else None


def record_submission_wait(flow_id: str, node_key: str, doc_id: str, reason: str, mark: dict, *,
                           attempt_id: Optional[str], stage: str = "result") -> None:
    """B-1 of an assigned attempt: the reason with its submission mark (P-1 §7.1, DB-1 §2.9)."""
    _run_event(flow_id, APPROVAL_WAIT_CAUSE, reason,
               {"node_key": node_key, "doc_id": doc_id, "attempt_id": attempt_id, "stage": stage,
                "submission_mark": dict(mark)})


def approval_wait_rows(run_id: str, node_key: str, attempt_id: Optional[str] = None) -> list[dict]:
    """The B-1 payloads of the node in the run, oldest first (of ``attempt_id`` and those with no attempt)."""
    from flowgate.flow.graph.engine.run import events as run_events  # noqa: PLC0415

    out = []
    for row in run_store._all(
            sa.select(_ev.payload_json)
            .where(_ev.run_id == run_id, _ev.event_type == run_events.RUN_STATUS, _ev.cause == APPROVAL_WAIT_CAUSE)
            .order_by(_ev.event_seq)):
        try:
            data = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("node_key") != node_key:
            continue
        if attempt_id and data.get("attempt_id") and data["attempt_id"] != attempt_id:
            continue
        out.append(data)
    return out
