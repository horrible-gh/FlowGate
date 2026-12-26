"""Command card completion (node type ``exec``).

A command card has no AI and no document: the server runs the commands a person registered on it once the card opens
(``node_dispatch.dispatch_exec``). Their end comes back here, in the run's Flow guard like a gate decision:

- every command succeeded -> the node event ``commands_succeeded`` (open -> done, propagated like an approval);
- a command failed and stopped the list -> the card stays open with a dispatch error code, so the run reads it as an
  error until a person runs the commands again;
- the commands start again -> the error code is cleared.

Nothing here runs a command; the runner lives outside this package and reaches it through these functions.
"""
from __future__ import annotations

from typing import Optional

from flowgate.flow.graph.model.frontier import RunEvent, resolve
from flowgate.flow.graph.model.graph_model import COMMAND_NODE_TYPE
from flowgate.flow.graph.model.run_policies import policies_of
from flowgate.flow.graph.store import run_store

from flowgate.flow.graph.engine.nodes.dispatch import COMMAND_ISSUED_TO
from .apply import apply_decision, load_context, read_run_state, settle_run
from .service import _guarded_run

SUCCEEDED_EVENT = "commands_succeeded"
FAILED_CODE = "command_failed"
INTERRUPTED_CODE = "command_interrupted"
_LIVE = (run_store.RUNNING, run_store.PAUSED, run_store.IDLE)
STOPPING, STOPPED_REASON = "stopping", "stopped"


def stopped(run_id: Optional[str]) -> bool:
    """A person stopped the run ``run_id``: its Stop is under way or done."""
    run = run_store.run_by_id(run_id) if run_id else None
    return run is not None and (run["status"] == STOPPING or (run["status"] == run_store.IDLE
                                                              and run.get("idle_reason") == STOPPED_REASON))


def open_command_node(flow_id: str, node_key: str) -> Optional[str]:
    """The id of the Flow's active run when ``node_key`` is an open command card of it, else None."""
    run = run_store.active_run(flow_id)
    if run is None or run.get("status") not in _LIVE:
        return None
    row = next((r for r in run_store.node_runs(run["run_id"]) if r["node_key"] == node_key), None)
    return run["run_id"] if row is not None and row["status"] == "open" else None


def _apply(run_id: str, node_key: str, project_id: Optional[str], change) -> bool:
    def body_of(run: dict, jobs: list) -> dict:
        if run["status"] not in _LIVE:
            return {"applied": False}
        ctx = load_context(run, project_id, None, jobs)
        row = ctx.node_rows.get(node_key)
        if row is None or row.get("node_type") != COMMAND_NODE_TYPE:
            return {"applied": False}
        state = read_run_state(ctx)
        node = state.node(node_key)
        if node is None or node.status != "open":
            return {"applied": False}
        return {"applied": bool(change(ctx, state))}

    return bool(_guarded_run(run_id, body_of).get("applied"))


def started(run_id: str, node_key: str, project_id: Optional[str] = None) -> bool:
    """The card's commands run (again): an earlier failure's error code is cleared."""
    def change(ctx, _state) -> bool:
        run_store.set_dispatch(run_id, node_key, {"token_issued": False, "issued_to": COMMAND_ISSUED_TO})
        settle_run(ctx)                 # an idle run whose card runs again is running again
        return True

    return _apply(run_id, node_key, project_id, change)


def succeeded(run_id: str, node_key: str, project_id: Optional[str] = None) -> bool:
    """Every command ended with success: the card is done and what follows it opens."""
    def change(ctx, state) -> bool:
        decision = resolve(ctx.revision, state, RunEvent(SUCCEEDED_EVENT, node_key),
                           policies_of(run_store.policy_entries(run_id)))
        if decision.ignored:
            return False
        run_store.set_dispatch(run_id, node_key, {"token_issued": False, "issued_to": COMMAND_ISSUED_TO})
        apply_decision(ctx, decision)
        return True

    return _apply(run_id, node_key, project_id, change)


def failed(run_id: str, node_key: str, project_id: Optional[str] = None, code: str = FAILED_CODE) -> bool:
    """A command failed and the list stopped: the card stays open, marked with ``code``."""
    def change(ctx, _state) -> bool:
        run_store.set_dispatch(run_id, node_key, {"token_issued": False, "issued_to": COMMAND_ISSUED_TO,
                                                  "error_code": code})
        settle_run(ctx)
        return True

    return _apply(run_id, node_key, project_id, change)
