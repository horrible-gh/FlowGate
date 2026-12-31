"""Shared setup of the boot tests: a project with members of each kind, the boot stand-ins, and a copy of the server.

Only ``installation`` starts processes; requests go through the assembled app (``client`` / ``api_client``).
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from testkit import seed
from testkit.fakes.boot import (  # noqa: F401  (fixtures)
    client_dist, empty_client_dist, held_attempt_cleanup, held_run_folder_cleanup, held_scratch_sweep,
    missing_client_dist, report_queue, startup_env_file)

SERVER = Path(__file__).resolve().parents[2]
LEFT_OUT = shutil.ignore_patterns("tests", "tools", "_tools", "docs", "logs", "__pycache__", ".env*", "*.db*", ".venv",
                                  "venv")


class Installation:
    """A copy of the server and the three places its settings come from."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.startup_file = folder.parent / "startup.env"

    def settings(self, startup: str = "", env_file: str = "") -> None:
        self.startup_file.write_text(startup, encoding="utf-8")
        (self.folder / ".env").write_text(env_file, encoding="utf-8")

    def environment(self, **settings) -> dict:
        """What a process of this installation gets; ``None`` leaves a value out."""
        inherited = {name: value for name, value in os.environ.items() if not name.startswith("DB_")}
        required = {"ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "start-test-secret-key-of-32-chars",
                    "CONTEXT": "/flowgate", "AUTO_MIGRATION": "true", "TESTING": "0", "PYTHONIOENCODING": "utf-8",
                    "FLOWGATE_STORAGE_DIR": str(self.folder.parent), "FLOWGATE_STARTUP_ENV_FILE": str(self.startup_file),
                    "PYTHONPATH": str(self.folder), "DB_TYPE": "sqlite3"}
        given = {name: value for name, value in {**required, **settings}.items() if value is not None}
        return {**inherited, **given}

    def run(self, code: str, *, folder: "Path | None" = None, **settings):
        return subprocess.run([sys.executable, "-c", code], cwd=folder or self.folder, env=self.environment(**settings),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=50)


@pytest.fixture(scope="module")
def copied(tmp_path_factory):
    folder = tmp_path_factory.mktemp("installed") / "server"
    shutil.copytree(SERVER, folder, ignore=LEFT_OUT)
    (folder / "data").mkdir()
    return folder


@pytest.fixture
def installation(copied):
    made = Installation(copied)
    made.settings()
    return made


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def developer(project):
    """A project member who may change documents and sources."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def viewer(project):
    """A project viewer: reads, may not change anything."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def outsider(store):
    """A signed-up user with no role in the project."""
    return seed.users.create_user()


@pytest.fixture
def report_body(project):
    """``report_body(**fields)``: a valid tree read failure report about ``project``; ``fields`` replace the defaults."""
    from testkit.seed import boot as boot_seed

    def make(**fields):
        return boot_seed.tree_read_failure(**{"project_id": project["project_id"], **fields})
    return make
