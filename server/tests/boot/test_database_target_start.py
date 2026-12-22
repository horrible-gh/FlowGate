"""The server start, the readiness check and the install wizard connect to the database the settings mean.

Every start is a process of its own on a copy of ``server/``, so a test can write the ``.env`` next to it.
PostgreSQL is a stand-in for the driver's ``connect`` that prints what it is asked.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from flowgate.infra.db.migration_renames import RENAMES
from testkit.seed import migrations as migration_seed

SERVER = Path(__file__).resolve().parents[2]
LEFT_OUT = shutil.ignore_patterns("tests", "tools", "_tools", "docs", "logs", "__pycache__", ".env*", "*.db*", ".venv",
                                  "venv")
START = "import config"
START_BY_STG = "import stg, config"
SCRIPT = "import runpy, sys; sys.argv[1:] = {arguments!r}; runpy.run_path({script!r}, run_name='__main__')\n"
READY = SCRIPT.replace("{script!r}", "'check_db_ready.py'")
INSTALL_TOOL = """
import {tool} as tool
print("DB target: " + tool.dbb.describe_target(tool.dbb.resolve_db_type(), tool.BASE_DIR))
"""
# FAKE_SCHEMA: the schema of the account; FAKE_APPLIED: the file applied in it and in the schema of the same name
# in lower case; FAKE_LIMIT: connections accepted before the server is gone.
FAKE_DRIVER = r"""
import atexit
import os
import re
import psycopg2

account_schema = os.environ["FAKE_SCHEMA"]
applied = {name: set(os.environ.get("FAKE_APPLIED", "").split()) for name in (account_schema, account_schema.lower())}
atexit.register(lambda: [print("APPLIED", name, *sorted(files)) for name, files in applied.items()])

def schema_of(options):
    if options is None:
        return account_schema
    value = re.sub(r"\\(.)", r"\1", options.partition("search_path=")[2])
    return value[1:-1].replace('""', '"') if value.startswith('"') else value.lower()

class Cursor:
    description = [("filename",)]
    def __init__(self, schema):
        self.schema = schema
    def execute(self, sql, params=()):
        print("SQL", " ".join(sql.split()))
        files = applied[self.schema]
        self.rows = []
        if sql == "SELECT current_schema()":
            self.rows = [(self.schema,)]
        elif sql.startswith("SELECT filename FROM migrations"):
            self.rows = [(name,) for name in files]
        elif sql.startswith("UPDATE migrations"):
            files.remove(params[1])
            files.add(params[0])
        elif sql.startswith("DELETE FROM migrations"):
            files.remove(params[0])
    def fetchone(self):
        return self.rows[0] if self.rows else None
    def fetchall(self):
        return self.rows
    def close(self):
        pass

class Connection:
    class info:
        host = "real.example"
    def __init__(self, schema):
        self.schema = schema
    def cursor(self):
        return Cursor(self.schema)
    rollback = commit = close = lambda self: None

opened = []

def connect(*args, **options):
    if len(opened) == int(os.environ.get("FAKE_LIMIT", "9")):
        raise psycopg2.OperationalError("no more connections")
    opened.append(options)
    print("CONNECT", options.get("host"), options.get("port"), options.get("user"), options.get("dbname"),
          options.get("options"))
    return Connection(schema_of(options.get("options")))

psycopg2.connect = connect
"""
WIZARD = """
import install_app
typed = {"DB_TYPE": "postgres", "DB_HOST": "typed.example", "DB_PORT": "6000", "DB_USER": "typed", "DB_PASSWORD": "typed",
         "DB_DATABASE": "typed"}
print("ANSWER", install_app._inspect_db({**typed, "DB_SCHEMA": "public"}, True))
print("ANSWER", install_app._inspect_db(typed, False))
print("ANSWER", install_app._inspect_db({**typed, "DB_SCHEMA": "app"}, False)[0])
"""
# As stg.py runs it: .env is in the environment already.
WIZARD_FORM = """
import stg, install_app
form = {"db_type": "postgres", "host": "typed.example", "port": "6000", "user": "typed", "password": "typed",
        "database": "typed"}
