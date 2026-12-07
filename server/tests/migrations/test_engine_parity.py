"""PostgreSQL and MySQL end up with the schema SQLite ends up with: tables, columns and indexes.

SQLite is the reference: its database is built from the same files by the same migrator. Engines
add constraint-backed indexes of their own, so every index SQLite names must exist on the other
engine, not the reverse. These tests run only when ``--db=postgres|mysql`` selects the engine.
"""
import pytest


@pytest.fixture
def server_latest(database_kind, request):
    if database_kind == "sqlite":
        pytest.skip("parity compares the --db engine with SQLite")
    return request.getfixturevalue("latest_database")


def test_engine_has_the_tables_sqlite_has(server_latest, sqlite_latest):
    expected = set(sqlite_latest.schema()["tables"])
    actual = set(server_latest.schema()["tables"])

    assert sorted(expected - actual) == []
    assert sorted(actual - expected) == []


def test_engine_has_the_columns_sqlite_has(server_latest, sqlite_latest):
    expected = sqlite_latest.schema()["tables"]
    actual = server_latest.schema()["tables"]

    differing = {table: (sorted(expected[table] - actual.get(table, set())),
                         sorted(actual.get(table, set()) - expected[table]))
                 for table in expected if expected[table] != actual.get(table)}
    assert differing == {}


def test_engine_has_every_index_sqlite_names(server_latest, sqlite_latest):
    expected = sqlite_latest.schema()["indexes"]
    actual = server_latest.schema()["indexes"]

    assert sorted(expected - actual) == []
