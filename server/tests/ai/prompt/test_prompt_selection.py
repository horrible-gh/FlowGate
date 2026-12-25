"""Guidance chosen from facts: the chat situation read, the tool descriptor selection and the help block."""
import re

import pytest
from fastapi import HTTPException

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.prompt import prompt_selection as selection
from flowgate.ai.prompt.blocks.compose import guidance
from flowgate.ai.prompt.blocks.matrix import Facts, select
from flowgate.interaction.help import visibility
from testkit import questions, seed

BASE = "http://testserver/flowgate/api/v1"
WRITE_TOOLS = {"place_flow_cards", "move_flow_cards", "start_flow_run", "set_card_roles", "revise_card_document",
               "revise_document_by_id", "create_new_document", "retry_flow_card", "restart_flow_run"}
TOOL_NAMES = sorted(WRITE_TOOLS | {"read_flow_recovery_basis", "answer_card_question", "list_card_questions",
                                   "get_ai_options", "get_card_roles", "read_card_document",
                                   "read_document_by_id", "read_flow_canvas", "request_attachment_upload",
                                   "discard_flow_card", "run_command"})


def tools():
    return [{"name": name, "description": f"original {name}", "schema": {"type": "object"},
             "handler": (lambda run, data: ("ok", {})), "prompt_hint": "original hint",
             "cli_mention": (lambda base, token: "original section")} for name in TOOL_NAMES]


def visible(situation):
    return {tool["name"] for tool in selection.select_chat_guidance(tools(), situation) if tool["prompt_visible"]}


def test_group_less_situation_reads_nothing_and_keeps_only_the_granted_write_flag():
    assert selection.chat_situation(None, can_write=True) == selection.ChatSituation(True, None, None)
    assert selection.chat_situation("", can_write="yes") == selection.ChatSituation(False, None, None)


def test_flow_without_questions_or_run_is_known_empty(flow):
    situation = selection.chat_situation(flow["group_id"], can_write=False)

    assert situation == selection.ChatSituation(can_write=False, unanswered=False, current_run=False)


def test_open_card_question_makes_the_chat_unanswered(flow, document, admin_user):
    questions.ask(document, admin_user, "Which port serves metrics?")

    assert selection.chat_situation(flow["group_id"]).unanswered is True


def test_a_conversation_takes_no_question_so_the_chat_stays_answered(flow, conversation, admin_user):
    with pytest.raises(HTTPException) as refused:
        questions.ask(conversation, admin_user, "What should we discuss?")

    assert refused.value.status_code == 400
    assert selection.chat_situation(flow["group_id"]).unanswered is False


@pytest.mark.parametrize("situation,expected", [
    (selection.ChatSituation(False, False, False),
     {"get_ai_options", "get_card_roles", "read_card_document", "read_document_by_id", "list_card_questions",
      "read_flow_canvas", "request_attachment_upload", "discard_flow_card", "run_command"}),
    (selection.ChatSituation(False, True, None),
     {"get_ai_options", "get_card_roles", "read_card_document", "read_document_by_id", "list_card_questions",
      "read_flow_canvas", "request_attachment_upload", "discard_flow_card", "run_command", "answer_card_question",
      "read_flow_recovery_basis"}),
    (selection.ChatSituation(True, False, False),
     {"get_ai_options", "get_card_roles", "read_card_document", "read_document_by_id", "list_card_questions",
      "read_flow_canvas", "request_attachment_upload", "discard_flow_card", "run_command", "place_flow_cards",
      "move_flow_cards", "start_flow_run", "set_card_roles", "revise_card_document", "revise_document_by_id",
      "create_new_document"}),
    (selection.ChatSituation(True, True, True), set(TOOL_NAMES)),
])
def test_tool_visibility_follows_write_grant_and_stored_state(situation, expected):
    assert visible(situation) == expected


def test_selection_copies_descriptors_and_never_touches_handlers():
    original = tools()

    chosen = selection.select_chat_guidance(original, selection.ChatSituation(True, True, True))

    for before, after in zip(original, chosen):
        assert "prompt_visible" not in before and before["description"] == f"original {before['name']}"
        assert after["handler"] is before["handler"] and after["schema"] is before["schema"]


@pytest.mark.parametrize("name,leaf", [
    ("place_flow_cards", "cards/place"), ("start_flow_run", "cards/run"), ("set_card_roles", "cards/roles"),
    ("revise_card_document", "documents/edit"), ("revise_document_by_id", "documents/edit_by_id"),
    ("create_new_document", "documents/edit_by_id"), ("retry_flow_card", "conversation/recovery"),
    ("restart_flow_run", "conversation/recovery"), ("move_flow_cards", "cards/subflow"),
])
def test_write_tool_points_at_its_help_leaf_instead_of_carrying_the_contract(name, leaf):
    tool = next(t for t in selection.select_chat_guidance(tools(), selection.ChatSituation(True, True, True))
                if t["name"] == name)

    assert tool["description"] == f"{name}: before use, call read_help with item={leaf}. Report errors honestly."
    assert "prompt_hint" not in tool and "cli_mention" not in tool


