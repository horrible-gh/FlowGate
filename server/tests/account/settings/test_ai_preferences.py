"""GET/PATCH /api/v1/me/ai-preferences: the user's title AI and repeat limit."""
import pytest

from testkit import seed


def own_api(name="Own API", **extra):
    """A personal API connection that this server may call: a public address, no key."""
    return {"name": name, "exec_type": "api", "kind": "custom", "api_model": "m",
            "api_base_url": "https://8.8.8.8/v1", **extra}


def set_system_limit(client, value):
    response = client.patch("/api/v1/system/settings", json={"updates": {"ai_repeat_count_max": value}})
    assert response.status_code == 200, response.text


def test_a_new_user_reads_the_defaults(user_client):
    response = user_client.get("/api/v1/me/ai-preferences")

    body = response.json()
    assert response.status_code == 200
    assert body["title_provider"] == "auto" and body["repeat_count_max"] is None
    assert isinstance(body["title_provider_effective"], str) and body["title_provider_effective"]
    assert body["repeat_count_max_effective"] == body["repeat_count_default"]
    assert 1 <= body["repeat_count_default"] <= 30
    assert (body["repeat_count_min"], body["repeat_count_hard_max"]) == (1, 30)


def test_preferences_require_signing_in(anon_client):
    assert anon_client.get("/api/v1/me/ai-preferences").status_code == 401
    assert anon_client.patch("/api/v1/me/ai-preferences", json={"title_provider": "off"}).status_code == 401


@pytest.mark.parametrize("value, effective", [("auto", None), ("off", "off"), ("executor", "executor")])
def test_the_built_in_title_choices_are_saved_and_read_back(user_client, value, effective):
    response = user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": value})

    assert response.status_code == 200 and response.json()["title_provider"] == value
    assert effective is None or response.json()["title_provider_effective"] == effective
    assert user_client.get("/api/v1/me/ai-preferences").json()["title_provider"] == value


@pytest.mark.parametrize("value", ["", " off", "no-such-ai", "disabled", 7, None, [], {}])
def test_an_unknown_title_provider_is_refused_and_the_saved_choice_stays(user_client, value):
    user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": "off"})

    response = user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": value})

    assert response.status_code == 422 and response.json() == {"code": "invalid_title_provider"}
    assert user_client.get("/api/v1/me/ai-preferences").json()["title_provider"] == "off"


def test_a_system_ai_can_be_the_title_provider_only_while_it_is_enabled(client, user_client):
    rows = [{"name": "Shared", "exec_type": "cli", "kind": "custom", "cli_command": "echo t"},
            {"name": "Off", "exec_type": "cli", "kind": "custom", "cli_command": "echo t", "enabled": False}]
    shared, off = client.put("/api/v1/system/ai-settings", json={"providers": rows}).json()["providers"]

    accepted = user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": shared["id"]})
    refused = user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": off["id"]})

    assert accepted.status_code == 200 and accepted.json()["title_provider"] == shared["id"]
    assert refused.status_code == 422 and refused.json() == {"code": "invalid_title_provider"}
    assert user_client.get("/api/v1/me/ai-preferences").json()["title_provider"] == shared["id"]


