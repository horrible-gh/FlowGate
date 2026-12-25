"""One canvas of a projected definition: the main one, or the inside of a subflow card.

The whole definition is projected first, so a card shows the same facts on whichever canvas it is. ``narrow`` then
keeps one canvas: the main one without any card inside a subflow, or only the cards inside one. The subflow card gets
its progress (``cards``, ``done``, ``state``), the start and end card its title. A definition without a subflow card is
left exactly as it is. A free document is part of the main canvas.
"""
from __future__ import annotations

from typing import Iterable, Optional

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.canvas_mapping import node_run_state
from flowgate.flow.graph.projection.legacy_projector import Projection


def frame_of(flow_id: str, record: Optional[dict], subflow_key: Optional[str]) -> Optional[subflow.Frame]:
    """The subflow a read asks for (None: the main canvas). 404 ``subflow_not_found`` when the definition that the
    read draws has no such subflow card."""
    if subflow_key is None:
        return None
    frame = subflow.frames((record or {}).get("nodes") or []).get(subflow_key)
    if frame is None:
        raise GraphApiError(404, "subflow_not_found", {"flow_id": flow_id, "subflow_key": subflow_key})
    return frame


def _needs_a_person(node: dict, run: dict) -> bool:
    """The card waits for a person: it stopped with an error or was rejected (``blocked``), its confirmation is open,
    a question of it waits for a person's answer, or its run says why a person has to step in."""
    status = run.get("status")
    return (node_run_state(status, run) == "blocked" or (node["node_type"] == "gate" and status == "open")
            or run.get("question_state") == "awaiting_human" or bool(run.get("intervention")))


def progress_of(flow_id: str, record: dict, run: Optional[dict]) -> dict[str, dict]:
    """``{subflow_key: {"cards", "done", "state", "discarded"}}`` of the subflow cards of ``record``, computed from the
    card runs of ``run`` (the run read the Canvas shows, None without one). Nothing of it is stored."""
    frames = subflow.frames(record["nodes"])
    if not frames:
        return {}
    from flowgate.flow.graph.ports import graph_execution_hooks
    discarded = frozenset(graph_execution_hooks.call("discarded_nodes", flow_id) or ())
    runs = {r["node_key"]: r for r in (run or {}).get("node_runs") or ()}
    nodes = {n["node_key"]: n for n in record["nodes"]}
    statuses = {key: r.get("status") for key, r in runs.items()}
    attention = [key for key, r in runs.items() if key in nodes and _needs_a_person(nodes[key], r)]
    conflicts = [key for key, r in runs.items() if r.get("integration_status") in ("conflict", "failed")]
    return {key: {**subflow.progress(frame, record["edges"], statuses, attention, discarded, conflicts),
                  "discarded": key in discarded}
            for key, frame in frames.items()}


def add_progress(flow_id: str, proj: Projection, record: dict, run: Optional[dict] = None) -> None:
    """``cards`` / ``done`` / ``state`` / ``discarded`` on each subflow card, and its title on its start and end card."""
    frames = subflow.frames(record["nodes"])
    if not frames:
        return
    by_key = {n["node_key"]: n for n in proj.nodes if n.get("graph_node") is not None}
    progress = progress_of(flow_id, record, run)
    for key, frame in frames.items():
        by_key[key].update(progress[key])
        for end in (frame.start, frame.end):
            if end is not None:
                by_key[end]["title"] = by_key[key]["title"]


def narrow(proj: Projection, record: dict, subflow_key: Optional[str]) -> None:
    """Keep one canvas of ``proj``, in place."""
    if not subflow.frames(record["nodes"]):
        return
    drawn = {n["node_key"] for n in record["nodes"]}
    keys = subflow.canvas_keys(record["nodes"], subflow_key)
    if subflow_key is None:
        keys |= {n["node_key"] for n in proj.nodes} - drawn
    proj.nodes = [n for n in proj.nodes if n["node_key"] in keys]
    proj.edges = [e for e in proj.edges if e["source"] in keys and e["target"] in keys]
    proj.graph_nodes = [k for k in proj.graph_nodes if k in keys]
    proj.graph_edges = [(s, t) for s, t in proj.graph_edges if s in keys and t in keys]
    proj.free_docs = [k for k in proj.free_docs if k in keys]
    proj.external_relations = [r for r in proj.external_relations if r["node_key"] in keys]


def block(frame: Optional[subflow.Frame], card: Optional[dict]) -> Optional[dict]:
    """The ``subflow`` block of a read of the inside: the subflow card it belongs to and its start and end card."""
    if frame is None or card is None:
        return None
    return {"node_key": frame.key, "card_ref": card.get("card_ref"), "title": card["title"],
            "start_node_key": frame.start, "end_node_key": frame.end,
            "cards": card["cards"], "done": card["done"], "state": card["state"]}


def positions_on(saved: dict, nodes: Iterable[dict], record: Optional[dict]) -> dict:
    """The saved positions the auto layout of one canvas keeps clear of: all of them without a subflow, else only the
    ones of its own cards."""
    if not record or not subflow.frames(record["nodes"]):
        return saved
    keys = {n["node_key"] for n in nodes}
    return {key: at for key, at in saved.items() if key in keys}
