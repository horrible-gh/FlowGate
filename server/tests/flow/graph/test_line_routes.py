"""Flow lines on the routes: ``PUT /flows/{flow_id}/graph/lines/mainline`` (which arrow of a branch card continues its
line) and the join rule of a person's draft save (a plain card fed by two lines is refused)."""
import pytest

from flowgate.flow.graph.store import line_store
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit.seed import documents, flow_graph, providers


def mainline_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/graph/lines/mainline"


def branch(flow, user):
    """``r -> a`` and ``r -> b`` (connected in that order): ``a`` continues line 1, ``b`` heads line 2."""
    nodes = [flow_graph.root("r"), flow_graph.card("a"), flow_graph.card("b")]
    return flow_graph.confirm(flow, user, nodes, [("r", "a"), ("r", "b")])


def two_lines_into(target_type):
    nodes = [{"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "Requirement"},
             {"client_key": "tmp_a", "node_type": "custom", "label": "A"},
             {"client_key": "tmp_b", "node_type": "custom", "label": "B"},
             {"client_key": "tmp_c", "node_type": target_type, "label": "C"}]
    pairs = [("tmp_r", "tmp_a"), ("tmp_r", "tmp_b"), ("tmp_a", "tmp_c"), ("tmp_b", "tmp_c")]
    edges = [{"client_key": f"tmp_e{n}", "source": s, "target": t} for n, (s, t) in enumerate(pairs, start=1)]
    return {"draft_version": 0, "nodes": nodes, "edges": edges}


def test_choosing_the_other_arrow_renumbers_the_lines(client, flow, admin_user):
    keys = branch(flow, admin_user)["keys"]

    response = client.put(mainline_path(flow), json={"source": keys["r"], "target": keys["b"]})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["mainlines"] == [{"source": keys["r"], "target": keys["b"]}]
    assert body["line_of"][keys["b"]]["line_no"] == 1 and body["line_of"][keys["a"]]["line_no"] == 2


def drawn_lines(client, flow):
    """``{node_key: line_no}`` and ``{(source, target): continues_line}`` as the Canvas draws them."""
    body = client.get(f"/api/v1/flows/{flow['group_id']}/canvas").json()
    cards = {node["node_key"]: (node["line"] or {}).get("line_no") for node in body["nodes"]}
    arrows = {(edge["source"], edge["target"]): edge.get("continues_line") for edge in body["edges"]
              if edge.get("edge_class") == "execution"}
    return cards, arrows


def test_choosing_no_arrow_goes_back_to_the_arrow_connected_first(client, flow, admin_user):
    keys = branch(flow, admin_user)["keys"]
    moved = client.put(mainline_path(flow), json={"source": keys["r"], "target": keys["b"]})
    assert moved.status_code == 200, moved.json()
    assert (moved.json()["line_of"][keys["a"]]["line_no"], moved.json()["line_of"][keys["b"]]["line_no"]) == (2, 1)

    response = client.put(mainline_path(flow), json={"source": keys["r"], "target": None})

    assert response.status_code == 200, response.json()
    line_of = response.json()["line_of"]
    assert (line_of[keys["a"]]["line_no"], line_of[keys["b"]]["line_no"]) == (1, 2)
    cards, arrows = drawn_lines(client, flow)
    assert (cards[keys["a"]], cards[keys["b"]]) == (1, 2)
    assert arrows[(keys["r"], keys["a"])] is True and arrows[(keys["r"], keys["b"])] is False


def test_an_arrow_that_does_not_leave_the_card_is_refused(client, flow, admin_user):
    keys = branch(flow, admin_user)["keys"]

    response = client.put(mainline_path(flow), json={"source": keys["a"], "target": keys["b"]})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "graph_line_mainline_invalid"
    assert error["params"]["targets"] == []


def test_an_unknown_card_without_an_arrow_is_refused(client, flow, admin_user):
    branch(flow, admin_user)

    response = client.put(mainline_path(flow), json={"source": "gn_nowhere", "target": None})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "graph_line_mainline_invalid"


@pytest.mark.parametrize("body, field", [
    ({"target": None}, "source"),
    ({"source": "gn_a"}, "target"),
    ({"source": "gn_a", "target": 3}, "target"),
    ({"source": "gn_a", "target": None, "extra": 1}, "extra"),
    ("gn_a", "body"),
])
def test_an_invalid_mainline_body_is_refused(client, flow, body, field):
    response = client.put(mainline_path(flow), json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert field in [item["field"] for item in error["params"]["errors"]]


def test_mainline_is_refused_without_credentials_or_write_permission(api_client, flow, outsider, admin_user):
    keys = branch(flow, admin_user)["keys"]
    body = {"source": keys["r"], "target": keys["b"]}

    assert api_client().put(mainline_path(flow), json=body).status_code == 401
    assert api_client(outsider).put(mainline_path(flow), json=body).status_code == 403


@pytest.mark.parametrize("change, code", [
    (lambda flow, user: groups.set_archive(flow["group_id"], True, user["user_id"]), "flow_archived"),
    (lambda flow, user: process.dispose_group(flow["group_id"], "other", "Dropped"), "flow_disposed"),
])
def test_mainline_on_an_archived_or_disposed_flow_is_refused(client, flow, admin_user, change, code):
    keys = branch(flow, admin_user)["keys"]
    change(flow, admin_user)

    response = client.put(mainline_path(flow), json={"source": keys["r"], "target": keys["b"]})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
    assert line_store.mainlines(flow["group_id"]) == {}


def test_mainline_on_a_missing_flow_is_not_found(client, flow):
    response = client.put(f"/api/v1/flows/{flow['group_id']}x/graph/lines/mainline",
                          json={"source": "gn_a", "target": None})

    assert response.status_code == 404


def test_a_mainline_that_moves_a_started_card_is_refused(client, flow, admin_user, held_ai):
    provider = providers.register_provider()
    flow_graph.assign_ai_roles(admin_user, provider)
    documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    keys = branch(flow, admin_user)["keys"]
    run = flow_graph.start(flow, admin_user)
    assert {keys["a"], keys["b"]} <= set(run["open_node_keys"]), run

    response = client.put(mainline_path(flow), json={"source": keys["r"], "target": keys["b"]})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "graph_line_mainline_started"
    assert set(error["params"]["node_keys"]) == {keys["a"], keys["b"]}


def test_a_person_cannot_feed_a_plain_card_from_two_lines(client, flow):
    response = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=two_lines_into("custom"))

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "graph_join_card_required"
    assert len(error["params"]["node_keys"]) == 1
    assert client.get(f"/api/v1/flows/{flow['group_id']}/graph").json()["draft"] is None


def test_a_join_card_takes_arrows_from_two_lines(client, flow):
    response = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=two_lines_into("join"))

    assert response.status_code == 200, response.json()
    assert response.json()["draft_version"] == 1
