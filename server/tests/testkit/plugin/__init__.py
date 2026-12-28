"""Run rules applied to every test.

Registered once: by ``tests/conftest.py`` (``pytest_plugins``) and, so that files outside the tree get
it too, by ``tools/test_run.py``. Fixtures that apply to every test automatically live only in this
package.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

pytest_plugins = [
    "testkit.plugin.selection",
    "testkit.plugin.limits",
    "testkit.plugin.guard",
    "testkit.plugin.slots",
    "testkit.plugin.expected",
    "testkit.db",
    "testkit.app",
    "testkit.git",
    "testkit.fakes.ai",
    "testkit.fakes.clock",
    "testkit.fakes.events",
    "testkit.fakes.git_remote",
    "testkit.fakes.storage",
]

SERVER_DIR = Path(__file__).resolve().parents[3]


def _symlinks_available() -> bool:
    """Windows needs Developer Mode or admin rights, so this is a real host difference."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target"
            target.mkdir()
            (Path(tmp) / "link").symlink_to(target, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        return False


# Host capabilities reported in the header and in the Self-check result block.
CAPABILITIES = {
    "git": lambda: shutil.which("git") is not None,
    "symlinks": _symlinks_available,
    "api_source_tree": lambda: (SERVER_DIR / "flowgate").is_dir(),
}
_capability_state: dict[str, bool] = {}


def _safe_probe(probe) -> bool:
    try:
        return bool(probe())
    except Exception:
        return False


def pytest_configure(config):
    for name, probe in CAPABILITIES.items():
        _capability_state[name] = _safe_probe(probe)
    # The Self-check result block is printed as the very last output of the run.
    from testkit.plugin import evidence, slots

    evidence.register(config, capabilities=lambda: dict(_capability_state), parallel=slots.state)


def pytest_report_header(config):
    return "host capabilities: " + ", ".join(
        f"{name}={'yes' if ok else 'NO'}" for name, ok in _capability_state.items()
    )
