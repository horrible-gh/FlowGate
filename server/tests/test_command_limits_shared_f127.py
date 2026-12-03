"""F127-3: the command limits hold for the whole server, and the RAM ceiling is real.

- Two server processes of one server share the line's concurrency, the RAM budget and the
  running / waiting counts through the store (``command_slots``, migration 220): a second real
  process holds a slot, this one waits for it and sees it on the status.
- A row of an instance that stopped (not refreshed) and a row of another server do not count.
- Linux cgroup v2 / Windows Job: a card command whose child process asks for more than the line's
  RAM is ended -- that command only -- and its result says so (``command_memory_exceeded``). Where
  this machine cannot put a RAM ceiling on a command the test is skipped with the reason.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from flowgate.infra.db import connection
from flowgate.infra.process import command_limits, memory_limit

pytestmark = [pytest.mark.area("platform.settings"), pytest.mark.heavy]

SERVER = Path(__file__).resolve().parents[1]
BUDGET_MB, LINE_RAM_MB = 4096, 3072


def _same_limits(monkeypatch) -> None:
    monkeypatch.setattr(memory_limit, "status", lambda: {"enforced": True, "mechanism": "cgroup_v2", "reason": None})
    monkeypatch.setattr(command_limits, "budget_mb", lambda: (BUDGET_MB, "saved"))
    monkeypatch.setattr(command_limits, "limits",
                        lambda line: command_limits.LineLimits(line, 1, LINE_RAM_MB, 1))
    monkeypatch.setattr(command_limits, "_selfcheck_counts", lambda waiting_refs: None)
    monkeypatch.setattr(command_limits, "peak_7d", lambda line: None)


@pytest.fixture
def shared_store(migrated_sqlite_db, monkeypatch):
    from sqloader.sqlite3 import SQLiteWrapper

    path = migrated_sqlite_db("command_slots_f127.db")
    local, opened = threading.local(), []

    def thread_store():
        # one SQLite connection per thread, as the live backend opens one per call
        current = getattr(local, "store", None)
        if current is None:
            current = object.__new__(connection.FlowGateStore)
            current._db, current._sq = SQLiteWrapper(path), None
            local.store = current
            opened.append(current)
        return current

    monkeypatch.setattr(connection, "get_store", thread_store)
    command_limits.use_store_in_tests(True)
    _same_limits(monkeypatch)
    try:
        yield path, thread_store()
    finally:
        command_limits.use_store_in_tests(False)
        for current in opened:
            try:
                current._db.close()
            except Exception:
                pass


_OTHER_INSTANCE = textwrap.dedent("""
    import sys
    from sqloader.sqlite3 import SQLiteWrapper
    from flowgate.infra.db import connection
    from flowgate.infra.process import command_limits, memory_limit
    real = object.__new__(connection.FlowGateStore)
    real._db, real._sq = SQLiteWrapper(sys.argv[1]), None
    connection.get_store = lambda: real
    command_limits.use_store_in_tests(True)
    memory_limit.status = lambda: {"enforced": True, "mechanism": "cgroup_v2", "reason": None}
    command_limits.budget_mb = lambda: (%d, "saved")
    command_limits.limits = lambda line: command_limits.LineLimits(line, 1, %d, 1)
    slot = command_limits.acquire("card", wait_sec=0)
    print("held", flush=True)
    sys.stdin.readline()
    slot.release()
    print("released", flush=True)
