"""Prompt package stand-ins: store reads of a worker mention that fail, and switches a test turns on.

A mention reads documents, conversation turns and card lines while it is written. Each read that fails
must leave the rest of the mention alone. ``store_reads`` makes one kind of read fail for the length of a
test and puts the original back afterwards:

    store_reads.fail_turns(doc_id)       # the turns of that conversation cannot be read
    store_reads.fail_document(doc_id)    # that document cannot be read
    store_reads.fail_cards()             # the cards holding documents cannot be looked up
    store_reads.fail_question_context()  # the documents of a mention's question block cannot be looked up
    store_reads.fail_body_template()     # whether a document type has a body template cannot be looked up

``card_rollout`` turns the card mention templates on with a passing evidence record, without touching the
product asset; ``card_rollout.reads`` lists the help assets read since. It also lets the ``module`` slot of a
help item pass: the required ``submit/format`` item holds ``{{module}}``, which the help context never
fills, so the product would fall back to the legacy text for every card mention. Help item bodies are not
part of a mention, only their names are, and any other unfilled slot still makes it fall back. ``task_names``
makes the Flow naming port ask for task names, which the wired product handler never does for a worker mention.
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

    def fail_question_context(self) -> None:
        from flowgate.workspace.question import q

        self._fail_for(q, "qa_context_doc_ids", None)

    def fail_body_template(self) -> None:
        from flowgate.workspace.project.templates import provision

        self._fail_for(provision, "has_body_template", None)


@pytest.fixture
def store_reads(monkeypatch):
    """A ``StoreReads`` that makes chosen reads of a worker mention fail."""
    return StoreReads(monkeypatch)


def _passing_record(mode: str) -> dict:
    """The switch of ``mode`` turned on, with every help item a card mention may select recorded as passed."""
    from flowgate.ai.prompt.blocks.matrix import MentionFacts, select_mention, transition_leaves

    names = set(transition_leaves(mode))
    for doc_type in ("N", "T", "TR", "DB"):
        first, more = select_mention(MentionFacts(mode=mode, kind="rework", doc_type=doc_type, attachment_request=True,
                                                  design_template=True, authoring_guide=True))
        names.update(first + more)
    items = {name: {"visible": True, "response": True, "context": True} for name in sorted(names)}
    return {"enabled": True, "verification": {"mode": mode, "token_mode": mode, "checked_at": "synthetic-only",
                                              "passed": True, "items": items}}


class CardRollout:
    def __init__(self, monkeypatch):
        from flowgate.ai.prompt.blocks import mention
        from flowgate.interaction.help import loader

        self.reads: list[str] = []
        original = loader.read_json

        def read_json(name, root=None):
            self.reads.append(name)
            data = original(name, root)
            if name == "mention_rollout":
                data = {**data, **{mode: _passing_record(mode) for mode in ("card.read", "card.edit")}}
            return data

        monkeypatch.setattr(loader, "read_json", read_json)

        unresolved = mention.unresolved_context

        def unresolved_but_module(name, body, unbound=frozenset()):
            return unresolved(name, body, frozenset(unbound) | {"module"})

        monkeypatch.setattr(mention, "unresolved_context", unresolved_but_module)


@pytest.fixture
def card_rollout(store, monkeypatch):
    """A ``CardRollout``: card mention templates on for this test."""
    return CardRollout(monkeypatch)


@pytest.fixture
def task_names(store, monkeypatch):
    """The Flow naming port answers every request with a fixed line naming the locale and the action."""
    from flowgate.flow.graph.ports import first_names_hooks

    def request(flow_id, locale, action, doc_id):
        return f"Golden task names request ({locale}, {action})"

    monkeypatch.setattr(first_names_hooks, "_request_handler", request)
