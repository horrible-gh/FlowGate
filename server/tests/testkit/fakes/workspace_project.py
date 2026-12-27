"""Stand-ins for the workspace/project tests: a failing AI overview section, a module with work running in
it, a window onto the numbering job row while its result is validated, and two server processes that reserve
a document number at the same moment.

Each one replaces single server attributes and is undone when the test ends.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

_MEET_SECONDS = 30


@pytest.fixture
def failing_ai_overview_section(monkeypatch):
    """``failing_ai_overview_section("evaluation")`` makes that overview section raise when it is built."""
    from flowgate.ai.evaluation import service as evaluation
    from flowgate.ai.groups import service as ai_groups

    sources = {"evaluation": (evaluation, "summary"), "ai_groups": (ai_groups, "list_groups")}

    def fail(section: str) -> None:
        module, name = sources[section]

        def unavailable(*args, **kwargs):
            raise RuntimeError(f"{section} source is unavailable")

        monkeypatch.setattr(module, name, unavailable)

    return fail


@pytest.fixture
def busy_module_rename(monkeypatch):
    """``busy_module_rename(group_id)``: work is running in that Flow, so a rename of its module must be refused.

    Returns the busy entries the refusal is expected to list.
    """
    from flowgate.workspace.document.core import module_rename

    def make_busy(group_id: str, reason: str = "flow_run_active") -> list[dict]:
        reasons = [{"group_id": group_id, "reason": reason, "status": "running"}]
        monkeypatch.setattr(module_rename, "busy_reasons",
                            lambda project_id, group_ids: reasons if group_id in group_ids else [])
        return reasons

    return make_busy


class NumberingJobWatch:
    """The ids of the numbering jobs that were ``running`` each time a result was validated."""

    def __init__(self) -> None:
        self.running: list[list[int]] = []


@pytest.fixture
def numbering_job_watch(monkeypatch):
    from flowgate.workspace.project.numbering import migration_service
    from flowgate.workspace.project.repository import numbering_jobs

    watch, validate = NumberingJobWatch(), migration_service.verify_id_widths

    def watching(project_id):
        watch.running.append([job["id"] for job in numbering_jobs.list_by_project(project_id, status="running")])
        return validate(project_id)

    monkeypatch.setattr(migration_service, "verify_id_widths", watching)
    return watch


@pytest.fixture
def two_processes(monkeypatch):
    """``two_processes(call, meetings)`` runs ``call()`` twice at once, each on its own thread and connection, and
    returns both results.

    The in-process lock of the numbering service keeps neither of them out, as between two server processes. The
    first ``meetings`` reads of the counter row wait for each other, so both have read the same state before
    either goes on to write.
    """
    from flowgate.infra.db import connection
    from flowgate.workspace.project.numbering import service

    read, reads = connection.FlowGateStore._fetch_one, threading.local()
    both, limit = threading.Barrier(2), {"meetings": 0}

    def fetch_one(self, sql, params=None):
        row = read(self, sql, params)
        if getattr(reads, "left", 0) > 0 and "FROM id_counter" in str(sql):
            reads.left -= 1
            both.wait(timeout=_MEET_SECONDS)
        return row

    def run(call, meetings: int) -> list:
        limit["meetings"] = meetings

        def one():
            reads.left = limit["meetings"]
            return call()

        with ThreadPoolExecutor(max_workers=2) as pool:
            started = [pool.submit(one) for _ in range(2)]
            return [future.result(timeout=2 * _MEET_SECONDS) for future in started]

    monkeypatch.setattr(service, "_get_lock", lambda _project_id: threading.Lock())
    monkeypatch.setattr(connection.FlowGateStore, "_fetch_one", fetch_one)
    return run


class StorageCopyFault:
    """Switch of the corrupted storage copy: ``stop()`` lets the following copies succeed."""

    def __init__(self) -> None:
        self.active = True

    def stop(self) -> None:
        self.active = False


@pytest.fixture
def corrupted_storage_copy(monkeypatch):
    """While active, the storage copy of a migration leaves one extra byte in the first file it wrote, so that
    verification fails."""
    from pathlib import Path

    from flowgate.infra.storage import migration

    copy, fault = migration._copy_storage, StorageCopyFault()

    def corrupting(src_root, dst_root, dry_run):
        result = copy(src_root, dst_root, dry_run)
        if fault.active:
            for item in sorted(Path(dst_root).rglob("*")):
                if item.is_file():
                    item.write_bytes(item.read_bytes() + b"!")
                    break
        return result

    monkeypatch.setattr(migration, "_copy_storage", corrupting)
    return fault


class GroupEventFault:
    """Switch of the failing group event store: ``stop()`` lets the following writes succeed."""

    def __init__(self) -> None:
        self.active = True

    def stop(self) -> None:
        self.active = False


@pytest.fixture
def failing_group_event(monkeypatch):
    """While active, writing a group-level event (``group_disposed``) raises, as an unavailable store would."""
    from flowgate.infra import db

    write, fault = db.insert_group_event, GroupEventFault()

    def insert(group_id, event_type, reason=None, note=None):
        if fault.active:
            raise RuntimeError("group event store is unavailable")
        return write(group_id, event_type, reason=reason, note=note)

    monkeypatch.setattr(db, "insert_group_event", insert)
    return fault
