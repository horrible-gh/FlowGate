"""Graph projection: draft / revision nodes on the Canvas (Graph row, the plan S1-3~S1-5).

- ``project_graph`` (ownership graph / conflict): the viewed definition's nodes and execution
  edges, every live document not bound to a Graph node as a free document node, and reference
  edges. The root-bound start node shows the bound root document (the live end of its supersede
  chain) as its result; that document's own node is absorbed, so reference edges touching it
  end at the Graph node. With a run (revision view) a node
  carries its ``node_run`` and run state, and its live result document is absorbed the same way.
- ``add_draft`` (unassigned): the documents projection plus the draft's nodes and edges.
- every Graph / draft node carries its card lines (``card_documents``); a node
  showing no document otherwise shows its first line's document (title and state stay the node's).
  The canvas service hands each view the lines of the kind that view gives the node (a retyped draft
  node and its confirmed revision each show their own; ``card_document_ports.card_view``).
  The documents a card line holds or held are never free document nodes, whether or not the card is in this
  view's definition (``hidden_doc_ids``: a card that ran and left the Graph, or a draft-only card a save removed,
  leaves no free card behind); only a root a card shows without having made it (R / B) is drawn on its own.
  Reference edges use the card that shows each line.
- a Custom card (``custom`` node) is titled with the name a person gave it (its
  label), also once a run bound a result document to it — that name is all that tells one apart.
- the earlier change T-B4b: every Graph / draft node carries its card's title
  state (``title_state``: title, source, version; version 0 without a row) and shows that title first; with
  none it keeps the rules above. The canvas service hands each view the Flow's states read in one statement.
- the root-bound start node also carries ``display_doc_type``, the type (R / B) of the root document it shows: an
  R↔B conversion changes the document, never the stored definition. ``doc_type`` stays the stored type, which a draft
  save sends back and the root binding is checked against.
- the earlier change T-B4d: the card's document (``card_document``) and the title it shows before its
  title state (``card_title_source``) are pure functions the AI naming judgement shares, so it reads a card exactly
  as it is drawn.
Pure over its inputs; positions are placed by the canvas service.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Optional

from flowgate.flow.graph.model import canvas_mapping as cm
from flowgate.flow.graph.model.graph_model import ROOT_DOC_TYPES, GraphNode, node_kind

from flowgate.flow.graph.projection.legacy_projector import Projection, doc_node, doc_order, document_block, reference_edges, supersedes_map

VIEW_ORIGIN = {"draft": "draft_node", "revision": "graph_node"}
EDGE_ORIGIN = {"draft": "draft", "revision": "graph"}
# The card line authors (card_documents ``author``) a node without a document shows first: a person's line,
# and an instruction its instruction AI or a person writes.
_WRITTEN_AUTHORS = ("human", "instruction_ai_or_human")
_TITLE_SOURCES = ("ai", "human")


@dataclass
class GraphView:
    mode: str                                         # "draft" | "revision"
    nodes: list[dict] = field(default_factory=list)   # definition store rows
    edges: list[dict] = field(default_factory=list)
    bound_node_key: Optional[str] = None              # root-bound start node, if any
    bound_doc_id: Optional[str] = None                # the bound root document (live end)
    node_runs: dict = field(default_factory=dict)     # node_key -> the plan ``node_run`` block
    card_docs: dict = field(default_factory=dict)     # node_key -> card lines of the node's kind in this view
    hidden_doc_ids: frozenset = frozenset()            # line documents (past too) but a shown root, plus this view's
    title_states: dict = field(default_factory=dict)  # node_key -> stored title state (0064 T-B4b)

    def __post_init__(self) -> None:
        # CardView supplies the documents every card line holds or held, in this definition or not (a root line
        # the card only shows excepted). Add the lines of nodes in this definition, already resolved to live documents
        # and filtered by the kind that this view shows.
        self.hidden_doc_ids = frozenset(self.hidden_doc_ids) | frozenset(
            line["doc_id"] for row in self.nodes for line in self.card_docs.get(row["node_key"], [])
            if line.get("doc_id")
        )


def to_graph_node(row: dict) -> GraphNode:
    return GraphNode(
        key=row["node_key"], node_type=row["node_type"], doc_type=row.get("doc_type"), label=row["label"],
        palette_item_id=row.get("palette_item_id"), assignee_kind=row.get("assignee_kind"),
        assignee_user_id=row.get("assignee_user_id"), assignee_provider_id=row.get("assignee_provider_id"),
        subflow_key=row.get("subflow_key"),
    )


def title_state_block(state: Optional[dict]) -> dict:
    """``title_state`` of a card: no row is version 0 with no title; the source ``none`` is null."""
    state = state or {}
    source = state.get("title_source")
    return {"title": state.get("title") or None, "title_source": source if source in _TITLE_SOURCES else None,
            "version": int(state.get("version") or 0)}


def card_document(view: GraphView, row: dict, by_id: dict) -> Optional[dict]:
    """2.5 ``card_document``: the document a card shows — the bound root (live end) of the root-bound node,
    else the node run's result while it is alive; None for neither."""
    bound = row["node_key"] == view.bound_node_key
    doc = by_id.get(view.bound_doc_id) if bound and view.bound_doc_id else None
    run = view.node_runs.get(row["node_key"])
    if run is not None and not bound and run.get("result_doc_id"):
        result = by_id.get(run["result_doc_id"])
        doc = result if result is not None and cm.is_alive(result, result.get("group_id")) else None
    return doc


