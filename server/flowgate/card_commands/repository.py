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

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

COMMANDS_TABLE = "graph_node_commands"
RUNS_TABLE = "graph_node_command_runs"
RUNNING, SUCCEEDED, PARTIAL, FAILED, INTERRUPTED = "running", "succeeded", "partial", "failed", "interrupted"
# ``stopped_at`` of a running row that was asked to end (``ask_to_end``): commands count from 1. ``_run`` hides it.
_TO_END = 0

_c = tables.graph_node_commands.c
_r = tables.graph_node_command_runs.c
_RUN_COLUMNS = (_r.command_run_id, _r.group_id, _r.node_key, _r.run_no, _r.graph_run_id, _r.trigger_kind, _r.status,
                _r.total, _r.succeeded, _r.stopped_at, _r.requested_by, _r.started_at, _r.finished_at, _r.results_json)


def _equals(column, value):
    """``column = value`` of a nullable column (SQLite: ``command_run_id`` too). None matches no row, where
    ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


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
        sa.select(_c.commands_json, _c.version).where(_c.group_id == flow_id, _c.node_key == node_key))
    return (_list(row["commands_json"]), int(row["version"])) if row else ([], 0)


def put_commands(flow_id: str, node_key: str, items: list, by: Optional[str]) -> int:
    """Replace the card's list inside the caller's Flow guard; the new version."""
    store = get_store()
    version = commands(flow_id, node_key)[1] + 1
    store._execute(sa.delete(tables.graph_node_commands).where(_c.group_id == flow_id, _c.node_key == node_key))
    store._execute(sa.insert(tables.graph_node_commands).values(
        group_id=flow_id, node_key=node_key, commands_json=json.dumps(items, ensure_ascii=False), version=version,
        updated_at=now(), updated_by=by))
    return version


def _run(row) -> Optional[dict]:
    if row is None:
        return None
    out = dict(row)
    out["results"] = _list(out.pop("results_json", None))
    if out["stopped_at"] == _TO_END:
        out["stopped_at"] = None
    return out


def running(flow_id: str, node_key: str) -> Optional[dict]:
    if not available():
        return None
    return _run(get_store()._fetch_one(
        sa.select(*_RUN_COLUMNS).where(_r.group_id == flow_id, _r.node_key == node_key, _r.status == RUNNING)
        .order_by(_r.run_no.desc()).limit(1)))


def running_of_graph_run(graph_run_id: str) -> list[str]:
    """The command runs the Graph run ``graph_run_id`` started that are still going on, oldest first."""
    if not available():
        return []
    found = get_store()._fetch_all(
        sa.select(_r.command_run_id).where(_equals(_r.graph_run_id, graph_run_id), _r.status == RUNNING)
        .order_by(_r.started_at, _r.command_run_id))
    return [dict(row)["command_run_id"] for row in found or []]


def insert_run(flow_id: str, node_key: str, graph_run_id: Optional[str], trigger: str, by: Optional[str],
               results: list) -> dict:
    """A new running row with the card's next ``run_no``, inside the caller's Flow guard."""
    store = get_store()
    last = store._fetch_one(
        sa.select(sa.func.max(_r.run_no).label("n")).where(_r.group_id == flow_id, _r.node_key == node_key)) or {}
    run_no = int(dict(last).get("n") or 0) + 1
    run_id = "cmdrun_" + uuid.uuid4().hex
    store._execute(sa.insert(tables.graph_node_command_runs).values(
        command_run_id=run_id, group_id=flow_id, node_key=node_key, run_no=run_no, graph_run_id=graph_run_id,
        trigger_kind=trigger, status=RUNNING, total=len(results), succeeded=0, stopped_at=None, requested_by=by,
        started_at=now(), finished_at=None, results_json=json.dumps(results, ensure_ascii=False)))
    return by_id(run_id)


def by_id(command_run_id: str) -> Optional[dict]:
    return _run(get_store()._fetch_one(
        sa.select(*_RUN_COLUMNS).where(_equals(_r.command_run_id, command_run_id))))


def save_progress(command_run_id: str, results: list, succeeded: int) -> None:
    get_store()._execute(
        sa.update(tables.graph_node_command_runs)
        .where(_equals(_r.command_run_id, command_run_id), _r.status == RUNNING)
        .values(results_json=json.dumps(results, ensure_ascii=False), succeeded=succeeded))


def ask_to_end(command_run_id: str) -> None:
    """Inside the caller's Flow guard: the running run is to end. Kept on its own row until ``finish_run``, so the
    server that runs the list reads it whichever server asked, also when the reason for it is taken back meanwhile."""
    get_store()._execute(
        sa.update(tables.graph_node_command_runs)
        .where(_equals(_r.command_run_id, command_run_id), _r.status == RUNNING).values(stopped_at=_TO_END))


def asked_to_end(command_run_id: str) -> bool:
    return get_store()._fetch_one(
        sa.select(_r.command_run_id)
        .where(_equals(_r.command_run_id, command_run_id), _r.status == RUNNING, _r.stopped_at == _TO_END)) is not None


def finish_run(command_run_id: str, status: str, results: list, succeeded: int, stopped_at: Optional[int]) -> None:
    get_store()._execute(
        sa.update(tables.graph_node_command_runs)
        .where(_equals(_r.command_run_id, command_run_id), _r.status == RUNNING)
        .values(status=status, results_json=json.dumps(results, ensure_ascii=False), succeeded=succeeded,
                stopped_at=stopped_at, finished_at=now()))


def runs(flow_id: str, node_key: str, limit: int) -> list[dict]:
    """The card's runs, newest first."""
    if not available():
        return []
    found = get_store()._fetch_all(
        sa.select(*_RUN_COLUMNS).where(_r.group_id == flow_id, _r.node_key == node_key)
        .order_by(_r.run_no.desc()).limit(int(limit)))
    return [_run(row) for row in found or []]


def left_running() -> list[dict]:
    """Every row still marked running (a server that ended while its commands ran left them)."""
    if not available():
        return []
    found = get_store()._fetch_all(
        sa.select(*_RUN_COLUMNS).where(_r.status == RUNNING))
    return [_run(row) for row in found or []]
