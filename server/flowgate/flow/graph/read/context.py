"""The card context read (``GET /api/v2/ai/flows/{flow_id}/context``), read-only.

One answer for "where is everything in this Flow": per card its place, neighbours, line, run state, discard state,
whether the chat AI could delete it, and the start of its requirement / instruction / report; for the Flow its card
area, direction and the places a next card could go. It re-reads the same projection as the canvas read
(``service._canvas_raw``) inside the same read snapshot: nothing is reconciled, placed, saved or deleted here.

Not decided here (other cards own them): how a new card is placed, the delete route.
The context includes: ``deletable`` (each card's delete answer, the same rule as the delete route) and the
Flow's ``direction`` and ``layout`` block (``card_tidy.judge`` / ``card_tidy.plan``, the same judgement and decision
as a chat placement). Both are judged on the definition those writes change (``edit_definition``: the draft, else the
latest revision) and its drawn positions (``drawn_positions``), not on the viewed projection, so the answer here is
what a placement or a delete then does.

The read is one canvas: the main one, where a subflow is one card with ``cards`` / ``done`` / ``state``, or the inside of
the subflow card that is asked for. The basis is narrowed to the same canvas.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from flowgate.account.settings.repository import user_card_layout
from flowgate.flow.graph.model import auto_layout, card_layout, card_tidy, subflow
from flowgate.flow.graph.model.graph_model import SUBFLOW_FRAME_TYPES, SUBFLOW_NODE_TYPE, SUBFLOW_NODE_TYPES
from flowgate.flow.graph.read import deletable, summary
from flowgate.flow.graph.store import definition_store, layout_memory, layout_store
from flowgate.ai.prompt import display_names

log = logging.getLogger(__name__)

EXCERPT_CHARS = 400                      # the start of a document body, front matter left out
HORIZONTAL_STEP = card_layout.STEP_X               # 260: the next card to the right of the last one
VERTICAL_STEP = card_layout.STEP_Y                 # 160: the next card below
# The server does not know a card's drawn size; this is the box it already uses to keep auto-placed cards apart.
NOMINAL_SIZE = {"w": auto_layout.COLLISION_BOX_W, "h": auto_layout.COLLISION_BOX_H, "basis": "nominal"}
# ``saved``: a stored point, whoever put the card there (a person, a chat placement or a tidy)
POSITION_SOURCE = {"saved": "saved", "auto": "auto"}
DOCUMENT_KINDS = ("requirement", "instruction", "report")
NODE_RUN_FIELDS = ("status", "hold", "stage", "attempt_id", "node_running", "wait_reason", "integration_status")


def _num(value) -> float:
    number = float(value)
    return int(number) if number == int(number) else number


def _strip_front_matter(text: str) -> str:
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return "\n".join(lines[i + 1:])
    return text


def _excerpt(doc: Optional[dict]) -> tuple[Optional[str], bool]:
    """(start of the body, cut) or (None, False) when it cannot be read; one unreadable file never fails the read."""
    if not doc:
        return None, False
    from flowgate.infra.storage.body import body_read_state          # noqa: PLC0415 — storage only on use
    try:
        state, text = body_read_state(doc)
    except Exception:                                                 # noqa: BLE001 — a body read must not fail the context
        log.warning("context body read failed: %s", doc.get("doc_id"), exc_info=True)
        return None, False
    if state != "readable" or not isinstance(text, str):
        return None, False
    body = _strip_front_matter(text).strip()
    return body[:EXCERPT_CHARS], len(body) > EXCERPT_CHARS


def _document_entry(slot, line: dict, doc: Optional[dict], with_excerpt: bool) -> dict:
    excerpt, cut = _excerpt(doc) if with_excerpt else (None, False)
    return {"slot": slot, "doc_id": line.get("doc_id"), "doc_type": line.get("doc_type"),
            "title": line.get("title") or (doc or {}).get("title"),
            "status": line.get("status") or (doc or {}).get("status"),
            "doc_review_status": line.get("doc_review_status"),
            "has_body": bool(line.get("has_body")), "body_state": line.get("body_state"),
            "excerpt": excerpt, "excerpt_cut": cut}


def _documents(row: dict, docs_by_id: dict, allowed: set) -> dict:
    """``{"requirement", "instruction", "report"}`` entries (null when the card has none) and ``others``."""
    out: dict = {kind: None for kind in DOCUMENT_KINDS}
    out["others"] = []
    for line in row.get("card_documents") or []:
        doc_id = line.get("doc_id")
        if not doc_id or doc_id not in allowed:
            continue
        slot = line.get("slot")
        entry = _document_entry(slot, line, docs_by_id.get(doc_id), bool(line.get("has_body")))
        if slot in DOCUMENT_KINDS and out[slot] is None:
            out[slot] = entry
        else:
            out["others"].append(entry)
    shown = row.get("document") or {}
    if out["requirement"] is None and shown.get("doc_id") in allowed and str(row.get("doc_type") or "").upper() in deletable.ROOT_DOC_TYPES:
        # the requirement card of a Flow: the bound root document is the card's requirement
        doc = docs_by_id.get(shown["doc_id"])
        out["requirement"] = _document_entry("requirement", {**shown, "has_body": True}, doc, True)
    return out


def _discarded(flow_id: str) -> dict:
    """``{node_key: reason | None}`` of the Flow's discarded cards; empty when it cannot be read."""
    try:
        from flowgate.flow.graph.run import discard           # noqa: PLC0415 — the run package imports the read side
        return {key: discard.state_of(flow_id, key)["discard_reason"] for key in discard.discarded(flow_id)}
    except Exception:                                                 # noqa: BLE001 — a missing setting store is not a failure
        log.warning("context discard read failed: %s", flow_id, exc_info=True)
        return {}


