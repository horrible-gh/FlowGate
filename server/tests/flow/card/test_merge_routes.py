"""Card merge: ``GET /api/v1/flows/{flow_id}/nodes/{node_key}/merge``, ``POST .../merge/actions`` and
``GET /api/v1/merge-items`` (user JWT only; read needs the document read permission, a choice the update one)."""
import pytest

from flowgate.workspace.document.workflow import process
from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import flow_card, flow_graph


def merge_path(flow, node_key):
    return f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/merge"


def code_of(response):
    return response.json()["error"]["code"]


@pytest.fixture
def keys(card_flow, admin_user):
    return flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a")])["keys"]


@pytest.fixture
def path(card_flow, keys):
    return merge_path(card_flow, keys["a"])


@pytest.fixture
def held(ai_executor):
    """Every AI start of the test stays running until the test ends (the card never reaches review, so the Flow's
    merge drain takes none of its merges)."""
    ai_executor.hold()
    yield ai_executor
    ai_executor.release()


def working(flow, user):
    """``r -> a`` started: card ``a`` runs with an active attempt. Returns the key of ``a``."""
    key = flow_graph.working_line(flow, user, 1)["keys"]["a"]
    flow_graph.start(flow, user)
    return key


def test_card_without_a_run_has_nothing_to_merge(client, card_flow, keys):
    response = client.get(f"/api/v1/flows/{card_flow['group_id']}/nodes/{keys['a']}/merge")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["node_key"], body["state"], body["attempt_id"]) == (keys["a"], "hidden", None)
    assert (body["actions"], body["files"], body["waiting_cards"]) == ([], [], [])


def test_running_card_without_a_result_has_nothing_to_merge(client, card_flow, admin_user, ai_executor):
    ai_executor.hold()
    try:
        line = flow_graph.working_line(card_flow, admin_user, 1)
        flow_graph.start(card_flow, admin_user)
        response = client.get(merge_path(card_flow, line["keys"]["a"]))
    finally:
        ai_executor.release()

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "hidden"
    assert response.json()["attempt_id"] is not None


def test_choice_on_a_card_with_nothing_to_merge_reports_the_changed_state(client, card_flow, keys):
    response = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{keys['a']}/merge/actions",
                           json={"action": "retry", "expected_attempt_id": "att_old"})

    assert response.status_code == 409, response.text
    assert code_of(response) == "merge_state_changed"
    assert response.json()["error"]["params"]["state"]["state"] == "hidden"


@pytest.mark.parametrize("body, expected", [
    ({"action": "push", "expected_attempt_id": "att"}, {"field": "action", "reason": "unknown"}),
    ({"action": "retry"}, {"field": "expected_attempt_id", "reason": "required"}),
    ({"action": "retry", "expected_attempt_id": "att", "provider_id": " "},
     {"field": "provider_id", "reason": "invalid"}),
    ({"action": "pick", "expected_attempt_id": "att"}, {"field": "files", "reason": "required"}),
    ({"action": "pick", "expected_attempt_id": "att", "files": [{"path": "a.py", "side": "mine"}]},
     {"field": "files[0]", "reason": "invalid"}),
    ({"action": "pick", "expected_attempt_id": "att",
      "files": [{"path": "a.py", "side": "card"}, {"path": "a.py", "side": "latest"}]},
     {"field": "files[1]", "reason": "invalid"}),
    (["retry"], {"field": "body", "reason": "object_required"}),
])
def test_choice_with_a_bad_body_is_refused(client, path, body, expected):
    response = client.post(path + "/actions", json=body)

    assert response.status_code == 422, response.text
    assert code_of(response) == "invalid_request"
    assert expected in response.json()["error"]["params"]["errors"]


def test_merge_routes_refuse_an_anonymous_caller(api_client, path):
    anonymous = api_client()

    assert anonymous.get(path).status_code == 401
    assert anonymous.post(path + "/actions", json={"action": "retry"}).status_code == 401
    assert anonymous.get("/api/v1/merge-items").status_code == 401


def test_merge_routes_refuse_a_worker_token(api_client, card_flow, admin_user, path):
    from testkit import seed

    document = seed.documents.create_document(card_flow, admin_user)
    worker = api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])

    read = worker.get(path)
    chose = worker.post(path + "/actions", json={"action": "retry", "expected_attempt_id": "att"})

    assert read.status_code in (401, 403) and code_of(read) in ("token_kind_not_allowed", "unauthorized")
    assert chose.status_code in (401, 403)


def test_outsider_can_neither_read_nor_choose(api_client, path, outsider):
    other = api_client(outsider)

    read = other.get(path)
    chose = other.post(path + "/actions", json={"action": "retry", "expected_attempt_id": "att"})

    assert read.status_code == 403, read.text
    assert chose.status_code == 403, chose.text


def test_viewer_reads_the_merge_state_but_cannot_choose(api_client, path, viewer):
    reader = api_client(viewer)

    read = reader.get(path)
    chose = reader.post(path + "/actions", json={"action": "retry", "expected_attempt_id": "att"})

    assert read.status_code == 200 and read.json()["state"] == "hidden"
    assert chose.status_code == 403 and code_of(chose) == "flow_access_denied"


