"""Stand-ins for the workspace/conversation tests: the moments a plain HTTP call cannot produce.

Each fixture swaps one server attribute for the length of one test and puts it back afterwards:

* ``audio_lookup_race``: ``audio.file_path`` first runs an action the test names (something that happens
  between two steps of one request), then answers as usual. Only the first lookup is interrupted;
* ``while_a_turn_is_stored``: ``turn.append_turn`` first runs an action the test names. Only the next call is
  interrupted;
* ``turn_byte_budget``: ``query.RESPONSE_TURNS_BYTE_MAX``, the byte budget of one page of turns;
* ``edit_worktree``: ``commit.group_worktree``, so an edit-mode chat of the Flow sees a real Git worktree
  (one committed file) that the test can leave clean or dirty.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def audio_lookup_race():
    """``arm(action)``: the next ``audio.file_path(row)`` call runs ``action(row)`` first, then answers normally."""
    from flowgate.workspace.conversation.media import audio

    real = audio.file_path

    def arm(action) -> None:
        def interrupted(row):
            audio.file_path = real              # only the first lookup is interrupted
            action(row)
            return real(row)

        audio.file_path = interrupted

    try:
        yield arm
    finally:
        audio.file_path = real


@pytest.fixture
def while_a_turn_is_stored():
    """``arm(action)``: the next ``turn.append_turn`` call runs ``action()`` first, then stores the turn as usual."""
    from flowgate.workspace.conversation.turns import turn

    real = turn.append_turn

    def arm(action) -> None:
        def interrupted(**values):
            turn.append_turn = real             # only the next turn is interrupted
            action()
            return real(**values)

        turn.append_turn = interrupted

    try:
        yield arm
    finally:
        turn.append_turn = real


@pytest.fixture
def turn_byte_budget():
    """``set(limit)``: the byte budget of one page of turns for this test (0 switches the byte cut off)."""
    from flowgate.workspace.conversation.turns import query

    original = query.RESPONSE_TURNS_BYTE_MAX

    def set_limit(limit: int) -> None:
        query.RESPONSE_TURNS_BYTE_MAX = limit

    try:
        yield set_limit
    finally:
        query.RESPONSE_TURNS_BYTE_MAX = original


@pytest.fixture
def edit_worktree(tmp_path):
    """A real Git worktree with one committed file (``a.py``) as the worktree of the Flow's edit-mode chat.

    ``worktree.dirty()`` changes the committed file, so the run end would have something to commit.
    """
    import shutil

    from flowgate.interaction.chat.runtime import commit
    from testkit import git

    if shutil.which("git") is None:
        pytest.skip("git binary not on PATH")
    root = tmp_path / "chat-worktree"
    root.mkdir()
    git.run(["init", "-b", "main", str(root)], tmp_path)
    (root / "a.py").write_text("a = 1\n", encoding="utf-8")
    git.run(["add", "-A"], root)
    git.run(["commit", "-m", "init"], root)

    def dirty() -> None:
        (root / "a.py").write_text("a = 2\n", encoding="utf-8")

    original = commit.group_worktree
    commit.group_worktree = lambda group_id: root
    try:
        yield SimpleNamespace(root=root, dirty=dirty)
    finally:
        commit.group_worktree = original
