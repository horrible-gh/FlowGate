"""Repository pollution guard and FLOWGATE_* environment leak guard."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_SERVER_DIR = Path(__file__).resolve().parents[3]
_REPO_ROOT = _SERVER_DIR.parent

# Scratch directory names are matched too: .gitignore can hide them from git, but writing inside
# the repository is itself what this guard must detect.
_SCRATCH_GLOB = ".test-tmp*"
# A full rglob takes seconds per session because of node_modules; scan the known locations.
_SCRATCH_SCAN_DIRS = (_REPO_ROOT, _SERVER_DIR, _SERVER_DIR / "tests", _REPO_ROOT / "client_gui")
_POLLUTION_LIST_MAX = 20


def repo_pollution_snapshot():
    """Untracked repository artifacts; None (no monitoring) when git is unavailable."""
    if shutil.which("git") is None:
        return None
    proc = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
        cwd=str(_REPO_ROOT), capture_output=True, text=True,
    )
    if proc.returncode != 0:
        return None
    found = {path for path in (proc.stdout or "").split("\0") if path}
    for base in _SCRATCH_SCAN_DIRS:
        if not base.is_dir():
            continue
        for path in base.glob(_SCRATCH_GLOB):
            found.add(str(path.relative_to(_REPO_ROOT)).replace("\\", "/"))
    return found


@pytest.fixture(scope="session", autouse=True)
def repo_pollution_guard():
    """Fail the session if tests leave new artifacts inside the repository."""
    before = repo_pollution_snapshot()
    yield
    after = repo_pollution_snapshot()
    if before is None or after is None:
        return
    leaked = sorted(after - before)
    if not leaked:
        return
    shown = "\n".join(f"  - {path}" for path in leaked[:_POLLUTION_LIST_MAX])
    more = "" if len(leaked) <= _POLLUTION_LIST_MAX else f"\n  ... and {len(leaked) - _POLLUTION_LIST_MAX} more"
    pytest.fail(
        "Tests left files inside the repository.\n"
        f"{len(leaked)} new entries:\n{shown}{more}\n"
        "Create scratch files outside the repository (tmp_path / tmp_path_factory).",
        pytrace=False,
    )


# FLOWGATE_* variables are borrowed: a test module returns the environment as it found it.
# The guard restores and reports instead of failing, so one leaking module cannot break the
# modules that run after it; the end-of-run report names the module and the variable.

_env_leaks: list[str] = []


def _flowgate_env() -> dict:
    return {k: v for k, v in os.environ.items() if k.startswith("FLOWGATE_")}


@pytest.fixture(scope="module", autouse=True)
def flowgate_env_returned_as_found(request):
    """Restore FLOWGATE_* variables changed by a module when the module finishes."""
    before = _flowgate_env()
    yield
    after = _flowgate_env()
    if after == before:
        return
    module = getattr(request.node, "name", "?")
    for key in sorted(set(before) | set(after)):
        old_value, new_value = before.get(key), after.get(key)
        if old_value == new_value:
            continue
        if old_value is None:
            what = f"left {key} behind"
            os.environ.pop(key, None)
        elif new_value is None:
            what = f"removed {key}"
            os.environ[key] = old_value
        else:
            what = f"changed {key}"
            os.environ[key] = old_value
        _env_leaks.append(f"{module}: {what}")


def pytest_sessionfinish(session, exitstatus):
    """Send environment leaks collected by this worker to the controller."""
    workeroutput = getattr(session.config, "workeroutput", None)
    if workeroutput is not None:
        workeroutput["flowgate_env_leaks"] = list(_env_leaks)


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    """Merge a finished worker's leak report into the controller list."""
    for line in (getattr(node, "workeroutput", None) or {}).get("flowgate_env_leaks", []):
        if line not in _env_leaks:
            _env_leaks.append(line)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not _env_leaks:
        return
    terminalreporter.write_sep("=", "environment variable leaks")
    for line in _env_leaks:
        terminalreporter.write_line(f"  - {line}")
    terminalreporter.write_line(
        "  Restored for this run. Fix the module: restore the original value instead of deleting it."
    )
