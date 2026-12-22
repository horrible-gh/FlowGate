"""What a transaction sends first, and what that means for snapshots and savepoints."""
import pytest

from flowgate.flow.graph.canvas.flow_guard import with_read_snapshot
from flowgate.infra.db import connection
from testkit import db
from testkit.fakes import infra_db

FRAME = ["PRAGMA foreign_keys", "PRAGMA busy_timeout"]
ISOLATED = ["SAVEPOINT", "INSERT", "RELEASE"]


@pytest.fixture
def sent(store, items):
    return infra_db.record_transactions(store)


def expect(sent, *, sqlite, postgres, mysql=None):
    """SQLite lists the driver's own statements too; the server databases only what the store sends."""
    server = postgres if mysql is None or db.db_kind() == "postgres" else mysql
    assert sent == ([*FRAME, *sqlite] if db.db_kind() == "sqlite" else server)


def test_plain_read_opens_no_transaction_on_sqlite(store, items, sent):
    with store.transaction():
        items.names()
    expect(sent, sqlite=["SELECT"], postgres=["SELECT"])


def test_first_write_begins_the_transaction(store, items, sent):
    with store.transaction():
        items.names()
        items.add(1, "one")
        items.add(2, "two")
    expect(sent, sqlite=["SELECT", "BEGIN", "INSERT", "INSERT", "COMMIT"], postgres=["SELECT", "INSERT", "INSERT"])


def test_read_snapshot_is_the_first_statement(store, items, sent):
    assert with_read_snapshot(items.names) == []
    expect(sent, sqlite=["BEGIN", "SELECT", "COMMIT"], postgres=["SET", "SELECT"], mysql=["START", "SELECT"])


def test_isolated_insert_as_the_first_statement_begins_before_its_savepoint(store, items, sent):
    with store.transaction():
        assert items.add_isolated(1, "one") is True
    expect(sent, sqlite=["BEGIN", *ISOLATED, "COMMIT"], postgres=ISOLATED)


def test_isolated_insert_after_a_write_begins_only_once(store, items, sent):
    with store.transaction():
        items.add(1, "one")
        assert items.add_isolated(2, "two") is True
    expect(sent, sqlite=["BEGIN", "INSERT", *ISOLATED, "COMMIT"], postgres=["INSERT", *ISOLATED])


def test_isolated_insert_inside_a_read_snapshot_begins_only_once(store, items, sent):
    assert with_read_snapshot(lambda: items.add_isolated(1, "one")) is True
    expect(sent, sqlite=["BEGIN", *ISOLATED, "COMMIT"], postgres=["SET", *ISOLATED], mysql=["START", *ISOLATED])


def test_read_snapshot_inside_a_transaction_joins_it(store, items, sent):
    with store.transaction():
        items.add_isolated(1, "one")
        assert with_read_snapshot(items.names) == ["one"]
    expect(sent, sqlite=["BEGIN", *ISOLATED, "SELECT", "COMMIT"], postgres=[*ISOLATED, "SELECT"])


def test_rolled_back_transaction_ends_with_a_rollback(store, items, sent):
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            items.add_isolated(1, "one")
            raise RuntimeError("abort")
    expect(sent, sqlite=["BEGIN", *ISOLATED, "ROLLBACK"], postgres=ISOLATED)


def test_read_snapshot_does_not_see_a_later_commit(store, items):
    items.let_readers_and_a_writer_overlap()
    items.add(1, "before")

    def read_twice():
        first = items.names()
        items.elsewhere(lambda: items.add(2, "meanwhile"))
        return first, items.names()

    assert with_read_snapshot(read_twice) == (["before"], ["before"])
    assert items.names() == ["before", "meanwhile"]


@pytest.mark.parametrize("write_first", [False, True])
def test_outer_rollback_undoes_isolated_inserts(store, items, write_first):
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            if write_first:
                items.add(1, "write")
            assert items.add_isolated(2, "isolated") is True
            assert items.add_isolated(3, "isolated") is False
            raise RuntimeError("abort")
    assert items.names() == []


def test_outer_rollback_undoes_a_plain_savepoint_after_a_write(store, items):
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            items.add(1, "write")
            with items.plain_savepoint():
                items.add(2, "savepoint")
            raise RuntimeError("abort")
    assert items.names() == []


def test_plain_savepoint_as_the_first_statement(store, items):
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            with items.plain_savepoint():
                items.add(1, "savepoint")
            raise RuntimeError("abort")
    # With no BEGIN before it SQLite takes the savepoint for the transaction, so its RELEASE commits.
    # Only the SQLAlchemy backend sends that BEGIN.
    commits = db.db_kind() == "sqlite" and db.product_backend() != "sqlalchemy"
    assert items.names() == (["savepoint"] if commits else [])


@pytest.mark.parametrize("write_first", [False, True])
def test_failed_plain_savepoint_undoes_only_its_own_writes(store, items, write_first):
    with store.transaction():
        if write_first:
            items.add(1, "write")
        with pytest.raises(Exception) as refused:
            with items.plain_savepoint():
                items.add(2, "savepoint")
                items.add(3, "savepoint")
        assert connection.is_unique_violation(refused.value)
        items.add(4, "after")
    assert items.names() == (["write", "after"] if write_first else ["after"])