print("ANSWER", install_app._inspect_db(install_app._db_values(form), True))
"""


class Installation:
    """A copy of the server and the three places its settings come from."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.startup_file = folder.parent / "startup.env"

    def settings(self, startup: str = "", env_file: str = "") -> None:
        self.startup_file.write_text(startup, encoding="utf-8")
        (self.folder / ".env").write_text(env_file, encoding="utf-8")

    def run(self, code: str, *, folder: "Path | None" = None, **environment):
        inherited = {name: value for name, value in os.environ.items() if not name.startswith("DB_")}
        required = {"ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "start-test-secret-key-of-32-chars",
                    "CONTEXT": "/flowgate", "AUTO_MIGRATION": "false", "TESTING": "0", "PYTHONIOENCODING": "utf-8",
                    "FLOWGATE_STORAGE_DIR": str(self.folder.parent), "FLOWGATE_STARTUP_ENV_FILE": str(self.startup_file),
                    "PYTHONPATH": str(self.folder), "DB_TYPE": "sqlite3"}
        settings = {name: value for name, value in {**required, **environment}.items() if value is not None}
        return subprocess.run([sys.executable, "-c", code], cwd=folder or self.folder, env={**inherited, **settings},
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


def target_of(finished) -> str:
    lines = [line for line in finished.stdout.splitlines() if "DB target: " in line]
    assert len(lines) == 1, finished.stdout + finished.stderr
    return lines[0].partition("DB target: ")[2]


def lines_of(finished, first_word: str) -> list[str]:
    return [line for line in finished.stdout.splitlines() if line.startswith(first_word + " ")]


REFERENCE = "DB_HOST=file\nDB_PATH=${DB_HOST}.db"


@pytest.mark.parametrize("startup,environment,env_file,file", [
    ("DB_PATH=startup.db", {"DB_PATH": "environment.db"}, "DB_PATH=file.db", "startup.db"),
    ("", {"DB_PATH": "environment.db"}, "DB_PATH=file.db", "environment.db"),
    ("", {}, "DB_PATH=data/file.db", "data/file.db"),
    ("", {"DB_PATH": "", "DB_PORT": ""}, "DB_PATH=file.db", "flowgate.db"),
    ("", {"DB_HOST": "environment"}, REFERENCE, "environment.db"),
    ("DB_HOST=startup", {}, REFERENCE, "file.db"),
    ("", {"DB_PATH": "environment.db"}, "db_type=postgres\ndb_path=file.db", "environment.db"),
], ids=["start-settings", "environment", "env-file", "blank", "reference-to-environment", "reference-and-start-settings",
        "two-spellings"])
def test_every_start_and_tool_names_the_same_database(installation, startup, environment, env_file, file):
    installation.settings(startup, env_file)
    path = installation.folder / file
    path.unlink(missing_ok=True)

    started = installation.run(START_BY_STG, **environment)
    assert started.returncode == 0, started.stderr[-2000:]
    assert path.exists()

    others = [installation.run(code, **environment) for code in (
        START, READY.format(arguments=[]), INSTALL_TOOL.format(tool="check_agent_pepper"),
        INSTALL_TOOL.format(tool="create_dev_user"))]
    assert others[0].returncode == 0, others[0].stderr[-2000:]
    assert {target_of(finished) for finished in (started, *others)} == {f"sqlite:{os.path.realpath(path)}"}


@pytest.mark.parametrize("code", [
    START_BY_STG, START, READY.format(arguments=[]), SCRIPT.format(script="check_agent_pepper.py", arguments=[]),
    SCRIPT.format(script="create_dev_user.py", arguments=["--list"]),
], ids=["stg", "config", "readiness", "agent-pepper", "first-admin"])
def test_engine_named_in_lower_case_is_used_by_every_start_and_tool(installation, code):
    installation.settings("", "db_type=postgres\ndb_host=db.example\ndb_user=flow\ndb_database=flow\n")

    finished = installation.run(FAKE_DRIVER + code, DB_TYPE=None, FAKE_SCHEMA="public", FAKE_LIMIT="1")

    assert lines_of(finished, "CONNECT") == ["CONNECT db.example 5432 flow flow None"], finished.stderr[-2000:]


def test_agent_pepper_is_not_called_safe_when_the_server_of_the_lower_case_settings_is_gone(installation):
    installation.settings("", "db_type=postgres\ndb_host=db.example\ndb_database=flow\nDB_PATH=missing.db\n")

    checked = installation.run(FAKE_DRIVER + SCRIPT.format(script="check_agent_pepper.py", arguments=[]), DB_TYPE=None,
                               FAKE_SCHEMA="public", FAKE_LIMIT="0")

    assert checked.returncode == 2, checked.stdout + checked.stderr


@pytest.mark.parametrize("file,other", [("data%20x.db", "data x.db"), ("data%23x.db", "data#x.db")])
def test_file_name_with_a_percent_sign_is_the_same_file_for_both(installation, tmp_path, file, other):
    with migration_seed.open_scratch("sqlite", tmp_path) as complete:
        complete.create_ledger(sorted(migration_seed.migration_names("sqlite")))
        complete.close()
        shutil.copyfile(complete.path, installation.folder / file)

    started = installation.run(START, DB_PATH=file)
    assert started.returncode == 0, started.stderr[-2000:]
    assert not (installation.folder / other).exists()

    (installation.folder / other).write_bytes(b"")
    checked, empty = (installation.run(READY.format(arguments=[]), DB_PATH=name) for name in (file, other))
    assert (checked.returncode, empty.returncode) == (0, 1), checked.stdout + empty.stdout
    assert target_of(started) == target_of(checked) == f"sqlite:{os.path.realpath(installation.folder / file)}"


def test_database_a_start_migrated_is_ready(installation):
    started = installation.run(START, DB_PATH="migrated.db", AUTO_MIGRATION="true")
    checked = installation.run(READY.format(arguments=[]), DB_PATH="migrated.db")

    assert (started.returncode, checked.returncode) == (0, 0), started.stderr[-2000:] + checked.stdout
    assert target_of(started) == target_of(checked)


def test_file_given_to_the_readiness_check_wins_over_every_setting(installation, tmp_path):
    installation.settings("DB_TYPE=postgres\nDB_PATH=startup.db", "DB_PATH=file.db")
    given = tmp_path / "given.db"

    checked = installation.run(READY.format(arguments=["--db", str(given)]), DB_PATH="environment.db")

    assert checked.returncode == 1
    assert f"DB not readable yet: sqlite:{os.path.realpath(given)}" in checked.stdout
    assert not given.exists()


def test_start_from_a_folder_with_a_file_of_the_same_name_is_refused(installation, tmp_path):
    (tmp_path / "moved.db").write_bytes(b"")

    started = installation.run(START, folder=tmp_path, DB_PATH="moved.db")

    assert started.returncode == 78
    assert os.path.realpath(tmp_path / "moved.db") in started.stdout
    assert not (installation.folder / "moved.db").exists()


SERVER_DATABASE = {"DB_TYPE": "postgres", "DB_HOST": "db.example", "DB_USER": "flow", "DB_PASSWORD": "hidden-value",
                   "DB_DATABASE": "flow", "FAKE_SCHEMA": "public"}


@pytest.mark.parametrize("backend", ["sqlalchemy", "sqloader"])
def test_start_in_another_schema_stops_before_anything_is_written(installation, backend):
    started = installation.run(FAKE_DRIVER + START, **SERVER_DATABASE, DB_SCHEMA="app", DB_BACKEND=backend,
                               AUTO_MIGRATION="true")

    assert started.returncode == 78, started.stderr[-2000:]
    assert "DB_SCHEMA=app, but the connection is in schema public" in started.stdout
    assert "hidden-value" not in started.stdout + started.stderr
    lines = started.stdout.splitlines()
    assert [line for line in lines if line.startswith("CONNECT")] == ["CONNECT db.example 5432 flow flow None"]
    assert all(line.startswith("SQL SELECT ") for line in lines if line.startswith("SQL"))


def test_readiness_check_in_another_schema_fails_without_waiting(installation):
    checked = installation.run(FAKE_DRIVER + READY.format(arguments=["--wait", "600"]), **SERVER_DATABASE, DB_SCHEMA="app")

    assert checked.returncode == 1
    assert "DB_SCHEMA=app, but the connection is in schema public" in checked.stdout
    assert checked.stdout.count("CONNECT") == 1


def test_start_and_readiness_check_name_the_server_and_schema_they_reached(installation):
    settings = {**SERVER_DATABASE, "DB_HOST": "", "FAKE_SCHEMA": "app"}

    started = installation.run(FAKE_DRIVER + START, **settings, FAKE_LIMIT="2")
    checked = installation.run(FAKE_DRIVER + READY.format(arguments=[]), **settings)

    assert target_of(started) == target_of(checked) == "postgres:real.example:5432/flow schema=app"
    assert "hidden-value" not in started.stdout + started.stderr + checked.stdout + checked.stderr
    # The rename step connects by itself: to the same server and schema.
    assert 'CONNECT real.example 5432 flow flow -c search_path="app"' in started.stdout


def test_rename_step_writes_to_the_checked_schema_and_not_to_one_that_differs_in_letter_case(installation):
    old, new = RENAMES[-1]

    started = installation.run(FAKE_DRIVER + START, **{**SERVER_DATABASE, "FAKE_SCHEMA": "App"}, FAKE_APPLIED=old,
                               FAKE_LIMIT="2")

    assert target_of(started).endswith(" schema=App")
    assert lines_of(started, "APPLIED") == [f"APPLIED App {new}", f"APPLIED app {old}"], started.stderr[-2000:]


def test_install_wizard_connects_with_the_typed_values_only(installation):
    other = "DB_TYPE=mysql\nDB_HOST={0}.example\nDB_PORT=1\nDB_USER={0}\nDB_DATABASE={0}\nDB_SCHEMA={0}\n"
    installation.settings(other.format("startup"), other.format("file"))

    finished = installation.run(FAKE_DRIVER + WIZARD, **{**SERVER_DATABASE, "DB_SCHEMA": "environment"})

    lines = finished.stdout.splitlines()
    assert {line for line in lines if line.startswith("CONNECT")} == {"CONNECT typed.example 6000 typed typed None"}
    answers = [line for line in lines if line.startswith("ANSWER")]
    assert answers[:2] == ["ANSWER (None, None)"] * 2, finished.stderr[-2000:]
    assert "DB_SCHEMA=app, but the connection is in schema public" in answers[2]
    assert [line for line in lines if "information_schema.tables" in line and "table_schema = current_schema()" in line]


def test_install_wizard_form_wins_over_settings_in_lower_case(installation):
    other = "db_type=mysql\ndb_host=file.example\ndb_port=1\ndb_user=file\ndb_database=file\ndb_schema=file\n"
    installation.settings("", other)

    finished = installation.run(FAKE_DRIVER + WIZARD_FORM, DB_TYPE=None, FAKE_SCHEMA="public")

    assert lines_of(finished, "CONNECT") == ["CONNECT typed.example 6000 typed typed None"], finished.stderr[-2000:]
    assert lines_of(finished, "ANSWER") == ["ANSWER (None, None)"]
