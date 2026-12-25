"""The rule of where new cards go (two or more inside a subflow, a single card on the main canvas) reaches every AI:
the card help of three languages and the place schema, the part of the tool a chat's AI always gets."""
import pytest

from flowgate.ai.prompt import prompt_selection
from flowgate.interaction.chat.control import tools
from flowgate.interaction.help import loader

# What each language must say: many cards, whatever the main canvas has, a single card, its exception, the user's word.
WHERE = {
    "ko": ("2장 이상", "몇 장 있든", "1장은 메인", "끝나지 않은 서브플로우", "그대로 따릅니다"),
    "en": ("two or more cards", "however many cards the main canvas has", "single card on the main canvas",
           "a subflow that has not finished", "follow that"),
    "ja": ("2枚以上", "何枚あっても", "1枚はメイン", "終わっていないサブフロー", "それに従います"),
}
MANY = {"ko": "2장 이상", "en": "two or more cards", "ja": "2枚以上"}
TOOL_WHERE = ("two or more cards go inside a new subflow", "however many cards the main canvas has",
              "A single card goes on the main canvas", "a subflow that has not finished", "follow that")


def item(name: str, locale: str) -> dict:
    loaded, resolved, missing = loader.load_item(name, locale)
    assert (resolved, missing) == (locale, []), (name, locale)
    return loaded


@pytest.mark.parametrize("locale", WHERE)
def test_place_help_says_where_new_cards_go(locale):
    where = item("cards/place", locale)["request"]["where"]

    assert [phrase for phrase in WHERE[locale] if phrase not in where] == []


@pytest.mark.parametrize("locale", MANY)
def test_plan_and_subflow_help_follow_the_same_rule(locale):
    for text in (item("cards/planning", locale)["response"], item("cards/subflow", locale)["purpose"]):
        assert MANY[locale] in text and "cards/place" in text


@pytest.mark.parametrize("can_write", [True, False])
def test_place_schema_carries_the_rule_after_the_description_is_replaced(can_write):
    chosen = prompt_selection.select_chat_guidance(
        tools.descriptors(), prompt_selection.ChatSituation(can_write, True, True))
    place = next(tool for tool in chosen if tool["name"] == tools.PLACE_TOOL)
    cards = place["schema"]["properties"]["cards"]["description"]

    assert tools.WHERE_GUIDE not in place["description"]
    assert [phrase for phrase in TOOL_WHERE if phrase not in cards] == []


@pytest.mark.parametrize("locale", WHERE)
def test_place_help_is_served_with_the_rule(chat_client, flow, locale):
    answer = chat_client().get("/api/v1/help/items/cards/place", params={"locale": locale})

    assert answer.status_code == 200, answer.text
    assert answer.json()["content"]["request"]["where"] == item("cards/place", locale)["request"]["where"]
