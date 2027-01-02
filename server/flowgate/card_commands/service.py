"""Command card service: the card's command list, its runs and the Canvas summary.

A person registers the commands and starts a run by hand; the Graph run starts one when the card opens
(``engine.start_from_run``). One run per card at a time: a second start while one is going on is refused. A run is
recorded whatever its end and never replaces an earlier record. A run the Graph run started ends with that run's Stop
and with the card's discard (``interrupted``); one a person started does not.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from flowgate.infra.db.connection import get_store
from flowgate.shared import locale as request_locale
from flowgate.flow.graph.model.graph_model import COMMAND_NODE_TYPE
from flowgate.flow.graph.canvas import canvas_events
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run import command_node_service
from flowgate.flow.graph.canvas.flow_guard import in_guard_order, with_flow_guard

from flowgate.card_commands import repository, runner
from flowgate.flow.card.settings import repository as card_repository

_log = logging.getLogger(__name__)

COMMANDS_MAX = 50
COMMAND_MAX_LEN = 2000
CWD_MAX_LEN = 500
TIMEOUT_MIN_SEC, TIMEOUT_MAX_SEC, TIMEOUT_DEFAULT_SEC = 1, 3600, 300
RUNS_SHOWN = 30
TRIGGER_MANUAL, TRIGGER_FLOW = "manual", "flow"
_COMMAND_KEYS = {"command", "cwd", "timeout_seconds", "on_failure"}
CANVAS_REASON = "settings"
CARD_NOT_OPEN = "run_not_running"
CARD_DISCARDED = "card_discarded"
COMMANDS_RUNNING = "commands_running"


def _card(flow_id: str, node_key: str) -> dict:
    node = card_repository.card_node(flow_id, node_key)
    if node is None:
        raise GraphApiError(404, "node_not_found", {"flow_id": flow_id, "node_key": node_key},
                            message="The card does not exist.")
    if node.get("node_type") != COMMAND_NODE_TYPE:
        raise GraphApiError(409, "node_not_command_card", {"node_key": node_key, "node_type": node.get("node_type")},
                            message="This card is not a command card.")
    return node


def _require_store(flow_id: str) -> None:
    if not repository.available():
        raise GraphApiError(409, "command_cards_unavailable", {"flow_id": flow_id},
                            message="Command cards are not available on this server yet.")


def parse_commands(raw: Any) -> tuple[list[dict], list[dict]]:
    """``(commands, errors)`` of a request's ``commands``: every item checked, defaults filled in."""
    if not isinstance(raw, list):
        return [], [{"field": "commands", "reason": "not_a_list"}]
    if len(raw) > COMMANDS_MAX:
        return [], [{"field": "commands", "reason": f"more_than:{COMMANDS_MAX}"}]
    out, errors = [], []
    for i, item in enumerate(raw):
        f = f"commands[{i}]"
        if not isinstance(item, dict):
            errors.append({"field": f, "reason": "not_an_object"})
            continue
        errors += [{"field": f"{f}.{key}", "reason": "unknown_field"} for key in sorted(set(item) - _COMMAND_KEYS)]
        line = item.get("command")
        if not isinstance(line, str) or not line.strip() or len(line) > COMMAND_MAX_LEN or any(
                ord(ch) < 32 for ch in line):
            errors.append({"field": f"{f}.command", "reason": "invalid_command"})
        else:
            try:
                if not runner.split(line.strip()):
                    errors.append({"field": f"{f}.command", "reason": "invalid_command"})
            except ValueError:
                errors.append({"field": f"{f}.command", "reason": "unbalanced_quote"})
        cwd = item.get("cwd", ".")
        if cwd is None or cwd == "":
            cwd = "."
        if (not isinstance(cwd, str) or len(cwd) > CWD_MAX_LEN or "\0" in cwd or Path(cwd).is_absolute()
                or cwd[1:2] == ":" or ".." in Path(cwd).parts):
            errors.append({"field": f"{f}.cwd", "reason": "invalid_cwd"})
        timeout = item.get("timeout_seconds", TIMEOUT_DEFAULT_SEC)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not TIMEOUT_MIN_SEC <= timeout <= TIMEOUT_MAX_SEC:
            errors.append({"field": f"{f}.timeout_seconds", "reason": f"not_in:{TIMEOUT_MIN_SEC}..{TIMEOUT_MAX_SEC}"})
        on_failure = item.get("on_failure", runner.STOP)
        if on_failure not in (runner.STOP, runner.CONTINUE):
            errors.append({"field": f"{f}.on_failure", "reason": "not_one_of:stop,continue"})
        if not errors:
            out.append({"command": line.strip(), "cwd": cwd, "timeout_seconds": timeout, "on_failure": on_failure})
    return ([] if errors else out), errors


