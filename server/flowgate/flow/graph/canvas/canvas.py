"""Canvas read (``GET /flows/{flow_id}/canvas``, S2~S4 columns).

ownership (engine router) -> node identity (keeper, may record a rematch) -> projection by
ownership (v01: sequence, unassigned: documents + draft, graph / conflict: Graph definition) ->
saved / auto positions -> collapse -> response. A Graph Flow's revision view carries the run
: ``run`` block and each node's ``node_run``. A running / paused / idle run that holds
its Flow draws the revision it pinned (S5-2 may pin one older than the latest), so
``view.revision_no`` is the run's; with no such run the latest run is shown only when it ran
the latest revision.

T-B4b: every Graph / draft node carries its card's ``title_state`` (the Flow's states read
once per request, title and version from one row); a free document or v0.1 slot node carries null. The steps that
may take the Flow guard (a run reconcile, ``ensure_identity``) come first; the response read after them — ownership,
definition, title states, run and positions — is one read unit (``flow_guard.with_read_snapshot``, DB0007 Q1).

T-B4d: ``title_views`` hands the AI naming judgement every view a card is drawn in, read the way
the Canvas reads them but with no step that writes, so it runs inside the Flow guard.

One answer is one canvas (``subflow_view``): the main one, where a subflow is a single card with its progress, or with
``subflow`` the cards inside that subflow card.
"""
from __future__ import annotations

from typing import Optional

from flowgate.flow.graph.model import canvas_mapping as cm
from flowgate.flow.graph.model.auto_layout import layout
from flowgate.flow.graph.model import subflow_lines
from flowgate.flow.graph.model.supersede import live_end
from flowgate.flow.graph.projection.flow_snapshot import (
    FlowSnapshot,
    lookup_documents,
    protected_ids,
    read_live_flow,
    read_snapshot,
)
from flowgate.flow.graph.projection.graph_projector import GraphView, add_draft, project_graph
from flowgate.flow.graph.projection.legacy_projector import Projection, project
from flowgate.flow.card.identity import card_numbers
from flowgate.flow.graph.store import (
    assignment_store,
    definition_store,
    layout_store,
    run_store,
    subflow_store,
    title_store,
)

from flowgate.flow.graph.ports import card_document_ports
from flowgate.flow.graph.engine.engine_router import block, confirm_block_reason, judge
from flowgate.flow.graph.engine.errors import FlowNotFound, GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_read_snapshot
from flowgate.flow.graph.canvas.identity_keeper import ensure_identity, keys_from_record
from flowgate.flow.graph.canvas import subflow_view

VIEW_MODES = ("revision", "draft", "latest")


def load_flow(flow_id: str) -> dict:
    group = read_live_flow(flow_id)
    if group is None:
        raise FlowNotFound(flow_id)
    return group


def follow_supersede(flow_id: str, docs: dict, doc_id: Optional[str]) -> Optional[str]:
    """``follow_supersede``: the live end of the chain, else the recorded id."""
    if not doc_id:
        return None
    end, _hops = live_end(flow_id, docs.get(doc_id), docs)
    return end["doc_id"] if end else doc_id


