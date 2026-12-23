"""How the terminal holder comes up and goes down: who starts it, where it listens, who can read its files."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from multiprocessing.connection import Client
from pathlib import Path

import pytest

from flowgate.workspace.terminal import holder as holder_module
from flowgate.workspace.terminal import pty as terminal_pty
from flowgate.workspace.terminal.holder_client import HolderClient, HolderError
from testkit import wait

SERVER = Path(__file__).resolve().parents[3]
WAIT = 20
QUIET_SHELL = [sys.executable, "-c", "input()"]
posix_only = pytest.mark.skipif(os.name == "nt", reason="Unix sockets and file modes")
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="systemd and the queue of a Linux socket")


@pytest.fixture
def server_side(tmp_path):
    """The server's side of a storage folder without a holder."""
    side = HolderClient(tmp_path / "storage")
    side.service_links = ()
    yield side
    side.start_timeout = WAIT
    side.stop_holder()


def install_unit(folder: Path, storage: Path) -> tuple[str]:
    """The unit file as ``setup.sh`` writes it; returns the value for ``service_links``."""
    text = (SERVER.parent / "deploy" / "flowgate-terminal.service").read_text(encoding="utf-8")
    for name, value in {"ROOT": SERVER.parent, "STORAGE": storage, "USER": "someone", "GROUP": "some"}.items():
        text = text.replace(f"__{name}__", str(value))
    unit = folder / "flowgate-terminal.service"
    unit.write_text(text, encoding="utf-8")
    return (str(unit),)


def start_service(storage: Path, **environment) -> subprocess.Popen:
    """The holder as the unit starts it."""
    return subprocess.Popen([sys.executable, "-m", "flowgate.workspace.terminal.holder"], cwd=SERVER,
                            env={**terminal_pty.shell_env(), "FLOWGATE_STORAGE_DIR": str(storage), **environment})


def run_here(files, **options) -> threading.Thread:
    """A holder in this process, for what a test has to hand to it."""
    files.folder.mkdir(parents=True, mode=0o700)
    thread = threading.Thread(target=holder_module.Holder(files, **options).run, daemon=True)
    thread.start()
    return thread


def connection(files):
    """A connection past the greeting. Unlike the client it never starts a holder."""
    def dial():
        try:
            with files.address() as address:
                return Client(address, family=files.family, authkey=files.key.read_bytes())
        except OSError:
            return None

    conn = wait.until(dial, timeout=WAIT)
    send(conn, {"op": "hello", "protocol": holder_module.PROTOCOL})
    conn.recv_bytes()
    return conn


def send(conn, message: dict) -> None:
    conn.send_bytes(json.dumps(message).encode())


# -- who starts it -----------------------------------------------------------------------------


@posix_only
def test_server_waits_for_the_installed_service_and_starts_no_holder(server_side, tmp_path):
    storage = server_side.files.folder.parent
    server_side.service_links = install_unit(tmp_path, storage)
    server_side.start_timeout = 1.0
    with pytest.raises(HolderError):
        server_side.connect()
    assert not server_side.files.lock.exists()

    service = start_service(storage)
    server_side.start_timeout = WAIT

    assert server_side.connect() == service.pid
    server_side.stop_holder()
    assert service.wait(WAIT) == 0


def test_look_uses_the_holder_that_runs_and_starts_none(server_side):
    look = HolderClient(server_side.files.folder.parent, may_start=False)
    with pytest.raises(HolderError):
        look.shells()
    assert not server_side.files.folder.exists()

    pid = server_side.connect()

    assert look.connect() == pid and look.shells() == []


def test_server_starts_a_holder_when_the_service_is_for_another_storage_folder(server_side, tmp_path):
    server_side.service_links = install_unit(tmp_path, tmp_path / "another")

    assert server_side.connect()


@linux_only
def test_service_reports_that_it_is_ready_when_connections_are_answered(server_side):
    name = f"flowgate-test-{os.getpid()}"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as manager:
        manager.bind("\0" + name)
        manager.settimeout(WAIT)
        service = start_service(server_side.files.folder.parent, NOTIFY_SOCKET="@" + name)

        assert manager.recv(100) == b"READY=1"

    connection(server_side.files).close()
    server_side.stop_holder()
    assert service.wait(WAIT) == 0