def run_summary(run: Optional[dict]) -> Optional[dict]:
    """The short form of a run the Canvas card and the Inspector line show."""
    if run is None:
        return None
    current = next((r["index"] for r in run["results"] if r.get("status") == runner.RUNNING), None)
    return {"command_run_id": run["command_run_id"], "run_no": run["run_no"], "status": run["status"],
            "total": run["total"], "succeeded": run["succeeded"], "stopped_at": run["stopped_at"],
            "current": current, "trigger": run["trigger_kind"], "started_at": run["started_at"],
            "finished_at": run["finished_at"]}


def run_wire(run: dict) -> dict:
    return {**run_summary(run), "requested_by": run["requested_by"], "graph_run_id": run["graph_run_id"],
            "results": run["results"]}


def summary(flow_id: str, node_key: str) -> dict:
    """``{count, first, last_run}`` of one card (the Canvas node's ``commands`` block)."""
    items, _version = repository.commands(flow_id, node_key)
    last = repository.runs(flow_id, node_key, 1)
    return {"count": len(items), "first": items[0]["command"] if items else None,
            "last_run": run_summary(last[0] if last else None)}


def read(group: dict, node_key: str, editable: bool) -> dict:
    flow_id = group["group_id"]
    _card(flow_id, node_key)
    items, version = repository.commands(flow_id, node_key)
    last = repository.runs(flow_id, node_key, 1)
    busy = bool(last) and last[0]["status"] == repository.RUNNING
    return {"flow_id": flow_id, "node_key": node_key, "commands": items, "version": version,
            "editable": editable, "running": busy, "last_run": run_summary(last[0] if last else None)}


def write(group: dict, node_key: str, items: list[dict], expected_version: Optional[int], user_id: str,
          origin_client_id: Optional[str] = None) -> dict:
    """Replace the card's command list. Refused while the card's commands run and when the list changed since the
    screen read it (``expected_version``)."""
    flow_id = group["group_id"]
    _require_store(flow_id)

    def body() -> None:
        _card(flow_id, node_key)
        if repository.running(flow_id, node_key) is not None:
            raise GraphApiError(409, COMMANDS_RUNNING, {"node_key": node_key},
                                message="The card's commands are running. Change them after the run ends.")
        version = repository.commands(flow_id, node_key)[1]
        if expected_version is not None and expected_version != version:
            raise GraphApiError(409, "commands_changed", {"node_key": node_key, "version": version},
                                message="The command list was changed elsewhere. Read it again.")
        repository.put_commands(flow_id, node_key, items, user_id)
        canvas_events.publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id,
                                             reason=CANVAS_REASON, actor_user_id=user_id,
                                             origin_client_id=None, node_keys=[node_key])

    with_flow_guard(flow_id, body)
    return read(group, node_key, True)


def history(group: dict, node_key: str) -> dict:
    flow_id = group["group_id"]
    _card(flow_id, node_key)
    return {"flow_id": flow_id, "node_key": node_key,
            "runs": [run_wire(run) for run in repository.runs(flow_id, node_key, RUNS_SHOWN)]}


