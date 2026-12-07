"""Help of a chat called from the mobile screen: no ``cards`` area, and a card item reads as a name that never existed.
A PC chat (or one that does not say) sees help unchanged."""
import re

import pytest

from flowgate.interaction.help import loader
from flowgate.interaction.help.visibility import decide_visibility, visible_names

BASE = "https://example.invalid/flowgate/api/v1"
FLOW = "demo.test.0091"
CHAT = FLOW + ".0002-CH"
CARD_WORD = re.compile("카드|カード|card", re.IGNORECASE)
MOBILE = {"action_scope": "chat", "client_device": "mobile", "token_id": "tok_m", "group_id": FLOW}
DESKTOP = {"action_scope": "chat", "client_device": "desktop", "token_id": "tok_d", "group_id": FLOW}
UNTOLD = {"action_scope": "chat", "client_device": None, "token_id": "tok_u", "group_id": FLOW}
CARD_HELP = ("cards", "cards/state", "cards/ai_options", "cards/place", "cards/topology", "cards/planning",
             "cards/run", "cards/roles", "cards/questions", "cards/recovery", "conversation/recovery",
             "documents/edit", "question/register")


def context(token):
    return {"principal_kind": "worker", "project": "demo", "group_id": FLOW, "doc_id": CHAT, "doc_type": "CH",
            "action_scope": "chat", "tool_kind": "read", "source_mode": "remote", "reason": None, "locale": "ko",
            "base_url": BASE, "registry": {"kind": "read", "tools": [], "notes": []}, "continuous": False,
            "token_rec": token}


@pytest.mark.parametrize("name", CARD_HELP)
def test_card_item_of_a_mobile_chat_answers_as_a_name_that_never_existed(name):
    decision = decide_visibility(name, context(MOBILE))
    unknown = decide_visibility("cards/no_such_leaf", context(DESKTOP))

    # no reason of its own: nothing that names the screen
    assert not decision.visible and decision == unknown


@pytest.mark.parametrize("token", [DESKTOP, UNTOLD], ids=["desktop", "untold"])
def test_help_of_a_pc_chat_is_unchanged(token):
    for name in ("cards", "cards/state", "cards/place", "documents/edit"):
        assert decide_visibility(name, context(token)).visible, name
    assert "cards" in visible_names(context(token))


def test_help_index_of_a_mobile_chat_lists_no_cards_area_and_keeps_the_rest():
    names = visible_names(context(MOBILE))

    assert "cards" not in names
    assert [name for name in visible_names(context(DESKTOP)) if name != "cards"] == names
    for name in ("conversation/turn", "conversation/read", "documents/edit_by_id", "documents/list",
                 "attachments/link"):
        assert decide_visibility(name, context(MOBILE)).visible, name


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_chat_attachment_rules_do_not_name_cards(locale):
    item = loader.read_json(f"{locale}/attachments/request_rules")

    assert not any(CARD_WORD.search(text) for text in loader.strings(item))


def test_help_index_route_of_a_real_mobile_chat_token_has_no_cards_area(chat_client):
    mobile = chat_client(client_device="mobile").get("/api/v1/help")
    desktop = chat_client(client_device="desktop").get("/api/v1/help")

    assert mobile.status_code == 200 and desktop.status_code == 200, (mobile.text, desktop.text)
    mobile_names = [item["name"] for item in mobile.json()["items"]]
    desktop_names = [item["name"] for item in desktop.json()["items"]]
    assert "cards" in desktop_names and "cards" not in mobile_names
    assert [name for name in desktop_names if name != "cards"] == mobile_names
