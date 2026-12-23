"""Fixtures of the handover tests: databases that the files of the previous method made, with rows in them.

One original per session; every test works on a copy of its own.
"""
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

from db_migration.data_check import compare, save_summary
from db_migration.engine import create_migration_engine
from db_migration.legacy import BASELINE, examine, hand_over
from db_migration.revisions import SCRIPT_LOCATION
from db_migration.target import Target
from testkit import db as testdb
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed

KIND = testdb.db_kind()
SERVER = Path(__file__).resolve().parents[3]
REVISION = """
from alembic import op

revision = {name!r}
down_revision = {after!r}
rollback = "code_ok"


def upgrade():
    {body}
"""


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


class OldDatabase:
    """A database of the previous method and its summary from before the test."""

    def __init__(self, scratch, folder):
        self.kind, self.scratch, self.target = scratch.kind, scratch, target_of(scratch)
        self._summary = folder / f"{uuid.uuid4().hex}.json"

    def remember(self) -> None:
        save_summary(self.target, self._summary)

    def changes(self, target=None) -> tuple:
        """What differs from ``remember()``, and the tables that are new and may be."""
        found = compare(self._summary, target or self.target)
        return found.differences, found.allowed

    def record(self, *names) -> None:
        with create_migration_engine(self.target).begin() as connection:
            connection.execute(sa.insert(sa.table("migrations", sa.column("filename"))),
                               [{"filename": name} for name in names])

    def record_version(self, name) -> None:
        with create_migration_engine(self.target).begin() as connection:
            connection.execute(sa.insert(sa.table("alembic_version", sa.column("version_num"))), {"version_num": name})

    def forget(self, *names) -> None:
        for name in names:
            assert self.scratch.execute("DELETE FROM migrations WHERE filename = ?", [name]) == 1

    def versions(self) -> "list | None":
        """The rows of the version table; None when there is no such table."""
        if "alembic_version" not in self.scratch.schema()["tables"]:
            return None
        return [row["version_num"] for row in self.scratch.query("SELECT version_num FROM alembic_version")]

    def files(self) -> list:
        """The files beside a SQLite database, without those the driver makes and removes."""
        if self.kind != "sqlite":
            return []
        path = self.scratch.path
        return sorted(entry.name[len(path.name):] for entry in path.parent.glob(f"{path.name}*")
                      if entry != path and not entry.name.endswith(("-wal", "-shm", "-journal")))


class Installation:
    """A copy of the command with ``revisions`` and settings files of its own; its environment names ``old``."""

    def __init__(self, folder, old, revisions):
        self.folder, target = folder, old.target
        folder.mkdir()
        for name in ("db_migrate.py", "startup_env.py"):
            shutil.copy(SERVER / name, folder / name)
        for name in ("db_migration", f"sql/migrations/{old.kind}"):
            shutil.copytree(SERVER / name, folder / name, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(revisions, folder / "sql" / "migrations" / "alembic")
        self._environment = {name: value for name, value in os.environ.items()
                             if name not in ("AUTO_MIGRATION", "DB_ALLOWED_NEWER_REVISION", "PYTHONPATH")}
        self._environment.update({
            "DB_TYPE": target.kind, "DB_PATH": target.path, "DB_HOST": target.host, "DB_PORT": str(target.port),
            "DB_USER": target.user, "DB_PASSWORD": target.password, "DB_DATABASE": target.database, "DB_SCHEMA": "",
            "TESTING": "0", "FLOWGATE_STARTUP_ENV_FILE": str(folder / ".env.startup"), "PYTHONIOENCODING": "utf-8"})

    def write(self, name, text) -> None:
        (self.folder / name).write_text(text, encoding="utf-8")

    def add_revision(self, name, after, body="pass") -> Path:
        path = self.folder / "sql" / "migrations" / "alembic" / "versions" / f"{name}.py"
        path.write_text(REVISION.format(name=name, after=after, body=body), encoding="utf-8")
        return path

    def run(self, command, **settings) -> tuple:
        """The exit code, the lines after the one of the target, and the errors."""
        done = subprocess.run([sys.executable, "db_migrate.py", command], cwd=self.folder,
                              env={**self._environment, **settings}, capture_output=True, text=True, encoding="utf-8")
        lines = done.stdout.splitlines()
        assert lines and lines[0].startswith("DB target: "), done.stderr
        return done.returncode, lines[1:], done.stderr


@pytest.fixture(scope="session")
def baseline_only(tmp_path_factory):
    """A copy of the revisions that ends with the baseline."""
    folder = tmp_path_factory.mktemp("revisions") / "alembic"
    shutil.copytree(SCRIPT_LOCATION, folder, ignore=shutil.ignore_patterns("__pycache__", "versions"))
    (folder / "versions").mkdir()
    shutil.copy(SCRIPT_LOCATION / "versions" / f"{BASELINE}.py", folder / "versions")
    return folder


@pytest.fixture(scope="session")
def original(tmp_path_factory):
    if KIND == "mysql":
        pytest.skip("this version takes over no MariaDB database")
    with migration_seed.open_scratch(KIND, tmp_path_factory.mktemp("original")) as scratch:
        with limits.session_prep():
            scratch.apply_old_files()
            scratch.add_user("u_old")
            scratch.add_project("p_old")
            for doc_id in ("d_first", "d_second"):
                scratch.add_document("p_old", doc_id, "draft")
            scratch.add_global_team("team_old", "Old team")
            scratch.close()   # PostgreSQL copies only a database without connections
        yield scratch


@pytest.fixture
def copy_of(tmp_path):
    """``copy_of(scratch)``: another database with the same content."""
    copies = []

    def make(scratch) -> OldDatabase:
        scratch.close()
        if scratch.kind == "sqlite":
            context = migration_seed.open_scratch("sqlite", tmp_path, template=scratch.path)
            copies.append((lambda: context.__exit__(None, None, None)))
            return OldDatabase(context.__enter__(), tmp_path)
        server, database = scratch._server, f"{scratch._server.prefix}_{uuid.uuid4().hex[:8]}"
        server._create(database, template=scratch.database)
        copy = migration_seed.Scratch(scratch.kind, server=server, database=database)
        copies.append(lambda: (copy.close(), server._drop(database)))
        return OldDatabase(copy, tmp_path)

    yield make
    for remove in reversed(copies):
        remove()


@pytest.fixture
def old(original, copy_of):
    return copy_of(original)


@pytest.fixture
def without_version(old):
    """``old`` with the version table as Alembic made it, but no version in it."""
    hand_over(examine(old.target).judgement)
    old.scratch.execute("DELETE FROM alembic_version")
    return old


@pytest.fixture
def installation(old, baseline_only, tmp_path):
    """An installation whose newest revision is the baseline."""
    return Installation(tmp_path / "installation", old, baseline_only)