class _Definition:
    """The Flow's Graph definition state read once per request, with the card title states, in the caller's
    transaction (the Canvas read unit, or the Flow guard of ``current_node_keys``)."""

    def __init__(self, flow_id: str, docs: dict):
        self.draft = definition_store.draft(flow_id)
        self.latest_no = definition_store.latest_revision_no(flow_id)
        self.binding = assignment_store.root_binding(flow_id)
        self.bound_doc_id = follow_supersede(flow_id, docs, (self.binding or {}).get("doc_id"))
        self.cards = card_document_ports.card_view(flow_id, docs)     # 
        self.titles = title_store.states(flow_id)                     # T-B4b
        self._flow_id = flow_id
        self._revisions: dict[int, Optional[dict]] = {}

    def revision(self, number: Optional[int] = None) -> Optional[dict]:
        number = self.latest_no if number is None else number
        if number is None:
            return None
        if number not in self._revisions:
            self._revisions[number] = definition_store.revision(self._flow_id, number)
        return self._revisions[number]

    def view(self, mode: str, revision_no: Optional[int] = None) -> GraphView:
        record = self.draft if mode == "draft" else self.revision(revision_no)
        nodes = list((record or {}).get("nodes") or [])
        bound_key = (self.binding or {}).get("node_key")
        if bound_key not in {n["node_key"] for n in nodes}:
            bound_key = None
        return GraphView(mode=mode, nodes=nodes, edges=list((record or {}).get("edges") or []),
                         bound_node_key=bound_key, bound_doc_id=self.bound_doc_id if bound_key else None,
                         card_docs={n["node_key"]: self.cards.lines_for(n) for n in nodes},
                         hidden_doc_ids=frozenset(self.cards.hidden_doc_ids), title_states=self.titles)

    def graph_block(self, state: str) -> dict:
        draft = None
        if self.draft is not None:
            reason = confirm_block_reason(state)
            draft = {
                "draft_version": self.draft["draft_version"],
                "base_revision_no": self.draft.get("base_revision_no"),
                "updated_at": self.draft.get("updated_at"),
                "updated_by": self.draft.get("updated_by"),
                "confirmable": reason is None,
                "blocked_reason": reason,
            }
        binding = None
        if self.binding is not None:
            binding = {"node_key": self.binding["node_key"], "doc_id": self.bound_doc_id,
                       "bound_at_revision_no": self.binding["bound_at_revision_no"]}
        return {"draft": draft, "latest_revision_no": self.latest_no, "root_binding": binding}


def _pick_mode(flow_id: str, state: str, view: Optional[str], d: _Definition) -> Optional[str]:
    """Which definition the Canvas draws (``view``)."""
    if state == "unassigned":
        return "draft" if d.draft is not None else None          # ``view`` is ignored
    if state not in ("graph", "conflict"):
        return None                                                # v0.1: ignored
    if view == "draft":
        if d.draft is None:
            raise GraphApiError(404, "draft_not_found", {"flow_id": flow_id})
        return "draft"
    if view in ("revision", "latest"):
        if d.latest_no is None:
            raise GraphApiError(404, "revision_not_found", {"flow_id": flow_id, "revision_no": None})
        return "revision"
    return "revision" if d.latest_no is not None else ("draft" if d.draft is not None else None)


def shown_run(flow_id: str, latest_no: Optional[int]) -> Optional[dict]:
    """The row of the run the Canvas shows: the Flow holder on its pinned revision, else the latest run when it ran the
    latest revision."""
    run = run_store.active_run(flow_id)
    if run is None:
        latest, _total = run_store.list_runs(flow_id, 1, 0)
        run = latest[0] if latest and int(latest[0]["revision_no"]) == latest_no else None
    return run


def _flow_run(flow_id: str, latest_no: Optional[int]) -> Optional[dict]:
    """The run the Canvas shows (S1-3 ``run``, ``shown_run``). An idle run keeps its Flow and its
    node states visible on the execution revision until its next command adopts the newer
    revision."""
    from flowgate.flow.graph.engine.run.service import run_payload                     # noqa: PLC0415 — run_service -> graph_service -> here

    run = shown_run(flow_id, latest_no)
    return run_payload(run["run_id"], with_nodes=True) if run else None


def _project(flow_id: str, state: str, snap: FlowSnapshot, row_keys, protected, d: _Definition,
             mode: Optional[str], lookup=lambda _ids: {}, run: Optional[dict] = None,
             latest_definition: bool = False) -> Projection:
    if state in ("graph", "conflict") and mode is not None:
        view = d.view(mode, run["revision_no"] if mode == "revision" and run is not None
                      and not latest_definition else None)
        if mode == "revision" and run is not None:
            view.node_runs = {r["node_key"]: {k: v for k, v in r.items() if k not in ("node_key", "root_bound")}
                              for r in run["node_runs"]}
        return _with_free_document_bodies(state, _with_command_cards(flow_id, project_graph(flow_id, state, snap.documents, view, lookup)),
                                          snap.docs_by_id)
    draft_view = d.view("draft") if state == "unassigned" and mode == "draft" else None
    hidden = draft_view.hidden_doc_ids if draft_view is not None else frozenset()
    proj = project(flow_id, state, snap.documents, snap.sequence, snap.rows, row_keys, protected, lookup, hidden)
    if draft_view is not None:
        add_draft(proj, state, snap.documents, draft_view, lookup, flow_id=flow_id)
    return _with_free_document_bodies(state, _with_command_cards(flow_id, proj), snap.docs_by_id)


