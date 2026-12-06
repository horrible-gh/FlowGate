"""Fixtures of the migration tests: a scratch database per engine under test.

``database_kind`` runs a test once per engine; SQLite always runs, PostgreSQL and MySQL run only
when ``tools/test_run.py --all --db=<engine>`` selected them and are reported as skipped otherwise.
"""
import pytest

from testkit import db as testdb
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed


@pytest.fixture(params=migration_seed.DIALECTS)
def database_kind(request):
    if request.param != testdb.db_kind():
        pytest.skip(f"runs only with --db={request.param} (this run uses {testdb.db_kind()})")
    return request.param


@pytest.fixture(scope="session")
def latest_sqlite_file(tmp_path_factory):
    """Every SQLite migration applied once with the product's migrator; tests only copy it."""
    with limits.session_prep():
        return migration_seed.build_latest_sqlite(tmp_path_factory.mktemp("latest-sqlite") / "latest.db")


@pytest.fixture
def sqlite_latest(latest_sqlite_file, tmp_path):
    """This test's own copy of the fully migrated SQLite database."""
    with migration_seed.open_scratch("sqlite", tmp_path, template=latest_sqlite_file) as scratch:
        yield scratch


@pytest.fixture
def empty_database(database_kind, tmp_path):
    """A new scratch database of the engine under test, with no migration applied."""
    with migration_seed.open_scratch(database_kind, tmp_path) as scratch:
        yield scratch


@pytest.fixture
def latest_database(database_kind, request, tmp_path):
    """A scratch database of the engine under test with every migration applied."""
    if database_kind == "sqlite":
        yield request.getfixturevalue("sqlite_latest")
        return
    with migration_seed.open_scratch(database_kind, tmp_path) as scratch:
        scratch.migrate()
        yield scratch


@pytest.fixture
def postgres_latest(database_kind, request):
    """The fully migrated PostgreSQL scratch database; the test is skipped on any other engine."""
    if database_kind != "postgres":
        pytest.skip("PostgreSQL-only repair file")
    return request.getfixturevalue("latest_database")
