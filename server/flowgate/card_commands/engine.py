"""The Graph run's side of a command card.

- ``start_from_run`` (``graph_execution_hooks`` ``start_node_commands``): the run opened the card, so its commands
  start, after the opening's commit.
- ``run_started`` / ``run_ended``: a run of the commands began or ended. When the card is open in the Flow's active
  run, a start clears an earlier failure, a success completes the card (what follows it opens) and a stop leaves it
  open with an error code. A run a person starts on a card that is not open changes no Graph state.
- ``working`` (the settlement): a Graph run whose command card still runs is not idle.
- ``recover`` (server start): rows a dead server left running are closed as interrupted.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.engine.run import command_node_service

from flowgate.card_commands import repository, runner, service

_log = logging.getLogger(__name__)
COMPLETING = (repository.SUCCEEDED, repository.PARTIAL)


def start_from_run(job: dict) -> None:
    try:
        service.start(job["flow_id"], job["node_key"], job.get("project_id"), service.TRIGGER_FLOW, None,
                      graph_run_id=job.get("run_id"))
    except Exception:  # noqa: BLE001 - the card stays open, marked failed, and a person can run it again
        _log.exception("command card start failed flow=%s node=%s", job.get("flow_id"), job.get("node_key"))
        try:
            command_node_service.failed(job["run_id"], job["node_key"], job.get("project_id"))
        except Exception:  # noqa: BLE001
            _log.exception("command card failure mark failed node=%s", job.get("node_key"))


def run_started(flow_id: str, node_key: str, project_id: Optional[str]) -> None:
    run_id = command_node_service.open_command_node(flow_id, node_key)
    if run_id is not None:
        command_node_service.started(run_id, node_key, project_id)


def run_ended(flow_id: str, node_key: str, project_id: Optional[str], status: str) -> None:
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
    return repository.running_of_graph_run(graph_run_id)


def wire(flow_id: str, node_key: str) -> Optional[dict]:
    """``graph_execution_hooks`` ``command_card_wire``: the Canvas node's ``commands`` block."""
    try:
        return service.summary(flow_id, node_key)
    except Exception:  # noqa: BLE001 - the Canvas read stands without the block
        _log.warning("command card summary failed flow=%s node=%s", flow_id, node_key, exc_info=True)
        return None


def cancel_left_requests() -> int:
    """F127-8: cancel the queue requests of the rows a dead server left running, so none runs again. Called before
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
            run_ended(run["group_id"], run["node_key"], None, repository.INTERRUPTED)
        except Exception:  # noqa: BLE001 - the record is closed; the card is settled by its next run
            _log.warning("command card recovery could not mark node=%s", run["node_key"], exc_info=True)
    return closed
