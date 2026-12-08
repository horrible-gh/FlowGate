"""F164-5: the chat's card delete - ``DELETE /api/v2/chat/flows/{flow_id}/nodes/{node_key}`` removes a card nobody used.

It is the card menu's own delete: one whole-draft save without the card (``graph_service.write_draft``: ownership, run
lock, draft version, protected cards, card documents cleanup - empty documents go, a card number is never reused). The
person's menu delete is not touched.

Everything runs in ONE Flow guard transaction (``with_flow_guard``): the judgement that the card may be deleted (its
node run, hold, written lines, the run's status, the draft and its version), the arrows to join, the discard of a
running / paused Flow's card and the draft save are all read and written under that guard, so nothing can start the card
or change the Flow between the judgement and the save, and a save that fails rolls the discard (and the run settlement it
did) back with it. Only the best-effort kill of the card's AI runs (none for a card that never started) and the
canvas events are left for after the commit.

- Deletable: a card that never went forward in ANY run of the Flow (no node run, or ``pending``, and no earlier node
  run, attempt or state-change event: ``progress_history``), not held, whose instruction / scenario / brief / report
  lines hold no written body. Not a start card (R / B).
- Refused 409 ``chat_card_started``: a card that started (open, review, done, rejected, ...), a card that started once
  and was put back to pending (a Stop, a cancelled discard, a take-back: its attempts stay), a held (paused) card,
  a discarded card that had started, a card with a written line, a requirement card.
- Lines: every previous card is joined to every next card, except a pair that is already joined by another way. When
  both sides have several cards the card is not deleted (409 ``chat_card_delete_ambiguous``, the pairs as candidates).
- A running / paused Flow: in the same guard the card is discarded (``discard.change``) and then deleted (F154-8: such a
  save may only drop discarded cards and their arrows). The arrows that join the cards before and after the card
  (A -> B -> C becomes A -> C) are such a save when each one only bypasses the discarded card: ``editing.discard_deletion``
  / ``discard_candidate`` take a new arrow only along a path of the run's execution revision that runs through the
  deleted discarded cards alone. Any other new arrow is still 409 ``graph_run_locked``, and a refusal rolls the discard
  back with the rest.
- Execute, edit and edit-once chats only; a reading-mode chat gets 403 ``chat_read_mode_forbidden`` (``discard_tools``).
"""
from __future__ import annotations

from typing import Optional

from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.documents import repository as card_lines_store
from flowgate.flow.card.documents import slots as cs
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine import graph_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import draft_request as dr
from flowgate.flow.graph.projection.flow_snapshot import registered_doc_types
from flowgate.flow.graph.run import discard, editing, hold
from flowgate.flow.graph.store import run_store

from flowgate.interaction.chat.control import discard_tools, placement, service

STARTED = "chat_card_started"
AMBIGUOUS = "chat_card_delete_ambiguous"
NEVER_STARTED = frozenset({"pending"})
BODY_SLOTS = (cs.INSTRUCTION, cs.BRIEF, cs.SCENARIO, cs.REPORT)


def _node_missing(flow_id: str, node_key: str) -> GraphApiError:
    return GraphApiError(404, "node_not_found", {"flow_id": flow_id, "node_key": node_key},
                         message="The card does not exist in this flow.")


def _node(flow_id: str, record: dict, node_key: str) -> dict:
    node = next((n for n in record.get("nodes", []) if n["node_key"] == node_key), None)
    if node is None:
        raise _node_missing(flow_id, node_key)
    return node


