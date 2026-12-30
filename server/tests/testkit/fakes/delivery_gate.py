"""Stand-ins for the delivery/gate tests: the merge session rows the gate reads, the notices it sends and the
scope-floor record of a resolved update.

Every swap of a server module attribute lives here (test folders only request the fixtures). The folder's
conftest.py re-exports them.
"""
from __future__ import annotations

import re

import pytest


class MergeSessionRows:
    """Stands in for the merge session table as ``delivery.gate.merge.review`` reads it (``review.db_git``).

    ``open(rows)``: the open sessions are ``rows``, each row's ``kind`` is its session kind; ``open_unreadable()``:
    listing the open sessions raises. ``stored(sessions)``: ``get_session(merge_id)`` answers
    ``sessions.get(merge_id)`` (``kinds=True``: each row's ``kind`` is its session kind); ``remaining(conflicts)``:
    every session has ``conflicts`` left; ``project_of_groups(project_id)``: every group belongs to ``project_id``.
    """

    def __init__(self, monkeypatch):
        from flowgate.delivery.gate.merge import review

        self._monkeypatch, self._review, self._db = monkeypatch, review, review.db_git

    def _kinds_from_rows(self) -> None:
        self._monkeypatch.setattr(self._db, "session_kind", lambda session: session["kind"])

    def open(self, rows: list) -> None:
        self._monkeypatch.setattr(self._db, "list_open_sessions", lambda: rows)
        self._kinds_from_rows()

    def open_unreadable(self, error: Exception) -> None:
        def unreadable():
            raise error

        self._monkeypatch.setattr(self._db, "list_open_sessions", unreadable)

    def stored(self, sessions: dict, *, kinds: bool = False) -> None:
        self._monkeypatch.setattr(self._db, "get_session", lambda merge_id: sessions.get(merge_id))
        if kinds:
            self._kinds_from_rows()

    def remaining(self, conflicts: list) -> None:
        self._monkeypatch.setattr(self._db, "remaining_conflicts", lambda merge_id: conflicts)

    def project_of_groups(self, project_id: str) -> None:
        self._monkeypatch.setattr(self._review, "_project_of_group", lambda group_id: project_id)


@pytest.fixture
def merge_session_rows(monkeypatch):
    """A ``MergeSessionRows``; nothing is replaced until one of its methods is called."""
    return MergeSessionRows(monkeypatch)


class GateNotices:
    """Records what ``delivery.gate.merge.review`` emits once ``listen()`` is called (nothing is delivered)."""

    def __init__(self, monkeypatch):
        self._monkeypatch = monkeypatch
        self.seen: list[tuple] = []

    def listen(self):
        """Start recording; returns ``closed()``: the ``(group, merge_id, session_status)`` of every
        ``git_status_changed`` notice with reason ``update_session_closed`` recorded so far."""
        from flowgate.delivery.gate.merge import review

        self._monkeypatch.setattr(
            review, "_emit", lambda event, project, group, payload: self.seen.append((event, project, group, payload)))
        return self.closed_update_sessions

    def closed_update_sessions(self) -> list[tuple]:
        return [(group, payload["merge_id"], payload["session_status"]) for event, _project, group, payload in self.seen
                if event == "git_status_changed" and payload.get("reason") == "update_session_closed"]


@pytest.fixture
def gate_notices(monkeypatch):
    """A ``GateNotices``; ``gate_notices.listen()`` replaces the gate's emit from then on."""
    return GateNotices(monkeypatch)


class ScopeRecord:
    """``refuse(error)``: recording a merged update source as the scope floor raises ``error``."""

    def __init__(self, monkeypatch):
        self._monkeypatch = monkeypatch

    def refuse(self, error: Exception) -> None:
        from flowgate.infra.git.base import scope

        def record_update(*_args, **_kwargs):
            raise error

        self._monkeypatch.setattr(scope, "record_update", record_update)


@pytest.fixture
def scope_record(monkeypatch):
    """A ``ScopeRecord``; the real record runs until ``scope_record.refuse(...)`` is called."""
    return ScopeRecord(monkeypatch)


@pytest.fixture
def merge_workspace_steps(monkeypatch):
    """Observe the real managed workspace Git operations, without changing their behavior."""
    from flowgate.delivery.gate.merge.finalize import target_workspace

    steps = []
    timed = target_workspace._timed_git

    def spy(step, *args, **kwargs):
        steps.append(step)
        return timed(step, *args, **kwargs)

    monkeypatch.setattr(target_workspace, "_timed_git", spy)
    return steps


@pytest.fixture
def commit_answer(monkeypatch):
    """``commit_answer(text, truncated=False)``: the AI asked for a commit message answers ``text`` between the two
    marker lines its prompt names. ``printed`` is all that its CLI prints, with ``{begin}``, ``{text}``, ``{end}`` and
    ``{prompt}`` filled in: words around the markers, or markers left out. Returns the list its calls are added to,
    each ``{"prompt", "max_tokens", "title_output"}``."""
    from flowgate.ai.invoke.engine import runtime
    from flowgate.ai.providers import connection_test

    def answer(text: str, *, truncated: bool = False, printed: str = "{begin}\n{text}\n{end}\n") -> list[dict]:
        calls: list[dict] = []

        def execute(subject, prompt, handle, timeout, *, max_tokens, title_output=False):
            calls.append({"prompt": prompt, "max_tokens": max_tokens, "title_output": title_output})
            begin, end = re.findall(r'"(COMMIT-(?:BEGIN|END)-[0-9a-f]+)"', prompt)
            output = printed.format(begin=begin, text=text, end=end, prompt=prompt)
            return runtime.ProbeOutcome(runtime.PROBE_OK, text=output, truncated=truncated)

        monkeypatch.setattr(connection_test, "resolve_subject", lambda project_id, provider_id, **options: provider_id)
        monkeypatch.setattr(connection_test, "execute_prompt", execute)
        return calls

    return answer
