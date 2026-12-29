"""A client that goes away before its request body was read ends quietly at the access boundary.

Without the body its target ids are unknown, so neither the project access check nor the route may run, and one
debug line is recorded instead of a traceback. An HTTP client cannot break off in the middle of a request, so the
ASGI messages are handed to the application directly.
"""
import json
import logging

import anyio
import pytest
from fastapi import FastAPI

from config import settings
from flowgate.account.identity.auth.access_boundary import AccessBoundaryMiddleware

LOGGER = "flowgate.account.identity.auth.access_boundary"
CONTEXT = settings.CONTEXT.rstrip("/")
DECIDE = "/api/v1/workflow/decide"
FRAGMENT = b'{"doc_id": "private-fragment'
PART = {"type": "http.request", "body": FRAGMENT, "more_body": True}
WHOLE = {"type": "http.request", "body": json.dumps({"note": "complete"}).encode(), "more_body": False}


def send(app, token, method, path, messages, query=""):
    """Hand ``messages`` and then only ``http.disconnect`` to ``app``; answers the messages the application sent."""
    incoming, answered = iter(messages), []

    async def receive():
        return next(incoming, {"type": "http.disconnect"})

    async def answer(message):
        answered.append(message)

    headers = [(b"host", b"testserver"), (b"content-type", b"application/json"), (b"x-request-id", b"disconnect-1"),
               (b"authorization", f"Bearer {token}".encode())]
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
             "method": method, "scheme": "http", "path": CONTEXT + path, "raw_path": (CONTEXT + path).encode(),
             "root_path": "", "query_string": query.encode(), "headers": headers,
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    anyio.run(app, scope, receive, answer)
    return answered


@pytest.mark.parametrize("method,path,messages,token_in_query", [
    ("POST", DECIDE, [PART], False),
    ("POST", DECIDE, [], False),
    ("GET", "/api/v1/projects", [], False),
    ("GET", "/api/v1/events/stream", [], True),
], ids=["part-of-the-body", "nothing-of-the-body", "read-without-a-body", "token-in-the-query"])
def test_a_request_cut_off_before_its_body_was_read_leaves_one_debug_line(
        app, client, caplog, method, path, messages, token_in_query):
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.DEBUG, logger=LOGGER)

    answered = send(app, client.token, method, path, messages, f"token={client.token}" if token_in_query else "")

    assert [message["status"] for message in answered if message["type"] == "http.response.start"] == [400]
    records = [record for record in caplog.records if record.name == LOGGER]
    assert [(record.levelno, record.exc_info, record.getMessage()) for record in records] == [
        (logging.DEBUG, None,
         f"client disconnected before the request body was read: route={method} {path} request_id=disconnect-1")]
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    assert client.token not in caplog.text and FRAGMENT.decode() not in caplog.text


@pytest.mark.parametrize("messages,reached", [([PART], []), ([WHOLE], ["route"])], ids=["cut-off", "complete"])
def test_the_route_runs_only_for_a_request_whose_body_was_read(client, messages, reached):
    small, calls = FastAPI(), []

    @small.post(CONTEXT + DECIDE)
    def decide():
        calls.append("route")
        return {}

    small.router.routes[-1].access_policies = {"POST": "authenticated"}
    small.add_middleware(AccessBoundaryMiddleware, routes=small.routes, context=CONTEXT)

    send(small, client.token, "POST", DECIDE, messages)

    assert calls == reached
