"""``PUT /flows/{flow_id}/graph/nodes/{node_key}/title``: a person's card title, kept in the card's title state only
(the draft, the revision and the card label stay as they were)."""
import pytest

from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit.seed import flow_graph


def title_path(flow, node_key):
    return f"/api/v1/flows/{flow['group_id']}/graph/nodes/{node_key}/title"


def drafted(flow, user):
    return flow_graph.save_draft(flow, user, [flow_graph.root("r"), flow_graph.card("a", label="Plain")], [("r", "a")])


def node_of(client, flow, node_key, part="draft"):
    graph = client.get(f"/api/v1/flows/{flow['group_id']}/graph").json()
    return next(node for node in graph[part]["nodes"] if node["node_key"] == node_key)


def test_a_person_saves_a_title_and_the_label_stays(client, flow, admin_user):
    keys = drafted(flow, admin_user)["keys"]

    response = client.put(title_path(flow, keys["a"]), json={"title": "  Login form  "})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["node_key"] == keys["a"]
    assert body["title_state"]["title"] == "Login form" and body["title_state"]["title_source"] is not None
    node = node_of(client, flow, keys["a"])
    assert node["label"] == "Plain"
    assert node["title_state"] == body["title_state"]


def test_a_confirmed_card_takes_a_title(client, flow, admin_user):
    keys = flow_graph.linear(flow, admin_user, 1)["keys"]

    response = client.put(title_path(flow, keys["a"]), json={"title": "Report"})

    assert response.status_code == 200, response.json()
    assert node_of(client, flow, keys["a"], "latest_revision")["title_state"] == response.json()["title_state"]


def test_the_later_save_wins(client, flow, admin_user):
    keys = drafted(flow, admin_user)["keys"]
    first = client.put(title_path(flow, keys["a"]), json={"title": "First"}).json()["title_state"]

    second = client.put(title_path(flow, keys["a"]), json={"title": "Second"})

    assert second.status_code == 200
    assert second.json()["title_state"]["title"] == "Second"
    assert second.json()["title_state"]["version"] > first["version"]
    assert node_of(client, flow, keys["a"])["title_state"] == second.json()["title_state"]


@pytest.mark.parametrize("title, code", [
    ("   ", "title_empty"),
    ("x" * 31, "title_too_long"),
])
def test_an_empty_or_too_long_title_is_refused(client, flow, admin_user, title, code):
    keys = drafted(flow, admin_user)["keys"]

    response = client.put(title_path(flow, keys["a"]), json={"title": title})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == code
    assert node_of(client, flow, keys["a"])["title_state"]["title"] is None


@pytest.mark.parametrize("body, field, reason", [
    ({}, "title", "required"),
    ({"title": 7}, "title", "not_a_string"),
    (["Title"], "body", "not_an_object"),
])
def test_a_title_body_that_is_not_a_title_is_refused(client, flow, admin_user, body, field, reason):
    keys = drafted(flow, admin_user)["keys"]

    response = client.put(title_path(flow, keys["a"]), json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["params"]["errors"] == [{"field": field, "reason": reason}]


def test_a_title_of_a_card_that_is_not_drawn_is_not_found(client, flow, admin_user):
    drafted(flow, admin_user)

    response = client.put(title_path(flow, "gn_nowhere"), json={"title": "Lost"})

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "node_not_found" and error["params"]["node_key"] == "gn_nowhere"


def test_a_flow_without_a_draft_or_revision_has_no_editable_title(client, flow):
    response = client.put(title_path(flow, "gn_nowhere"), json={"title": "Early"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "node_title_not_editable"


def test_a_running_card_keeps_its_title(client, flow, admin_user, held_ai):
    line = flow_graph.working_line(flow, admin_user, 1)
    flow_graph.start(flow, admin_user)

    response = client.put(title_path(flow, line["keys"]["a"]), json={"title": "Busy"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "node_title_locked"


@pytest.mark.parametrize("change, code", [
    (lambda flow, user: groups.set_archive(flow["group_id"], True, user["user_id"]), "flow_archived"),
    (lambda flow, user: process.dispose_group(flow["group_id"], "other", "Dropped"), "flow_disposed"),
])
def test_a_title_on_an_archived_or_disposed_flow_is_refused(client, flow, admin_user, change, code):
    keys = drafted(flow, admin_user)["keys"]
    change(flow, admin_user)

    response = client.put(title_path(flow, keys["a"]), json={"title": "Late"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code


def test_a_title_is_refused_without_credentials_or_write_permission(api_client, client, flow, outsider, admin_user):
    keys = drafted(flow, admin_user)["keys"]

    assert api_client().put(title_path(flow, keys["a"]), json={"title": "X"}).status_code == 401
    assert api_client(outsider).put(title_path(flow, keys["a"]), json={"title": "X"}).status_code == 403
    assert node_of(client, flow, keys["a"])["title_state"]["title"] is None


def test_a_title_on_a_missing_flow_is_not_found(client, flow):
    response = client.put(f"/api/v1/flows/{flow['group_id']}x/graph/nodes/gn_a/title", json={"title": "X"})

    assert response.status_code == 404
