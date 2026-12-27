"""Stand-ins for the git tests: a fake ``/proc`` for the lockfile tests, a held group lock and a server that
dies in the middle of a Git execution step (``execution_crash``), of a rewind that moves branches (``move_crash``) or
of a source card that runs again (``source_card_crash``).

``lockfile.live_git`` looks at the OS process list, so the verdict on an old lock would depend on the
machine the test runs on. ``process_table`` points the module at a folder built here instead: the test
decides exactly which git processes exist, and a missing or hidden table is a table too.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path

import pytest

# Process numbers above the kernel's pid limit (4194304), so none can be the test process itself.
FIRST_PID = 5_000_001


class ProcessTable:
    """``/proc`` as ``live_git`` reads it: ``self/mounts`` and one folder per process."""

    def __init__(self, root: Path):
        self.root = Path(root)
        (self.root / "self").mkdir(parents=True)
        self._next = FIRST_PID
        self.mount()

    def mount(self, options: str = "rw,nosuid,nodev,noexec,relatime") -> None:
        """Write the ``/proc`` mount line; ``options="...,hidepid=2"`` hides other users' processes."""
        (self.root / "self" / "mounts").write_text(f"proc /proc proc {options} 0 0\n", encoding="utf-8")

    def unmount(self) -> None:
        """No readable mount table: whether processes are hidden cannot be told."""
        (self.root / "self" / "mounts").unlink()

    def _process(self, argv: list[str], cwd: Path, environ: dict | None) -> Path:
        pid = self._next
        self._next += 1
        base = self.root / str(pid)
        base.mkdir()
        (base / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))
        if environ is not None:
            (base / "environ").write_bytes(b"".join(f"{k}={v}".encode() + b"\0" for k, v in environ.items()))
        os.symlink(str(cwd), base / "cwd")
        return base

    def add_git(self, cwd: Path, *args: str, environ: dict | None = None) -> Path:
        """A running ``git <args>`` whose working folder is ``cwd`` (its environment is empty by default)."""
        return self._process(["git", *args], cwd, {} if environ is None else environ)

    def add_other(self, cwd: Path, program: str = "python3") -> Path:
        """A running process that is not git."""
        return self._process([program, "worker.py"], cwd, {})

    def add_git_without_environment(self, cwd: Path, *args: str) -> Path:
        """A git that ended while it was being looked at: its ``environ`` is already gone."""
        return self._process(["git", *args], cwd, None)

    def add_unreadable_git(self, cwd: Path, *args: str) -> Path:
        """A git whose ``environ`` cannot be read (another user's process): the entry is a folder."""
        base = self._process(["git", *args], cwd, None)
        (base / "environ").mkdir()
        return base

    def add_unreadable_process(self) -> Path:
        """A process whose ``cmdline`` cannot be read, so it cannot even be told from a git."""
        base = self.root / str(self._next)
        self._next += 1
        base.mkdir()
        (base / "cmdline").mkdir()
        return base


@pytest.fixture
def process_table(tmp_path, monkeypatch) -> ProcessTable:
    """An empty, readable process table that ``flowgate.infra.git.lockfile`` reads instead of ``/proc``."""
    from flowgate.infra.git import lockfile

    table = ProcessTable(tmp_path / "fake-proc")
    monkeypatch.setattr(lockfile, "_PROC", table.root)
    return table


@pytest.fixture
def no_git_program(tmp_path, monkeypatch) -> None:
    """The server's PATH holds no git program."""
    programs = tmp_path / "no-programs"
    programs.mkdir()
    monkeypatch.setenv("PATH", str(programs))


class GroupLock:
    """Another operation of the Flow holds its G lock until ``release()`` (also called at the end of the test)."""

    def __init__(self):
        self._held = None

    def hold(self, slot) -> None:
        from flowgate.infra.git.locks import manager as locks

        ctx = locks.new_context("req")
        held = locks.acquire("G", slot.project_id, group_id=slot.group_id, holder_kind="branch_meta", ctx=ctx)
        assert held.ok
        self._held = (locks, ctx, held.lock_key)

    def release(self) -> None:
        if self._held is not None:
            locks, ctx, key = self._held
            self._held = None
            locks.release(ctx, key)


