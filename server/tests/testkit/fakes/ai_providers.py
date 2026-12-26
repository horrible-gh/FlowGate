"""AI provider connection tests: scripted provider transports and a resolver for endpoint hosts.

A connection test sends one prompt through the invoke engine's provider transports
(``engine/providers/api.probe_api_completion`` and ``cli.probe_cli_completion``). ``connection_transport``
replaces both, records what they were asked and plays the outcome each step scripts, so no CLI process
and no API request is started:

    connection_transport.answers("pong")             # the provider answered
    connection_transport.answers_without_text("output_limit_reached", "finish_reason=length")  # no text, cause known
    connection_transport.answers_cut_off("half an answer", "finish_reason=length")  # text, cut at the output limit
    connection_transport.fails("auth_failed")        # any failure kind of the invoke engine's probe
    connection_transport.fails("timeout", agent_job={"claimed_at": ..., "started_at": ...})  # remote timeout
    connection_transport.raises(RuntimeError("x"))   # the transport crashed
    connection_transport.holds()                     # the next step stays running until ``release``
    connection_transport.holds(ignore_cancel=True)   # ... and ends only when released, even after a cancel
    connection_transport.holds_before_check()        # the worker waits before its provider check
    connection_transport.wait_entered()              # the held step has reached the transport
    connection_transport.finish()                    # release, then wait until every worker handled its outcome

Unscripted steps answer ``"pong"``. ``endpoint_lookup`` stands in for the name resolver the endpoint guard
asks: ``endpoint_lookup.resolves("api.example.test", "93.184.216.34")``.

Every wait is on an event with a time limit (``HOLD_LIMIT_SECONDS``); nothing polls or sleeps.
"""
from __future__ import annotations

import json
import re
import socket
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest

HOLD_LIMIT_SECONDS = 10
WORKER_PREFIX = "ai-connection-test-"


@dataclass
class Step:
    kind: str = "ok"
    text: str = "pong"
    error: Optional[BaseException] = None
    hold: bool = False
    ignore_cancel: bool = False
    empty_reason: str = ""
    diagnostic: str = ""
    truncated: bool = False
    agent_job: Optional[dict] = None


class ConnectionTransport:
    def __init__(self):
        self.calls: list[dict] = []
        self.outcomes: list[str] = []  # what each finished step handed back to the worker
        self.entered = threading.Event()
        self.checked = threading.Event()
        self._steps: list[Step] = []
        self._wakers: list[threading.Event] = []
        self._gate = threading.Event()
        self._gate.set()
        self._check_gate = threading.Event()
        self._check_gate.set()

    def answers(self, text: str = "pong") -> "ConnectionTransport":
        self._steps.append(Step("ok", text))
        return self

    def answers_without_text(self, empty_reason: str, diagnostic: str = "") -> "ConnectionTransport":
        """The provider answered, but with no text, and the wire named the cause."""
        self._steps.append(Step("ok", "", empty_reason=empty_reason, diagnostic=diagnostic))
        return self

    def answers_cut_off(self, text: str, diagnostic: str = "") -> "ConnectionTransport":
        """The provider answered with text, but generation stopped at the output limit."""
        self._steps.append(Step("ok", text, diagnostic=diagnostic, truncated=True))
        return self

    def fails(self, kind: str, *, agent_job: Optional[dict] = None) -> "ConnectionTransport":
        """The step fails with ``kind``; ``agent_job`` is the Agent Job times a remote timeout carries."""
        self._steps.append(Step(kind, agent_job=agent_job))
        return self

    def raises(self, error: BaseException) -> "ConnectionTransport":
        self._steps.append(Step(error=error))
        return self

    def holds(self, *, ignore_cancel: bool = False, then: str = "ok") -> "ConnectionTransport":
        """The next step runs until ``release`` (at most ``HOLD_LIMIT_SECONDS``), then ends with ``then``.

        Without ``ignore_cancel`` a cancel ends it at once as the real transports do (a cancelled outcome).
        """
        self._gate.clear()
        self._steps.append(Step(then, "pong", hold=True, ignore_cancel=ignore_cancel))
        return self

    def holds_before_check(self) -> "ConnectionTransport":
        """The next worker waits (already running) before it checks that its provider is still offered."""
        self._check_gate.clear()
        return self

    def release(self) -> None:
        self._gate.set()
        self._check_gate.set()
        for woken in list(self._wakers):
            woken.set()

    def wait_entered(self) -> None:
        """Block until a step has reached the transport (the worker is inside the provider call)."""
        assert self.entered.wait(HOLD_LIMIT_SECONDS), "no connection test step reached the transport"

    def wait_checked(self) -> None:
        """Block until a worker has arrived at its provider check."""
        assert self.checked.wait(HOLD_LIMIT_SECONDS), "no connection test worker reached its provider check"

    def finish(self) -> None:
        """Release every held step and wait until the workers have stored their outcomes and ended."""
        self.release()
        for worker in threading.enumerate():
            if worker.name.startswith(WORKER_PREFIX):
                worker.join(HOLD_LIMIT_SECONDS)
                assert not worker.is_alive(), f"{worker.name} did not end"

    def wait_check_gate(self) -> None:
        self._check_gate.wait(HOLD_LIMIT_SECONDS)

    def execute(self, kind: str, kwargs: dict):
        self.calls.append({"transport": kind, **kwargs})
        step = self._steps.pop(0) if self._steps else Step()
        handle = kwargs["handle"]
        woken = threading.Event()
        if step.hold:
            handle.bind(woken.set)
            self._wakers.append(woken)
        self.entered.set()
        if step.hold:
            if step.ignore_cancel:
                self._gate.wait(HOLD_LIMIT_SECONDS)
            elif not self._gate.is_set():
                woken.wait(HOLD_LIMIT_SECONDS)
            if handle.cancelled and not step.ignore_cancel:
                self.outcomes.append("cancelled")
                return _outcome("cancelled")
        if step.error is not None:
            self.outcomes.append("raised")
            raise step.error
        self.outcomes.append(step.kind)
        return _outcome(step.kind, step.text if step.kind == "ok" else "", step.empty_reason, step.diagnostic,
                        step.truncated, step.agent_job)

    @property
    def prompts(self) -> list[str]:
        return [call["prompt"] for call in self.calls]


