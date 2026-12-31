"""A database registration that fails while a workflow root (R/B) is created.

    failing_document_insert(RuntimeError("database down"))   # the next registrations raise it
"""
from __future__ import annotations

import pytest


@pytest.fixture
def failing_document_insert(monkeypatch):
    from flowgate.infra import db

    def arm(error: BaseException) -> None:
        def insert(*args, **kwargs):
            raise error

        monkeypatch.setattr(db, "insert_document", insert)

    return arm