def _with_free_document_bodies(state: str, proj: Projection, docs_by_id: dict) -> Projection:
    """A free document card (no card line owns it) of a Flow the Graph engine owns carries ``has_body`` in its
    ``document`` block: the screen offers delete only on one that is written nowhere. Only a body read as
    readable and empty is False; a conversation, an unreadable file or a read error stays True (never deletable)."""
    if state not in ("graph", "unassigned"):
        return proj
    from flowgate.flow.card.documents import document_access   # noqa: PLC0415 - no import cycle at load
    for key in proj.free_docs:
        node = next((n for n in proj.nodes if n["node_key"] == key), None)
        block = node.get("document") if node else None
        doc = docs_by_id.get(block["doc_id"]) if block else None
        if doc is None or str(doc.get("type_code") or "").upper() == "CH":
            continue
        written, body_state = document_access.line_body_facts(doc)
        block["has_body"] = bool(written) or body_state != "readable"
    return proj


def _with_command_cards(flow_id: str, proj: Projection) -> Projection:
    """A command card (node type ``exec``) carries its ``commands`` block: how many commands it holds and its last
    run (``command_card_wire``; None when no handler is registered or the block cannot be read)."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    for node in proj.nodes:
        if (node.get("graph_node") or {}).get("node_type") == "exec":
            node["commands"] = graph_execution_hooks.call("command_card_wire", flow_id, node["node_key"])
    return proj


def read_canvas(group: dict, user_id: Optional[str], *, view: Optional[str], collapse: Optional[str],
                client_id: Optional[str], subflow: Optional[str] = None) -> dict:
    flow_id = group["group_id"]
    project_id = group.get("project_id")
    if run_store.active_run(flow_id) is not None:
        from flowgate.flow.graph.engine.run.result_binder import reconcile_if_needed       # noqa: PLC0415 — see _flow_run
        reconcile_if_needed(flow_id, project_id)                 # before a run read
    ident = ensure_identity(flow_id, project_id, user_id, client_id)
    body = with_read_snapshot(lambda: _read(group, user_id, ident, view, collapse, subflow=subflow))
    card_numbers.fill_missing(flow_id, body["nodes"])      # a drawn card without a number gets one, once
    return body


def _read(group: dict, user_id: Optional[str], ident, view: Optional[str], collapse: Optional[str], *, lookup=None,
          subflow: Optional[str] = None, every_canvas: bool = False) -> dict:
    """The Canvas response, read in one snapshot after the identity step (the definition with its title states).

    ``subflow``: the subflow card whose inside is read (the main canvas without it). ``every_canvas``: the cards of all
    canvases together, for a read of one card wherever it is; no Canvas is drawn from it."""
    flow_id, project_id = group["group_id"], group.get("project_id")
    snap = ident.snapshot
    own = judge(flow_id, snap.sequence)
    d = _Definition(flow_id, snap.docs_by_id)
    mode = _pick_mode(flow_id, own.state, view, d)
    run = _flow_run(flow_id, d.latest_no) if own.state in ("graph", "conflict") else None
    proj = _project(flow_id, own.state, snap, ident.row_keys, ident.protected, d, mode,
                    lookup if lookup is not None else lambda ids: lookup_documents(ids),
                    run, latest_definition=view == "latest")
    record = _drawn_record(own.state, mode, d, run, view)
    frame = subflow_view.frame_of(flow_id, record, subflow)
    if record is not None:
        subflow_view.add_progress(flow_id, proj, record, run)
    opened = next((n for n in proj.nodes if frame is not None and n["node_key"] == frame.key), None)
    if record is not None and not every_canvas:
        subflow_view.narrow(proj, record, subflow)
    lines = _drawn_lines(flow_id, record)
    _place(proj, subflow_view.positions_on(layout_store.positions(flow_id), proj.nodes, record), lines)
    _decorate_lines(proj, lines)
    actor = None
    if user_id and project_id:
        from flowgate.account.identity.repository.users import get_by_id

        actor = get_by_id(user_id)
    for node in proj.nodes:
        document = node.get("document") or {}
        doc_id = node.get("doc_id") or document.get("doc_id")
        if actor and doc_id in snap.docs_by_id:
            from flowgate.account.identity.rbac import capabilities

            node["capabilities"] = capabilities.project(actor, group, snap.docs_by_id[doc_id])
        node.setdefault("title_state", None)
    # card_ref per node: F77-12 and its forms (the subflow card of a read of its inside is no node of the answer)
    flow_ref = card_numbers.decorate(flow_id, proj.nodes + ([opened] if opened is not None else []))
    applied, ignored = cm.parse_collapse(collapse)
    hidden_counts = _collapse(proj, applied)
    view_block = None
    if mode == "revision":
        view_block = {"mode": "revision", "revision_no": run["revision_no"] if run and view != "latest" else d.latest_no,
                      "draft_version": None}
    elif mode == "draft":
        view_block = {"mode": "draft", "revision_no": None, "draft_version": d.draft["draft_version"]}
    viewport = None
    if user_id:
        viewport = (layout_store.viewport(flow_id, user_id) if frame is None
                    else subflow_store.viewport(flow_id, user_id, frame.key))
    subflow_block = subflow_view.block(frame, opened)
    return {
        "flow_id": flow_id,
        "project_id": project_id,
        "flow_ref": flow_ref,
        "ownership": block(flow_id, own),
        "projection": proj.projection,
        "view": view_block,
        "graph": d.graph_block(own.state),
        "nodes": proj.nodes,
        "edges": proj.edges,
        "external_relations": proj.external_relations,
        "viewport": viewport,
        "run": _run_block(run) if run else None,
        "identity": {
            "sequence_tag": ident.sequence_tag,
            "rematched": ident.rematched,
            "retired_node_keys": list(ident.retired),
        },
        "collapsed": {"applied": applied, "ignored_keys": ignored, "hidden_counts": hidden_counts},
        "lines": _lines_wire(flow_id, lines, project_id, run, record, subflow, every_canvas)
        if lines is not None else None,
        **({"subflow": subflow_block} if subflow_block is not None else {}),
    }


# the run band's facts of the same run read (``run_payload``) — command, idle reason,
# AI executions and waiting cards — so a Canvas read newer than the client's last run read tells them as of itself,
# never beside an older read's. Only what that read carries (no execution hook: no counts).
# (W1): and whether an automatic Q&A responder answers the idle run's card now (the header's hold).
_RUN_BAND_KEYS = ("mode", "idle_reason", "running_execution_count", "requested_execution_count", "execution_limit",
                  "pending_propagation_count", "pending_node_keys", "qa_responding", "qa_responding_node_keys",
                  # the line branches the Flow branch does not hold, and whether the completed run left one
                  "unmerged_lines", "has_unmerged_lines")


def _run_block(run: dict) -> dict:
    """S1-3 ``run``: the run's identity and event sequence, with its band facts."""
    out = {k: run[k] for k in ("run_id", "status", "revision_no", "open_node_keys", "last_event_seq")}
    out.update({k: run[k] for k in _RUN_BAND_KEYS if k in run})
    return out


