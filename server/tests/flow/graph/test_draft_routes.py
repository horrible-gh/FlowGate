"""``PUT /flows/{flow_id}/graph/draft`` (save the whole draft by version) and ``POST .../graph/draft/validate``
(the confirmability of a draft version, never a write)."""
import pytest

from flowgate.flow.graph.store import definition_store
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit.seed import flow_graph


def draft_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/graph/draft"


def wire_draft(version=0, nodes=None, edges=None):
    if nodes is None:
        nodes = [{"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "Requirement"},
                 {"client_key": "tmp_a", "node_type": "custom", "label": "Work"}]
    if edges is None:
        edges = [{"client_key": "tmp_e1", "source": "tmp_r", "target": "tmp_a"}]
    return {"draft_version": version, "nodes": nodes, "edges": edges}


def stored_draft(client, flow):
    return client.get(f"/api/v1/flows/{flow['group_id']}/graph").json()["draft"]


def test_first_save_issues_keys_and_answers_the_next_version(client, flow):
    response = client.put(draft_path(flow), json=wire_draft())

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["draft_version"] == 1
    assert set(body["key_map"]) == {"tmp_r", "tmp_a", "tmp_e1"}
    assert body["key_map"]["tmp_r"].startswith("gn_") and body["key_map"]["tmp_e1"].startswith("ge_")
    draft = stored_draft(client, flow)
    assert {node["node_key"] for node in draft["nodes"]} == {body["key_map"]["tmp_r"], body["key_map"]["tmp_a"]}


def test_next_save_replaces_the_draft_and_names_the_removed_cards(client, flow, admin_user):
    saved = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])
    keys = saved["keys"]
    nodes = [{"node_key": keys["r"], "node_type": "document", "doc_type": "R", "label": "Requirement"}]

    response = client.put(draft_path(flow), json=wire_draft(saved["draft_version"], nodes, []))

    assert response.status_code == 200, response.json()
    assert response.json()["draft_version"] == saved["draft_version"] + 1
    assert response.json()["removed_node_keys"] == [keys["a"]]
    assert [node["node_key"] for node in stored_draft(client, flow)["nodes"]] == [keys["r"]]


def test_save_with_a_stale_version_is_refused_and_writes_nothing(client, flow, admin_user):
    saved = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r")])

    response = client.put(draft_path(flow), json=wire_draft(0))

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "draft_version_conflict"
    assert (error["params"]["expected_draft_version"], error["params"]["current_draft_version"]) == (
        0, saved["draft_version"])
    assert len(stored_draft(client, flow)["nodes"]) == 1


