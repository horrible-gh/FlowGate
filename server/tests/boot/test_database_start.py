"""A server start brings its database to the version of the code, or stops and says what to do.

Every start is a process of its own in ``installation``.
"""
import os
import socket
import subprocess
import sys

import pytest

from db_migration.lock import migration_lock
from db_migration.revisions import read_revisions
from db_migration.target import Target
from flowgate.infra.db import sqlalchemy_db
from testkit import db
from testkit.seed import migrations as migration_seed

NEWEST = read_revisions().heads[0]
START = "import config"
STATE = """
import sys
sys.modules["sqloader"] = None   # an import fails from here on
import config
from flowgate.infra.db.connection import get_store

store = get_store()
with store.transaction():
    inside = store.table_exists("users")
print("STATE", type(config.db.db_instance).__name__, inside and store.table_exists("totp_auth"),
      store._sql("questions.get_container_by_doc").startswith("SELECT"))
"""
SCRIPT = "import runpy, sys; sys.argv[1:] = []; runpy.run_path({script!r}, run_name='__main__')"
READY = SCRIPT.format(script="check_db_ready.py")
LATER = f"""
from alembic import op

revision = "later"
down_revision = {NEWEST!r}
rollback = "code_ok"


def upgrade():
    op.execute("CREATE TABLE later (id INTEGER PRIMARY KEY)")
"""
UPGRADE = "python db_migrate.py upgrade"
# The file becomes a folder once the database is judged, so only the server's engine cannot open it.
LOST_AFTER_THE_JUDGEMENT = """
import logging, os

class Lose(logging.Handler):
    def emit(self, record):
        if record.getMessage().startswith("database state: "):
            os.remove(os.environ["DB_PATH"])
            os.mkdir(os.environ["DB_PATH"])

logging.getLogger("db_migration").addHandler(Lose())
import config
"""
TRY_AGAIN = "Start the server again when the database can be used."


@pytest.fixture
def later(installation):
    """The file of a revision after the newest one; the test writes it when it wants it."""
    path = installation.folder / "sql" / "migrations" / "alembic" / "versions" / "later.py"
    yield path
    path.unlink(missing_ok=True)


@pytest.fixture
def empty(tmp_path):
    """The target of an empty database of the kind this run uses."""
    kind = db.db_kind()
    with migration_seed.open_scratch(kind, tmp_path) as scratch:
        if kind == "sqlite":
            yield Target(kind, path=str(scratch.path))
        else:
            address = db.parse_dsn(kind, os.environ[db.DB_DSN_ENV[kind]])
            yield Target(kind, **{**address, "database": scratch.database})


def assert_started(finished) -> None:
    assert finished.returncode == 0, finished.stdout[-2000:] + finished.stderr[-2000:]


def assert_stopped(installation, exit_code, lines, code=START, **settings) -> None:
    """The start ends with ``exit_code``, and the console and the log file both show ``lines``, one after another."""
    log = installation.folder / "logs" / "default.log"
    before = log.stat().st_size if log.exists() else 0

    finished = installation.run(code, **settings)

    assert finished.returncode == exit_code, finished.stdout[-2000:] + finished.stderr[-2000:]
    for shown in (finished.stdout, log.read_bytes()[before:].decode("utf-8")):
        at = -1
        for line in ("The server does not start.", *lines):
            at = shown.find(line, at + 1)
            assert at >= 0, (line, shown[-2000:])


def test_engine_of_a_start_is_returned_once_it_answers_and_else_stops_the_start(tmp_path):
    opened = sqlalchemy_db.open_database("sqlite3", path=str(tmp_path / "x.db"))
    try:
        assert opened.fetch_one("SELECT 1 AS answer") == {"answer": 1}
    finally:
        opened.close()

    with pytest.raises(SystemExit) as stopped:
        sqlalchemy_db.open_database("sqlite3", path=str(tmp_path / "absent" / "x.db"))
    assert str(stopped.value) == "The database engine could not start: the database did not answer (OperationalError)."

    with pytest.raises(SystemExit) as stopped:
        sqlalchemy_db.open_database("no-such-kind")
    assert str(stopped.value) == "The database engine could not start: the engine could not be prepared (ValueError)."


def test_empty_database_is_installed_without_sqloader_and_a_restart_applies_nothing(installation):
    first, ready, second = (installation.run(code, DB_PATH="new.db") for code in (STATE, READY, STATE))

    for finished in (first, ready, second):
        assert_started(finished)
    for started in (first, second):
        assert "STATE SQLAlchemyDatabase True True" in started.stdout.splitlines()
    assert f"applied {NEWEST} in " in first.stdout
    assert f"DB ready — version {NEWEST}." in ready.stdout
    assert "applied " not in second.stdout


def test_leftover_backend_setting_does_not_stop_a_start(installation):
    for value in ("sqlalchemy", "sqloader", ""):
        installation.settings(env_file=f"DB_BACKEND={value}\n")

        started = installation.run(START, DB_PATH="leftover.db")

        assert_started(started)
        assert ("DB_BACKEND=sqloader is ignored" in started.stdout) is (value == "sqloader")


