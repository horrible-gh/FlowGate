"""Fixtures of the ``infra/db`` tests."""
import os

import pytest

from testkit import db
from testkit.seed import infra_db_items


def _backends() -> list[str]:
    """The backends the store tests of this folder run on.

    A SQLite run with no choice made takes every one: its default backend is the test's own, so the
    product's would go untested. A chosen backend, and a server database, runs alone.
    """
    chosen = os.environ.get(db.DB_BACKEND_ENV, "").strip()
    return ["", *db.DB_BACKENDS] if not chosen and db.db_kind() == "sqlite" else [chosen]


@pytest.fixture(params=_backends(), ids=lambda name: name or "default")
def backend_choice(request, monkeypatch):
    monkeypatch.setenv(db.DB_BACKEND_ENV, request.param)


@pytest.fixture
def store(backend_choice, store):
    """The shared ``store`` fixture, opened after the backend is chosen."""
    return store


@pytest.fixture
def items(store):
    """The empty items table on this test's database and the statements on it."""
    infra_db_items.create_items()
    try:
        yield infra_db_items
    finally:
        # The MySQL work database outlives the test.
        infra_db_items.drop_items()