def test_read_tool_descriptions_are_replaced_by_the_short_form():
    chosen = {t["name"]: t for t in selection.select_chat_guidance(tools(), selection.ChatSituation(False, False, False))}

    assert chosen["get_ai_options"]["description"] == "Read available AI options and role groups for this Flow."
    assert "prompt_hint" not in chosen["get_ai_options"]
    assert chosen["read_flow_recovery_basis"]["description"].startswith("Read the Flow or card input basis.")
    assert chosen["run_command"]["description"] == "original run_command"


@pytest.mark.parametrize("unanswered,hinted", [(False, False), (True, True), (None, True)])
def test_question_tools_hint_only_while_questions_may_be_open(unanswered, hinted):
    chosen = {t["name"]: t for t in selection.select_chat_guidance(
        tools(), selection.ChatSituation(False, unanswered, False))}

    listing = chosen["list_card_questions"]
    assert ("prompt_hint" in listing) is hinted
    if hinted:
        assert "read_help with item=cards/questions" in listing["prompt_hint"]
    assert listing["description"].startswith("List questions on this Flow;")
    answer = chosen["answer_card_question"]
    assert answer["description"].startswith("Answer a card question before submitting the turn.")
    assert answer["prompt_visible"] is hinted


@pytest.mark.parametrize("name,can_write,unanswered,expected", [
    ("get_ai_options", False, False,
     [f"GET {BASE}/help/items/cards/ai_options", f"GET {BASE}/help/items/cards/roles"]),
    ("get_ai_options", True, False,
     [f"GET {BASE}/help/items/cards/ai_options", f"GET {BASE}/help/items/cards/roles",
      f"GET {BASE}/help/items/cards/place", f"GET {BASE}/help/items/cards/run"]),
    ("read_card_document", False, False, [f"GET {BASE}/help/items/documents/access"]),
    ("read_card_document", True, False,
     [f"GET {BASE}/help/items/documents/access", f"GET {BASE}/help/items/documents/edit",
      f"GET {BASE}/help/items/documents/edit_by_id"]),
    ("read_flow_recovery_basis", False, False, [f"GET {BASE}/help/items/conversation/recovery"]),
    ("read_flow_canvas", False, False, [f"GET {BASE}/help/items/cards/state"]),
    ("request_attachment_upload", False, False, [f"GET {BASE}/help/items/attachments/upload_request"]),
    ("list_card_questions", False, False, [f"GET {BASE}/help/items/cards/questions"]),
    ("list_card_questions", False, True,
     [f"GET {BASE}/help/items/cards/questions",
      "Read card-question help and answer pending Q BEFORE you submit your turn."]),
])
def test_cli_section_is_a_list_of_help_addresses(name, can_write, unanswered, expected):
    chosen = {t["name"]: t for t in selection.select_chat_guidance(
        tools(), selection.ChatSituation(can_write, unanswered, False))}

    section = chosen[name]["cli_mention"](BASE + "/", "tok")

    assert section.splitlines() == expected


def test_card_discard_section_names_the_modes_that_may_discard():
    chosen = {t["name"]: t for t in selection.select_chat_guidance(tools(), selection.ChatSituation())}

    section = chosen["discard_flow_card"]["cli_mention"](BASE, "tok")

    assert section == ("Card discard or its cancel (execute, edit and edit-once chats; never reading mode): "
                       f"GET {BASE}/help/items/cards/state")


@pytest.mark.parametrize("kind", ["new", "edit", "review", "workflow", "sequence", "chat", "answer"])
def test_help_block_lists_only_selected_leaves_and_ends_with_the_credential(kind):
    text = guidance(BASE + "/", "tok-1", kind=kind, can_write=False, unanswered=True, current_run=True)

    lines = text.splitlines()
    assert lines[:2] == ["## Help", "---"] and lines[-1] == "Authorization: Bearer tok-1"
    leaves = [re.fullmatch(rf"GET {re.escape(BASE)}/help/items/([a-z_/]+)", line).group(1) for line in lines[2:-1]]
    assert set(leaves) <= set(select(Facts(kind, False, True, True)))


def test_read_chat_help_block_drops_the_write_leaves():
    text = guidance(BASE, "tok", kind="chat", can_write=False, unanswered=False, current_run=False)

    listed = {line[len(f"GET {BASE}/help/items/"):] for line in text.splitlines() if line.startswith("GET ")}
    assert not listed & {"documents/edit", "cards/place", "cards/roles", "cards/run", "cards/questions",
                         "conversation/recovery"}


PERSONAS = {"chat": ("conversation", "chat"), "edit": ("document", "edit"), "review": ("document", "review"),
            "new": ("document", "new")}


@pytest.mark.parametrize("persona", sorted(PERSONAS))
def test_every_selected_help_link_opens_for_the_calling_token(persona, api_client, conversation, document, admin_user):
    holder, scope = PERSONAS[persona]
    issued = seed.tokens.issue_worker_token(conversation if holder == "conversation" else document, admin_user,
                                            action_scope=scope)
    context = visibility.resolve_context(token_service.verify(issued["raw_token"]), "ko", BASE)
    text = guidance(BASE, issued["raw_token"], kind=scope, can_write=False, unanswered=True, current_run=True,
                    context=context)
    leaves = re.findall(r"/help/items/([a-z_/]+)", text)
    worker = api_client(token=issued["raw_token"])

    assert leaves
    for leaf in leaves:
        response = worker.get("/api/v1/help/items/" + leaf)
        assert response.status_code == 200, (persona, leaf, response.text)
        assert response.json().get("form") == "content", (persona, leaf)
