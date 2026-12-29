"""Graph definitions and runs of a Flow, made through the graph services the routes call.

    from testkit.seed import flow_graph
    graph = flow_graph.confirm(flow, user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])
    run = flow_graph.start(flow, user)

``confirm`` saves the Flow's draft and confirms it (the Flow becomes Graph owned); node aliases map to the
stored node keys in ``graph["keys"]``.
"""
from __future__ import annotations

import itertools


def root(alias: str, *, doc_type: str = "R", label: str | None = None) -> dict:
    """A requirement (or bug) document card: a run starts at it when it has an outgoing edge."""
    return {"alias": alias, "node_type": "document", "doc_type": doc_type, "label": label or f"Root {alias}"}


def card(alias: str, *, label: str | None = None, assignee: dict | None = None) -> dict:
    """A Custom work card."""
    node = {"alias": alias, "node_type": "custom", "label": label or f"Card {alias}"}
    if assignee is not None:
        node["assignee"] = assignee
    return node


def gate(alias: str, *, label: str | None = None) -> dict:
    """A confirm card: a person confirms or rejects it."""
    return {"alias": alias, "node_type": "gate", "label": label or f"Confirm {alias}"}


def join(alias: str, *, label: str | None = None) -> dict:
    """A join card: the only card that takes arrows from two or more lines."""
    return {"alias": alias, "node_type": "join", "label": label or f"Join {alias}"}


def subflow(alias: str, *, label: str | None = None) -> dict:
    """A subflow card: the save that makes it also makes its start and end card and the arrow between them."""
    return {"alias": alias, "node_type": "subflow", "label": label or f"Subflow {alias}"}


def canvas_request(flow: dict, canvas: str | None = None) -> dict:
    """The stored draft (else the latest revision) as the body that saves it again: the cards and arrows of one canvas
    (``main`` or a subflow card's node key), or with ``canvas`` None the whole definition."""
    from flowgate.flow.graph.store import definition_store

    flow_id = flow["group_id"]
    draft = definition_store.draft(flow_id)
    record = draft or definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id))
    inside = None if canvas == "main" else canvas
    nodes = [n for n in record["nodes"] if canvas is None or n.get("subflow_key") == inside]
    keys = {n["node_key"] for n in nodes}
    body = {"draft_version": draft["draft_version"] if draft else 0,
            "nodes": [{key: n.get(key) for key in ("node_key", "node_type", "doc_type", "palette_item_id", "label")}
                      for n in nodes],
            "edges": [dict(e) for e in record["edges"] if e["source"] in keys]}
    return body if canvas is None else {**body, "canvas": canvas}


def with_subflow(flow: dict, user: dict, *, inner=("x",), loose=()) -> dict:
    """Save the draft ``r -> s -> b`` with a subflow card ``s`` whose inside is ``start -> inner cards -> end``, and
    ``loose`` cards beside them without an arrow. Returns ``{alias: node_key}`` with ``start`` and ``end``."""
    return drawn(flow, user, ["r s b"], [" ".join(("start", *inner, "end")), *loose])


def _bug(alias: str) -> dict:
    return root(alias, doc_type="B")


def _task(alias: str) -> dict:
    return root(alias, doc_type="T", label=f"Task {alias}")


_KIND_OF = {"r": root, "u": _bug, "s": subflow, "j": join, "g": gate, "t": _task}


def _of_chains(chains) -> tuple[list[str], list[tuple]]:
    """The aliases and the arrows of ``["r s b", "z"]``: ``r -> s -> b`` and a card ``z`` without an arrow."""
    lines = [chain.split() for chain in chains]
    return (list(dict.fromkeys(alias for line in lines for alias in line)),
            list(dict.fromkeys(pair for line in lines for pair in zip(line, line[1:]))))


def _of_alias(alias: str) -> dict:
    return _KIND_OF.get(alias.rstrip("0123456789"), card)(alias)


def drawn(flow: dict, user: dict, main, inside=()) -> dict:
    """Save a draft given as chains of aliases: ``main`` of the main canvas, ``inside`` of the subflow card ``s``
    (``["start x end", "y"]``; empty: the start card leads to the end card). The letter tells the card: ``r`` a
    requirement, ``u`` a bug, ``s`` a subflow, ``j`` a join, ``g`` a confirm card, ``t`` a work (T) document card, any
    other a custom work card; a number may follow.
    Returns ``{alias: node_key}`` with ``start`` and ``end``."""
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model import draft_request
    from flowgate.flow.graph.store import definition_store

    aliases, arrows = _of_chains(main)
    keys = save_draft(flow, user, [_of_alias(alias) for alias in aliases], arrows)["keys"]
    for node in definition_store.draft(flow["group_id"])["nodes"]:
        if node.get("subflow_key") is not None and node["subflow_key"] == keys.get("s"):
            keys[node["node_type"].removeprefix("subflow_")] = node["node_key"]
    aliases, arrows = _of_chains(inside)
    if not aliases:
        return keys
    new = [alias for alias in aliases if alias not in keys]
    body = canvas_request(flow, keys["s"])
    body["nodes"] += [{"client_key": f"tmp_{alias}", "node_type": node["node_type"], "label": node["label"],
                       "doc_type": node.get("doc_type")} for alias, node in ((alias, _of_alias(alias)) for alias in new)]
    body["edges"] = [{"client_key": f"tmp_i{index}", "source": keys.get(source, f"tmp_{source}"),
                      "target": keys.get(target, f"tmp_{target}")} for index, (source, target) in enumerate(arrows)]
    saved = graph_service.save_draft(flow, user["user_id"], draft_request.parse_draft(body), None)
    return {**keys, **{alias: saved["key_map"][f"tmp_{alias}"] for alias in new}}


