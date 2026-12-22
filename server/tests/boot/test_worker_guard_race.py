"""worker_guard with four uvicorn workers reaching the check in different orders: the server always ends, and the
reason is never logged twice."""
import signal

import pytest

from testkit import wait
from testkit.guarded_server import UVICORN_REFUSED_EXIT, WINDOWS, GuardedServer

FIRST, *OTHERS = [f"SpawnProcess-{number}" for number in range(1, 5)]
STOPPING = "Terminated child process"

posix_only = pytest.mark.skipif(WINDOWS, reason="uses POSIX signals")


@pytest.fixture
def server(tmp_path):
    """Four workers, all held in front of the check."""
    instance = GuardedServer(tmp_path)
    instance.hold()
    instance.uvicorn("--workers", "4")
    try:
        wait.until(lambda: sorted(instance.started().values()) == [FIRST, *OTHERS], timeout=30)
        yield instance
    finally:
        instance.stop()


def test_four_workers_reaching_the_check_together(server):
    server.release()

    server.assert_refused(UVICORN_REFUSED_EXIT)


@posix_only
def test_parent_that_reacts_late(server):
    server.process.send_signal(signal.SIGSTOP)
    server.release()
    wait.until(lambda: server.reports() == 1, timeout=10)
    wait.never(lambda: server.reports() > 1, duration=6, interval=0.05)
    server.process.send_signal(signal.SIGCONT)

    server.assert_refused(UVICORN_REFUSED_EXIT)


@posix_only
def test_workers_that_missed_the_stop_signal(server):
    server.release(FIRST)
    wait.until(lambda: server.output().count(STOPPING) == 4, timeout=10)
    assert server.process.poll() is None
    server.release()

    server.assert_refused(UVICORN_REFUSED_EXIT)


def test_reporting_worker_that_comes_last(server):
    server.release(*OTHERS)
    wait.until(lambda: STOPPING in server.output() or server.process.poll() is not None, timeout=15)
    server.release()

    server.assert_refused(UVICORN_REFUSED_EXIT, reports=(0, 1))
