"""Personal local API: a user's own API connection that this server calls, for its owner and public addresses only."""
import urllib.error

import pytest

from flowgate.account.settings.ai import service as ai_settings
from flowgate.ai.invoke.engine import runtime as rt
from flowgate.ai.invoke.engine.providers import api as provider_api, personal_api
from flowgate.ai.providers import endpoint_guard
from flowgate.interaction.chat.session import backends
from testkit import seed
from testkit.seed import ai_providers as provider_seed

MINE = "/api/v1/me/ai-providers"
PUBLIC = "93.184.216.34"
KEY = "k-owner-0001"


def my_api(**fields):
    return {"name": "Mine", "exec_type": "api", "exec_location": "local", "kind": "custom", "api_model": "m",
            "api_base_url": "https://api.example.test/v1", "api_key": KEY, **fields}


@pytest.fixture
def owner(project):
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def owner_client(api_client, owner):
    return api_client(owner)


@pytest.fixture
def saved(owner_client, endpoint_lookup):
    """The owner's saved local API connection (as its view), the address resolving to a public host."""
    endpoint_lookup.resolves("api.example.test", PUBLIC)
    response = owner_client.put(MINE, json={"providers": [my_api()]})
    assert response.status_code == 200, response.json()
    return response.json()["providers"][0]


def refused(client, provider):
    response = client.put(MINE, json={"providers": [provider]})
    assert response.status_code == 422
    return response.json()["detail"]


def test_a_local_api_of_a_public_address_is_saved_and_its_key_is_never_echoed(saved):
    assert saved["exec_location"] == "local" and saved["api_key_set"] is True
    assert KEY not in str(saved)


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434/v1", "http://localhost:8000/v1", "http://192.168.0.3/v1",
                                 "http://169.254.169.254/latest"])
def test_a_local_api_of_an_internal_address_is_refused_and_nothing_is_saved(owner_client, endpoint_lookup, url):
    detail = refused(owner_client, my_api(api_base_url=url))

    assert detail["code"] == "validation_failed"
    assert detail["errors"] == [{"index": 0, "field": "api_base_url", "reason": endpoint_guard.REASON_PRIVATE}]
    assert owner_client.get(MINE).json()["providers"] == []


def test_a_name_with_an_internal_address_among_its_answers_is_refused_on_save(owner_client, endpoint_lookup):
    endpoint_lookup.resolves("inside.example.test", PUBLIC, "10.0.0.5")

    detail = refused(owner_client, my_api(api_base_url="https://inside.example.test/v1"))

    assert detail["errors"][0]["reason"] == "private_address"


def test_a_cli_connection_needs_no_address_check(owner_client, endpoint_lookup):
    cli = {"name": "My CLI", "exec_type": "cli", "exec_location": "local", "kind": "custom", "cli_command": "tool -p -"}

    response = owner_client.put(MINE, json={"providers": [cli]})

    assert response.status_code == 200 and endpoint_lookup.lookups == []


def test_an_unchanged_address_is_not_looked_up_again_and_a_changed_one_is(owner_client, endpoint_lookup, saved):
    endpoint_lookup.resolves("other.example.test", PUBLIC)
    same = {**my_api(), "id": saved["id"], "api_key": None}

    assert owner_client.put(MINE, json={"providers": [same]}).status_code == 200
    assert endpoint_lookup.lookups == ["api.example.test"]
    moved = {**same, "api_base_url": "https://other.example.test/v1"}
    assert owner_client.put(MINE, json={"providers": [moved]}).status_code == 200
    assert endpoint_lookup.lookups == ["api.example.test", "other.example.test"]


@pytest.mark.parametrize("row, runnable", [
    ({}, True), ({"exec_location": None}, True), ({"enabled": 0}, False), ({"exec_type": "cli"}, False),
    ({"exec_type": "cli", "exec_location": "remote", "target_agent_id": "agt"}, True),
    ({"exec_type": "cli", "exec_location": "remote"}, False), ({"owner_scope": "system"}, False)])
def test_a_personal_local_api_runs_and_a_personal_local_cli_still_does_not(row, runnable):
    base = {"owner_scope": "user", "enabled": 1, "exec_type": "api", "exec_location": "local", "target_agent_id": None}

    assert ai_settings.is_personal_runnable({**base, **row}) is runnable


def test_the_owner_is_offered_the_local_api_and_nobody_else_is(saved, owner_client, project, api_client, viewer):
    cli = {"name": "My CLI", "exec_type": "cli", "exec_location": "local", "kind": "custom", "cli_command": "tool -p -"}
    owner_client.put(MINE, json={"providers": [my_api(id=saved["id"], api_key=None), cli]})
    path = f"/api/v1/ai-invoke/providers?project={project['project_id']}"

    mine = owner_client.get(path).json()["providers"]
    theirs = api_client(viewer).get(path).json()["providers"]

    assert [(row["name"], row["owner"]) for row in mine] == [("Mine", "user")]
    assert theirs == []


def test_only_an_api_row_of_a_user_is_a_personal_local_api(store, saved):
    system_api = provider_seed.register_api_provider(name="System API")

    assert personal_api.is_personal_local_api(saved) is True
    assert personal_api.is_personal_local_api({**saved, "exec_location": "remote"}) is False
    assert personal_api.is_personal_local_api({**saved, "exec_type": "cli"}) is False
    assert personal_api.is_personal_local_api(system_api) is False


