"""Prompt package stand-ins: store reads of a worker mention that fail.

A mention reads documents, conversation turns and card lines while it is written. Each read that fails
must leave the rest of the mention alone. ``store_reads`` makes one kind of read fail for the length of a
test and puts the original back afterwards:

    store_reads.fail_turns(doc_id)       # the turns of that conversation cannot be read
    store_reads.fail_document(doc_id)    # that document cannot be read
    store_reads.fail_cards()             # the cards holding documents cannot be looked up
"""
from __future__ import annotations

import pytest


class StoreReads:
    def __init__(self, monkeypatch):
        self._patch = monkeypatch

    def _fail_for(self, module, name: str, doc_id: str | None) -> None:
        original = getattr(module, name)

        def read(*args, **kwargs):
            if doc_id is None or (args and args[0] == doc_id):
                raise RuntimeError(f"{name} failed for {doc_id}")
            return original(*args, **kwargs)

        self._patch.setattr(module, name, read)

    def fail_turns(self, doc_id: str) -> None:
        from flowgate.workspace.conversation.repository import conversation_turns

        self._fail_for(conversation_turns, "list_turns", doc_id)

    def fail_document(self, doc_id: str) -> None:
        from flowgate.workspace.document.core import service

        self._fail_for(service, "get_document", doc_id)

    def fail_cards(self) -> None:
        from flowgate.flow.card.identity import document_cards

        self._fail_for(document_cards, "group_document_cards", None)


@pytest.fixture
def store_reads(monkeypatch):
    """A ``StoreReads`` that makes chosen reads of a worker mention fail."""
    return StoreReads(monkeypatch)
