"""Queue reads: this host's key, the reserved RAM and the status lists of the command execution screen.

Moved out of ``command_queue`` unchanged; ``command_queue`` imports these names back, so
``command_queue.usage()`` and ``command_queue.lists()`` keep working. No process is started here.
"""
from __future__ import annotations

import json
import logging

from flowgate.infra.process import command_limits
from flowgate.infra.process import command_runs as db

# Kept under the name of the module these functions came from.
_log = logging.getLogger("flowgate.infra.process.command_queue")

QUEUE_LINES = (command_limits.AI, command_limits.CARD, command_limits.TEST, command_limits.SELFCHECK)


def _host() -> str:
    try:
        from flowgate.infra.git.locks import instance_registry
        return instance_registry.node_key()
    except Exception:  # noqa: BLE001
        import socket
        return socket.gethostname().lower()


def _store():
    from flowgate.infra.db.connection import get_store
    return get_store()


_SC_ACTIVE = "status IN ('pending', 'running') AND (host_node_key = ? OR host_node_key IS NULL)"


def _selfcheck_reserved_mb(host: str) -> int:
    row = _store()._fetch_one(
        f"SELECT COALESCE(SUM(command_ram_mb), 0) AS n FROM tr_self_check_runs WHERE {_SC_ACTIVE}", [host]) or {}
    return int(row.get("n") or 0)


def _reserved_mb(host: str) -> int:
    """RAM taken from the budget on this host: running queue rows and admitted Self-check runs."""
    return db.reserved_mb(host) + _selfcheck_reserved_mb(host)


# ── status lists ────────────────────────────────────────────────────────────

def _item(request_id: str, line: str, summary: str | None, status: str,
          enqueued_at: str | None, started_at: str | None) -> dict:
    return {"request_id": request_id, "line": line, "summary": summary, "status": status,
            "enqueued_at": enqueued_at, "started_at": started_at}


def order_items(items: list[dict], limit: int = db.LIST_LIMIT) -> list[dict]:
    """Oldest first by ``enqueued_at`` (a stable sort: equal stamps keep the order they were read in,
    the queue order), at most ``limit``."""
    return sorted(items, key=lambda i: (i.get("enqueued_at") is None, i.get("enqueued_at") or ""))[:max(0, int(limit))]


_SC_COLUMNS = "self_check_run_id, program, args_json, status, enqueued_at, created_at, started_at"
_SC_ORDER = " ORDER BY COALESCE(enqueued_at, created_at), self_check_run_id"


def _selfcheck_item(row: dict, status: str) -> dict:
    try:
        args = json.loads(row.get("args_json") or "[]")
    except ValueError:
        args = []
    return _item(row["self_check_run_id"], command_limits.SELFCHECK,
                 db.summary([row.get("program") or "", *args]), status,
                 row.get("enqueued_at") or row.get("created_at"), row.get("started_at"))


def _selfcheck_items(host: str, limit: int, refs: set[str]) -> tuple[list[dict], list[dict]]:
    """Self-check's waiting and running lists, each read on its own. A run claimed but still
    waiting for RAM (``refs``) is read by id and listed as waiting; both lists are ordered and
    capped after that."""
    from flowgate.infra.db.connection import get_store
    store = get_store()
    limit = max(0, int(limit))
    queued = store._fetch_all(
        f"SELECT {_SC_COLUMNS} FROM tr_self_check_runs WHERE status = 'queued' AND cancel_requested = 0"
        + _SC_ORDER + f" LIMIT {limit}") or []
    active = store._fetch_all(
        f"SELECT {_SC_COLUMNS} FROM tr_self_check_runs WHERE status IN ('pending', 'running')"
        " AND (host_node_key = ? OR host_node_key IS NULL)" + _SC_ORDER + f" LIMIT {limit + len(refs)}",
        [host]) or []
    claimed: list[dict] = []
    ids = sorted(refs)
    for at in range(0, len(ids), 200):
        chunk = ids[at:at + 200]
        claimed += store._fetch_all(
            f"SELECT {_SC_COLUMNS} FROM tr_self_check_runs WHERE status IN ('pending', 'running')"
            " AND self_check_run_id IN (" + ", ".join("?" for _ in chunk) + ")", chunk) or []
    waiting = [_selfcheck_item(r, "queued") for r in queued] + [_selfcheck_item(r, "queued") for r in claimed]
    running = [_selfcheck_item(r, "running") for r in active if r["self_check_run_id"] not in refs]
    return order_items(waiting, limit), order_items(running, limit)


