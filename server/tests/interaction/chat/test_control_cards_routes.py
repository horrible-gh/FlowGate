"""POST /api/v2/chat/flows/{flow_id}/cards and /runs: a chat places cards on its Flow's draft and starts the run.
Its card delete on a running Flow (``delete_tools``) discards the card and hands on the starts that settlement asks for."""
from types import SimpleNamespace

import pytest

from testkit.fakes import infra_db
from testkit.fakes.flow_graph import ai_starts  # noqa: F401 -- fixture
from testkit.seed import conversations, flow_card, flow_graph, workspace_conversation


def test_placed_cards_stay_in_the_draft_and_the_second_joins_the_chain_of_the_first(worker_client, flow_id, root_doc, draft_of):
    first = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{"label": "Build report", "doc_type": "T"}],
                                                                                    "layout": {"direction": "horizontal"}})
    assert first.status_code == 201, first.text
    body = first.json()
    card = body["cards"][0]
    assert body["ok"] is True and body["flow_id"] == flow_id and card["label"] == "Build report" and card["doc_type"] == "T"
    assert body["root"]["doc_id"] == root_doc["doc_id"] and body["root"]["created"] is True
    assert body["gate"]["created"] is True and body["draft_version"] >= 1
    labels = {node["node_key"]: (node.get("graph_node") or {}).get("label") for node in draft_of()["nodes"]}
    assert labels.get(card["node_key"]) == "Build report", labels
    assert body["gate"]["node_key"] in labels and body["root"]["node_key"] in labels

    second = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{"label": "Write tests", "doc_type": "TS"}]})

    assert second.status_code == 201, second.text
    key = second.json()["cards"][0]["node_key"]
    draft = draft_of()
    assert (card["node_key"], key) in {(edge["source"], edge["target"]) for edge in draft["edges"]}, draft["edges"]
    assert {card["node_key"], key} <= {node["node_key"] for node in draft["nodes"]}


def test_a_placed_test_card_comes_with_its_card_scenario(worker_client, flow_id, root_doc):
    from flowgate.delivery.verify.repository import scenario_store

    placed = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={
        "cards": [{"label": "Write tests", "doc_type": "TS"}], "layout": {"direction": "horizontal"}})

    assert placed.status_code == 201, placed.text
    card = placed.json()["cards"][0]
    row = scenario_store.get_scenario_for_card(flow_id, card["node_key"])
    assert row is not None and card["scenario_id"] == row["scenario_id"]
    assert card["scenario"]["doc_id"] == row["anchor_doc_id"]
    assert card["scenario_api"]["cases"].endswith(f"/test-scenarios/{row['scenario_id']}/cases")


@pytest.mark.parametrize("spoken, header, title", [
    ("ko", None, "버그"), ("en", None, "Bug"), ("ja", None, "バグレポート"), (None, None, "버그"), ("en", "ja", "バグレポート")])
def test_a_bug_start_card_is_named_in_the_language_of_the_chat(worker_client, flow_id, say_later, spoken, header, title):
    say_later("Place a bug start card.", locale=spoken)
    say_later("Placing it.", speaker="ai")

    placed = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{"doc_type": "B"}]},
                                headers={"X-Locale": header} if header else {})

    assert placed.status_code == 201, placed.text
    card = placed.json()["cards"][0]
    assert flow_card.document(card["requirement"]["doc_id"])["title"] == title


def test_a_card_placed_after_an_unknown_anchor_is_refused(worker_client, flow_id, placed):
    refused = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{"label": "y"}], "after": "n99"})

    assert refused.status_code == 404, refused.text
    assert refused.json()["error"]["code"] == "chat_cards_anchor_unknown"


def test_without_an_anchor_a_chat_with_two_places_to_insert_must_name_one(worker_client, flow_id, placed, draft_of):
    root_key = placed["root"]["node_key"]
    side = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards",
                              json={"cards": [{"label": "Side branch", "doc_type": "T"}], "after": root_key})
    assert side.status_code == 201, side.text

    ambiguous = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{"label": "Which one?", "doc_type": "T"}]})

    assert ambiguous.status_code == 409, ambiguous.text
    assert ambiguous.json()["error"]["code"] == "chat_cards_anchor_ambiguous"
    candidates = ambiguous.json()["error"]["params"]["candidates"]
    assert sorted(candidates) == sorted([placed["cards"][0]["node_key"], side.json()["cards"][0]["node_key"]]), candidates
    named = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards",
                               json={"cards": [{"label": "Which one?", "doc_type": "T"}], "after": candidates[0]})
    assert named.status_code == 201, named.text
    assert named.json()["cards"][0]["node_key"] in {node["node_key"] for node in draft_of()["nodes"]}


