"""Fixtures of the revision runner tests: a revision folder of their own and the database it is applied to."""
import os
import shutil
import textwrap

import pytest

from db_migration.revisions import SCRIPT_LOCATION, read_revisions
from db_migration.state import judge_database
from db_migration.target import Target
from testkit import db as testdb
from testkit.seed import migrations as migration_seed

HEADER = """
import os

import sqlalchemy as sa
from alembic import op

from db_migration.statements import run_statements

revision = {name!r}
down_revision = {after!r}
rollback = "restore"


def upgrade():
"""


class RevisionFolder:
    """A temporary folder with the real ``env.py``; ``add`` writes (or rewrites) one revision."""

    def __init__(self, path):
        self.path = path
        (path / "versions").mkdir(parents=True)
        shutil.copyfile(SCRIPT_LOCATION / "env.py", path / "env.py")

    def add(self, name, *statements, after=None, then="pass"):
        """``statements`` run first; ``then`` is Python that follows them inside ``upgrade()``."""
        body = f"run_statements(op.get_bind(), {list(statements)!r})\n{textwrap.dedent(then).strip()}\n"
        source = HEADER.format(name=name, after=after) + textwrap.indent(body, "    ")
        (self.path / "versions" / f"{name}.py").write_text(source, encoding="utf-8")

    def add_items(self):
        """``items``: the table ``item`` with two rows."""
        self.add("items", "CREATE TABLE item (id INTEGER PRIMARY KEY, name VARCHAR(80))", then="""
            item = sa.table("item", sa.column("id"), sa.column("name"))
            op.bulk_insert(item, [{"id": 1, "name": "one"}, {"id": 2, "name": "two"}])
        """)


@pytest.fixture
def folder(tmp_path):
    return RevisionFolder(tmp_path / "revisions")


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


@pytest.fixture
def target(empty_database):
    """The scratch database of the engine under test, as the settings would name it."""
    return target_of(empty_database)


@pytest.fixture
def sqlite_scratch(tmp_path):
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        yield scratch


@pytest.fixture
def sqlite_target(sqlite_scratch):
    return target_of(sqlite_scratch)


@pytest.fixture
def contents():
    """``contents(scratch)``: the structure and every row, read on a connection of its own."""
    def read(scratch) -> dict:
        found = {"schema": scratch.schema()}
        if scratch.kind == "sqlite":
            found["definitions"] = scratch.query("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
        for table in found["schema"]["tables"]:
            found[table] = sorted(map(repr, scratch.query(f"SELECT * FROM {table}")))
        return found
    return read


@pytest.fixture
def judged():
    """``judged(target, folder)``: the judgement with nothing known about the previous method."""
    def judge(target, folder):
        return judge_database(target, read_revisions(folder.path), baseline_rows={},
                              missing_files=lambda names: [], differences=lambda names: [])
    return judge
