"""A server start and a restart make none of the old storage folders.

The real ``stg.py`` runs from a temporary copy of ``server/`` with an empty database and storage folder of its
own. Between the two starts a requirement and a bug are created, so the restart meets stored documents.
"""
import os
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

from testkit import wait

SERVER = Path(__file__).resolve().parents[2]
OLD_FOLDERS = ("inbox", "outbox", "processed", "error", "conflict", "accept", "reject", "cancelled")
NOT_COPIED = {"tests", "logs", "data", "venv", ".venv"}

# Inside the start sequence, so the ports that document creation needs are connected.
CREATE_ROOTS = """
from fastapi.testclient import TestClient
from routers import main
from flowgate.workspace.document.workflow import process
from testkit import seed

with TestClient(main.app):
    project = seed.projects.create_project(seed.users.create_admin())
    for doc_type in ("R", "B"):
        created = process.create_workflow_root(
            project=project["project_id"], module="none", title="Root " + doc_type, slug="",
            priority="medium", body="Body", doc_type=doc_type,
        )
        assert created["status"] == "success", created
"""


def copy_server(folder):
    def left_out(directory, names):
        top = Path(directory) == SERVER
        return [name for name in names
                if name == "__pycache__" or (top and (name in NOT_COPIED or name.startswith(".env") or ".db" in name))]

    shutil.copytree(SERVER, folder, ignore=left_out)
    (folder / "data").mkdir()
    (folder / ".env").write_text("INSTALL_LOCK=true\n", encoding="utf-8")


def old_folders_in(root):
    return {path.relative_to(root).as_posix() for path in root.rglob("*") if path.name in OLD_FOLDERS and path.is_dir()}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def start_and_stop(folder, env):
    """One server run: ``stg.py`` until it answers a request, then stopped. Returns what it printed."""
    port = free_port()
    output = folder.parent / f"server-{port}.log"
    answer = None

    def answered_or_exited():
        nonlocal answer
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/flowgate/auth/login-options", timeout=2) as response:
                answer = response.status
        except OSError:
            pass
        return answer is not None or server.poll() is not None

    with output.open("wb") as printed:
        server = subprocess.Popen([sys.executable, "stg.py"], cwd=folder, env={**env, "FLOWGATE_PORT": str(port)},
                                  stdout=printed, stderr=subprocess.STDOUT)
        try:
            wait.until(answered_or_exited, timeout=25, interval=0.2)
        except AssertionError:
            pass  # the output is in the message below
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    text = output.read_text(encoding="utf-8", errors="replace")
    assert answer == 200, text[-3000:]
    return text


def test_a_start_and_a_restart_make_no_old_folder(tmp_path):
    folder, storage = tmp_path / "server", tmp_path / "storage"
    copy_server(folder)
    shipped = old_folders_in(folder)
    env = {name: value for name, value in os.environ.items() if not name.startswith(("DB_", "FLOWGATE_"))}
    env.update(ALLOWED_ORIGIN="http://localhost", SECRET_KEY="start-test-secret-key-of-32-chars", CONTEXT="/flowgate",
               AUTO_MIGRATION="true", TESTING="0", DB_TYPE="sqlite3", PYTHONIOENCODING="utf-8", PYTHONPATH=str(folder),
               FLOWGATE_STORAGE_DIR=str(storage), FLOWGATE_STARTUP_ENV_FILE=str(tmp_path / "startup.env"),
               FLOWGATE_BIND_HOST="127.0.0.1")

    def assert_no_old_folder():
        assert old_folders_in(storage) == set()
        assert old_folders_in(folder) == shipped

    start_and_stop(folder, env)
    assert_no_old_folder()

    created = subprocess.run(
        [sys.executable, "-c", CREATE_ROOTS], cwd=folder, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=30, env={**env, "PYTHONPATH": os.pathsep.join([str(folder), str(SERVER / "tests")])})
    assert created.returncode == 0, created.stdout[-2000:] + created.stderr[-2000:]
    documents = sorted(storage.rglob("*.md"))
    assert len(documents) == 2
    assert_no_old_folder()

    start_and_stop(folder, env)
    assert_no_old_folder()
    assert sorted(storage.rglob("*.md")) == documents
