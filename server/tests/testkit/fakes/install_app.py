"""The install app in the test process: an own token, own result files, and an end that stops nothing.

``wizard`` gives an ``InstallWizard``. Its files (the ``.env`` result, the start settings, the default data folder)
lie in the folder of the test. Replaced attributes of ``install_app``: the token, the "installed" mark, the generated
keys, ``in_container`` (off unless ``enter_container`` is called) and ``restart``, which only counts.
"""
from __future__ import annotations

from pathlib import Path

import pytest

TOKEN = "wizard-token-of-this-test"
PORT = 8089


class InstallWizard:
    def __init__(self, module, folder: Path, monkeypatch):
        from starlette.testclient import TestClient

        self.module, self._monkeypatch = module, monkeypatch
        self.http = TestClient(module.app, raise_server_exceptions=False)
        self.result_file = folder / "result" / "server.env"
        self.default_storage = folder / "default-storage"
        self.restarts = 0
        self.result_file.parent.mkdir(parents=True)

    def count_restart(self) -> None:
        self.restarts += 1

    def enter_container(self) -> None:
        self._monkeypatch.setattr(self.module, "in_container", lambda: True)

    def call(self, method: str, path: str, token: "str | None" = TOKEN, **options):
        """``path`` is written without ``/flowgate/install/api``."""
        headers = {"X-Install-Token": token} if token else {}
        return self.http.request(method, self.module.PREFIX + "/api" + path, headers=headers, **options)

    def tools(self, storage_dir):
        return self.call("GET", "/tools", params={"storage_dir": str(storage_dir)})

    def start_tools(self, storage_dir, tools: list, skipped: list = ()):
        return self.call("POST", "/tools/installs", json={
            "storage_dir": str(storage_dir), "tools": list(tools), "skipped": list(skipped), "reinstall": False})

    def finish(self, storage_dir):
        """The last button of the wizard, with valid values in every other step."""
        db = {"db_type": "sqlite3", "path": str(Path(storage_dir) / "flowgate.db")}
        keys = self.call("POST", "/keys", json={"db": db}).json()
        return self.call("POST", "/install", json={
            "db": db, "keys_backed_up": True, "keys_fingerprint": keys["fingerprint"],
            "server": {"allowed_origin": "http://localhost", "port": str(PORT), "bind_host": "127.0.0.1",
                       "storage_dir": str(storage_dir)},
            "admin": {"username": "installer", "email": "installer@example.test", "password": "Wizard-pass-word-1"}})


@pytest.fixture
def wizard(tmp_path, monkeypatch, startup_env_file):
    import install_app

    made = InstallWizard(install_app, tmp_path / "wizard", monkeypatch)
    monkeypatch.setenv(install_app.ENV_FILE_ENV, str(made.result_file))
    monkeypatch.setenv("FLOWGATE_STORAGE_DIR", str(made.default_storage))
    monkeypatch.setenv("FLOWGATE_PORT", str(PORT))
    monkeypatch.setattr(install_app, "_token", TOKEN)
    monkeypatch.setattr(install_app, "_installed", False)
    monkeypatch.setattr(install_app, "_keys", None)
    monkeypatch.setattr(install_app, "in_container", lambda: False)
    monkeypatch.setattr(install_app, "restart", made.count_restart)
    return made
