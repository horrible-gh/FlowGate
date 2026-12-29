"""DELETE /api/v2/chat/flows/{flow_id}/nodes/{node_key}: a chat deletes a card nobody used from its Flow's draft, one that
was there only when the user asked."""
from testkit.seed import flow_graph

ASKED = {"user_words": "look at  the repository"}     # words of the first message of the chat (``live_chat``)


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
