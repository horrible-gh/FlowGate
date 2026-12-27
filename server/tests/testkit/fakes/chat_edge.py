"""Stand-ins of the chat prompt paths for the edge context tests.

``full_chat_mention``: the compact mention template is not used, so every chat gets the full text, as a chat whose
template is off does. ``api_chat_context``: the conversation an API provider's loop reads over HTTP is a fixed one.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def full_chat_mention(monkeypatch):
    """``full_chat_mention(True)`` builds full mentions from then on, ``full_chat_mention(False)`` as usual."""
    from flowgate.ai.prompt import conversation_mention

    original = conversation_mention._compact_chat_mention

    def switch(on: bool) -> None:
        monkeypatch.setattr(conversation_mention, "_compact_chat_mention",
                            (lambda **kwargs: None) if on else original)

    return switch


@pytest.fixture
def api_chat_context(monkeypatch):
    from flowgate.ai.invoke.engine import runtime
    from testkit.seed import chat_edge

    monkeypatch.setattr(runtime._svc(), "_conversation_context", lambda run, token: (200, dict(chat_edge.CONTEXT)))


@pytest.fixture
def stop_when_held(monkeypatch):
    """``stop_when_held()``: the user stops the next chat press while it is admitted, once its call holds an allowance:
    the call has its token, and no AI was started. The press after it goes on as usual."""
    from flowgate.interaction.chat.repository import chat_edge_allowances
    from flowgate.interaction.chat.runtime import start_requests

    check, armed = start_requests.stop_requested, []

    def stopped() -> bool:
        admitted = start_requests._admitting.get()
        if armed and admitted and chat_edge_allowances.held():
            armed.clear()
            start_requests.cancel(*admitted[0])
        return check()

    monkeypatch.setattr(start_requests, "stop_requested", stopped)
    return lambda: armed.append(True)


@pytest.fixture
def no_edge_level_table(db_path):
    """A test database whose levels cannot be read: the table of the picked levels is missing. Prepared with the
    database, before any server code runs."""
    from testkit.fakes.interaction_chat import _drop

    _drop(db_path, ("user_chat_edge_level",), ())
