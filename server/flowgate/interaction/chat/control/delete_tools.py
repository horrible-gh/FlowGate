"""the chat's card delete - ``DELETE /api/v2/chat/flows/{flow_id}/nodes/{node_key}`` removes a card nobody used.

It is the card menu's own delete: one whole-draft save without the card (``graph_service.write_draft``: ownership, run
lock, draft version, protected cards, card documents cleanup - empty documents go, a card number is never reused). The
person's menu delete is not touched.

Everything runs in ONE Flow guard transaction (``with_flow_guard``): the judgement that the card may be deleted (its
node run, hold, written lines, the run's status, the draft and its version), the arrows to join, the discard of a
running / paused Flow's card and the draft save are all read and written under that guard, so nothing can start the card
or change the Flow between the judgement and the save, and a save that fails rolls the discard (and the run settlement it
did) back with it. Only the best-effort kill of the card's AI runs (none for a card that never started), the starts
that settlement asks for and the canvas events are left for after the commit.

- Deletable / refused 409 ``chat_card_started``: the one rule ``flow.graph.read.deletable`` (shared with
  the context read's): a card that never went forward in ANY run of the Flow (``deletable.progress_history``), not
  held, with no written instruction / brief / scenario / report / plan line, not a start card (R / B). The facts are
  read here inside the guard (``started_reasons``) and judged there, so the context read and this delete answer the
  same reasons.
- Lines: every previous card is joined to every next card, except a pair that is already joined by another way. When
  both sides have several cards the card is not deleted (409 ``chat_card_delete_ambiguous``, the pairs as candidates;
  ``deletable.links_ambiguous``, the context read answers the same). The save does not take the join rule: deleting a
  join card where two lines meet joins both lines to the one card after it, which is not refused (422
  ``graph_join_card_required``) but left marked ``join_card_needed``, as a Flow drawn before the rule is.
- A running / paused Flow: in the same guard the card is discarded (``discard.change``) and then deleted (such a
  save may only drop discarded cards and their arrows). The arrows that join the cards before and after the card
  (A -> B -> C becomes A -> C) are such a save when each one only bypasses the discarded card: ``editing.discard_deletion``
  / ``discard_candidate`` take a new arrow only along a path of the run's execution revision that runs through the
  deleted discarded cards alone. Any other new arrow is still 409 ``graph_run_locked``, and a refusal rolls the discard
  back with the rest.
- Execute, edit and edit-once chats only; a reading-mode chat gets 403 ``chat_read_mode_forbidden`` (``discard_tools``).
- A card this answer (the chat's AI run) did not place needs the user's own words for it (``user_words`` in the body,
  found in a message of theirs in this chat), else 422 ``chat_delete_not_asked`` (``_require_asked``): a chat AI may
  take back what it just placed, never clear the user's cards away to make room.
- A subflow card goes through ``remove_subflow`` with every card inside. The one rule above judges each of those cards,
  and one that may not be deleted refuses it all. A running / paused Flow refuses it (409 ``graph_run_locked``): nothing
  is discarded for it. The answer says how many cards went with it (``removed_card_count``).
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.documents import repository as card_lines_store
from flowgate.flow.card.documents import slots as cs
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine import graph_service, subflow_edit
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.model import draft_request as dr
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.graph_model import SUBFLOW_NODE_TYPE
from flowgate.flow.graph.projection.flow_snapshot import registered_doc_types
from flowgate.flow.graph.read import deletable
from flowgate.flow.graph.run import discard, editing, hold
from flowgate.flow.graph.store import run_store

from flowgate.interaction.chat.control import asked, card_role_store, discard_tools, placement, service
from flowgate.interaction.chat.edge import card_guard

STARTED = deletable.REFUSAL_CODE
AMBIGUOUS = deletable.AMBIGUOUS_CODE
NOT_ASKED = "chat_delete_not_asked"
NOT_ASKED_NEXT = ("Keep the card: this answer did not place it. To make room for a new card, place the new card without x "
                  "and y and the server finds a free place. Only when the user asked in this chat to delete this card, "
                  "send the delete again with the body {\"user_words\": \"...\"}: those words copied from their message. Do "
                  "not discard the card instead.")


def _node_missing(flow_id: str, node_key: str) -> GraphApiError:
    return GraphApiError(404, "node_not_found", {"flow_id": flow_id, "node_key": node_key},
                         message="The card does not exist in this flow.")


def _node(flow_id: str, record: dict, node_key: str) -> dict:
    node = next((n for n in record.get("nodes", []) if n["node_key"] == node_key), None)
    if node is None:
        raise _node_missing(flow_id, node_key)
    return node


def _words(body: Any) -> Optional[str]:
    """``user_words`` of the delete's body (absent: None); anything else in it is 422."""
    if body is None:
        return None
    if not isinstance(body, dict):
        raise GraphApiError(422, "invalid_request", {"errors": [{"field": "body", "reason": "not_an_object"}]})
    errors = [{"field": name, "reason": "unknown_field"} for name in sorted(set(body) - {"user_words"})]
    if not isinstance(body.get("user_words", ""), str):
        errors.append({"field": "user_words", "reason": "not_a_string"})
    if errors:
        raise GraphApiError(422, "invalid_request", {"errors": errors})
    return body.get("user_words")


