"""Request id for every HTTP request + token redaction in the access log.

B-R8 found that a failed ``/auth/refresh`` left no application log line and no request
identifier, and that the default uvicorn access log prints the query string verbatim -- which for
the SSE stream (``/api/v1/events/stream?token=<access JWT>``) means the access token itself.

* ``RequestIdMiddleware`` gives each HTTP request an id: a well-formed incoming ``X-Request-ID``
  is kept (so a proxy id can be followed end to end), anything else is replaced by a fresh one.
  The id is answered in the ``X-Request-ID`` response header and is readable from application
  code through ``current_request_id()`` (a contextvar; pure ASGI so it stays in the same task,
  see request_scope_middleware.py for why). An exception that escapes the request is tagged with the id
  (``request_id_of_exception``) so the server's later "Exception in ASGI application" record can be tied to it.
* ``ClientDisconnectMiddleware`` ends a request whose client went away before its body was read with one debug line.
* ``install_access_log_redaction()`` attaches a filter to the ``uvicorn.access`` logger that
  replaces the VALUE of ``token`` / ``access_token`` / ``refresh_token`` query parameters with
  ``[redacted]`` before the line is formatted. It is installed at app import, after uvicorn has
  configured logging, so it covers ``stg.py`` and the plain ``uvicorn`` CLI alike. It also attaches
  ``AgentClaimSummaryFilter``, which replaces the lines of empty Agent claims (204) with a count, and
  ``AccessLogFileFilter``, which writes every remaining line to ``logs/default.log`` as DEBUG and leaves
  only failed requests (4xx, 5xx) on the console, except a 401 for a sign-in whose time ran out.
"""
from __future__ import annotations

import contextvars
import copy
import logging
import re
import threading
import time
import uuid

from flowgate.infra.process.route_logging import get_logger, write_to_file_log

REQUEST_ID_HEADER = "x-request-id"
_INCOMING_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("flowgate_request_id", default=None)


def current_request_id() -> str | None:
    """The id of the HTTP request being handled, or None outside a request."""
    return _request_id.get()


# A request sent just before a computer sleeps arrives with a token that ran out meanwhile. The client renews the
# token and asks again, so the access boundary marks that 401 in the request scope. The access line carries no
# scope: the mark is readable through the contextvar while the server sends the answer, which is when it logs.
_SIGN_IN_EXPIRED_KEY = "flowgate.sign_in_expired"
_sign_in_expired: contextvars.ContextVar[bool] = contextvars.ContextVar("flowgate_sign_in_expired", default=False)


def mark_sign_in_expired(scope) -> None:
    """Keep the access line of this request off the console; ``logs/default.log`` still gets it."""
    scope[_SIGN_IN_EXPIRED_KEY] = True


# The id of the request an exception escaped from. The contextvar is reset when the request ends, but the server
# (uvicorn's "Exception in ASGI application") logs the escaped exception only after that; the tag lets the
# server_logs row of that very record point at its request (the earlier change the earlier implementation criterion (c)).
_EXC_REQUEST_ID_ATTR = "__flowgate_request_id__"


def _tag_exception(exc: BaseException, rid: str) -> None:
    if getattr(exc, _EXC_REQUEST_ID_ATTR, None):  # the innermost request keeps its id
        return
    try:
        setattr(exc, _EXC_REQUEST_ID_ATTR, rid)
    except Exception:  # noqa: BLE001 -- an exception type that refuses attributes just stays untagged
        pass


def request_id_of_exception(exc: BaseException | None) -> str | None:
    """The request id tagged on ``exc`` (or on an exception it wraps, chained or grouped), else None."""
    pending = [exc]
    seen: set[int] = set()
    while pending and len(seen) < 32:
        current = pending.pop(0)
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        rid = getattr(current, _EXC_REQUEST_ID_ATTR, None)
        if isinstance(rid, str) and rid:
            return rid
        pending.append(current.__cause__)
        pending.append(current.__context__)
        pending.extend(getattr(current, "exceptions", None) or ())
    return None