def card_title_source(row: dict, document: Optional[dict]) -> tuple[str, Optional[str], Optional[str]]:
    """2.5 ``card_title_source``, the title before the card's title state: a Custom card's label, else its
    document's title, else its label -> ``(kind, text, doc_id)``, kind "label" or "document"."""
    if row.get("node_type") == "custom":
        return "label", row.get("label"), None
    if document and document.get("type_code") in ("TR", "TSR", "NR"):
        return "label", row.get("label"), None
    if document and document.get("title"):
        return "document", document["title"], document.get("doc_id")
    return "label", row.get("label"), None


def reported_document(lines: Optional[list], by_id: dict) -> Optional[dict]:
    """(NR): the written result a card's report line still shows — the live document of
    its first report line a run fills (author ``run``) whose body is written (``has_body``). A card a Time Machine rewind
    (or a Stop) put back to pending has no node run result any more, yet its report line keeps the earlier result: the
    card keeps that title instead of falling back to its palette label. The untouched empty draft a card makes on
    placement is not written, so a card never run still shows its label. Display only: the AI naming judgement keeps
    ``card_title_source`` over ``card_document``."""
    for line in lines or []:
        if line.get("slot") != "report" or line.get("author") != "run" or not line.get("has_body"):
            continue
        doc = by_id.get(line.get("doc_id"))
        if doc is not None and doc.get("title") and cm.is_alive(doc, doc.get("group_id")):
            return doc
    return None


def graph_node(row: dict, origin: str, ownership: str, document: Optional[dict], supersedes,
               root_bound: bool, lines: Optional[list] = None, line_doc: Optional[dict] = None,
               title_state: Optional[dict] = None, by_id: Optional[dict] = None) -> dict:
    node = to_graph_node(row)
    root_type = cm.normalize_type((document or {}).get("type_code")) if root_bound else ""
    display_doc_type = root_type if root_type in ROOT_DOC_TYPES else None
    state = title_state_block(title_state)
    titled = document if document is not None else reported_document(lines, by_id or {})
    shown = card_title_source(row, titled)[1]
    if row.get("node_type") != "custom" and titled and titled.get("type_code") in ("TR", "TSR", "NR"):
        instruction = next((by_id.get(line.get("doc_id")) for line in lines or []
                            if line.get("author") == "instruction_ai_or_human"
                            and (by_id or {}).get(line.get("doc_id"))), None)
        if instruction and instruction.get("title"):
            shown = instruction["title"]
    return {
        "node_key": node.key,
        "identity_source": "graph_node",
        "origin": origin,
        "kind": node_kind(replace(node, doc_type=display_doc_type or node.doc_type), cm.kind_for_type),
        "doc_type": node.doc_type,
        **({"display_doc_type": display_doc_type} if display_doc_type else {}),
        "title": state["title"] or shown,
        "state": (cm.document_state(document.get("doc_review_status"), document.get("type_code"))
                  if document else "draft"),
        "editable": cm.editable_for(ownership, origin),
        "document": document_block(document or line_doc, supersedes),
        "slot": None,
        "graph_node": {
            "node_type": node.node_type, "label": node.label, "palette_item_id": node.palette_item_id,
            "assignee": node.assignee(), "root_bound": root_bound,
        },
        "node_run": None,
        "card_documents": list(lines or []),
        "title_state": state,
    }


def first_line_document(lines: list, by_id: dict) -> Optional[dict]:
    """The document a node without one shows: its first line a person (or, for an instruction, the card's
    instruction AI or a person — the earlier change the earlier implementation) writes, else its first line."""
    filled = [line for line in lines or [] if line.get("doc_id") in by_id and line.get("slot") != "brief"]
    human = [line for line in filled if line.get("author") in _WRITTEN_AUTHORS]
    pick = (human or filled or [None])[0]
    return by_id.get(pick["doc_id"]) if pick else None


