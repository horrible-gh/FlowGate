"""A step / full command given for the cards inside one subflow.

The run stays the Flow's one run; only what the command may open is narrowed (``frontier.RunState.command_range``).
``require_ready`` refuses it before anything opens when the subflow cannot run by itself yet:

- 404 ``subflow_not_found``: the run's revision has no such subflow card;
- 409 ``subflow_not_ready``: no arrow leads from the requirement to the subflow (``reason`` ``not_connected``), or a
  card before it is not done (``reason`` ``cards_not_done``, ``node_keys``). The requirement or bug the run takes as its
  input counts as done: the command accepts it as it starts.

A subflow that already ran is ready; such a command opens what is left of it, if anything.
"""
from __future__ import annotations

from typing import Optional

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run.apply import RunContext, command_range, read_run_state
from flowgate.flow.graph.model.graph_model import SUBFLOW_START_NODE_TYPE
from flowgate.flow.graph.model.run_scope_ports import run_scope
from flowgate.flow.graph.ports import graph_execution_hooks


def scope_of(run: dict, mode: Optional[str], subflow_key: Optional[str]) -> Optional[str]:
    """The subflow the command is for. A command that names a mode or a subflow is a new one and is for what it
    names; one that names neither goes on with the run's last command, whatever that was for."""
    if mode is None and subflow_key is None:
        return run.get("command_subflow")
    return subflow_key


def in_command(ctx: RunContext, node_key: str) -> bool:
    """The run's command is for ``node_key`` too: any card for a command for the whole Flow."""
    scope = command_range(ctx)
    return scope is None or node_key in scope


def _input_of(ctx: RunContext) -> frozenset:
    """The bound requirement / bug the command is about to accept as done (not a held one)."""
    if ctx.binding is None or ctx.root_document() is None:
        return frozenset()
    return frozenset({ctx.binding["node_key"]}) - frozenset(graph_execution_hooks.call("held_nodes", ctx.flow_id) or ())


def require_ready(ctx: RunContext, subflow_key: str) -> None:
    """Refuse the command unless the subflow ``subflow_key`` can run now. Reads only."""
    start = next((n.key for n in ctx.revision.nodes
                  if n.node_type == SUBFLOW_START_NODE_TYPE and n.subflow_key == subflow_key), None)
    if start is None:
        raise GraphApiError(404, "subflow_not_found", {"flow_id": ctx.flow_id, "subflow_key": subflow_key})
    params = {"flow_id": ctx.flow_id, "subflow_key": subflow_key}
    if start not in run_scope(ctx.revision).targets:
        raise GraphApiError(409, "subflow_not_ready", {**params, "reason": "not_connected", "node_keys": []})
    befores: dict[str, list] = {}
    for e in ctx.revision.live_edges():
        befores.setdefault(e.target, []).append(e.source)
    ahead, stack = set(), [start]
    while stack:
        for key in befores.get(stack.pop(), ()):
            if key not in ahead:
                ahead.add(key)
                stack.append(key)
    state = read_run_state(ctx)
    taken = _input_of(ctx)
    waiting = [key for key in ctx.revision.node_keys()
               if key in ahead and key not in taken and not state.finished(key)]
    if waiting:
        raise GraphApiError(409, "subflow_not_ready", {**params, "reason": "cards_not_done", "node_keys": waiting})
