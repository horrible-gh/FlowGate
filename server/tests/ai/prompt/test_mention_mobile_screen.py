"""The instructions of a chat called from the mobile screen: no card sentence, no card help leaf, no card tool
section, and nothing put in their place. A PC call (or a call that does not say) is unchanged."""
import re

import pytest

from flowgate.account.identity.tokens import client_device
from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.prompt.blocks import mention
from flowgate.ai.prompt.blocks.blocks.chat_mode import current_mode_section
from flowgate.ai.prompt.blocks.matrix import MentionFacts, select_mention
from flowgate.interaction.help import loader

CHAT_MODES = ("chat.read", "chat.execute", "chat.edit", "chat.edit_once")
LOCALES = ("ko", "en", "ja")
BASE = "https://example.invalid/flowgate/api/v1"
CARD_WORD = re.compile("카드|カード|card", re.IGNORECASE)


def card_leaf(name: str) -> bool:
    return name.startswith("cards/") or name == "documents/edit"


@pytest.mark.parametrize("mode", CHAT_MODES)
@pytest.mark.parametrize("unanswered", [None, True])
def test_mobile_mention_selects_no_card_leaf_and_otherwise_what_a_pc_call_selects(mode, unanswered):
    common = dict(mode=mode, unanswered=unanswered, current_run=unanswered, attachment_request=True,
                  question_policy=True)
    first, more = select_mention(MentionFacts(cards=False, **common))
    pc_first, pc_more = select_mention(MentionFacts(**common))

    assert not [name for name in (*first, *more) if card_leaf(name)]
    assert first == pc_first
    assert list(more) == [name for name in pc_more if not card_leaf(name)]
    assert "cards/state" in pc_more
    if mode in ("chat.edit", "chat.edit_once"):
        assert "documents/edit_by_id" in more      # documents are still edited directly


@pytest.mark.parametrize("mode", CHAT_MODES)
@pytest.mark.parametrize("locale", LOCALES)
def test_mobile_template_is_the_pc_template_without_its_marked_card_sentences(mode, locale):
    item = loader.read_json(f"{locale}/mention/{mode}")
    body = item["body"]
    assert item["card_lines"], "every chat template marks its card sentences"

    stripped = mention.without_card_lines(item)

    for entry in item["card_lines"]:
        assert body.count(entry) == 1
    assert not CARD_WORD.search(stripped), stripped
    rebuilt = body
    for entry in item["card_lines"]:
        rebuilt = rebuilt.replace(entry, "")
    assert stripped == rebuilt
    assert CARD_WORD.search(body)                 # the PC template still carries them
    assert stripped.startswith("{{task_block}}\n") and "{{help_more}}" in stripped and "{{materials}}" in stripped


@pytest.mark.parametrize("item", [
    pytest.param({"body": "a\nb", "card_lines": ["\nc"]}, id="marked-line-missing"),
    pytest.param({"body": "a\nb\nb", "card_lines": ["\nb"]}, id="marked-line-twice"),
])
def test_reworded_template_cannot_silently_keep_a_card_sentence(item):
    with pytest.raises(loader.HelpContentError):
        mention.without_card_lines(item)


@pytest.mark.parametrize("locale", LOCALES)
def test_edit_once_mode_block_of_a_mobile_call_does_not_name_cards(locale):
    mobile = current_mode_section(source_access="read_write", one_shot_claimed=True, locale=locale, cards=False)
    pc = current_mode_section(source_access="read_write", one_shot_claimed=True, locale=locale)

    assert not CARD_WORD.search(mobile)
    assert CARD_WORD.search(pc)


def test_tool_sections_of_a_mobile_call_keep_only_the_cardless_tools(store):
    kept = chat_run_hooks.chat_mention_sections(BASE, "tok", keep=client_device.CARDLESS_TOOLS)
    every = chat_run_hooks.chat_mention_sections(BASE, "tok")

    assert kept and not any(CARD_WORD.search(text) or "canvas" in text for text in kept)
    assert any("run_command" in text for text in kept)
    assert len(every) > len(kept)
