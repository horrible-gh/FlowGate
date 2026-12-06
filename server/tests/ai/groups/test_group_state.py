"""Team ON/OFF and the default team (one per owner), and the evaluation scores shown on members."""
import pytest

from flowgate.ai.evaluation import service as evaluation_service
from flowgate.ai.groups import service
from testkit.seed import ai_evaluation as evaluation_seed
from testkit.seed import ai_groups as groups_seed


def state_of(client, group, **fields):
    return client.put(f"/api/v1/ai-groups/{group['ai_group_id']}/state", json=fields)


def code_of(response):
    return response.status_code, response.json()["error"]["code"]


def test_new_team_is_on_and_not_the_default(client, group):
    body = client.get(f"/api/v1/ai-groups/{group['ai_group_id']}").json()

    assert (body["enabled"], body["is_default"]) == (True, False)


def test_team_becomes_the_default(client, group):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}/state", json={"is_default": True})

    assert response.status_code == 200
    assert (response.json()["enabled"], response.json()["is_default"]) == (True, True)


def test_a_new_default_takes_the_flag_from_the_old_one(client, group):
    other = groups_seed.create_group(name="Second team")
    assert state_of(client, group, is_default=True).status_code == 200

    state_of(client, other, is_default=True)
    listed = {item["name"]: item["is_default"] for item in client.get("/api/v1/ai-groups").json()["items"]}

    assert listed == {"Core team": False, "Second team": True}


def test_default_flag_is_removed_explicitly(client, group):
    state_of(client, group, is_default=True)

    response = state_of(client, group, is_default=False)

    assert response.status_code == 200 and response.json()["is_default"] is False


def test_turning_a_default_team_off_drops_its_default_flag_for_good(client, group):
    state_of(client, group, is_default=True)

    off = state_of(client, group, enabled=False)
    on = state_of(client, group, enabled=True)

    assert (off.json()["enabled"], off.json()["is_default"]) == (False, False)
    assert (on.json()["enabled"], on.json()["is_default"]) == (True, False)


def test_state_request_without_a_value_changes_nothing(client, group):
    state_of(client, group, is_default=True)

    unchanged = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}/state", json={})
    nulls = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}/state", json={"enabled": None, "is_default": None})

    assert unchanged.status_code == 200 and nulls.status_code == 200
    assert (nulls.json()["enabled"], nulls.json()["is_default"]) == (True, True)


@pytest.mark.parametrize("fields", [{"enabled": False, "is_default": True}])
def test_team_cannot_be_turned_off_and_made_the_default_at_once(client, group, fields):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}/state", json=fields)

    assert code_of(response) == (422, "ai_group_default_disabled")
    assert client.get(f"/api/v1/ai-groups/{group['ai_group_id']}").json()["enabled"] is True


def test_team_that_is_off_cannot_become_the_default(client, group):
    state_of(client, group, enabled=False)

    response = state_of(client, group, is_default=True)

    assert code_of(response) == (422, "ai_group_default_disabled")


def test_state_with_an_unknown_field_is_refused(client, group):
    response = state_of(client, group, enabled=True, name="x")

    assert response.status_code == 422


def test_team_that_is_off_cannot_start_a_run_and_a_team_that_is_on_again_can(client, group, admin_user):
    state_of(client, group, enabled=False)

    with pytest.raises(service.AIGroupError) as refused:
        service.validate_start(group["ai_group_id"], admin_user["user_id"])
    state_of(client, group, enabled=True)
    service.validate_start(group["ai_group_id"], admin_user["user_id"])

    assert (refused.value.code, refused.value.status) == ("ai_group_disabled", 409)


def test_every_owner_has_their_own_default_and_a_user_without_one_gets_the_administrators(
        client, api_client, alice, bob, group):
    own = groups_seed.create_group(alice, name="Alice's team")
    state_of(client, group, is_default=True)

    before = api_client(alice).get("/api/v1/ai-groups").json()["items"]
    assert state_of(api_client(alice), own, is_default=True).status_code == 200
    after = api_client(alice).get("/api/v1/ai-groups").json()["items"]
    bobs = api_client(bob).get("/api/v1/ai-groups").json()["items"]
    admins = client.get("/api/v1/ai-groups").json()["items"]

    assert {item["name"]: item["is_default"] for item in before} == {"Core team": True, "Alice's team": False}
    assert {item["name"]: item["is_default"] for item in after} == {"Core team": False, "Alice's team": True}
    assert {item["name"]: item["is_default"] for item in bobs} == {"Core team": True}
    assert {item["name"]: item["is_default"] for item in admins} == {"Core team": True}


def test_member_shows_its_latest_evaluation_and_the_fit_for_its_roles(client, group, system_ai, second_ai):
    gid = group["ai_group_id"]
    member = next(m["member_id"] for m in groups_seed.add_member(group, system_ai)["members"])
    narrow = client.post(f"/api/v1/ai-groups/{gid}/roles", json={
        "name": "Thinker", "criteria": ["reasoning", "execution"]}).json()["roles"][0]["role_id"]
    broad = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Generalist"}).json()["roles"][1]["role_id"]
    client.put(f"/api/v1/ai-groups/{gid}/members/{member}/roles", json={"role_ids": [narrow, broad]})
    scores = {"instruction_understanding": 50, "task_decomposition": 50, "reasoning": 90, "execution": 70,
              "verification": 50, "reporting": 50}
    evaluation = evaluation_seed.create_evaluation(system_ai, second_ai, total_score=60, criterion_score=scores)

    shown = client.get(f"/api/v1/ai-groups/{gid}").json()["members"][0]

    assert shown["latest_evaluation"]["evaluation_id"] == evaluation["evaluation_id"]
    assert shown["latest_evaluation"]["total_score"] == 60
    assert shown["fit_score"] == 70


def test_member_without_roles_has_an_evaluation_but_no_fit_and_a_human_score_replaces_the_total(
        client, group, system_ai, second_ai):
    groups_seed.add_member(group, system_ai)
    evaluation = evaluation_seed.create_evaluation(system_ai, second_ai, total_score=60)
    evaluation_service.human_review(evaluation["evaluation_id"], 88, None, None)

    shown = client.get(f"/api/v1/ai-groups/{group['ai_group_id']}").json()["members"][0]

    assert shown["latest_evaluation"]["total_score"] == 88 and shown["fit_score"] is None
