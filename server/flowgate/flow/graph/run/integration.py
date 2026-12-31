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
from flowgate.shared import ai_run_ports

from flowgate.flow.graph.run import command, editing, revision
from flowgate.flow.graph.run.execution import settle


def register() -> None:
    register_ai_run_ports()
    from flowgate.flow.graph.run.execution import service as execution
    from flowgate.flow.graph.run import stop
    execution.register()
    from flowgate.flow.graph.run.source_card import job as source_card_job
    source_card_job.install()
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


def register_ai_run_ports() -> None:
    ai_run_ports.register(ai_run_ports.RUN_RECORD, _run_record)
    ai_run_ports.register(ai_run_ports.STORED_RUN, _stored_run)
    ai_run_ports.register(ai_run_ports.ACTIVE_LEASE, _active_lease)
    ai_run_ports.register(ai_run_ports.START_RUN, _start_run)
    ai_run_ports.register(ai_run_ports.API_BASE_URL, _api_base_url)
    ai_run_ports.register(ai_run_ports.GROUP, _group)
    ai_run_ports.register(ai_run_ports.COMMAND_ACCESS, _command_access)
    ai_run_ports.register(ai_run_ports.NOTE_TEST_RECORD, _note_test_record)
    ai_run_ports.register(ai_run_ports.NOTE_REVIEW_SUBMISSION, _note_review_submission)
    ai_run_ports.register(ai_run_ports.SCENARIO_ONLY, _scenario_only)
    ai_run_ports.register(ai_run_ports.CASE_REVIEW_END, _case_review_end)
    ai_run_ports.register(ai_run_ports.ON_TEST_CARD, _on_test_card)
    ai_run_ports.register(ai_run_ports.API_ONLY_REFUSAL, _api_only_refusal)
    ai_run_ports.register(ai_run_ports.NEW_SCENARIO_REFUSAL, _new_scenario_refusal)
    ai_run_ports.register(ai_run_ports.SOURCE_CHANGES, _source_changes)
    ai_run_ports.register(ai_run_ports.BASE_PULLED, _base_pulled)
    ai_run_ports.register(ai_run_ports.CARD_QUESTIONS, _card_questions)
    ai_run_ports.register(ai_run_ports.FLOW_WRITE, _flow_write)


def _run_record(run_id):
    from flowgate.ai.invoke import service as ai
    return ai.get_run_record(run_id)


def _stored_run(run_id):
    from flowgate.ai.invoke.repository import ai_invoke_runs
    return ai_invoke_runs.get(run_id)


def _active_lease(group_id):
    from flowgate.ai.invoke.repository import group_ai_leases
    return group_ai_leases.get_active(group_id)


def _start_run(**kwargs):
    from flowgate.ai.invoke import service as ai
    return ai.start_run(**kwargs)


def _api_base_url(user_id):
    from flowgate.flow.graph.engine.nodes import ai_node_starter
    return ai_node_starter.api_base_url(user_id)


def _group(group_id):
    from flowgate.workspace.project.repository import groups
    return groups.get_by_id(group_id)


def _command_access(auth):
    from flowgate.ai.source.tools import registry as tool_registry
    return tool_registry.command_access_for_token(auth)


def _note_test_record(auth, ts_id, kind):
    from flowgate.ai.invoke.engine import runtime as ai_runtime
    return ai_runtime.note_test_record_progress(auth, ts_id, kind)


def _note_review_submission(run_id, rejection):
    from flowgate.ai.invoke.engine import runtime as ai_runtime
    return ai_runtime.record_review_submission_rejection(run_id, rejection)


def _scenario_only(doc):
    from flowgate.flow.card.settings import test_cycle
    return test_cycle.scenario_only(doc)


def _case_review_end(doc, ai_run_id):
    from flowgate.flow.card.settings import test_cycle
    return test_cycle.review_end(doc, ai_run_id)


def _on_test_card(doc):
    from flowgate.flow.card.settings import test_cycle
    return test_cycle.on_test_card(doc)


def _api_only_refusal(doc):
    from flowgate.flow.card.settings import test_cycle
    return test_cycle.api_only_refusal(doc)


def _new_scenario_refusal(token_rec):
    from flowgate.flow.card.settings import test_cycle
    return test_cycle.new_scenario_refusal(token_rec)


def _source_changes(scenario):
    from flowgate.flow.card.scenario import changed_source
    return changed_source.source_changes(scenario)


def _base_pulled(group_id):
    from flowgate.flow.graph.run.source_card import entry
    entry.base_pulled(group_id)


def _card_questions(flow_id, waiting):
    from flowgate.flow.graph.canvas import question_marks
    return question_marks.shown_items(flow_id, waiting)


def _flow_write(flow_id, body, *, gone, busy, before=None):
    from flowgate.flow.graph.canvas import flow_guard
    from flowgate.flow.graph.engine.errors import FlowLockTimeout, FlowNotFound
    try:
        return flow_guard.with_flow_write(flow_id, body, before)
    except FlowNotFound:
        raise gone from None
    except FlowLockTimeout:
        raise busy from None


def unregister() -> None:
    from flowgate.flow.graph.ports import graph_execution_hooks, graph_source_hooks
    graph_execution_hooks.unregister()
    graph_source_hooks.unregister()
    for name in ports.PORT_NAMES:
        ports.unregister(name)
    for name in ai_run_ports.PORT_NAMES:
        ai_run_ports.unregister(name)
