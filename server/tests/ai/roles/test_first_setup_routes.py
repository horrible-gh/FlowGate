"""``POST /api/v1/flows/{flow_id}/ai-roles/first-setup``: the account's first AI setup applied to a Flow's cards."""
import pytest

from flowgate.ai.roles import role_store
from testkit import seed
from testkit.seed import ai_roles as roles_seed

ROLES = ["instruction", "execution", "review"]


def url(flow):
    return f"/api/v1/flows/{flow['group_id']}/ai-roles/first-setup"


def setup_body(request_id="req-1", **values):
    return {"request_id": request_id, **roles_seed.roles_body(**values)}


def error_of(response):
    return response.json()["error"]


def slot_state(flow, node_key):
    slots = role_store.slots(flow["group_id"], node_key)
    return {role: (slot.value.kind, slot.value.provider_id, slot.source) for role, slot in slots.items()}


@pytest.fixture
def nodes(flow, admin_user):
    return roles_seed.cards(flow, admin_user, 2)


def test_setup_saves_the_account_and_gives_every_card_of_the_flow_the_values(client, admin_user, flow, nodes, provider):
    response = client.post(url(flow), json=setup_body(instruction=provider["id"], execution=provider["id"]))

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is True and body["replayed"] is False and body["flow_id"] == flow["group_id"]
    assert sorted(card["node_key"] for card in body["cards"]) == sorted(node["node_key"] for node in nodes)
    assert all(card["roles"] == ROLES for card in body["cards"])
    assert body["roles"]["review"] == {"kind": "not_used", "provider_id": None}
    assert body["account"]["setup_completed"] is True
    saved = role_store.account_roles(admin_user["user_id"])
    assert saved.values["execution"].provider_id == provider["id"] and saved.values["review"].kind == "not_used"
    for node in nodes:
        assert slot_state(flow, node["node_key"]) == {
            "instruction": ("assigned", provider["id"], "first_setup"),
            "execution": ("assigned", provider["id"], "first_setup"),
            "review": ("not_used", None, "first_setup")}
        assert role_store.card_init(flow["group_id"], node["node_key"]).state == "initialized"


def test_setup_leaves_the_cards_of_another_flow_as_they_were(client, project, flow, nodes, admin_user, provider):
    other_flow = seed.flows.create_flow(project)
    other_nodes = roles_seed.cards(other_flow, admin_user, 1)

    response = client.post(url(flow), json=setup_body(execution=provider["id"]))

    assert response.status_code == 200
    key = other_nodes[0]["node_key"]
    assert role_store.slots(other_flow["group_id"], key) == {}
    assert role_store.card_init(other_flow["group_id"], key).state == "pending_init"


def test_setup_on_a_flow_without_cards_saves_only_the_account(client, admin_user, flow, provider):
    response = client.post(url(flow), json=setup_body(review=provider["id"]))

    assert response.status_code == 200
    assert response.json()["cards"] == []
    assert role_store.account_roles(admin_user["user_id"]).values["review"].provider_id == provider["id"]


def test_same_request_sent_again_answers_the_first_result_and_writes_nothing(
        client, admin_user, flow, nodes, provider, other_provider):
    first = client.post(url(flow), json=setup_body("req-same", execution=provider["id"]))

    again = client.post(url(flow), json=setup_body("req-same", execution=other_provider["id"]))

    assert first.status_code == 200 and again.status_code == 200
    assert again.json()["replayed"] is True
    assert again.json()["roles"] == first.json()["roles"]
    assert role_store.account_roles(admin_user["user_id"]).values["execution"].provider_id == provider["id"]
    assert slot_state(flow, nodes[0]["node_key"])["execution"][1] == provider["id"]


