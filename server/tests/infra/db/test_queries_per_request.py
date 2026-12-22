"""One request sends no more queries on SQLAlchemy than on sqloader.

The numbers are the server's own ``[query-scope]`` lines, read with the request cache on as in the product.
"""
import logging
import re
from typing import NamedTuple

import pytest

from testkit import seed
from testkit.app import ApiClient

LOGGER = "flowgate.app.http.request_scope_middleware"
LINE = re.compile(r"\[query-scope\] .* db=(\d+) cached=(\d+) .*writes=(\d+)$")
SAVES = ("save on the screen", "submit")


class Counts(NamedTuple):
    db: int
    cached: int
    writes: int


@pytest.fixture
def measure(app, store_on, monkeypatch, caplog):
    """``measure(backend)``: the counts of each request, sent in the same order to a new database copy."""
    from config import settings

    monkeypatch.setenv("FLOWGATE_REQUEST_CACHE", "1")
    monkeypatch.setenv("FLOWGATE_QUERY_LOG", "1")

    def counted(send) -> Counts:
        caplog.clear()
        with caplog.at_level(logging.INFO, logger=LOGGER):
            response = send()
        assert response.status_code < 300, response.text
        lines = [LINE.search(record.getMessage()) for record in caplog.records if record.name == LOGGER]
        assert len(lines) == 1 and lines[0], lines
        return Counts(*map(int, lines[0].groups()))

    def run(backend: str) -> dict[str, Counts]:
        with store_on(backend):
            admin = seed.users.create_admin()
            project = seed.projects.create_project(admin)
            flow = seed.flows.create_flow(project)
            document = seed.documents.create_document(flow, admin, title="Counted")
            browser, worker = ApiClient(app, settings.CONTEXT), ApiClient(app, settings.CONTEXT)
            browser.login(admin)
            worker.token = seed.tokens.issue_worker_token(document, admin)["raw_token"]
            path = f"/api/v1/documents/{document['doc_id']}"
            submission = {"action": "edit", "project": project["project_id"], "module": flow.get("module") or "none",
                          "group_name": flow["group_id"], "doc_id": document["doc_id"], "edit_reason": "user_comment",
                          "content": "# Counted\n\nSubmitted\n"}
            return {
                "save on the screen": counted(lambda: browser.patch(f"{path}/content",
                                                                    json={"content": "# Counted\n\nBody\n"})),
                "read the document": counted(lambda: browser.get(path)),
                "read the body": counted(lambda: browser.get(f"{path}/content")),
                "list documents": counted(lambda: browser.get(
                    "/api/v1/documents", params={"project_id": project["project_id"], "group_id": flow["group_id"]})),
                "submit": counted(lambda: worker.post("/api/v1/inbox", json=submission)),
            }

    run("sqloader")   # what a process looks up only once is not counted against the backend that runs first
    return run


def test_counts_of_one_backend_repeat(measure):
    first, second = measure("sqloader"), measure("sqloader")

    assert first == second
    assert all(counts.db > 0 for counts in first.values())
    assert all(first[name].writes > 0 for name in SAVES)


def test_sqlalchemy_sends_no_more_queries_than_sqloader(measure):
    old, new = measure("sqloader"), measure("sqlalchemy")

    for name in old:
        print(f"{name}: sqloader {tuple(old[name])}, sqlalchemy {tuple(new[name])} (db, cached, writes)")
    assert {name: (old[name], new[name]) for name in old
            if new[name].db > old[name].db or new[name].writes > old[name].writes} == {}
