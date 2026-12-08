"""F164-2: the card context read (``GET /api/v2/ai/flows/{flow_id}/context``), read-only.

One answer for "where is everything in this Flow": per card its place, neighbours, line, run state, discard state,
whether the chat AI could delete it, and the start of its requirement / instruction / report; for the Flow its card
area, direction and the places a next card could go. It re-reads the same projection as the canvas read
(``service._canvas_raw``) inside the same read snapshot: nothing is reconciled, placed, saved or deleted here.

Not decided here (other cards own them): how a new card is placed (F164-3, F164-4), the delete route (F164-5). The
``layout`` block is a place holder, null until F164-7 fills it from their results.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.flow.graph.model import auto_layout
from flowgate.flow.graph.read import deletable
from flowgate.ai.prompt import display_names

log = logging.getLogger(__name__)

EXCERPT_CHARS = 400                      # the start of a document body, front matter left out
HORIZONTAL_STEP = auto_layout.AUTO_X_STEP          # 260: the next card to the right of the last one
VERTICAL_STEP = 160                                # F164-1 R2: the next card below
AXIS_TOLERANCE = 24                                # F164-1 R3: a line off the axis by more than this is not straight
# The server does not know a card's drawn size; this is the box it already uses to keep auto-placed cards apart.
NOMINAL_SIZE = {"w": auto_layout.COLLISION_BOX_W, "h": auto_layout.COLLISION_BOX_H, "basis": "nominal"}
POSITION_SOURCE = {"saved": "human", "auto": "auto"}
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


def _node_run(row: Optional[dict]) -> Optional[dict]:
    if not row:
        return None
    return {k: row[k] for k in NODE_RUN_FIELDS if k in row and (row[k] is None or isinstance(row[k], (str, int, float, bool)))}


def _direction(nodes: list[dict], edges: list[dict]) -> Optional[str]:
    """``horizontal`` / ``vertical`` when every arrow runs along one axis (off it by at most 24), ``mixed`` otherwise,
    null with no arrow. What the drawing shows now, not a stored choice."""
    at = {n["node_key"]: n["position"] for n in nodes}
    flat = steep = True
    seen = False
    for edge in edges:
        a, b = at.get(edge["source"]), at.get(edge["target"])
        if a is None or b is None:
            continue
        seen = True
        flat = flat and abs(b["y"] - a["y"]) <= AXIS_TOLERANCE
        steep = steep and abs(b["x"] - a["x"]) <= AXIS_TOLERANCE
    if not seen:
        return None
    return "horizontal" if flat else ("vertical" if steep else "mixed")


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
    """Where a next card could go, as candidates only (F164-3 / F164-4 decide the placement): after each last card of
    a line, along the Flow's direction (to the right for ``horizontal`` / ``mixed`` / none), and a new line under the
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


def build(scope, group: dict, snap, allowed: set, raw: dict, meta: dict) -> dict:
    flow_id = scope.flow_id
    discarded = _discarded(flow_id)
    docs_by_id = snap.docs_by_id
    execution = [e for e in raw["edges"] if e.get("edge_class") == "execution"]
    keys = {n["node_key"] for n in raw["nodes"]}
    prev: dict[str, list] = {k: [] for k in keys}
    nxt: dict[str, list] = {k: [] for k in keys}
    for edge in execution:
        if edge.get("source") in keys and edge.get("target") in keys:
            nxt[edge["source"]].append(edge["target"])
            prev[edge["target"]].append(edge["source"])
    cards = []
    for row in raw["nodes"]:
        key = row["node_key"]
        graph_node = row.get("graph_node") or {}
        position = row.get("position") or {"x": 0, "y": 0, "source": "auto"}
        run = row.get("node_run")
        is_discarded = key in discarded
        documents = _documents(row, docs_by_id, allowed)
        if graph_node:
            judged = deletable.judge(doc_type=row.get("doc_type"), root_bound=bool(graph_node.get("root_bound")),
                                     node_run=run, discarded=is_discarded, lines=row.get("card_documents") or [])
        else:
            judged = {"deletable": False, "refusal_code": None, "reasons": ["not_graph_card"]}
        card_ref = row.get("card_ref")
        cards.append({
            "node_key": key,
            "card_ref": card_ref,
            "card_name": display_names.card_name(card_ref, row.get("title")),
            "title": row.get("title"),
            "doc_type": row.get("doc_type"),
            "kind": row.get("kind"),
            "node_type": graph_node.get("node_type"),
            "origin_kind": "graph" if graph_node else "document",
            "position": {"x": _num(position["x"]), "y": _num(position["y"]),
                         "source": POSITION_SOURCE.get(position.get("source"), "auto")},
            "size": dict(NOMINAL_SIZE),
            "prev": prev.get(key, []),
            "next": nxt.get(key, []),
            "line": row.get("line"),
            "is_branch": len(nxt.get(key, [])) > 1,
            "is_merge": len(prev.get(key, [])) > 1,
            "join_card_needed": bool(row.get("join_card_needed")),
            "state": row.get("state"),
            "node_run": _node_run(run),
            "discarded": is_discarded,
            "discard_reason": discarded.get(key),
            "deletable": judged["deletable"],
            "delete_refusal": None if judged["deletable"] else {"code": judged["refusal_code"],
                                                                "reasons": judged["reasons"]},
            "documents": documents,
        })
    box = _bbox(cards)
    direction = _direction(cards, execution)
    return {
        **meta,
        "flow_ref": raw.get("flow_ref"),
        "flow_name": display_names.flow_name(flow_id, group.get("title")),
        "naming": display_names.NAMING_RULE,
        "projection": raw["projection"],
        "view": raw["view"],
        "cards": cards,
        "edges": [{"edge_id": e.get("edge_id"), "source": e["source"], "target": e["target"],
                   "line_no": e.get("line_no"), "continues_line": bool(e.get("continues_line"))}
                  for e in execution if e.get("source") in keys and e.get("target") in keys],
        "lines": raw.get("lines"),
        "flow": {
            "card_count": len(cards),
            "bbox": box,
            "direction": direction,
            "new_card_slots": _slots(cards, direction, box),
            # F164-7 fills this from F164-3 / F164-4 (tidy judgement, wrap shape Z / ㄹ, the user's preference).
            "layout": None,
        },
        "run": raw.get("run"),
    }