def _placed_now(caller, node_key: str) -> bool:
    """This very answer (its AI run) placed the card."""
    run_id = getattr(caller.scope, "ai_run_id", None)
    if not run_id or not card_role_store.available():
        return False
    row = card_role_store.placed(caller.group["group_id"], node_key)
    return row is not None and row.get("ai_run_id") == run_id


def _require_asked(caller, node_key: str, keys: Iterable[str], words: Optional[str]) -> None:
    """422 ``chat_delete_not_asked`` when a card of ``keys`` is not this answer's own and the user did not say ``words``."""
    others = [key for key in keys if not _placed_now(caller, key)]
    if others and not asked.said(caller.chat_doc_id, words):
        raise GraphApiError(422, NOT_ASKED, {"flow_id": caller.group["group_id"], "node_key": node_key,
                                             "node_keys": others, "next": NOT_ASKED_NEXT},
                            message="The user did not ask to delete this card.")


def started_reasons(flow_id: str, node: dict) -> list[str]:
    """Why this card may not be deleted (empty: it may): the stored facts read here, judged by ``deletable.judge``
    (the one rule, shared with the context read). ``change`` calls it inside the Flow guard, where the run, the hold
    and the card documents cannot change under it."""
    key = node["node_key"]
    row = service._run_rows(flow_id).get(key)
    written = []
    if card_lines_store.available():
        for slot in cs.card_slots(node.get("node_type"), node.get("doc_type")):
            if slot.slot not in deletable.BODY_SLOTS:
                continue
            line = card_lines.line_document(flow_id, key, slot.slot, node.get("node_type"), node.get("doc_type"))
            if line is not None and card_lines.has_body(line.get("document")):
                written.append(slot.slot)
    discarded = discard.repository.available() and key in discard.discarded(flow_id)
    return deletable.judge(doc_type=node.get("doc_type"), root_bound=bool(node.get("root_bound")),
                           status=row.get("status") if row is not None else None, held=key in hold.held(flow_id),
                           discarded=discarded, history=deletable.progress_history(flow_id, key).get(key, ()),
                           written_slots=written, node_type=node.get("node_type"))["reasons"]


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
    # the same rule the context read answers ``delete_refusal`` with (``deletable.links_ambiguous``)
    before, after = deletable.neighbours(edges, node_key)
    if deletable.links_ambiguous(before, after):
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
    members = subflow.membership(record.get("nodes", []))
    if node_key not in members:
        return {"draft_version": version, "nodes": nodes, "edges": edges}
    # a card inside a subflow: the save names that canvas and holds only its cards, the others stay as they are
    inside = subflow.canvas_keys(record["nodes"], members[node_key]) - {node_key}
    return {"draft_version": version, "canvas": members[node_key],
            "nodes": [n for n in nodes if n["node_key"] in inside],
            "edges": [e for e in edges if e["source"] in inside]}


