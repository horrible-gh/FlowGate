"""The stand-ins of the Flow workspace tests: the git of the Flow branch (its head and which results it holds), the
stored definition of a Flow revision and the line a card is planned on."""
import pytest

from flowgate.flow.graph.run.execution import workspace

OLD, FIX, HEAD = "a" * 40, "b" * 40, "c" * 40


@pytest.fixture
def git(monkeypatch):
    """The Flow branch head is ``HEAD``; the returned set holds the ``(sha, head)`` pairs where ``sha`` is an ancestor
    of ``head``. A card is planned on the first line."""
    ancestors = {(OLD, HEAD)}
    monkeypatch.setattr(workspace.git, "_rev_parse", lambda _root, _ref: HEAD)
    monkeypatch.setattr(workspace.git, "_is_ancestor", lambda _root, sha, head: (sha, head) in ancestors)
    monkeypatch.setattr(workspace.lines, "planned", lambda _row: (workspace.lines.FIRST_LINE, None))
    return ancestors


def use_definition(monkeypatch, record):
    """Every revision of the Flow reads as the stored definition ``record``."""
    monkeypatch.setattr(workspace.definition_store, "revision", lambda _flow, _rev: record)


def plan_on_line(monkeypatch, line, predecessor):
    """A card is planned on ``line`` after its ``predecessor``."""
    monkeypatch.setattr(workspace.lines, "planned", lambda _row: (line, predecessor))
