"""AI invoke provider process: scripted process endings for the invoke engine.

``ai_executor`` (``fakes/ai``) answers with a classification only. The invoke engine also reads what
the provider process left on the run -- its exit code, whether a watchdog ended it, its output -- so
this stand-in plays the whole process: each step sets those run fields the way the CLI executor
(``engine/providers/cli.py``) does and returns that executor's classification. No CLI process and no
provider API is started. The judge's settle wait (``ORACLE_SETTLE_SEC``) is cut to zero.

    provider_process.exits(0, work=lambda run: ...)   # ends normally; ``work`` is what the worker did
    provider_process.exits(2)                         # ends with exit code 2 after the fast-fail window
    provider_process.exits(1, fast=True)              # ends with exit code 1 at once: a startup failure
    provider_process.times_out()                      # the no-progress watchdog ended it
    provider_process.fails_to_start("not found")      # the command could not be started
    provider_process.runs_until_cancelled()           # stays running until the run is cancelled
    provider_process.pauses_at_boundary()             # ends its step at the pause a user asked for

Unscripted executions end normally with exit code 0 and leave nothing.

``chat_press_hold`` holds a chat press between its admitted run and the press registry's record of
that run, the window in which a stop of the press is still pending. ``stop_check_hold`` holds a chat
press at one of admission's stop checks; ``worktree_prepare_hold`` holds it while its group worktree
is prepared and records the first source syncs that ran.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import pytest

HOLD_LIMIT_SECONDS = 10


@dataclass
class Step:
    exit_code: Optional[int] = 0
    fast: bool = False
    timed_out: bool = False
    watchdog: Optional[str] = None
    spawn_failure: Optional[str] = None
    until_cancelled: bool = False
    until_paused: bool = False
    output: str = ""
    work: Optional[Callable[[dict], None]] = None


class ProviderProcess:
    def __init__(self):
        self.calls: list[dict] = []
        self._steps: list[Step] = []
        self._stop = threading.Event()

    def exits(self, code: int = 0, *, fast: bool = False, output: str = "",
              work: Optional[Callable[[dict], None]] = None) -> "ProviderProcess":
        self._steps.append(Step(exit_code=code, fast=fast, output=output, work=work))
        return self

    def times_out(self, kind: Optional[str] = "no_progress", *,
                  work: Optional[Callable[[dict], None]] = None) -> "ProviderProcess":
        """The watchdog ended it (``kind``: ``no_progress`` or ``absolute_cap``); ``None`` is a plain expiry."""
        self._steps.append(Step(exit_code=None, timed_out=True, watchdog=kind, work=work))
        return self

    def fails_to_start(self, detail: str = "command not found") -> "ProviderProcess":
        self._steps.append(Step(spawn_failure=detail))
        return self

    def runs_until_cancelled(self) -> "ProviderProcess":
        """The next execution stays live until its run is cancelled (at most ``HOLD_LIMIT_SECONDS``)."""
        self._steps.append(Step(until_cancelled=True))
        return self

    def pauses_at_boundary(self, *, work: Optional[Callable[[dict], None]] = None) -> "ProviderProcess":
        """The next execution runs until its run is asked to pause, then ends its step at that boundary.

        At a step boundary the inbox self-chain withholds the next step's token through
        ``mark_user_paused``; this step makes that same call once the pause is stored and exits 0.
        """
        self._steps.append(Step(until_paused=True, work=work))
        return self

    def stop(self) -> None:
        """End every execution still waiting for a cancel."""
        self._stop.set()

    def execute(self, kind: str, provider: dict, prompt: str, run: dict):
        self.calls.append({"kind": kind, "provider": provider, "prompt": prompt, "run_id": run.get("run_id")})
        step = self._steps.pop(0) if self._steps else Step()
        if step.spawn_failure is not None:
            return "spawn_failed", step.spawn_failure
        if step.work is not None:
            step.work(run)
        cancel = run["cancel_event"]
        if step.until_paused:
            from flowgate.ai.invoke import service

            deadline = time.monotonic() + HOLD_LIMIT_SECONDS
            while not cancel.is_set() and not self._stop.is_set() and time.monotonic() < deadline:
                if run.get("pause_requested") and service.mark_user_paused(run["group_id"], run["run_id"]):
                    break
                cancel.wait(0.02)
        if step.until_cancelled:
            deadline = time.monotonic() + HOLD_LIMIT_SECONDS
            while not cancel.is_set() and not self._stop.is_set() and time.monotonic() < deadline:
                cancel.wait(0.02)
        cancelled = cancel.is_set()
        run["stdout_tail"] = step.output
        run["stderr_tail"] = ""
        if step.timed_out:
            if step.watchdog:
                run["watchdog_kill"] = {"kind": step.watchdog, "stalled_sec": 0, "elapsed_sec": 0,
                                        "threshold_sec": int(run.get("timeout_sec") or 0),
                                        "absolute_cap_sec": None, "progress_observations": 0}
            run["exit_code"] = None
            run["timed_out"] = True
            return "started_ok", None
        run["exit_code"] = None if cancelled else step.exit_code
        if not cancelled and step.fast and step.exit_code not in (None, 0):
            return "fast_fail", f"exit {step.exit_code} within 0s"
        return "started_ok", None

    @property
    def prompts(self) -> list[str]:
        return [call["prompt"] for call in self.calls]

    @property
    def provider_ids(self) -> list[str]:
        return [call["provider"].get("id") for call in self.calls]


@pytest.fixture
def provider_process(monkeypatch):
    """A ``ProviderProcess`` in place of the invoke engine's CLI and API provider executors."""
    from flowgate.ai.invoke.engine import runtime

    fake = ProviderProcess()
    seam = runtime._svc()
    monkeypatch.setattr(seam, "_cli_execute", lambda provider, prompt, run: fake.execute("cli", provider, prompt, run))
    monkeypatch.setattr(seam, "_api_execute", lambda provider, prompt, run: fake.execute("api", provider, prompt, run))
    monkeypatch.setattr(seam, "ORACLE_SETTLE_SEC", 0)
    # Run ids restart with every test database, so a finished run of an earlier test would answer
    # for this test's run of the same id: each test starts with an empty registry, like a fresh server.
    with seam._runs_lock:
        seam._runs.clear()
    yield fake
    fake.stop()


