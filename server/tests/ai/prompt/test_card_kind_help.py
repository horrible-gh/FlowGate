"""How a chat AI learns the start card kind (requirement R / bug B): the CLI section of the kind tool points to the
``cards/state`` help leaf, where the conversion address, the bug/requirement judgement rule and the kind-choice marker
live in every language; every chat mention template carries one kind line as a card line, and the edit templates also one
line that sends a card position, tidy or undo request to the canvas and ``cards/place``."""
import pytest

from flowgate.ai.prompt import prompt_selection as selection
from flowgate.ai.prompt.blocks import mention
from flowgate.interaction.chat.control import kind_tools
from flowgate.interaction.chat.control.routes import router as chat_control_router
from flowgate.interaction.help import loader
from flowgate.interaction.help.fill import fill

BASE = "https://example.invalid/flowgate/api/v1"
FLOW = "demo.test.0001"
LOCALES = ("ko", "en", "ja")
CHAT_MODES = ("chat.read", "chat.execute", "chat.edit", "chat.edit_once")
PLACE_LINES = {
    "ko": "카드 자리·정렬·되돌리기 요청: 답하기 전에 캔버스와 cards/place를 읽습니다.",
    "en": "Card position, tidy or undo request: read the canvas and cards/place before you answer.",
    "ja": "カードの位置・整理・元に戻す依頼: 回答する前にキャンバスとcards/placeを読みます。",
}
MENU_AND_BADGE = {
    "ko": ("⇄ 버그로 전환", "⇄ 요구사항으로 전환", "요구사항 ▾", "버그 ▾"),
    "en": ("⇄ Switch to Bug", "⇄ Switch to Requirement", "Requirement ▾", "Bug ▾"),
    "ja": ("⇄ バグに切り替え", "⇄ 要件に切り替え", "要件 ▾", "バグ ▾"),
}


@pytest.mark.parametrize("can_write", [False, True])
def test_cli_section_of_the_kind_tool_points_to_cards_state(can_write):
    [tool] = selection.select_chat_guidance([dict(d) for d in kind_tools.descriptors()],
                                            selection.ChatSituation(can_write, False, False))

    text = tool["cli_mention"](BASE, "secret-token")

    assert tool["prompt_visible"]
    assert text.endswith(BASE + "/help/items/cards/state") and "never reading mode" in text
    assert "{flow_id}" not in text and "secret-token" not in text


@pytest.mark.parametrize("locale", LOCALES)
def test_cards_state_names_the_conversion_address_the_rule_and_the_marker(locale):
    item, applied, _ = loader.load_item("cards/state", locale)

    content, _ = fill(item, loader.definition("cards/state"), {"flow_id": FLOW}, loader.read_json("routes"), BASE)

    assert applied == locale
    assert item["request"]["root_kind"] == "{{route:cards.root_kind}}"
    judgement = item["request"]["kind_judgement"]
    assert 'suggest="R|B|none"-->' in judgement and "<!--fg-kind-choice doc=" in judgement and "root_kind" in judgement
    assert "chat_read_mode_forbidden" in item["response"]
    assert all(name in item["response"] for name in MENU_AND_BADGE[locale])
    assert all(code in item["errors"] for code in (
        "flow_ai_running", "flow_test_running", "flow_merging", "flow_question_open"))
    assert "flow_owned_by_graph" not in item["errors"]
    assert not any(word in judgement for word in ("확정", "confirmed", "確定"))
    assert content["request"]["root_kind"] == f"POST https://example.invalid/flowgate/api/v2/chat/flows/{FLOW}/root-kind"


@pytest.mark.parametrize("locale", LOCALES)
def test_cards_place_lists_the_bug_card(locale):
    item, applied, _ = loader.load_item("cards/place", locale)

    assert applied == locale and "B=" in item["request"]["details"]


def test_help_root_kind_route_is_the_chat_root_kind_route():
    served = {(method, route.path) for route in chat_control_router.routes for method in getattr(route, "methods", ())}

    route = loader.read_json("routes")["cards.root_kind"]

    assert route["api"] == "v2/chat" and (route["method"], "/api/v2/chat" + route["path"]) in served


def test_help_catalog_with_the_kind_entries_still_validates():
    loader.validate_catalog()


@pytest.mark.parametrize("mode", CHAT_MODES)
@pytest.mark.parametrize("locale", LOCALES)
def test_every_chat_mention_template_carries_one_kind_line_as_a_card_line(locale, mode):
    item = loader.read_json(f"{locale}/mention/{mode}")

    line = item["card_lines"][-1]                     # right after the discard line

    assert item["body"].count(line) == 1
    assert line not in mention.without_card_lines(item)
    if mode == "chat.read":
        assert "cards/state" not in line and ("R/B" in line or "▾" in line)
    else:
        assert "kind_judgement" in line and "root_kind" in line and "cards/state" in line


@pytest.mark.parametrize("mode", ("chat.edit", "chat.edit_once"))
@pytest.mark.parametrize("locale", LOCALES)
def test_edit_mention_templates_send_a_position_or_undo_request_to_cards_place(locale, mode):
    item = loader.read_json(f"{locale}/mention/{mode}")
    line = PLACE_LINES[locale]

    lines = item["body"].split("\n")
    [at] = [index for index, text in enumerate(lines) if text == line]

    assert "{{help_more}}" in lines[at - 1]
    assert item["card_lines"].count("\n" + line) == 1
    assert line not in mention.without_card_lines(item)
    assert "last_tidy" not in item["body"]
