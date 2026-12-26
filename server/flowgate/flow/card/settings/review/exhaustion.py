"""Review exhaustion policy and durable approval evidence.

Keep the loop's non-pass intact. Use the existing automatic approval path, pin its
revision across retries, and record the exception separately from a review pass.
A test card that goes on with broken cases left (``broken``) is approved on the same evidence, which names them,
whatever its review ended on.
"""
from __future__ import annotations

import json
import logging

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.card.intervention import reasons
from flowgate.flow.card.settings import fields, repository
from flowgate.flow.card.settings.runtime import flow_access, run_reads, run_steps
from flowgate.workspace.document.repository import document_review_rounds as review_rounds

_log = logging.getLogger(__name__)
_ev = tables.graph_run_events.c

EXHAUSTED = "review_count_exhausted"
DECIDED = "review_exhaustion_approval_requested"
APPROVED = "approved_after_review_exhausted"


def has_next_card(flow_id, node_key):
    """A card that is not discarded comes after ``node_key`` in the definition the Flow's run follows."""
    from flowgate.flow.graph.run import discard, release  # noqa: PLC0415

    run = run_reads.active_run(flow_id)
    return run is not None and bool(release.downstream(flow_id, run, node_key) - discard.discarded(flow_id))


def _left_broken(loop):
    """The loop's scenario has broken cases; None when they cannot be read."""
    if not loop.get("doc_ref"):
        return False
    from flowgate.flow.card.settings import test_cycle  # noqa: PLC0415
    try:
        return bool(test_cycle.broken_cases(run_steps.document_row(loop["doc_ref"])))
    except Exception:  # noqa: BLE001
        _log.warning("broken cases not read doc=%s", loop["doc_ref"], exc_info=True)
        return None


def eligible(flow_id, node, loop, *, author="ai"):
    """A spent review count goes on: a test card with broken cases left when a card comes after it, whatever it is set
    to (``broken``; not when its cases cannot be read), any other card as it is set to."""
    if author != "ai" or loop.get("stop_reason") != EXHAUSTED:
        return False
    if loop.get("stop_detail") == "awaiting_author_revision":
        return False
    kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
    if kind == fields.TEST:
        left = _left_broken(loop)
        if left is not False:
            return left is True and has_next_card(flow_id, node["node_key"])
    # a test card's scenario is reworked by its execution AI as a work card's result is (``test_cycle``)
    # no stored value: the kind's own default (a test card stops, a work card goes on)
    if kind not in (fields.RUN, fields.TEST) or repository.values(flow_id, node["node_key"]).get(
            "after_review_exhausted", fields.after_exhausted_default(kind)) != "continue":
        return False
    # an unpassed test card is approved only to let the next card go on: the last one stops for a person
    return kind != fields.TEST or has_next_card(flow_id, node["node_key"])


def records(run_id, node_key, attempt_id, cause):
    from flowgate.infra.db.connection import get_store
    rows = get_store()._fetch_all(
        sa.select(_ev.payload_json).where(_ev.run_id == run_id, _ev.cause == cause)
        .order_by(_ev.event_seq)) or []
    found = []
    for row in rows:
        data = json.loads(row["payload_json"])
        if data.get("node_key") == node_key and data.get("attempt_id") == attempt_id:
            found.append(data)
    return found


def decision(run_id, key, attempt_id, stage, seq=None, loop_id=None):
    rows = records(run_id, key, attempt_id, DECIDED)
    return next((r for r in reversed(rows) if r.get("stage") == stage
                 and (seq is None or r.get("seq") == seq)
                 and (loop_id is None or r.get("loop_id") == loop_id)), None)


# The round recorded when the loop registered no verdict for a scenario anchor: no document is ever in it (a round is
# at least its revision), so the approval pinned to it is refused rather than made on a round no review judged.
NO_VERDICT_ROUND = -1


