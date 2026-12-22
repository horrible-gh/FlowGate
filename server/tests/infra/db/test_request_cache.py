import pytest

from flowgate.flow.graph.canvas.flow_guard import with_read_snapshot
from flowgate.infra.db import request_cache

CACHE_ENV = "FLOWGATE_REQUEST_CACHE"


@pytest.fixture
def cache_on(store, monkeypatch):
    monkeypatch.setenv(CACHE_ENV, "1")
    return store


@pytest.fixture
def cache_off(store, monkeypatch):
    monkeypatch.setenv(CACHE_ENV, "0")
    return store


def test_cache_is_off_by_default_in_a_test_run(store, monkeypatch):
    monkeypatch.delenv(CACHE_ENV, raising=False)
    assert request_cache.enabled() is False


@pytest.mark.parametrize("value, expected", [("1", True), ("true", True), ("0", False), ("false", False)])
def test_setting_forces_the_cache_either_way(store, monkeypatch, value, expected):
    monkeypatch.setenv(CACHE_ENV, value)
    assert request_cache.enabled() is expected


def test_outside_a_scope_nothing_is_cached(cache_on):
    assert request_cache.current() is None
    request_cache.store("SELECT 1", [], {"a": 1}, False)
    assert request_cache.is_miss(request_cache.lookup("SELECT 1", [], False))


def test_repeated_read_in_a_scope_is_served_from_the_cache(cache_on):
    with request_cache.request_scope("t") as scope:
        assert cache_on.table_exists("users") is True
        assert cache_on.table_exists("users") is True
    assert (scope.queries, scope.hits, scope.reads) == (1, 1, 2)


def test_write_in_a_scope_empties_the_cache(cache_on):
    with request_cache.request_scope("t") as scope:
        cache_on.table_exists("users")
        cache_on.update_cas("users", "no-such-user", "user_id", "username", "nobody", {"email": "x@example.test"})
        cache_on.table_exists("users")
    assert (scope.queries, scope.hits, scope.writes) == (2, 0, 1)


def test_repeated_list_read_is_served_from_the_cache_as_equal_rows(cache_on, items):
    items.add(1, "one")
    with request_cache.request_scope("t") as scope:
        assert items.rows("SELECT id, name FROM fgt_items") == [{"id": 1, "name": "one"}]
        assert items.rows("SELECT id, name FROM fgt_items") == [{"id": 1, "name": "one"}]
    assert (scope.queries, scope.hits, scope.writes) == (1, 1, 0)


def test_counted_write_empties_the_cache_and_is_one_write(cache_on, items):
    with request_cache.request_scope("t") as scope:
        assert items.names() == []
        assert items.add_counted((1, "one")) == 1
        assert items.names() == ["one"]
    assert (scope.queries, scope.hits, scope.writes) == (2, 0, 1)


def test_opening_a_transaction_is_not_counted_and_each_savepoint_statement_is(cache_on, items):
    with request_cache.request_scope("t") as scope:
        with cache_on.transaction():
            pass
        assert (scope.queries, scope.writes) == (0, 0)
        with cache_on.transaction():
            assert items.add_isolated(1, "one") is True
    assert (scope.queries, scope.writes) == (0, 3)


def test_first_statement_of_a_read_snapshot_counts_as_a_write(cache_on, items):
    with request_cache.request_scope("t") as scope:
        assert with_read_snapshot(items.names) == []
    assert (scope.queries, scope.hits, scope.writes) == (1, 0, 1)


def test_refresh_reads_again_without_counting_a_write(cache_on):
    with request_cache.request_scope("long-poll") as scope:
        assert cache_on.table_exists("users") is True
        request_cache.refresh()
        assert cache_on.table_exists("users") is True
    assert (scope.queries, scope.hits, scope.writes) == (2, 0, 0)


def test_reads_in_a_transaction_are_not_cached(cache_on):
    with request_cache.request_scope("t") as scope:
        with cache_on.transaction():
            cache_on.table_exists("users")
            cache_on.table_exists("users")
    assert (scope.queries, scope.hits, scope.uncacheable) == (2, 0, 2)


def test_disabled_cache_still_counts_the_queries(cache_off):
    with request_cache.request_scope("t") as scope:
        cache_off.table_exists("users")
        cache_off.table_exists("users")
    assert (scope.queries, scope.hits, scope.uncacheable) == (2, 0, 2)


def test_nested_scope_joins_the_outer_one(cache_on):
    with request_cache.request_scope("outer") as outer:
        with request_cache.request_scope("inner") as inner:
            assert inner is outer
            assert request_cache.current() is outer
    assert request_cache.current() is None


def test_cached_value_is_copied_in_and_out(cache_on):
    with request_cache.request_scope("t"):
        value = {"items": [1]}
        request_cache.store("SELECT 2", [], value, False)
        value["items"].append(2)
        first = request_cache.lookup("SELECT 2", [], False)
        first["items"].append(3)
        assert request_cache.lookup("SELECT 2", [], False) == {"items": [1]}


def test_oversized_key_is_not_cached(cache_on):
    with request_cache.request_scope("t") as scope:
        request_cache.store("SELECT " + "x" * 5000, [], 1, False)
        assert request_cache.is_miss(request_cache.lookup("SELECT " + "x" * 5000, [], False))
    assert scope.uncacheable == 1


def test_summary_names_the_counters(cache_on):
    with request_cache.request_scope("list") as scope:
        cache_on.table_exists("users")
    assert scope.summary() == "list reads=1 db=1 cached=0 skipped=0 writes=0"
