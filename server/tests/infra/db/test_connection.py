import re
import sqlite3
from datetime import datetime, timedelta

import pytest

from flowgate.account.identity.repository import users as user_repository
from flowgate.infra.db import connection, dialect
from testkit import db, seed

DIALECTS = {"sqlite": dialect.SQLITE, "mysql": dialect.MYSQL, "postgres": dialect.POSTGRESQL}


class Violation(Exception):
    """A driver error carrying the codes the product reads."""

    def __init__(self, *args, pgcode=None):
        super().__init__(*args)
        self.pgcode = pgcode


def test_store_in_use_is_the_one_get_store_returns(store):
    assert connection.get_store() is store
    assert store.dialect == DIALECTS[db.db_kind()]


def test_transaction_flag_follows_the_frame(store):
    assert connection.in_transaction() is False
    with store.transaction():
        assert connection.in_transaction() is True
        with store.with_transaction():
            assert connection.in_transaction() is True
    assert connection.in_transaction() is False


def test_committed_write_stays(store):
    with store.transaction():
        user = seed.users.create_user()
    assert user_repository.get_by_id(user["user_id"]) is not None


def test_rolled_back_write_disappears(store):
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            user = seed.users.create_user()
            assert user_repository.get_by_id(user["user_id"]) is not None
            raise RuntimeError("abort")
    assert user_repository.get_by_id(user["user_id"]) is None


def test_failure_in_a_nested_frame_rolls_back_the_outer_one(store):
    with pytest.raises(RuntimeError):
        with store.transaction():
            user = seed.users.create_user()
            with store.transaction():
                raise RuntimeError("inner")
    assert user_repository.get_by_id(user["user_id"]) is None


def test_after_commit_runs_once_after_the_outermost_commit(store):
    calls = []
    with store.transaction():
        assert connection.after_commit(lambda: calls.append("outer")) is True
        with store.transaction():
            connection.after_commit(lambda: calls.append("inner"))
        assert calls == []
    assert calls == ["outer", "inner"]
    with store.transaction():
        pass
    assert calls == ["outer", "inner"]


def test_after_commit_callback_sees_the_committed_row(store):
    seen = []
    with store.transaction():
        user = seed.users.create_user()
        connection.after_commit(lambda: seen.append(user_repository.get_by_id(user["user_id"]) is not None))
    assert seen == [True]


def test_after_commit_is_dropped_on_rollback(store):
    calls = []
    with pytest.raises(RuntimeError):
        with store.transaction():
            connection.after_commit(lambda: calls.append("commit"))
            raise RuntimeError("abort")
    assert calls == []


def test_failing_after_commit_callback_does_not_fail_the_commit(store):
    calls = []

    def broken():
        raise ValueError("side effect failed")

    with store.transaction():
        user = seed.users.create_user()
        connection.after_commit(broken)
        connection.after_commit(lambda: calls.append("next"))
    assert calls == ["next"]
    assert user_repository.get_by_id(user["user_id"]) is not None


def test_after_rollback_runs_in_reverse_order_and_only_on_rollback(store):
    calls = []
    with store.transaction():
        connection.after_rollback(lambda: calls.append("kept"))
    assert calls == []
    with pytest.raises(RuntimeError):
        with store.transaction():
            connection.after_rollback(lambda: calls.append("first"))
            with store.transaction():
                connection.after_rollback(lambda: calls.append("second"))
            raise RuntimeError("abort")
    assert calls == ["second", "first"]


def test_failing_after_rollback_callback_keeps_the_original_error(store):
    calls = []

    def broken():
        raise ValueError("cleanup failed")

    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            connection.after_rollback(lambda: calls.append("last"))
            connection.after_rollback(broken)
            raise RuntimeError("abort")
    assert calls == ["last"]


def test_callbacks_outside_a_transaction_are_not_queued(store):
    assert connection.after_commit(lambda: None) is False
    assert connection.after_rollback(lambda: None) is False


def test_table_and_column_presence(store):
    assert store.table_exists("users") is True
    assert store.table_exists("no_such_table") is False
    assert store.column_exists("users", "user_id") is True
    assert store.column_exists("users", "no_such_column") is False
    assert store.column_exists("no_such_table", "user_id") is False


def test_compare_and_swap_updates_only_on_the_expected_value(store):
    user = seed.users.create_user()
    assert store.update_cas("users", user["user_id"], "user_id", "username", "someone-else",
                            {"email": "changed@example.test"}) is True
    assert user_repository.get_by_id(user["user_id"])["email"] == user["email"]
    assert store.update_cas("users", user["user_id"], "user_id", "username", user["username"],
                            {"email": "changed@example.test"}) is True
    assert user_repository.get_by_id(user["user_id"])["email"] == "changed@example.test"


def test_compare_and_swap_without_updates_is_a_no_op(store):
    assert store.update_cas("users", "x", "user_id", "username", "y", {}) is False


@pytest.mark.parametrize("error, expected", [
    (sqlite3.IntegrityError("UNIQUE constraint failed: t.a"), True),
    (sqlite3.IntegrityError("NOT NULL constraint failed: t.a"), False),
    (Violation("duplicate key", pgcode="23505"), True),
    (Violation("other", pgcode="23503"), False),
    (Violation(1062, "Duplicate entry"), True),
    (Violation(1048, "Column cannot be null"), False),
    (ValueError("unrelated"), False),
])
def test_unique_violation_is_recognised_on_every_dialect(error, expected):
    assert connection.is_unique_violation(error) is expected


def test_unique_violation_is_found_through_the_cause_chain():
    try:
        try:
            raise sqlite3.IntegrityError("UNIQUE constraint failed: t.a")
        except sqlite3.IntegrityError as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as outer:
        assert connection.is_unique_violation(outer) is True


@pytest.mark.parametrize("error, expected", [
    (sqlite3.OperationalError("database is locked"), True),
    (sqlite3.OperationalError("database table is busy"), True),
    (sqlite3.OperationalError("no such table: t"), False),
    (Violation("serialization failure", pgcode="40001"), True),
    (Violation("deadlock", pgcode="40P01"), True),
    (Violation("syntax", pgcode="42601"), False),
    (Violation(1213, "Deadlock found"), True),
    (Violation(1205, "Lock wait timeout"), True),
    (Violation(1020, "Record has changed since last read"), True),
    (Violation(1064, "syntax"), False),
])
def test_transient_failure_is_recognised_on_every_dialect(error, expected):
    assert connection.is_transient_failure(error) is expected


def test_now_is_a_japan_time_iso_string_in_seconds():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00", connection.now_iso())


@pytest.mark.parametrize("value, expected", [
    ("2026-01-05T00:00:00", "2026-01-05T09:00:00+09:00"),
    ("2026-01-05T00:00:00+00:00", "2026-01-05T09:00:00+09:00"),
    ("2026-01-05T09:00:00.123456+09:00", "2026-01-05T09:00:00+09:00"),
    ("2026-01-05T09:00:00+09:00", "2026-01-05T09:00:00+09:00"),
])
def test_timestamp_is_normalised_to_japan_time(value, expected):
    assert connection.to_now_iso_tz(value) == expected


def test_invalid_timestamp_is_refused():
    with pytest.raises(ValueError):
        connection.to_now_iso_tz("yesterday")


def test_days_ago_is_that_many_days_before_now():
    now = datetime.fromisoformat(connection.now_iso())
    earlier = datetime.fromisoformat(connection.iso_days_ago(3))
    assert abs((now - earlier) - timedelta(days=3)) < timedelta(seconds=5)
    assert connection.iso_days_ago(3) < connection.now_iso()
