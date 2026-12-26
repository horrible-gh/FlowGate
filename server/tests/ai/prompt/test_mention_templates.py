"""Mention templates: value filling, fallback to the legacy text, transition checks and the shared composition."""
import pytest

from flowgate.ai.prompt import invoke_mention, terminal_prompt
from flowgate.ai.prompt.blocks import mention as templates
from flowgate.ai.prompt.blocks.compose import compose
from flowgate.ai.prompt.blocks.matrix import MentionFacts, transition_leaves
from flowgate.ai.prompt.blocks.mention_transition import verify_transition
from flowgate.interaction.help import loader

BASE = "http://testserver/flowgate/api/v1"
SPEC = {"required": ["token"], "placeholders": {"token": "system", "opt": "system", "free": "original"}}


def render(template, **values):
    return templates.render_body(template, SPEC, {"base_url": BASE, **values}, {})


def test_body_fills_the_declared_placeholders():
    assert render("A {{token}}\nB", token="T") == "A T\nB"


@pytest.mark.parametrize("token", [None, ""])
def test_body_without_a_required_value_is_refused_with_its_name(token):
    with pytest.raises(loader.HelpContentError, match="missing_values:token"):
        render("{{token}}", token=token)


@pytest.mark.parametrize("absent", [None, ""])
def test_body_drops_the_line_of_an_absent_optional_value(absent):
    assert render("{{token}}\nA {{opt}}\nB", token="T", opt=absent) == "T\nB"


def test_body_never_expands_braces_inside_a_substituted_value():
    assert render("{{token}}\nA {{opt}}", token="{{opt}}", opt="{{token}}") == "{{opt}}\nA {{token}}"


def test_body_refuses_a_placeholder_the_contract_does_not_declare():
    with pytest.raises(loader.HelpContentError, match="unknown_placeholder:other"):
        render("{{token}} {{other}}", token="T", other="x")


@pytest.mark.parametrize("mode,expected", [("chat.read", {"node_key"}), ("chat.edit_once", {"node_key"}),
                                           ("card.read", set()), ("card.edit", set())])
def test_only_chat_modes_leave_the_node_key_slot_unbound(mode, expected):
    assert set(templates.unbound_for(mode)) == expected


@pytest.mark.parametrize("token_mode,mode,covered", [
    ("chat.edit_once", "chat.read", True),
    ("chat.read", "chat.execute", True),
    ("card.edit", "card.edit", True),
    ("card.read", "card.edit", False),
    ("chat.read", "card.read", False),
    ("bogus", "chat.read", False),
])
def test_a_chat_probe_covers_every_chat_mode_but_a_card_probe_only_its_own(token_mode, mode, covered):
    assert templates.probe_covers(token_mode, mode) is covered


def test_an_unknown_help_contract_is_refused_instead_of_trusted():
    with pytest.raises(loader.HelpContentError, match="unknown_help_contract:no/such"):
        templates.unresolved_context("no/such", {"a": "{{base_url}}"})


def test_an_unsupported_mode_returns_the_legacy_text_with_a_reason():
    result = templates.render_mention("LEGACY", facts=MentionFacts(mode="bogus"), values={}, context={}, locale="en")

    assert result.text == "LEGACY" and result.fallback_reason == "unsupported_mode"


def test_a_failed_attempt_leaves_the_composed_prompt_untouched():
    plain = compose(["A", "B"], kind="new", locale="en")
    attempted = compose(["A", "B"], kind="new", locale="en",
                        mention=dict(facts=MentionFacts(mode="bogus"), values={}, context={}))

    assert attempted == plain


def test_composition_joins_the_non_empty_sections_and_records_the_task_kind():
    text = compose(["A", "", "B"], kind="new", locale="en")

    assert terminal_prompt.split(text)[0] == "A\n\nB" and terminal_prompt.task_kind(text) == "new"
    assert compose("A\n\nB", kind="new", locale="en") == text


def test_provider_prompt_needs_a_mention_record():
    assert templates.provider_prompt(compose(["A"], kind="new", locale="en")) is None
    assert templates.provider_prompt("plain text") is None


def test_transition_check_refuses_a_probe_token_that_does_not_cover_the_mode():
    record = verify_transition("chat.read", "card.read", BASE, "tok", {"notices": ["x"]})

    assert record["passed"] is False and record["reason"] == "mode_mismatch_or_empty_requirements"


def test_transition_check_refuses_empty_requirements_and_unknown_modes():
    assert verify_transition("chat.read", "chat.read", BASE, "tok", {})["reason"] == "mode_mismatch_or_empty_requirements"
    assert verify_transition("bogus", "bogus", BASE, "tok", {"a": ["x"]})["reason"] == "mode_mismatch_or_empty_requirements"


def test_transition_check_requires_every_conditional_leaf_of_the_mode():
    record = verify_transition("chat.edit", "chat.edit", BASE, "tok", {"notices": ["x"]})

    assert record["passed"] is False and record["reason"] == "incomplete_mode_coverage" and record["items"] == {}


@pytest.mark.parametrize("fragments", [[], "text", [""], [1]])
def test_transition_check_marks_an_invalid_requirement_without_calling_the_server(fragments):
    leaves = transition_leaves("chat.read")

    record = verify_transition("chat.read", "chat.read", BASE, "tok", {leaf: fragments for leaf in leaves})

    assert record["passed"] is False and set(record["items"]) == set(leaves)
    assert all(row == {"visible": False, "response": False, "context": False, "reason": "invalid_requirement"}
               for row in record["items"].values())


def test_chat_mention_of_a_live_token_leads_with_the_task_block(flow, conversation, admin_user, chat_token):
    text = invoke_mention.build_conversation_mention(
        doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token=chat_token["raw_token"], token_id=chat_token["token_id"], api_base_url=BASE,
        user_id=admin_user["user_id"], source_access="read", locale="en")

    assert text.splitlines()[0] == "## What to do now"


@pytest.mark.parametrize("live", [True, False], ids=["template", "full-text"])
@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_chat_mention_says_once_how_to_read_a_message_of_images_alone(
        flow, conversation, admin_user, chat_token, live, locale):
    text = invoke_mention.build_conversation_mention(
        doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token=chat_token["raw_token"] if live else "not-a-real-token", token_id=chat_token["token_id"],
        api_base_url=BASE, user_id=admin_user["user_id"], source_access="read", locale=locale)

    lines = [line for line in text.splitlines() if "`body`" in line and "`images`" in line]
    assert len(lines) == 1 and "`url`" in lines[0]


@pytest.mark.parametrize("live", [True, False], ids=["template", "full-text"])
@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_chat_mention_says_once_how_to_search_and_read_a_pasted_text(
        flow, conversation, admin_user, chat_token, live, locale):
    text = invoke_mention.build_conversation_mention(
        doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token=chat_token["raw_token"] if live else "not-a-real-token", token_id=chat_token["token_id"],
        api_base_url=BASE, user_id=admin_user["user_id"], source_access="read", locale=locale)

    [line] = [line for line in text.splitlines() if "`texts`" in line]
    address = f"GET {BASE}/conversation/{conversation['doc_id']}/texts/<text_id>"
    assert f"{address}/search?q=" in line and f"{address}/content?start_line=" in line


def test_chat_mention_that_cannot_use_the_template_keeps_the_block_at_the_end(flow, conversation, admin_user):
    text = invoke_mention.build_conversation_mention(
        doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token="not-a-real-token", token_id="tok-x", api_base_url=BASE, user_id=admin_user["user_id"],
        source_access="read", locale="en")

    assert text.splitlines()[0] != "## What to do now" and "## What to do now" in text
