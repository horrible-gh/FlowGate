import pytest

from flowgate.account.identity.repository import users as user_repository
from flowgate.infra.db import connection
from testkit import seed
from testkit.seed import infra_db

INSERT = infra_db.META_INSERT


def test_isolated_insert_needs_an_open_transaction(store):
    with pytest.raises(RuntimeError, match="open transaction"):
        store.insert_isolated("SELECT 1", [], "sp_one")


@pytest.mark.parametrize("name", ["", "1bad", "Upper", "with space", "a;drop"])
def test_isolated_insert_refuses_an_invalid_savepoint_name(store, name):
    with store.transaction():
        with pytest.raises(ValueError, match="savepoint"):
            store.insert_isolated("SELECT 1", [], name)


def test_isolated_insert_adds_the_row_and_the_commit_keeps_it(store):
    with store.transaction():
        assert store.insert_isolated(INSERT, ["k_one", "first"], "sp_one") is True
        assert infra_db.meta_value("k_one") == "first"
    assert infra_db.meta_value("k_one") == "first"


def test_conflicting_insert_returns_false_and_leaves_the_first_row(store):
    with store.transaction():
        assert store.insert_isolated(INSERT, ["k_dup", "first"], "sp_one") is True
        assert store.insert_isolated(INSERT, ["k_dup", "second"], "sp_two") is False
        assert infra_db.meta_value("k_dup") == "first"
    assert infra_db.meta_value("k_dup") == "first"


def test_conflict_keeps_earlier_writes_and_the_transaction_stays_usable(store):
    with store.transaction():
        user = seed.users.create_user()
        assert store.insert_isolated(INSERT, ["k_a", "a"], "sp_a") is True
        assert store.insert_isolated(INSERT, ["k_a", "again"], "sp_a") is False
        assert store.insert_isolated(INSERT, ["k_b", "b"], "sp_b") is True
    assert infra_db.meta_value("k_a") == "a"
    assert infra_db.meta_value("k_b") == "b"
    assert user_repository.get_by_id(user["user_id"]) is not None


def test_outer_rollback_removes_an_isolated_insert_that_succeeded(store):
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            assert store.insert_isolated(INSERT, ["k_gone", "x"], "sp_one") is True
            raise RuntimeError("abort")
    assert infra_db.meta_value("k_gone") is None


def test_error_that_is_not_a_conflict_is_raised_and_earlier_writes_stay(store):
    with store.transaction():
        assert store.insert_isolated(INSERT, ["k_before", "kept"], "sp_one") is True
        with pytest.raises(Exception) as failed:
            store.insert_isolated(INSERT, ["k_null", None], "sp_two")
        assert connection.is_unique_violation(failed.value) is False
        assert store.insert_isolated(INSERT, ["k_after", "usable"], "sp_three") is True
    assert infra_db.meta_value("k_before") == "kept"
    assert infra_db.meta_value("k_after") == "usable"
    assert infra_db.meta_value("k_null") is None