def test_merge_of_an_unknown_card_is_not_found(client, card_flow, keys):
    read = client.get(merge_path(card_flow, "gn_missing"))
    chose = client.post(merge_path(card_flow, "gn_missing") + "/actions",
                        json={"action": "retry", "expected_attempt_id": "att"})

    assert read.status_code == 404 and code_of(read) == "node_not_found"
    assert chose.status_code == 404 and code_of(chose) == "node_not_found"


def test_choice_on_a_disposed_flow_is_refused(client, card_flow, path):
    assert process.dispose_group(card_flow["group_id"], "other", "Dropped")["status"] == "success"

    response = client.post(path + "/actions", json={"action": "retry", "expected_attempt_id": "att"})

    assert response.status_code == 409, response.text
    assert code_of(response) == "flow_disposed"


def test_merge_items_list_no_card_while_nothing_waits(client, api_client, path, outsider):
    mine = client.get("/api/v1/merge-items")
    theirs = api_client(outsider).get("/api/v1/merge-items")

    assert mine.status_code == 200, mine.text
    assert mine.json()["items"] == []
    assert theirs.status_code == 200 and theirs.json()["items"] == []


def test_failed_merge_offers_retry_and_retry_asks_the_merge_again(client, card_flow, admin_user, held):
    key = working(card_flow, admin_user)
    attempt = flow_card.merge_state(card_flow, key, "failed", "verification_failed")
    path = f"/api/v1/flows/{card_flow['group_id']}/nodes/{key}/merge"

    failed = client.get(path)
    retried = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{key}/merge/actions",
                          json={"action": "retry", "expected_attempt_id": attempt})
    again = client.post(path + "/actions", json={"action": "retry", "expected_attempt_id": attempt})

    assert failed.status_code == 200, failed.text
    assert (failed.json()["state"], failed.json()["reason"]) == ("failed", "verification_failed")
    assert failed.json()["actions"] == ["retry", "discard_rerun"]
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert (body["attempt_id"], body["state"], body["integration_status"], body["reason"]) == (
        attempt, "waiting", "pending", "retry")
    assert (body["actions"], body["started_run_id"]) == ([], None)
    assert again.status_code == 409 and code_of(again) == "merge_state_changed"
    assert again.json()["error"]["params"]["action"] == "retry"


@pytest.mark.parametrize("body", [
    {"action": "retry", "expected_attempt_id": "att_other"},
    {"action": "merge"},
    {"action": "ai_resolve"},
])
def test_choice_from_an_old_view_or_not_offered_now_changes_nothing(client, card_flow, admin_user, held, body):
    key = working(card_flow, admin_user)
    attempt = flow_card.merge_state(card_flow, key, "failed", "verification_failed")
    path = merge_path(card_flow, key)

    response = client.post(path + "/actions", json={"expected_attempt_id": attempt, **body})

    assert response.status_code == 409, response.text
    assert code_of(response) == "merge_state_changed"
    assert response.json()["error"]["params"]["state"]["state"] == "failed"
    assert client.get(path).json()["integration_status"] == "failed"


@pytest.mark.parametrize("choice", [
    {"action": "ai_resolve"},
    {"action": "pick", "files": [{"path": "app.py", "side": "card"}]},
])
def test_choice_on_a_deferred_conflict_waits_while_the_merge_cannot_be_taken(client, card_flow, admin_user, held,
                                                                            choice):
    key = working(card_flow, admin_user)
    attempt = flow_card.merge_state(card_flow, key, "conflict", "conflict_deferred", files={"app.py": "both"})
    path = merge_path(card_flow, key)
    view = client.get(path).json()
    assert (view["state"], view["actions"]) == ("needs_choice", ["ai_resolve", "pick", "discard_rerun"])
    assert view["files"] == [{"path": "app.py", "resolved": False, "kind": "both"}]

    response = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{key}/merge/actions",
                           json={"expected_attempt_id": attempt, **choice})

    assert response.status_code == 409, response.text
    assert code_of(response) == "group_busy"
    state = response.json()["error"]["params"]["state"]
    assert (state["state"], state["integration_status"], state["reason"]) == ("waiting", "pending", "resolve_requested")
    assert state["session"] is None


def test_merge_items_list_the_waiting_cards_of_readable_flows_only(api_client, client, card_project, card_flow,
                                                                   admin_user, viewer, outsider, held):
    mine = working(card_flow, admin_user)
    flow_card.merge_state(card_flow, mine, "failed", "verification_failed")
    other_flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    theirs = working(other_flow, admin_user)
    flow_card.merge_state(other_flow, theirs, "conflict", "conflict_deferred", files={"app.py": "both"})

    admin = client.get("/api/v1/merge-items")
    reader = api_client(viewer).get("/api/v1/merge-items")
    stranger = api_client(outsider).get("/api/v1/merge-items")

    assert admin.status_code == 200, admin.text
    listed = {(item["flow_id"], item["node_key"]): item["state"] for item in admin.json()["items"]}
    assert listed == {(card_flow["group_id"], mine): "failed", (other_flow["group_id"], theirs): "needs_choice"}
    assert reader.status_code == 200, reader.text
    assert [(item["flow_id"], item["node_key"], item["reason"]) for item in reader.json()["items"]] == [
        (card_flow["group_id"], mine, "verification_failed")]
    assert [(item["project_id"], item["project_name"], item["flow_title"]) for item in reader.json()["items"]] == [
        (card_project["project_id"], card_project["project_name"], card_flow["title"])]
    assert stranger.status_code == 200 and stranger.json()["items"] == []