def _execution_edges(out: Projection, view: GraphView, editable: bool) -> None:
    keys = set(out.graph_nodes)
    for row in view.edges:
        out.graph_edges.append((row["source"], row["target"]))
        if row["source"] not in keys or row["target"] not in keys:
            continue                                   # a dangling draft edge is a validation issue
        out.edges.append({
            "edge_id": row["edge_id"], "edge_class": "execution", "origin": EDGE_ORIGIN[view.mode],
            "source": row["source"], "target": row["target"], "relation": None,
            "condition": row.get("condition"), "editable": editable,
        })


def _graph_nodes(out: Projection, view: GraphView, ownership: str, by_id: dict, supersedes,
                 drawn: dict, drawn_docs: list) -> None:
    origin = VIEW_ORIGIN[view.mode]
    for row in view.nodes:
        bound = row["node_key"] == view.bound_node_key
        doc = card_document(view, row, by_id)
        run = view.node_runs.get(row["node_key"])
        lines = view.card_docs.get(row["node_key"]) or []
        node = graph_node(row, origin, ownership, doc, supersedes, bound, lines,
                          None if doc is not None else first_line_document(lines, by_id),
                          view.title_states.get(row["node_key"]), by_id)
        if run is not None:
            node["node_run"] = run
            if not bound:
                node["state"] = cm.node_run_state(run.get("status"), run)
        out.nodes.append(node)
        out.graph_nodes.append(node["node_key"])
        if doc is not None:
            if doc["doc_id"] not in drawn:
                drawn_docs.append(doc)
            drawn[doc["doc_id"]] = node["node_key"]
        for line in lines:
            shown = by_id.get(line.get("doc_id"))
            if shown is not None and cm.is_alive(shown, shown.get("group_id")) and shown["doc_id"] not in drawn:
                drawn[shown["doc_id"]] = node["node_key"]
                drawn_docs.append(shown)


def project_graph(flow_id: str, ownership: str, documents: list[dict], view: GraphView,
                  lookup: Callable[[list[str]], dict[str, dict]] = lambda _ids: {}) -> Projection:
    by_id = {d["doc_id"]: d for d in documents if d.get("doc_id")}
    supersedes = supersedes_map(documents)
    out = Projection(projection="graph")
    drawn: dict[str, str] = {}
    drawn_docs: list[dict] = []
    if view.bound_doc_id and not cm.is_alive(by_id.get(view.bound_doc_id) or {}, flow_id):
        view.bound_doc_id = None                       # E-19: deleted root -> document null
    _graph_nodes(out, view, ownership, by_id, supersedes, drawn, drawn_docs)
    _execution_edges(out, view, cm.editable_for(ownership, VIEW_ORIGIN[view.mode])["structure"])
    for doc in sorted((d for d in documents if cm.is_alive(d, flow_id)), key=doc_order):
        if doc["doc_id"] in drawn or doc["doc_id"] in view.hidden_doc_ids:
            continue
        node = doc_node(doc, ownership, supersedes)
        out.nodes.append(node)
        out.free_docs.append(node["node_key"])
        drawn[doc["doc_id"]] = node["node_key"]
        drawn_docs.append(doc)
    reference_edges(out, flow_id, drawn, sorted(drawn_docs, key=doc_order), by_id, lookup)
    return out


def add_draft(proj: Projection, ownership: str, documents: list[dict], view: GraphView,
              lookup: Callable[[list[str]], dict[str, dict]] = lambda _ids: {}, *, flow_id: str = "") -> Projection:
    """Unassigned Flow: draft nodes and edges next to the document nodes."""
    supersedes = supersedes_map(documents)
    by_id = {d["doc_id"]: d for d in documents if d.get("doc_id") and cm.is_alive(d, d.get("group_id"))}
    drawn = {n["document"]["doc_id"]: n["node_key"] for n in proj.nodes if n.get("document")}
    drawn_docs = [by_id[doc_id] for doc_id in drawn if doc_id in by_id]
    _graph_nodes(proj, view, ownership, by_id, supersedes, drawn, drawn_docs)
    _execution_edges(proj, view, cm.editable_for(ownership, VIEW_ORIGIN[view.mode])["structure"])
    # The document projection ran before the draft existed. Rebuild its reference edges
    # with the complete drawn map, so hidden line documents point to their visible cards.
    proj.edges = [e for e in proj.edges if e["edge_class"] != "reference"]
    proj.external_relations = []
    all_docs = {d["doc_id"]: d for d in documents if d.get("doc_id")}
    reference_edges(proj, flow_id, drawn, sorted(drawn_docs, key=doc_order), all_docs, lookup)
    return proj