@pytest.mark.parametrize("body, field", [
    ({"nodes": [], "edges": []}, "draft_version"),
    ({"draft_version": -1, "nodes": [], "edges": []}, "draft_version"),
    ([], "body"),
])
def test_save_without_a_valid_version_is_refused(client, flow, body, field):
    response = client.put(draft_path(flow), json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert field in [item["field"] for item in error["params"]["errors"]]


@pytest.mark.parametrize("nodes, field, reason", [
    ([{"client_key": "tmp_a", "node_type": "robot", "label": "A"}], "nodes[0].node_type", None),
    ([{"client_key": "tmp_a", "node_type": "custom", "label": ""}], "nodes[0].label", "label_length"),
    ([{"client_key": "a", "node_type": "custom", "label": "A"}], "nodes[0].client_key", "invalid_client_key"),
    ([{"client_key": "tmp_a", "node_type": "document", "label": "A"}], "nodes[0].doc_type",
     "required_for_document_node"),
    ([{"client_key": "tmp_a", "node_type": "document", "doc_type": "ZZQ", "label": "A"}], "nodes[0].doc_type",
     "invalid_doc_type"),
    ([{"node_key": "gn_unknown", "node_type": "custom", "label": "A"}], "nodes[0].node_key", None),
])
def test_save_with_an_invalid_card_is_refused_and_writes_nothing(client, flow, nodes, field, reason):
    response = client.put(draft_path(flow), json=wire_draft(0, nodes, []))

    assert response.status_code == 422, response.json()
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    found = {item["field"]: item["reason"] for item in error["params"]["errors"]}
    assert field in found, found
    assert reason is None or found[field] == reason
    assert stored_draft(client, flow) is None


def test_save_with_an_arrow_to_an_unknown_card_is_refused(client, flow):
    edges = [{"client_key": "tmp_e1", "source": "tmp_r", "target": "tmp_nowhere"}]

    response = client.put(draft_path(flow), json=wire_draft(0, edges=edges))

    assert response.status_code == 422
    errors = response.json()["error"]["params"]["errors"]
    assert {"field": "edges[0].target", "reason": "unknown_node_reference"} in errors


def test_save_is_refused_without_credentials_or_write_permission(api_client, flow, outsider):
    assert api_client().put(draft_path(flow), json=wire_draft()).status_code == 401
    assert api_client(outsider).put(draft_path(flow), json=wire_draft()).status_code == 403
    assert api_client(outsider).get(f"/api/v1/flows/{flow['group_id']}/graph").status_code == 403


def test_save_on_a_missing_flow_is_not_found(client, flow):
    response = client.put(f"/api/v1/flows/{flow['group_id']}x/graph/draft", json=wire_draft())

    assert response.status_code == 404


@pytest.mark.parametrize("change, code", [
    (lambda flow, user: groups.set_archive(flow["group_id"], True, user["user_id"]), "flow_archived"),
    (lambda flow, user: process.dispose_group(flow["group_id"], "other", "Dropped"), "flow_disposed"),
])
def test_save_on_an_archived_or_disposed_flow_is_refused(client, flow, admin_user, change, code):
    change(flow, admin_user)

    response = client.put(draft_path(flow), json=wire_draft())

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code


def revision_body(flow, revision_no):
    """A draft body of the stored revision as it is (stored keys and arrow ids), for a save on top of it."""
    record = definition_store.revision(flow["group_id"], revision_no)
    return {"draft_version": 0, "nodes": [dict(node, client_key=None) for node in record["nodes"]],
            "edges": [dict(edge, client_key=None) for edge in record["edges"]]}


@pytest.mark.parametrize("change", ["card", "arrow_in"])
def test_save_that_changes_a_started_card_or_its_input_is_refused(client, flow, admin_user, change):
    graph = flow_graph.linear(flow, admin_user, 1)
    flow_graph.start(flow, admin_user)
    body = revision_body(flow, graph["revision_no"])
    body["nodes"].append({"client_key": "tmp_x", "node_type": "custom", "label": "Added"})
    if change == "card":
        next(node for node in body["nodes"] if node.get("node_key") == graph["keys"]["a"])["label"] = "Renamed"
    else:
        body["edges"].append({"client_key": "tmp_in", "source": "tmp_x", "target": graph["keys"]["a"]})

    response = client.put(draft_path(flow), json=body)

    assert response.status_code == 409, response.json()
    error = response.json()["error"]
    assert error["code"] == "graph_node_protected" and graph["keys"]["a"] in error["params"]["node_keys"]
    assert stored_draft(client, flow) is None


def test_validate_tells_a_draft_that_can_be_confirmed(client, flow, admin_user):
    saved = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])

    response = client.post(f"/api/v1/flows/{flow['group_id']}/graph/draft/validate",
                           json={"draft_version": saved["draft_version"]})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["draft_version"] == saved["draft_version"]
    assert body["confirmable"] is True and body["issues"] == []
    assert stored_draft(client, flow)["draft_version"] == saved["draft_version"]


def test_validate_lists_the_issues_of_an_empty_draft(client, flow, admin_user):
    saved = flow_graph.save_draft(flow, admin_user, [])

    response = client.post(f"{draft_path(flow)}/validate", json={"draft_version": saved["draft_version"]})

    assert response.status_code == 200
    body = response.json()
    assert body["confirmable"] is False
    assert "empty_graph" in [issue["code"] for issue in body["issues"]]
    assert all(issue.get("message") for issue in body["issues"])


def test_validate_of_a_cycle_is_not_confirmable(client, flow, admin_user):
    saved = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a"), flow_graph.card("b")],
                                  [("r", "a"), ("a", "b"), ("b", "a")])

    body = client.post(f"{draft_path(flow)}/validate", json={"draft_version": saved["draft_version"]}).json()

    assert body["confirmable"] is False and body["issues"]


def test_validate_without_a_draft_is_not_found(client, flow):
    response = client.post(f"{draft_path(flow)}/validate", json={"draft_version": 1})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "draft_not_found"


def test_validate_of_another_version_is_a_conflict(client, flow, admin_user):
    saved = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r")])

    response = client.post(f"{draft_path(flow)}/validate", json={"draft_version": saved["draft_version"] + 1})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "draft_version_conflict"


@pytest.mark.parametrize("body, reason", [
    ({"draft_version": 0}, "not_positive"),
    ({"draft_version": "1"}, "not_an_integer"),
    ({}, "not_an_integer"),
])
def test_validate_without_a_positive_version_is_refused(client, flow, body, reason):
    response = client.post(f"{draft_path(flow)}/validate", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["params"]["errors"] == [{"field": "draft_version", "reason": reason}]


def test_validate_is_refused_without_credentials_or_write_permission(api_client, flow, outsider, admin_user):
    saved = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r")])
    body = {"draft_version": saved["draft_version"]}

    assert api_client().post(f"{draft_path(flow)}/validate", json=body).status_code == 401
    assert api_client(outsider).post(f"{draft_path(flow)}/validate", json=body).status_code == 403
