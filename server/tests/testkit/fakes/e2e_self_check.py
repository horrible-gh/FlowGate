"""A fake verification command for the Self-check e2e scenarios.

``fake_check`` stands in for a real test runner. A Self-check run asks the server to execute
``python <script> <plan> <log> [extra args]``; the server's own queue worker starts that process exactly as it
starts ``pytest``. Invocation ``n`` prints the stdout and stderr of ``steps[n]`` (the last step
repeats), exits with its code and records what the process saw (its working folder and the extra arguments), so a
scenario asserts on what the server really ran, not only on what it reported.

    fake_check.steps([{"code": 3, "stdout": "1 failed\\n"}])
    queued = client.post(runs, json_body=fake_check.request("label"))   # program, args and timeout of the run
    fake_check.invocations()                                            # [{"n": 0, "cwd": ..., "extra": ["label"], ...}]

The plan and the record live in the test's runtime folder, outside the worktree, so a run never changes the Flow's files.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

FAKE_CHECK_SOURCE = r'''
import json, os, sys

plan_path, log_path = sys.argv[1], sys.argv[2]
with open(plan_path, encoding="utf-8") as handle:
    steps = json.load(handle)["steps"]
try:
    with open(log_path, encoding="utf-8") as handle:
        seen = sum(1 for _ in handle)
except OSError:
    seen = 0
step = steps[min(seen, len(steps) - 1)]
with open(log_path, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({"n": seen, "cwd": os.getcwd(), "extra": sys.argv[3:], "exit_code": step["code"]}) + "\n")
sys.stdout.write(step.get("stdout", ""))
sys.stderr.write(step.get("stderr", ""))
sys.exit(step["code"])
'''


class FakeCheck:
    """A verification command whose behaviour is a list of steps: ``{"code": exit status, "stdout": ..., "stderr": ...}``."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.script = self.folder / "fake_check.py"
        self.plan = self.folder / "plan.json"
        self.log = self.folder / "calls.jsonl"
        self.script.write_text(FAKE_CHECK_SOURCE, encoding="utf-8")
        self.steps([{"code": 0}])

    def steps(self, steps: list[dict]) -> "FakeCheck":
        self.plan.write_text(json.dumps({"steps": steps}), encoding="utf-8")
        return self

    def request(self, *extra: str, timeout_seconds: int = 60) -> dict:
        """The body of a Self-check run request that makes the server run this command."""
        return {"program": "python", "args": [str(self.script), str(self.plan), str(self.log), *extra],
                "timeout_seconds": timeout_seconds}

    def invocations(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture
def fake_check(e2e_runtime) -> FakeCheck:
    """A fake verification command with its own plan and record, in this test's runtime folder."""
    folder = e2e_runtime / "check"
    folder.mkdir()
    return FakeCheck(folder)