def test_without_auto_migration_only_a_current_database_starts(installation, later):
    assert_started(installation.run(START, DB_PATH="behind.db"))
    assert_started(installation.run(START, DB_PATH="behind.db", AUTO_MIGRATION="false"))
    later.write_text(LATER, encoding="utf-8")

    stopped = installation.run(START, DB_PATH="behind.db", AUTO_MIGRATION="false")
    waiting = installation.run(READY, DB_PATH="behind.db")
    applied = installation.run(START, DB_PATH="behind.db")
    ready = installation.run(READY, DB_PATH="behind.db")

    assert (stopped.returncode, waiting.returncode) == (78, 1), stopped.stderr[-2000:]
    assert "managed, behind" in stopped.stdout and UPGRADE in stopped.stdout
    assert f"The DB is not at version later: {NEWEST}" in waiting.stdout
    assert_started(applied)
    assert "applied later in " in applied.stdout
    assert_started(ready)


def test_newer_database_starts_only_when_the_setting_names_exactly_its_version(installation, later):
    later.write_text(LATER, encoding="utf-8")
    assert_started(installation.run(START, DB_PATH="newer.db"))
    later.unlink()

    for name in ("", "late", NEWEST):
        stopped = installation.run(START, DB_PATH="newer.db", DB_ALLOWED_NEWER_REVISION=name)
        assert stopped.returncode == 78, stopped.stderr[-2000:]
        assert "managed, newer than the code" in stopped.stdout and "DB_ALLOWED_NEWER_REVISION=later" in stopped.stdout
    for automatic in ("true", "false"):
        started = installation.run(START, DB_PATH="newer.db", DB_ALLOWED_NEWER_REVISION="later", AUTO_MIGRATION=automatic)
        assert_started(started)
        assert "starting without applying anything" in started.stdout


@pytest.mark.parametrize("package,kind", [("alembic", "sqlite3"), ("psycopg2", "postgres")])
def test_missing_package_stops_the_start_and_names_the_command_that_installs_it(installation, tmp_path, package, kind):
    (tmp_path / f"{package}.py").write_text("raise ImportError('not installed here')\n", encoding="utf-8")

    assert_stopped(installation, 78, ["not installed here", "pip install -r server/requirements.txt"],
                   DB_TYPE=kind, DB_PATH="no_package.db",
                   PYTHONPATH=os.pathsep.join([str(tmp_path), str(installation.folder)]))

    assert not (installation.folder / "no_package.db").exists()


@pytest.mark.parametrize("kind,reason", [
    ("postgres", ["PostgreSQL connection failed: ", "Check the DB_* settings."]),
    ("mysql", ["No migration lock on mysql:127.0.0.1:"]),
])
def test_server_that_refuses_connections_stops_the_start_and_says_when_to_try_again(installation, kind, reason):
    with socket.socket() as held:   # bound but not listening
        held.bind(("127.0.0.1", 0))
        assert_stopped(installation, 1, [*reason, TRY_AGAIN], DB_TYPE=kind, DB_HOST="127.0.0.1",
                       DB_PORT=str(held.getsockname()[1]), DB_USER="flow", DB_DATABASE="flow")


def test_database_lost_before_the_engine_opens_stops_the_start_and_says_when_to_try_again(installation):
    assert_started(installation.run(START, DB_PATH="lost.db"))

    assert_stopped(installation, 1, ["the database did not answer (OperationalError)", "Check the DB_* settings.", TRY_AGAIN],
                   LOST_AFTER_THE_JUDGEMENT, DB_PATH="lost.db")


def test_failed_two_factor_setup_stops_the_start_and_says_what_to_do(installation):
    assert_started(installation.run(START, DB_PATH="two_factor.db"))
    scratch = migration_seed.Scratch("sqlite", path=installation.folder / "two_factor.db")
    scratch.execute("DROP TABLE totp_auth")
    scratch.execute("CREATE VIEW totp_auth AS SELECT 'user' AS user_id")
    scratch.close()

    assert_stopped(installation, 1, ["2FA initialization failed: ", "Fix the cause, then start the server again."],
                   DB_PATH="two_factor.db")


def test_exit_code_reaches_whoever_runs_the_launcher(installation):
    installation.settings(env_file="INSTALL_LOCK=true\n")

    stopped = installation.run(SCRIPT.format(script="stg.py"), DB_PATH="launched.db", AUTO_MIGRATION="false")

    assert stopped.returncode == 78, stopped.stderr[-2000:]
    assert UPGRADE in stopped.stdout
    assert not (installation.folder / "launched.db").exists()


def test_two_processes_started_together_apply_once_and_both_finish(installation, empty):
    address = {f"DB_{name}": str(getattr(empty, name.lower()))
               for name in ("PATH", "HOST", "PORT", "USER", "PASSWORD", "DATABASE")}
    started = []
    try:
        with migration_lock(empty):   # both have to wait for the same moment
            for _ in range(2):
                started.append(subprocess.Popen(
                    [sys.executable, "-c", STATE], cwd=installation.folder, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                    env=installation.environment(DB_TYPE=empty.kind, **address)))
            shown = [next(line for line in process.stdout if "DB target: " in line) for process in started]
        printed = [process.stdout.read() for process in started]
        codes = [process.wait(timeout=50) for process in started]
    finally:
        for process in started:
            process.kill()
            process.wait()
            process.stdout.close()

    assert codes == [0, 0], printed
    assert shown[0].partition("DB target: ")[2] == shown[1].partition("DB target: ")[2]
    assert all("STATE SQLAlchemyDatabase True True" in text.splitlines() for text in printed), printed
    assert sorted(text.count(f"applied {NEWEST} in ") for text in printed) == [0, 1]
