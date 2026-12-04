"""F137: discarding (or stopping) a running card must not leave the AI's commands orphaned.

On the test server a discarded card's `sh -> claude` died, but the `bash -> sleep 591` the
Claude CLI had started for a shell command lived on under PID 1: the CLI runs each shell
command in its own session (setsid), so `os.killpg(proc.pid, SIGKILL)` never reached it.
`kill_process_tree` now freezes and kills the whole descendant tree read from `/proc`.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TESTING", "1")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")

_SERVER_DIR = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(_SERVER_DIR))

from flowgate.infra.process import process_runner  # noqa: E402

PY = sys.executable


# ── pure helpers ────────────────────────────────────────────────────────────────

def test_proc_stat_parses_comm_with_spaces_and_parens(tmp_path, monkeypatch):
    stat = tmp_path / "stat"
    stat.write_bytes(b"4242 (we ird) (name)) S 10 20 30 0 -1 4194560 0 0\n")
    real_open = open

    def fake_open(path, mode="r", *a, **kw):
        assert path == "/proc/4242/stat"
        return real_open(stat, mode, *a, **kw)
    monkeypatch.setattr("builtins.open", fake_open)

    assert process_runner._linux_proc_stat(4242) == (10, 20, 30)


def test_proc_stat_of_a_vanished_pid_is_none(monkeypatch):
    def gone(*_a, **_kw):
        raise FileNotFoundError
    monkeypatch.setattr("builtins.open", gone)

    assert process_runner._linux_proc_stat(4242) is None


def test_tree_members_follow_setsid_children_and_their_orphans():
    # pid: (ppid, pgid, sid)
    table = {
        100: (50, 100, 100),    # launcher (start_new_session) -- the Popen
        101: (100, 100, 100),   # claude, same group
        200: (101, 200, 200),   # bash the CLI started with setsid -- outside group 100
        201: (200, 200, 200),   # sleep under that bash
        300: (1, 200, 200),     # orphan: its parent exited, still in bash's group
        400: (1, 400, 400),     # unrelated daemon
        401: (50, 401, 401),    # sibling run of the same server
        50: (1, 50, 50),        # the server itself
    }
    members = process_runner._linux_tree_members(100, table)

    assert members == {100, 101, 200, 201, 300}


def test_tree_members_never_include_init_or_the_server(monkeypatch):
    monkeypatch.setattr(process_runner.os, "getpid", lambda: 77)
    table = {1: (0, 100, 100), 77: (100, 77, 77), 100: (1, 100, 100)}

    assert process_runner._linux_tree_members(100, table) == {100}


def test_fake_pids_never_walk_proc(monkeypatch):
    monkeypatch.setattr(process_runner.sys, "platform", "linux")
    monkeypatch.setattr(process_runner.os, "name", "posix")
    walked = []
    monkeypatch.setattr(process_runner, "_linux_freeze_process_tree", lambda pid: walked.append(pid))
    monkeypatch.setattr(process_runner.os, "killpg", lambda *a: None, raising=False)
    for pid in (None, True, 0, 1, "123"):
        proc = SimpleNamespace(pid=pid, poll=lambda: None, kill=lambda: None)
        process_runner.kill_process_tree(proc)

    assert walked == []


# ── real Linux processes ────────────────────────────────────────────────────────

def _alive(pid: int) -> bool:
    try:
        data = Path(f"/proc/{pid}/stat").read_bytes()
    except OSError:
        return False
    return data[data.rfind(b")") + 2:][:1] != b"Z"


def _wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return predicate()


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux /proc")
def test_cancel_kills_setsid_grandchildren_and_their_orphans(tmp_path):
    pids_file = tmp_path / "pids"
    # session.py runs like the shell the CLI starts: its own session, a long command
    # under it, and one more command whose parent exits at once (re-parented to PID 1).
    session = tmp_path / "session.py"
    session.write_text(
        "import os, subprocess, sys, time\n"
        "sleeper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "mid = subprocess.Popen([sys.executable, '-c',\n"
        "    'import subprocess, sys; '\n"
        "    'p = subprocess.Popen([sys.executable, \"-c\", \"import time; time.sleep(60)\"]); '\n"
        "    'print(p.pid, flush=True)'], stdout=subprocess.PIPE, text=True)\n"
        "orphan = int(mid.stdout.readline())\n"
        "mid.wait()\n"
        "with open(sys.argv[1], 'w') as fh:\n"
        "    fh.write(f'{os.getpid()} {sleeper.pid} {orphan}')\n"
        "time.sleep(60)\n"
    )
    cli = tmp_path / "cli.py"
    cli.write_text(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]], start_new_session=True)\n"
        "time.sleep(60)\n"
    )
    cmd = " ".join(shlex.quote(p) for p in (PY, str(cli), str(session), str(pids_file)))
    unrelated = subprocess.Popen([PY, "-c", "import time; time.sleep(60)"], start_new_session=True)
    proc = None
    escaped: list[int] = []
    try:
        proc = subprocess.Popen(cmd, **process_runner.popen_kwargs(tmp_path, None, include_stdio=False))
        assert _wait_for(lambda: pids_file.is_file() and len(pids_file.read_text().split()) == 3)
        escaped = [int(x) for x in pids_file.read_text().split()]
        session_pid, sleeper_pid, orphan_pid = escaped
        # precondition = the bug: none of them is in the launcher's process group.
        for pid in escaped:
            assert os.getpgid(pid) != proc.pid
        assert os.getsid(session_pid) == session_pid
        assert _wait_for(lambda: process_runner._linux_proc_stat(orphan_pid)[0] != session_pid)

        process_runner.kill_process_tree(proc)
        proc.wait(timeout=10)

        for pid in escaped:
            assert _wait_for(lambda pid=pid: not _alive(pid)), f"pid {pid} survived kill_process_tree"
        assert unrelated.poll() is None
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
        for pid in escaped:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        unrelated.kill()
        unrelated.wait(timeout=5)
