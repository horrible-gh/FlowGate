"""Card memos: ``GET``/``POST /api/v1/flows/{flow_id}/nodes/{node_key}/memos`` and
``PATCH``/``DELETE .../memos/{memo_id}`` (user JWT, the document permissions, the Flow guard)."""
import pytest

from flowgate.workspace.document.workflow import process
from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import flow_graph


def memos_path(flow, node_key):
    return f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/memos"


def code_of(response):
    return response.json()["error"]["code"]


def reasons_of(response):
    return {(e["field"], e["reason"]) for e in response.json()["error"]["params"]["errors"]}


@pytest.fixture
def keys(card_flow, admin_user):
    """Two unconnected work cards on the Flow's draft."""
    return flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a"), flow_graph.card("b")])["keys"]


@pytest.fixture
def card(keys):
    return {"node_key": keys["a"]}


@pytest.fixture
def memo(client, card_flow, card):
    created = client.post(memos_path(card_flow, card["node_key"]), json={"title": "Port", "body": "Use 8080."})
    assert created.status_code == 201, created.text
    return created.json()["memo"]


def test_created_memo_is_listed_with_its_defaults(client, card_flow, card, admin_user):
    created = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{card['node_key']}/memos",
                          json={"title": "  Port  "})
    listed = client.get(memos_path(card_flow, card["node_key"]))

    assert created.status_code == 201, created.text
    memo = created.json()["memo"]
    assert (memo["title"], memo["body"], memo["ai_ref"]) == ("Port", "", False)
    assert memo["created_by"] == admin_user["user_id"]
    assert listed.status_code == 200, listed.text
    assert [m["memo_id"] for m in listed.json()["memos"]] == [memo["memo_id"]]


def test_memos_are_listed_oldest_first_per_card(client, card_flow, card, keys):
    for title in ("One", "Two", "Three"):
        assert client.post(memos_path(card_flow, card["node_key"]), json={"title": title}).status_code == 201

    listed = client.get(memos_path(card_flow, card["node_key"]))
    empty = client.get(memos_path(card_flow, keys["b"]))

    assert listed.status_code == 200
    assert [m["title"] for m in listed.json()["memos"]] == ["One", "Two", "Three"]
    assert empty.status_code == 200 and empty.json()["memos"] == []


def test_change_updates_only_the_given_fields(client, card_flow, card, memo):
    changed = client.patch(f"/api/v1/flows/{card_flow['group_id']}/nodes/{card['node_key']}/memos/{memo['memo_id']}",
                           json={"ai_ref": True})

    assert changed.status_code == 200, changed.text
    body = changed.json()["memo"]
    assert (body["title"], body["body"], body["ai_ref"]) == ("Port", "Use 8080.", True)
    assert body["updated_by"] is not None


def test_deleted_memo_is_gone_from_the_list(client, card_flow, card, memo):
    deleted = client.delete(f"/api/v1/flows/{card_flow['group_id']}/nodes/{card['node_key']}/memos/{memo['memo_id']}")
    listed = client.get(memos_path(card_flow, card["node_key"]))

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True and deleted.json()["memo_id"] == memo["memo_id"]
    assert listed.json()["memos"] == []


@pytest.mark.parametrize("body, expected", [
    ({}, ("title", "required")),
    ({"title": "   "}, ("title", "required")),
    ({"title": "x" * 201}, ("title", "too_long")),
    ({"title": "a\tb"}, ("title", "invalid_text")),
    ({"title": 3}, ("title", "not_a_text")),
    ({"title": "T", "body": "x" * 20001}, ("body", "too_long")),
    ({"title": "T", "ai_ref": "yes"}, ("ai_ref", "not_a_bool")),
    ({"title": "T", "color": "red"}, ("color", "unknown_field")),
    (["T"], ("body", "not_an_object")),
])
def test_create_with_a_bad_body_is_refused(client, card_flow, card, body, expected):
    response = client.post(memos_path(card_flow, card["node_key"]), json=body)

    assert response.status_code == 422, response.text
    assert code_of(response) == "invalid_request"
    assert expected in reasons_of(response)