class PressHold:
    def __init__(self):
        self.reached = threading.Event()
        self.release = threading.Event()


@pytest.fixture
def chat_press_hold(monkeypatch):
    """Hold every chat press after its run is admitted, before the press registry records that run.

    ``reached`` is set once a press waits there; set ``release`` to let it go on (it goes on by
    itself after ``HOLD_LIMIT_SECONDS``).
    """
    from flowgate.interaction.chat.runtime import start_requests

    hold = PressHold()
    complete = start_requests.complete

    def held(*args, **kwargs):
        hold.reached.set()
        hold.release.wait(HOLD_LIMIT_SECONDS)
        return complete(*args, **kwargs)

    monkeypatch.setattr(start_requests, "complete", held)
    yield hold
    hold.release.set()


class StopCheckHold(PressHold):
    def __init__(self):
        super().__init__()
        self.calls: list[int] = []
        self.at: Optional[int] = None

    def hold_at(self, check: int) -> "StopCheckHold":
        """Hold the press at its ``check``-th stop check (1-based), counted from this call on."""
        self.calls.clear()
        self.at = check
        return self


@pytest.fixture
def stop_check_hold(monkeypatch):
    """Count admission's stop checks (``start_requests.stop_requested``) and hold the press at the one set with
    ``hold_at(n)``.

    ``calls`` has one entry per check; ``reached`` is set once a press waits at the held check; set ``release``
    to let it go on (it goes on by itself after ``HOLD_LIMIT_SECONDS``). Each check answers as the real one.
    """
    from flowgate.interaction.chat.runtime import start_requests

    hold = StopCheckHold()
    check = start_requests.stop_requested

    def held():
        hold.calls.append(1)
        if len(hold.calls) == hold.at:
            hold.reached.set()
            hold.release.wait(HOLD_LIMIT_SECONDS)
        return check()

    monkeypatch.setattr(start_requests, "stop_requested", held)
    yield hold
    hold.release.set()


class WorktreeHold(PressHold):
    def __init__(self):
        super().__init__()
        self.synced: list[tuple] = []


@pytest.fixture
def worktree_prepare_hold(monkeypatch):
    """Hold every AI start while its group worktree is prepared (``_require_group_worktree``) and record the first
    source syncs (``_ensure_initial_source_sync``) that ran.

    ``reached`` is set once a start waits there; set ``release`` to let it go on (it goes on by itself after
    ``HOLD_LIMIT_SECONDS``). ``synced`` lists the positional arguments of each first sync; both steps then run
    for real.
    """
    from flowgate.ai.invoke import service

    hold = WorktreeHold()
    prepare, sync = service._require_group_worktree, service._ensure_initial_source_sync

    def held_prepare(*args, **kwargs):
        hold.reached.set()
        hold.release.wait(HOLD_LIMIT_SECONDS)
        return prepare(*args, **kwargs)

    def watched_sync(*args, **kwargs):
        hold.synced.append(args)
        return sync(*args, **kwargs)

    monkeypatch.setattr(service, "_require_group_worktree", held_prepare)
    monkeypatch.setattr(service, "_ensure_initial_source_sync", watched_sync)
    yield hold
    hold.release.set()
