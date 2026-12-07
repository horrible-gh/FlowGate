import threading

import pytest

from flowgate.shared.ttl_cache import MISS, SingleFlight, TTLCache
from testkit import wait

LONG = lambda: 60.0  # noqa: E731


def test_set_value_is_read_back():
    cache = TTLCache(LONG)
    assert cache.get("k") is MISS
    assert cache.set("k", 1) == 1
    assert cache.get("k") == 1


def test_disabled_ttl_never_caches():
    cache = TTLCache(lambda: 0)
    cache.set("k", 1)
    assert cache.get("k") is MISS
    calls = []
    assert cache.get_or_load("k", lambda: calls.append(1) or "v") == "v"
    assert cache.get_or_load("k", lambda: calls.append(1) or "v") == "v"
    assert len(calls) == 2


def test_expired_entry_is_a_miss():
    cache = TTLCache(lambda: 0.05)
    cache.set("k", 1)
    wait.until(lambda: cache.get("k") is MISS, timeout=3)


def test_invalidate_drops_one_key_and_clear_drops_all():
    cache = TTLCache(LONG)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.invalidate("a")
    assert cache.get("a") is MISS and cache.get("b") == 2
    cache.clear()
    assert cache.get("b") is MISS


def test_get_or_load_runs_the_loader_once_while_cached():
    cache = TTLCache(LONG)
    calls = []

    def loader():
        calls.append(1)
        return "value"

    assert cache.get_or_load("k", loader) == "value"
    assert cache.get_or_load("k", loader) == "value"
    assert len(calls) == 1


def test_loader_error_propagates_and_is_not_cached():
    cache = TTLCache(LONG)

    def failing():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        cache.get_or_load("k", failing)
    assert cache.get("k") is MISS
    assert cache.get_or_load("k", lambda: "ok") == "ok"


def test_loader_reentering_the_same_key_does_not_deadlock():
    cache = TTLCache(LONG)

    def outer():
        return "outer+" + cache.get_or_load("k", lambda: "inner")

    assert cache.get_or_load("k", outer) in {"outer+inner", "inner"}


def test_concurrent_misses_share_one_load():
    cache = TTLCache(LONG)
    started, release = threading.Event(), threading.Event()
    calls, results = [], []

    def slow_loader():
        calls.append(1)
        started.set()
        assert release.wait(5)
        return "shared"

    leader = threading.Thread(target=lambda: results.append(cache.get_or_load("k", slow_loader)))
    leader.start()
    assert started.wait(5)
    follower = threading.Thread(target=lambda: results.append(cache.get_or_load("k", slow_loader)))
    follower.start()
    wait.never(lambda: len(results) > 0, duration=0.2, message="follower must wait for the leader")
    release.set()
    leader.join(5)
    follower.join(5)
    assert results == ["shared", "shared"]
    assert len(calls) == 1


def test_invalidation_during_a_load_keeps_the_stale_value_out_of_the_cache():
    cache = TTLCache(LONG)
    started, release = threading.Event(), threading.Event()
    results = []

    def slow_loader():
        started.set()
        assert release.wait(5)
        return "old"

    worker = threading.Thread(target=lambda: results.append(cache.get_or_load("k", slow_loader)))
    worker.start()
    assert started.wait(5)
    cache.invalidate("k")
    release.set()
    worker.join(5)
    assert results == ["old"]
    assert cache.get("k") is MISS


def test_failed_leader_does_not_fail_the_follower():
    cache = TTLCache(LONG)
    started, release = threading.Event(), threading.Event()
    outcome = {}

    def failing_loader():
        started.set()
        assert release.wait(5)
        raise RuntimeError("leader failed")

    def run_leader():
        try:
            cache.get_or_load("k", failing_loader)
        except RuntimeError as error:
            outcome["leader"] = str(error)

    leader = threading.Thread(target=run_leader)
    leader.start()
    assert started.wait(5)
    follower = threading.Thread(target=lambda: outcome.setdefault("follower", cache.get_or_load("k", lambda: "own")))
    follower.start()
    wait.never(lambda: "follower" in outcome, duration=0.2)
    release.set()
    leader.join(5)
    follower.join(5)
    assert outcome == {"leader": "leader failed", "follower": "own"}


def test_single_flight_runs_the_function_and_allows_reentry():
    flight = SingleFlight()
    seen = []
    flight.do("k", lambda: (seen.append("outer"), flight.do("k", lambda: seen.append("inner"))))
    assert seen == ["outer", "inner"]


def test_single_flight_follower_waits_without_running_the_function():
    flight = SingleFlight()
    started, release = threading.Event(), threading.Event()
    calls, finished = [], []

    def slow():
        calls.append("leader")
        started.set()
        assert release.wait(5)

    leader = threading.Thread(target=lambda: flight.do("k", slow))
    leader.start()
    assert started.wait(5)
    follower = threading.Thread(target=lambda: (flight.do("k", lambda: calls.append("follower")), finished.append(1)))
    follower.start()
    wait.never(lambda: finished, duration=0.2)
    release.set()
    leader.join(5)
    follower.join(5)
    assert calls == ["leader"] and finished == [1]
