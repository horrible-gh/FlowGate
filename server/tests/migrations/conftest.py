"""Fixtures of the migration tests: a scratch database per engine under test.

``database_kind`` runs a test once per engine; SQLite always runs, PostgreSQL and MySQL run only
when ``tools/test_run.py --db=<engine>`` selected them and are reported as skipped otherwise.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed


@pytest.fixture(params=migration_seed.DIALECTS)
def database_kind(request):
    if request.param != testdb.db_kind():
        pytest.skip(f"runs only with --db={request.param} (this run uses {testdb.db_kind()})")
    return request.param


@pytest.fixture(scope="session")
def latest_sqlite_file(sqlite_template):
    """A new SQLite installation; tests only copy it."""
    return sqlite_template


@pytest.fixture
def sqlite_latest(latest_sqlite_file, tmp_path):
    """This test's own copy of the new SQLite installation."""
    with migration_seed.open_scratch("sqlite", tmp_path, template=latest_sqlite_file) as scratch:
        yield scratch


@pytest.fixture
def empty_database(database_kind, tmp_path):
    """A new scratch database of the engine under test, with nothing in it."""
    with migration_seed.open_scratch(database_kind, tmp_path) as scratch:
        yield scratch


@pytest.fixture
def latest_database(database_kind, request, tmp_path):
    """A scratch database of the engine under test as a new installation has it."""
    if database_kind == "sqlite":
        yield request.getfixturevalue("sqlite_latest")
        return
    with migration_seed.open_scratch(database_kind, tmp_path) as scratch:
        scratch.install()
        yield scratch


@pytest.fixture
def postgres_latest(database_kind, tmp_path):
    """A PostgreSQL scratch database made by every file of the previous method: its users test what those files leave."""
    if database_kind != "postgres":
        pytest.skip("PostgreSQL-only repair file")
    with migration_seed.open_scratch("postgres", tmp_path) as scratch:
        scratch.apply_old_files()
        yield scratch