def _held(flow_id: str) -> frozenset:
    """The Flow's held (paused) cards; empty when it cannot be read."""
    try:
        from flowgate.flow.graph.run import hold              # noqa: PLC0415 — the run package imports the read side
        return frozenset(hold.held(flow_id))
    except Exception:                                                 # noqa: BLE001 — a missing setting store is not a failure
        log.warning("context hold read failed: %s", flow_id, exc_info=True)
        return frozenset()


def _history(flow_id: str, node_key: Optional[str] = None) -> dict:
    """``deletable.progress_history`` of the whole Flow (one card with ``node_key``); empty when it cannot be read."""
    try:
        return deletable.progress_history(flow_id, node_key)
    except Exception:                                                 # noqa: BLE001 — logged, the run tables answer the rest
        log.warning("context progress history read failed: %s", flow_id, exc_info=True)
        return {}


def _node_run(row: Optional[dict]) -> Optional[dict]:
    if not row:
        return None
    return {k: row[k] for k in NODE_RUN_FIELDS if k in row and (row[k] is None or isinstance(row[k], (str, int, float, bool)))}


def edit_definition(flow_id: str) -> tuple[dict, int]:
    """(the definition a chat placement and a chat card delete change, its draft version): the draft, else the latest
    revision as version 0."""
    draft = definition_store.draft(flow_id)
    if draft is not None:
        return draft, int(draft["draft_version"])
    latest_no = definition_store.latest_revision_no(flow_id)
    latest = definition_store.revision(flow_id, latest_no) if latest_no else None
    return latest or {"nodes": [], "edges": []}, 0


def drawn_positions(flow_id: str, record: dict) -> dict:
    """Where the definition's cards are drawn now (saved, else auto positions as the Canvas draws them, each card on
    its line's row: the line numbers ``canvas._drawn_lines`` gives the Canvas)."""
    from flowgate.flow.graph.engine import line_service              # noqa: PLC0415 — as the chat placement read it
    saved = layout_store.positions(flow_id)
    if any(n["node_type"] in SUBFLOW_NODE_TYPES for n in record.get("nodes", [])):
        # a card of another canvas may stand on the same spot: it is no neighbour of these cards
        keys = {n["node_key"] for n in record["nodes"]}
        saved = {key: at for key, at in saved.items() if key in keys}
    return card_layout.drawn_positions(record.get("nodes", []), record.get("edges", []), saved,
                                       definition_store.latest_revision_no(flow_id) is not None,
                                       line_service.lines_of(flow_id, record).line_of)


def _basis(flow_id: str, canvas: Optional[tuple] = None) -> Optional[tuple[list, dict]]:
    """``(arrows, drawn points)`` of ``edit_definition``, the placement's and the delete's basis; None when it cannot
    be read (logged). ``canvas``: ``(subflow_key,)`` keeps the cards of one canvas (None in it: the main one)."""
    try:
        record, _version = edit_definition(flow_id)
        if canvas is not None and subflow.membership(record.get("nodes", [])):
            keys = subflow.canvas_keys(record["nodes"], canvas[0])
            record = {"nodes": [n for n in record["nodes"] if n["node_key"] in keys],
                      "edges": [e for e in record["edges"] if e["source"] in keys and e["target"] in keys]}
        return list(record.get("edges", [])), drawn_positions(flow_id, record)
    except Exception:                                                 # noqa: BLE001 — one unreadable store never fails the read
        log.warning("context placement basis read failed: %s", flow_id, exc_info=True)
        return None


