"""A chat with cards is told how to ask for a test evidence delete in every mode, reading mode too:
the CLI path in its final mention, the API path in the tool it is offered and that tool's prompt hint."""
import os

import pytest

from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.invoke.engine import worker_launch
from flowgate.ai.prompt import invoke_mention, terminal_prompt
from flowgate.interaction.chat.runtime import evidence_delete_tools
from testkit import seed

BASE = "https://example.invalid/flowgate/api/v1"
# (source_access, command_access) of the chat token: reading, edit, execute.
MODES = {"read": ("read", None), "edit": ("read_write", None), "execute": ("read", "execute")}
# ``chat_command_access`` the admission sets on the API run of the same modes.
RUN_ACCESS = {"read": None, "edit": "edit", "execute": "execute"}


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a chat run may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


@pytest.mark.parametrize("mode", MODES)
def test_cli_chat_mention_carries_the_evidence_delete_request(flow, chat, admin_user, mode):
    source_access, command_access = MODES[mode]
    token = seed.tokens.issue_worker_token(chat, admin_user, action_scope="chat")
    mention = invoke_mention.build_conversation_mention(
        doc_id=chat["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token=token["raw_token"], token_id=token["token_id"], api_base_url=BASE, user_id=admin_user["user_id"],
        source_access=source_access, command_access=command_access, one_shot_claimed=False,
        command_execution=True, locale="ko")

    assert terminal_prompt.split(str(mention))[1].get("mention"), "not the template mention a live chat gets"
    # What a CLI provider is handed (the worker's provider boundary).
    prompt = worker_launch._provider_prompt({"action_scope": "chat"}, {"exec_type": "cli"}, str(mention))

    assert "## Test evidence delete request" in prompt
    assert "Reading mode can request too." in prompt
    assert f"POST {BASE}/evidence-delete-requests" in prompt
    # The self-check of test cases is told only where it can be asked for.
    assert (f"POST {BASE}/case-self-checks" in prompt) is (mode != "read")


@pytest.mark.parametrize("mode", MODES)
def test_api_chat_run_is_offered_the_evidence_delete_tool_and_its_hint(flow, mode):
    access = RUN_ACCESS[mode]
    run = {"action_scope": "chat", "group_id": flow["group_id"],
           "chat_command_access": access, "chat_command_capability": access is not None}

    tools = chat_run_hooks.chat_tools(run)
    hints = [str(tool["prompt_hint"]) for tool in tools
             if tool.get("prompt_visible", True) and tool.get("prompt_hint")]

    offered = [tool for tool in tools if tool["name"] == evidence_delete_tools.TOOL_NAME]
    assert len(offered) == 1 and offered[0].get("prompt_visible", True)
    assert "reading mode may ask too" in offered[0]["description"]
    assert evidence_delete_tools.PROMPT_HINT in hints and "reading mode too" in evidence_delete_tools.PROMPT_HINT
