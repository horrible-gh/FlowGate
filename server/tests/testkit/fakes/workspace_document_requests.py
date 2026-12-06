"""Failures inside an attachment-request approval that a test cannot cause from outside.

    failing_copy(PermissionError("in use"))   # the next approvals fail while copying the staged file
    broken_bulk_lookup()                      # a bulk approval's same-name lookup raises unexpectedly
"""
from __future__ import annotations

import pytest


@pytest.fixture
def failing_copy(monkeypatch):
    from flowgate.workspace.document.attachments.requests import service

    def arm(error: BaseException) -> None:
        def copy(*args, **kwargs):
            raise error

        monkeypatch.setattr(service, "_copy_verified", copy)

    return arm


@pytest.fixture
def broken_bulk_lookup(monkeypatch):
    from flowgate.workspace.document.attachments.requests import service

    def arm() -> None:
        def same_name(doc_id, filename):
            raise RuntimeError("registry read failed")

        monkeypatch.setattr(service, "_same_name_on", same_name)

    return arm