def _judged(cards: list[dict], edges: list[dict]) -> tuple[card_tidy.Judgement, list, dict]:
    """The tidy judgement of the viewed cards (``card_tidy.judge``), with the arrows and points it judged: only the
    ``direction`` when ``_basis`` cannot be read."""
    at = {c["node_key"]: (float(c["position"]["x"]), float(c["position"]["y"]))
          for c in cards if c["origin_kind"] == "graph"}
    pairs = [(e["source"], e["target"]) for e in edges]
    return card_tidy.judge(pairs, at), pairs, at


def _layout(flow_id: str, user_id: Optional[str], judged: card_tidy.Judgement, pairs: list, at: dict,
            wraps: bool = True) -> Optional[dict]:
    """The ``layout`` block: the tidy judgement (``tidy``, its
    ``direction``, the ``wrap`` shape z / rieul a tidy Flow already wraps in, ``lane``, ``gap``, ``reasons``), the
    account's ``preference``, and ``next``: what a placement without ``layout`` fields would do (``card_tidy.plan``,
    as the placement decides it). ``preference_required``: such a placement is refused with 409
    ``layout_preference_required`` (``next`` null). ``last_tidy``: whether the Flow has a tidy to put back
    (``layout_memory.last_tidy``). Null when the stored layout memory or the placement's basis
    (``_basis``) cannot be read. ``wraps`` False: the inside of a subflow, where no line wraps."""
    try:
        stored = user_card_layout.get(user_id) if user_id else None
        preference = stored if stored in card_layout.PREFERENCES else None
        planned = card_tidy.plan(judged, preference, linked=card_tidy.linked(pairs, at),
                                 samples=lambda: layout_memory.samples(user_id),
                                 width=lambda: layout_memory.width(user_id),
                                 fallback=None if user_id else card_layout.HORIZONTAL, wraps=wraps)
        last_tidy = layout_memory.last_tidy(flow_id)
    except Exception:                                                 # noqa: BLE001 — one unreadable store never fails the read
        log.warning("context layout read failed", exc_info=True)
        return None
    return {
        **judged.as_dict(),
        "preference": preference,
        "preference_required": planned is None,
        "next": None if planned is None else {
            "direction": planned["direction"], "tidy_first": planned["tidy"], "step": planned["step"],
            "wrap": planned["wrap"], "lane": planned["lane"], "auto": planned["auto"]},
        "last_tidy": last_tidy,
        "wrap_default": card_tidy.DEFAULT_WRAP,
        "wrap_shapes": list(card_tidy.WRAP_SHAPES),
    }


def _bbox(nodes: list[dict]) -> Optional[dict]:
    if not nodes:
        return None
    x0 = min(n["position"]["x"] for n in nodes)
    y0 = min(n["position"]["y"] for n in nodes)
    x1 = max(n["position"]["x"] + n["size"]["w"] for n in nodes)
    y1 = max(n["position"]["y"] + n["size"]["h"] for n in nodes)
    return {"x": x0, "y": y0, "w": _num(x1 - x0), "h": _num(y1 - y0), "right": x1, "bottom": y1}


def _free(x: float, y: float, nodes: list[dict]) -> bool:
    """No card within the box the auto layout keeps apart (``auto_layout._Placer._collides``)."""
    return not any(abs(n["position"]["x"] - x) < auto_layout.COLLISION_BOX_W
                   and abs(n["position"]["y"] - y) < auto_layout.COLLISION_BOX_H for n in nodes)


def _slots(nodes: list[dict], direction: Optional[str], box: Optional[dict]) -> list[dict]:
    """Where a next card could go, as candidates only (the layout planner decides the placement): after each last card of
    a line, along the Flow's direction (to the right for ``horizontal`` / none), and a new line under the
    area. ``free`` says no card stands there now."""
    out: list[dict] = []
    vertical = direction == "vertical"
    for node in nodes:
        if node["next"] or node["discarded"] or node["origin_kind"] != "graph":
            continue
        x, y = node["position"]["x"], node["position"]["y"]
        x, y = (x, y + VERTICAL_STEP) if vertical else (x + HORIZONTAL_STEP, y)
        out.append({"after": node["node_key"], "x": x, "y": y, "free": _free(x, y, nodes)})
    if box is not None:
        out.append({"after": None, "x": box["x"], "y": box["bottom"] + VERTICAL_STEP - auto_layout.COLLISION_BOX_H,
                    "free": True, "note": "new line under the card area"})
    return out