def current_node_keys(flow_id: str) -> set[str]:
    """Keys a Canvas read can return now, collapse not applied.

    Every view counts (a Graph Flow's draft and revision views, and the revision a running /
    stopped run pinned), so a node moved in any of them is stored. Reads the recorded mapping only
    (never rematches): safe inside a Flow guard.
    """
    return {node["node_key"] for node in _canvas_nodes(flow_id)}


def free_node_keys(flow_id: str) -> set[str]:
    """The Canvas nodes that are no Graph / draft node in any view: free documents and v0.1 slots (0064 T-B4b,
    ``node_title_not_supported``). A Graph node only a run's pinned revision still draws is not one of them, though the
    draft and the latest revision dropped it (2.7 step 2: ``node_not_found``). Safe inside a Flow guard."""
    nodes = _canvas_nodes(flow_id)
    graph = {node["node_key"] for node in nodes if node.get("graph_node") is not None}
    return {node["node_key"] for node in nodes if node.get("graph_node") is None} - graph


def _canvas_nodes(flow_id: str) -> list[dict]:
    """The nodes of every view ``current_node_keys`` counts, as projected (a key may come once per view)."""
    snap = read_snapshot(flow_id)
    protected = protected_ids(snap.rows)
    row_keys = keys_from_record(snap.rows, layout_store.identity_record(flow_id), protected)
    own = judge(flow_id, snap.sequence)
    d = _Definition(flow_id, snap.docs_by_id)
    modes: list[Optional[str]] = [None]
    if own.state == "unassigned" and d.draft is not None:
        modes = ["draft"]
    elif own.state in ("graph", "conflict"):
        modes = [m for m, present in (("revision", d.latest_no is not None), ("draft", d.draft is not None))
                 if present] or [None]
    nodes: list[dict] = []
    for mode in modes:
        nodes += _project(flow_id, own.state, snap, row_keys, protected, d, mode).nodes
    active = run_store.active_run(flow_id) if "revision" in modes else None
    if active is not None and int(active["revision_no"]) != d.latest_no:
        pinned = {"revision_no": int(active["revision_no"]), "node_runs": []}
        nodes += _project(flow_id, own.state, snap, row_keys, protected, d, "revision", run=pinned).nodes
    return nodes


