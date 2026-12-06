"""A reference the mention cannot read keeps its bare link; the references around it are not affected."""
import pytest

from flowgate.workspace.conversation.turns import turn as turn_service
from testkit import seed
from testkit.fakes.ai_prompt import store_reads  # noqa: F401  (fixture)
from testkit.seed.ai_prompt import BASE, card_documents, references_section, review_mention, target_of

TOKEN = "tok-failures"
NO_TURNS = "(this CH document has no turns yet)"


def link(doc_id):
    return f"{doc_id}: GET {BASE}/document/{doc_id}"


@pytest.fixture
def chats(flow, admin_user, conversation):
    """Three references: a conversation that says "kept", one that says "lost", and an empty one."""
    user = {"kind": "session", "user_id": admin_user["user_id"], "user_name": "Alice", "locale": "en"}
    turn_service.append_turn(doc_id=conversation["doc_id"], actor=user, body_raw="turn that is kept",
                             idempotency_key="turn-kept", based_on_seq=0)
    broken = seed.conversations.create_conversation(flow, admin_user)
    turn_service.append_turn(doc_id=broken["doc_id"], actor=user, body_raw="turn that is lost",
                             idempotency_key="turn-lost", based_on_seq=0)
    empty = seed.conversations.create_conversation(flow, admin_user)
    return {"kept": conversation["doc_id"], "broken": broken["doc_id"], "empty": empty["doc_id"]}


@pytest.mark.parametrize("failing", ["turns", "document"])
def test_a_reference_that_cannot_be_read_keeps_its_bare_link_while_the_others_are_inlined(
        token_rec, target_doc, chats, store_reads, failing):
    getattr(store_reads, f"fail_{failing}")(chats["broken"])

    text = review_mention(token_rec, target_doc, TOKEN, ref_doc_ids=list(chats.values()))

    section = references_section(text)
    assert link(chats["broken"]) in section and "turn that is lost" not in section
    assert f"{link(chats['broken'])}\n{NO_TURNS}" not in section
    assert "turn that is kept" in section and f"{link(chats['empty'])}\n{NO_TURNS}" in section


def test_a_conversation_without_turns_and_one_that_cannot_be_read_are_told_apart(token_rec, target_doc, chats, store_reads):
    store_reads.fail_turns(chats["broken"])

    section = references_section(review_mention(token_rec, target_doc, TOKEN,
                                                ref_doc_ids=[chats["empty"], chats["broken"]]))

    assert section.count(NO_TURNS) == 1 and f"{link(chats['empty'])}\n{NO_TURNS}" in section


def test_a_failed_card_lookup_leaves_every_reference_unnamed_and_the_mention_is_still_written(
        token_rec, flow, admin_user, store_reads):
    held = card_documents(flow, admin_user, "Billing work")
    report, report_block = held["report"]
    instruction, _ = held["instruction"]
    store_reads.fail_cards()

    text = review_mention(token_rec, target_of(report), TOKEN, ref_doc_ids=[instruction])

    assert link(instruction) in references_section(text) and link(report) in references_section(text)
    assert report_block["card_name"] not in text
