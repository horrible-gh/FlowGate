"""``POST /flows/{flow_id}/graph/draft/move``: cards that never move, unknown ones, older drafts, malformed
requests and people who may not change the Flow are refused."""
import pytest

from testkit import seed
from testkit.seed import flow_graph
from testkit.seed.flow_graph_move import move, refusal, refused_unchanged as assert_unchanged

ONE, TWO = ["start a end"], ["start a end", "start c end"]


@pytest.mark.parametrize("card, into, code", [
    ("s2", True, "subflow_nested"), ("r", True, "subflow_card_fixed"), ("u", True, "subflow_card_fixed"),
    ("start", False, "subflow_card_fixed"),
    ("end", False, "subflow_card_fixed"), ("a", True, "invalid_request"), ("x", False, "invalid_request")])
def test_a_card_that_never_moves_is_refused(client, flow, admin_user, card, into, code):
    keys = flow_graph.drawn(flow, admin_user, ["r s x", "s2", "u"], ONE)

    assert assert_unchanged(client, flow, [keys[card]], keys["s"] if into else None, 422)[0] == code


def test_an_unknown_card_or_subflow_is_not_found(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x"])

    assert assert_unchanged(client, flow, ["gn_nowhere"], keys["s"], 404)[0] == "node_not_found"
    assert assert_unchanged(client, flow, [keys["x"]], keys["r"], 404)[0] == "subflow_not_found"


def test_a_move_in_an_unknown_flow_is_not_found(client, flow):
    response = client.post(f"/api/v1/flows/{flow['group_id']}x/graph/draft/move",
                           json={"draft_version": 1, "cards": ["gn_any"], "subflow": None})

    assert response.status_code == 404


def test_a_move_of_an_older_draft_is_refused(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x"])

    code, params = refusal(move(client, flow, [keys["x"]], keys["s"], version=0), 409)

    assert code == "draft_version_conflict" and params["current_draft_version"] == 1


@pytest.mark.parametrize("body, field", [
    ([], "body"), ({"cards": ["a"], "subflow": None}, "draft_version"),
    ({"draft_version": 1, "cards": [], "subflow": None}, "cards"),
    ({"draft_version": 1, "cards": ["a", "a"], "subflow": None}, "cards[1]"),
    ({"draft_version": 1, "cards": ["a", 3], "subflow": None}, "cards[1]"),
    ({"draft_version": 1, "cards": ["a"]}, "subflow"),
    ({"draft_version": 1, "cards": ["a"], "subflow": None, "canvas": "main"}, "canvas")])
def test_a_malformed_move_is_refused(client, flow, body, field):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/graph/draft/move", json=body)

    code, params = refusal(response, 422)

    assert code == "invalid_request" and [error["field"] for error in params["errors"]] == [field]


def test_only_a_person_who_may_change_the_flow_moves_cards(api_client, flow, admin_user, outsider):
    keys = flow_graph.drawn(flow, admin_user, ["r s x"])
    document = seed.documents.create_document(flow, admin_user)
    worker = api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])

    as_worker, *others = (move(caller, flow, [keys["x"]], keys["s"])
                          for caller in (worker, api_client(outsider), api_client()))

    assert refusal(as_worker, 403)[0] == "token_kind_not_allowed"
    assert [response.status_code for response in others] == [403, 401]
    assert flow_graph.chart(flow, keys)[0] == {"r>s", "s>x"}