WORKTREE_TRIGGER = "command_card"


def _worktree(project_id: Optional[str], flow_id: str) -> tuple[Optional[Path], str]:
    """``(folder the commands run in, why there is none)``.

    A git-integrated Flow runs in its group worktree, made here first when it is not there yet (the same
    ``ensure_worktree`` an AI card's start does). A project without Git integration runs in its base source folder,
    as its AI cards do. Never raises: a run without a folder records the reason on its first command.
    """
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.storage import paths as storage_paths
    try:
        path, reason = git_service.effective_src_root_ex(project_id, flow_id)
        if path is None and reason == git_service.SRC_ROOT_INTEGRATION_OFF:
            base = storage_paths.resolve_project_src_root(project_id)
            if base is not None and Path(base).is_dir():
                return Path(base), ""
            return None, "project_source_missing"
        if path is None and project_id and reason != git_service.SRC_ROOT_NO_GROUP:
            outcome = git_service.ensure_worktree(project_id, git_service._module_of(flow_id), flow_id,
                                                  trigger=WORKTREE_TRIGGER)
            path, reason = git_service.effective_src_root_ex(project_id, flow_id)
            if path is None and outcome != "ok":
                state = git_service.db_git.get_state(flow_id) or {}
                reason = state.get("provision_error") or reason
    except Exception:  # noqa: BLE001 - the run records that it had no folder to run in
        _log.warning("command card worktree lookup failed flow=%s", flow_id, exc_info=True)
        return None, "lookup_failed"
    if path:
        return Path(path), ""
    return None, str(reason or "worktree_missing")


def _publish(project_id: Optional[str], flow_id: str, node_key: str, user_id: Optional[str]) -> None:
    try:
        canvas_events.publish_canvas_changed(project_id=project_id, flow_id=flow_id, reason=CANVAS_REASON,
                                             actor_user_id=user_id, origin_client_id=None, node_keys=[node_key])
    except Exception:  # noqa: BLE001 - a missed screen refresh never changes the run
        _log.warning("command card canvas event failed flow=%s node=%s", flow_id, node_key, exc_info=True)


def _discarded(flow_id: str, node_key: str) -> bool:
    from flowgate.flow.graph.run import discard
    return node_key in discard.discarded(flow_id)


def to_end(run: dict) -> bool:
    """A run a Graph run started is to end: that Graph run was stopped, or the card was discarded, also when that
    discard is cancelled again (its command was cancelled already). Read from the database only, so it does not matter
    which server the Stop or the discard came to."""
    if run["graph_run_id"] is None:
        return False
    return (repository.asked_to_end(run["command_run_id"]) or command_node_service.stopped(run["graph_run_id"])
            or _discarded(run["group_id"], run["node_key"]))


def close_run(run: dict, status: str, results: list, succeeded: int, stopped_at: Optional[int]) -> str:
    """Write the end of ``run`` and answer the status written. A run a Graph run started is closed in order with its
    Stop and with the card's discard (``in_guard_order``): it either ended before that began, or it is ``interrupted``
    whatever its commands did. While the lock that gives this order is not to be had, the record waits for it."""
    def body() -> str:
        end, at = status, stopped_at
        if to_end(run):
            end, at = repository.INTERRUPTED, None
        repository.finish_run(run["command_run_id"], end, results, succeeded, at)
        return end

    if run["graph_run_id"] is not None:
        return in_guard_order(run["group_id"], body)
    with get_store().transaction():
        return body()


def registering(flow_id: str, graph_run_id: Optional[str], ends: Optional[Callable[[], bool]] = None) -> Callable:
    """``runner.run``'s ``register``. For a run a Graph run started, the look at its Stop and the registration are one
    step in order with the Stop: either the Stop began first and nothing is registered, or the Stop finds the request
    and ends it (``engine.ask_cancel``). The card's discard keeps the same order (``engine.ask_cancel_card``). ``ends``:
    the look, the Stop's alone when left out."""
    ends = ends or (lambda: command_node_service.stopped(graph_run_id))

    def register(enqueue: Callable[[], dict]) -> Optional[dict]:
        if graph_run_id is None:
            return enqueue()
        return in_guard_order(flow_id, lambda: None if ends() else enqueue())

    return register