def _is_subflow(row: dict) -> bool:
    return (row.get("graph_node") or {}).get("node_type") == SUBFLOW_NODE_TYPE


def _judge(row: dict, discarded: dict, held: frozenset, history: dict, before=(), after=()) -> dict:
    """The rule of the delete route (``deletable.judge``) on the facts of this read snapshot."""
    graph_node, run, key = row["graph_node"], row.get("node_run"), row["node_key"]
    return deletable.judge(
        doc_type=row.get("doc_type"), root_bound=bool(graph_node.get("root_bound")),
        status=run.get("status") if run else None, held=key in held, discarded=key in discarded,
        history=history.get(key, ()),
        written_slots=[line.get("slot") for line in row.get("card_documents") or [] if line.get("has_body")],
        before=before, after=after, node_type=graph_node.get("node_type"))


def _rows_inside(flow_id: str, every_row: list) -> dict[str, list]:
    """``{subflow_key: [row]}`` of the cards inside each subflow card, without its start and end card, as the definition
    a delete changes has them (``edit_definition``). ``every_row``: the cards of every canvas."""
    members = subflow.membership(edit_definition(flow_id)[0].get("nodes", []))
    out: dict[str, list] = {}
    for row in every_row:
        if row["node_key"] in members and (row.get("graph_node") or {}).get("node_type") not in SUBFLOW_FRAME_TYPES:
            out.setdefault(members[row["node_key"]], []).append(row)
    return out


def card_entry(row: dict, docs_by_id: dict, allowed: set, discarded: dict, held: frozenset, history: dict,
               neighbours: Optional[tuple[dict, dict, list]], with_documents: bool = True,
               inside: Optional[list] = None) -> dict:
    """One card of the context read. ``neighbours``: ``(prev, next, link_edges)``; None (a card worker's own card)
    makes no neighbour key and judges no arrows, so no other card's node_key is computed. ``with_documents`` False
    reads no document body (``documents`` None). ``inside``: the rows of the cards inside a subflow card."""
    key = row["node_key"]
    graph_node = row.get("graph_node") or {}
    position = row.get("position") or {"x": 0, "y": 0, "source": "auto"}
    run = row.get("node_run")
    is_discarded = key in discarded
    documents = _documents(row, docs_by_id, allowed) if with_documents else None
    if inside is not None:
        judged = deletable.judge_subflow({
            inner["node_key"]: _judge(inner, discarded, held, history)["reasons"] for inner in inside})
    elif graph_node:
        before, after = deletable.neighbours(neighbours[2], key) if neighbours is not None else ([], [])
        judged = _judge(row, discarded, held, history, before, after)
    else:
        judged = {"deletable": False, "refusal_code": None, "reasons": ["not_graph_card"], "candidates": []}
    card_ref = row.get("card_ref")
    entry = {
        "node_key": key,
        "card_ref": card_ref,
        "card_name": display_names.card_name(card_ref, row.get("title")),
        "title": row.get("title"),
        "doc_type": row.get("display_doc_type") or row.get("doc_type"),
        "kind": row.get("kind"),
        "node_type": graph_node.get("node_type"),
        "origin_kind": "graph" if graph_node else "document",
        "position": {"x": _num(position["x"]), "y": _num(position["y"]),
                     "source": POSITION_SOURCE.get(position.get("source"), "auto")},
        "size": dict(NOMINAL_SIZE),
    }
    if neighbours is not None:
        prev, nxt = neighbours[0], neighbours[1]
        entry["prev"] = prev.get(key, [])
        entry["next"] = nxt.get(key, [])
    entry["line"] = row.get("line")
    if neighbours is not None:
        entry["is_branch"] = len(nxt.get(key, [])) > 1
        entry["is_merge"] = len(prev.get(key, [])) > 1
        entry["join_card_needed"] = bool(row.get("join_card_needed"))
    entry.update({
        "state": row.get("state"),
        **{name: row[name] for name in ("cards", "done") if name in row},       # a subflow card's progress
        "node_run": _node_run(run),
        "discarded": is_discarded,
        "discard_reason": discarded.get(key),
        "deletable": judged["deletable"],
        "delete_refusal": None if judged["deletable"] else {
            "code": judged["refusal_code"], "reasons": judged["reasons"],
            **{name: judged[name] for name in ("candidates", "cards") if judged.get(name)}},
        "documents": documents,
    })
    return entry


