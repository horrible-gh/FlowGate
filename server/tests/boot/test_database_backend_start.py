"""The backend a started server runs its queries on: ``DB_BACKEND`` decides, sqloader migrates either way.

A test process never opens the server's own database, so each start is a process of its own that imports ``config``.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[2]
# Once the start is over the sqloader object refuses every query, so an answer proves it was not asked.
STATE = """
import config
from sqloader.sqlite3 import SQLiteWrapper
from flowgate.infra.db.connection import get_store

def refuse(*args, **kwargs):
    raise RuntimeError("sqloader was asked")

backend = type(config.db.db_instance).__name__
if backend != "SQLiteWrapper":
    for name in ("execute", "fetch_one", "fetch_all", "begin_transaction"):
        setattr(SQLiteWrapper, name, refuse)
store = get_store()
with store.transaction():
    inside = store.table_exists("users")
print("STATE", backend, config.db.sqloader is None, inside and store.table_exists("documents"),
      store._sql("questions.get_container_by_doc").startswith("SELECT"))
"""


@pytest.fixture(scope="module")
def start(tmp_path_factory):
    """``start(**environment)`` starts on the database file of this module; the first start migrates it."""
    folder = tmp_path_factory.mktemp("started")
    required = {"ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "start-test-secret-key-of-32-chars",
                "CONTEXT": "/flowgate", "DB_TYPE": "sqlite3", "DB_LOG": "false", "AUTO_MIGRATION": "true", "TESTING": "0",
                "DB_PATH": str(folder / "flowgate.db"), "FLOWGATE_STORAGE_DIR": str(folder),
                "FLOWGATE_STARTUP_ENV_FILE": str(folder / "startup.env"), "DB_BACKEND": ""}

    def run(**environment):
        return subprocess.run([sys.executable, "-c", STATE], cwd=SERVER, env={**os.environ, **required, **environment},
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=100)

    return run


def state(started) -> str:
    assert started.returncode == 0, started.stderr[-2000:]
    return next(line for line in started.stdout.splitlines() if line.startswith("STATE"))


@pytest.mark.parametrize("value", ["", "sqlalchemy"])
def test_sqlalchemy_takes_every_query_over_unless_the_setting_says_otherwise(start, value):
    assert state(start(DB_BACKEND=value)) == "STATE SQLAlchemyDatabase True True True"


def test_sqloader_setting_brings_sqloader_back_and_without_it_sqlalchemy_takes_over_again(start):
    assert state(start(DB_BACKEND="sqloader")) == "STATE SQLiteWrapper False True True"
    assert state(start()) == "STATE SQLAlchemyDatabase True True True"


def test_missing_sqlalchemy_package_stops_the_start_and_names_the_way_back(start, tmp_path):
    (tmp_path / "sqlalchemy.py").write_text("raise ImportError('not installed here')\n", encoding="utf-8")

    started = start(PYTHONPATH=str(tmp_path))

    assert started.returncode == 1 and "STATE" not in started.stdout
    assert "DB_BACKEND=sqlalchemy could not start: not installed here" in started.stderr
    assert "Set DB_BACKEND=sqloader to start with sqloader again" in started.stderr
    assert state(start(DB_BACKEND="sqloader", PYTHONPATH=str(tmp_path))) == "STATE SQLiteWrapper False True True"