def test_new_request_of_a_completed_account_overwrites_its_values_and_the_flow_cards(
        client, admin_user, flow, nodes, provider, other_provider):
    client.post(url(flow), json=setup_body("req-one", execution=provider["id"]))

    response = client.post(url(flow), json=setup_body("req-two", execution=other_provider["id"]))

    assert response.status_code == 200 and response.json()["replayed"] is False
    assert role_store.account_roles(admin_user["user_id"]).values["execution"].provider_id == other_provider["id"]
    assert slot_state(flow, nodes[0]["node_key"])["execution"][1] == other_provider["id"]


def test_all_roles_not_used_are_applied_as_not_used(client, flow, nodes):
    response = client.post(url(flow), json=setup_body())

    assert response.status_code == 200
    assert slot_state(flow, nodes[0]["node_key"]) == {role: ("not_used", None, "first_setup") for role in ROLES}


@pytest.mark.parametrize("sent,errors", [
    ([], [{"field": "body", "reason": "not_an_object"}]),
    ({}, [{"field": "request_id", "reason": "required"}]),
    ({"request_id": "not valid!", "roles": {}}, [{"field": "request_id", "reason": "malformed"}]),
    ({"request_id": 7, "roles": {}}, [{"field": "request_id", "reason": "malformed"}]),
    ({"request_id": "req-1", "extra": 1}, [{"field": "extra", "reason": "unknown_field"}])])
def test_malformed_request_is_refused_with_its_fields(client, admin_user, flow, sent, errors):
    response = client.post(url(flow), json=sent)

    assert response.status_code == 422
    assert error_of(response)["code"] == "validation_failed"
    assert error_of(response)["params"]["errors"] == errors
    assert role_store.account_roles(admin_user["user_id"]) is None


def test_missing_roles_are_reported_and_nothing_is_written(client, admin_user, flow, nodes):
    response = client.post(url(flow), json={"request_id": "req-1"})

    assert response.status_code == 422
    assert error_of(response)["params"]["errors"] == [{"field": "roles", "reason": "required"}]
    assert role_store.account_roles(admin_user["user_id"]) is None
    assert role_store.slots(flow["group_id"], nodes[0]["node_key"]) == {}


def test_unknown_ai_is_refused_and_the_refused_request_can_be_sent_again(
        client, admin_user, flow, nodes, provider):
    refused = client.post(url(flow), json=setup_body("req-retry", execution="aip_gone"))

    retried = client.post(url(flow), json=setup_body("req-retry", execution=provider["id"]))

    assert refused.status_code == 422
    assert error_of(refused)["params"]["errors"] == [
        {"field": "roles.execution", "reason": "ai_not_selectable", "cause": "deleted"}]
    assert retried.status_code == 200 and retried.json()["replayed"] is False
    assert role_store.account_roles(admin_user["user_id"]).values["execution"].provider_id == provider["id"]


def test_viewer_of_the_project_may_not_apply_the_setup(api_client, viewer, flow, nodes, provider):
    viewer_client = api_client(viewer)

    response = viewer_client.post(url(flow), json=setup_body(execution=provider["id"]))

    assert response.status_code == 403
    assert error_of(response)["code"] == "flow_access_denied"
    assert role_store.account_roles(viewer["user_id"]) is None
    assert role_store.slots(flow["group_id"], nodes[0]["node_key"]) == {}


def test_anonymous_request_is_refused(api_client, flow, provider):
    anonymous_client = api_client()

    response = anonymous_client.post(url(flow), json=setup_body(execution=provider["id"]))

    assert response.status_code == 401
    assert response.json().get("detail")


def test_unknown_flow_is_not_found(client, provider):
    response = client.post("/api/v1/flows/no-such-flow/ai-roles/first-setup", json=setup_body())

    assert response.status_code == 404


def test_member_who_may_write_the_flow_applies_the_setup_to_their_own_account(
        api_client, worker, flow, nodes, provider):
    worker_client = api_client(worker)

    response = worker_client.post(url(flow), json=setup_body(execution=provider["id"]))

    assert response.status_code == 200
    assert role_store.account_roles(worker["user_id"]).values["execution"].provider_id == provider["id"]
    assert slot_state(flow, nodes[0]["node_key"])["execution"] == ("assigned", provider["id"], "first_setup")