def chart(flow: dict, keys: dict) -> tuple[set, set]:
    """The main canvas and the inside of the subflow card ``s`` as ``drawn`` tells them: ``"a>b"`` for an arrow, the
    alias alone for a card without one. A card that ``keys`` does not name is called by its type."""
    from flowgate.flow.graph.store import definition_store

    flow_id = flow["group_id"]
    record = definition_store.draft(flow_id) or definition_store.revision(
        flow_id, definition_store.latest_revision_no(flow_id))
    names = {node["node_key"]: node["node_type"] for node in record["nodes"]}
    names |= {key: alias for alias, key in keys.items() if key in names}
    linked = {end for edge in record["edges"] for end in (edge["source"], edge["target"])}
    out: tuple[set, set] = (set(), set())
    canvas = {}
    for node in record["nodes"]:
        canvas[node["node_key"]] = out[node.get("subflow_key") is not None]
        if node["node_key"] not in linked:
            canvas[node["node_key"]].add(names[node["node_key"]])
    for edge in record["edges"]:
        canvas[edge["source"]].add(f"{names[edge['source']]}>{names[edge['target']]}")
    return out


def confirm_stored(flow: dict, user: dict) -> dict:
    """Confirm the stored draft as it is; returns the confirmation body."""
    from flowgate.flow.graph.engine.nodes import confirm as confirm_service
    from flowgate.flow.graph.store import definition_store

    flow_id = flow["group_id"]
    return confirm_service.confirm_revision(flow, user["user_id"], definition_store.draft(flow_id)["draft_version"],
                                            definition_store.latest_revision_no(flow_id), None)


def human(user: dict) -> dict:
    return {"kind": "human", "user_id": user["user_id"]}


def kept(node: dict, node_key: str) -> dict:
    """``node`` as the stored card ``node_key`` of an earlier draft or revision (it keeps its key)."""
    return {**node, "alias": node_key, "node_key": node_key}


def _ref(alias: str) -> str:
    return alias if alias.startswith("gn_") else f"tmp_{alias}"


def _request(nodes: list[dict], edges, draft_version: int) -> dict:
    wire_nodes = []
    for node in nodes:
        wire = {key: value for key, value in node.items() if key != "alias"}
        if "node_key" not in wire:
            wire["client_key"] = _ref(node["alias"])
        wire_nodes.append(wire)
    wire_edges = [{"client_key": f"tmp_e{index}", "source": _ref(source), "target": _ref(target)}
                  for index, (source, target) in enumerate(edges, start=1)]
    return {"draft_version": draft_version, "nodes": wire_nodes, "edges": wire_edges}


def save_draft(flow: dict, user: dict, nodes: list[dict], edges=()) -> dict:
    """Save the Flow's draft (a new one, or the next version) and return ``{"draft_version", "keys": {alias: node_key}}``."""
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model import draft_request
    from flowgate.flow.graph.store import definition_store

    current = definition_store.draft(flow["group_id"])
    request = draft_request.parse_draft(_request(nodes, edges, current["draft_version"] if current else 0))
    if request.errors:
        raise AssertionError(f"invalid draft request: {request.errors}")
    saved = graph_service.save_draft(flow, user["user_id"], request, None)
    key_map = saved.get("key_map") or {}
    draft = definition_store.draft(flow["group_id"])
    # An idle run takes the save at once (the draft becomes its revision and stays on it with this version);
    # the version the save answered when no draft is left.
    return {"draft_version": draft["draft_version"] if draft else saved["draft_version"],
            "keys": {node["alias"]: node.get("node_key") or key_map.get(_ref(node["alias"])) for node in nodes}}


def confirm(flow: dict, user: dict, nodes: list[dict], edges=()) -> dict:
    """Save a draft of ``nodes`` / ``edges`` (``(source_alias, target_alias)``) and confirm it as the next revision.

    Returns the confirmation body plus ``keys`` (alias -> stored node key)."""
    from flowgate.flow.graph.engine.nodes import confirm as confirm_service
    from flowgate.flow.graph.store import definition_store

    latest = definition_store.latest_revision_no(flow["group_id"])          # the base the draft is saved on
    draft = save_draft(flow, user, nodes, edges)
    confirmed = confirm_service.confirm_revision(flow, user["user_id"], draft["draft_version"], latest, None)
    return {**confirmed, "keys": draft["keys"]}