_HISTORY = (
    ("earlier_node_status", "SELECT n.status AS status FROM graph_node_runs n JOIN graph_runs r ON r.run_id = n.run_id "
                            "WHERE r.group_id = ? AND n.node_key = ? AND n.status <> 'pending' LIMIT 1"),
    ("attempt_history", "SELECT a.status AS status FROM graph_node_attempts a JOIN graph_runs r ON r.run_id = a.run_id "
                        "WHERE r.group_id = ? AND a.node_key = ? LIMIT 1"),
    ("event_history", "SELECT e.to_status AS status FROM graph_run_events e JOIN graph_runs r ON r.run_id = e.run_id "
                      "WHERE r.group_id = ? AND e.node_key = ? "
                      "AND (e.to_status <> 'pending' OR COALESCE(e.from_status, 'pending') <> 'pending') LIMIT 1"),
)


def progress_history(flow_id: str, node_key: str) -> list[str]:
    """Whether the card ever went forward in ANY run of the Flow, not only the current one (empty: never). The current
    node run says ``pending`` after a Stop, a Time Machine take-back or a cancelled discard (``release.release``) although
    the card was opened, worked on and had its attempt invalidated: its attempts, its earlier runs' node runs and its
    state-change events stay. A discard's own event (pending -> pending) is no progress."""
    if not run_store.available():
        return []
    reasons = []
    for reason, sql in _HISTORY:
        row = run_store._one(sql, [flow_id, node_key])
        if row is not None:
            reasons.append(f"{reason}:{row.get('status')}")
    return reasons


def started_reasons(flow_id: str, node: dict) -> list[str]:
    """Why this card may not be deleted (empty: it may). Judged on stored state only; ``change`` calls it inside the
    Flow guard, where the run, the hold and the card documents cannot change under it."""
    key = node["node_key"]
    reasons = []
    if str(node.get("doc_type") or "").upper() in service.ROOT_DOC_TYPES:
        reasons.append("requirement_card")
    row = service._run_rows(flow_id).get(key)
    if row is not None and row.get("status") not in NEVER_STARTED:
        reasons.append(f"node_status:{row.get('status')}")
    reasons += [r for r in progress_history(flow_id, key) if r not in reasons]
    if key in hold.held(flow_id):
        reasons.append("held")
    if card_lines_store.available():
        for slot in cs.card_slots(node.get("node_type"), node.get("doc_type")):
            if slot.slot not in BODY_SLOTS:
                continue
            line = card_lines.line_document(flow_id, key, slot.slot, node.get("node_type"), node.get("doc_type"))
            if line is not None and card_lines.has_body(line.get("document")):
                reasons.append(f"{slot.slot}_has_body")
    return reasons


def _reaches(edges: list, start: str, goal: str) -> bool:
    nexts: dict = {}
    for e in edges:
        nexts.setdefault(e["source"], set()).add(e["target"])
    seen, stack = set(), [start]
    while stack:
        key = stack.pop()
        if key == goal:
            return True
        if key not in seen:
            seen.add(key)
            stack.extend(nexts.get(key, ()))
    return False


def plan_links(flow_id: str, node_key: str, edges: list) -> tuple[list, list]:
    """``(kept arrows, new arrows)``: the arrows not touching the card, and the arrows that join each previous card to
    each next card unless it already reaches it another way. Several on both sides: refused with the pairs."""
    incoming = [e for e in edges if e["target"] == node_key]
    outgoing = [e for e in edges if e["source"] == node_key]
    kept = [e for e in edges if node_key not in (e["source"], e["target"])]
    before = list(dict.fromkeys(e["source"] for e in incoming))
    after = list(dict.fromkeys(e["target"] for e in outgoing))
    if len(before) > 1 and len(after) > 1:
        raise GraphApiError(409, AMBIGUOUS, {
            "flow_id": flow_id, "node_key": node_key, "before": before, "after": after,
            "candidates": [{"source": p, "target": s} for p in before for s in after]},
            message="The card has several cards before and after it: join them first, then delete it.")
    current, new = list(kept), []
    for p in before:
        for s in after:
            if _reaches(current, p, s):
                continue
            condition = (next((e.get("condition") for e in incoming if e["source"] == p and e.get("condition")), None)
                         or next((e.get("condition") for e in outgoing if e["target"] == s and e.get("condition")),
                                 None))
            edge = {"edge_id": None, "client_key": f"{placement.CLIENT_EDGE}{len(new)}", "source": p, "target": s,
                    "condition": condition}
            new.append(edge)
            current.append(edge)
    return kept, new


