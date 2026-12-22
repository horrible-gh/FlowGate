"""Frames joining one transaction, and what runs after its commit or rollback."""
import pytest

from flowgate.infra.db import connection
from testkit import db


def test_inner_frame_is_not_committed_before_the_outer_one(store, items):
    with store.transaction():
        with store.transaction():
            items.add(1, "inner")
        assert items.names() == ["inner"]
        assert items.elsewhere(items.names) == []
    assert items.elsewhere(items.names) == ["inner"]


def test_inner_failure_caught_by_the_outer_frame_undoes_nothing(store, items):
    with store.transaction():
        items.add(1, "before")
        with pytest.raises(RuntimeError, match="inner"):
            with store.transaction():
                items.add(2, "inside")
                raise RuntimeError("inner")
        items.add(3, "after")
    assert items.names() == ["before", "inside", "after"]


def test_statement_refused_in_a_caught_inner_frame(store, items):
    with store.transaction():
        items.add(1, "taken")
        with pytest.raises(Exception) as refused:
            with store.transaction():
                items.add(2, "taken")
        assert connection.is_unique_violation(refused.value)
        if db.db_kind() == "postgres":
            with pytest.raises(Exception, match="aborted"):
                items.add(3, "after")
        else:
            items.add(3, "after")
    # PostgreSQL aborts the whole transaction on a refused statement: its COMMIT is a rollback.
    assert items.names() == {"sqlite": ["taken", "after"], "mysql": ["taken", "after"], "postgres": []}[db.db_kind()]


def test_transaction_belongs_to_the_thread_that_opened_it(store, items):
    def write_from_the_other_thread():
        inside = connection.in_transaction()
        items.add(1, "other thread")
        return inside

    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            assert items.elsewhere(write_from_the_other_thread) is False
            raise RuntimeError("abort")
    assert items.names() == ["other thread"]


def test_after_commit_callback_can_open_its_own_transaction(store, items):
    calls = []

    def write_again():
        calls.append(("in transaction", connection.in_transaction()))
        with store.transaction():
            items.add(2, "callback")
            connection.after_commit(lambda: calls.append("callback committed"))

    with store.transaction():
        items.add(1, "first")
        connection.after_commit(write_again)
        connection.after_commit(lambda: calls.append("last"))
    assert calls == [("in transaction", False), "callback committed", "last"]
    assert items.names() == ["first", "callback"]


def test_after_rollback_callback_runs_when_the_rows_are_gone(store, items):
    seen = []
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            items.add(1, "gone")
            connection.after_rollback(lambda: seen.append((connection.in_transaction(), items.names())))
            raise RuntimeError("abort")
    assert seen == [(False, [])]


def test_failed_commit_rolls_back_and_runs_only_the_rollback_callbacks(store, items):
    calls = []
    with pytest.raises(Exception) as failed:
        with store.transaction():
            connection.after_commit(lambda: calls.append("commit"))
            connection.after_rollback(lambda: calls.append("first"))
            connection.after_rollback(lambda: calls.append("second"))
            items.add(1, "valid")
            items.add(2, "orphan", parent_id=99)
            calls.append("body done")
    assert "foreign key" in str(failed.value).lower()
    # MySQL checks the key with the statement; the others only when the transaction commits.
    reached = [] if db.db_kind() == "mysql" else ["body done"]
    assert calls == [*reached, "second", "first"]
    assert connection.in_transaction() is False
    assert items.names() == []


def test_store_is_usable_after_a_failed_commit(store, items):
    with pytest.raises(Exception):
        with store.transaction():
            items.add(1, "orphan", parent_id=99)
    with store.transaction():
        items.add(2, "next")
    assert items.names() == ["next"]
