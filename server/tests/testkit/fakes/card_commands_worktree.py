"""Stand-in for the card_commands worktree tests: a server whose Git program disappears after the project is set up.

A Flow's worktree is made when its first command card runs. The public entrances cannot make that fail on their own
(a real repository always yields a worktree), so the test connects the project first and then takes Git away.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def git_goes_missing(monkeypatch):
    """``git_goes_missing()`` -> from now on the server finds no Git program (``git_unavailable``).

    Call it after the project is connected: connecting clones the base checkout and needs Git.
    """
    def go() -> None:
        from flowgate.delivery.gate.merge import review as git_service

        monkeypatch.setattr(git_service, "git_available", lambda: False)

    return go
