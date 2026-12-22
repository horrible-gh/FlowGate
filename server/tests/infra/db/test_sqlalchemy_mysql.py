"""The SQLAlchemy database object on a real MySQL / MariaDB server: what only the server can show.

Runs under ``FLOWGATE_TEST_DB=mysql`` only, on one table of its own in the database ``FLOWGATE_MYSQL_TEST_DSN`` names.
It needs no migrated database, so it takes neither ``store`` nor ``server_database``.
"""
import pytest

from flowgate.infra.db import connection
from testkit import db
from testkit.seed import infra_db_mysql


@pytest.fixture
def rows():
    if db.db_kind() != "mysql":
        pytest.skip("needs --db=mysql")
    with infra_db_mysql.scratch_rows() as made:
        yield made


def test_query_is_answered_as_a_plain_dict_with_driver_values(rows):
    assert rows.database.fetch_one("SELECT 1 AS one, NULL AS nothing, %s AS text", ["a%b"]) == {
        "one": 1, "nothing": None, "text": "a%b"}


def test_commit_keeps_the_rows_and_a_rollback_removes_them(rows):
    with rows.database.begin_transaction() as transaction:
        rows.add(transaction, 1, "kept")
        assert rows.names() == []
    with pytest.raises(RuntimeError, match="abort"):
        with rows.database.begin_transaction() as transaction:
            rows.add(transaction, 2, "gone")
            raise RuntimeError("abort")

    assert rows.names() == ["kept"]


def test_savepoint_undoes_its_own_rows_and_goes_with_the_outer_rollback(rows):
    with rows.database.begin_transaction() as transaction:
        rows.add(transaction, 1, "before")
        transaction.execute("SAVEPOINT sp_one")
        rows.add(transaction, 2, "inside")
        transaction.execute("ROLLBACK TO SAVEPOINT sp_one")
        transaction.execute("RELEASE SAVEPOINT sp_one")
        rows.add(transaction, 3, "after")
    with pytest.raises(RuntimeError, match="abort"):
        with rows.database.begin_transaction() as transaction:
            transaction.execute("SAVEPOINT sp_two")
            rows.add(transaction, 4, "released")
            transaction.execute("RELEASE SAVEPOINT sp_two")
            raise RuntimeError("abort")

    assert rows.names() == ["before", "after"]


def test_snapshot_does_not_see_a_later_commit(rows):
    rows.add(rows.database, 1, "before")

    with rows.database.begin_transaction() as transaction:
        transaction.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
        rows.add(rows.database, 2, "meanwhile")
        assert rows.names(transaction) == ["before"]

    assert rows.names() == ["before", "meanwhile"]


def test_update_counts_the_rows_it_changed(rows):
    rows.add(rows.database, 1, "one")

    with rows.database.begin_transaction() as transaction:
        assert rows.rename(transaction, "changed", 1) == 1
        assert rows.rename(transaction, "changed", 1) == 0
        assert rows.rename(transaction, "changed", 99) == 0


def test_taken_name_is_the_drivers_duplicate_error(rows):
    rows.add(rows.database, 1, "taken")

    for on_transaction in (False, True):
        with pytest.raises(Exception) as refused:
            if on_transaction:
                with rows.database.begin_transaction() as transaction:
                    rows.add(transaction, 2, "taken")
            else:
                rows.add(rows.database, 2, "taken")
        error = refused.value
        assert (type(error).__module__, type(error).__name__, error.args[0]) == ("pymysql.err", "IntegrityError", 1062)
        assert connection.is_unique_violation(error) is True
        assert error.__cause__ is None
    assert rows.names() == ["taken"]


def test_column_name_used_twice_keeps_both_values(rows):
    rows.add(rows.database, 1, "parent")
    rows.add(rows.database, 2, "child", parent_id=1)

    found = rows.database.fetch_one(f"SELECT c.id, c.name, p.name FROM {rows.table} c "
                                    f"JOIN {rows.table} p ON p.id = c.parent_id")

    assert found == {"id": 2, "name": "child", "p.name": "parent"}