def detail(scope, snap, allowed: set, raw: dict, row: dict) -> dict:
    """``card_entry`` of one card for the card detail read. A card worker (``scope.node_key``) gets no neighbours."""
    flow_id = scope.flow_id
    key = row["node_key"]
    neighbours = None
    if not scope.node_key:
        execution = [e for e in raw["edges"] if e.get("edge_class") == "execution"]
        keys = {n["node_key"] for n in raw["nodes"]}
        prev = [e["source"] for e in execution if e.get("target") == key and e.get("source") in keys]
        nxt = [e["target"] for e in execution if e.get("source") == key and e.get("target") in keys]
        basis = _basis(flow_id)
        neighbours = ({key: prev}, {key: nxt}, basis[0] if basis is not None else execution)
    inside = _rows_inside(flow_id, raw["nodes"]).get(key, []) if _is_subflow(row) and not scope.node_key else None
    return card_entry(row, snap.docs_by_id, allowed, _discarded(flow_id), _held(flow_id),
                      _history(flow_id, key if inside is None else None), neighbours, inside=inside)


def _summary(card: dict) -> dict:
    """A summarized card of the context read (``summary.is_summary``): its name, state and place on the lines."""
    return {"node_key": card["node_key"], "card_ref": card["card_ref"], "card_name": card["card_name"],
            "state": card["state"], "prev": card["prev"], "next": card["next"], "line": card["line"],
            "deletable": False, "summary": True}


def build(scope, group: dict, snap, allowed: set, raw: dict, meta: dict, every_row: Callable[[], list]) -> dict:
    """``every_row()``: the cards of every canvas in the same snapshot; read only when a subflow card is drawn."""
    flow_id = scope.flow_id
    discarded = _discarded(flow_id)
    held = _held(flow_id)
    history = _history(flow_id)
    basis = _basis(flow_id, ((raw.get("subflow") or {}).get("node_key"),))
    docs_by_id = snap.docs_by_id
    execution = [e for e in raw["edges"] if e.get("edge_class") == "execution"]
    keys = {n["node_key"] for n in raw["nodes"]}
    prev: dict[str, list] = {k: [] for k in keys}
    nxt: dict[str, list] = {k: [] for k in keys}
    for edge in execution:
        if edge.get("source") in keys and edge.get("target") in keys:
            nxt[edge["source"]].append(edge["target"])
            prev[edge["target"]].append(edge["source"])
    # the arrows the delete joins around a card (its definition's), else the viewed ones
    link_edges = basis[0] if basis is not None else execution
    summarized = {row["node_key"] for row in raw["nodes"] if summary.is_summary(row, raw.get("run"), discarded, held)}
    inside = _rows_inside(flow_id, every_row()) if any(_is_subflow(row) for row in raw["nodes"]) else {}
    cards = [card_entry(row, docs_by_id, allowed, discarded, held, history, (prev, nxt, link_edges),
                        with_documents=row["node_key"] not in summarized,
                        inside=inside.get(row["node_key"], []) if _is_subflow(row) else None)
             for row in raw["nodes"]]
    box = _bbox(cards)
    edges = [e for e in execution if e.get("source") in keys and e.get("target") in keys]
    if basis is not None:
        # the definition and points the chat placement plans on: ``layout.next`` is what that placement does
        pairs = [(e["source"], e["target"]) for e in basis[0]]
        at = basis[1]
        tidy_judged = card_tidy.judge(pairs, at)
        layout = _layout(flow_id, scope.user_id, tidy_judged, pairs, at, wraps=not raw.get("subflow"))
    else:
        tidy_judged, layout = _judged(cards, edges)[0], None
    # the axis the arrows run along (tidy) or most of them do (not tidy); null with no arrow between drawn cards
    direction = tidy_judged.direction
    flow = {
        "card_count": len(cards),
        "bbox": box,
        "direction": direction,
        "new_card_slots": _slots(cards, direction, box),
        "layout": layout,
    }
    # only after the places above are computed: they read the full cards
    cards = [_summary(card) if card["node_key"] in summarized else card for card in cards]
    return {
        **meta,
        "flow_ref": raw.get("flow_ref"),
        "flow_name": display_names.flow_name(flow_id, group.get("title")),
        "naming": display_names.NAMING_RULE,
        "projection": raw["projection"],
        "view": raw["view"],
        "cards": cards,
        "edges": [{"edge_id": e.get("edge_id"), "source": e["source"], "target": e["target"],
                   "line_no": e.get("line_no"), "continues_line": bool(e.get("continues_line"))} for e in edges],
        "lines": raw.get("lines"),
        "flow": flow,
        "run": raw.get("run"),
        **({"subflow": raw["subflow"]} if raw.get("subflow") else {}),
    }