def drawn_positions(flow_id: str, *canvases: Optional[str]) -> dict[Optional[str], dict[str, tuple[float, float]]]:
    """``{canvas: {node_key: (x, y)}}`` of the draft (else the latest revision) as a Canvas read draws it: None the
    main canvas with its free documents, else the inside of that subflow card. A conversation is on no canvas: it has
    no place here, so no card makes room for it. Safe inside a Flow guard."""
    snap = read_snapshot(flow_id)
    protected = protected_ids(snap.rows)
    row_keys = keys_from_record(snap.rows, layout_store.identity_record(flow_id), protected)
    state = judge(flow_id, snap.sequence).state
    d = _Definition(flow_id, snap.docs_by_id)
    mode = "draft" if d.draft is not None else "revision"
    record = d.draft or d.revision()
    lines, saved = _drawn_lines(flow_id, record), layout_store.positions(flow_id)
    out = {}
    for canvas in canvases:
        proj = _project(flow_id, state, snap, row_keys, protected, d, mode)
        subflow_view.narrow(proj, record, canvas)
        _place(proj, subflow_view.positions_on(saved, proj.nodes, record), lines)
        _collapse(proj, list(cm.UNDRAWN_GROUPS))
        out[canvas] = {n["node_key"]: (float(n["position"]["x"]), float(n["position"]["y"])) for n in proj.nodes}
    return out


def title_views(flow_id: str) -> tuple[list[GraphView], dict]:
    """2.5 ``guard_safe_views``: the draft, the latest revision and the revision of the run the Canvas shows
    (with its node runs), and the Flow's documents by id. Reads only (no reconcile, no identity record): safe inside a
    Flow guard. A bound root that is not alive shows no document, as on the Canvas."""
    snap = read_snapshot(flow_id)
    own = judge(flow_id, snap.sequence)
    d = _Definition(flow_id, snap.docs_by_id)
    by_id = {doc["doc_id"]: doc for doc in snap.documents if doc.get("doc_id")}
    views = [d.view("draft")] if d.draft is not None else []
    if own.state in ("graph", "conflict") and d.latest_no is not None:
        views.append(d.view("revision"))
        run = _flow_run(flow_id, d.latest_no)
        if run is not None:
            shown = d.view("revision", run["revision_no"])
            shown.node_runs = {r["node_key"]: dict(r) for r in run["node_runs"]}
            views.append(shown)
    for view in views:
        if view.bound_doc_id and not cm.is_alive(by_id.get(view.bound_doc_id) or {}, flow_id):
            view.bound_doc_id = None
    return views, by_id


def _drawn_record(state: str, mode: Optional[str], d: _Definition, run: Optional[dict],
                  view: Optional[str]) -> Optional[dict]:
    """The definition the Canvas draws (the draft, or the revision of the view), None when it draws no Graph
    definition (v0.1, a free-document-only Flow)."""
    if mode == "draft" and state in ("unassigned", "graph", "conflict"):
        return d.draft
    if mode == "revision" and state in ("graph", "conflict"):
        return d.revision(run["revision_no"] if run is not None and view != "latest" else None)
    return None


def _drawn_lines(flow_id: str, record: Optional[dict]):
    """The lines of the definition the Canvas draws, all its canvases together."""
    from flowgate.flow.graph.engine import line_service                                 # noqa: PLC0415
    return line_service.lines_of(flow_id, record) if record is not None else None


