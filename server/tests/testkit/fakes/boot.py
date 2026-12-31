"""Stand-ins for the boot tests: the built client, the report queue, the start-up values file and the scratch sweep.

Only this module swaps server attributes for these tests. The fixtures are imported by the
``conftest.py`` of ``tests/boot`` (they are not registered globally).

- ``client_dist`` / ``missing_client_dist`` / ``empty_client_dist``: where ``routers.main`` finds the
  built client (``client_gui/dist``) when it serves the sign-in page, the SPA shell and the old addresses.
- ``report_queue``: the server log queue behind ``POST /client-reports/tree-read-failed``; it can refuse
  an entry, lose it, or never finish writing it. It always leaves the queue empty at the end.
- ``startup_env_file``: points ``startup_env`` at a file of this test (the module decides its path once per process).
- ``held_scratch_sweep``: the start-up scratch sweep reports when it starts and then waits until the test releases it.
- ``held_run_folder_cleanup``: the same for the start-up cleanup of left run folders, which then really deletes.
- ``held_attempt_cleanup``: the same for the cleanup of card attempt worktrees.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

INDEX_HTML = "<html><body>app-spa-shell-sentinel</body></html>"
LOGIN_HTML = "<html><body>login-page-sentinel</body></html>"
SECRET_TEXT = "SECRET_KEY=leaked-if-this-is-returned"


class ClientDist:
    """A built client in a folder of this test, with a secret file next to the folder."""

    def __init__(self, root: Path):
        self.root = root
        self.outside_secret = root.parent / "server.env"

    @property
    def index(self) -> Path:
        return self.root / "index.html"

    @property
    def login(self) -> Path:
        return self.root / "login.html"


def _point_at(patch, directory: Path, exists: bool) -> None:
    from routers import main

    patch.setattr(main, "_CLIENT_GUI_DIST", str(directory))
    patch.setattr(main, "_CLIENT_GUI_DIST_REAL", os.path.realpath(str(directory)))
    patch.setattr(main, "_client_gui_dist_exists", exists)


@pytest.fixture
def client_dist(app, tmp_path, monkeypatch) -> ClientDist:
    """A complete build: ``index.html``, ``login.html``, ``assets/`` and ``favicon.ico``."""
    root = tmp_path / "client_gui_dist"
    (root / "assets").mkdir(parents=True)
    dist = ClientDist(root)
    dist.index.write_text(INDEX_HTML, encoding="utf-8")
    dist.login.write_text(LOGIN_HTML, encoding="utf-8")
    (root / "favicon.ico").write_bytes(b"ICO-BYTES")
    dist.outside_secret.write_text(SECRET_TEXT, encoding="utf-8")
    _point_at(monkeypatch, root, True)
    return dist


@pytest.fixture
def missing_client_dist(app, tmp_path, monkeypatch) -> Path:
    """No build at all (a server started before the client was built)."""
    missing = tmp_path / "never-built"
    _point_at(monkeypatch, missing, False)
    return missing


@pytest.fixture
def empty_client_dist(app, tmp_path, monkeypatch) -> Path:
    """A build folder without ``index.html`` (half written or emptied), judged as the server judges it."""
    from routers import main

    root = tmp_path / "client_gui_dist_empty"
    root.mkdir()
    _point_at(monkeypatch, root, main._dist_ready(str(root)))
    return root


class ReportQueue:
    """Controls what the server log queue does with the next browser report."""

    def __init__(self, patch):
        self._patch = patch

    def refuse(self) -> None:
        """The queue does not take the entry."""
        from flowgate.infra.process import server_logs

        self._patch.setattr(server_logs, "record", lambda *args, **kwargs: False)

    def lose(self) -> None:
        """The queue says it took the entry and drained, but nothing was written."""
        from flowgate.infra.process import server_logs

        self._patch.setattr(server_logs, "record", lambda *args, **kwargs: True)
        self._patch.setattr(server_logs, "flush", lambda *args, **kwargs: True)

    def stall(self) -> None:
        """The entry is queued, but the writer does not finish within the wait."""
        from flowgate.infra.process import server_logs

        self._patch.setattr(server_logs, "flush", lambda *args, **kwargs: False)


@pytest.fixture
def report_queue(store):
    from flowgate.infra.process import server_logs

    with pytest.MonkeyPatch.context() as patch:
        yield ReportQueue(patch)
    server_logs.reset_for_tests()


@pytest.fixture
def startup_env_file(tmp_path, monkeypatch) -> Path:
    """The file ``startup_env`` reads and writes in this test (its folder does not exist yet); nothing is written next to ``.env``."""
    import startup_env

    target = tmp_path / "not-yet" / "saved.env"
    monkeypatch.setenv(startup_env.PATH_ENV, str(target))
    monkeypatch.setattr(startup_env, "_path", None)
    monkeypatch.setattr(startup_env, "_applied", False)
    return target


class HeldSweep:
    """The scratch sweep reports ``entered`` when it starts and then waits for ``release``."""

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()


@pytest.fixture
def held_scratch_sweep(monkeypatch) -> HeldSweep:
    from flowgate.ai.invoke import service as ai_invoke_service

    held = HeldSweep()

    def blocked(*args, **kwargs):
        held.entered.set()
        held.release.wait(60)
        return 0

    monkeypatch.setattr(ai_invoke_service, "startup_sweep_run_scratches", blocked)
    yield held
    held.release.set()


@pytest.fixture
def held_attempt_cleanup(monkeypatch) -> HeldSweep:
    """The attempt worktree cleanup reports and waits like the scratch sweep."""
    from flowgate.flow.graph.run.execution import workspace

    held = HeldSweep()

    def blocked(*args, **kwargs):
        held.entered.set()
        held.release.wait(60)

    monkeypatch.setattr(workspace, "cleanup_finished", blocked)
    yield held
    held.release.set()


@pytest.fixture
def held_run_folder_cleanup(monkeypatch) -> HeldSweep:
    from flowgate.delivery.gate import run_folders

    held, remove_left = HeldSweep(), run_folders.remove_left

    def blocked(folders):
        held.entered.set()
        held.release.wait(60)
        return remove_left(folders)

    monkeypatch.setattr(run_folders, "remove_left", blocked)
    yield held
    held.release.set()
