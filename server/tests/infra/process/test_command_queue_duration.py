"""F172-12: a finished command run keeps how long its process ran (``command_runs.duration_ms``) and its output
lines as the bytes the command wrote (``command_runs.output_raw``).

The time is measured where the target process starts, on the boundaries of its run: from the moment it may run its
first instruction to its exit (the POSIX supervisor's ``ExitClock``: a gate before the exec, opened by a thread whose
exit waiter is already ready; on Windows the resume and the exit time the kernel records). The time the request waited
in the queue, the spawn handshake and the cleanup after the exit are not in it, and an exit is never noted late
because nobody was looking yet. The bytes go from the command's pipes through the worker and the row to the output evidence file without
being decoded.
"""
import os
import shutil
import subprocess
import sys
import time

import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: some flowgate modules imported first form a circular import)
from flowgate.delivery.report.self_check import executor, supervisor
from flowgate.delivery.verify.runs import evidence
from flowgate.infra.process import command_queue, command_requests
from testkit.seed import infra_process as seed

QUEUE_WAIT_SEC = 1.5

# Not UTF-8 (a Latin-1 byte, a lone continuation byte, 0xff), a line longer than the 64 KiB text tail, CR LF and
# CR line ends, then more lines than the evidence keeps.
WRITTEN = (b"caf\xe9 \x80\xff\r\n" + b"y" * 70000 + b"\n" + b"cr only\r"
           + b"".join(b"line %d \n" % i for i in range(evidence.OUTPUT_LINES + 50)) + b"tail \xfe")
WRITE = "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())"

# The target leaves a child that ignores SIGTERM in its process group, then exits; the run's cleanup ends
# that child after the target's exit. The target prints its last moment (CLOCK_MONOTONIC, shared on Linux).
LEAVES_A_CHILD = """\
import os, subprocess, sys, time
child = "import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); open(sys.argv[1], 'w').close(); time.sleep(8)"
subprocess.Popen([sys.executable, "-c", child, sys.argv[1]], stdin=subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
while not os.path.exists(sys.argv[1]):
    time.sleep(0.01)
time.sleep(0.2)
print(repr(time.monotonic()), end="", flush=True)
"""


def run_queued(argv, cwd, timeout_seconds=30):
    row = command_queue.enqueue("test", argv, cwd, timeout_seconds=timeout_seconds)
    assert command_queue.dispatch_once() == 1
    return command_queue.wait(row["run_id"], timeout_sec=60)


def test_finished_request_keeps_its_execution_time_without_the_queue_wait(store, tmp_path):
    enqueued = time.monotonic()
    row = command_queue.enqueue("test", seed.python_argv("import time; time.sleep(0.3); print('hello', end='')"),
                                tmp_path, timeout_seconds=30)
    time.sleep(QUEUE_WAIT_SEC)                       # the request waits in the queue first
    assert command_queue.dispatch_once() == 1
    done = command_queue.wait(row["run_id"], timeout_sec=30)
    total_ms = (time.monotonic() - enqueued) * 1000
    assert done["status"] == "completed" and done["stdout_tail"] == "hello"
    assert 300 <= done["duration_ms"] <= total_ms - QUEUE_WAIT_SEC * 1000
    assert command_requests.outcome(done).duration_ms == done["duration_ms"]


@pytest.mark.skipif(os.name == "nt", reason="the POSIX supervisor's process group cleanup")
def test_execution_time_ends_when_the_target_exits_not_after_the_cleanup(store, tmp_path):
    dispatched = time.monotonic()
    done = run_queued(seed.python_argv(LEAVES_A_CHILD, str(tmp_path / "ready")), tmp_path)
    seen = time.monotonic()
    target_end = float(done["stdout_tail"])
    assert done["status"] == "completed"
    assert seen - target_end >= 0.25                 # the cleanup after the target's exit took a while
    # the time is the target's life: it ends at the target's exit, never after the cleanup
    assert 200 <= done["duration_ms"] <= (target_end - dispatched) * 1000 + 100


def test_request_that_never_started_a_process_has_no_execution_time(store, tmp_path):
    row = command_queue.enqueue("test", ["x"], tmp_path, env_ref="no_such_builder")
    assert command_queue.dispatch_once() == 1
    done = command_queue.wait(row["run_id"], timeout_sec=30)
    assert done["error_code"] == command_queue.ENV_UNKNOWN and done["duration_ms"] is None
    assert command_requests.output_raw(command_requests.outcome(done)) == (None, None)


