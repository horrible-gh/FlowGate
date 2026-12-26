"""The current-mode block inside the whole chat mention: it follows the issued grant, never a saved preference."""
import pytest

from config import settings  # noqa: F401  (the first import of config mirrors FLOWGATE_* into the environment)
from flowgate.ai.prompt import invoke_mention as mention
from testkit import seed
from testkit.seed import ai_prompt

BASE = "http://testserver/flowgate/api/v1"
TITLES = {"ko": "\ud604\uc7ac \ubaa8\ub4dc", "en": "Current mode", "ja": "\u73fe\u5728\u306e\u30e2\u30fc\u30c9"}
LABELS = {
    "ko": {"read": "\uc77d\uae30", "execute": "\uc2e4\ud589", "edit": "\ud3b8\uc9d1", "edit_once": "1\ud68c \ud3b8\uc9d1"},
    "en": {"read": "Read", "execute": "Execute", "edit": "Edit", "edit_once": "Edit once"},
    "ja": {"read": "\u8aad\u307f\u53d6\u308a", "execute": "\u5b9f\u884c", "edit": "\u7de8\u96c6", "edit_once": "\u4e00\u56de\u7de8\u96c6"},
}
ONCE_NOTE = {"ko": "\uc774\ubc88 \ub2f5 \ud55c \ubc88\ub9cc \ud3b8\uc9d1 \uac00\ub2a5", "en": "Editing is allowed for this one answer only", "ja": "\u4eca\u56de\u306e\u56de\u7b541\u56de\u3060\u3051\u7de8\u96c6\u53ef\u80fd\u3067\u3059"}
# A token the service cannot verify keeps the mention on its full CLI text, which carries the block.
FAKE_TOKEN = "not-a-real-token"


def chat_mention(flow, conversation, admin_user, locale="en", **over):
    args = dict(doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
                raw_token=FAKE_TOKEN, token_id="tok-turn", api_base_url=BASE, user_id=admin_user["user_id"],
                source_access="read", locale=locale)
    return mention.build_conversation_mention(**{**args, **over})


def issue_token(flow, conversation, admin_user):
    """A stored chat token: the claim of an edit-once grant points at a real token row."""
    return seed.tokens.issue_worker_token(conversation, admin_user, action_scope="chat")["token_id"]


def mode_line(text, locale):
    """The mode name the block shows (the line under its heading)."""
    lines = text.splitlines()
    return lines[lines.index("## " + TITLES[locale]) + 2]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("source,command,claimed,mode", [
    ("read", None, False, "read"),
    ("read", "execute", False, "execute"),
    ("read_write", None, False, "edit"),
    ("read_write", None, True, "edit_once"),
    ("read", None, True, "read"),
])
def test_complete_mention_names_the_granted_mode_once(flow, conversation, admin_user, locale, source, command,
                                                      claimed, mode):
    text = chat_mention(flow, conversation, admin_user, locale, source_access=source, command_access=command,
                        one_shot_claimed=claimed)

    assert text.count("## " + TITLES[locale]) == 1
    assert "## " + TITLES[locale] + "\n---\n" + LABELS[locale][mode] + "\n" in text
    assert (ONCE_NOTE[locale] in text) is (mode == "edit_once")
    assert ("chat_command_execute_mode_denied" in text) is (mode == "execute")
    assert "## Execute mode" not in text


@pytest.mark.parametrize("claimed_by,label", [("mine", "Edit once"), ("other", "Edit"), (None, "Edit")])
def test_an_edit_grant_is_edit_once_only_when_the_claim_holds_this_token(
        flow, conversation, admin_user, claimed_by, label):
    ids = {"mine": issue_token(flow, conversation, admin_user), "other": issue_token(flow, conversation, admin_user)}
    ai_prompt.save_chat_mode(admin_user, flow, "edit_once", claimed_by=ids.get(claimed_by))

    text = chat_mention(flow, conversation, admin_user, source_access="read_write", token_id=ids["mine"])

    assert mode_line(text, "en") == label


def test_a_chat_that_never_saved_a_mode_is_still_labelled_by_its_grant(flow, conversation, admin_user):
    text = chat_mention(flow, conversation, admin_user, source_access="read_write")

    assert mode_line(text, "en") == "Edit"


@pytest.mark.parametrize("saved", ["edit", "edit_once", "execute"])
def test_a_read_grant_ignores_the_mode_the_user_saved_or_claimed(flow, conversation, admin_user, saved):
    claim = issue_token(flow, conversation, admin_user) if saved == "edit_once" else None
    ai_prompt.save_chat_mode(admin_user, flow, saved, claimed_by=claim)

    text = chat_mention(flow, conversation, admin_user, source_access="read")

    assert mode_line(text, "en") == "Read" and ONCE_NOTE["en"] not in text