""" % (BUDGET_MB, LINE_RAM_MB))


def _line(state: dict, name: str) -> dict:
    return next(line for line in state["lines"] if line["line"] == name)


def test_two_server_processes_share_the_line_the_budget_and_the_counts(shared_store):
    path, _store = shared_store
    other = subprocess.Popen([sys.executable, "-c", _OTHER_INSTANCE, str(path)], cwd=SERVER,
                             env={**os.environ, "TESTING": "1", "PYTHONPATH": str(SERVER)},
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == "held", other.stderr.read()
        state = command_limits.status()
        assert _line(state, "card")["running"] == 1 and state["budget"]["reserved_mb"] == LINE_RAM_MB
        with pytest.raises(command_limits.LimitRefused) as refused:
            command_limits.acquire("card", wait_sec=0.3)       # the other process holds the card line's one slot
        assert refused.value.reason == command_limits.WAIT_EXPIRED
        with pytest.raises(command_limits.LimitRefused) as refused:
            command_limits.acquire("ai", wait_sec=0.3)         # 3072 + 3072 MiB > the server's 4096
        assert refused.value.reason == command_limits.WAIT_EXPIRED
        got = []
        waiter = threading.Thread(target=lambda: got.append(command_limits.acquire("ai", wait_sec=20)))
        waiter.start()
        for _ in range(100):
            if _line(command_limits.status(), "ai")["waiting"] == 1:
                break
            threading.Event().wait(0.05)
        assert _line(command_limits.status(), "ai")["waiting"] == 1
        other.stdin.write("release\n")
        other.stdin.flush()
        assert other.stdout.readline().strip() == "released"
        waiter.join(20)
        assert len(got) == 1                                   # admitted once the other process gave it back
        state = command_limits.status()
        assert (_line(state, "ai")["running"], _line(state, "ai")["waiting"], _line(state, "card")["running"]) == (1, 0, 0)
        got[0].release()
        assert command_limits.status()["budget"]["reserved_mb"] == 0
    finally:
        if other.poll() is None:
            other.kill()
        other.wait(10)


def test_a_stopped_instance_and_another_server_do_not_count(shared_store):
    _path, store = shared_store
    past = command_limits._StoreLedger._stamp(-5)
    later = command_limits._StoreLedger._stamp(60)
    insert = ("INSERT INTO command_slots (slot_id, host_node_key, cmd_line, state, counted, ram_mb, ref, owner_pid,"
              " created_at, alive_until) VALUES (?, ?, 'card', 'running', 1, ?, NULL, 1, ?, ?)")
    store._execute(insert, ["cs_stopped", command_limits._host(), BUDGET_MB, past, past])
    store._execute(insert, ["cs_other_server", "another-node", BUDGET_MB, past, later])
    assert command_limits.status()["budget"]["reserved_mb"] == 0
    slot = command_limits.acquire("card", wait_sec=0)
    try:
        assert store._fetch_one("SELECT COUNT(*) AS n FROM command_slots WHERE slot_id = 'cs_stopped'")["n"] == 0
        assert command_limits.status()["budget"]["reserved_mb"] == LINE_RAM_MB
    finally:
        slot.release()
    store._execute("DELETE FROM command_slots WHERE slot_id = 'cs_other_server'")


# ── the real RAM ceiling ────────────────────────────────────────────────────

_GREEDY_CHILD = textwrap.dedent("""
    import subprocess, sys
    grandchild = (
        "import sys, time\\n"
        "print(open('/proc/self/cgroup').read().strip() if sys.platform.startswith('linux') else 'job', flush=True)\\n"
        "blocks = []\\n"
        "for _ in range(64):\\n"
        "    blocks.append(bytearray(16 * 1024 * 1024))\\n"
        "    time.sleep(0.01)\\n"
        "print('survived', flush=True)\\n")
    sys.exit(subprocess.call([sys.executable, '-c', grandchild]))
