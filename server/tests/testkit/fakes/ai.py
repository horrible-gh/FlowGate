"""AI provider / CLI execution: an executor that returns prepared answers and records requests.

The invoke engine reaches its provider executors through one compatibility seam
(``flowgate.ai.invoke.engine.runtime._svc()``); the fake replaces the two executors there, so no
CLI process and no provider API is started.
"""
from __future__ import annotations

import threading

import pytest

STARTED_OK = "started_ok"
HOLD_LIMIT_SECONDS = 10


class FakeAiExecutor:
    """Answers are ``(classification, failure_detail)``, the executors' return shape."""

    def __init__(self):
        self.calls: list[dict] = []
        self._answers: list[tuple] = []
        self.default = (STARTED_OK, None)
        self._seam = None
        self._hooks = ()
        self._gate = threading.Event()
        self._gate.set()

    def answer(self, classification: str = STARTED_OK, detail: str | None = None) -> "FakeAiExecutor":
        """Queue the answer for the next execution; unqueued executions get ``default``."""
        self._answers.append((classification, detail))
        return self

    def hold(self) -> "FakeAiExecutor":
        """Keep the next executions running (their run stays live) until ``release``.

        A held execution gives up after ``HOLD_LIMIT_SECONDS`` so that a failing test cannot hang.
        """
        self._gate.clear()
        return self

    def release(self) -> None:
        self._gate.set()

    def execute(self, kind: str, provider: dict, prompt: str, run: dict):
        self.calls.append({"kind": kind, "provider": provider, "prompt": prompt, "run": run})
        self._gate.wait(HOLD_LIMIT_SECONDS)
        return self._answers.pop(0) if self._answers else self.default

    @property
    def prompts(self) -> list[str]:
        return [call["prompt"] for call in self.calls]

    def installed(self) -> bool:
        """True while the provider executors of the invoke engine are this fake's."""
        seam, hooks = self._seam, self._hooks
        return seam is not None and seam._cli_execute is hooks[0] and seam._api_execute is hooks[1]


@pytest.fixture
def ai_executor(store, monkeypatch):
    """A ``FakeAiExecutor`` in place of the CLI and API provider executors. The judge's settle wait
    (``ORACLE_SETTLE_SEC``) is cut to zero: the fake commits nothing late, and the real wait would hold every
    test that releases a run for seconds."""
    from flowgate.ai.invoke.engine import runtime

    fake = FakeAiExecutor()
    seam = runtime._svc()

    def run_cli(provider, prompt, run):
        return fake.execute("cli", provider, prompt, run)

    def run_api(provider, prompt, run):
        return fake.execute("api", provider, prompt, run)

    monkeypatch.setattr(seam, "_cli_execute", run_cli)
    monkeypatch.setattr(seam, "_api_execute", run_api)
    monkeypatch.setattr(seam, "ORACLE_SETTLE_SEC", 0)
    fake._seam, fake._hooks = seam, (run_cli, run_api)
    yield fake
    fake.release()
