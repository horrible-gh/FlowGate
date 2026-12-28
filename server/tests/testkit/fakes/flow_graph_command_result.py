"""Stand-ins of the command result tests: one clock for the run's events and the AI launch records, and the reads of
the command result that fail."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest


class CommandClock:
    """Each call tells a time 1 ms after the one before."""

    def __init__(self):
        self._at = datetime(2026, 1, 5, tzinfo=timezone.utc)

    def __call__(self) -> str:
        told = self._at.isoformat(timespec="milliseconds")
        self.advance(1)
        return told

    def advance(self, ms: int) -> None:
        self._at += timedelta(milliseconds=ms)


@pytest.fixture
def command_clock(monkeypatch) -> CommandClock:
    """The clock behind the run store's times and the AI launch records' times; ask for it before the run starts."""
    from flowgate.ai.roles import invocations
    from flowgate.flow.graph.store import run_store

    clock = CommandClock()
    monkeypatch.setattr(run_store, "utc_now_ms", clock)
    monkeypatch.setattr(invocations, "now", clock)
    return clock


def _reads() -> dict[str, tuple]:
    from flowgate.ai.providers.repository import ai_providers
    from flowgate.flow.card.intervention import reasons
    from flowgate.flow.graph.run import run_state
    from flowgate.flow.graph.run.execution import settle
    from flowgate.workspace.document.attachments.repository import attachment_upload_requests

    return {
        "intervention": (run_state, "intervention"),
        "release": (reasons, "command_reentry_due"),
        "attachments": (attachment_upload_requests, "count_pending_for_graph_run"),
        "refused_ai": (ai_providers, "get_public_row"),
        "question": (run_state, "question_responder_state"),
        "card_failure": (settle, "_failed"),
    }


@pytest.fixture
def unreadable(monkeypatch):
    """``with unreadable("intervention"):`` that read raises inside the block, and works again after it."""

    def broken(*_args, **_kwargs):
        raise RuntimeError("store down")

    @contextmanager
    def fail(name: str):
        module, attribute = _reads()[name]
        with monkeypatch.context() as patch:
            patch.setattr(module, attribute, broken)
            yield

    return fail