@pytest.fixture
def group_lock():
    lock = GroupLock()
    yield lock
    lock.release()


class Crash(RuntimeError):
    """The server process died at this point of a Git execution."""


class ExecutionCrash:
    """Make the next run of one step die once its work is done, so recovery has to judge what happened."""

    def __init__(self, monkeypatch):
        self._monkeypatch = monkeypatch

    def _once(self, module, name, die):
        real = getattr(module, name)

        def crashing(*args, **kwargs):
            self._monkeypatch.setattr(module, name, real)
            return die(real, *args, **kwargs)

        self._monkeypatch.setattr(module, name, crashing)

    def update(self, when: str = "after") -> None:
        """The update step dies after its plan is stored (``before_merge``) or after it was done (``after``)."""
        from flowgate.delivery.gate.merge.finalize import service as finalize

        def die(real, group_id, **kwargs):
            if when == "before_merge":
                store_plan = kwargs["before_update"]

                def stop(evidence):
                    store_plan(evidence)
                    raise Crash("update")

                return real(group_id, **{**kwargs, "before_update": stop})
            real(group_id, **kwargs)
            raise Crash("update")

        self._once(finalize, "update_from_base", die)

    def commit(self) -> None:
        """The commit step dies right after git made the commit."""
        from flowgate.infra.git.worktree import manual

        def die(real, *args, **kwargs):
            real(*args, **kwargs)
            raise Crash("commit")

        self._once(manual, "commit", die)

    def sync(self) -> None:
        """The sync with the remote dies right after it was done."""
        from flowgate.delivery.gate.decisions import manual_sync

        def die(real, *args, **kwargs):
            real(*args, **kwargs)
            raise Crash("sync")

        self._once(manual_sync, "sync", die)


@pytest.fixture
def execution_crash(monkeypatch):
    return ExecutionCrash(monkeypatch)


class ServerStop(BaseException):
    """The server process ended here: no handler of the product runs for it, only what a ``finally`` lets go."""


class BranchMoveCrash:
    """``with move_crash.after("move"):`` the server stops once that phase of a rewind that moves branches is done.
    ``files``: the first branch has its new files, its ref not yet."""

    def __init__(self, monkeypatch):
        self._monkeypatch = monkeypatch

    @contextmanager
    def after(self, phase: str):
        from flowgate.flow.graph.time_machine import branch_moves, moved_ids

        owner, name = {"files": (branch_moves, "_set_ref"), "record": (moved_ids, "prepare")}.get(
            phase, (branch_moves._Work, phase))
        real = getattr(owner, name)

        def stopping(*args, **kwargs):
            if phase != "files":
                real(*args, **kwargs)
            raise ServerStop(phase)

        with self._monkeypatch.context() as patch, pytest.raises(ServerStop):
            patch.setattr(owner, name, stopping)
            yield


@pytest.fixture
def move_crash(monkeypatch):
    return BranchMoveCrash(monkeypatch)


class SourceCardCrash:
    """``with source_card_crash.before_the_record():`` the server stops once a source card that runs again has its
    commits on the branch and before anything of them is recorded."""

    def __init__(self, monkeypatch):
        self._monkeypatch = monkeypatch

    @contextmanager
    def before_the_record(self):
        from flowgate.delivery.report.reflection import record

        def stopping(**_told):
            raise ServerStop("record")

        with self._monkeypatch.context() as patch, pytest.raises(ServerStop):
            patch.setattr(record, "record_direct_commit", stopping)
            patch.setattr(record, "record_pull_commit", stopping)
            yield


@pytest.fixture
def source_card_crash(monkeypatch):
    return SourceCardCrash(monkeypatch)