def test_output_lines_reach_the_evidence_file_as_the_bytes_written(store, tmp_path, monkeypatch):
    source = tmp_path / "written.bin"
    source.write_bytes(WRITTEN)
    done = run_queued(seed.python_argv(WRITE, str(source)), tmp_path)
    expected = b"".join(WRITTEN.splitlines(keepends=True)[-evidence.OUTPUT_LINES:])
    assert done["status"] == "completed" and done["exit_code"] == 0
    stdout_raw, stderr_raw = command_requests.output_raw(command_requests.outcome(done))
    assert stdout_raw == expected and stderr_raw == b""
    assert done["stdout_tail"].encode("utf-8") != expected        # the text tail is decoded and loses bytes

    files = {}
    monkeypatch.setattr(evidence.test_runs, "list_cases", lambda run_id: [{"id": 7, "case_no": "TC-001"}])
    monkeypatch.setattr(evidence.test_runs, "update_case_observation", lambda **kw: None)
    monkeypatch.setattr(evidence, "attempt_for", lambda doc_id, case_id, run_id=None: 1)
    monkeypatch.setattr(evidence.flow, "upload",
                        lambda flow_id, part, user, mode, test_evidence: files.update({part.filename: part.file.read()}))
    evidence.record_execution({"doc_id": "TS-1", "group_id": "g1"}, {"run_id": "run-1", "runner_id": "u1"},
                              "TC-001", 0, done["duration_ms"], done["stdout_tail"], stdout_raw)
    assert files["TC-001-attempt-1-output.txt"] == expected


def test_printf_hello_keeps_its_five_bytes(store, tmp_path):
    done = run_queued(seed.python_argv("import sys; sys.stdout.buffer.write(b'hello')"), tmp_path)
    assert command_requests.output_raw(command_requests.outcome(done)) == (b"hello", b"")
    assert done["duration_ms"] is not None and done["duration_ms"] >= 0
    assert executor.output_lines(b"hello") == b"hello"


# The target prints when it starts running Python code and its last moment (CLOCK_MONOTONIC, shared on Linux).
PRINTS_ITS_LIFE = "import time; print(repr(time.monotonic())); print(repr(time.monotonic()), end='', flush=True)"


def gated(argv, clock):
    """``argv`` started the way the supervisor starts its target: the clock's gate is its last step before exec."""
    clock.start()
    try:
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                preexec_fn=clock.preexec(), start_new_session=True)
    finally:
        clock.spawned()


@pytest.mark.skipif(os.name == "nt", reason="the POSIX supervisor's exit clock")
def test_exit_clock_runs_from_the_gate_to_the_exit_even_when_nobody_looks_until_later():
    clock = supervisor.ExitClock()
    proc = gated([sys.executable, "-c", PRINTS_ITS_LIFE], clock)
    time.sleep(0.5)                                   # the supervisor looks only now: the target has long exited
    looked = time.monotonic()
    first, last = (float(value) for value in proc.communicate()[0].split())
    duration = clock.duration_ms()
    assert clock.began <= first                       # the target ran none of the command before the gate opened
    assert last <= clock.ended <= last + 0.1          # its end is its exit ...
    assert clock.ended <= looked - 0.3                # ... not the moment it was looked at
    assert duration == int((clock.ended - clock.began) * 1000) < 400


@pytest.mark.skipif(os.name == "nt", reason="the POSIX supervisor's exit clock")
def test_exit_clock_without_an_exit_waiter_measures_nothing(monkeypatch):
    monkeypatch.setattr(supervisor, "_exit_waiter", lambda pid: None)
    clock = supervisor.ExitClock()
    proc = gated([sys.executable, "-c", "pass"], clock)
    proc.communicate()
    assert proc.returncode == 0 and clock.duration_ms() is None


@pytest.mark.skipif(os.name == "nt" or not shutil.which("printf"), reason="POSIX printf")
def test_a_printf_hello_through_the_queue_keeps_its_bytes_and_a_short_time(store, tmp_path):
    done = run_queued([shutil.which("printf"), "hello"], tmp_path)
    assert done["status"] == "completed" and done["exit_code"] == 0
    assert command_requests.output_raw(command_requests.outcome(done)) == (b"hello", b"")
    # printf runs for a moment: the spawn handshake, the records and the cleanup around it are not in its time
    assert done["duration_ms"] is not None and 0 <= done["duration_ms"] < 100


def test_one_long_line_through_the_queue_keeps_only_its_last_64_kib(store, tmp_path, monkeypatch):
    # F172-14: one line over 1 MiB, no newline -> the run stores its last 65536 bytes, unchanged
    source = tmp_path / "long.bin"
    source.write_bytes(b"\xfe" + b"x" * (1024 * 1024) + b"\xfd" + b"y" * 65534 + b"\xff")
    done = run_queued(seed.python_argv(WRITE, str(source)), tmp_path)
    stdout_raw, _ = command_requests.output_raw(command_requests.outcome(done))
    assert done["status"] == "completed" and done["exit_code"] == 0
    assert stdout_raw == source.read_bytes()[-65536:] and stdout_raw[:1] == b"\xfd" and len(stdout_raw) == 65536
