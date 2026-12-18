"""A card AI start with no request keeps the origin its person last used, also after a server restart."""
from types import SimpleNamespace

import pytest

from flowgate.flow.graph.engine.nodes import operator_base


def request_from(origin):
    return SimpleNamespace(base_url=f"{origin}/")


@pytest.fixture
def store(client):
    operator_base.use_store_in_tests(True)
    operator_base._reset_for_tests()
    yield
    operator_base.use_store_in_tests(False)
    operator_base._reset_for_tests()


def test_the_remembered_origin_survives_a_restart(store):
    operator_base.remember("u-restart", request_from("https://flowgate.example"))
    expected = operator_base.base_of_request(request_from("https://flowgate.example"))

    operator_base._reset_for_tests()                                  # a restart forgets the memory

    assert operator_base.remembered("u-restart") == expected
    assert operator_base.resolve("u-restart") == expected


def test_a_loopback_request_does_not_replace_the_kept_origin(store):
    operator_base.remember("u-loop", request_from("https://flowgate.example"))
    operator_base.remember("u-loop", request_from("http://127.0.0.1:8092"))
    operator_base._reset_for_tests()

    assert operator_base.remembered("u-loop") == operator_base.base_of_request(request_from("https://flowgate.example"))


def test_a_newer_origin_replaces_the_stored_one(store):
    operator_base.remember("u-move", request_from("https://old.example"))
    operator_base.remember("u-move", request_from("https://new.example"))
    operator_base._reset_for_tests()

    assert operator_base.remembered("u-move") == operator_base.base_of_request(request_from("https://new.example"))


def test_without_any_origin_it_stays_loopback(store):
    assert operator_base.remembered("u-none") is None
    assert operator_base.resolve("u-none") == operator_base.loopback_base()


def test_the_kept_origin_is_not_listed_as_a_setting(store, client):
    operator_base.remember("u-list", request_from("https://flowgate.example"))

    keys = {row["setting_key"] for row in client.get("/api/v1/system/settings").json()["settings"]}

    assert not any(key.startswith(operator_base.SEEN_KEY_PREFIX) for key in keys)


def test_any_signed_in_console_request_remembers_the_origin(store, client):
    operator_base._reset_for_tests()

    response = client.get("/api/v1/system/settings", headers={"host": "flowgate.example"})

    assert response.status_code == 200
    assert any(base.startswith("http://flowgate.example/") for base in operator_base._by_user.values())
