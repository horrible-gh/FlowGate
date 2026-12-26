"""Stand-ins for the command queue tests (``infra/process``).

- ``held``: commands that run until the test releases them (a gate file), so a request stays
  running without any sleeping.
- ``command_settings``: saves the System > Command execution values in the real settings table and
  makes the server read them (it does not read the table under ``TESTING=1`` otherwise).
- ``ram_ceilings``: the host reports that RAM ceilings apply, so the queue counts RAM against its budget.
- ``queue_controller``: this test's controller thread, stopped afterwards.
- ``held_spawn_failure``: hold a request at the process boundary, then fail it before a process exists.
- ``command_start``: a step of the test at a point of a command's start (after its spawn stamp, or while its row is locked).
- ``oom_kill``: the kernel ends every command for its RAM ceiling (the slot reports the breach).
- ``unprovable_tree``: the host cannot prove a run's process tree empty until ``lift()``.
- ``lapsed_leases``: a claimed request's lease has already lapsed (its server stopped renewing it).
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

# Waits for the gate file by polling an event, then prints its second argument and ends.
HELD_CODE = (
    "import os, sys, threading\n"
    "pause = threading.Event()\n"
    "while not os.path.exists(sys.argv[1]):\n"
    "    pause.wait(0.02)\n"
    "print(sys.argv[2])\n"
)


class HeldCommands:
    """Requests whose command runs until ``release()``; the fixture ends whatever is left."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.gate = self.folder / "release.flag"
        self.run_ids: list[str] = []

    def argv(self, text: str = "held") -> list[str]:
        return [sys.executable, "-c", HELD_CODE, str(self.gate), text]

    def enqueue(self, line: str, **kwargs) -> dict:
        from flowgate.infra.process import command_queue

        row = command_queue.enqueue(line, self.argv(), self.folder, **kwargs)
        self.run_ids.append(row["run_id"])
        return row

    def release(self) -> None:
        self.gate.touch()


@pytest.fixture
def held(store, tmp_path):
    from flowgate.infra.process import command_queue, command_runs
    from testkit import wait

    commands = HeldCommands(tmp_path)
    yield commands
    commands.release()
    for run_id in commands.run_ids:
        command_queue.cancel(run_id)
    for run_id in commands.run_ids:
        wait.until(lambda: command_runs.get(run_id)["status"] in command_runs.TERMINAL, timeout=30,
                   message=f"{run_id} did not end")


class CommandSettings:
    def __call__(self, **values: int) -> None:
        """``ai_concurrency=0``, ``card_ram_mb=3072``, ``ram_budget_mb=4096``, ``wait_sec=60`` ..."""
        from flowgate.account.settings.repository import system_settings
        from flowgate.account.settings.system import runtime_values

        for name, value in values.items():
            key = "command_" + name
            if key not in runtime_values.SPECS:
                raise KeyError(key)
            system_settings.set_value(key, str(int(value)), "integer")
        runtime_values.invalidate()


@pytest.fixture
def command_settings(store):
    from flowgate.account.settings.system import runtime_values

    runtime_values.use_store_in_tests(True)
    try:
        yield CommandSettings()
    finally:
        runtime_values.use_store_in_tests(False)


@pytest.fixture
def ram_ceilings(monkeypatch):
    from flowgate.infra.process import memory_limit

    monkeypatch.setattr(memory_limit, "status",
                        lambda: {"enforced": True, "mechanism": "cgroup_v2", "reason": None})


@pytest.fixture
def queue_controller(store):
    from flowgate.infra.process import command_queue

    command_queue.shutdown()
    command_queue.start()
    try:
        yield
    finally:
        command_queue.shutdown()