""")


def _undo_arrangement(own: Path) -> None:
    """Put a per-run scope back as it was before ``memory_limit._prepare`` arranged it."""
    def quietly(action):
        try:
            action()
        except OSError:
            pass

    root, leaf = own / memory_limit.COMMANDS_DIR, own / memory_limit.SERVER_LEAF
    if root.is_dir():
        for child in root.glob("cmd-*"):
            quietly(child.rmdir)
        quietly(root.rmdir)
    quietly(lambda: memory_limit._write(own / "cgroup.subtree_control", "-memory"))
    if leaf.is_dir():
        for pid in (leaf / "cgroup.procs").read_text().split():
            quietly(lambda pid=pid: memory_limit._write(own / "cgroup.procs", pid))
        quietly(leaf.rmdir)


def _linux_ceiling_or_skip() -> Path | None:
    """The server's own cgroup set-up (``memory_limit.status``), run for real. Without
    ``FLOWGATE_COMMAND_CGROUP`` it may move the processes of the test's cgroup into a leaf
    (systemd ``Delegate=yes``); the test lets it only in a per-run transient scope
    (``run-*.scope``, made for this test run alone) and puts the scope back afterwards (the path
    returned). Anything else is skipped with what was found."""
    arranged = None
    if not os.environ.get(memory_limit.ROOT_ENV, "").strip():
        own = memory_limit._own_cgroup()
        if own is None or own == memory_limit.CGROUP_FS:
            pytest.skip(f"no RAM ceiling here: test process in cgroup {own} (root or unknown), "
                        f"{memory_limit.ROOT_ENV} unset")
        try:
            controllers = (own / "cgroup.controllers").read_text().split()
            subtree = (own / "cgroup.subtree_control").read_text().split()
        except OSError as exc:
            pytest.skip(f"no RAM ceiling here: {own} unreadable ({exc})")
        if "memory" not in controllers:
            pytest.skip(f"no RAM ceiling here: cgroup {own} controllers={controllers}")
        if "memory" not in subtree:
            if not (own.name.startswith("run-") and own.name.endswith(".scope")):
                pytest.skip(f"no RAM ceiling here: cgroup {own} subtree_control={subtree} is not a per-run "
                            "scope; preparing it would move processes this test does not own")
            arranged = own
    memory_limit.enable_in_tests(True)
    state = memory_limit.status()
    if not state["enforced"]:
        memory_limit.enable_in_tests(False)
        if arranged is not None:
            _undo_arrangement(arranged)
        pytest.skip(f"no RAM ceiling here: {state['reason']}")
    return arranged


@pytest.mark.skipif(not sys.platform.startswith("linux") and os.name != "nt", reason="Linux or Windows only")
def test_a_card_command_whose_child_goes_over_the_ram_is_ended_with_its_result(monkeypatch, tmp_path):
    from flowgate.card_commands import runner
    arranged = None
    if os.name == "nt":
        memory_limit.enable_in_tests(True)
        if not memory_limit.status()["enforced"]:
            reason = memory_limit.status()["reason"]
            memory_limit.enable_in_tests(False)
            pytest.skip(f"no RAM ceiling here: {reason}")
    else:
        arranged = _linux_ceiling_or_skip()
    monkeypatch.setattr(command_limits, "_memory_ledger", command_limits._MemoryLedger())
    monkeypatch.setattr(command_limits, "limits", lambda line: command_limits.LineLimits(line, 1, 256, 2))
    monkeypatch.setattr(command_limits, "budget_mb", lambda: (4096, "saved"))
    monkeypatch.setattr(command_limits, "record_peak", lambda line, value, today=None: None)
    try:
        code, timed_out, text, error = runner._run_one([sys.executable, "-c", _GREEDY_CHILD], tmp_path,
                                                       dict(os.environ), 60)
        assert error == "command_memory_exceeded", (code, text)
        assert "survived" not in text and text.endswith(command_limits.MEMORY_EXCEEDED_TEXT + " (RAM 256 MB)")
        if os.name != "nt":
            assert "/cmd-" in text.splitlines()[0]          # the grandchild ran inside the command's cgroup
        # the next command of the same line runs normally: only the one over its RAM was ended
        code, timed_out, text, error = runner._run_one([sys.executable, "-c", "print('ok')"], tmp_path,
                                                       dict(os.environ), 60)
        assert (code, error, text.strip()) == (0, None, "ok")
    finally:
        memory_limit.enable_in_tests(False)
        if arranged is not None:
            _undo_arrangement(arranged)
