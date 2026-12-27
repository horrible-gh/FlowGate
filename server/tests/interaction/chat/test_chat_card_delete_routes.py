"""DELETE /api/v2/chat/flows/{flow_id}/nodes/{node_key}: a chat deletes a card nobody used from its Flow's draft."""
import pytest

from testkit.seed import flow_graph

ASKED = {"user_words": "look at  the repository"}     # words of the first message of the chat (``live_chat``)


@pytest.fixture
def laid(worker_client, flow_id, root_doc):
    """The answer of the chat placing one test card (``T``, "Build report") with the layout it chose."""
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={
        "cards": [{"label": "Build report", "doc_type": "T"}], "layout": {"preference": "horizontal"}})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def laid_key(laid):
    return laid["cards"][0]["node_key"]


def test_a_card_nobody_used_is_deleted_and_its_neighbours_are_joined(worker_client, flow_id, laid, laid_key, draft_of):
    root_key, gate_key = laid["root"]["node_key"], laid["gate"]["node_key"]

    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{laid_key}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True and body["flow_id"] == flow_id and body["node_key"] == laid_key
    assert body["label"] == "Build report" and body["discarded_first"] is False
    assert [(joined["source"], joined["target"]) for joined in body["joined"]] == [(root_key, gate_key)]
    draft = draft_of()
    assert laid_key not in {node["node_key"] for node in draft["nodes"]}
    assert (root_key, gate_key) in {(edge["source"], edge["target"]) for edge in draft["edges"]}


def test_the_confirm_card_a_placement_added_is_deleted_in_the_same_answer(worker_client, flow_id, laid, draft_of):
    gate_key = laid["gate"]["node_key"]

    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{gate_key}")

    assert response.status_code == 200, response.text
    assert gate_key not in {node["node_key"] for node in draft_of()["nodes"]}


def test_a_card_that_was_there_stays_unless_the_user_asked(worker_client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r a s b"])
    path = f"/api/v2/chat/flows/{flow['group_id']}/nodes/{keys['a']}"

    for sent in ({}, {"json": {}}, {"json": {"user_words": " "}}, {"json": {"user_words": "delete the card"}}):
        refused = worker_client.delete(path, **sent)
        assert refused.status_code == 422, refused.text
        error = refused.json()["error"]
        assert error["code"] == "chat_delete_not_asked" and error["params"]["node_keys"] == [keys["a"]]
        assert "user_words" in error["params"]["next"]
    assert flow_graph.chart(flow, keys)[0] == {"r>a", "a>s", "s>b"}

    assert worker_client.delete(path, json=ASKED).status_code == 200
    assert flow_graph.chart(flow, keys)[0] == {"r>s", "s>b"}


def test_a_card_of_an_earlier_answer_stays_unless_the_user_asked(live_chat, api_client, edit_run, worktree_flow,
                                                                 worktree_chat, laid_key):
    edit_run.finish()
    later = api_client(token=live_chat(worktree_flow, worktree_chat).token)

    response = later.delete(f"/api/v2/chat/flows/{worktree_flow['group_id']}/nodes/{laid_key}")

    assert (response.status_code, response.json()["error"]["code"]) == (422, "chat_delete_not_asked")


@pytest.mark.parametrize("body", [["words"], {"user_words": 3}, {"reason": "room"}])
def test_a_body_that_does_not_fit_deletes_nothing(worker_client, flow_id, laid_key, body):
    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{laid_key}", json=body)

    assert (response.status_code, response.json()["error"]["code"]) == (422, "invalid_request")


def test_the_start_card_cannot_be_deleted(worker_client, flow_id, laid, draft_of):
    root_key = laid["root"]["node_key"]

    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{root_key}")

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "chat_card_started"
    assert "requirement_card" in error["params"]["reasons"]
    assert root_key in {node["node_key"] for node in draft_of()["nodes"]}


def test_a_card_that_started_cannot_be_deleted(client, worker_client, flow_id, laid_key):
    started = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={"allow_instruction_ai": True})
    assert started.status_code == 201, started.text

    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{laid_key}")

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "chat_card_started"
    assert error["params"]["node_key"] == laid_key and error["params"]["reasons"]
    canvas = client.get(f"/api/v1/flows/{flow_id}/canvas")
    assert canvas.status_code == 200, canvas.text
    assert laid_key in {node["node_key"] for node in canvas.json()["nodes"]}


def test_a_card_inside_a_subflow_is_deleted_and_the_main_canvas_stays(client, worker_client, flow, admin_user):
    keys = flow_graph.with_subflow(flow, admin_user)

    def drawn(**canvas) -> tuple[set, set]:
        response = client.get(f"/api/v1/flows/{flow['group_id']}/canvas", params={"view": "draft", **canvas})
        assert response.status_code == 200, response.text
        return ({node["node_key"] for node in response.json()["nodes"]},
                {(edge["source"], edge["target"]) for edge in response.json()["edges"]})

    main = drawn()
    assert keys["x"] in drawn(subflow=keys["s"])[0]

    response = worker_client.delete(f"/api/v2/chat/flows/{flow['group_id']}/nodes/{keys['x']}", json=ASKED)

    assert response.status_code == 200, response.text
    assert drawn() == main
    assert {(keys["r"], keys["s"]), (keys["s"], keys["b"])} <= main[1]
    assert drawn(subflow=keys["s"]) == ({keys["start"], keys["end"]}, {(keys["start"], keys["end"])})


def test_a_subflow_is_deleted_with_the_cards_inside_and_their_number(worker_client, flow, admin_user):
    keys = flow_graph.with_subflow(flow, admin_user, inner=("x", "y"), loose=("z",))

    response = worker_client.delete(f"/api/v2/chat/flows/{flow['group_id']}/nodes/{keys['s']}", json=ASKED)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["deleted"], body["node_key"], body["label"]) == (True, keys["s"], "Subflow s")
    assert body["removed_card_count"] == 3 and len(body["removed_node_keys"]) == 6
    assert flow_graph.chart(flow, keys) == ({"r>b"}, set())


@pytest.mark.parametrize("name", ["start", "end"])
def test_the_start_and_end_card_of_a_subflow_cannot_be_deleted(worker_client, flow, admin_user, name):
    keys = flow_graph.with_subflow(flow, admin_user)

    response = worker_client.delete(f"/api/v2/chat/flows/{flow['group_id']}/nodes/{keys[name]}")

    assert response.status_code == 409, response.text
    assert response.json()["error"]["params"]["reasons"] == ["subflow_card"]


def test_an_unknown_card_is_not_found(worker_client, flow_id, laid):
    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/n99")

    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "node_not_found"


def test_a_reading_mode_chat_deletes_nothing(api_client, read_run, flow_id):
    reader_client = api_client(token=read_run.token)

    response = reader_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/n1")

    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "chat_read_mode_forbidden"


def test_a_delete_without_a_token_is_unauthorized(anonymous_client, flow):
    response = anonymous_client.delete(f"/api/v2/chat/flows/{flow['group_id']}/nodes/n1")

    assert response.status_code == 401
