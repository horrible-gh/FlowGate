"""Controllable observations for the real local and remote progress watchdogs."""
import sqlite3
import threading
from types import SimpleNamespace

import pytest


class LiveProcess:
    def poll(self):
        return None


class RemoteJobs:
    """A remote job first starts, then reaches the stall threshold, then ends."""

    def __init__(self, watchdog, terminal):
        self.watchdog = watchdog
        self.polls = iter([(0.0, "STARTED"), (500.0, "STARTED"), (500.0, terminal)])
        self.cancelled = []

    def advance_ai_jobs(self):
        pass

    def get_ai_job(self, job_id, attempt_id):
        self.watchdog.now, status = next(self.polls)
        return {"status": status}

    def cancel_ai_job(self, job_id, attempt_id):
        self.cancelled.append(job_id)


class Watchdog:
    """Drive time and external signals without replacing the decision to stop a run."""

    def __init__(self, monkeypatch):
        from flowgate.ai.invoke import service
        from flowgate.ai.invoke.engine.providers import cli, remote

        self.patch = monkeypatch
        self.now = 500.0
        self.document_seq = 1
        self.runs = {}
        self.process = LiveProcess()
        self.kills = []
        self.claims = []
        monkeypatch.setattr(service, "_runs", self.runs)
        monkeypatch.setattr(service, "_now_mono", lambda: self.now)
        monkeypatch.setattr(cli.process_runner, "kill_process_tree", self.kills.append)
        monkeypatch.setattr(cli.process_runner, "process_tree_snapshot", lambda proc: None)
        monkeypatch.setattr(cli.oracle, "_observe_group_max_seq", lambda run: self.document_seq)
        monkeypatch.setattr(cli.selfcheck_progress, "poll", lambda run, at: False)
        monkeypatch.setattr(remote, "REMOTE_POLL_SEC", 0.001)

    def claim(self, run):
        from flowgate.ai.invoke.engine.providers import cli

        return cli._claim_watchdog_kill(run, self.process, threading.Event(), "no_progress", self.now)

    def watch_cli(self, run, before_first_claim, next_tick):
        from flowgate.ai.invoke.engine.providers import cli

        claim = cli._claim_watchdog_kill

        def observed(record, proc, stop, kind, now):
            self.claims.append(now)
            if len(self.claims) == 1:
                before_first_claim()
            won = claim(record, proc, stop, kind, now)
            self.now = next_tick
            return won

        self.patch.setattr(cli, "_claim_watchdog_kill", observed)
        return cli._progress_watchdog_loop(run, self.process, threading.Event(), interval=0.001)

    def watch_remote(self, run, jobs, info, before_confirm=None):
        from flowgate.ai.invoke.engine.providers import remote

        run["cancel_event"] = threading.Event()
        if before_confirm:
            confirm = remote._confirm_no_progress

            def observed(record):
                before_confirm()
                return confirm(record)

            self.patch.setattr(remote, "_confirm_no_progress", observed)
        return remote._watch(jobs, run, "job-1", "att-1", info)

    @staticmethod
    def confirm_remote(run):
        from flowgate.ai.invoke.engine.providers import remote

        return remote._confirm_no_progress(run)

    @staticmethod
    def remote_sample(run, previous_seq):
        from flowgate.ai.invoke.engine.providers import remote

        progress = remote._RemoteProgress(run)
        progress.started, progress.doc_mark = True, previous_seq
        return progress.stalled("STARTED")


@pytest.fixture
def watchdog(monkeypatch):
    return Watchdog(monkeypatch)


# ── Queue calls of a remote CLI attempt that fail in the database ───────────────────────────────

class DeadlockError(Exception):
    """What ``is_transient_failure`` reads from a PostgreSQL deadlock victim's driver error."""

    pgcode = "40P01"


def deadlock():
    return DeadlockError("deadlock detected")


def lost_connection():
    return sqlite3.OperationalError("server closed the connection unexpectedly")


def pool_timeout():
    from flowgate.infra.db.sqlalchemy_db import PoolTimeoutError

    return PoolTimeoutError("no free connection")


class RowRefusedError(Exception):
    """A PostgreSQL check violation: the driver's text quotes the row that was refused."""

    pgcode = "23514"


def row_refused(content):
    return RowRefusedError(f"new row violates check constraint\nDETAIL:  Failing row contains ({content}).")


class ScriptedErrors:
    """``errors[name]`` holds what each call of ``name`` raises in turn (None = it works); later calls work."""

    def __init__(self, **errors):
        self.errors = {name: iter(planned) for name, planned in errors.items()}
        self.calls = []

    def called(self, name):
        self.calls.append(name)
        error = next(self.errors.get(name, iter(())), None)
        if error is not None:
            raise error

    def count(self, name):
        return self.calls.count(name)


