"""Every card kind a Flow can hold is explained in the help of three languages and in the AI tool descriptions.

The kinds come from ``graph_model``, so a new one is checked without listing it here: it fails until ``cards/place``
(``request.card_kinds``) and ``tools.CARD_KIND_NOTES`` explain it."""
import pytest

from flowgate.ai.prompt import prompt_selection
from flowgate.flow.graph.model import graph_model
from flowgate.interaction.chat.control import tools
from flowgate.interaction.help import loader

LOCALES = ("ko", "en", "ja")
# Node types that are no palette card of their own, with why.
EXCLUDED = {
    "document": "a family of cards: each doc type is checked (PALETTE_DOC_TYPES, ROOT_DOC_TYPES)",
    "subflow_start": "not on the palette: it comes with its subflow and cards/subflow explains it",
    "subflow_end": "not on the palette: it comes with its subflow and cards/subflow explains it",
}
# The word each language uses for "confirmation" in the rule asked before a subflow is deleted.
CONFIRMATION = {"ko": "확인을 받", "en": "confirmation", "ja": "確認を取"}


def card_kinds() -> set:
    return (set(graph_model.NODE_TYPES) - set(EXCLUDED)) | graph_model.PALETTE_DOC_TYPES | graph_model.ROOT_DOC_TYPES


def unexplained(kinds, help_notes: dict, tool_notes: dict, tool_text: str) -> list:
    """``(where, kind)`` of every explanation that is missing."""
    gaps = []
    for kind in sorted(kinds):
        gaps += [(locale, kind) for locale in LOCALES if not str(help_notes[locale].get(kind) or "").strip()]
        note = str(tool_notes.get(kind) or "").strip()
        if not note or f"`{kind}` {note}." not in tool_text:
            gaps.append(("tools", kind))
    return gaps


def item(name: str, locale: str) -> dict:
    loaded, resolved, missing = loader.load_item(name, locale)
    assert (resolved, missing) == (locale, []), (name, locale)
    return loaded


def real_help_notes() -> dict:
    return {locale: item("cards/place", locale)["request"]["card_kinds"] for locale in LOCALES}


def real_tool_text() -> str:
    """The place schema as a chat's AI gets it, after its long description is replaced by the help pointer."""
    chosen = prompt_selection.select_chat_guidance(tools.descriptors(), prompt_selection.ChatSituation(True, True, True))
    place = next(tool for tool in chosen if tool["name"] == tools.PLACE_TOOL)
    return place["schema"]["properties"]["cards"]["description"]


def test_every_card_kind_is_explained_in_help_and_tools():
    assert unexplained(card_kinds(), real_help_notes(), tools.CARD_KIND_NOTES, real_tool_text()) == []


def test_every_excluded_type_is_a_node_type_with_a_reason():
    assert set(EXCLUDED) <= set(graph_model.NODE_TYPES)
    assert all(EXCLUDED.values())


@pytest.mark.parametrize("where", [*LOCALES, "tools"])
def test_the_check_fails_when_one_explanation_is_left_out(where):
    help_notes = {locale: dict(notes) for locale, notes in real_help_notes().items()}
    tool_notes, tool_text = dict(tools.CARD_KIND_NOTES), real_tool_text()
    if where == "tools":
        tool_text = tool_text.replace(f"`subflow` {tool_notes['subflow']}.", "")
    else:
        del help_notes[where]["subflow"]

    assert unexplained(card_kinds(), help_notes, tool_notes, tool_text) == [(where, "subflow")]


def test_a_new_kind_fails_the_check_until_it_is_explained():
    gaps = unexplained(card_kinds() | {"brand_new"}, real_help_notes(), tools.CARD_KIND_NOTES, real_tool_text())

    assert gaps == [(where, "brand_new") for where in (*LOCALES, "tools")]


@pytest.mark.parametrize("locale", LOCALES)
def test_deleting_a_subflow_asks_for_a_confirmation_first(locale):
    assert CONFIRMATION[locale] in item("cards/subflow", locale)["delete_rule"]
    assert CONFIRMATION[locale] in item("cards/state", locale)["request"]["subflow_delete_rule"]


@pytest.mark.parametrize("locale", LOCALES)
def test_subflow_and_command_card_help_open_from_the_contents(chat_client, flow, locale):
    client = chat_client()

    listed = client.get("/api/v1/help/items/cards", params={"locale": locale})
    assert {"subflow", "command"} <= {child["name"] for child in listed.json()["children"]}

    for leaf in ("subflow", "command"):
        answer = client.get(f"/api/v1/help/items/cards/{leaf}", params={"locale": locale})
        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["language"]["resolved_locale"] == locale
        assert "{{" not in answer.text
        if leaf == "subflow":
            move = body["content"]["request"]["move_in"].splitlines()[0]
            assert move.startswith("POST ") and move.endswith(f"/api/v2/chat/flows/{flow['group_id']}/nodes/move")
