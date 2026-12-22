"""Real server starts around ``worker_guard``: ``stg.py`` or uvicorn with a small ``routers.main:app``.

``GuardedServer(folder)`` copies the launch files into ``folder``, so no real ``.env`` or database is touched.
The stand-in app records its process, can be held in front of the check, and marks that it got past it.
"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import worker_guard
from testkit import wait

SERVER = Path(__file__).resolve().parents[2]
WINDOWS = os.name == "nt"
UVICORN_REFUSED_EXIT = worker_guard.EXIT_CODE if WINDOWS else 0
SETTINGS = ("FLOWGATE_WORKERS", "--workers", "WEB_CONCURRENCY", "UVICORN_WORKERS")

MAIN_APP = '''
import multiprocessing
import os
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
NAME = multiprocessing.current_process().name
(HERE / "started" / f"{NAME}.{os.getpid()}").touch()
while (HERE / "hold").exists() and not (HERE / "released" / NAME).exists():
    threading.Event().wait(0.02)

from worker_guard import stop_if_worker

stop_if_worker()
(HERE / "app_loaded").touch()


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        await receive()
        if os.environ.get("STUB_STARTUP_FAILS"):
            await send({"type": "lifespan.startup.failed", "message": "stub"})
            return
        await send({"type": "lifespan.startup.complete"})
        await receive()
        await send({"type": "lifespan.shutdown.complete"})
        return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"up"})
'''

INSTALL_APP = '''
from pathlib import Path


def install_locked():
    (Path(__file__).resolve().parent / "install_checked").touch()
    return True
'''


def _alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()[0]
    except (OSError, IndexError):
        return False
    return state not in ("Z", "X")


class GuardedServer:
    def __init__(self, root: Path):
        self.root = root
        for name in ("stg.py", "startup_env.py", "worker_guard.py"):
            shutil.copy(SERVER / name, root / name)
        for name in ("routers", "started", "released"):
            (root / name).mkdir()
        (root / "routers" / "__init__.py").write_text("", encoding="utf-8")
        (root / "routers" / "main.py").write_text(MAIN_APP, encoding="utf-8")
        (root / "install_app.py").write_text(INSTALL_APP, encoding="utf-8")
        self.log = root / "output.log"
        self.process: subprocess.Popen | None = None
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]

    # ── starting ──

    def stg(self, **env) -> None:
        self._start(["stg.py"], env)

    def uvicorn(self, *args, **env) -> None:
        self._start(["-m", "uvicorn", "routers.main:app", "--host", "127.0.0.1", "--port", str(self.port), *args], env)

    def _start(self, command, extra) -> None:
        dropped = ("PYTHONPATH", "FLOWGATE_WORKERS", "FLOWGATE_RELOAD", "WEB_CONCURRENCY")
        env = {key: value for key, value in os.environ.items()
               if key not in dropped and not key.startswith("UVICORN_")}
        env.update(FLOWGATE_PORT=str(self.port), FLOWGATE_BIND_HOST="127.0.0.1", PYTHONIOENCODING="utf-8",
                   FLOWGATE_STARTUP_ENV_FILE=str(self.root / "startup.env"))
        env.update(extra)
        with self.log.open("wb") as output:
            self.process = subprocess.Popen([sys.executable, *command], cwd=str(self.root), env=env,
                                            stdout=output, stderr=subprocess.STDOUT)

    # ── holding workers in front of the check ──

    def hold(self) -> None:
        (self.root / "hold").touch()

    def release(self, *names) -> None:
        """Let the named workers go on; without names, every worker."""
        for name in names:
            (self.root / "released" / name).touch()
        if not names:
            (self.root / "hold").unlink()

    # ── reading ──

    def output(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    def reports(self) -> int:
        return self.output().count(worker_guard.REFUSED)

    def started(self) -> dict[int, str]:
        """``{process id: process name}`` of every process that began to import the app."""
        names = (path.name.rpartition(".") for path in (self.root / "started").iterdir())
        return {int(pid): name for name, _dot, pid in names}

    def answers(self) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                return True
        except OSError:
            return False

    # ── outcomes ──

    def wait_exit(self, timeout: float = 30) -> int:
        """The exit code; the port must not answer on the way."""
        answered = []

        def ended():
            answered.append(self.answers())
            return self.process.poll() is not None

        try:
            wait.until(ended, timeout=timeout, interval=0.05)
        except AssertionError:
            raise AssertionError(f"still running after {timeout:g}s:\n{self.output()}") from None
        assert not any(answered), self.output()
        return self.process.returncode

    def assert_refused(self, exit_code: int, reports=(1,)) -> None:
        """Refused, reported, and nothing left: no process, no bound port, no app code run."""
        assert self.wait_exit() == exit_code, self.output()
        if not WINDOWS:
            wait.until(lambda: not any(map(_alive, self.started())), timeout=15, message="a worker is still running")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", self.port))
        output = self.output()
        assert self.reports() in reports, output
        if self.reports():
            assert [name for name in SETTINGS if name not in output] == []
        assert not (self.root / "app_loaded").exists(), output

    def assert_serves(self) -> None:
        """Up with one process that imported the app, and nothing reported."""
        wait.until(lambda: self.answers() or self.process.poll() is not None, timeout=30, interval=0.05)
        assert self.process.poll() is None, self.output()
        assert len(self.started()) == 1, self.output()
        assert self.reports() == 0, self.output()

    def stop(self) -> None:
        if self.process is None:
            return
        if self.process.poll() is None:
            if WINDOWS:
                subprocess.call(["taskkill", "/F", "/T", "/PID", str(self.process.pid)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                self.process.send_signal(signal.SIGCONT)
                self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if not WINDOWS:
            for pid in filter(_alive, self.started()):
                os.kill(pid, signal.SIGKILL)
