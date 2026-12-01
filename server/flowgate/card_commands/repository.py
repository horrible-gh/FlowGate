"""Command card store (migration 216).

``graph_node_commands`` holds one row per card: the ordered command list as JSON and a version that moves with every
change. ``graph_node_command_runs`` holds one row per run of that list; a new run gets the card's next ``run_no`` and
never replaces an earlier row. Rows are keyed by node key like the card settings, so a card keeps them whether it is
only in the draft or in confirmed revisions.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Optional

from modules.flow_gate.db.connection import get_store

COMMANDS_TABLE = "graph_node_commands"
RUNS_TABLE = "graph_node_command_runs"
RUNNING, SUCCEEDED, PARTIAL, FAILED, INTERRUPTED = "running", "succeeded", "partial", "failed", "interrupted"
_RUN_COLUMNS = ("command_run_id, group_id, node_key, run_no, graph_run_id, trigger_kind, status, total, succeeded, "
                "stopped_at, requested_by, started_at, finished_at, results_json")


def now() -> str:
    """ISO 8601 UTC with milliseconds, like the other Graph rows."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def available() -> bool:
    """False until migration 216 is applied."""
    return get_store().table_exists(RUNS_TABLE)


def _list(raw) -> list:
    try:
        value = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def commands(flow_id: str, node_key: str) -> tuple[list, int]:
    """``(commands, version)`` of one card; a card nobody saved has no commands and version 0."""
    if not available():
        return [], 0
    row = get_store()._fetch_one(
        "SELECT commands_json, version FROM graph_node_commands WHERE group_id = ? AND node_key = ?",
        [flow_id, node_key])
    return (_list(row["commands_json"]), int(row["version"])) if row else ([], 0)


def put_commands(flow_id: str, node_key: str, items: list, by: Optional[str]) -> int:
    """Replace the card's list inside the caller's Flow guard; the new version."""
    store = get_store()
    version = commands(flow_id, node_key)[1] + 1
    store._execute("DELETE FROM graph_node_commands WHERE group_id = ? AND node_key = ?", [flow_id, node_key])
    store._execute(
        "INSERT INTO graph_node_commands (group_id, node_key, commands_json, version, updated_at, updated_by) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [flow_id, node_key, json.dumps(items, ensure_ascii=False), version, now(), by])
    return version


def _run(row) -> Optional[dict]:
    if row is None:
        return None
    out = dict(row)
    out["results"] = _list(out.pop("results_json", None))
    return out


def running(flow_id: str, node_key: str) -> Optional[dict]:
    if not available():
        return None
    return _run(get_store()._fetch_one(
        f"SELECT {_RUN_COLUMNS} FROM graph_node_command_runs WHERE group_id = ? AND node_key = ? AND status = ? "
        "ORDER BY run_no DESC LIMIT 1", [flow_id, node_key, RUNNING]))


def running_of_graph_run(graph_run_id: str) -> bool:
    """A command run the Graph run ``graph_run_id`` started is still going on."""
    if not available():
        return False
    return get_store()._fetch_one(
        "SELECT 1 AS present FROM graph_node_command_runs WHERE graph_run_id = ? AND status = ? LIMIT 1",
        [graph_run_id, RUNNING]) is not None


def insert_run(flow_id: str, node_key: str, graph_run_id: Optional[str], trigger: str, by: Optional[str],
               results: list) -> dict:
    """A new running row with the card's next ``run_no``, inside the caller's Flow guard."""
    store = get_store()
    last = store._fetch_one(
        "SELECT MAX(run_no) AS n FROM graph_node_command_runs WHERE group_id = ? AND node_key = ?",
        [flow_id, node_key]) or {}
    run_no = int(dict(last).get("n") or 0) + 1
    run_id = "cmdrun_" + uuid.uuid4().hex
    store._execute(
        "INSERT INTO graph_node_command_runs (command_run_id, group_id, node_key, run_no, graph_run_id, trigger_kind, "
        "status, total, succeeded, stopped_at, requested_by, started_at, finished_at, results_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [run_id, flow_id, node_key, run_no, graph_run_id, trigger, RUNNING, len(results), 0, None, by, now(), None,
         json.dumps(results, ensure_ascii=False)])
    return by_id(run_id)


def by_id(command_run_id: str) -> Optional[dict]:
    return _run(get_store()._fetch_one(
        f"SELECT {_RUN_COLUMNS} FROM graph_node_command_runs WHERE command_run_id = ?", [command_run_id]))


def save_progress(command_run_id: str, results: list, succeeded: int) -> None:
    get_store()._execute(
        "UPDATE graph_node_command_runs SET results_json = ?, succeeded = ? WHERE command_run_id = ? AND status = ?",
        [json.dumps(results, ensure_ascii=False), succeeded, command_run_id, RUNNING])


def finish_run(command_run_id: str, status: str, results: list, succeeded: int, stopped_at: Optional[int]) -> None:
    get_store()._execute(
        "UPDATE graph_node_command_runs SET status = ?, results_json = ?, succeeded = ?, stopped_at = ?, "
        "finished_at = ? WHERE command_run_id = ? AND status = ?",
        [status, json.dumps(results, ensure_ascii=False), succeeded, stopped_at, now(), command_run_id, RUNNING])


def runs(flow_id: str, node_key: str, limit: int) -> list[dict]:
    """The card's runs, newest first."""
    if not available():
        return []
    found = get_store()._fetch_all(
        f"SELECT {_RUN_COLUMNS} FROM graph_node_command_runs WHERE group_id = ? AND node_key = ? "
        f"ORDER BY run_no DESC LIMIT {int(limit)}", [flow_id, node_key])
    return [_run(row) for row in found or []]


def left_running() -> list[dict]:
    """Every row still marked running (a server that ended while its commands ran left them)."""
    if not available():
        return []
    found = get_store()._fetch_all(
        f"SELECT {_RUN_COLUMNS} FROM graph_node_command_runs WHERE status = ?", [RUNNING])
    return [_run(row) for row in found or []]