class FlakyJobs(ScriptedErrors):
    """A remote Job for ``_watch``: ``reads`` are the ``(time, status)`` of its successful state reads.

    The last one repeats; once a cancel request got through, the Job reads as CANCELLED.
    """

    def __init__(self, watchdog, reads, **errors):
        super().__init__(**errors)
        self.watchdog, self.reads, self.cancelled = watchdog, list(reads), False

    def advance_ai_jobs(self):
        self.called("advance_ai_jobs")

    def get_ai_job(self, job_id, attempt_id):
        self.called("get_ai_job")
        self.watchdog.now, status = self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]
        return {"status": "CANCELLED" if self.cancelled else status}

    def cancel_ai_job(self, job_id, attempt_id):
        self.called("cancel_ai_job")
        self.cancelled = True


class RecordedWaits:
    """Records how long the remote watch asked to wait, and really waits a moment only."""

    MOMENT = 0.001

    def __init__(self):
        self.asked = []

    def sleep(self, seconds):
        self.asked.append(("sleep", seconds))
        threading.Event().wait(min(seconds, self.MOMENT))

    def event(self, is_set=False, set_by_wait=False):
        """A ``cancel_event`` whose waits are recorded too; ``set_by_wait``: the user cancels during the first."""
        waits = self

        class RecordedEvent(threading.Event):
            def wait(self, timeout=None):
                waits.asked.append(("event", timeout))
                if set_by_wait:
                    self.set()
                return super().wait(min(timeout, waits.MOMENT))

        event = RecordedEvent()
        if is_set:
            event.set()
        return event


@pytest.fixture
def waits(monkeypatch):
    import time

    from flowgate.ai.invoke.engine.providers import remote

    recorded = RecordedWaits()
    monkeypatch.setattr(remote, "time", SimpleNamespace(sleep=recorded.sleep, monotonic=time.monotonic))
    return recorded


@pytest.fixture
def flaky_queue(monkeypatch):
    """``flaky_queue(name=errors)``: those calls of the real Agent job queue fail first, then reach it."""
    from flowgate.ai.agents.jobs import AgentJobService

    def install(**errors):
        script = ScriptedErrors(**errors)
        for name in errors:
            def call(service, *args, _name=name, _real=getattr(AgentJobService, name), **kwargs):
                script.called(_name)
                return _real(service, *args, **kwargs)
            monkeypatch.setattr(AgentJobService, name, call)
        return script

    return install


# ── The model calls of a remote API connection ──────────────────────────────────────────────────

class ApiWatch:
    """Runs ``AgentTransport._watch`` on a scripted Job.

    Its clock is ``watchdog.now``; each wait moves it by what was asked, or by ``wait_takes`` seconds when set.
    """

    def __init__(self, watchdog, waits):
        self.watchdog, self.waits, self.wait_takes = watchdog, waits, None

    def sleep(self, seconds):
        self.waits.sleep(seconds)
        self.watchdog.now += seconds if self.wait_takes is None else self.wait_takes

    def run(self, jobs, cancelled=False):
        """``(stop, info)`` of the watch of a 10 second call; ``cancelled``: its caller has cancelled it."""
        from flowgate.ai.invoke.engine.providers.remote_api import AgentTransport

        info = {}
        transport = AgentTransport(target_agent_id="agt-1", requester=None, ai_run_id="r-1",
                                   cancelled=lambda: cancelled)
        return transport._watch(jobs, "job-1", "att-1", info, None, 10), info


@pytest.fixture
def api_watch(watchdog, waits, monkeypatch):
    from flowgate.ai.invoke.engine.providers import remote_api

    driver = ApiWatch(watchdog, waits)
    monkeypatch.setattr(remote_api, "time", SimpleNamespace(sleep=driver.sleep, monotonic=lambda: watchdog.now))
    return driver


@pytest.fixture
def api_waits(waits, monkeypatch):
    """``waits`` that also records the waits of the remote API watch, on the real clock."""
    import time

    from flowgate.ai.invoke.engine.providers import remote_api

    monkeypatch.setattr(remote_api, "time", SimpleNamespace(sleep=waits.sleep, monotonic=time.monotonic))
    return waits


@pytest.fixture
def lost_watch(flaky_queue):
    """``lost_watch(job)``: stage updates fail from the ``job``-th Job on, and only while ``when()`` is true.

    ``errors`` are the failures of other queue calls, as in ``flaky_queue``.
    """
    def install(job=1, when=lambda: True, error=deadlock, **errors):
        def updates():
            while True:
                yield error() if script.count("enqueue_remote_cli") >= job and when() else None

        script = flaky_queue(enqueue_remote_cli=[], advance_ai_jobs=updates(), **errors)
        return script

    return install


@pytest.fixture
def enqueue_answer_lost(monkeypatch):
    """The queue stores each new Job, but the database connection is lost before the caller hears of it."""
    from flowgate.ai.agents.jobs import AgentJobService

    enqueue = AgentJobService.enqueue_remote_cli

    def stored_then_lost(service, **fields):
        enqueue(service, **fields)
        raise lost_connection()

    monkeypatch.setattr(AgentJobService, "enqueue_remote_cli", stored_then_lost)