def _branch_mode(project_id: Optional[str], run: Optional[dict]) -> str:
    """whether the lines the Canvas shows are git branches (``worktree``) or not
    (``document_only``). The run the Canvas shows keeps the mode its first workspace preparation pinned
    (``join._run_mode``, the rule the join card and the line branches follow): a run started document-only stays so
    until the next run, even when git is linked meanwhile and the Flow gets a branch. With no run, or a run nothing was
    prepared in yet, the project's git setting of now -- the mode the next preparation pins."""
    from flowgate.flow.graph.run.result import join as join_run                          # noqa: PLC0415 — run -> here
    return join_run._run_mode({"run_id": (run or {}).get("run_id")}, project_id)


def _lines_wire(flow_id: str, lines, project_id: Optional[str] = None, run: Optional[dict] = None,
                record: Optional[dict] = None, subflow: Optional[str] = None, every_canvas: bool = False) -> dict:
    """``lines`` with the branch names the Canvas shows (requirement 3.8): ``flow_branch`` (line 1, null without
    a git branch) and each line's ``branch`` (``<Flow branch>_0N``, ``lines.branch_of``). A line no card is on
    (a branch arrow straight into a join point) never gets a branch: null. Document-only (no Flow branch, or the shown
    run's pinned mode is ``document_only``: ``_branch_mode``): all null."""
    from flowgate.flow.graph.run.execution import lines as line_branches                 # noqa: PLC0415
    wire = (subflow_lines.canvas_wire(lines, record["nodes"], subflow)
            if lines.aliases and record is not None and not every_canvas else lines.as_wire())
    try:
        named = _branch_mode(project_id, run) == "worktree"
        flow_branch = (line_branches.flow_branch(flow_id) or None) if named else None
    except Exception:                                                                    # noqa: BLE001 — names only
        flow_branch = None
    wire["flow_branch"] = flow_branch
    for line in wire["lines"]:
        named = flow_branch is not None and line.get("head_node_key") is not None
        line["branch"] = line_branches.branch_of(flow_branch, line["line_no"]) if named else None
    return wire


def _decorate_lines(proj: Projection, lines) -> None:
    """each card's ``line`` (number, ``_02`` suffix, whether it heads / is pinned)
    and ``join_card_needed`` (a plain card fed by two or more lines: "use a join card"); each execution arrow's
    ``line_no`` (the line it carries: a branch arrow that starts a new line carries that line, also into a join point)
    and ``continues_line`` (the line it carries is the line of both its cards). Null / false when no Graph definition
    is drawn."""
    bad = lines.violating_keys() if lines is not None else set()
    for node in proj.nodes:
        node["line"] = lines.node_block(node["node_key"]) if lines is not None else None
        node["join_card_needed"] = node["node_key"] in bad
    for edge in proj.edges:
        if edge.get("edge_class") == "execution":
            if lines is None:
                edge["line_no"], edge["continues_line"] = None, False
                continue
            edge["line_no"] = lines.carried(edge["source"], edge["target"], edge.get("edge_id"))
            edge["continues_line"] = lines.continues(edge["source"], edge["target"], edge.get("edge_id"))


def _place(proj: Projection, saved: dict, lines=None) -> None:
    placed = layout(proj.projection, chain=proj.chain, free_docs=proj.free_docs, graph_nodes=proj.graph_nodes,
                    graph_edges=proj.graph_edges, saved=saved,
                    lines=lines.line_of if lines is not None else None)
    for node in proj.nodes:
        pos = placed.get(node["node_key"]) or {"x": 0, "y": 0, "source": "auto"}
        node["position"] = {"x": pos["x"], "y": pos["y"], "source": pos["source"]}


def _collapse(proj: Projection, applied: list[str]) -> dict:
    if not applied:
        return {}
    counts: dict[str, int] = {}
    hidden: set[str] = set()
    for node in proj.nodes:
        group = cm.collapse_group_of(node.get("doc_type"))
        if node["origin"] == "document" and group in applied and node["node_key"] in proj.free_docs:
            hidden.add(node["node_key"])
            counts[group] = counts.get(group, 0) + 1
    proj.nodes = [n for n in proj.nodes if n["node_key"] not in hidden]
    proj.edges = [e for e in proj.edges if e["source"] not in hidden and e["target"] not in hidden]
    proj.external_relations = [r for r in proj.external_relations if r["node_key"] not in hidden]
    return counts
