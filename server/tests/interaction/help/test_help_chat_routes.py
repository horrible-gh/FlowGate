import json

import pytest

CHAT_LEAVES = ("cards/place", "cards/run", "cards/roles", "cards/questions", "conversation/recovery",
               "conversation/turn", "documents/edit", "documents/edit_by_id")
REMOVED_FLAT_NAMES = ("chat_control", "chat_recovery", "chat_turn", "chat_questions", "chat_documents",
                      "document_access", "document_attachments", "group_documents", "changed_files_format",
                      "test_commands", "tr_self_check", "doc_type")


def names_of(client) -> list:
    return [item["name"] for item in client.get("/api/v1/help").json()["items"]]


@pytest.mark.parametrize("mode", ["read", "execute", "edit"])
def test_chat_help_is_the_same_documentation_in_every_chat_mode(chat_client, mode):
    client = chat_client(mode=mode)

    index = client.get("/api/v1/help").json()
    bulk = client.get("/api/v1/help?items=" + ",".join(CHAT_LEAVES)).json()
    detail = client.get("/api/v1/help?detail=true").json()

    assert {"conversation", "documents", "cards"} <= {item["name"] for item in index["items"]}
    assert bulk["unavailable"] == [] and detail["unavailable"] == []
    assert {"cards", "conversation", "documents"} <= {item["name"] for item in detail["items"]}
    for position, leaf in enumerate(CHAT_LEAVES):
        answer = client.get("/api/v1/help/items/" + leaf)
        assert answer.status_code == 200, leaf
        content = answer.json()["content"]
        assert content and "help_url" not in content
        assert bulk["items"][position]["content"] == content
        assert client.get(f"/api/v1/help/items/{leaf}/unknown").status_code == 404


def test_chat_help_offers_the_read_tools_whatever_the_chat_mode_adds(chat_client):
    client = chat_client(mode="execute")

    tools = client.get("/api/v1/help/tools").json()
    children = client.get("/api/v1/help/items/source_tools").json()["children"]

    assert tools["kind"] == "read"
    assert {child["name"] for child in children} == {"read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview"}


def test_conversation_read_names_both_directions_and_that_backward_reads_cost_nothing(chat_client):
    content = chat_client().get("/api/v1/help/items/conversation/read").json()["content"]

    assert "before_seq" in content["request"] and "after_seq" in content["request"]
    assert "prev_before_seq" in content["response"] and "next_after_seq" in content["response"]


def test_cards_state_names_both_discard_addresses_of_this_flow(chat_client, flow):
    content = chat_client().get("/api/v1/help/items/cards/state").json()["content"]

    request = content["request"]
    address = f"/api/v2/chat/flows/{flow['group_id']}/nodes/{{node_key}}/discard"
    assert request["discard"].startswith("POST ") and request["discard"].endswith(address)
    assert request["discard_cancel"].startswith("DELETE ") and request["discard_cancel"].endswith(address)
    assert request["canvas"].startswith("GET ") and request["current_run"].startswith("GET ")
    assert "graph_discard_done_node" in content["errors"]
    for word in ("chat_mode", "edit_once", "read_only", "chat_read_mode_forbidden"):
        assert word in content["response"] + content["errors"], word


def test_the_discard_addresses_of_help_are_routes_the_server_serves(chat_client, client):
    request = chat_client().get("/api/v1/help/items/cards/state").json()["content"]["request"]

    for method, key in (("POST", "discard"), ("DELETE", "discard_cancel")):
        url = request[key].split(" ", 1)[1]
        path = url[url.index("/api/v2"):].replace("{node_key}", "no_such_card")
        response = client.request(method, path)
        assert response.status_code != 405, (method, path, response.text)


def test_card_help_names_the_routes_that_place_and_option_cards(chat_client, flow):
    client = chat_client()

    place = json.dumps(client.get("/api/v1/help/items/cards/place").json()["content"])
    options = json.dumps(client.get("/api/v1/help/items/cards/ai_options").json()["content"])

    assert f"/api/v2/chat/flows/{flow['group_id']}/cards" in place
    assert f"/api/v2/chat/flows/{flow['group_id']}/ai-options" in options


def test_attachment_request_rules_name_the_refusals_a_chat_can_meet(chat_client):
    content = chat_client().get("/api/v1/help/items/attachments/request_rules").json()["content"]

    assert "attachment_request_too_large" in content["errors"]
    assert "attachment_request_extension_blocked" in content["errors"]


@pytest.mark.parametrize("type_code,scope", [("TR", "edit"), ("P", "new"), ("TR", "review"), ("N", "edit")])
def test_worker_tokens_of_documents_never_get_the_chat_help(token_client, type_code, scope):
    client = token_client(type_code, scope=scope)

    index = client.get("/api/v1/help").json()
    bulk = client.get("/api/v1/help?items=" + ",".join(CHAT_LEAVES))

    names = {item["name"] for item in index["items"]}
    assert "conversation" not in names
    # F172-31: cards/test is open to every token; the chat card items stay hidden
    assert "cards" in names
    assert [c["name"] for c in client.get("/api/v1/help/items/cards").json()["children"]] == ["test"]
    assert "hidden" not in index
    assert bulk.status_code == 403, bulk.text
    unavailable = bulk.json()["unavailable"]
    assert {entry["name"] for entry in unavailable} == set(CHAT_LEAVES)
    assert {entry["http_status"] for entry in unavailable} == {403}


@pytest.mark.parametrize("name", REMOVED_FLAT_NAMES)
def test_removed_flat_help_names_are_unknown_for_every_worker_and_chat_token(token_client, chat_client, name):
    clients = [chat_client(mode="execute"), token_client("TR"), token_client("TR", scope="review"),
               token_client("P", scope="new")]

    for client in clients:
        assert client.get(f"/api/v1/help/items/{name}").status_code == 404
        assert client.get(f"/api/v1/help/items/{name}/anything").status_code == 404
        listed = client.get(f"/api/v1/help?items={name}")
        assert listed.status_code == 404
        assert listed.json()["unavailable"] == [{"name": name, "http_status": 404, "reason": "unknown_item"}]
        assert name not in names_of(client)


@pytest.mark.parametrize("mode", ["read", "execute", "edit"])
def test_chat_token_reads_the_ts_guide_directly_and_no_other_guide(chat_client, mode):
    # F172-34: the parent authoring_guide stays closed to a chat; the TS child alone opens, on its own address too.
    client = chat_client(mode=mode)

    guide = client.get("/api/v1/help/items/authoring_guide/TS")
    bulk = client.get("/api/v1/help?items=authoring_guide/TS")

    assert guide.status_code == 200, guide.text
    assert guide.json()["content"]["body"].strip()
    assert bulk.status_code == 200 and guide.json()["content"] == bulk.json()["items"][0]["content"]
    assert client.get("/api/v1/help/items/authoring_guide").status_code == 403
    for other in ("T", "TR", "N", "nope"):
        assert client.get(f"/api/v1/help/items/authoring_guide/{other}").status_code == 403, other