@posix_only
def test_service_goes_to_the_new_storage_folder_once_nobody_uses_a_shell(server_side, tmp_path):
    storage, saved = server_side.files.folder.parent, tmp_path / "startup.env"
    server_side.service_links = install_unit(tmp_path, storage)
    service = start_service(storage, FLOWGATE_STARTUP_ENV_FILE=str(saved))
    server_side.open(session_id="one", user_id="u", flow_id="f", project_id="p", cwd=str(tmp_path), argv=QUIET_SHELL,
                     env=terminal_pty.shell_env(), cols=80, rows=24)
    attachment = server_side.attach("one")

    saved.write_text(f"FLOWGATE_STORAGE_DIR={tmp_path / 'another'}\n", encoding="utf-8")

    wait.never(lambda: service.poll() is not None, duration=2.0, interval=0.1)
    attachment.detach()
    assert service.wait(WAIT) == 0


@linux_only
def test_holder_that_takes_no_connection_is_given_up_in_time(server_side):
    files, waiting = server_side.files, []
    files.folder.mkdir(parents=True, mode=0o700)
    files.key.write_bytes(b"k" * 64)
    server_side.start_timeout = 0.5
    with files.address() as address, socket.socket(socket.AF_UNIX) as listener:
        listener.bind(address)
        listener.listen(0)
        while True:                                 # fill the queue: the next connection has to wait
            waiting.append(socket.socket(socket.AF_UNIX))
            waiting[-1].setblocking(False)
            try:
                waiting[-1].connect(address)
            except BlockingIOError:
                break
        started = time.monotonic()

        with pytest.raises(HolderError):
            server_side.connect()

        assert time.monotonic() - started < 5
    for conn in waiting:
        conn.close()


# -- where it listens, who can read its files --------------------------------------------------


@posix_only
def test_long_storage_and_temp_paths_still_give_a_short_socket_path(tmp_path, monkeypatch):
    long_temp = tmp_path / ("t" * 120)
    long_temp.mkdir()
    monkeypatch.setitem(vars(tempfile), "tempdir", str(long_temp))
    files = holder_module.HolderFiles(tmp_path / ("s" * 120))
    files.open_files = None                         # a system without /proc
    running = run_here(files)
    conn = connection(files)
    with files.address() as address:
        assert len(os.fsencode(address)) <= holder_module.MAX_SOCKET_PATH
        folder = Path(address).parent
    assert folder.stat().st_mode & 0o777 == 0o700

    send(conn, {"op": "shutdown"})

    running.join(WAIT)
    conn.close()
    assert not running.is_alive() and not folder.exists()


@posix_only
def test_key_that_others_could_read_is_replaced(server_side):
    files, keys = server_side.files, []
    for open_to_others in (None, None, files.folder, files.key):
        if open_to_others is not None:
            open_to_others.chmod(0o755)
        server_side.connect()
        keys.append(files.key.read_bytes())
        assert (files.folder.stat().st_mode & 0o777, files.key.stat().st_mode & 0o777) == (0o700, 0o600)
        server_side.stop_holder()

    assert keys[0] == keys[1] and len(set(keys)) == 3


# -- going down --------------------------------------------------------------------------------


def test_holder_does_not_end_before_a_shell_that_is_being_started(tmp_path):
    files = holder_module.HolderFiles(tmp_path / "storage")
    asked, go, started = threading.Event(), threading.Event(), []

    def slow_start(*given):
        asked.set()
        go.wait(WAIT)
        started.append(terminal_pty.open_pty(*given))
        return started[0]

    running = run_here(files, pty_factory=slow_start)
    opening, stopping = connection(files), connection(files)
    session = {"session_id": "one", "user_id": "u", "flow_id": "f", "project_id": "p", "cwd": str(tmp_path)}
    send(opening, {"op": "open", "session": session, "argv": QUIET_SHELL, "env": terminal_pty.shell_env(),
                   "cols": 80, "rows": 24})
    assert asked.wait(WAIT)

    send(stopping, {"op": "shutdown"})

    wait.never(lambda: not running.is_alive(), duration=0.5)
    go.set()
    running.join(WAIT)
    assert not running.is_alive() and started[0].exit_code() is not None
    assert json.loads(opening.recv_bytes())["error"] == "stopping"
    assert json.loads(files.state.read_bytes())["live"] == []
    for conn in (opening, stopping):
        conn.close()
