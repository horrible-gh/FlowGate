"""Run state ports.

Whether a Graph run goes on after a step — running, idle with its reason, or the candidates its command may still
open — and what a step / full command records are v0.2 rules: they live in the application package
``flowgate.flow.graph.run``. the v0.1 code never imports ``flowgate``, so this module offers named ports the run
engine calls and the composition root (``startup.py``) registers the handlers.

    settle               inside a step's Flow guard, after its decision (``run_apply.settle_run``): a running run
                         with no work going on opens what its command may still open, else goes idle with its
                         reason; an idle run whose existing work goes on again is running; an idle run's reason
                         follows its nodes (``ctx`` -> None)
    settle_plan          what ``settle`` would do now, nothing written (``ctx`` -> a plan or None): a run read asks
                         it before it takes the Flow guard
    command_of           a paused / idle run goes on: the new command's mode, or None when a paused run goes on
                         with its own command (``run, mode`` -> ``"step" | "full" | None``)
    record_command       the running run's new command, before its run status event (``ctx, mode`` -> None; with
                         ``subflow_key`` when it is for the cards of one subflow only)
    record_step_targets  a command's decision: a step's targets are the nodes it opens (``ctx, mode, decision``) and
                         the cards whose review the command requested again (``rerequested``)
    stop the earlier implementation Stop (``group, run_id, reason, user_id`` -> the response): stopping, the AI
                         processes ended, the attempts invalidated, the open / review nodes pending, idle (stopped)

* No handler registered: the port raises (fails closed, as ``run_scope_ports``) — a run step rolls back instead of
  inventing a run state.
* A handler exception propagates: the callers run inside a run step's Flow guard or a run read.
* One handler per port. Registering again replaces it (startup may run more than once in a process).
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

SETTLE = "settle"
SETTLE_PLAN = "settle_plan"
COMMAND_OF = "command_of"
RECORD_COMMAND = "record_command"
RECORD_STEP_TARGETS = "record_step_targets"
REQUIRE_EDITABLE = "require_editable"
PROTECT_DEFINITION = "protect_definition"
PROTECT_PLACEMENT = "protect_placement"
ADOPT_REVISION = "adopt_revision"
STOP = "stop"
PORT_NAMES = (SETTLE, SETTLE_PLAN, COMMAND_OF, RECORD_COMMAND, RECORD_STEP_TARGETS,
              REQUIRE_EDITABLE, PROTECT_DEFINITION, PROTECT_PLACEMENT, ADOPT_REVISION, STOP)

_handlers: dict[str, Callable[..., Any]] = {}
_lock = threading.Lock()


def register(name: str, handler: Callable[..., Any]) -> None:
    if name not in PORT_NAMES:
        raise ValueError(f"unknown run state port: {name}")
    if not callable(handler):
        raise TypeError(f"run state port {name} handler is not callable")
    with _lock:
        _handlers[name] = handler


def unregister(name: str) -> None:
    with _lock:
        _handlers.pop(name, None)


def registered(name: str) -> bool:
    with _lock:
        return name in _handlers


def _handler(name: str) -> Callable[..., Any]:
    with _lock:
        handler = _handlers.get(name)
    if handler is None:
        raise RuntimeError(f"Graph run state port {name} is not registered")
    return handler


def require_editable(flow_id: str, definition=None, *, candidate=None):
    """``definition`` (nodes, edges): True when a running / paused run takes a save that only deletes discarded
    cards (and bypasses them with new arrows); ``candidate`` (node keys, edge ids, new arrows ``(source, target,
    condition)`` of the request): True when it may be one; otherwise the run lock as before."""
    if candidate is not None:
        return _handler(REQUIRE_EDITABLE)(flow_id, candidate=candidate)
    if definition is None:
        return _handler(REQUIRE_EDITABLE)(flow_id)
    return _handler(REQUIRE_EDITABLE)(flow_id, definition=definition)


def protect_definition(flow_id: str, nodes: list, edges: list, *, restore_missing=False) -> None:
    if restore_missing:
        _handler(PROTECT_DEFINITION)(flow_id, nodes, edges, restore_missing=True)
    else:
        _handler(PROTECT_DEFINITION)(flow_id, nodes, edges)


def protect_placement(flow_id: str, nodes: list, edges: list) -> None:
    """card attach rule (requirement 3.5), next to ``protect_definition``: a new arrow out of a card whose next
    card has started is refused (409 ``graph_anchor_closed``). Not registered (an isolated harness): nothing to check."""
    if registered(PROTECT_PLACEMENT):
        _handler(PROTECT_PLACEMENT)(flow_id, nodes, edges)


def adopt_revision(group: dict, run: dict, actor: str, jobs: list, *, keep_step: bool = False,
                   judge_idle: bool = False) -> bool:
    """``judge_idle`` (an idle run's draft save adoption): the idle reason follows the adopted definition, judged
    before the adoption's event is made (``revision.adopt_revision``)."""
    options = {}
    if keep_step:
        options["keep_step"] = True
    if judge_idle:
        options["judge_idle"] = True
    return _handler(ADOPT_REVISION)(group, run, actor, jobs, **options)


def settle(ctx: Any) -> None:
    _handler(SETTLE)(ctx)


def settle_plan(ctx: Any) -> Optional[tuple]:
    return _handler(SETTLE_PLAN)(ctx)


def command_of(run: dict, mode: Optional[str]) -> Optional[str]:
    return _handler(COMMAND_OF)(run, mode)


def record_command(ctx: Any, mode: str, subflow_key: Optional[str] = None) -> None:
    if subflow_key is not None:
        _handler(RECORD_COMMAND)(ctx, mode, subflow_key)
    else:
        _handler(RECORD_COMMAND)(ctx, mode)


def record_step_targets(ctx: Any, mode: str, decision: Any, rerequested: Any = ()) -> None:
    if rerequested:
        _handler(RECORD_STEP_TARGETS)(ctx, mode, decision, list(rerequested))
    else:
        _handler(RECORD_STEP_TARGETS)(ctx, mode, decision)


def stop(group: dict, run_id: str, reason: Optional[str], user_id: str) -> dict:
    return _handler(STOP)(group, run_id, reason, user_id)
