"""The Graph run's side of a command card.

- ``start_from_run`` (``graph_execution_hooks`` ``start_node_commands``): the run opened the card, so its commands
  start, after the opening's commit.
- ``run_started`` / ``run_ended``: a run of the commands began or ended. When the card is open in the Flow's active
  run, a start clears an earlier failure, a success completes the card (what follows it opens) and a stop leaves it
  open with an error code. A run a person starts on a card that is not open changes no Graph state.
- ``working`` (the settlement): a Graph run whose command card still runs is not idle.
- ``running_of_graph_run`` / ``ask_cancel`` / ``cancel_graph_run`` (the Graph run's Stop): the command runs it started
  are cancelled and waited for; ``run_ended`` lets a Stop that waits for one go on.
- ``ask_cancel_card`` / ``cancel_asked`` (``graph_execution_hooks``, the card's discard): the command run the Graph run
  started on that card is cancelled; one a person started goes on.
- ``recover`` (server start): rows a dead server left running are closed as interrupted.
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

from flowgate.infra.db.conflicts import locking_reads_see_latest
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run import command_node_service

from flowgate.card_commands import repository, runner, service

_log = logging.getLogger(__name__)
COMPLETING = (repository.SUCCEEDED, repository.PARTIAL)


def start_from_run(job: dict) -> None:
    try:
        service.start(job["flow_id"], job["node_key"], job.get("project_id"), service.TRIGGER_FLOW, None,
                      graph_run_id=job.get("run_id"))
    except Exception as exc:  # noqa: BLE001 - the card stays open, marked failed, and a person can run it again
        refused = exc.code if isinstance(exc, GraphApiError) else None
        if refused == service.CARD_NOT_OPEN:
            _log.info("command card not started, its run was stopped flow=%s node=%s", job["flow_id"], job["node_key"])
            return
        if refused == service.COMMANDS_RUNNING:
            # The card stays open and working: the end of the commands going on completes or fails it (``run_ended``).
            _log.info("command card not started, its commands already run flow=%s node=%s", job["flow_id"],
                      job["node_key"])
            return
        code = command_node_service.FAILED_CODE
        if refused == service.CARD_DISCARDED:
            _log.info("command card not started, it was discarded flow=%s node=%s", job["flow_id"], job["node_key"])
            code = command_node_service.INTERRUPTED_CODE
        else:
            _log.exception("command card start failed flow=%s node=%s", job.get("flow_id"), job.get("node_key"))
        try:
            command_node_service.failed(job["run_id"], job["node_key"], job.get("project_id"), code)
        except Exception:  # noqa: BLE001
            _log.exception("command card failure mark failed node=%s", job.get("node_key"))


def run_started(flow_id: str, node_key: str, project_id: Optional[str]) -> None:
    run_id = command_node_service.open_command_node(flow_id, node_key)
    if run_id is not None:
        command_node_service.started(run_id, node_key, project_id)


def run_ended(flow_id: str, node_key: str, project_id: Optional[str], status: str,
              graph_run_id: Optional[str] = None) -> None:
    """``graph_run_id``: the Graph run that started the commands; its Stop, when one waits for them, goes on."""
    try:
        _settle_card(flow_id, node_key, project_id, status)
    finally:
        if graph_run_id is not None:
            from flowgate.flow.graph.run import stop
            stop.on_execution_finished(flow_id, graph_run_id)


def _settle_card(flow_id: str, node_key: str, project_id: Optional[str], status: str) -> None:
    run_id = command_node_service.open_command_node(flow_id, node_key)
    if run_id is None:
        return
    if status in COMPLETING:
        command_node_service.succeeded(run_id, node_key, project_id)
    else:
        code = (command_node_service.INTERRUPTED_CODE if status == repository.INTERRUPTED
                else command_node_service.FAILED_CODE)
        command_node_service.failed(run_id, node_key, project_id, code)


def working(graph_run_id: str) -> bool:
    return bool(repository.running_of_graph_run(graph_run_id))


def running_of_graph_run(graph_run_id: str) -> list[str]:
    """The ids of the command runs the Graph run started that have not ended."""
    return repository.running_of_graph_run(graph_run_id)


def ask_cancel(graph_run_id: str) -> list[str]:
    """Inside the Stop's first transaction: the commands registered for the Graph run's command runs end or are asked to
    end with the Stop's own commit, so none starts after it. Returns the requests for ``cancel_graph_run``."""
    from flowgate.infra.process import command_queue
    # The queue's workers claim the requests outside this transaction, also since its first read.
    with locking_reads_see_latest():
        return [request_id for command_run_id in repository.running_of_graph_run(graph_run_id)
                for request_id in command_queue.ask_cancel_source(runner.source_ref(command_run_id))]


