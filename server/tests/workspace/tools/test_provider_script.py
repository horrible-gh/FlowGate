"""``seed_ai_provider.py`` on the shared registration: same options, same words."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import tools_install

SERVER = Path(tools_install.__file__).resolve().parent


@pytest.fixture
def run_script(tmp_path):
    """``run_script(*arguments)`` runs the script on a database of its own; returns what it printed."""
    settings = {"ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "script-test-secret-key-of-32-chars",
                "CONTEXT": "/flowgate", "DB_TYPE": "sqlite3", "DB_LOG": "false", "AUTO_MIGRATION": "true", "TESTING": "0",
                "DB_PATH": str(tmp_path / "flowgate.db"), "FLOWGATE_STORAGE_DIR": str(tmp_path),
                "FLOWGATE_STARTUP_ENV_FILE": str(tmp_path / "startup.env"), "DB_BACKEND": "",
                "PYTHONIOENCODING": "utf-8"}

    def run(*arguments: str) -> str:
        done = subprocess.run([sys.executable, str(SERVER / "seed_ai_provider.py"), *arguments], cwd=tmp_path,
                              env={**os.environ, **settings}, stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=50)
        assert done.returncode == 0, done.stderr[-2000:]
        return done.stdout

    return run


def test_script_registers_skips_and_refuses_in_the_same_words(run_script):
    first = run_script("--kind", "claude", "--no-probe")
    second = run_script("--kind", "claude", "--no-probe")
    refused = run_script("--kind", "nonsense", "--command", "nonsense -p", "--no-probe")

    assert "\n✅ Registered: Claude Code (CLI) (cli/claude)\n   command: claude" in first
    assert "   Permission confirmation is ON (the default)." in first
    assert "  [skip] already registered: Claude Code (CLI) (cli/claude)\n" in second
    assert "[!] The provider was rejected by validation:\n    - {" in refused


def test_help_does_not_open_the_database(run_script, tmp_path):
    assert "--skip-permissions" in run_script("--help")
    assert not (tmp_path / "flowgate.db").exists()
