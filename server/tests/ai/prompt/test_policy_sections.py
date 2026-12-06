"""The user's policy sections (qa, report, test) in the instruction of a card work AI and of a chat AI."""
import pytest

from flowgate.ai.prompt import invoke_mention
from flowgate.ai.prompt.mention import service
from flowgate.workspace.question import policy as question_policy
from flowgate.workspace.question.repository import user_policy_sections
from testkit import seed

BASE = "http://testserver/flowgate/api/v1"
QA = "- the AI decides implementation details\n- ask before deleting production data"
REPORT = "- keep tables short\n- no code in reports"
TEST = "- run the tests related to the change yourself"
# Leading indentation (a Markdown code block), inner blank lines and trailing newlines / tabs.
QA_RAW = "    indented first line is a code block\n- item\n\n- item after a blank line\n\n"
REPORT_RAW = "\n  - leading blank line and indentation\t"
CARD_RULE = "When the card's explicit instruction (instruction or requirement document) conflicts with these policies"
CHAT_RULE = "When what the user explicitly asks in this conversation conflicts with these policies"
INLINE = "(the 'User policy' section of this instruction)"
HELP_ITEM = "(the policy block of the `notices` help item)"
OLD_HELP_LINK = "Before taking action or asking the user, read and follow their decision policy"


def block(label, body):
    return f"[{label}]\n{body}\n[{label} end]"


@pytest.fixture
def save_all(admin_user, write_policy):
    def save():
        write_policy(admin_user, "qa", QA)
        write_policy(admin_user, "report", REPORT)
        write_policy(admin_user, "test", TEST)

    return save


def section(text, header="User policy"):
    start = text.index(f"## {header}\n---\n") + len(f"## {header}\n---\n")
    end = text.find("\n\n## ", start)
    return text[start:] if end < 0 else text[start:end]


@pytest.fixture
def card(mention_args, admin_user):
    """``card(**over)``: the card work instruction of the Flow with the admin as the policy owner."""
    def build(**over):
        return service.build_mention(**{**mention_args, "locale": "en", **over,
                                        "card_token_rec": {"issued_to": admin_user["user_id"]}})

    return build


@pytest.fixture
def legacy_chat(flow, conversation, admin_user):
    """``legacy_chat(**over)``: the chat mention built without a usable token (the plain-text builder)."""
    def build(**over):
        args = dict(doc_id=conversation["doc_id"], project=flow["project_id"], module="none",
                    group_name=flow["group_id"], raw_token="not-a-real-token", token_id="tok-policy",
                    api_base_url=BASE, user_id=admin_user["user_id"], source_access="read", locale="en")
        return invoke_mention.build_conversation_mention(**{**args, **over})

    return build


@pytest.fixture
def template_chat(flow, conversation):
    """``template_chat(token, user, **over)``: the chat mention built from a live chat token (the template)."""
    def build(token, user, **over):
        args = dict(doc_id=conversation["doc_id"], project=flow["project_id"], module="none",
                    group_name=flow["group_id"], raw_token=token["raw_token"], token_id=token["token_id"],
                    api_base_url=BASE, user_id=user["user_id"], source_access="read", locale="en")
        return invoke_mention.build_conversation_mention(**{**args, **over})

    return build


@pytest.mark.parametrize("doc_type,present,absent", [
    ("TR", [QA, REPORT, TEST], []),
    ("D", [QA], [REPORT, TEST]),
    ("TS", [QA, TEST], [REPORT]),
])
def test_card_block_carries_the_sections_of_its_document_type(flow, admin_user, save_all, doc_type, present, absent):
    save_all()

    text = question_policy.prompt_block(admin_user["user_id"], flow["group_id"], card=True, doc_type=doc_type,
                                        locale="en")

    assert all(item in text for item in present) and not any(item in text for item in absent)
    assert CARD_RULE in text and "[User question policy]" in text


def test_card_block_follows_each_labelled_section_with_its_use_line(flow, admin_user, save_all):
    save_all()

    text = question_policy.prompt_block(admin_user["user_id"], flow["group_id"], card=True, doc_type="TR",
                                        locale="en")

    for label, body in (("User question policy", QA), ("User report policy", REPORT), ("User test policy", TEST)):
        assert block(label, body) in text
    assert "Follow this policy when you write a report." in text


def test_chat_block_carries_every_section_and_the_chat_rule(flow, admin_user, save_all):
    save_all()

    text = question_policy.prompt_block(admin_user["user_id"], flow["group_id"], locale="en")

    assert QA in text and REPORT in text and TEST in text and "[User report policy]" in text
    assert CHAT_RULE in text and CARD_RULE not in text