def _discard_first(group: dict, node_key: str, user_id: Optional[str], out: dict) -> bool:
    """Inside the Flow guard: a running / paused Flow takes the delete only after the card is discarded.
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
    jobs: list = []
    _, to_kill = discard.change(flow_id, group.get("project_id"), node_key, True, None, user_id, jobs=jobs)
    out["kill"], out["jobs"] = to_kill, jobs
    return True


def remove_subflow(caller, node_key: str, locale: Optional[str] = None, words: Optional[str] = None) -> dict:
    """The subflow card ``node_key`` with every card inside (``subflow_edit.remove_subflow``), each of them judged by
    ``started_reasons`` in the same Flow guard. The start and end card are no cards of the chat's: they go with it and
    ``removed_card_count`` leaves them out."""
    discard_tools._writer(caller)
    group, flow_id = caller.group, caller.group["group_id"]
    gone: dict = {}

    def judge(record: dict, frame: subflow.Frame) -> None:
        inner = [n for n in record["nodes"] if n["node_key"] in set(frame.members) - {frame.start, frame.end}]
        judged = deletable.judge_subflow({n["node_key"]: started_reasons(flow_id, n) for n in inner})
        if not judged["deletable"]:
            raise GraphApiError(409, STARTED, {
                "flow_id": flow_id, "node_key": node_key, "node_keys": [c["node_key"] for c in judged["cards"]],
                "reasons": judged["reasons"], "cards": judged["cards"]},
                message="A card inside the subflow started or holds written documents: the subflow cannot be deleted.")
        _require_asked(caller, node_key, [frame.key, *(n["node_key"] for n in inner)], words)
        gone.update(label=_node(flow_id, record, frame.key).get("label"), removed_card_count=len(inner))

    with editing.acting_as(editing.AI):
        answer = subflow_edit.remove_subflow(group, caller.scope.user_id, None, node_key, None, locale, judge=judge)
    return {**answer, "node_key": node_key, "deleted": True, **gone}


def _is_subflow(flow_id: str, node_key: str) -> bool:
    return any(n["node_key"] == node_key and n["node_type"] == SUBFLOW_NODE_TYPE
               for n in service._definition(flow_id)[0].get("nodes", []))


def change(caller, node_key: str, locale: Optional[str] = None, body: Any = None) -> dict:
    """The delete route: the card ``node_key``, or a subflow card with the cards inside (``remove_subflow``).
    ``body``: ``user_words``, for a card this answer did not place."""
    discard_tools._writer(caller)
    words = _words(body)
    group, user_id = caller.group, caller.scope.user_id
    flow_id = group["group_id"]
    if _is_subflow(flow_id, node_key):          # a card never becomes one or stops being one
        return remove_subflow(caller, node_key, locale, words)
    if node_key not in discard.discarded(flow_id):
        card_guard.require_discard(caller.token, flow_id, node_key)
    registered = registered_doc_types(group.get("project_id"))
    out: dict = {}

    def save() -> dict:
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
        _require_asked(caller, node_key, [node_key], words)
        kept, new = plan_links(flow_id, node_key, record.get("edges", []))
        request = dr.parse_draft(_draft_body(record, version, node_key, kept, new))
        if request.errors or request.draft_version is None:
            raise GraphApiError(422, "chat_cards_draft_invalid", {"flow_id": flow_id,
                                                                  "errors": dr.sort_errors(request.errors)})
        discarded_here = _discard_first(group, node_key, user_id, out)
        # No join rule here: the only new arrows are the bypasses of the deleted card, so lines that met at a deleted
        # join card meet at the card after it (the Canvas marks it ``join_card_needed``) instead of refusing the delete.
        with editing.acting_as(editing.AI):
            saved = graph_service.write_draft(group, user_id, request, None, registered, locale, join_rule=False)
        key_map = saved.get("key_map") or {}
        return {"flow_id": flow_id, "node_key": node_key, "deleted": True, "label": node.get("label"),
                "discarded_first": discarded_here, "draft_version": saved.get("draft_version"),
                "removed_edge_count": len(record.get("edges", [])) - len(kept),
                "joined": [{"source": e["source"], "target": e["target"], "edge_id": key_map.get(e["client_key"])}
                           for e in new]}

    answer = with_flow_guard(flow_id, save)
    discard.kill(out.get("kill"))     # after the commit: the existing best-effort process kill, outside every guard
    run_service.run_jobs(out.get("jobs") or [])
    return answer
