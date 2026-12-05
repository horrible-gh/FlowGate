"""The per-file time limit and the per-test hang watch, shown with the limits lowered to one second."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TEST_RUN = Path(__file__).resolve().parents[3] / "tools" / "test_run.py"
# The result block and the cache are not part of what is shown here.
QUIET = ["--", "-p", "no:flowgate-selfcheck-evidence", "-p", "no:cacheprovider"]

SLOW = """\
import threading


def test_waits_longer_than_the_file_limit():
    threading.Event().wait(60)


def test_after_the_limit_never_runs():
    pass
"""

QUICK = """\
def test_quick():
    assert True
"""

SESSION_PREPARATION = """\
import threading

import pytest

from testkit.plugin import limits


@pytest.fixture(scope="session")
def original():
    with limits.session_prep():
        threading.Event().wait(1.5)
    return "ready"


def test_uses_the_original(original):
    assert original == "ready"
"""


HANGING_PREPARATION = SESSION_PREPARATION.replace("wait(1.5)", "wait(60)")


def run_tool(*args, file_limit="1", test_limit=None):
    env = dict(os.environ)
    env.pop("FLOWGATE_TEST_TIMEOUT", None)
    if test_limit is not None:
        env["FLOWGATE_TEST_TIMEOUT"] = test_limit
    done = subprocess.run([sys.executable, str(TEST_RUN), *args, f"--file-limit={file_limit}", *QUIET],
                          capture_output=True, text=True, timeout=90, env=env)
    summaries = [line for line in done.stdout.splitlines() if line.startswith("SUMMARY ")]
    assert summaries, done.stdout + done.stderr
    return done, json.loads(summaries[-1][len("SUMMARY "):])


@pytest.fixture(scope="module")
def stopped_run(tmp_path_factory):
    """One run of a file that waits past the limit, followed by a quick file."""
    folder = tmp_path_factory.mktemp("limit")
    slow, quick = folder / "test_a_slow.py", folder / "test_b_quick.py"
    slow.write_text(SLOW, encoding="utf-8")
    quick.write_text(QUICK, encoding="utf-8")
    done, summary = run_tool(str(slow), str(quick))
    return slow, quick, done, summary


def test_file_over_the_limit_is_stopped_and_the_run_fails(stopped_run):
    slow, _quick, done, summary = stopped_run

    assert done.returncode != 0
    assert summary["over_limit"] == [slow.resolve().as_posix()]
    stopped = summary["files"][slow.resolve().as_posix()]
    assert stopped["stopped"] is True
    # The time used up to the stop is part of the per-file result, not a blank.
    assert 1 <= stopped["seconds"] < 30
    assert f"FILE-TIME {stopped['seconds']:>8.2f}s {slow.resolve().as_posix()}  STOPPED" in done.stdout
    assert f"OVER-LIMIT {slow.resolve().as_posix()}" in done.stdout
    assert "FLOWGATE TIME LIMIT" in done.stderr


def test_files_after_a_stopped_file_still_run(stopped_run):
    _slow, quick, _done, summary = stopped_run

    after = summary["files"][quick.resolve().as_posix()]
    assert after["stopped"] is False and after["over_limit"] is False
    assert after["seconds"] < 1


def test_files_within_the_limit_pass_and_session_preparation_is_not_counted(tmp_path):
    quick, prepared = tmp_path / "test_quick.py", tmp_path / "test_prepared.py"
    quick.write_text(QUICK, encoding="utf-8")
    prepared.write_text(SESSION_PREPARATION, encoding="utf-8")

    done, summary = run_tool(str(quick), str(prepared))

    assert done.returncode == 0, done.stdout + done.stderr
    assert summary["over_limit"] == [] and summary["stopped"] == []
    assert summary["files"][prepared.resolve().as_posix()]["seconds"] < 1


def test_hang_during_session_preparation_is_stopped_by_the_test_limit(tmp_path):
    prepared = tmp_path / "test_prepared.py"
    prepared.write_text(HANGING_PREPARATION, encoding="utf-8")

    done, summary = run_tool(str(prepared), file_limit="30", test_limit="1")

    result = summary["files"][prepared.resolve().as_posix()]
    assert done.returncode != 0
    assert summary["stopped"] == [prepared.resolve().as_posix()] and summary["over_limit"] == []
    assert "1s test limit" in result["reason"]
    # The preparation itself is still not file time.
    assert result["seconds"] < 1
    assert "FLOWGATE TIME LIMIT" in done.stderr