def _pick_request_id(scope) -> str:
    for name, value in scope.get("headers") or ():
        if name.lower() == REQUEST_ID_HEADER.encode("latin-1"):
            try:
                candidate = value.decode("latin-1").strip()
            except Exception:
                break
            if _INCOMING_ID.match(candidate):
                return candidate
            break
    return uuid.uuid4().hex


async def unhandled_error_response(request, exc):
    """ServerErrorMiddleware sits outside user middleware; echo the tagged id here.

    Starlette still re-raises the exception after sending this response, so uvicorn
    records the original traceback exactly once. Do not swallow or log it here.

    A lost database connection is answered 503 + Retry-After instead of 500:
    the client retries GETs and starts its connection recovery only on 502/503/504, so a 500 from a
    route that hit the dead pool after the cached auth check would leave that panel failed for good.
    """
    from starlette.responses import PlainTextResponse
    from flowgate.infra.db.resilience import unavailable  # lazy: resilience imports this module

    rid = request_id_of_exception(exc) or request.scope.get("flowgate.request_id")
    headers = {REQUEST_ID_HEADER: rid} if rid else {}
    if unavailable(exc):
        return PlainTextResponse("Service Temporarily Unavailable", status_code=503,
                                 headers={**headers, "Retry-After": "1"})
    return PlainTextResponse("Internal Server Error", status_code=500, headers=headers)


class RequestIdMiddleware:
    """Assign a request id, expose it to the handler and echo it in the response header."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = _pick_request_id(scope)
        scope["flowgate.request_id"] = rid
        token = _request_id.set(rid)
        header = (REQUEST_ID_HEADER.encode("latin-1"), rid.encode("latin-1"))

        async def send_with_id(message):
            if message.get("type") == "http.response.start":
                headers = [h for h in (message.get("headers") or []) if h[0].lower() != header[0]]
                headers.append(header)
                message = {**message, "headers": headers}
            expired = _sign_in_expired.set(bool(scope.get(_SIGN_IN_EXPIRED_KEY)))
            try:
                await send(message)
            finally:
                _sign_in_expired.reset(expired)

        try:
            # Reject decoded URL/header text before policy middleware can query the DB.
            from starlette.datastructures import Headers, QueryParams
            from starlette.responses import JSONResponse
            from flowgate.app.http.input_validation import has_nul

            if has_nul([scope.get("path", ""), list(QueryParams(scope.get("query_string", b"")).multi_items()),
                        list(Headers(scope=scope).items())]):
                await JSONResponse({"detail": "NUL characters are not allowed in request text"},
                                   status_code=422)(scope, receive, send_with_id)
                return
            await self.app(scope, receive, send_with_id)
        except BaseException as exc:
            _tag_exception(exc, rid)
            raise
        finally:
            _request_id.reset(token)


class ClientDisconnectMiddleware:
    """End a request whose client went away before its body was read, without an error record.

    The body may be read first by a middleware, an app-wide dependency or a route, so the exception is handled once,
    outside all of them. Only ``ClientDisconnect`` is handled; every other exception stays an error.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        from starlette.requests import ClientDisconnect
        from starlette.responses import Response

        started = False

        async def tracked_send(message):
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except ClientDisconnect:
            if started:
                raise
            # A closed tab or a dropped network is ordinary. The query stays out of the line: it may hold a token.
            get_logger(__name__).debug("client disconnected while the request body was read: route=%s %r request_id=%s",
                                       scope.get("method"), scope.get("path"), current_request_id())
            # Nobody receives this answer; the server expects one.
            await Response(status_code=400)(scope, receive, send)


# ``token=`` (SSE), ``access_token=`` / ``refresh_token=`` (defensive): keep the name, drop the value.
_SECRET_QUERY = re.compile(r"(?i)([?&](?:access_token|refresh_token|token)=)[^&#\s\"]*")
REDACTED = "[redacted]"


def redact_secrets(text: str) -> str:
    return _SECRET_QUERY.sub(lambda m: m.group(1) + REDACTED, text)