def test_a_discarded_confirm_card_is_passed_over_and_cannot_be_named_as_anchor(worker_client, flow_id, placed, draft_of,
                                                                              admin_user):
    from flowgate.flow.card.settings import repository as card_settings
    from flowgate.flow.graph.run import discard
    work, gate = placed["cards"][0]["node_key"], placed["gate"]["node_key"]
    card_settings.put(flow_id, gate, discard.FIELD, True, admin_user["user_id"])

    named = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards",
                               json={"cards": [{"label": "Next", "doc_type": "T"}], "after": gate})
    unnamed = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{"label": "Next", "doc_type": "T"}]})

    assert named.status_code == 409, named.text
    error = named.json()["error"]
    assert (error["code"], error["params"]["node_keys"]) == ("graph_discarded_card_link", [gate])
    assert unnamed.status_code == 201, unnamed.text
    key = unnamed.json()["cards"][0]["node_key"]
    arrows = {(edge["source"], edge["target"]) for edge in draft_of()["edges"]}
    assert {(work, gate), (work, key)} <= arrows
    assert not {arrow for arrow in arrows if gate in arrow} - {(work, gate)}


@pytest.mark.parametrize("save_fails", [False, True])
def test_deleting_a_card_of_a_running_flow_starts_what_still_waits_only_once_the_delete_is_saved(
        store, flow, admin_user, storage_root, ai_starts, save_fails):  # noqa: F811
    from flowgate.flow.graph.run import discard
    from flowgate.interaction.chat.control import delete_tools
    keys = flow_graph.working_line(flow, admin_user, 2)["keys"]
    flow_graph.start(flow, admin_user)
    words = "delete card b"              # the chat may delete a card that was there only when its user asked
    chat_doc_id = flow_card.conversation_doc_id(conversations.create_conversation(flow, admin_user))
    workspace_conversation.add_user_turn({"doc_id": chat_doc_id}, admin_user, words)
    asked = len(ai_starts.jobs)          # nobody took the start of card a up, so every settlement asks for it again
    scope = SimpleNamespace(user_id=admin_user["user_id"], project_id=flow["project_id"], chat_mode="edit")
    caller = SimpleNamespace(chat_doc_id=chat_doc_id, scope=scope, token={}, run=None,
                             group={"group_id": flow["group_id"], "project_id": flow["project_id"]})

    if save_fails:
        refused = infra_db.refuse_in_driver(store, "DELETE FROM graph_draft_nodes", "no space left")
        with pytest.raises(Exception, match="no space left"):
            delete_tools.change(caller, keys["b"], body={"user_words": words})
        assert refused and discard.discarded(flow["group_id"]) == frozenset()
    else:
        assert delete_tools.change(caller, keys["b"], body={"user_words": words})["discarded_first"] is True

    assert ai_starts.node_keys == [keys["a"]] * (asked if save_fails else asked + 1)


def test_a_flow_without_a_root_or_a_card_can_neither_take_cards_nor_start(worker_client, flow_id):
    placed = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards",
                                json={"cards": [{"label": "x"}], "layout": {"direction": "horizontal"}})
    started = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={})

    assert placed.status_code == 409, placed.text
    assert placed.json()["error"]["code"] == "chat_cards_flow_empty"
    assert started.status_code == 404, started.text
    assert started.json()["error"]["code"] == "revision_not_found"


def test_start_refuses_what_is_not_ready_and_then_confirms_and_runs(client, worker_client, flow_id, card_key):
    missing = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={})
    stale = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs",
                               json={"allow_instruction_ai": True, "expected_context": {"flow_id": flow_id, "run_id": "old"}})

    assert missing.status_code == 409, missing.text
    assert missing.json()["error"]["code"] == "chat_run_instruction_missing"
    assert missing.json()["error"]["params"]["node_keys"] == [card_key]
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "recovery_context_changed"
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={"allow_instruction_ai": True})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True and body["flow_id"] == flow_id and body["confirmed_revision_no"] >= 1
    assert body["run"]["run_id"] and isinstance(body["waiting"], list) and "followup" in body
    current = client.get(f"/api/v1/flows/{flow_id}/runs/current")
    assert current.status_code == 200 and current.json()["run"]["run_id"] == body["run"]["run_id"], current.text
