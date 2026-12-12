"""POST /ai-evaluations/batch and a user's own AI as target: each target's admission, the judge's owner and the
owner's own start."""
import pytest

from testkit import seed
from testkit.fakes.ai_providers import endpoint_lookup  # noqa: F401  (fixture)
from testkit.seed import ai_evaluation as evaluation_seed

EVALUATIONS = "/api/v1/ai-evaluations"
MINE = "/api/v1/me/ai-providers"
PUBLIC = "93.184.216.34"


def own_api(user_client, name):
    """Save ``name`` as the signed-in user's own local API connection with a key; returns its view."""
    row = {"name": name, "exec_type": "api", "exec_location": "local", "kind": "custom", "api_model": "m",
           "api_base_url": "https://api.example.test/v1", "api_key": "k-own-0001"}
    response = user_client.put(MINE, json={"providers": [row]})
    assert response.status_code == 200, response.json()
    return response.json()["providers"][0]


@pytest.fixture
def owner_client(api_client, worker_user):
    return api_client(worker_user)


@pytest.fixture
def mine(owner_client, endpoint_lookup):  # noqa: F811
    endpoint_lookup.resolves("api.example.test", PUBLIC)
    return own_api(owner_client, "Mine")


@pytest.fixture
def theirs(api_client, endpoint_lookup):  # noqa: F811
    endpoint_lookup.resolves("api.example.test", PUBLIC)
    return own_api(api_client(seed.users.create_user()), "Theirs")


def error_code(response):
    return response.json()["error"]["code"]


def test_batch_starts_my_ai_and_reports_each_refused_target(owner_client, evaluation_run, target, judge, mine,
                                                             theirs):
    kata = evaluation_seed.create_set("Batch kata")

    response = owner_client.post("/api/v1/ai-evaluations/batch", json={
        "target_provider_ids": [target["id"], mine["id"], theirs["id"]], "judge_provider_id": judge["id"],
        "evaluation_set_id": kata["set_id"], "locale": "ko"})
    evaluation_run.join()

    assert response.status_code == 202
    body = response.json()
    assert [(item["target"]["provider_id"], item["evaluation_set"]["set_id"], item["can_cancel"])
            for item in body["started"]] == [(mine["id"], kata["set_id"], True)]
    assert body["failed"] == [{"target_provider_id": target["id"], "code": "forbidden"},
                              {"target_provider_id": theirs["id"], "code": "evaluation_provider_not_owned"}]
    assert "Korean" in evaluation_run.transport.prompts[0]


def test_batch_of_an_administrator_starts_every_system_target(client, evaluation_run, target, judge):
    second = seed.providers.register_provider(name="Second AI")
    kata = evaluation_seed.create_set("Shared kata")

    response = client.post("/api/v1/ai-evaluations/batch", json={
        "target_provider_ids": [target["id"], second["id"], target["id"]], "judge_provider_id": judge["id"],
        "evaluation_set_id": kata["set_id"]})
    evaluation_run.join()

    assert response.status_code == 202
    body = response.json()
    assert [item["target"]["provider_id"] for item in body["started"]] == [target["id"], second["id"]]
    assert body["failed"] == []


def test_batch_with_another_users_ai_as_judge_is_refused_and_starts_nothing(owner_client, evaluation_run, mine,
                                                                            theirs):
    response = owner_client.post("/api/v1/ai-evaluations/batch", json={
        "target_provider_ids": [mine["id"]], "judge_provider_id": theirs["id"]})

    assert response.status_code == 403 and error_code(response) == "evaluation_provider_not_owned"
    assert owner_client.get(EVALUATIONS).json()["items"] == []
    assert evaluation_run.transport.calls == []


def test_batch_of_several_targets_without_a_set_is_refused(client, evaluation_run, target, judge):
    second = seed.providers.register_provider(name="Second AI")

    response = client.post("/api/v1/ai-evaluations/batch", json={
        "target_provider_ids": [target["id"], second["id"]], "judge_provider_id": judge["id"]})

    assert response.status_code == 422 and error_code(response) == "evaluation_set_required"
    assert evaluation_run.transport.calls == []


@pytest.mark.parametrize("body", [
    {"target_provider_ids": [], "judge_provider_id": "j"},
    {"target_provider_ids": ["a"]},
    {"target_provider_ids": ["a"], "judge_provider_id": "j", "owner": "me"},
])
def test_batch_with_a_malformed_body_is_refused(client, body):
    response = client.post("/api/v1/ai-evaluations/batch", json=body)

    assert response.status_code == 422


def test_owner_starts_an_evaluation_of_own_ai_without_system_settings_permission(owner_client, evaluation_run,
                                                                                 judge, mine):
    response = owner_client.post(EVALUATIONS, json={"target_provider_id": mine["id"],
                                                    "judge_provider_id": judge["id"]})
    evaluation_run.join()

    assert response.status_code == 202
    assert response.json()["target"]["provider_id"] == mine["id"] and response.json()["can_cancel"] is True
    assert [item["evaluation_id"] for item in owner_client.get(EVALUATIONS).json()["items"]] == [
        response.json()["evaluation_id"]]


@pytest.mark.parametrize("pair, code", [
    (("system", "mine"), "forbidden"),
    (("mine", "theirs"), "evaluation_provider_not_owned"),
    (("theirs", "system"), "evaluation_provider_not_owned"),
])
def test_owner_start_outside_own_ai_is_refused(owner_client, evaluation_run, judge, mine, theirs, pair, code):
    ids = {"system": judge["id"], "mine": mine["id"], "theirs": theirs["id"]}

    response = owner_client.post(EVALUATIONS, json={"target_provider_id": ids[pair[0]],
                                                    "judge_provider_id": ids[pair[1]]})

    assert response.status_code == 403 and error_code(response) == code
    assert evaluation_run.transport.calls == []
