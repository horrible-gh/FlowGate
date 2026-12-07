"""Card discard: ``POST``/``DELETE /api/v1/flows/{flow_id}/nodes/{node_key}/discard`` (a person closes a card and
cancels that again; nothing of the card is removed)."""
import pytest

from flowgate.workspace.document.workflow import process
from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import flow_graph


def discard_path(flow, node_key):
    return f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/discard"


def code_of(response):
    return response.json()["error"]["code"]


@pytest.fixture
def keys(card_flow, admin_user):
    return flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a")])["keys"]


@pytest.fixture
def path(card_flow, keys):
    return discard_path(card_flow, keys["a"])


@pytest.fixture
def running(card_flow, admin_user, ai_executor):
    """A started line ``r -> a``: the root card is done and card ``a`` keeps running."""
    ai_executor.hold()
    line = flow_graph.working_line(card_flow, admin_user, 1)
    run = flow_graph.start(card_flow, admin_user)
    yield {**line, "run": run}
    ai_executor.release()


def test_discard_and_its_cancel_change_the_card_once(client, card_flow, path, keys):
    first = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{keys['a']}/discard",
                        json={"reason": "  Not needed  "})
    again = client.post(path, json={"reason": "Not needed"})
    cancelled = client.delete(f"/api/v1/flows/{card_flow['group_id']}/nodes/{keys['a']}/discard")
    cancelled_again = client.delete(path)

    assert first.status_code == 200, first.text
    assert first.json() == {**first.json(), "node_key": keys["a"], "changed": True, "discarded": True,
                            "discard_reason": "Not needed"}
    assert again.json()["changed"] is False
    assert cancelled.status_code == 200, cancelled.text
    assert (cancelled.json()["changed"], cancelled.json()["discarded"], cancelled.json()["discard_reason"]) == (
        True, False, None)
    assert cancelled_again.json()["changed"] is False


@pytest.mark.parametrize("body", [None, {}, {"reason": None}, {"reason": "   "}])
def test_discard_without_a_reason_keeps_none(client, path, body):
    response = client.post(path, json=body)

    assert response.status_code == 200, response.text
    assert response.json()["discarded"] is True and response.json()["discard_reason"] is None


def test_long_reason_is_cut_to_its_limit(client, path):
    response = client.post(path, json={"reason": "x" * 600})

    assert response.status_code == 200, response.text
    assert len(response.json()["discard_reason"]) == 500


@pytest.mark.parametrize("body, expected", [
    ({"reason": 5}, ("reason", "not_a_text")),
    ({"why": "x"}, ("why", "unknown_field")),
    (["x"], ("body", "not_an_object")),
])
def test_discard_with_a_bad_body_is_refused(client, path, body, expected):
    response = client.post(path, json=body)

    assert response.status_code == 422, response.text
    assert code_of(response) == "invalid_request"
    assert expected in {(e["field"], e["reason"]) for e in response.json()["error"]["params"]["errors"]}


def test_discard_routes_refuse_anonymous_outsider_and_viewer(api_client, path, outsider, viewer):
    anonymous, other, reader = api_client(), api_client(outsider), api_client(viewer)

    assert anonymous.post(path, json={}).status_code == 401
    assert anonymous.delete(path).status_code == 401
    for caller in (other, reader):
        posted, deleted = caller.post(path, json={}), caller.delete(path)
        assert posted.status_code == 403, posted.text
        assert deleted.status_code == 403, deleted.text


def test_discard_of_an_unknown_card_is_not_found(client, card_flow, keys):
    posted = client.post(discard_path(card_flow, "gn_missing"), json={})
    deleted = client.delete(discard_path(card_flow, "gn_missing"))

    assert posted.status_code == 404 and code_of(posted) == "node_not_found"
    assert deleted.status_code == 404 and code_of(deleted) == "node_not_found"


def test_discard_on_a_disposed_flow_is_refused(client, card_flow, path):
    assert process.dispose_group(card_flow["group_id"], "other", "Dropped")["status"] == "success"

    posted, deleted = client.post(path, json={}), client.delete(path)

    assert posted.status_code == 409 and code_of(posted) == "flow_disposed"
    assert deleted.status_code == 409 and code_of(deleted) == "flow_disposed"


def test_running_card_can_be_discarded(client, card_flow, running):
    response = client.post(discard_path(card_flow, running["keys"]["a"]), json={"reason": "Wrong task"})

    assert response.status_code == 200, response.text
    assert response.json()["changed"] is True and response.json()["discarded"] is True


def test_card_done_in_the_run_cannot_be_discarded(client, card_flow, running):
    root = running["keys"]["r"]
    assert flow_graph.node_states(running["run"]["run_id"])[root] == "done"

    response = client.post(discard_path(card_flow, root), json={})
    cancelled = client.delete(discard_path(card_flow, root))

    assert response.status_code == 409, response.text
    assert code_of(response) == "graph_discard_done_node"
    assert cancelled.status_code == 200 and cancelled.json()["changed"] is False
