"""Graph definition service (graph definition service, the plan S3).

Draft save and validation run inside the Flow guard: the ownership judgement, the
``draft_version`` comparison and the write are one unit. A draft save replaces the Flow's draft
as a whole; concurrent saves are refused by version (Q-13 provisional rule, S3-2).
Structure is not checked on save, only on validation / confirmation. The same unit brings the
cards' documents in line with the draft (the earlier change the earlier implementation, ``card_document_ports.draft_saved``;
the feature lives in ``flowgate.flow.card.documents``).
A save may hold one canvas only (the main one, or the inside of a subflow card): ``subflow_draft`` puts the stored rest
of the definition next to it before anything is judged.

a Graph read tells whether each node's card is held (``hold`` on every node of the draft and the
revisions, ``graph_execution_hooks`` ``held_nodes``; false for all when no handler is registered).

T-B4b: a Graph read carries each node's ``title_state`` (the card's current state, also on a
past revision; null on a v0.1 Flow). A draft save neither reads nor writes title states nor answers them. A Graph read
and a revision read take their definition and title states in one read unit (``flow_guard.with_read_snapshot``,
Never a draft of one moment with the title states of another.
"""
from __future__ import annotations

import secrets
import string
from typing import Optional

from flowgate.flow.graph.model import draft_request as dr
from flowgate.flow.graph.model import policies
from flowgate.flow.graph.model.graph_model import (
    EDGE_ID_PREFIX,
    NODE_KEY_PREFIX,
    SUBFLOW_NODE_TYPES,
    Graph,
    GraphEdge,
)
from flowgate.flow.graph.model.root_binding import BindingCheck, check_root_binding
from flowgate.flow.graph.projection.flow_snapshot import (
    alive_documents,
    read_snapshot,
    registered_doc_types,
)
from flowgate.flow.graph.projection.graph_projector import title_state_block, to_graph_node
from flowgate.flow.graph.store import assignment_store, definition_store, layout_store, title_store
from flowgate.flow.card.identity import card_numbers

from flowgate.flow.graph.canvas.canvas_events import publish_canvas_changed
from flowgate.flow.graph.canvas.canvas import drawn_positions, follow_supersede
from flowgate.flow.graph.ports import card_document_ports, graph_validation_ports, run_state_ports
from flowgate.flow.graph.engine import subflow_draft
from flowgate.flow.graph.engine.engine_router import Ownership, block, confirm_block_reason, read_ownership, require_graph_editable
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import after_release, held_guard, with_flow_guard, with_read_snapshot

_KEY_ALPHABET = string.digits + string.ascii_lowercase
_KEY_LENGTH = 12


def require_writable(flow_id: str) -> None:
    from flowgate.workspace.project.repository.groups import is_archived
    if is_archived(flow_id):
        raise GraphApiError(409, "flow_archived", {"flow_id": flow_id},
                            message="Restore the archived Flow before making changes.")
    from flowgate.workspace.document.workflow.process import is_group_disposed   # v0.1 single source of truth
    if is_group_disposed(flow_id):
        raise GraphApiError(409, "flow_disposed", {"flow_id": flow_id})


def new_key(prefix: str, taken: set[str]) -> str:
    while True:
        key = prefix + "".join(secrets.choice(_KEY_ALPHABET) for _ in range(_KEY_LENGTH))
        if key not in taken:
            taken.add(key)
            return key


def as_graph(record: Optional[dict]) -> Graph:
    nodes, edges = definition_store.as_graph_parts(record)
    return Graph(
        nodes=tuple(to_graph_node(n) for n in nodes),
        edges=tuple(GraphEdge(e["edge_id"], e["source"], e["target"], e.get("condition")) for e in edges),
    )


def _wire(record: dict) -> tuple[list[dict], list[dict]]:
    g = as_graph(record)
    return [n.as_wire() for n in g.nodes], [e.as_wire() for e in g.edges]