def test_running_card_refuses_the_whole_request_account_included(
        client, admin_user, flow, nodes, provider, running_cards):
    running_cards.mark(nodes[0]["node_key"])

    response = client.post(url(flow), json=setup_body(execution=provider["id"]))

    assert response.status_code == 409
    assert error_of(response)["code"] == "ai_role_setup_cards_running"
    params = error_of(response)["params"]
    assert params["flow_id"] == flow["group_id"]
    assert [card["node_key"] for card in params["cards"]] == [nodes[0]["node_key"]]
    assert role_store.account_roles(admin_user["user_id"]) is None
    assert all(role_store.slots(flow["group_id"], node["node_key"]) == {} for node in nodes)


def test_request_refused_for_a_running_card_applies_once_the_card_stopped(
        client, admin_user, flow, nodes, provider, running_cards):
    running_cards.mark(nodes[1]["node_key"])
    refused = client.post(url(flow), json=setup_body("req-wait", execution=provider["id"]))
    running_cards.clear()

    retried = client.post(url(flow), json=setup_body("req-wait", execution=provider["id"]))

    assert refused.status_code == 409
    assert retried.status_code == 200 and retried.json()["replayed"] is False
    assert slot_state(flow, nodes[1]["node_key"])["execution"] == ("assigned", provider["id"], "first_setup")


def test_server_without_the_setup_request_table_refuses_and_writes_nothing(
        client, admin_user, flow, nodes, provider, first_setup_off):
    response = client.post(url(flow), json=setup_body(execution=provider["id"]))

    assert response.status_code == 409
    assert error_of(response)["code"] == "ai_role_setup_unavailable"
    assert role_store.account_roles(admin_user["user_id"]) is None
    assert role_store.slots(flow["group_id"], nodes[0]["node_key"]) == {}


def test_account_whose_other_setup_is_still_being_saved_is_told_to_wait(
        client, admin_user, flow, nodes, provider, busy_account):
    busy_account(admin_user)

    response = client.post(url(flow), json=setup_body(execution=provider["id"]))

    assert response.status_code == 409
    assert error_of(response)["code"] == "ai_role_setup_busy"
    assert role_store.account_roles(admin_user["user_id"]) is None
    assert role_store.slots(flow["group_id"], nodes[0]["node_key"]) == {}


def test_server_whose_role_store_cannot_be_read_answers_unreadable_without_its_detail(
        client, admin_user, flow, nodes, provider, roles_unreadable):
    response = client.post(url(flow), json=setup_body(execution=provider["id"]))

    assert response.status_code == 503
    assert error_of(response)["code"] == "ai_roles_unreadable"
    assert "private store detail" not in response.text
    assert role_store.account_roles(admin_user["user_id"]) is None
    assert role_store.slots(flow["group_id"], nodes[0]["node_key"]) == {}


@pytest.mark.parametrize("failing_write", ["save_account_roles", "write_slot", "record_setup_request"])
def test_failed_write_rolls_the_whole_setup_back_and_the_request_can_be_sent_again(
        client, admin_user, flow, nodes, provider, store_write_fails, failing_write):
    restore = store_write_fails(failing_write)

    refused = client.post(url(flow), json=setup_body(request_id="req-roll", execution=provider["id"]))

    assert refused.status_code == 500
    assert error_of(refused)["code"] == "internal_error"
    assert "private store detail" not in refused.text
    assert role_store.account_roles(admin_user["user_id"]) is None
    assert [role_store.slots(flow["group_id"], node["node_key"]) for node in nodes] == [{}, {}]
    assert role_store.setup_request(admin_user["user_id"], "req-roll") is None

    restore()
    retried = client.post(url(flow), json=setup_body(request_id="req-roll", execution=provider["id"]))

    assert retried.status_code == 200 and retried.json()["replayed"] is False
    assert slot_state(flow, nodes[0]["node_key"])["execution"] == ("assigned", provider["id"], "first_setup")