def lists(waiting_slot_refs: set[str] | None = None, limit: int = db.LIST_LIMIT) -> dict[str, dict]:
    """Per line ``{"waiting": [...], "running": [...]}`` (oldest first, at most ``limit`` each).
    Self-check from its queue rows; the other lines from ``command_runs`` of this host, read per
    line and state. A Self-check run claimed but still waiting for RAM (``waiting_slot_refs``)
    is listed as waiting."""
    host = _host()
    out = {line: {"waiting": [], "running": []} for line in command_limits.LINES}
    try:
        waiting, running = _selfcheck_items(host, limit, set(waiting_slot_refs or ()))
        out[command_limits.SELFCHECK] = {"waiting": waiting, "running": running}
    except Exception:  # noqa: BLE001 -- a status read never fails on a list
        _log.warning("reading the Self-check queue list failed", exc_info=True)
    try:
        for line in QUEUE_LINES:
            for state, key in ((db.QUEUED, "waiting"), (db.RUNNING, "running")):
                out[line][key] = order_items(
                    out[line][key]
                    + [_item(row["run_id"], row["cmd_line"], row["summary"], row["status"],
                             row["enqueued_at"], row["started_at"]) for row in db.active(host, line, state, limit)],
                    limit)
    except Exception:  # noqa: BLE001
        _log.warning("reading the command queue list failed", exc_info=True)
    return out


def queued_counts() -> dict[str, int]:
    """This host's queued requests per line (``command_runs``)."""
    from flowgate.infra.db.connection import get_store
    try:
        rows = get_store()._fetch_all(
            "SELECT cmd_line, COUNT(*) AS n FROM command_runs WHERE status = 'queued' AND host_node_key = ?"
            " GROUP BY cmd_line", [_host()]) or []
    except Exception:  # noqa: BLE001
        return {}
    return {row["cmd_line"]: int(row["n"] or 0) for row in rows}



def usage(limit: int = db.LIST_LIMIT) -> dict:
    """What runs and waits on this host, read from the queue rows (the command execution screen):
    per line running / waiting counts, the RAM taken from the budget and the lists. A Self-check
    run claimed by its queue but not yet given its RAM (``command_ram_mb`` NULL) counts as waiting."""
    host = _host()
    running = {line: 0 for line in command_limits.LINES}
    waiting = {line: 0 for line in command_limits.LINES}
    for line, count in db.running_counts(host).items():
        if line in running:
            running[line] += count
    for line, count in queued_counts().items():
        if line in waiting:
            waiting[line] += count
    ram_waiting: list[str] = []
    try:
        from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
        rows = _store()._fetch_all(
            f"SELECT self_check_run_id FROM tr_self_check_runs WHERE {_SC_ACTIVE} AND command_ram_mb IS NULL",
            [host]) or []
        ram_waiting = [row["self_check_run_id"] for row in rows]
        running[command_limits.SELFCHECK] += db_runs.host_active_runs(host, exclude=ram_waiting)
        waiting[command_limits.SELFCHECK] += db_runs.count_queued() + len(ram_waiting)
    except Exception:  # noqa: BLE001 -- a status read never fails on the Self-check rows
        _log.warning("reading the Self-check counts failed", exc_info=True)
    return {"running": running, "waiting": waiting, "reserved_mb": _reserved_mb(host),
            "lists": lists(set(ram_waiting), limit)}
