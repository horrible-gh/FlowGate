"""The detailed chat help leaves: the facade routes each leaf to its owning supplier and never hands out a credential."""
import pytest

from flowgate.ai.prompt import chat_help_content as facade
from flowgate.shared import commit_style
from testkit.seed import commit_styles

BASE = "http://testserver/flowgate/api/v1"
HOST = "http://testserver/flowgate"
NAMES = ["chat_control", "chat_recovery", "chat_turn", "chat_questions", "chat_documents"]
# One address each leaf must document: the turn contract lives under v1, the card tools under v2.
ADDRESS = {
    "chat_control": f"POST {HOST}/api/v2/chat/flows/{{flow_id}}/cards",
    "chat_recovery": f"GET {HOST}/api/v2/chat/flows/{{flow_id}}/recovery-basis",
    "chat_turn": f"{BASE}/conversation/",
    "chat_questions": f"GET {HOST}/api/v2/chat/questions",
    "chat_documents": f"GET {HOST}/api/v2/chat/flows/{{flow_id}}/nodes/{{node_key}}/slots/",
}


def ctx(locale="en"):
    return {"base_url": BASE, "locale": locale}


def test_facade_lists_the_five_leaves_with_a_title_per_locale():
    assert list(facade.ITEMS) == NAMES
    for locale in ("ko", "ja", "en"):
        assert len(facade.TITLES[locale]) == len(facade.ITEMS)
        assert facade.INTRO[locale]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("name", NAMES)
def test_every_leaf_answers_an_intro_and_non_empty_sections(name, locale):
    answer = facade.content(name, ctx(locale))

    assert set(answer) == {"intro", "sections"}
    assert answer["intro"] == facade.INTRO[locale]
    assert answer["sections"] and all(isinstance(text, str) and text.strip() for text in answer["sections"])


@pytest.mark.parametrize("name", NAMES)
def test_leaf_documents_its_address_under_the_calling_host_with_the_placeholder_credential(name):
    text = "\n".join(facade.content(name, ctx())["sections"])

    assert ADDRESS[name] in text
    assert "<YOUR_CHAT_TOKEN>" in text


def test_unknown_leaf_is_refused():
    with pytest.raises(ValueError):
        facade.content("chat_nothing", ctx())


@pytest.mark.parametrize("name", NAMES)
def test_leaf_follows_its_owning_supplier(name):
    from importlib import import_module

    owner = "docs_area" if name in ("chat_turn", "chat_documents") else "cards_area"
    supplier = import_module(f"flowgate.interaction.help.legacy.{owner}.chat_content")

    assert facade.content(name, ctx()) == supplier.content(name, ctx())


def test_turn_leaf_shows_a_write_payload_with_placeholders_and_no_live_values():
    text = "\n".join(facade.content("chat_turn", ctx())["sections"])

    assert '"commit_message": "<required if worktree has uncommitted changes>"' in text
    assert '"idempotency_key": "<this invocation token_id>"' in text
    assert '"based_on_seq": "<head_seq from last read>"' in text


@pytest.mark.parametrize("named_by", ["context", "token"])
def test_turn_leaf_in_a_project_with_a_commit_message_style_carries_it(project, named_by):
    pid = project["project_id"]
    call = {**ctx("ko"), **({"project": pid} if named_by == "context" else {"token_rec": {"project": pid}})}
    before = "\n".join(facade.content("chat_turn", call)["sections"])
    commit_styles.write(project)
    after = "\n".join(facade.content("chat_turn", call)["sections"])

    assert before == "\n".join(facade.content("chat_turn", ctx("ko"))["sections"])
    assert commit_styles.default_words(before) and commit_styles.default_words(after) == []
    assert commit_style.section(commit_styles.STYLE, "ko") in after


def test_leaf_content_does_not_depend_on_the_locale_beyond_the_intro():
    korean, english = facade.content("chat_control", ctx("ko")), facade.content("chat_control", ctx("en"))

    assert korean["sections"] == english["sections"] and korean["intro"] != english["intro"]
