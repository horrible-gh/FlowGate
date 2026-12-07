import pytest

from flowgate.infra.db import meta_cache
from flowgate.shared.ttl_cache import MISS

TTL_ENV = "FLOWGATE_META_CACHE_TTL"


@pytest.fixture(autouse=True)
def clean_caches():
    meta_cache.clear_all()
    yield
    meta_cache.clear_all()


def test_cache_is_off_in_a_test_run_without_a_setting(monkeypatch):
    monkeypatch.delenv(TTL_ENV, raising=False)
    meta_cache.project_cache().set("p1", {"project_id": "p1"})
    assert meta_cache.project_cache().get("p1") is MISS


def test_ttl_setting_turns_the_cache_on(monkeypatch):
    monkeypatch.setenv(TTL_ENV, "60")
    meta_cache.project_cache().set("p1", {"project_id": "p1"})
    meta_cache.git_config_cache().set("p1", {"remote": "x"})
    assert meta_cache.project_cache().get("p1") == {"project_id": "p1"}
    assert meta_cache.git_config_cache().get("p1") == {"remote": "x"}


@pytest.mark.parametrize("value", ["0", "-5"])
def test_zero_or_negative_ttl_disables_the_cache(monkeypatch, value):
    monkeypatch.setenv(TTL_ENV, value)
    meta_cache.project_cache().set("p1", 1)
    assert meta_cache.project_cache().get("p1") is MISS


def test_unparsable_ttl_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv(TTL_ENV, "soon")
    meta_cache.project_cache().set("p1", 1)
    assert meta_cache.project_cache().get("p1") == 1


def test_invalidate_project_drops_only_that_project(monkeypatch):
    monkeypatch.setenv(TTL_ENV, "60")
    cache = meta_cache.project_cache()
    cache.set("p1", 1)
    cache.set("p2", 2)
    meta_cache.invalidate_project("p1")
    assert cache.get("p1") is MISS and cache.get("p2") == 2


def test_invalidate_git_config_does_not_touch_projects(monkeypatch):
    monkeypatch.setenv(TTL_ENV, "60")
    meta_cache.project_cache().set("p1", 1)
    meta_cache.git_config_cache().set("p1", 2)
    meta_cache.invalidate_git_config("p1")
    assert meta_cache.git_config_cache().get("p1") is MISS
    assert meta_cache.project_cache().get("p1") == 1


def test_clear_all_empties_both_caches(monkeypatch):
    monkeypatch.setenv(TTL_ENV, "60")
    meta_cache.project_cache().set("p1", 1)
    meta_cache.git_config_cache().set("p1", 2)
    meta_cache.clear_all()
    assert meta_cache.project_cache().get("p1") is MISS
    assert meta_cache.git_config_cache().get("p1") is MISS