def _draft_body(record: dict, version: int, node_key: str, kept: list, new: list) -> dict:
    nodes = [placement._wire_node(n) for n in record.get("nodes", []) if n["node_key"] != node_key]
    edges = [{"edge_id": e["edge_id"], "client_key": None, "source": e["source"], "target": e["target"],
              "condition": e.get("condition")} for e in kept] + new
    return {"draft_version": version, "nodes": nodes, "edges": edges}


def _discard_first(group: dict, node_key: str, user_id: Optional[str], out: dict) -> bool:
    """Inside the Flow guard: a running / paused Flow takes the delete only after the card is discarded (F154-8).
    Answers whether this call discarded it. The discard is written in the caller's transaction (``discard.change``, the
    body of ``discard.write``), so a later refusal or failure of the save undoes it and the run settlement it did - the
    arrows that join the cards around the card are judged by that save too (``editing.discard_deletion`` takes the ones
    that only bypass the discarded card), so a refusal there leaves nothing discarded."""
    flow_id = group["group_id"]
    run = run_store.current_run(flow_id)
    if not run or run["status"] not in editing.DISCARD_DELETE:
        return False
    if not discard.repository.available():
        raise GraphApiError(409, "card_settings_unavailable", {"flow_id": flow_id},
                            message="Card settings are not available on this server yet.")
    if node_key in discard.discarded(flow_id):
        return False
    if discard.repository.card_node(flow_id, node_key) is None:
        raise _node_missing(flow_id, node_key)
    _, to_kill = discard.change(flow_id, group.get("project_id"), node_key, True, None, user_id)
    out["kill"] = to_kill
    return True


def change(caller, node_key: str, locale: Optional[str] = None) -> dict:
    discard_tools._writer(caller)
    group, user_id = caller.group, caller.scope.user_id
    flow_id = group["group_id"]
    registered = registered_doc_types(group.get("project_id"))
    out: dict = {}

    def body() -> dict:
        # One Flow guard transaction from the judgement to the save: the card, the run and the documents are read
        # again here, and the discard and the draft save commit together or not at all.
        graph_service.require_writable(flow_id)
        record, version = service._definition(flow_id)
        node = _node(flow_id, record, node_key)
        reasons = started_reasons(flow_id, node)
        if reasons:
            raise GraphApiError(409, STARTED, {"flow_id": flow_id, "node_key": node_key, "reasons": reasons},
                                message="The card started or holds written documents: it cannot be deleted. "
                                        "Discard it instead.")
        kept, new = plan_links(flow_id, node_key, record.get("edges", []))
        request = dr.parse_draft(_draft_body(record, version, node_key, kept, new))
        if request.errors or request.draft_version is None:
            raise GraphApiError(422, "chat_cards_draft_invalid", {"flow_id": flow_id,
                                                                  "errors": dr.sort_errors(request.errors)})
        discarded_here = _discard_first(group, node_key, user_id, out)
        with editing.acting_as(editing.AI):
            saved = graph_service.write_draft(group, user_id, request, None, registered, locale, join_rule=True)
        key_map = saved.get("key_map") or {}
        return {"flow_id": flow_id, "node_key": node_key, "deleted": True, "label": node.get("label"),
                "discarded_first": discarded_here, "draft_version": saved.get("draft_version"),
                "removed_edge_count": len(record.get("edges", [])) - len(kept),
                "joined": [{"source": e["source"], "target": e["target"], "edge_id": key_map.get(e["client_key"])}
                           for e in new]}

    answer = with_flow_guard(flow_id, body)
    discard.kill(out.get("kill"))     # after the commit: the existing best-effort process kill, outside every guard
    return answer
