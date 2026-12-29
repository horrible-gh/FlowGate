"""The subflow cards of a project's Flows, for the project tree (``graph_execution_hooks`` ``subflow_tree``).

A subflow card tells there what it tells on the canvas: its counts and its state are computed by
``subflow_view.progress_of`` from the same definition and the same run, when they are read. Nothing is written, so a
card without a number has none here either.
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

from flowgate.flow.card.identity import card_ids, card_numbers
from flowgate.flow.graph.canvas import canvas, subflow_view
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.store import definition_store, run_store, subflow_store, title_store

log = logging.getLogger(__name__)

# A card that is neither done nor waiting is read in full: only such a card can be in conflict or need a person.
_AT_WORK = frozenset({"open", "review", "rejected"})


def of_project(project_id: str, flow_ids: Iterable[str]) -> dict[str, list[dict]]:
    """``{flow_id: [{"node_key", "name", "card_ref", "cards", "done", "state", "discarded"}]}`` of the Flows among
    ``flow_ids`` that have a subflow card. A Flow that cannot be read is left out."""
    shown = set(flow_ids)
    out: dict[str, list[dict]] = {}
    for flow_id in subflow_store.flows_with_subflows(project_id):
        if flow_id not in shown:
            continue
        try:
            found = _of_flow(flow_id)
        except Exception:  # noqa: BLE001 — one unreadable Flow never takes the project's tree away
            log.warning("subflow tree read failed flow=%s", flow_id, exc_info=True)
            continue
        if found:
            out[flow_id] = found
    return out


def _of_flow(flow_id: str) -> list[dict]:
    latest_no = definition_store.latest_revision_no(flow_id)
    record = definition_store.draft(flow_id)
    if record is None and latest_no is not None:
        record = definition_store.revision(flow_id, latest_no)
    frames = subflow.frames((record or {}).get("nodes") or [])
    if not frames:
        return []
    labels = {n["node_key"]: n["label"] for n in record["nodes"]}
    titles, numbers = title_store.states(flow_id), card_numbers.numbers(flow_id)
    progress = subflow_view.progress_of(flow_id, record, _card_runs(flow_id, latest_no, record))
    return [{"node_key": key, "name": (titles.get(key) or {}).get("title") or labels[key],
             "card_ref": card_ids.card_ref(flow_id, numbers.get(key)), **progress[key]} for key in frames]


def _card_runs(flow_id: str, latest_no: Optional[int], record: dict) -> Optional[dict]:
    """The runs of the cards inside a subflow, of the run the Canvas shows."""
    from flowgate.flow.graph.engine.run import service_read  # noqa: PLC0415 — the run service reads the canvas
    run = canvas.shown_run(flow_id, latest_no)
    if run is None:
        return None
    inside = subflow.membership(record["nodes"])
    waiting = service_read.waiting_questions(flow_id)
    asked = service_read.question_nodes(run["run_id"], flow_id, waiting)
    attempts = run_store.current_attempts(run["run_id"])
    return {"node_runs": [
        service_read.node_run_wire(row, flow_id, attempts.get(row["node_key"]), asked=asked, waiting=waiting)
        if row["status"] in _AT_WORK or row["node_key"] in asked else
        {"node_key": row["node_key"], "status": row["status"]}
        for row in run_store.node_runs(run["run_id"]) if row["node_key"] in inside]}
