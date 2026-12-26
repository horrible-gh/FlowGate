"""``GET /api/v2/ai/flows/{flow_id}/context`` and ``.../nodes/{node_key}``: the whole-Flow card read of a chat run and
its read of one card; a card's own AI and a plain token are refused."""
import pytest

from testkit import seed, wait
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture of live_chat
from testkit.fakes.interaction_chat import live_chat  # noqa: F401 -- fixture
from testkit.seed import documents, flow_graph, tokens


@pytest.fixture
def chat_flow(project, storage_root):
    return seed.flows.create_flow(project)


@pytest.fixture
def line(chat_flow, admin_user):
    """``root r -> a -> b`` confirmed; the stored node keys by alias."""
    return flow_graph.linear(chat_flow, admin_user, 2)["keys"]


@pytest.fixture
def reader(api_client, live_chat, chat_flow, admin_user, line):  # noqa: F811
    """Client of a live read-only chat run of ``chat_flow``."""
    chat = seed.conversations.create_conversation(chat_flow, admin_user)
    return api_client(token=live_chat(chat_flow, chat, mode="read_only").token)


def test_a_chat_reads_every_card_with_its_place_and_neighbours(reader, chat_flow, line):
    response = reader.get(f"/api/v2/ai/flows/{chat_flow['group_id']}/context")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["flow_id"] == chat_flow["group_id"] and body["chat_mode"] == "read_only"
    assert body["scope"]["kind"] == "group" and body["flow_name"]
    cards = {card["node_key"]: card for card in body["cards"]}
    assert {line["r"], line["a"], line["b"]} <= set(cards)
    assert cards[line["a"]]["prev"] == [line["r"]] and cards[line["a"]]["next"] == [line["b"]]
    assert cards[line["b"]]["prev"] == [line["a"]] and cards[line["b"]]["next"] == []
    assert {(edge["source"], edge["target"]) for edge in body["edges"]} == {(line["r"], line["a"]), (line["a"], line["b"])}
    assert body["flow"]["card_count"] == len(body["cards"]) and body["flow"]["layout"] is not None


def test_the_context_answers_which_cards_a_chat_may_delete(reader, chat_flow, line):
    response = reader.get(f"/api/v2/ai/flows/{chat_flow['group_id']}/context")

    assert response.status_code == 200, response.json()
    cards = {card["node_key"]: card for card in response.json()["cards"]}
    assert cards[line["a"]]["deletable"] is True and cards[line["a"]]["delete_refusal"] is None
    assert cards[line["r"]]["deletable"] is False
    assert cards[line["r"]]["delete_refusal"]["code"] == "chat_card_started"
    assert "requirement_card" in cards[line["r"]]["delete_refusal"]["reasons"]


def test_the_canvas_read_tells_that_the_screen_does_not_show_the_conversation(reader, chat_flow, line):
    response = reader.get(f"/api/v2/ai/flows/{chat_flow['group_id']}/canvas")

    assert response.status_code == 200, response.json()
    notes = {node.get("doc_type"): node.get("note") for node in response.json()["nodes"]}
    assert "does not show it" in notes.pop("CH")
    assert notes and set(notes.values()) == {None}


def test_the_context_takes_no_query(reader, chat_flow):
    response = reader.get(f"/api/v2/ai/flows/{chat_flow['group_id']}/context", params={"view": "latest"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_a_chat_reads_one_card_with_its_neighbours(reader, chat_flow, line):
    response = reader.get(f"/api/v2/ai/flows/{chat_flow['group_id']}/nodes/{line['a']}")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["flow_id"] == chat_flow["group_id"] and body["chat_mode"] == "read_only"
    assert body["card"]["node_key"] == line["a"] and body["canvas"]["node_key"] == line["a"]
    assert body["card"]["prev"] == [line["r"]] and body["card"]["next"] == [line["b"]]
    assert "scope_limited" not in body


def test_a_chat_cannot_read_a_card_the_flow_does_not_have(reader, chat_flow):
    response = reader.get(f"/api/v2/ai/flows/{chat_flow['group_id']}/nodes/no_such_card")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node_not_found"


def test_a_chat_cannot_read_a_card_of_another_flow(reader, project, line):
    other = seed.flows.create_flow(project)

    response = reader.get(f"/api/v2/ai/flows/{other['group_id']}/nodes/{line['a']}")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "flow_access_denied"


def test_a_chat_cannot_read_the_context_of_another_flow(reader, project):
    other = seed.flows.create_flow(project)

    response = reader.get(f"/api/v2/ai/flows/{other['group_id']}/context")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "flow_access_denied"


def test_a_read_without_a_token_is_unauthorized(api_client, flow):
    response = api_client().get(f"/api/v2/ai/flows/{flow['group_id']}/context")

    assert response.status_code == 401


def test_a_person_access_token_is_not_an_ai_token(client, flow):
    response = client.get(f"/api/v2/ai/flows/{flow['group_id']}/context")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_a_token_no_running_ai_run_holds_reads_nothing(api_client, flow, admin_user):
    document = documents.create_document(flow, admin_user)
    worker = api_client(token=tokens.issue_worker_token(document, admin_user)["raw_token"])

    response = worker.get(f"/api/v2/ai/flows/{flow['group_id']}/context")

    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "run_finished"


def test_a_card_ai_cannot_read_the_context_that_names_the_other_cards(api_client, project, storage_root, admin_user,
                                                                      ai_executor):
    from flowgate.ai.invoke.engine import runtime
    from flowgate.flow.graph.run.execution import store as ledger

    card_flow = seed.flows.create_flow(project)
    ai_executor.hold()
    flow_graph.working_line(card_flow, admin_user, 1)
    flow_graph.start(card_flow, admin_user)
    wait.until(lambda: ai_executor.calls, timeout=10, message="the card's AI never started")
    started = ai_executor.calls[0]["run"]
    started["graph_lease_token"] = ledger.acquire(started["graph_exec_id"], started["run_id"])

    try:
        response = api_client(token=started["raw_token"]).get(f"/api/v2/ai/flows/{card_flow['group_id']}/context")

        assert response.status_code == 403, response.json()
        assert response.json()["error"]["code"] == "flow_access_denied"
    finally:
        ai_executor.release()
        wait.until(lambda: not runtime.is_run_live(started["run_id"]), timeout=10)