def test_a_user_who_wrote_no_policy_has_an_empty_block(flow, save_all):
    save_all()
    other = seed.users.create_user()

    assert question_policy.prompt_block(other["user_id"], flow["group_id"], card=True, doc_type="TR") == ""
    assert question_policy.prompt_block(other["user_id"], flow["group_id"]) == ""


def test_test_section_text_reaches_the_work_ai_although_nothing_checks_it(flow, admin_user, write_policy):
    write_policy(admin_user, "test", TEST)

    text = question_policy.prompt_block(admin_user["user_id"], flow["group_id"], card=True, doc_type="TR", locale="en")

    assert user_policy_sections.get(admin_user["user_id"], "test")["enabled"] is False
    assert TEST in text and "[User question policy]" not in text


def test_card_work_instruction_has_the_policy_text_after_the_clarification_guide(card, save_all):
    assert "## User policy" not in card()
    save_all()

    text = card()

    body = section(text)
    assert all(item in body for item in (QA, REPORT, TEST, "explicit instruction"))
    assert text.index("## Clarification guide") < text.index("## User policy") < text.index("## Help")
    assert INLINE in text


def test_card_work_instruction_of_a_design_document_gets_only_the_question_policy(card, save_all):
    save_all()

    body = section(card(head_type="D"))

    assert QA in body and REPORT not in body and TEST not in body


@pytest.mark.parametrize("qa_text", ["", "  \n\t\n"])
def test_question_guide_keeps_the_help_pointer_while_no_question_policy_is_in_the_section(
        card, admin_user, write_policy, qa_text):
    write_policy(admin_user, "report", REPORT)
    write_policy(admin_user, "test", TEST)
    write_policy(admin_user, "qa", qa_text)

    text = card()

    body = section(text)
    assert REPORT in body and TEST in body and "[User question policy]" not in body
    assert INLINE not in text and HELP_ITEM in text


def test_question_guide_with_only_the_test_policy_keeps_the_help_pointer(card, admin_user, write_policy):
    write_policy(admin_user, "test", TEST)

    text = card()

    assert TEST in text and INLINE not in text and HELP_ITEM in text


def test_question_guide_points_at_the_inline_policy_once_it_holds_the_question_policy(card, admin_user, write_policy):
    write_policy(admin_user, "test", TEST)
    write_policy(admin_user, "qa", QA)

    text = card()

    assert INLINE in text and HELP_ITEM not in text


def test_chat_instruction_has_the_chat_users_policy_text(legacy_chat, save_all):
    assert "## User policy" not in legacy_chat()
    save_all()

    text = legacy_chat()

    body = section(text)
    assert all(item in body for item in (QA, REPORT, TEST, "[User report policy]", CHAT_RULE))
    assert OLD_HELP_LINK not in text


@pytest.mark.parametrize("command_access", [None, "execute"])
def test_chat_template_carries_the_token_users_policy_text(
        conversation, chat_token, admin_user, save_all, write_policy, template_chat, command_access):
    save_all()
    other = seed.users.create_user()
    write_policy(other, "qa", "- another user's policy")
    other_token = seed.tokens.issue_worker_token(conversation, other, action_scope="chat")

    text = template_chat(chat_token, admin_user, command_access=command_access)

    assert "Bound flow_id" not in text
    body = text.split("## User policy\n", 1)[1]
    for label, policy in (("User question policy", QA), ("User report policy", REPORT), ("User test policy", TEST)):
        assert block(label, policy) in body
    assert CHAT_RULE in body and "another user's policy" not in text and OLD_HELP_LINK not in text
    own = template_chat(other_token, other, command_access=command_access)
    assert "- another user's policy" in own and QA not in own and REPORT not in own


def test_saved_text_reaches_the_card_and_both_chat_paths_exactly_as_saved(
        admin_user, chat_token, write_policy, card, legacy_chat, template_chat):
    write_policy(admin_user, "qa", QA_RAW)
    write_policy(admin_user, "report", REPORT_RAW)
    assert user_policy_sections.get(admin_user["user_id"], "qa")["body"] == QA_RAW
    assert user_policy_sections.get(admin_user["user_id"], "report")["body"] == REPORT_RAW

    texts = (card(), template_chat(chat_token, admin_user), legacy_chat())

    for text in texts:
        assert block("User question policy", QA_RAW) in text
        assert block("User report policy", REPORT_RAW) in text
