"""What an AI's canvas read tells of a command card: how many commands it holds, the first one and how its last run
ended. The output of a command never goes along."""
import pytest

from flowgate.flow.graph.read import service
from testkit import seed
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture of live_chat
from testkit.fakes.interaction_chat import live_chat  # noqa: F401 -- fixture
from testkit.seed import card_commands


@pytest.fixture
def chat_flow(project, storage_root):
    return seed.flows.create_flow(project)


def test_a_chat_reads_the_commands_of_a_command_card(client, api_client, live_chat, chat_flow, admin_user):  # noqa: F811
    flow_id = chat_flow["group_id"]
    card = card_commands.command_card(chat_flow, admin_user)
    saved = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": [
        {"command": "python copy.py"}, {"command": "python check.py"}]})
    assert saved.status_code == 200, saved.text
    left = card_commands.left_running(chat_flow, card)
    chat = seed.conversations.create_conversation(chat_flow, admin_user)
    reader = api_client(token=live_chat(chat_flow, chat, mode="read_only").token)

    response = reader.get(f"/api/v2/ai/flows/{flow_id}/canvas")

    assert response.status_code == 200, response.text
    block = next(node for node in response.json()["nodes"] if node["node_key"] == card)["commands"]
    assert (block["count"], block["first"]) == (2, "python copy.py")
    assert (block["last_run"]["command_run_id"], block["last_run"]["status"]) == (left["command_run_id"], "running")
    assert set(block["last_run"]) <= set(service.COMMAND_RUN_FIELDS)


@pytest.mark.parametrize("row, expected", [
    ({"commands": {"count": 1, "first": "python a.py", "output": "token=abc", "last_run": {
        "status": "failed", "stopped_at": 1, "stdout_tail": "token=abc", "results": [{"stdout_tail": "token=abc"}]}}},
     {"commands": {"count": 1, "first": "python a.py", "last_run": {"status": "failed", "stopped_at": 1}}}),
    ({"commands": {"count": 0, "first": None, "last_run": None}},
     {"commands": {"count": 0, "first": None, "last_run": None}}),
    ({"commands": None}, {"commands": None}), ({}, {}),
], ids=["no output", "never ran", "not readable", "no command card"])
def test_only_the_named_fields_of_the_commands_are_sent(row, expected):
    assert service.commands(row) == expected