def _execute(run: dict, items: list[dict], project_id: Optional[str], on_end, locale: str = "ko") -> None:
    flow_id, node_key, run_id = run["group_id"], run["node_key"], run["command_run_id"]
    results = run["results"]
    status, succeeded, stopped_at = repository.FAILED, 0, 1 if items else None
    try:
        def progress(current: list, done: int) -> None:
            with get_store().transaction():
                repository.save_progress(run_id, current, done)
            _publish(project_id, flow_id, node_key, run["requested_by"])

        folder, missing = _worktree(project_id, flow_id)
        status, succeeded, stopped_at = runner.run(items, results, folder, progress, missing,
                                                   runner.source_ref(run_id), project_id=project_id,
                                                   group_id=flow_id, run_id=run_id,
                                                   stopped=lambda: to_end(run),
                                                   register=registering(flow_id, run["graph_run_id"],
                                                                        lambda: to_end(run)),
                                                   locale=locale)
    except Exception:  # noqa: BLE001 - the record must end whatever broke
        _log.exception("command card run failed flow=%s node=%s run=%s", flow_id, node_key, run_id)
    finally:
        status = close_run(run, status, results, succeeded, stopped_at)
        try:
            on_end(flow_id, node_key, project_id, status, run["graph_run_id"])
        except Exception:  # noqa: BLE001 - the run's record stands; the card is completed by the next run
            _log.exception("command card completion failed flow=%s node=%s run=%s", flow_id, node_key, run_id)
        _publish(project_id, flow_id, node_key, run["requested_by"])


def start(flow_id: str, node_key: str, project_id: Optional[str], trigger: str, user_id: Optional[str],
          graph_run_id: Optional[str] = None, wait: bool = False) -> dict:
    """Start a run of the card's commands and answer its record (still running unless ``wait``). 409
    ``commands_running`` when one is going on. ``graph_run_id``: the Graph run that opened the card; 409
    ``run_not_running`` when it was stopped since (the card is not open in it any more), 409 ``card_discarded`` when
    the card was discarded since."""
    from flowgate.card_commands import engine
    _require_store(flow_id)

    def body() -> tuple[dict, list]:
        _card(flow_id, node_key)
        if graph_run_id is not None and command_node_service.open_command_node(flow_id, node_key) != graph_run_id:
            raise GraphApiError(409, CARD_NOT_OPEN, {"node_key": node_key, "run_id": graph_run_id},
                                message="The run that opened the card was stopped.")
        if graph_run_id is not None and _discarded(flow_id, node_key):
            raise GraphApiError(409, CARD_DISCARDED, {"node_key": node_key, "run_id": graph_run_id},
                                message="The card was discarded.")
        if repository.running(flow_id, node_key) is not None:
            raise GraphApiError(409, COMMANDS_RUNNING, {"node_key": node_key},
                                message="The card's commands are already running.")
        items = repository.commands(flow_id, node_key)[0]
        return repository.insert_run(flow_id, node_key, graph_run_id, trigger, user_id,
                                     runner.blank_results(items)), items

    run, items = with_flow_guard(flow_id, body)
    engine.run_started(flow_id, node_key, project_id)
    _publish(project_id, flow_id, node_key, user_id)
    # Read here: the commands' thread has no request. A start outside one is ko.
    locale = request_locale.current_locale()
    if wait:
        _execute(run, items, project_id, engine.run_ended, locale)
        return run_wire(repository.by_id(run["command_run_id"]))
    threading.Thread(target=_execute, args=(run, items, project_id, engine.run_ended, locale), daemon=True,
                     name=f"command-card-{run['command_run_id']}").start()
    return run_wire(run)
