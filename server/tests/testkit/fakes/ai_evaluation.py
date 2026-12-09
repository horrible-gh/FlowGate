"""AI evaluation worker: the judge's and the target's answers, and a clean end of the worker threads.

An evaluation talks to its judge and target through the same provider transports as a connection test, so
``connection_transport`` (testkit.fakes.ai_providers) plays them, one scripted answer per call in the order the
worker asks: the judge's task, the target's report, the judge's review.

    transport.answers(judge_task()).answers("report").answers(judge_review(80))
    response = client.post("/api/v1/ai-evaluations", json={...})
    evaluation_run.join()                      # the worker has settled the evaluation

``evaluation_run`` also ends every worker thread when the test ends, so none outlives it.
"""
from __future__ import annotations

import json
import threading

import pytest

from testkit.fakes.ai_providers import connection_transport  # noqa: F401  (fixture the run is built on)

WORKER_PREFIX = "ai-evaluation-"
JOIN_LIMIT_SECONDS = 15
CRITERION_KEYS = ("instruction_understanding", "task_decomposition", "reasoning", "execution",
                  "verification", "reporting")
CHECK_COMMAND = "python -m unittest discover -s checks"


def judge_task(*, title: str = "Add two numbers", instruction: str = "Write add(a, b) into output/add.py.",
               files: list[dict] | None = None, checks: dict | None = None) -> str:
    """The judge's reply to the prepare prompt: a task with its starting files and the evaluation standard.

    ``checks`` (``unittest_checks`` / ``echo_checks``) are the unittest files the server runs after the target.
    """
    task = {
        "title": title, "summary": "Implement a small function.", "instruction": instruction,
        "files": [{"path": "calc.py", "content": "VALUE = 1\n"}] if files is None else files,
        "constraints": ["add() returns the sum"],
        "criteria": {key: f"{key} standard" for key in CRITERION_KEYS},
    }
    if checks is not None:
        task["checks"] = checks
    return json.dumps(task)


def unittest_checks(source: str, *, command: str = CHECK_COMMAND) -> dict:
    """The judge's checks: one unittest module ``checks/test_out.py`` run from the evaluation directory."""
    return {"files": [{"path": "test_out.py", "content": source}], "command": command}


def echo_checks(output: str, exit_code: int = 0) -> dict:
    """Checks whose module writes ``output`` to stderr and ends the run with ``exit_code`` while unittest loads it,
    so the check run reports exactly that output (a summary line, a traceback) as unittest would."""
    source = f"import os\nimport sys\n\nsys.stderr.write({output!r})\nsys.stderr.flush()\nos._exit({exit_code})\n"
    return unittest_checks(source)


def judge_review(score: int | dict = 80, *, review: str = "Solid work.") -> str:
    """The judge's reply to the review prompt: one score for each criterion (an int, or ``{criterion: score}``)."""
    scores = score if isinstance(score, dict) else {key: score for key in CRITERION_KEYS}
    return json.dumps({"scores": {key: {"score": value, "rationale": f"{key} ok"} for key, value in scores.items()},
                       "review": review})


class EvaluationRun:
    """The evaluation worker threads of one test."""

    def __init__(self, transport):
        self.transport = transport

    def threads(self) -> list[threading.Thread]:
        return [thread for thread in threading.enumerate() if thread.name.startswith(WORKER_PREFIX)]

    def join(self) -> None:
        """Release held steps and wait until every worker has stored its outcome and ended."""
        self.transport.release()
        for thread in self.threads():
            thread.join(JOIN_LIMIT_SECONDS)
            assert not thread.is_alive(), f"{thread.name} did not end"


@pytest.fixture
def evaluation_run(connection_transport, storage_root):  # noqa: F811
    """Scripted providers for evaluations (``evaluation_run.transport``) and a per-test Scratch storage."""
    run = EvaluationRun(connection_transport)
    yield run
    run.join()


@pytest.fixture
def worker_launch_fails(monkeypatch):
    """The evaluation service cannot start its worker thread. Only the service's own reference to ``threading`` is
    replaced (the lock it keeps stays real); calling the returned function puts the real ``Thread`` back."""
    from types import SimpleNamespace

    from flowgate.ai.evaluation import service

    class BrokenThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(service, "threading", SimpleNamespace(RLock=threading.RLock, Thread=BrokenThread))
    return lambda: monkeypatch.setattr(service, "threading", threading)
