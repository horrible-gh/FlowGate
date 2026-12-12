"""How a chat AI learns to discard a card: the mention templates name one help leaf and that leaf carries the routes."""
import pytest

from flowgate.ai.prompt.blocks import mention
from flowgate.ai.prompt.blocks.matrix import MentionFacts, migrated_leaves
from flowgate.interaction.help import loader
from flowgate.interaction.help.fill import fill

CHAT_MODES = ("chat.read", "chat.execute", "chat.edit", "chat.edit_once")
DISCARD_MODES = ("chat.execute", "chat.edit", "chat.edit_once")
LOCALES = ("ko", "en", "ja")
FLOW = "demo.test.0001"
BASE = "https://example.invalid/flowgate/api/v1"
DISCARD_LINE = {"ko": "\uce74\ub4dc \ud3d0\uae30\u00b7\ud3d0\uae30 \ucde8\uc18c \uc694\uccad:", "en": "Card discard or its cancel", "ja": "\u30ab\u30fc\u30c9\u306e\u7834\u68c4\u30fb\u7834\u68c4\u306e\u53d6\u308a\u6d88\u3057\u306e\u4f9d\u983c:"}
CARD_MENU = {"ko": "\u300c\ud3d0\uae30\u2026\u300d", "en": "(Discard\u2026)", "ja": "\u300c\u7834\u68c4\u2026\u300d"}
# Wording that would claim reading mode may discard.
READING_TOO = ("\uc77d\uae30 \ubaa8\ub4dc\uc5d0\uc11c\ub3c4", "reading mode too", "\u8aad\u307f\u53d6\u308a\u30e2\u30fc\u30c9\u3067\u3082", "reading mode included", "\ubaa8\ub4e0 \ucc44\ud305 \ubaa8\ub4dc")


def discard_line(locale, mode):
    body = loader.read_json(f"{locale}/mention/{mode}")["body"]
    line = next(text for text in body.splitlines() if text.startswith(DISCARD_LINE[locale]))
    assert body.index("{{help_more}}") < body.index(line)
    return line


@pytest.mark.parametrize("mode", CHAT_MODES)
def test_cards_state_is_a_required_leaf_of_every_chat_mode(mode):
    assert "cards/state" in migrated_leaves(MentionFacts(mode=mode))


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("mode", DISCARD_MODES)
def test_execute_and_edit_templates_point_discard_to_cards_state(mode, locale):
    line = discard_line(locale, mode)

    assert "cards/state" in line and not any(phrase in line for phrase in READING_TOO)


@pytest.mark.parametrize("locale", LOCALES)
def test_reading_template_says_not_to_discard_and_names_the_card_menu(locale):
    line = discard_line(locale, "chat.read")

    assert "cards/state" not in line and CARD_MENU[locale] in line
    assert not any(phrase in line for phrase in READING_TOO)


@pytest.mark.parametrize("locale", LOCALES)
def test_cards_state_names_both_discard_addresses_for_the_flow(locale):
    item, applied, _ = loader.load_item("cards/state", locale)
    assert applied == locale
    assert item["request"]["discard"] == "{{route:cards.discard}}"
    assert item["request"]["discard_cancel"] == "{{route:cards.discard_cancel}}"

    content, _ = fill(item, loader.definition("cards/state"), {"flow_id": FLOW}, loader.read_json("routes"), BASE)

    url = f"https://example.invalid/flowgate/api/v2/chat/flows/{FLOW}/nodes/{{node_key}}/discard"
    assert content["request"]["discard"] == "POST " + url
    assert content["request"]["discard_cancel"] == "DELETE " + url
    assert "graph_discard_done_node" in content["errors"]
    assert not mention.unresolved_context("cards/state", content, mention.unbound_for("chat.read"))
    assert mention.unresolved_context("cards/state", content, mention.unbound_for("card.edit"))


@pytest.mark.parametrize("locale", LOCALES)
def test_cards_state_says_reading_mode_is_refused(locale):
    item, _, _ = loader.load_item("cards/state", locale)

    assert "chat_read_mode_forbidden" in item["response"] and "chat_read_mode_forbidden" in item["errors"]
    assert CARD_MENU[locale] in item["response"]
    assert not any(phrase in item["response"] for phrase in READING_TOO)


def test_help_http_serves_the_discard_addresses_for_the_calling_flow(api_client, chat_token, flow):
    worker = api_client(token=chat_token["raw_token"])

    response = worker.get("/api/v1/help/items/cards/state")

    assert response.status_code == 200, response.text
    request = response.json()["content"]["request"]
    assert request["discard"].startswith("POST ") and f"/api/v2/chat/flows/{flow['group_id']}/nodes/" in request["discard"]
    assert request["discard_cancel"].startswith("DELETE ")