def remember(run_id, key, attempt_id, stage, loop, doc, seq=None, *, left_broken=None, round_no=None):
    """Caller holds the Flow guard. Never retarget a recorded decision to a newer revision.

    ``left_broken``: how many broken cases a test card goes on with (``broken``); ``round_no``: the round of a review
    that ended without registering a verdict.

    ``revision_no`` is the document's revision (the one the next cards are told); ``round_revision_no`` the review
    round the loop ended in (``document_review_rounds.decided_round``), which the approval pins as well. For a
    scenario anchor that is the round its last verdict row was registered under, not the scenario as it is when the
    decision is stored: a scenario changed after the last issues is a later round, and its approval is refused."""
    old = decision(run_id, key, attempt_id, stage, seq, loop.get("run_id"))
    if old:
        return old
    decided = round_no if round_no is not None else review_rounds.decided_round(doc, loop.get("run_id"))
    data = {"node_key": key, "attempt_id": attempt_id, "stage": stage, "seq": seq,
            "loop_id": loop.get("run_id"), "doc_id": doc["doc_id"],
            "revision_no": int(doc.get("revision_no") or 0),
            "round_revision_no": NO_VERDICT_ROUND if decided is None else decided,
            "review_count": loop.get("review_count"),
            "stop_reason": reasons.CASES_LEFT_BROKEN if left_broken else EXHAUSTED, "left_broken": left_broken}
    run_steps.append_run_event(run_id, DECIDED, data["stop_reason"], data)
    return data


def round_of(data):
    """The review round a decision was made in; None for a decision recorded without one (its revision alone)."""
    value = (data or {}).get("round_revision_no")
    return None if value is None else int(value)


def approved(flow_id, run_id, data):
    """Idempotent evidence, written only after the normal approval succeeded."""
    def write():
        rows = records(run_id, data["node_key"], data.get("attempt_id"), APPROVED)
        if any((r.get("stage"), r.get("seq"), r.get("loop_id")) ==
               (data.get("stage"), data.get("seq"), data.get("loop_id")) for r in rows):
            return
        run_steps.append_run_event(run_id, APPROVED, data.get("stop_reason") or EXHAUSTED,
                                {k: data.get(k) for k in ("node_key", "attempt_id", "stage", "seq", "loop_id",
                                                         "doc_id", "revision_no", "review_count", "stop_reason",
                                                         "left_broken")})
    flow_access.with_flow_guard(flow_id, write)


def wire(row, attempt_id):
    rows = records(row["run_id"], row["node_key"], attempt_id, APPROVED)
    return {"review_exhaustion_approval": ({k: rows[-1].get(k) for k in
            ("stage", "doc_id", "revision_no", "review_count", "stop_reason", "left_broken")} if rows else None)}


# the next card's AI is told which earlier cards came through without passing a review: the review count spent, or a
# test card with broken cases left (those still broken are named). Its own section of the prompt only: no document is
# changed, no state added.
_NOTICE = {
    "ko": ("앞 카드 검수 알림",
           "앞 카드 가운데 검수를 통과하지 못하고 넘어온 카드가 있습니다. 그 결과물을 그대로 믿지 말고 직접 확인한 뒤 "
           "작업하십시오.",
           "- {label}: 문서 {doc_id} {revision}판, 검수 {count}회 모두 미통과. 검수 횟수를 모두 써서 마지막 수정본이 "
           "검수 없이 승인됨",
           "- {label}: 불량 케이스 {n}개가 남은 채 승인됨(미검수 승인)"),
    "en": ("Earlier card review notice",
           "Some earlier cards came through without passing their review. Do not take their results as verified; check "
           "them yourself first.",
           "- {label}: document {doc_id} revision {revision}, not passed in {count} review(s). The review count ran out "
           "and the last revision was approved without a review",
           "- {label}: approved with {n} broken case(s) left (approved without passing review)"),
    "ja": ("前のカードの検収通知",
           "前のカードの中に検収を通過せずに進んだカードがあります。その成果物をそのまま信じず、自分で確認してから作業"
           "してください。",
           "- {label}: 文書 {doc_id} 第{revision}版、検収{count}回すべて不通過。検収回数を使い切り、最後の修正版が検収なしで"
           "承認",
           "- {label}: 不良ケース{n}件が残ったまま承認(未検収承認)"),
}