@pytest.mark.parametrize("body, expected", [
    ({}, ("body", "no_change")),
    ({"title": ""}, ("title", "required")),
    ({"memo_id": "m"}, ("memo_id", "unknown_field")),
])
def test_change_with_a_bad_body_is_refused(client, card_flow, card, memo, body, expected):
    response = client.patch(f"{memos_path(card_flow, card['node_key'])}/{memo['memo_id']}", json=body)

    assert response.status_code == 422, response.text
    assert expected in reasons_of(response)


def test_memo_routes_refuse_an_anonymous_caller(api_client, card_flow, card, memo):
    anonymous = api_client()
    path = memos_path(card_flow, card["node_key"])

    assert anonymous.get(path).status_code == 401
    assert anonymous.post(path, json={"title": "T"}).status_code == 401
    assert anonymous.patch(f"{path}/{memo['memo_id']}", json={"title": "T"}).status_code == 401
    assert anonymous.delete(f"{path}/{memo['memo_id']}").status_code == 401


def test_outsider_can_neither_read_nor_write_memos(api_client, card_flow, card, memo, outsider):
    other_client = api_client(outsider)
    path = memos_path(card_flow, card["node_key"])

    listed = other_client.get(path)
    created = other_client.post(path, json={"title": "T"})

    assert listed.status_code == 403, listed.text
    assert created.status_code == 403, created.text


def test_viewer_reads_memos_but_cannot_change_them(api_client, client, card_flow, card, memo, viewer):
    viewer_client = api_client(viewer)
    path = memos_path(card_flow, card["node_key"])

    listed = viewer_client.get(path)
    created = viewer_client.post(path, json={"title": "T"})
    changed = viewer_client.patch(f"{path}/{memo['memo_id']}", json={"title": "T"})
    deleted = viewer_client.delete(f"{path}/{memo['memo_id']}")

    assert listed.status_code == 200 and len(listed.json()["memos"]) == 1
    assert [r.status_code for r in (created, changed, deleted)] == [403, 403, 403]
    assert {code_of(r) for r in (created, changed, deleted)} == {"flow_access_denied"}
    assert client.get(path).json()["memos"][0]["title"] == "Port"


def test_memos_of_an_unknown_card_are_not_found(client, card_flow, card):
    path = memos_path(card_flow, "gn_missing")

    listed = client.get(path)
    created = client.post(path, json={"title": "T"})

    assert listed.status_code == 404 and code_of(listed) == "node_not_found"
    assert created.status_code == 404 and code_of(created) == "node_not_found"


def test_unknown_memo_is_not_found(client, card_flow, card):
    path = f"{memos_path(card_flow, card['node_key'])}/memo_missing"

    changed = client.patch(path, json={"title": "T"})
    deleted = client.delete(path)

    assert changed.status_code == 404 and code_of(changed) == "memo_not_found"
    assert deleted.status_code == 404 and code_of(deleted) == "memo_not_found"


def test_memo_of_another_card_is_not_found_through_this_card(client, card_flow, keys, memo):
    response = client.delete(f"{memos_path(card_flow, keys['b'])}/{memo['memo_id']}")

    assert response.status_code == 404 and code_of(response) == "memo_not_found"


def test_memos_of_an_unknown_flow_are_not_found(client, card_flow, card):
    response = client.get(f"/api/v1/flows/{card_flow['group_id']}x/nodes/{card['node_key']}/memos")

    assert response.status_code == 404, response.text


def test_memo_writes_on_a_disposed_flow_are_refused(client, card_flow, card, memo):
    path = memos_path(card_flow, card["node_key"])
    assert process.dispose_group(card_flow["group_id"], "other", "Dropped")["status"] == "success"

    created = client.post(path, json={"title": "Late"})
    changed = client.patch(f"{path}/{memo['memo_id']}",
                           json={"title": "Late"})
    deleted = client.delete(f"{path}/{memo['memo_id']}")
    listed = client.get(path)

    assert [r.status_code for r in (created, changed, deleted)] == [409, 409, 409]
    assert {code_of(r) for r in (created, changed, deleted)} == {"flow_disposed"}
    assert [m["title"] for m in listed.json()["memos"]] == ["Port"]
