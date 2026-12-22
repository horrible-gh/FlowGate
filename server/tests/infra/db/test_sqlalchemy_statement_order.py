"""Statements the SQLAlchemy database object sends to SQLite, recorded from the moment a connection opens."""
import pytest
from sqlalchemy import event

from flowgate.infra.db import connection, sqlalchemy_db
from testkit.seed import infra_db

# SQLAlchemy reads the isolation level on the first connection of an engine, and on no later one.
FIRST_CONNECTION = ["PRAGMA read_uncommitted"]


@pytest.fixture
def traced(tmp_path):
    """A database object that has not connected yet, and the list its connections write their statements to."""
    path = str(tmp_path / "engine.db")
    prepared = sqlalchemy_db.create_database("sqlite3", path=path)
    prepared.execute(infra_db.ENGINE_TABLE)
    prepared.close()
    made = sqlalchemy_db.create_database("sqlite3", path=path)
    sent = []

    # First in line: SQLAlchemy sets up a new connection in later listeners of the same event.
    @event.listens_for(made._engine, "connect", insert=True)
    def record(opened, _record):
        opened.set_trace_callback(lambda sql: sent.append(sql.strip()))

    yield made, sent
    made.close()


def test_connection_and_transaction_send_nothing_of_their_own_and_begin_waits_for_a_write(traced):
    database, sent = traced

    for on_connect in (FIRST_CONNECTION, []):
        sent.clear()
        with database.begin_transaction() as transaction:
            assert sent == on_connect
            assert transaction.conn.in_transaction is False
            transaction.execute("PRAGMA foreign_keys = ON")
            transaction.execute("SELECT 1 AS one")
            assert transaction.conn.in_transaction is False
            transaction.execute("DELETE FROM engine_rows")
            assert transaction.conn.in_transaction is True

        assert sent == on_connect + ["PRAGMA foreign_keys = ON", "SELECT 1 AS one", "BEGIN",
                                     "DELETE FROM engine_rows", "COMMIT"]


def test_statement_outside_a_transaction_is_sent_alone_and_a_write_is_committed(traced):
    database, sent = traced

    database.fetch_one("SELECT 1 AS one")
    database.fetch_all("SELECT 2 AS two")
    database.execute("DELETE FROM engine_rows")

    assert sent == FIRST_CONNECTION + ["SELECT 1 AS one", "SELECT 2 AS two", "BEGIN", "DELETE FROM engine_rows",
                                       "COMMIT"]


@pytest.mark.parametrize("snapshot", [["BEGIN"], []])
def test_store_settings_come_before_the_only_begin_of_a_snapshot_or_a_savepoint(traced, snapshot):
    database, sent = traced
    store = connection.FlowGateStore()
    store._db = database
    savepoint = ["SAVEPOINT sp_one", "RELEASE SAVEPOINT sp_one"]

    for on_connect in (FIRST_CONNECTION, []):
        sent.clear()
        with store.transaction():
            for sql in snapshot + savepoint:
                store._execute(sql)

        assert sent == on_connect + ["PRAGMA foreign_keys = ON", "PRAGMA busy_timeout = 15000", "BEGIN", *savepoint,
                                     "COMMIT"]