def _outcome(kind: str, text: str = "", empty_reason: str = "", diagnostic: str = "", truncated: bool = False,
             agent_job: Optional[dict] = None):
    from flowgate.ai.invoke.engine import runtime

    return runtime.ProbeOutcome(kind, text, empty_reason=empty_reason, diagnostic=diagnostic, truncated=truncated,
                                agent_job=agent_job)


@pytest.fixture
def connection_transport(store, monkeypatch):
    """A ``ConnectionTransport`` in place of the API and CLI probe transports; workers are joined at the end."""
    from flowgate.ai.invoke.engine.providers import api as provider_api, cli as provider_cli
    from flowgate.ai.providers import connection_test

    fake = ConnectionTransport()
    monkeypatch.setattr(provider_api, "probe_api_completion", lambda **kwargs: fake.execute("api", kwargs))
    monkeypatch.setattr(provider_cli, "probe_cli_completion", lambda **kwargs: fake.execute("cli", kwargs))
    effective = connection_test.still_effective

    def checked(subject):
        fake.checked.set()
        fake.wait_check_gate()
        return effective(subject)

    monkeypatch.setattr(connection_test, "still_effective", checked)
    yield fake
    fake.finish()


class EndpointLookup:
    """Answers of the name resolver by host; a host that is not scripted cannot be looked up.

    The server of this run's test database is the one exception: its driver opens connections through the same
    resolver, so that host gets the real answer and is not noted in ``lookups``.
    """

    def __init__(self):
        self.hosts: dict[str, list[str]] = {}
        self.lookups: list[str] = []
        self._real = socket.getaddrinfo

    def resolves(self, host: str, *addresses: str) -> "EndpointLookup":
        self.hosts[host] = list(addresses)
        return self

    def getaddrinfo(self, host, port, *args, **kwargs):
        from testkit import db

        if host is not None and host not in self.hosts and host == db.server_host():
            return self._real(host, port, *args, **kwargs)
        self.lookups.append(host)
        if host not in self.hosts:
            raise socket.gaierror(socket.EAI_NONAME, "unknown host")
        return [(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
                for address in self.hosts[host]]


@pytest.fixture
def endpoint_lookup(monkeypatch):
    """The endpoint guard's name resolver, scripted per host."""
    fake = EndpointLookup()
    monkeypatch.setattr(socket, "getaddrinfo", fake.getaddrinfo)
    return fake


class WorkerStart:
    """Whether the thread of a connection test worker may start; ``failing`` makes ``Thread.start`` raise for it."""

    def __init__(self):
        self.failing = False
        self.refused = 0


@pytest.fixture
def worker_start(monkeypatch):
    """A ``WorkerStart`` switch: while ``failing`` is true a connection test worker cannot be started."""
    fake = WorkerStart()
    original = threading.Thread.start

    def start(thread):
        if fake.failing and thread.name.startswith(WORKER_PREFIX):
            fake.refused += 1
            raise RuntimeError("can't start new thread")
        return original(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    return fake


# ── Remote Agents: a pull Agent thread and a clock for the Agent job queue ──────────────────────

HTTP_STATUS_MARK = re.compile(r"__FLOWGATE_HTTP_STATUS_([0-9a-f]+)__")


class PullAgent(threading.Thread):
    """Claims every Job of its Agent through the public queue calls and answers with ``behaviour(agent, job)``."""

    def __init__(self, credential, behaviour, deadline=30.0):
        super().__init__(daemon=True)
        from flowgate.ai.agents.jobs import AgentJobService

        self.credential, self.behaviour, self.jobs = credential, behaviour, AgentJobService()
        self.received, self.error, self.stop_event = [], None, threading.Event()
        self.deadline = time.monotonic() + deadline
        self.start()

    def run(self):
        try:
            while not self.stop_event.is_set() and time.monotonic() < self.deadline:
                got = self.jobs.claim(self.credential)
                if got is None:
                    self.stop_event.wait(0.01)
                    continue
                self.received.append(got["job"])
                self.behaviour(self, got["job"])
        except Exception as exc:  # noqa: BLE001 - read back by the fixture
            self.error = exc

    def begin(self, job):
        self.jobs.started(self.credential, job["job_id"], job["attempt_id"], job["lease_token"])

    def report(self, job, status="DONE", **fields):
        result = {"status": status, "exit_code": 0 if status == "DONE" else None, "stdout": "", "stderr": "",
                  "stdout_truncated": False, "stderr_truncated": False, "diagnostics": None, "end_reason": None,
                  "duration_seconds": 1.0, "reported_at": "2026-01-01T00:00:01Z", **fields}
        self.jobs.report(self.credential, job["job_id"], job["attempt_id"], job["lease_token"], result)


@pytest.fixture
def pull():
    """``pull(agent, behaviour)``: a running ``PullAgent``; all are stopped at the end."""
    started = []

    def answer(agent, behaviour):
        started.append(PullAgent(agent["credential"], behaviour))
        return started[-1]

    yield answer
    for thread in started:
        thread.stop_event.set()
    for thread in started:
        thread.join(5)
        assert thread.error is None, repr(thread.error)


def completes(stdout="final answer"):
    """A behaviour: start the Job and report it done with ``stdout``."""
    def behaviour(agent, job):
        agent.begin(job)
        agent.report(job, stdout=stdout)
    return behaviour


def ends(status, exit_code, duration=60.0):
    """A behaviour: start the Job and report it ended as ``status`` with ``exit_code``."""
    def behaviour(agent, job):
        agent.begin(job)
        agent.report(job, status, exit_code=exit_code, stderr="boom", duration_seconds=duration)
    return behaviour


def refuses(status, fields):
    """A behaviour: answer before the CLI starts; ``fields`` may be a function of the Job."""
    return lambda agent, job: agent.report(job, status, **(fields(job) if callable(fields) else fields))


def starts(started):
    """A behaviour: start the Job and leave it running; the event ``started`` is set then."""
    def behaviour(agent, job):
        agent.begin(job)
        started.set()
    return behaviour


def in_turn(*behaviours):
    """A behaviour: the first Job gets the first of ``behaviours``, the second Job the second, and so on."""
    return lambda agent, job: behaviours[len(agent.received) - 1](agent, job)


def answers_http(status, body="", curl_exit=0):
    """A behaviour that plays ``curl``: the body plus the HTTP status marker the server asked for."""
    def behaviour(agent, job):
        agent.begin(job)
        nonce = HTTP_STATUS_MARK.search(job["stdin_text"]).group(1)
        mark = f"\n__FLOWGATE_HTTP_STATUS_{nonce}__{status:03d}\n" if status is not None else ""
        agent.report(job, "DONE" if curl_exit == 0 else "FAILED", exit_code=curl_exit, stdout=body + mark,
                     stderr="" if curl_exit == 0 else "curl: (6) Could not resolve host")
    return behaviour


def ok_chat(text="remote hello"):
    """A behaviour: ``answers_http`` with a chat completion that says ``text``."""
    return answers_http(200, json.dumps({"choices": [{"message": {"content": text}}]}))


def rejects(reason):
    """A behaviour: the Agent rejects the Job with ``end_reason=reason``."""
    return lambda agent, job: agent.report(job, "REJECTED", end_reason=reason)


class AgentJobClock:
    """The time of the Agent job queue: the real time plus an offset the test moves by hand.

    After ``stop()`` every read gives the same moment until ``advance`` moves it."""

    def __init__(self):
        self.offset = timedelta(0)
        self.stopped_at = None

    def now(self):
        return (self.stopped_at or datetime.now(timezone.utc)) + self.offset

    def stop(self) -> None:
        """From now on only ``advance`` moves the time, so jobs can be created at the same moment."""
        self.stopped_at = datetime.now(timezone.utc)

    def advance(self, seconds: float) -> None:
        self.offset += timedelta(seconds=seconds)


@pytest.fixture
def agent_job_clock(monkeypatch):
    """An ``AgentJobClock`` that stamps leases, claim waits and cancel graces of the Agent job queue."""
    from flowgate.ai.agents import jobs

    clock = AgentJobClock()
    monkeypatch.setattr(jobs, "_now", clock.now)
    return clock


@pytest.fixture
def agent_silence(monkeypatch):
    """The clock the Agent registry judges ``online`` by: ``advance(seconds)`` makes every Agent that has not
    reported since then ``offline`` (the Agent job queue keeps its own clock, ``agent_job_clock``)."""
    from flowgate.ai.agents import registry

    clock = AgentJobClock()
    monkeypatch.setattr(registry, "now", clock.now)
    return clock


# ── Repeat limit reads that fail in the database ────────────────────────────────────────────────

_LIMIT_READS = {
    "personal": lambda sql, params: "from user_ai_preferences" in sql,
    "system": lambda sql, params: "from system_settings" in sql and "ai_repeat_count_max" in params,
}


class FailingReads:
    """The test database with chosen repeat limit reads broken: ``fail("personal")``, ``fail("personal", "system")``,
    ``restore()``.

    A broken read is sent as a query on a table that does not exist, so the error is the database's own and no stored
    value is touched. SQLite would go on with the transaction after it; here it refuses every statement until a
    ``ROLLBACK TO SAVEPOINT``, as PostgreSQL does.
    """

    def __init__(self, backend):
        from flowgate.infra.db import dialect

        self._backend = backend
        self._broken: tuple = ()
        self.aborts = backend.db_type == dialect.SQLITE

    def __getattr__(self, name):
        return getattr(self._backend, name)

    def fail(self, *reads: str) -> None:
        self._broken = tuple(_LIMIT_READS[name] for name in reads)

    def restore(self) -> None:
        self._broken = ()

    def breaks(self, sql: str, params) -> bool:
        text = " ".join(sql.lower().split())
        return any(chosen(text, list(params or [])) for chosen in self._broken)

    def sent(self, sql: str, params):
        return ("SELECT 1 FROM no_such_limit_table", []) if self.breaks(sql, params) else (sql, params)

    def fetch_one(self, sql, params=None):
        return self._backend.fetch_one(*self.sent(sql, params))

    def fetch_all(self, sql, params=None):
        return self._backend.fetch_all(*self.sent(sql, params))

    @contextmanager
    def begin_transaction(self):
        with self._backend.begin_transaction() as txn:
            wrapped = _AbortingTransaction(self, txn)
            yield wrapped
            wrapped.require_usable()


class _AbortingTransaction:
    def __init__(self, reads: FailingReads, txn):
        self._reads, self._txn, self._aborted = reads, txn, False

    def __getattr__(self, name):
        return getattr(self._txn, name)

    def require_usable(self) -> None:
        if self._aborted:
            raise sqlite3.OperationalError("current transaction is aborted")

    def execute(self, sql, params=None):
        if sql.lstrip().upper().startswith("ROLLBACK TO SAVEPOINT"):
            self._aborted = False
        self.require_usable()
        broken = self._reads.breaks(sql, params)
        try:
            return self._txn.execute(*self._reads.sent(sql, params))
        except Exception:
            self._aborted = broken and self._reads.aborts
            raise


@pytest.fixture
def failing_reads(store, monkeypatch):
    """A ``FailingReads`` under the test's store; nothing fails until ``fail``."""
    reads = FailingReads(store._db)
    monkeypatch.setattr(store, "_db", reads)
    return reads
