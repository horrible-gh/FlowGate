"""A request that finds every query slot of the SQLAlchemy backend taken is told to come back, not signed out."""
import pytest

from testkit import db
from testkit.fakes import infra_db


@pytest.fixture
def backend_choice(monkeypatch):
    """This file runs on the SQLAlchemy backend whatever the run chose."""
    monkeypatch.setenv(db.DB_BACKEND_ENV, "sqlalchemy")


def test_request_answers_503_while_no_slot_is_free_and_works_again_after(client, store):
    with infra_db.no_free_slot(store):
        refused = client.get("/auth/connection-check")

    assert refused.status_code == 503
    assert refused.headers["Retry-After"] == "1"
    assert client.get("/auth/connection-check").status_code == 200