@pytest.fixture
def held_spawn_failure(monkeypatch):
    """Hold the first launch until the test releases it. No supervisor or child needs recovery."""
    from flowgate.delivery.report.self_check import executor

    reached, release = threading.Event(), threading.Event()
    spawn = executor.spawn

    def fail_first(argv, cwd, env, timeout_seconds, run_id, **kwargs):
        if not reached.is_set():
            reached.set()
            assert release.wait(30), "the test did not release the failed launch"
            raise executor.OwnershipError("supervisor launch failed", created=False)
        return spawn(argv, cwd, env, timeout_seconds, run_id, **kwargs)

    monkeypatch.setattr(executor, "spawn", fail_first)
    yield reached, release
    release.set()


class CommandStart:
    """Steps the test puts into the start of a claimed command, each called with its run id on the worker's thread:
    ``after_stamp`` once the spawn stamp (the first look for a cancel) is stored, before any process exists;
    ``while_locked`` once the row is locked for the start and before the command runs."""

    def __init__(self, monkeypatch):
        from flowgate.infra.process import command_runs

        self.after_stamp = self.while_locked = lambda _run_id: None
        stamp, hold = command_runs.mark_spawn_started, command_runs.hold_claim

        def stamped(run_id, *args):
            allowed = stamp(run_id, *args)
            if allowed:
                self.after_stamp(run_id)
            return allowed

        def locked(run_id, *args):
            allowed = hold(run_id, *args)
            if allowed:
                self.while_locked(run_id)
            return allowed

        monkeypatch.setattr(command_runs, "mark_spawn_started", stamped)
        monkeypatch.setattr(command_runs, "hold_claim", locked)


@pytest.fixture
def command_start(monkeypatch):
    return CommandStart(monkeypatch)


@pytest.fixture
def oom_kill(monkeypatch):
    """The kernel's OOM killer ended the command's tree: its slot reports the RAM ceiling breach."""
    from flowgate.infra.process import command_limits

    collect = command_limits.Slot.collect

    def collect_with_breach(self, control=None):
        collect(self, control)
        self.memory_exceeded = True
        return True

    monkeypatch.setattr(command_limits.Slot, "collect", collect_with_breach)


class UnprovableTree:
    """The host cannot prove that a run's process tree is empty (``lift()`` makes it provable again)."""

    def __init__(self, monkeypatch, *, unknown_checks=None):
        from flowgate.delivery.report.self_check import proof

        self._proof = proof
        self._provable = False
        self._unknown_checks = unknown_checks
        self.asked = 0
        monkeypatch.setattr(proof, "terminate_tree", self._terminate)
        monkeypatch.setattr(proof, "tree_state", self._observe)

    def _observe(self, row):
        if self._provable:
            return self._proof.Proof(self._proof.ABSENT, None, {})
        return self._proof.Proof(self._proof.UNKNOWN, self._proof.TREE_UNPROVEN, {})

    def _terminate(self, row, **kwargs):
        self.asked += 1
        if self._unknown_checks is not None and self.asked > self._unknown_checks:
            self.lift()
        return self._observe(row)

    def lift(self) -> None:
        # The test controls both observations; unrelated host processes must not decide recovery.
        self._provable = True


@pytest.fixture
def unprovable_tree(monkeypatch):
    return UnprovableTree(monkeypatch)


@pytest.fixture
def provable_tree(monkeypatch):
    """The host proves a run's tree empty at once, whatever else is running on it."""
    UnprovableTree(monkeypatch).lift()


@pytest.fixture
def transient_unprovable_tree(monkeypatch):
    """The first termination proof is inconclusive; the next proves the tree empty."""
    return UnprovableTree(monkeypatch, unknown_checks=1)


@pytest.fixture
def lapsed_leases(monkeypatch):
    """A worker's claim is already lapsed when it is taken, as if its server had stopped renewing it.

    The fake clock is not used for this: a run's tree proof compares process start times with the
    run's own timestamps, which only make sense on the real clock.
    """
    from flowgate.infra.process import command_queue

    monkeypatch.setattr(command_queue, "LEASE_SEC", -120)


@pytest.fixture
def no_exit_waiter(monkeypatch):
    from flowgate.delivery.report.self_check import supervisor

    monkeypatch.setattr(supervisor, "_exit_waiter", lambda pid: None)