def draft_wire(draft: Optional[dict], state: str) -> Optional[dict]:
    if draft is None:
        return None
    nodes, edges = _wire(draft)
    reason = confirm_block_reason(state)
    return {
        "draft_version": draft["draft_version"], "base_revision_no": draft.get("base_revision_no"),
        "updated_at": draft.get("updated_at"), "updated_by": draft.get("updated_by"),
        "confirmable": reason is None, "blocked_reason": reason, "nodes": nodes, "edges": edges,
    }


def revision_wire(rev: Optional[dict]) -> Optional[dict]:
    if rev is None:
        return None
    nodes, edges = _wire(rev)
    return {"revision_no": rev["revision_no"], "confirmed_at": rev.get("confirmed_at"),
            "confirmed_by": rev.get("confirmed_by"), "nodes": nodes, "edges": edges}


def _with_hold(flow_id: str, *wires: Optional[dict]) -> None:
    """``hold`` on each node of the wires (the card's Hold, kept by node key whatever the revision)."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    held = frozenset(graph_execution_hooks.call("held_nodes", flow_id) or ())
    # ``discarded`` on each node too (a discarded card is in ``held_nodes`` but is not shown held).
    discarded = frozenset(graph_execution_hooks.call("discarded_nodes", flow_id) or ())
    for wire in wires:
        for node in (wire or {}).get("nodes", []):
            node["hold"] = node["node_key"] in held and node["node_key"] not in discarded
            node["discarded"] = node["node_key"] in discarded


def _with_title_states(flow_id: str, carried: bool, *wires: Optional[dict]) -> None:
    """T-B4b: ``title_state`` on each node of the wires (the Flow's states in one statement, in the caller's read
    unit with the wires' definition), else null."""
    states = title_store.states(flow_id) if carried else {}
    for wire in wires:
        for node in (wire or {}).get("nodes", []):
            node["title_state"] = title_state_block(states.get(node["node_key"])) if carried else None


def graph_payload(flow_id: str) -> dict:
    """``GET /flows/{flow_id}/graph``."""
    return with_read_snapshot(lambda: _graph_read(flow_id))


def _graph_read(flow_id: str) -> dict:
    own = read_ownership(flow_id)
    latest_no = definition_store.latest_revision_no(flow_id)
    draft = draft_wire(definition_store.draft(flow_id), own.state)
    latest = revision_wire(definition_store.revision(flow_id, latest_no) if latest_no else None)
    _with_hold(flow_id, draft, latest)
    _with_title_states(flow_id, own.state != "v01", draft, latest)
    return {
        "flow_id": flow_id,
        "ownership": block(flow_id, own),
        "draft": draft,
        "latest_revision": latest,
        "policies": policies.policy_states(),
    }


def revision_payload(flow_id: str, revision_no: int) -> dict:
    """``GET /flows/{flow_id}/graph/revisions/{n}``."""
    return with_read_snapshot(lambda: _revision_read(flow_id, revision_no))


def _revision_read(flow_id: str, revision_no: int) -> dict:
    rev = definition_store.revision(flow_id, revision_no)
    if rev is None:
        raise GraphApiError(404, "revision_not_found", {"flow_id": flow_id, "revision_no": revision_no})
    out = revision_wire(rev)
    _with_hold(flow_id, out)
    _with_title_states(flow_id, True, out)
    binding = assignment_store.root_binding(flow_id)
    out["root_binding"] = None
    if binding and binding["bound_at_revision_no"] <= revision_no and \
            binding["node_key"] in {n["node_key"] for n in rev["nodes"]}:
        docs = read_snapshot(flow_id).docs_by_id
        out["root_binding"] = {"node_key": binding["node_key"],
                               "doc_id": follow_supersede(flow_id, docs, binding["doc_id"]),
                               "bound_at_revision_no": binding["bound_at_revision_no"]}
    return {"flow_id": flow_id, "revision": out}


def version_conflict(flow_id: str, expected: int, current: Optional[dict]) -> GraphApiError:
    return GraphApiError(409, "draft_version_conflict", {
        "flow_id": flow_id, "expected_draft_version": expected,
        "current_draft_version": current["draft_version"] if current else 0,
        "updated_by": (current or {}).get("updated_by"), "updated_at": (current or {}).get("updated_at"),
    })


def check_draft(flow_id: str, own: Ownership, draft: dict) -> tuple[list[dict], BindingCheck]:
    """Structure issues + root binding: binding issues come last. The structure is
    validated through ``graph_validation_ports`` (the earlier change pre-run rules when registered)."""
    graph = as_graph(draft)
    issues = graph_validation_ports.validate(graph, policies.current())
    snap = read_snapshot(flow_id)
    binding = check_root_binding(
        graph, own.state, alive_documents(snap), assignment_store.root_binding(flow_id),
        lambda doc_id: follow_supersede(flow_id, snap.docs_by_id, doc_id),
    )
    return issues + binding.issues, binding


def _resolve(req: dr.DraftRequest, taken: set[str]) -> tuple[list[dict], list[dict], dict]:
    key_map: dict[str, str] = {}
    def resolve_client(prefix, client_key):
        # New clients use random 128-bit identities. Retries can recognize a committed
        # card even when the response/key_map was lost, without creating it twice.
        import re
        if re.fullmatch(r"tmp_[0-9a-f]{32}", client_key):
            key = prefix + client_key[4:]
            if key in taken:
                raise GraphApiError(409, "draft_version_conflict", {})
            taken.add(key)
            return key
        return new_key(prefix, taken)
    for n in req.nodes:
        if n.client_key:
            key_map[n.client_key] = resolve_client(NODE_KEY_PREFIX, n.client_key)
    for e in req.edges:
        if e.client_key:
            key_map[e.client_key] = resolve_client(EDGE_ID_PREFIX, e.client_key)
    nodes = [{
        "node_key": n.node_key or key_map[n.client_key], "node_type": n.node_type, "doc_type": n.doc_type,
        "palette_item_id": n.palette_item_id, "label": n.label, "assignee_kind": n.assignee_kind,
        "assignee_user_id": n.assignee_user_id, "assignee_provider_id": n.assignee_provider_id,
        **({"subflow_key": key_map.get(n.subflow_key, n.subflow_key)} if n.subflow_key is not None else {}),
    } for n in req.nodes]
    edges = [{
        "edge_id": e.edge_id or key_map[e.client_key], "source": key_map.get(e.source, e.source),
        "target": key_map.get(e.target, e.target), "condition": e.condition,
    } for e in req.edges]
    return nodes, edges, key_map


def save_draft(group: dict, user_id: str, req: dr.DraftRequest, client_id: Optional[str],
               locale: Optional[str] = None, after_save=None, *, join_rule: bool = False) -> dict:
    """S3-1~S3-4 ``PUT /flows/{flow_id}/graph/draft``; ``locale`` is the request's.

    ``join_rule``: the placement paths — a person's Canvas save and a chat's card placement —
    refuse a new arrow that makes a plain card take arrows from two lines (``line_service.require_join_rule``).

    ``after_save(saved)`` (optional) runs in the same Flow guard after the new cards were
    created and their settings initialized, so what it writes (a chat placement's chosen card AI roles) commits with
    the draft or not at all."""
    flow_id = group["group_id"]
    require_writable(flow_id)
    registered = registered_doc_types(group.get("project_id"))

    def body() -> dict:
        drawn = _drawn_inside(flow_id, req.canvas)
        saved = save_in_guard(group, user_id, req, client_id, registered, locale, after_save, join_rule=join_rule)
        for key in drawn.keys() - set(saved["removed_node_keys"]):
            layout_store.save_position_if_absent(flow_id, key, *drawn[key])
        return saved

    return with_flow_guard(flow_id, body)


def _drawn_inside(flow_id: str, canvas: Optional[str]) -> dict[str, tuple[float, float]]:
    """Where the cards inside the subflow ``canvas`` are drawn now. A save of that inside stores these places for the
    cards without one (the start and end card nobody moved), so a card or an arrow it adds does not move them. Empty for
    the main canvas and for a subflow that is not there."""
    if canvas in (None, dr.MAIN_CANVAS):
        return {}
    if definition_store.draft(flow_id) is None and not definition_store.latest_revision_no(flow_id):
        return {}
    return drawn_positions(flow_id, canvas)[canvas]


def save_in_guard(group: dict, user_id: Optional[str], req: dr.DraftRequest, client_id: Optional[str],
                  registered: set[str], locale: Optional[str] = None, after_save=None, *,
                  join_rule: bool = False) -> dict:
    """``save_draft`` inside the caller's Flow guard: the draft and the settings of its new cards."""
    saved = write_draft(group, user_id, req, client_id, registered, locale, join_rule=join_rule)
    issued = {key for key in saved.get("key_map", {}).values() if key.startswith(NODE_KEY_PREFIX)}
    if issued:
        from flowgate.flow.graph.ports import card_settings_ports
        current = definition_store.draft(group["group_id"])
        card_settings_ports.cards_created(group, user_id,
                                         [node for node in current["nodes"] if node["node_key"] in issued
                                          and node["node_type"] not in SUBFLOW_NODE_TYPES])
    if after_save is not None:
        after_save(saved)
    return saved


def write_draft(group: dict, user_id: Optional[str], req: dr.DraftRequest, client_id: Optional[str],
                registered: set[str], locale: Optional[str] = None, *,
                initial_instruction_modes: Optional[dict[str, str]] = None, join_rule: bool = False) -> dict:
    """The draft save inside the caller's Flow guard of ``group`` (internal draft-save function).

    ``save_draft`` runs it in a guard of its own; the work plan deploy runs it in the guard that also writes its
    cards' settings and instructions, so the draft, the card lines and those writes commit together or not at all.
    Every check and write of a draft save is here (ownership, run lock, version CAS, protected nodes, keys, card
    documents); the Canvas event is queued after the commit, so a rolled-back caller announces nothing.
    ``locale`` (the saving request's) goes to the card documents port: the documents the save makes are titled in it.
    """
    flow_id, project_id = group["group_id"], group.get("project_id")
    assert held_guard() == ("flow", flow_id), "write_draft runs inside the Flow guard of its Flow"
    require_writable(flow_id)

    def body(req: dr.DraftRequest) -> dict:
        own = read_ownership(flow_id)
        require_graph_editable(flow_id, own)
        current = definition_store.draft(flow_id)
        latest_no = definition_store.latest_revision_no(flow_id)
        latest = definition_store.revision(flow_id, latest_no) if latest_no else None
        req = subflow_draft.widen(req, current, latest)
        live_delete = False
        try:
            run_state_ports.require_editable(flow_id)
        except GraphApiError as exc:
            # A new arrow has no id yet: it is judged as a bypass of the deleted discarded cards (``new_arrows``).
            keys = [n.node_key for n in req.nodes] + [e.edge_id for e in req.edges if e.client_key is None]
            if exc.code != "graph_run_locked" or req.errors or not all(keys):
                raise
            new_arrows = [(e.source, e.target, e.condition) for e in req.edges if e.edge_id is None]
            # Only a request that may just delete discarded cards (and bypass them with new arrows) passes here
            # (409 otherwise, as before); it is judged again below with the saved definition.
            live_delete = run_state_ports.require_editable(
                flow_id, candidate=({n.node_key for n in req.nodes},
                                    {e.edge_id for e in req.edges if e.edge_id is not None}, new_arrows)) is True
        if (current["draft_version"] if current else 0) != req.draft_version:
            raise version_conflict(flow_id, req.draft_version, current)
        known_nodes = {n["node_key"] for rec in (current, latest) if rec for n in rec["nodes"]}
        known_edges = {e["edge_id"] for rec in (current, latest) if rec for e in rec["edges"]}
        errors = req.errors + dr.unknown_keys(req, known_nodes, known_edges) + dr.unknown_doc_types(req, registered)
        if errors:
            raise GraphApiError(422, "invalid_request", {"errors": dr.sort_errors(errors)})
        subflow_draft.require_every_inner_card(flow_id, req, current, latest)
        taken = known_nodes | known_edges | layout_store.retired_keys(flow_id) | set(layout_store.positions(flow_id))
        nodes, edges, key_map = _resolve(req, taken)
        subflows = subflow_draft.complete(flow_id, nodes, edges, key_map, taken, new_key)
        # A running / paused run takes a save that only deletes discarded cards (and their arrows).
        if live_delete:
            run_state_ports.require_editable(flow_id, (nodes, edges))
        # Only already-stored WP cards are compatible; new keys and retyped cards cannot add WP.
        old_wp = {n["node_key"] for rec in (current, latest) if rec for n in rec["nodes"]
                  if n.get("node_type") == "document" and n.get("doc_type") == "WP"}
        introduced_wp = [n["node_key"] for n in nodes
                         if n.get("doc_type") == "WP" and n["node_key"] not in old_wp]
        if introduced_wp:
            raise GraphApiError(422, "work_plan_retired", {"node_keys": introduced_wp},
                                message="New work plan cards are no longer supported. Place work cards through chat.")
        from flowgate.flow.graph.engine import line_service
        from flowgate.flow.graph.ports import graph_execution_hooks
        discarded = frozenset(graph_execution_hooks.call("discarded_nodes", flow_id) or ())
        planned = req.planned
        replaces = {key_map[new]: old for new, old in planned.replaces.items()} if planned is not None else {}
        if planned is None:     # the server's own edit of the canvases only leads arrows that were there another way
            line_service.require_live_ends(flow_id, nodes, edges, (current, latest), discarded)
        run_state_ports.protect_definition(flow_id, nodes, edges, restore_missing=True)
        # card attach rule (requirement 3.5): next to the protected-card check, for a person and the AI alike.
        run_state_ports.protect_placement(flow_id, nodes, edges)
        if join_rule:
            line_service.require_join_rule(flow_id, nodes, edges, (current, latest), discarded, replaces)
        if live_delete:
            issues, _ = check_draft(flow_id, own, {"nodes": nodes, "edges": edges})
            if issues:
                raise GraphApiError(422, "graph_validation_failed",
                                    {"flow_id": flow_id, "draft_version": req.draft_version, "issues": issues})
        if req.draft_version == 0:
            base = latest_no if own.state == "graph" else None
            written = definition_store.create_draft(flow_id, base, user_id)
        else:
            written = definition_store.bump_draft(flow_id, req.draft_version, user_id)
        if written != 1:
            raise version_conflict(flow_id, req.draft_version, current)
        definition_store.replace_draft_content(flow_id, nodes, edges)
        # The arrows this save connects get their connection order ("the arrow connected first" of a branch).
        line_service.record_arrows(flow_id, nodes, edges, (current, latest), discarded, user_id, replaces)
        # Card numbers: a new node key (a new or copied card) takes the Flow's next number in the same unit.
        card_numbers.assign(flow_id, [n["node_key"] for n in nodes])
        new_nodes, new_edges = {n["node_key"] for n in nodes}, {e["edge_id"] for e in edges}
        removed_nodes = [n["node_key"] for n in (current or {}).get("nodes", []) if n["node_key"] not in new_nodes]
        removed_edges = [e["edge_id"] for e in (current or {}).get("edges", []) if e["edge_id"] not in new_edges]
        for key in removed_nodes:
            layout_store.retire(flow_id, key, "draft_removed")
        # 0065 #33: deploy modes must exist before the document factory runs.
        # Internal, new-node-only input; the public draft contract stays unchanged.
        if initial_instruction_modes:
            from flowgate.flow.card.settings import repository as card_settings
            for client_key, mode in initial_instruction_modes.items():
                if client_key in key_map and mode in ("use", "omit"):
                    card_settings.put(flow_id, key_map[client_key], "instruction", mode, user_id)
        for n in req.nodes:
            if n.discarded_from is not None:
                from flowgate.flow.graph.run import discard
                discard.carry(flow_id, n.discarded_from, key_map[n.client_key], user_id)
        try:
            card_documents = card_document_ports.draft_saved(group, user_id, nodes, removed_nodes, registered,
                                                             ((current or latest) or {}).get("nodes", []),
                                                             locale=locale)
        except GraphApiError as exc:
            if exc.code == "document_storage_unwritable":
                reverse_keys = {value: key for key, value in key_map.items()}
                key = exc.params.get("node_key")
                exc.params["node_key"] = reverse_keys.get(key, key)
            raise
        version = req.draft_version + 1
        publish_canvas_changed(project_id=project_id, flow_id=flow_id, reason="draft", actor_user_id=user_id,
                               origin_client_id=client_id, draft_version=version)
        if live_delete:
            from flowgate.flow.graph.engine.nodes.confirm import confirm_discard_deletion
            confirm_discard_deletion(group, user_id, version, latest_no)
        elif own.state == "graph":
            # The adoption is this save's only: the version it wrote and the revision its draft is on.
            _adopt_when_idle(group, user_id, version,
                             latest_no if req.draft_version == 0 else (current or {}).get("base_revision_no"))
        return {"flow_id": flow_id, "draft_version": version, "key_map": key_map,
                "removed_node_keys": removed_nodes, "removed_edge_ids": removed_edges,
                "card_documents": card_documents,
                # the start card, end card and the arrow between them inside each new subflow card
                **({"subflows": subflows} if subflows else {})}

    return body(req)


def _adopt_when_idle(group: dict, user_id: Optional[str], draft_version: int,
                     base_revision_no: Optional[int]) -> None:
    """a save of a Flow whose run is idle (running / paused / stopping refused it before, ``require_editable``)
    is taken by that run at once: ``confirm.adopt_saved_draft`` runs once this Flow guard has committed and released
    (``after_release``), after every write the caller adds in the same guard (new cards' settings, a chat's roles, a
    deploy's instructions), in a guard of its own that judges it all again. It is bound to this save
    (``draft_version`` it wrote, ``base_revision_no`` its draft is on): a save committed before it runs moved the draft,
    and then this one adopts nothing (that save adopts its own). No run: the draft only, as before."""
    from flowgate.flow.graph.store import run_store
    flow_id = group["group_id"]
    run = run_store.current_run(flow_id)
    if run is None or run["status"] != run_store.IDLE:
        return

    def adopt() -> None:
        from flowgate.flow.graph.engine.nodes.confirm import adopt_saved_draft
        adopt_saved_draft(group, user_id, draft_version, base_revision_no)

    after_release(adopt)


def validate_draft(group: dict, user_id: str, draft_version: int) -> dict:
    """S3-5 / S3-6 ``POST /flows/{flow_id}/graph/draft/validate`` — never writes."""
    flow_id = group["group_id"]

    def body() -> dict:
        own = read_ownership(flow_id)
        require_graph_editable(flow_id, own)
        draft = definition_store.draft(flow_id)
        if draft is None:
            raise GraphApiError(404, "draft_not_found", {"flow_id": flow_id})
        if draft["draft_version"] != draft_version:
            raise version_conflict(flow_id, draft_version, draft)
        issues, binding = check_draft(flow_id, own, draft)
        return {"flow_id": flow_id, "draft_version": draft_version, "confirmable": not issues,
                "issues": issues, "root_binding_preview": binding.preview()}

    return with_flow_guard(flow_id, body)