def test_the_precheck_lets_only_the_owner_run_it_toward_a_public_address(owner, saved, endpoint_lookup):
    run = {"run_id": "run_1", "issued_to": owner["user_id"]}

    assert personal_api.precheck(saved, run) is None
    assert personal_api.precheck(saved, {**run, "issued_to": "usr_other"}) == (
        "spawn_failed", personal_api.REQUESTER_NOT_OWNER)
    assert personal_api.precheck({**saved, "api_base_url": "http://169.254.169.254/latest"}, run) == (
        "spawn_failed", endpoint_guard.CODE_BLOCKED)
    endpoint_lookup.resolves("api.example.test", "10.0.0.5")
    assert personal_api.precheck(saved, run) == ("spawn_failed", endpoint_guard.CODE_BLOCKED)


def test_the_key_is_read_as_the_row_of_its_owner_and_a_system_connection_has_none_here(saved):
    assert personal_api.provider_secret(saved) == KEY
    assert personal_api.provider_secret(provider_seed.register_api_provider(name="System API")) is None


def test_a_run_less_prompt_goes_over_the_guarded_wire_with_the_owners_key(saved, connection_transport):
    connection_transport.answers("fine")

    outcome = personal_api.complete_prompt(saved, "hi", timeout=5, max_tokens=10)

    call = connection_transport.calls[0]
    assert outcome.kind == rt.PROBE_OK and outcome.text == "fine"
    assert (call["transport"], call["credential"], call["prompt"]) == ("api", KEY, "hi")
    assert call["post"] is provider_api.public_http_post and call["base_url"] == "https://api.example.test/v1"


def test_the_wire_refuses_an_address_that_now_resolves_inward_before_sending(endpoint_lookup):
    endpoint_lookup.resolves("lan.example.test", "192.168.1.20")

    with pytest.raises(urllib.error.URLError) as caught:
        provider_api.public_http_post("https://lan.example.test/v1/chat/completions",
                                      {"Authorization": "Bearer k"}, {"m": 1}, 5)

    assert provider_api.is_blocked_address_error(caught.value)
    assert "Bearer" not in str(caught.value) and "192.168" not in str(caught.value)


def test_a_probe_over_the_guarded_wire_names_a_refused_address(endpoint_lookup):
    endpoint_lookup.resolves("lan.example.test", "10.9.8.7")

    outcome = provider_api.probe_api_completion(
        kind="openai", base_url="https://lan.example.test/v1", model="m", credential="k", prompt="hi", timeout=5,
        handle=rt.ProbeHandle(), post=provider_api.public_http_post)

    assert (outcome.kind, outcome.detail) == (rt.PROBE_LAUNCH_FAILED, endpoint_guard.CODE_BLOCKED)


def test_the_check_of_my_local_api_sends_one_prompt_with_my_key(owner_client, saved, connection_transport):
    connection_transport.answers("fine")

    result = owner_client.post(f"{MINE}/{saved['id']}/test-provider").json()

    assert result["status"] == "ok" and result["exec_location"] == "local" and result["kind"] == "custom"
    assert KEY not in str(result) and connection_transport.calls[0]["credential"] == KEY


def test_the_check_words_an_address_that_turned_inward_and_sends_nothing(owner_client, saved, endpoint_lookup):
    endpoint_lookup.resolves("api.example.test", "10.9.8.7")

    result = owner_client.post(f"{MINE}/{saved['id']}/test-provider").json()

    assert (result["status"], result["reason"], result["exec_location"]) == (
        "api_failed", "api_base_url_blocked", "local")
    assert "10.9.8.7" not in str(result)


def test_the_check_of_a_connection_without_a_key_is_skipped(owner_client, endpoint_lookup, connection_transport):
    endpoint_lookup.resolves("api.example.test", PUBLIC)
    keyless = owner_client.put(MINE, json={"providers": [my_api(api_key=None)]}).json()["providers"][0]

    result = owner_client.post(f"{MINE}/{keyless['id']}/test-provider").json()

    assert (result["status"], result["reason"]) == ("skipped", "api_key_not_set") and not connection_transport.calls


def test_the_check_never_tries_another_users_connection_or_a_system_one(owner_client, api_client, saved,
                                                                         connection_transport):
    other = seed.users.create_user()
    theirs = api_client(other).put(MINE, json={"providers": [my_api(name="Theirs")]}).json()["providers"][0]
    system_api = provider_seed.register_api_provider(name="System API")

    for foreign in (theirs["id"], system_api["id"], "prv_unknown"):
        result = owner_client.post(f"{MINE}/{foreign}/test-provider").json()
        assert (result["status"], result["reason"]) == ("skipped", "provider_unavailable")

    assert not connection_transport.calls


def test_the_chat_title_of_my_local_api_goes_through_the_personal_path(project, owner, saved, connection_transport):
    connection_transport.answers("Billing title")

    answer = backends.complete_naming(project["project_id"], saved["id"], "name this chat", owner["user_id"],
                                      timeout=5, max_tokens=10)

    call = connection_transport.calls[0]
    assert answer == ("Billing title", None)
    assert call["post"] is provider_api.public_http_post and call["credential"] == KEY