def ask_cancel_card(flow_id: str, node_key: str) -> list[str]:
    """Inside the transaction that discards the card: as ``ask_cancel``, for the command run a Graph run started on it.
    The run itself is asked to end too (``repository.ask_to_end``), so no later command of its list starts, on whichever
    server it goes on and also when the discard is cancelled at once. Returns the requests for ``cancel_asked``; none
    for a run a person started."""
    from flowgate.infra.process import command_queue
    run = repository.running(flow_id, node_key)
    if run is None or run["graph_run_id"] is None:
        return []
    # The run saves its progress and its commands are claimed outside the guard, also since this read.
    with locking_reads_see_latest():
        repository.ask_to_end(run["command_run_id"])
        return command_queue.ask_cancel_source(runner.source_ref(run["command_run_id"]))


def cancel_asked(asked: Iterable[str]) -> None:
    """After that commit, outside every guard: the workers of the requests ``asked`` to end are told now."""
    from flowgate.infra.process import command_queue
    command_queue.cancel_requests(asked)


def cancel_graph_run(graph_run_id: str, asked: Iterable[str] = ()) -> None:
    """End the commands of the runs the Graph run started: first the requests ``asked`` to end (``ask_cancel``), whose
    workers are told now. Called again while the Stop waits: one not asked yet is cancelled too, one already asked to
    end is left to it."""
    from flowgate.infra.process import command_queue, command_runs
    command_queue.cancel_requests(asked)
    for command_run_id in repository.running_of_graph_run(graph_run_id):
        source = runner.source_ref(command_run_id)
        if any(not request.get("cancel_requested") for request in command_runs.by_source(source)):
            command_queue.cancel_source(source)


def wire(flow_id: str, node_key: str) -> Optional[dict]:
    """``graph_execution_hooks`` ``command_card_wire``: the Canvas node's ``commands`` block."""
    try:
        return service.summary(flow_id, node_key)
    except Exception:  # noqa: BLE001 - the Canvas read stands without the block
        _log.warning("command card summary failed flow=%s node=%s", flow_id, node_key, exc_info=True)
        return None


def cancel_left_requests() -> int:
    """cancel the queue requests of the rows a dead server left running, so none runs again. Called before
    the command queue starts (``lifecycle.recover_git_sessions``) and again by ``recover``."""
    from flowgate.infra.process import command_queue
    cancelled = 0
    for run in repository.left_running():
        try:
            cancelled += len(command_queue.cancel_source(runner.source_ref(run["command_run_id"])))
        except Exception:  # noqa: BLE001 - the queue's own recovery and wait limit still end them
            _log.warning("command card requests not cancelled run=%s", run["command_run_id"], exc_info=True)
    return cancelled


def recover() -> int:
    """Close the rows a dead server left running; their cards, when open in a run, are marked interrupted."""
    cancel_left_requests()
    closed = 0
    for run in repository.left_running():
        results = run["results"]
        for entry in results:
            if entry.get("status") == "running":
                entry["status"] = "failed"
                entry["finished_at"] = repository.now()
                entry["output_tail"] = runner.INTERRUPTED_TEXT
                entry["error_code"] = command_node_service.INTERRUPTED_CODE
            elif entry.get("status") == "pending":
                entry["status"] = "skipped"
        with get_store().transaction():
            repository.finish_run(run["command_run_id"], repository.INTERRUPTED, results, int(run["succeeded"] or 0),
                                  None)
        closed += 1
        try:
            run_ended(run["group_id"], run["node_key"], None, repository.INTERRUPTED, run["graph_run_id"])
        except Exception:  # noqa: BLE001 - the record is closed; the card is settled by its next run
            _log.warning("command card recovery could not mark node=%s", run["node_key"], exc_info=True)
    return closed
