"""GET /ai-evaluations/groups and who sees an evaluation of a user's own AI: its creator only, in the history, the
groups, the latest scores, the running count, the detail and the reply to an administrator's cancel."""
import pytest

from flowgate.ai.evaluation import service
from testkit import seed
from testkit.seed import ai_evaluation as evaluation_seed
from testkit.seed import ai_groups as groups_seed


@pytest.fixture
def alice(store):
    return seed.users.create_user()


@pytest.fixture
def bob(store):
    return seed.users.create_user()


@pytest.fixture
def alice_client(api_client, alice):
    return api_client(alice)


@pytest.fixture
def bob_client(api_client, bob):
    return api_client(bob)


@pytest.fixture
def alice_ai(alice):
    return groups_seed.create_personal_provider(alice, name="Alice AI")


@pytest.fixture
def world(client, alice_client, bob_client, clock, alice, bob, alice_ai, target, judge):
    """Two public evaluations by bob (one in the set "Sorting kata") and two by alice with her own AI (one running,
    as judge, in the set), created one minute apart.

    The clients sign in before the fake clock starts, so their sessions are not stamped in its past."""
    kata = evaluation_seed.create_set("Sorting kata")
    plan = {"public": (target, judge, "completed", bob, None),
            "own": (alice_ai, judge, "completed", alice, None),
            "own_judge": (target, alice_ai, "running", alice, kata),
            "in_set": (target, judge, "completed", bob, kata)}
    rows = {}
    for key, (tested, judging, stage, creator, in_set) in plan.items():
        clock.advance(minutes=1)
        rows[key] = evaluation_seed.create_evaluation(tested, judging, stage=stage, created_by=creator["user_id"],
                                                      evaluation_set=in_set)
    ids = {key: row["evaluation_id"] for key, row in rows.items()}
    return {"ids": ids, "set": kata}


def seen(client, viewer_id, providers):
    listed = client.get("/api/v1/ai-evaluations?limit=50").json()["items"]
    grouped = client.get("/api/v1/ai-evaluations/groups?limit=50").json()["items"]
    history = {item["evaluation_id"] for item in listed}
    groups = {item["evaluation_id"] for group in grouped for item in group["evaluations"]}
    latest = {item["evaluation_id"] for item in service.latest_by_target(providers, viewer_id).values()}
    return history, groups, latest, service.summary(viewer_id=viewer_id)["active"]


def test_own_ai_evaluations_are_seen_by_their_creator_only(client, alice_client, bob_client, admin_user, world, alice,
                                                          bob, alice_ai, target):
    ids, providers = world["ids"], [target["id"], alice_ai["id"]]
    public = {ids["public"], ids["in_set"]}
    every = public | {ids["own"], ids["own_judge"]}

    assert seen(bob_client, bob["user_id"], providers) == (public, public, {ids["in_set"]}, 0)
    assert seen(client, admin_user["user_id"], providers) == (public, public, {ids["in_set"]}, 0)
    assert seen(alice_client, alice["user_id"], providers) == (every, every, {ids["in_set"], ids["own"]}, 1)
    assert {item["evaluation_id"] for item in service.latest_by_target(providers).values()} == {ids["in_set"]}
    assert service.summary()["active"] == 0


def test_detail_of_an_own_ai_evaluation_is_not_found_for_anyone_but_its_creator(client, alice_client, bob_client,
                                                                                world):
    path = f"/api/v1/ai-evaluations/{world['ids']['own']}"

    assert alice_client.get(path).status_code == 200
    assert bob_client.get(path).status_code == 404
    assert client.get(path).status_code == 404


def test_groups_filter_by_target_and_set_name(alice_client, bob_client, world, target):
    ids, kata = world["ids"], world["set"]
    query = f"/api/v1/ai-evaluations/groups?target_provider_id={target['id']}&q=kata"

    def groups(viewer_client):
        response = viewer_client.get(query)
        assert response.status_code == 200
        return [(group["kind"], group["set"]["set_id"], group["title"],
                 {item["evaluation_id"] for item in group["evaluations"]}) for group in response.json()["items"]]

    assert groups(bob_client) == [("set", kata["set_id"], "Sorting kata", {ids["in_set"]})]
    assert groups(alice_client) == [("set", kata["set_id"], "Sorting kata", {ids["in_set"], ids["own_judge"]})]


def test_groups_list_a_set_with_its_evaluations_and_a_set_less_evaluation_on_its_own(client, world):
    ids, kata = world["ids"], world["set"]

    first = client.get("/api/v1/ai-evaluations/groups?limit=1")
    second = client.get(f"/api/v1/ai-evaluations/groups?limit=1&cursor={first.json()['next_cursor']}")

    assert first.status_code == 200 and second.status_code == 200
    assert [(group["kind"], group["set"]["set_id"], [item["evaluation_id"] for item in group["evaluations"]])
            for group in first.json()["items"]] == [("set", kata["set_id"], [ids["in_set"]])]
    assert [(group["kind"], group["set"], [item["evaluation_id"] for item in group["evaluations"]])
            for group in second.json()["items"]] == [("adhoc", None, [ids["public"]])]
    assert second.json()["next_cursor"] is None


@pytest.mark.parametrize("query", ["limit=0", "limit=51", "cursor=nonsense", "cursor=2026-01-01|wrong"])
def test_groups_with_an_invalid_query_are_refused(client, query):
    response = client.get(f"/api/v1/ai-evaluations/groups?{query}")

    assert response.status_code == 422


def test_groups_need_a_session(api_client):
    assert api_client().get("/api/v1/ai-evaluations/groups").status_code == 401


def test_administrator_stops_an_own_ai_evaluation_without_seeing_it(client, alice, alice_ai, judge):
    running = evaluation_seed.create_evaluation(alice_ai, judge, stage="running", created_by=alice["user_id"])

    response = client.post(f"/api/v1/ai-evaluations/{running['evaluation_id']}/cancel")

    assert response.status_code == 200
    assert response.json() == {"evaluation_id": running["evaluation_id"], "lifecycle": "cancelled",
                               "can_cancel": False}


def test_creator_cancel_of_an_own_ai_evaluation_replies_with_the_whole_evaluation(api_client, alice, alice_ai, judge):
    running = evaluation_seed.create_evaluation(alice_ai, judge, stage="running", created_by=alice["user_id"])

    response = api_client(alice).post(f"/api/v1/ai-evaluations/{running['evaluation_id']}/cancel")

    assert response.status_code == 200
    assert response.json()["lifecycle"] == "cancelled" and response.json()["task"]["instruction"] == "Do the task."


def test_administrator_cancel_of_a_system_ai_evaluation_replies_with_the_whole_evaluation(client, target, judge):
    running = evaluation_seed.create_evaluation(target, judge, stage="running")

    response = client.post(f"/api/v1/ai-evaluations/{running['evaluation_id']}/cancel")

    assert response.status_code == 200
    assert response.json()["lifecycle"] == "cancelled" and response.json()["task"]["instruction"] == "Do the task."


def test_another_user_cannot_find_an_own_ai_evaluation_to_cancel(api_client, alice, bob, alice_ai, judge):
    running = evaluation_seed.create_evaluation(alice_ai, judge, stage="running", created_by=alice["user_id"])

    response = api_client(bob).post(f"/api/v1/ai-evaluations/{running['evaluation_id']}/cancel")

    assert response.status_code == 404 and response.json()["error"]["code"] == "evaluation_not_found"
    detail = api_client(alice).get(f"/api/v1/ai-evaluations/{running['evaluation_id']}")
    assert detail.json()["lifecycle"] == "running"
