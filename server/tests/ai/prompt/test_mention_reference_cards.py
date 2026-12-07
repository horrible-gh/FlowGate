"""Reference documents of a worker mention: the card holding each one, inlined conversation turns, the unmanned rule."""
import re

import pytest

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.prompt.blocks.blocks import cards as card_blocks
from flowgate.ai.prompt.mention import service
from flowgate.flow.card.documents import slots as card_slots
from flowgate.workspace.conversation.turns import turn as turn_service
from testkit import seed
from testkit.seed.ai_prompt import card_documents, references_section, review_mention, target_of

BASE = "http://testserver/flowgate/api/v1"
TOKEN = "tok-cards"
SYNCHRONOUS = {
    "ko": "\ub3d9\uae30\uc801\uc73c\ub85c(synchronously) \ub05d\uae4c\uc9c0 \uc2e4\ud589",
    "ja": "(synchronously)\u6700\u5f8c\u307e\u3067\u5b9f\u884c",
    "en": "completion synchronously within the current process",
}


def label(block, doc_id, locale="en"):
    """``F1-1(card title) Report``: the card name, then the line's name in ``locale``."""
    return f"{block['card_name']} {card_slots.slot_title(block['slot'], locale, doc_id.rsplit('-', 1)[-1])}"


def link(doc_id):
    return f"{doc_id}: GET {BASE}/document/{doc_id}"


@pytest.fixture
def held(flow, admin_user):
    return card_documents(flow, admin_user, "Billing work")


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_review_mention_names_the_card_in_document_information_and_in_each_reference(token_rec, held, locale):
    report, report_block = held["report"]
    instruction, instruction_block = held["instruction"]

    text = review_mention(token_rec, target_of(report), TOKEN, ref_doc_ids=[instruction], locale=locale)

    seq = int(report.rsplit(".", 1)[1].split("-")[0])
    assert f"doc_number: TR{seq:04d}\ncard: {label(report_block, report, locale)}\ntitle: Report under review" in text
    assert f"{label(report_block, report, locale)} \u00b7 {link(report)}" in text
    assert f"{label(instruction_block, instruction, locale)} \u00b7 {link(instruction)}" in text


def test_card_label_is_the_short_card_id_with_its_title_and_the_line_name(held):
    report, block = held["report"]

    assert label(block, report, "en").endswith("(Billing work) Report")
    assert label(block, report, "ja") != label(block, report, "en")


def test_documents_no_card_holds_keep_their_bare_link_and_get_no_card_line(token_rec, target_doc, conversation):
    text = review_mention(token_rec, target_doc, TOKEN, ref_doc_ids=[conversation["doc_id"]])

    assert "\ncard: " not in text
    assert f"\n{link(target_doc['doc_id'])}" in text and f"\n{link(conversation['doc_id'])}" in text


def test_a_reference_in_another_flow_is_named_by_the_card_of_that_flow(project, admin_user, token_rec, held):
    other = card_documents(seed.flows.create_flow(project, title="Other"), admin_user, "Other work")
    other_report, other_block = other["report"]

    text = review_mention(token_rec, target_of(held["report"][0]), TOKEN, ref_doc_ids=[other_report])

    assert f"{label(other_block, other_report)} \u00b7 {link(other_report)}" in text
    assert "(Other work)" in label(other_block, other_report)


def test_new_hand_off_names_the_card_of_a_reference_and_of_the_predecessor(mention_args, held):
    instruction, block = held["instruction"]
    report, report_block = held["report"]

    text = service.build_mention(**{**mention_args, "ref_doc_ids": [report], "locale": "en", "head_doc_type": "T",
                                    "head_doc_number": "T0001", "head_doc_title": "Plan",
                                    "head_canonical_doc_id": instruction})

    assert f"{label(report_block, report)} \u00b7 {link(report)}" in references_section(text)
    assert f"doc_number: T0001\ncard: {label(block, instruction)}\ntitle: Plan" in text


def test_every_worker_mention_carries_the_display_id_and_document_naming_rules(mention_args, token_rec, target_doc):
    texts = [
        service.build_mention(**{**mention_args, "locale": "en"}),
        service.build_review_mention(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE, raw_token="t"),
        service.build_workflow_decision_mention(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE,
                                                raw_token="t"),
    ]

    for text in texts:
        assert card_blocks.DISPLAY_IDS in text
    assert "0061-TR" in card_blocks.DISPLAY_IDS and "review comments" in card_blocks.DISPLAY_IDS


# -- conversation references --------------------------------------------------------------------------------------

@pytest.fixture
def chats(flow, admin_user, conversation, document):
    """A conversation with two turns, an empty conversation and a plain document, all references."""
    empty = seed.conversations.create_conversation(flow, admin_user)
    user = {"kind": "session", "user_id": admin_user["user_id"], "user_name": "Alice", "locale": "en"}
    turn_service.append_turn(doc_id=conversation["doc_id"], actor=user, body_raw="hello there",
                             idempotency_key="turn-key-1", based_on_seq=0)
    second = {**user, "user_name": "Bob"}
    turn_service.append_turn(doc_id=conversation["doc_id"], actor=second,
                             body_raw="general kenobi", idempotency_key="turn-key-2", based_on_seq=1)
    return conversation["doc_id"], empty["doc_id"], document["doc_id"]


def assert_inlined(section, with_turns, empty, plain):
    assert link(with_turns) in section
    assert re.search(r"--- turn 1 \[Alice\] \S+ ---\nhello there\n", section)
    assert re.search(r"--- turn 2 \[Bob\] \S+ ---\ngeneral kenobi", section)
    assert f"{link(empty)}\n(this CH document has no turns yet)" in section
    assert section.count(link(plain)) == 1


def test_new_hand_off_inlines_conversation_turns_and_keeps_other_links(mention_args, chats):
    with_turns, empty, plain = chats

    text = service.build_mention(**{**mention_args, "ref_doc_ids": list(chats), "locale": "en"})

    assert_inlined(references_section(text), with_turns, empty, plain)


def test_review_mention_inlines_conversation_turns_and_keeps_the_target_link(token_rec, target_doc, chats):
    with_turns, empty, _plain = chats

    text = review_mention(token_rec, target_doc, TOKEN, ref_doc_ids=[with_turns, empty])

    assert_inlined(references_section(text), with_turns, empty, target_doc["doc_id"])


# -- the unmanned rule --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
def test_continuous_mention_requires_synchronous_verification(mention_args, locale):
    text = service.build_mention(**{**mention_args, "continuous": True, "locale": locale})

    reminder = terminal_prompt.split(text)[0].rsplit("## Reminder\n---\n", 1)[1].split("\n\n## ", 1)[0]
    assert reminder.count("\n- ") == 6 and "background" in reminder
    assert SYNCHRONOUS[locale] in reminder
    assert reminder in text.split("## Continuous work\n---\n", 1)[1]