class AccessLogTokenRedactionFilter(logging.Filter):
    """Rewrite secret query values in a log record (args and message) before formatting."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and args:
            record.args = tuple(redact_secrets(a) if isinstance(a, str) else a for a in args)
        elif isinstance(args, dict) and args:
            record.args = {k: redact_secrets(v) if isinstance(v, str) else v for k, v in args.items()}
        if isinstance(record.msg, str) and "=" in record.msg:
            record.msg = redact_secrets(record.msg)
        return True


_CLAIM_PATH = "/api/v1/agent/jobs/claim"
CLAIM_SUMMARY_SECONDS = 300


def _idle_claim_client(record: logging.LogRecord) -> str | None:
    """The client host of an Agent ``claim`` answered 204, else None (an unfamiliar record included)."""
    args = record.args
    if not isinstance(args, tuple) or len(args) != 5:
        return None
    client, method, path, _http_version, status = args
    if not isinstance(client, str) or not isinstance(path, str) or method != "POST" or status != 204:
        return None
    if not path.partition("?")[0].endswith(_CLAIM_PATH):
        return None
    return client.rpartition(":")[0] or None


class AgentClaimSummaryFilter(logging.Filter):
    """Drop the access lines of empty Agent claims and log their count per client instead."""

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._started: float | None = None
        self._counts: dict[str, int] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        client = _idle_claim_client(record)
        if client is None:
            return True
        finished: dict[str, int] = {}
        with self._lock:
            now = time.monotonic()
            if self._started is None:
                self._started = now
            elapsed = now - self._started
            if elapsed >= CLAIM_SUMMARY_SECONDS:
                finished, self._counts, self._started = self._counts, {}, now
            self._counts[client] = self._counts.get(client, 0) + 1
        if finished:
            self._log_summary(finished, elapsed)
        return False

    @staticmethod
    def _log_summary(counts: dict[str, int], elapsed: float) -> None:
        try:
            clients = " ".join(f"{client}={count}" for client, count in sorted(counts.items()))
            logging.getLogger("LogAssist.log").debug(
                f"agent_claim_idle seconds={elapsed:.0f} total={sum(counts.values())} {clients}")
        except Exception:  # noqa: BLE001 -- the summary must never break a request or another log line
            pass


def _succeeded(record: logging.LogRecord) -> bool:
    """True for the access line of an answer below 400; an unfamiliar record is not one."""
    args = record.args
    return isinstance(args, tuple) and len(args) == 5 and isinstance(args[4], int) and args[4] < 400


class AccessLogFileFilter(logging.Filter):
    """Write each access line to ``logs/default.log`` as DEBUG; the console keeps only what did not succeed,
    except the 401 of an expired sign-in (``mark_sign_in_expired``).

    uvicorn logs every request at INFO to its own console handler and to no file. The file gets a copy, so the
    line a failed request leaves on the console stays as uvicorn wrote it.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        line = copy.copy(record)
        line.levelno, line.levelname = logging.DEBUG, logging.getLevelName(logging.DEBUG)
        write_to_file_log(line)
        return not (_succeeded(record) or _sign_in_expired.get())


def _attach_once(logger: logging.Logger, kind: type[logging.Filter]) -> logging.Filter:
    for existing in logger.filters:
        # By name, not isinstance: a test harness that re-imports this module must not stack a
        # second filter of a "different" class object on the process-wide logger.
        if type(existing).__name__ == kind.__name__:
            return existing
    flt = kind()
    logger.addFilter(flt)
    return flt


def install_access_log_redaction(logger_name: str = "uvicorn.access") -> AccessLogTokenRedactionFilter:
    """Attach the access log filters once (idempotent) and return the redaction filter.

    They run in this order: the file must get neither a token nor the lines of empty Agent claims.
    """
    logger = logging.getLogger(logger_name)
    redaction = _attach_once(logger, AccessLogTokenRedactionFilter)
    _attach_once(logger, AgentClaimSummaryFilter)
    _attach_once(logger, AccessLogFileFilter)
    return redaction
