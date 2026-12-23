"""One request sends no more queries than when they were last counted.

The numbers are the server's own ``[query-scope]`` lines, read with the request cache on as in the product.
"""
import logging
import re
from typing import NamedTuple

import pytest

from testkit import db, seed
from testkit.app import ApiClient

LOGGER = "flowgate.app.http.request_scope_middleware"
LINE = re.compile(r"\[query-scope\] .* db=(\d+) cached=(\d+) .*writes=(\d+)$")
SAVES = ("save on the screen", "submit")
# (queries, writes) of each request. Lower a number when a change sends fewer.
COUNTED = {
    "sqlite": {"save on the screen": (105, 9), "read the document": (6, 0), "read the body": (1, 0),
               "list documents": (1, 0), "submit": (62, 11)},
    "postgres": {"save on the screen": (109, 5), "read the document": (6, 0), "read the body": (1, 0),
                 "list documents": (1, 0), "submit": (63, 10)},
}


class Counts(NamedTuple):
    db: int
    cached: int
    writes: int


@pytest.fixture
def measure(app, store_on, monkeypatch, caplog):
    """``measure()``: the counts of each request, sent in the same order to a new database copy."""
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

    def run() -> dict[str, Counts]:
        with store_on("sqlalchemy"):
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

    run()   # what a process looks up only once is not counted
    return run


def test_counts_repeat(measure):
    first, second = measure(), measure()

    assert first == second
    assert all(counts.db > 0 for counts in first.values())
    assert all(first[name].writes > 0 for name in SAVES)


def test_no_request_sends_more_queries_than_counted(measure):
    counted, now = COUNTED[db.db_kind()], measure()

    assert set(now) == set(counted)
    assert {name: (counted[name], counts) for name, counts in now.items()
            if counts.db > counted[name][0] or counts.writes > counted[name][1]} == {}
