"""Run state port handlers: how the Graph workflow reaches this package.

``flowgate.flow.graph.ports.run_state_ports`` defines the ports; the composition root
(``startup.py``) calls :func:`register` once at startup.

    settle               after a step: whether the run goes on (``settle.settle_run``)
    settle_plan          a run read: whether a settle has anything to do (``settle.settle_plan``)
    command_of           the command a paused / idle run goes on with (``command.command_of``)
    record_command       the new command, before its run status event (``command.record_command``)
    record_step_targets  a step's targets (``command.record_step_targets``)
    stop the earlier implementation Stop (``stop.stop_run``)
"""
from __future__ import annotations

from flowgate.flow.graph.ports import run_state_ports as ports

from flowgate.flow.graph.run import command, editing, revision
from flowgate.flow.graph.run.execution import settle


def register() -> None:
    from flowgate.flow.graph.run.execution import service as execution
    from flowgate.flow.graph.run import stop
    execution.register()
    ports.register(ports.STOP, stop.stop_run)
    ports.register(ports.REQUIRE_EDITABLE, editing.require_editable)
    ports.register(ports.PROTECT_DEFINITION, editing.protect_definition)
    ports.register(ports.PROTECT_PLACEMENT, editing.protect_placement)
    ports.register(ports.ADOPT_REVISION, revision.adopt_revision)
    ports.register(ports.SETTLE, settle.settle_run)
    ports.register(ports.SETTLE_PLAN, settle.settle_plan)
    ports.register(ports.COMMAND_OF, command.command_of)
    ports.register(ports.RECORD_COMMAND, command.record_command)
    ports.register(ports.RECORD_STEP_TARGETS, command.record_step_targets)


def unregister() -> None:
    from flowgate.flow.graph.ports import graph_execution_hooks, graph_source_hooks
    graph_execution_hooks.unregister()
    graph_source_hooks.unregister()
    for name in ports.PORT_NAMES:
        ports.unregister(name)
