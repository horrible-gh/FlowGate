"""Mention builders and card documents shared by the prompt tests.

The builders call the same ``flowgate.ai.prompt`` functions the server uses to write a worker's mention and
return its text; ``section`` and the other readers cut that text apart. The documents are cards of a Flow
placed through the graph draft.
"""
from __future__ import annotations

import json

BASE = "http://testserver/flowgate/api/v1"
SUBMISSION = "Submission context (send complete document content):\n"


def section(text: str, header: str) -> str:
    """The body of the ``## header`` section of a mention (up to the next section)."""
    start = text.index(f"## {header}\n---\n") + len(f"## {header}\n---\n")
    end = text.find("\n\n## ", start)
    return text[start:] if end < 0 else text[start:end]


def headers(text: str) -> list[str]:
    """The ``## `` section headings of a mention, in order."""
    return [line for line in text.splitlines() if line.startswith("## ")]


def references_section(text: str) -> str:
    """The body of the ``## Reference documents`` section."""
    return text.split("## Reference documents\n---\n", 1)[1].split("\n\n## ", 1)[0]


def short_id(doc: dict) -> str:
    """The type code and the zero-padded number of a document, as the prompt writes them: the code, then four digits."""
    return f"{doc['type_code']}{doc['seq']:04d}"


def context(text: str) -> dict:
    """The JSON object a mention shows the worker as its submission context."""
    body = section(text, "Artifact registration")
    return json.JSONDecoder().raw_decode(body.split(SUBMISSION, 1)[1])[0]


def review_mention(token_rec: dict, target_doc: dict, raw_token: str, *, locale: str = "en", **over) -> str:
    from flowgate.ai.prompt.mention import service

    return service.build_review_mention(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE,
                                        raw_token=raw_token, locale=locale, **over)


def decision_mention(token_rec: dict, target_doc: dict, raw_token: str, **over) -> str:
    from flowgate.ai.prompt.mention import service

    return service.build_workflow_decision_mention(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE,
                                                   raw_token=raw_token, locale="en", **over)


def sequence_mention(token_rec: dict, target_doc: dict, raw_token: str, items=None) -> str:
    from flowgate.ai.prompt.mention import service

    return service.build_sequence_edit_mention(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE,
                                               raw_token=raw_token, sequence_items=items, locale="en")


def plan_mention(token_rec: dict, target_doc: dict, raw_token: str, *, body=None, scope=None,
                 locale: str = "en") -> str:
    from flowgate.ai.prompt.mention import service

    body = body if body is not None else {"steps": [{"key": "s1", "type": "T"}], "quantities": {}}
    scope = scope if scope is not None else {"quantity_type_codes": ["T"], "step_keys": ["s1"], "provider_ids": []}
    return service.build_work_plan_fill_mention(
        token_rec=token_rec, target_doc=target_doc, body=body, scope=scope, api_base_url="http://testserver",
        raw_token=raw_token, locale=locale)


def chat_mention(flow: dict, conversation: dict, user: dict, **over) -> str:
    """The mention of a chat (CH) of ``flow`` with a token that is not a real one."""
    from flowgate.ai.prompt import invoke_mention

    args = dict(doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
                raw_token="not-a-real-token", token_id="tok-tools", api_base_url=BASE,
                user_id=user["user_id"], locale="en")
    return invoke_mention.build_conversation_mention(**{**args, **over})


def target_of(doc_id: str, title: str = "Report under review") -> dict:
    """The target document dict of a review mention for the document ``doc_id``."""
    seq = int(doc_id.rsplit(".", 1)[1].split("-")[0])
    return {"doc_id": doc_id, "type_code": doc_id.rsplit("-", 1)[1], "seq": seq, "title": title, "module": "none"}


def card_documents(flow: dict, user: dict, name: str) -> dict:
    """Place one card on ``flow``: ``{slot: (doc_id, card block)}`` of the documents its lines hold."""
    from flowgate.flow.card.identity import document_cards
    from testkit.seed import cards

    cards.add_cards(flow, user, [name])
    found = document_cards.group_document_cards(flow["group_id"])
    held = {block["slot"]: (doc_id, block) for doc_id, block in found.items()}
    assert {"instruction", "report"} <= set(held), f"the card has no document lines: {found}"
    return held


STAMP = "2026-01-01T00:00:00+09:00"


def write_policy(user: dict, section: str, body: str) -> None:
    """Saves one section of ``user``'s own policy text (``qa``, ``report`` or ``test``)."""
    from flowgate.workspace.question.repository import user_policy_sections

    user_policy_sections.save(user["user_id"], section, body=body)


def add_review(document: dict, user: dict, *, revision_no: int = 0, verdict: str = "issues", findings: str = "[]",
               comment: str | None = None) -> dict:
    """Stores one review of a revision of ``document`` by ``user`` and returns the stored row."""
    from flowgate.workspace.document.repository import document_reviews

    return document_reviews.insert_review(document["doc_id"], revision_no, user["user_id"], verdict, findings,
                                          comment, STAMP)


def save_chat_mode(user: dict, flow: dict, mode: str, *, claimed_by: str | None = None) -> None:
    """The chat source mode ``user`` saved for ``flow``; ``claimed_by`` is the id of the token that claimed it."""
    from flowgate.interaction.chat.repository import user_chat_source_access

    user_chat_source_access.upsert(user["user_id"], flow["project_id"], flow["group_id"], mode, STAMP)
    if claimed_by:
        user_chat_source_access.claim(user["user_id"], flow["project_id"], flow["group_id"], claimed_by, STAMP, STAMP)
