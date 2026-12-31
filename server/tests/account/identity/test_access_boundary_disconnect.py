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
from flowgate.infra.observability import ClientDisconnectMiddleware
from testkit import seed

LOGGER = "flowgate.account.identity.auth.access_boundary"
OUTER_LOGGER = "flowgate.infra.observability"
CONTEXT = settings.CONTEXT.rstrip("/")
DECIDE = "/api/v1/workflow/decide"
FRAGMENT = b'{"doc_id": "private-fragment'
PART = {"type": "http.request", "body": FRAGMENT, "more_body": True}
WHOLE = {"type": "http.request", "body": json.dumps({"note": "complete"}).encode(), "more_body": False}


def send(app, token, method, path, messages, query="", content_type="application/json"):
    """Hand ``messages`` and then only ``http.disconnect`` to ``app``; answers the messages the application sent."""
    incoming, answered = iter(messages), []

    async def receive():
        return next(incoming, {"type": "http.disconnect"})

    async def answer(message):
        answered.append(message)

    headers = [(b"host", b"testserver"), (b"content-type", content_type.encode()),
               (b"x-request-id", b"disconnect-1"),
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


# FastAPI reads the JSON body of the public route itself and answers 400, so nothing reaches the middleware there.
@pytest.mark.parametrize("path,content_type,recorded", [
    ("/auth/login", "application/json", False),
    ("/api/v1/projects/{project_id}/files/upload", "multipart/form-data; boundary=cut", True),
], ids=["public-route", "upload"])
def test_a_body_the_access_boundary_does_not_read_is_cut_off_quietly_too(
        app, client, project, caplog, path, content_type, recorded):
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.DEBUG, logger=OUTER_LOGGER)
    path = path.format(project_id=project["project_id"])

    answered = send(app, client.token, "POST", path, [PART], content_type=content_type)

    assert [message["status"] for message in answered if message["type"] == "http.response.start"] == [400]
    records = [record for record in caplog.records if record.name == OUTER_LOGGER]
    line = (logging.DEBUG, None, "client disconnected while the request body was read: "
                                 f"route=POST {CONTEXT + path!r} request_id=disconnect-1")
    assert [(record.levelno, record.exc_info, record.getMessage()) for record in records] == [line] * recorded
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    assert client.token not in caplog.text and FRAGMENT.decode() not in caplog.text


def test_a_disposal_cut_off_in_its_body_does_not_dispose_of_the_flow(app, client, project):
    from flowgate.workspace.project.repository import group_events

    flow = seed.flows.create_flow(project)

    answered = send(app, client.token, "POST", f"/api/v1/groups/{flow['group_id']}/dispose", [PART],
                    content_type="text/plain")

    assert [message["status"] for message in answered if message["type"] == "http.response.start"] == [400]
    assert group_events.get_group_events(flow["group_id"]) == []


def test_another_exception_still_leaves_the_disconnect_middleware():
    async def failing(scope, receive, answer):
        raise RuntimeError("broken route")

    with pytest.raises(RuntimeError, match="broken route"):
        send(ClientDisconnectMiddleware(failing), "none", "POST", DECIDE, [WHOLE])
