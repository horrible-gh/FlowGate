"""The ways the server is started and installed.

* Every uvicorn start (``dev.py``, ``stg.py``, the launchers ``setup.ps1`` writes and runs, the Docker command) gives
  a finite graceful-shutdown timeout, so a request that never ends cannot hold the shutdown forever; the lifespan
  handler creates the cooperative ``shutdown_event`` and sets it on shutdown.
* The install-time scripts that open the database (``check_db_ready.py``, ``create_dev_user.py``) do it through
  ``db_bootstrap``, never with a driver of one engine, so every engine gets the readiness gate and the first admin.
* ``routers/main.py`` checks the worker count before its other imports, and the service file does not restart a
  refused start.
* The terminal holder has a unit of its own, and nothing ties it to the server's unit: a restart of the server
  leaves the shells alone.
"""
import ast
from pathlib import Path

import pytest

import worker_guard

ROOT = Path(__file__).resolve().parents[3]
DRIVERS = {"sqlite3", "psycopg2", "pymysql", "MySQLdb"}
INSTALL_SCRIPTS = ("check_db_ready.py", "create_dev_user.py")


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


@pytest.mark.parametrize("launcher", ["server/dev.py", "server/stg.py"])
def test_python_launcher_gives_uvicorn_a_graceful_shutdown_timeout(launcher):
    calls = [node for node in ast.walk(ast.parse(read(launcher))) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == "run"
             and isinstance(node.func.value, ast.Name) and node.func.value.id == "uvicorn"]

    assert calls, f"{launcher} no longer starts uvicorn.run"
    for call in calls:
        timeout = {keyword.arg: keyword.value for keyword in call.keywords}.get("timeout_graceful_shutdown")
        assert isinstance(timeout, ast.Constant) and timeout.value == 3, launcher


def test_every_uvicorn_line_setup_ps1_writes_or_runs_carries_the_timeout():
    text = read("setup.ps1")
    launches = [line.strip() for line in text.splitlines() if "-m uvicorn routers.main:app" in line]

    assert len(launches) >= 2
    assert [line for line in launches if "--timeout-graceful-shutdown 3" not in line] == []
    assert "'--timeout-graceful-shutdown', '3'" in text   # the hidden migration boot passes an argument array


def test_docker_command_carries_the_timeout():
    command = [line for line in read("Dockerfile").splitlines() if line.startswith("CMD ")]

    assert len(command) == 1
    assert '"uvicorn"' in command[0] and '"--timeout-graceful-shutdown", "3"' in command[0]


def test_lifespan_creates_the_shutdown_event_and_sets_it():
    text = read("server/routers/main.py")

    assert "app.state.shutdown_event = asyncio.Event()" in text
    assert "app.state.shutdown_event.set()" in text


def test_server_module_checks_the_worker_count_before_anything_else():
    first, second = ast.parse(read("server/routers/main.py")).body[:2]

    assert ast.unparse(first) == "from worker_guard import stop_if_worker"
    assert ast.unparse(second) == "stop_if_worker()"


def test_service_file_does_not_restart_a_refused_start():
    lines = read("deploy/flowgate.service").splitlines()

    assert f"RestartPreventExitStatus={worker_guard.EXIT_CODE}" in lines


def unit_directives(relative: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in read(relative).splitlines():
        name, equals, value = line.partition("=")
        if equals and not line.startswith("#"):
            found.setdefault(name.strip(), []).extend(value.split())
    return found


def test_terminal_unit_is_started_with_the_server_but_not_tied_to_it():
    server, terminal = unit_directives("deploy/flowgate.service"), unit_directives("deploy/flowgate-terminal.service")

    assert "flowgate.workspace.terminal.holder'" in terminal["ExecStart"]
    assert terminal["Restart"] == ["always"] and terminal["Type"] == ["notify"]
    assert "flowgate-terminal.service" in server["Wants"] and "flowgate-terminal.service" in server["After"]
    for directives in (server, terminal):
        assert {"Requires", "PartOf", "BindsTo"} & set(directives) == set()


def imported_modules(source: str) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module.split(".")[0])
    return found


@pytest.mark.parametrize("script", INSTALL_SCRIPTS)
def test_install_script_opens_the_database_through_db_bootstrap(script):
    modules = imported_modules(read(f"server/{script}"))

    assert "db_bootstrap" in modules
    assert modules & DRIVERS == set()


def test_driver_import_is_seen_in_every_form():
    source = "import sqlite3 as s\nfrom psycopg2 import connect\nimport db_bootstrap\n"

    assert imported_modules(source) & DRIVERS == {"sqlite3", "psycopg2"}
