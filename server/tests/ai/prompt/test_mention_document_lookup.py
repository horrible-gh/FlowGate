"""A worker can make bounded document queries: the mentions hand over the help catalog, the chat mention inlines them."""
import pytest

from flowgate.ai.prompt import invoke_mention
from flowgate.ai.prompt.blocks.blocks import documents
from flowgate.ai.prompt.mention import service

BASE = "http://testserver/flowgate/api/v1"
TOKEN = "tok-lookup"


@pytest.fixture
def mentions(mention_args, token_rec, target_doc):
    """``make(kind)``: the text of one document-workflow mention builder."""
    def make(kind):
        if kind == "new":
            return service.build_mention(**{**mention_args, "raw_token": TOKEN, "locale": "en"})
        build = {"decide": service.build_workflow_decision_mention, "sequence": service.build_sequence_edit_mention,
                 "review": service.build_review_mention}[kind]
        return build(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE, raw_token=TOKEN, locale="en")

    return make


@pytest.mark.parametrize("kind", ["new", "decide", "sequence", "review"])
def test_workflow_mentions_hand_over_the_help_catalog_and_the_credential_that_opens_it(mentions, kind):
    text = mentions(kind)

    assert f"GET {BASE}/help" in text and f"{BASE}/help/items/" in text
    assert f"Authorization: Bearer {TOKEN}" in text


def test_new_mention_says_the_save_response_carries_the_change_summary(mentions):
    assert "successful new/edit response includes `change_summary`" in mentions("new")


def test_chat_mention_inlines_the_bounded_document_reads(flow, conversation, admin_user):
    text = invoke_mention.build_conversation_mention(
        doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token="not-a-real-token", token_id="tok-lookup", api_base_url=BASE, user_id=admin_user["user_id"],
        source_access="read", locale="en")

    body = text.split("## Document search and lookup rules\n---\n", 1)[1]
    assert documents.UNREAD_BODY_NO_QUOTE_RULE in body
    for line in (f"GET {BASE}/document/<doc_id>/meta", f"GET {BASE}/document/<doc_id>/outline",
                 f"GET {BASE}/document/<doc_id>/section?section_id=<section_id>",
                 f"GET {BASE}/search/documents/content?q=<keyword>&project={flow['project_id']}",
                 f"GET {BASE}/help/items/documents/partial", f"GET {BASE}/help/items/documents/unreadable"):
        assert line in body.splitlines()
    assert "Authorization: Bearer not-a-real-token" in text
