"""Fakes of the Group archive tests (``flow/graph/test_group_archive.py``): a Git archive restore refused once, archive
jobs a worker already claimed, and races at two points of a Group archive.

A race fixture returns ``arm``; ``arm(competitor)`` makes ``competitor()`` run once at its point. The competitor writes
through the seed helpers or the repositories, as another request would.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def restore_refused_once(monkeypatch):
    """The next Git archive restore is refused (409 ``restore_conflict``, nothing changed); the ones after it run.
    Returns the list of the Flows it refused."""
    from flowgate.infra.git.credentials import GitServiceError
    from flowgate.workspace.document.inbox import routes_git_archive

    original = routes_git_archive._restore_group_git_archive
    refused: list = []

    def restore(group_id, actor_user_id, archive_id=None):
        if not refused:
            refused.append(group_id)
            raise GitServiceError(409, "restore_conflict", "the work branch moved")
        return original(group_id, actor_user_id, archive_id)

    monkeypatch.setattr(routes_git_archive, "_restore_group_git_archive", restore)
    return refused


@pytest.fixture
def claimed_jobs(monkeypatch):
    """Every waiting job is one a worker already claimed: a cancel request only marks it (``cancel_pending``)."""
    from flowgate.delivery.gate.jobs import store as job_store

    monkeypatch.setattr(job_store, "request_cancel", lambda job_id, by=None: job_store.CANCEL_PENDING)


@pytest.fixture
def race_after_member_archive(monkeypatch):
    """``arm(competitor)``: ``competitor()`` runs once right after the Group archive archived one of its Flows."""
    from flowgate.flow.graph.canvas import flow_archive

    waiting: list = []
    original = flow_archive.archive_member

    def archive_member(*args, **kwargs):
        joined = original(*args, **kwargs)
        while waiting:
            waiting.pop(0)()
        return joined

    monkeypatch.setattr(flow_archive, "archive_member", archive_member)
    return waiting.append


@pytest.fixture
def race_after_group_record_read(monkeypatch):
    """``arm(competitor)``: ``competitor()`` runs once right after the next read of a Group's archive record."""
    from flowgate.flow.graph.canvas import group_archive

    waiting: list = []
    original = group_archive._load

    def load(project_id, module):
        loaded = original(project_id, module)
        while waiting:
            waiting.pop(0)()
        return loaded

    monkeypatch.setattr(group_archive, "_load", load)
    return waiting.append