def linear(flow: dict, user: dict, count: int = 1, **card_options) -> dict:
    """``root -> card a -> card b ...``: a confirmed line of ``count`` work cards after a requirement card."""
    aliases = [chr(ord("a") + index) for index in range(count)]
    nodes = [root("r")] + [card(alias, **card_options) for alias in aliases]
    chain = ["r"] + aliases
    return confirm(flow, user, nodes, list(zip(chain, chain[1:])))


def ai(provider: dict) -> dict:
    return {"kind": "ai", "provider_id": str(provider["id"])}


def assign_ai_roles(user: dict, provider: dict) -> None:
    """Make ``provider`` the user's instruction, execution and review AI: cards the user creates afterwards are AI cards."""
    from flowgate.ai.roles import account

    value = {"kind": "assigned", "provider_id": str(provider["id"])}
    account.save(user["user_id"], {"roles": {"instruction": value, "execution": value, "review": value}})


def working_line(flow: dict, user: dict, count: int = 2) -> dict:
    """A line of AI cards after a bound requirement: a run starts with the root done and opens card ``a``, whose AI
    starts through the provider executors (hold the ``ai_executor`` fake first to keep the run running).

    Returns the confirmation plus ``provider`` and ``root_doc_id``."""
    from testkit.seed import documents, providers

    provider = providers.register_provider()
    assign_ai_roles(user, provider)
    root_document = documents.create_document(flow, user, type_code="R", title="Requirement")
    graph = linear(flow, user, count)
    return {**graph, "provider": provider, "root_doc_id": root_document["doc_id"]}


def start(flow: dict, user: dict, *, mode: str | None = None, revision_no: int | None = None) -> dict:
    """Start (or continue) the Flow's run through the run service; returns the run payload."""
    from flowgate.flow.graph.engine.run import service as run_service

    return run_service.start_run(flow, user["user_id"], revision_no, mode)["run"]


def run_row(run_id: str) -> dict | None:
    """The stored run row (status, idle reason, command)."""
    from flowgate.flow.graph.store import run_store

    return run_store.run_by_id(run_id)


def node_states(run_id: str) -> dict[str, str]:
    """``{node_key: status}`` of the run's node runs."""
    from flowgate.flow.graph.store import run_store

    return {row["node_key"]: row["status"] for row in run_store.node_runs(run_id)}


def run_events(run_id: str) -> list[tuple]:
    """The run's event log as ``(node_key, from_status, to_status, cause)`` in order (node_key None: the run)."""
    from flowgate.flow.graph.store import run_store

    return [(row.get("node_key"), row.get("from_status"), row.get("to_status"), row.get("cause"))
            for row in run_store.events(run_id)]


def run_status_changes(run_id: str) -> list[tuple]:
    """``(from_status, to_status, cause)`` of the run status events only."""
    return [(old, new, cause) for key, old, new, cause in run_events(run_id) if key is None]


def node_row(run_id: str, node_key: str) -> dict | None:
    """The stored node run of ``node_key`` (status, stage, dispatch, attempt)."""
    from flowgate.flow.graph.store import run_store

    return next((row for row in run_store.node_runs(run_id) if row["node_key"] == node_key), None)


_ai_runs = itertools.count(1)


def running_execution(run_id: str, node_key: str) -> dict:
    """The AI execution of the node's live attempt, acquired (running) by an AI run no record knows, so its process
    end is never confirmed, as for a process a Stop could not see end. The attempt's execution its card stage requested
    is the one taken (the ``ai_starts`` fake launched nothing); without one a write execution is requested first.
    Returns ``{"exec_id", "token", "ai_run_id"}``."""
    from flowgate.flow.graph.run.execution import scheduling, store as ledger
    from flowgate.flow.graph.store import run_store

    attempt_id = run_store.active_attempt_id(run_id, node_key)
    if attempt_id is None:
        raise AssertionError(f"node {node_key} has no active attempt")
    ai_run_id = f"aiv_unconfirmed_{next(_ai_runs)}"
    requested = [row["exec_id"] for row in scheduling.requests(run_id) if row["attempt_id"] == attempt_id]
    if requested:
        exec_id = requested[0]
    elif scheduling.counts(run_id, attempt_id)["running_execution_count"]:
        raise AssertionError(f"node {node_key} already has a running execution")
    else:
        exec_id = ledger.request(attempt_id, run_id, "write", {"node_key": node_key})
    return {"exec_id": exec_id, "token": ledger.acquire(exec_id, ai_run_id), "ai_run_id": ai_run_id}


def end_execution(execution: dict) -> None:
    """The execution's own end arrives (its process ended)."""
    from flowgate.flow.graph.run.execution import store as ledger

    ledger.end(execution["exec_id"], execution["token"])


def ai_question(doc_id: str, user: dict, ai_run_id: str, body: str = "Which port serves metrics?") -> list[int]:
    """A question the AI run ``ai_run_id`` registers on ``doc_id``; no responder has claimed it yet."""
    from flowgate.workspace.question import q

    result = q.add_questions(doc_id, [{"body": body}], asker_kind="ai", created_by=user["user_id"],
                             asker_provenance={"ai_run_id": ai_run_id})
    return result["added_item_ids"]
