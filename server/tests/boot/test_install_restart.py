"""F143: when the install wizard finishes, ``stg.py`` starts the main app by itself.

Runs the real ``stg.py`` and ``install_app.py`` from a temporary copy of ``server/`` (so no
real ``.env`` is touched) with a stub ``routers.main:app``. No service manager is involved:
this is the ``python stg.py`` / ``run.sh`` / ``run.bat`` case.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

from testkit import wait

SERVER = Path(__file__).resolve().parents[2]

MAIN_APP = '''
import os
from fastapi import FastAPI

app = FastAPI()


@app.get("/flowgate/auth/login-options")
def options():
    return {"os_login": False, "admin_setup_failed": False, "pid": os.getpid()}
'''

# What the install route does at its end (lock written, restart()), then stg.py as __main__.
DRIVER = '''
import runpy, sys, threading
import install_app


def finish():
    while install_app._server is None or not install_app._server.started:
        threading.Event().wait(0.05)
    assert install_app.restart_supported()
    install_app.env_file().write_text("INSTALL_LOCK=true\\n", encoding="utf-8")
    install_app._installed = True
    install_app.restart()


threading.Thread(target=finish, daemon=True).start()
sys.argv = ["stg.py"]
runpy.run_path("stg.py", run_name="__main__")
'''


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _main_app(port: int):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/flowgate/auth/login-options", timeout=2) as res:
            return json.loads(res.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def test_main_app_starts_by_itself_after_install(tmp_path):
    for name in ("stg.py", "install_app.py", "install_admin.py", "db_bootstrap.py", "startup_env.py",
                 "worker_guard.py", "tools_install.py", "tools_extra.py", "tools_catalog.json"):
        shutil.copy(SERVER / name, tmp_path / name)
    shutil.copytree(SERVER / "db_migration", tmp_path / "db_migration", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(SERVER / "templates" / "install", tmp_path / "templates" / "install")
    (tmp_path / "routers").mkdir()
    (tmp_path / "routers" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "routers" / "main.py").write_text(MAIN_APP, encoding="utf-8")
    (tmp_path / "driver.py").write_text(DRIVER, encoding="utf-8")

    port = _free_port()
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "INSTALL_LOCK", "FLOWGATE_INSTALL_ENV_FILE", "INVOCATION_ID",
                        "FLOWGATE_SERVICE_MANAGED", "FLOWGATE_RELOAD", "FLOWGATE_WORKERS")}
    env.update(FLOWGATE_PORT=str(port), FLOWGATE_BIND_HOST="127.0.0.1",
               FLOWGATE_STORAGE_DIR=str(tmp_path / "storage"), PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen([sys.executable, "driver.py"], cwd=str(tmp_path), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    answer = None

    def app_or_exit():
        nonlocal answer
        answer = _main_app(port)
        return answer is not None or proc.poll() is not None

    try:
        try:
            wait.until(app_or_exit, timeout=40, interval=0.3)
        except AssertionError:
            pass  # Keep the child output for the assertion below.
        still_running = proc.poll() is None
    finally:
        if answer and os.name == "nt":
            subprocess.call(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc.kill()
        output = proc.communicate()[0].decode("utf-8", "replace")

    assert answer, f"main app did not come up after the install finished:\n{output}"
    assert still_running, output
    assert "[stg] install finished; starting FlowGate" in output
    if os.name != "nt":
        assert answer["pid"] == proc.pid        # re-executed in place: same PID for systemd / pid files