def _approved_on(run_id, node_key, attempt_id):
    """The decision the attempt's result was approved on, or None. The approval opens the next card and starts its AI
    before ``approved`` stores the evidence, so until then the live completion tells it (``test_cycle.approval_kind``).
    A person's approval, a passed review and an approval on the judged cases are none."""
    evidence = records(run_id, node_key, attempt_id, APPROVED)
    if evidence:
        return evidence[-1]
    from flowgate.flow.card.completion import repository as completions  # noqa: PLC0415
    from flowgate.flow.card.settings import test_cycle  # noqa: PLC0415
    for made in reversed(records(run_id, node_key, attempt_id, DECIDED)):
        done = completions.live(run_id, node_key, attempt_id, made["doc_id"])
        if done and test_cycle.approval_kind(
                done["cause"], run_id=run_id, node_key=node_key, attempt_id=attempt_id, doc_id=made["doc_id"],
                revision_no=made["revision_no"]) == "review_exhausted_continue":
            return made
    return None


def upstream(run_id, node_key):
    """The cards before ``node_key`` (every ancestor along the live edges of the run's revision, in stored order) whose
    current attempt was approved without a passed review: ``[{node_key, label, doc_id, revision_no, review_count,
    left_broken}]`` (``_approved_on``)."""
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415

    run = run_steps.run_by_id(run_id)
    if run is None:
        return []
    graph = run_steps.load_context(run).revision
    parents: dict = {}
    for edge in graph.live_edges():
        parents.setdefault(edge.target, []).append(edge.source)
    seen, stack = set(), list(parents.get(node_key, []))
    while stack:
        key = stack.pop()
        if key in seen or key == node_key:
            continue
        seen.add(key)
        stack.extend(parents.get(key, []))
    done = {r["node_key"] for r in run_store.node_runs(run_id) if r["status"] == "done"}
    attempts = run_store.current_attempts(run_id)
    found = []
    for node in graph.nodes:
        if node.key not in seen or node.key not in done:
            continue
        made = _approved_on(run_id, node.key, attempts.get(node.key))
        if made:
            found.append({"node_key": node.key, "label": node.label or node.key,
                          **{k: made.get(k) for k in ("doc_id", "revision_no", "review_count", "left_broken")}})
    return found


def _notice_line(found, line, broken_line):
    """One earlier card of the notice: a test card that went on with broken cases names those broken now, by their label
    and title (None: none is any more), any other card its document and its spent reviews."""
    if not found.get("left_broken"):
        return line.format(label=found["label"], doc_id=found.get("doc_id") or "-",
                           revision=found.get("revision_no") or "-", count=found.get("review_count") or "-")
    from flowgate.flow.card.settings import test_cycle  # noqa: PLC0415
    cases = test_cycle.broken_cases(run_steps.document_row(found["doc_id"]), measure=False)
    if not cases:
        return None
    return "\n".join([broken_line.format(label=found["label"], n=len(cases)),
                      *(f"  - {case['case_id']} {case['title']}".rstrip() for case in cases)])


def upstream_notice(job):
    """``card_settings_ports.upstream_notice``: the prompt section naming the earlier cards approved without a passed
    review (the review count spent, or broken cases left), or None (none, or the evidence could not be read: the AI
    starts as before)."""
    locale = job.get("locale") if job.get("locale") in _NOTICE else "ko"
    header, lead, line, broken_line = _NOTICE[locale]
    try:
        items = [_notice_line(found, line, broken_line) for found in upstream(job["run_id"], job["node_key"])]
    except Exception:  # noqa: BLE001 - a notice never blocks the card's AI start
        _log.warning("upstream exhaustion notice unreadable run=%s node=%s", job.get("run_id"), job.get("node_key"),
                     exc_info=True)
        return None
    items = [item for item in items if item]
    if not items:
        return None
    return f"## {header}\n---\n{lead}\n" + "\n".join(items)