def test_only_a_runnable_ai_of_the_user_can_be_the_title_provider(user_client, api_client):
    stranger = api_client(seed.users.create_user())
    foreign = stranger.put("/api/v1/me/ai-providers", json={"providers": [own_api("Foreign")]}).json()["providers"][0]
    rows = [own_api("Mine"), own_api("Mine off", enabled=False),
            {"name": "Mine cli", "exec_type": "cli", "kind": "custom", "cli_command": "echo t"}]
    mine, off, local_cli = user_client.put("/api/v1/me/ai-providers", json={"providers": rows}).json()["providers"]

    refused = [user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": row["id"]}) for row in (foreign, off, local_cli)]
    accepted = user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": mine["id"]})

    assert all(r.status_code == 422 and r.json() == {"code": "invalid_title_provider"} for r in refused)
    assert accepted.status_code == 200 and accepted.json()["title_provider_effective"] == mine["id"]


def test_removing_my_own_ai_returns_my_title_choice_to_auto(user_client):
    mine = user_client.put("/api/v1/me/ai-providers", json={"providers": [own_api("Mine")]}).json()["providers"][0]
    user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": mine["id"], "repeat_count_max": 4})

    removed = user_client.put("/api/v1/me/ai-providers", json={"providers": []})

    body = user_client.get("/api/v1/me/ai-preferences").json()
    assert removed.status_code == 200
    assert body["title_provider"] == "auto" and body["repeat_count_max"] == 4


@pytest.mark.parametrize("value", [1, 12, 30])
def test_the_repeat_limit_accepts_its_range(user_client, value):
    response = user_client.patch("/api/v1/me/ai-preferences", json={"repeat_count_max": value})

    body = response.json()
    assert response.status_code == 200
    assert body["repeat_count_max"] == value and body["repeat_count_max_effective"] == value
    assert user_client.get("/api/v1/me/ai-preferences").json()["repeat_count_max"] == value


@pytest.mark.parametrize("value", [0, 31, -1, "5", True, 2.5, [], {}])
def test_a_repeat_limit_outside_the_range_is_refused_with_the_whole_patch(user_client, value):
    response = user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": "off", "repeat_count_max": value})

    assert response.status_code == 422
    assert response.json() == {"code": "repeat_count_out_of_range", "max": 30}
    body = user_client.get("/api/v1/me/ai-preferences").json()
    assert body["title_provider"] == "auto" and body["repeat_count_max"] is None


def test_a_null_repeat_limit_goes_back_to_the_system_default_and_keeps_the_title(user_client):
    user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": "executor", "repeat_count_max": 9})

    response = user_client.patch("/api/v1/me/ai-preferences", json={"repeat_count_max": None})

    body = response.json()
    assert response.status_code == 200
    assert body["repeat_count_max"] is None and body["repeat_count_max_effective"] == body["repeat_count_default"]
    assert body["title_provider"] == "executor"
    assert user_client.get("/api/v1/me/ai-preferences").json()["repeat_count_max"] is None


def test_the_system_default_is_what_a_user_without_a_choice_gets(client, user_client):
    set_system_limit(client, "7")

    body = user_client.get("/api/v1/me/ai-preferences").json()

    assert body["repeat_count_default"] == 7 and body["repeat_count_max_effective"] == 7


def test_my_limit_is_not_capped_by_the_system_default_and_null_restores_it(client, user_client):
    set_system_limit(client, "7")
    user_client.patch("/api/v1/me/ai-preferences", json={"repeat_count_max": 10})

    own = user_client.get("/api/v1/me/ai-preferences").json()
    restored = user_client.patch("/api/v1/me/ai-preferences", json={"repeat_count_max": None}).json()

    assert (own["repeat_count_max"], own["repeat_count_max_effective"], own["repeat_count_default"]) == (10, 10, 7)
    assert restored["repeat_count_max_effective"] == 7


def test_a_field_that_is_not_sent_keeps_its_value(user_client):
    user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": "off", "repeat_count_max": 4})

    body = user_client.patch("/api/v1/me/ai-preferences", json={"repeat_count_max": 5}).json()
    later = user_client.patch("/api/v1/me/ai-preferences", json={}).json()

    assert body["title_provider"] == "off" and body["repeat_count_max"] == 5
    assert later == body


def test_preferences_belong_to_the_user_who_saved_them(user_client, client):
    user_client.patch("/api/v1/me/ai-preferences", json={"title_provider": "off", "repeat_count_max": 2})

    other = client.get("/api/v1/me/ai-preferences").json()
    assert other["title_provider"] == "auto" and other["repeat_count_max"] is None
