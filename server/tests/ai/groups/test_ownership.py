"""Who owns a group: an administrator's group is shared and edited by administrators, a user's own group
exists only for its owner."""
import pytest

from flowgate.ai.groups import service
from testkit.seed import ai_groups as groups_seed

BASE = "/api/v1/ai-groups"
# (method, path below the group, body) of every write route; the first path part is the group id.
WRITES = [
    ("PUT", "", {"name": "x"}),
    ("PUT", "/state", {"enabled": False}),
    ("DELETE", "", None),
    ("POST", "/members", {"provider_id": "prov_any"}),
    ("DELETE", "/members/aigm_any", None),
    ("PUT", "/members/aigm_any/roles", {"role_ids": []}),
    ("POST", "/roles", {"name": "r"}),
    ("PUT", "/roles/aigr_any", {"name": "r"}),
    ("DELETE", "/roles/aigr_any", None),
    ("PUT", "/runtime-binding", {}),
]
READS = [("GET", ""), ("GET", "/role-profiles"), ("GET", "/role-profile-options")]


def code_of(response):
    return response.status_code, response.json()["error"]["code"]


def test_user_builds_a_group_of_their_own_from_system_and_personal_ai(api_client, alice, system_ai, alice_ai):
    own = api_client(alice)

    created = own.post("/api/v1/ai-groups", json={"name": "Alice's team"})
    gid = created.json()["ai_group_id"]
    system_member = own.post(f"/api/v1/ai-groups/{gid}/members", json={"provider_id": system_ai["id"]})
    personal_member = own.post(f"/api/v1/ai-groups/{gid}/members", json={"provider_id": alice_ai["id"]})
    bound = own.put(f"/api/v1/ai-groups/{gid}/runtime-binding", json={"work_executor_provider_id": alice_ai["id"]})

    assert created.status_code == 201
    assert (created.json()["owner_scope"], created.json()["can_edit"]) == ("user", True)
    assert system_member.status_code == 201 and personal_member.status_code == 201
    assert {m["provider_id"]: m["status"] for m in personal_member.json()["members"]} == {
        system_ai["id"]: "available", alice_ai["id"]: "available"}
    assert bound.status_code == 200 and bound.json()["runtime_binding"]["work_executor"]["provider_id"] == alice_ai["id"]


def test_users_own_group_is_listed_only_for_its_owner(api_client, client, alice, bob, group):
    mine = groups_seed.create_group(alice, name="Alice's team")

    for viewer, sees in ((alice, True), (bob, False)):
        ids = [item["ai_group_id"] for item in api_client(viewer).get("/api/v1/ai-groups").json()["items"]]
        assert (mine["ai_group_id"] in ids) is sees
        assert group["ai_group_id"] in ids
    admin_ids = [item["ai_group_id"] for item in client.get("/api/v1/ai-groups").json()["items"]]
    assert admin_ids == [group["ai_group_id"]]


@pytest.mark.parametrize("viewer", ["bob", "admin"])
def test_another_users_own_group_does_not_exist_for_anyone_else(api_client, request, alice, system_ai, viewer):
    other = api_client(request.getfixturevalue("bob" if viewer == "bob" else "admin_user"))
    own = groups_seed.create_group(alice, name="Secret team")
    gid = own["ai_group_id"]

    results = [other.request(method, f"{BASE}/{gid}{path}", json=body) for method, path, body in WRITES]
    reads = [other.request(method, f"{BASE}/{gid}{path}") for method, path in READS[:1]]

    assert [code_of(response) for response in results + reads] == [(404, "ai_group_not_found")] * (len(WRITES) + 1)


def test_users_own_role_group_does_not_exist_for_anyone_else(api_client, client, alice, bob):
    own = groups_seed.create_group(alice, name="Secret roles", group_type="role")
    gid = own["ai_group_id"]

    for viewer in (api_client(bob), client):
        results = [viewer.request(method, f"{BASE}/{gid}{path}") for method, path in READS[1:]]
        assert [code_of(response) for response in results] == [(404, "ai_group_not_found")] * 2


@pytest.mark.parametrize("method, path, body", WRITES)
def test_user_cannot_edit_an_administrators_group(api_client, alice, group, method, path, body):
    response = api_client(alice).request(method, f"{BASE}/{group['ai_group_id']}{path}", json=body)

    assert code_of(response) == (403, "ai_group_edit_forbidden")


def test_user_reads_an_administrators_group_without_the_right_to_edit(api_client, alice, group):
    response = api_client(alice).get(f"/api/v1/ai-groups/{group['ai_group_id']}")

    assert response.status_code == 200
    assert (response.json()["owner_scope"], response.json()["can_edit"]) == ("system", False)


def test_user_cannot_create_an_administrators_group(api_client, alice):
    response = api_client(alice).post("/api/v1/ai-groups", json={"name": "Shared", "owner_scope": "system"})

    assert code_of(response) == (403, "ai_group_edit_forbidden")


def test_administrator_may_create_a_group_of_their_own(client, api_client, alice, group):
    created = client.post("/api/v1/ai-groups", json={"name": "Admin private", "owner_scope": "user"})

    assert created.status_code == 201
    assert (created.json()["owner_scope"], created.json()["can_edit"]) == ("user", True)
    alice_ids = [item["name"] for item in api_client(alice).get("/api/v1/ai-groups").json()["items"]]
    assert alice_ids == ["Core team"]


def test_group_names_are_unique_per_owner(api_client, alice, group):
    own = api_client(alice)

    first = own.post("/api/v1/ai-groups", json={"name": "Core team"})
    again = own.post("/api/v1/ai-groups", json={"name": "CORE TEAM"})

    assert first.status_code == 201
    assert code_of(again) == (409, "ai_group_name_conflict")


def test_every_owner_has_one_role_group_of_their_own(api_client, alice, role_group):
    own = api_client(alice)

    first = own.post("/api/v1/ai-groups", json={"name": "Alice roles", "group_type": "role"})
    again = own.post("/api/v1/ai-groups", json={"name": "Alice roles 2", "group_type": "role"})

    assert first.status_code == 201
    assert code_of(again) == (409, "ai_role_group_exists")


def test_another_users_own_ai_cannot_join_a_users_group(api_client, alice, bob, system_ai):
    bob_ai = groups_seed.create_personal_provider(bob)
    own = groups_seed.create_group(alice, name="Alice's team")

    response = api_client(alice).post(f"/api/v1/ai-groups/{own['ai_group_id']}/members", json={"provider_id": bob_ai["id"]})

    assert code_of(response) == (422, "ai_group_provider_unavailable")


def test_owner_deletes_their_group(api_client, alice):
    own = groups_seed.create_group(alice, name="Alice's team")

    response = api_client(alice).delete(f"/api/v1/ai-groups/{own['ai_group_id']}")

    assert response.status_code == 204
    assert api_client(alice).get("/api/v1/ai-groups").json()["items"] == []


def test_start_check_accepts_a_visible_enabled_group(alice, group):
    own = groups_seed.create_group(alice, name="Alice's team")

    service.validate_start(group["ai_group_id"], alice["user_id"])
    service.validate_start(own["ai_group_id"], alice["user_id"])


def test_start_check_refuses_another_users_group_and_an_unknown_one(alice, bob):
    own = groups_seed.create_group(alice, name="Alice's team")

    for group_id, user in ((own["ai_group_id"], bob["user_id"]), ("aig_missing", alice["user_id"])):
        with pytest.raises(service.AIGroupError) as refused:
            service.validate_start(group_id, user)
        assert (refused.value.code, refused.value.status) == ("ai_group_not_found", 404)
