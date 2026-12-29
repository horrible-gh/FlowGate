"""HTTP/API transport (`provider_api.py`).

The wire, and only the wire: OpenAI- and Anthropic-compatible chat/tool calls, the JSON
POST helper, and the base-URL resolution (including the diagnostic-safe form that never
echoes a key). No run state, no registry, no chain, no judging -- `worker.py` owns the
agent loop that calls these and decides what the answers mean.
"""

from __future__ import annotations

import errno
import http.client
import json
import re
import socket
import urllib.error
import urllib.request
from typing import Optional
from urllib.parse import urlsplit

from flowgate.ai.invoke.engine.runtime import (
    ANTHROPIC_VERSION,
    API_MAX_TOKENS,
    PROBE_AUTH_FAILED,
    PROBE_CANCELLED,
    PROBE_ENDPOINT_NOT_FOUND,
    PROBE_LAUNCH_FAILED,
    PROBE_MODEL_NOT_FOUND,
    PROBE_OK,
    PROBE_RATE_LIMITED,
    PROBE_TIMEOUT,
    PROBE_TRANSPORT_FAILED,
    ProbeCancelled,
    ProbeOutcome,
    _svc,
    logger,
)


def _resolve_agent_api_base(
    operator_api_base: str, *, ignore_configured_override: bool = False,
) -> str:
    """Compute the address this server can reach itself at.

    Shared by external CLI process launch and, since the earlier implementation, the API provider's
    server-mediated self-HTTP (`_resolve_transport_api_base`) -- both ask the same
    question, "what address can this server use to reach itself?", and now get the
    same answer. The browser/operator origin remains in the stored run and in the
    help text/prompts a person reads. A configured agent origin wins; otherwise the
    host becomes loopback and the scheme is always http (this server has no TLS
    listener). A plain-http operator origin keeps its explicit port; an https one
    (a TLS proxy in front) or one without an explicit port uses the trusted local
    ``FLOWGATE_PORT``.

    ``ignore_configured_override``: skips the ``FLOWGATE_AGENT_API_BASE``
    branch entirely, as if it were unset, so a caller that already caught this
    function raising on a malformed override can retry for the same safe
    loopback+``FLOWGATE_PORT`` answer the "unset" case computes below -- never
    raises on that account. CLI launch never passes this; a broken CLI override
    must keep failing loud (spawn_failed), not silently launch against the wrong
    address.
    """
    from urllib.parse import urlsplit, urlunsplit

    if not operator_api_base:
        return operator_api_base
    parts = urlsplit(operator_api_base)
    try:
        operator_port = parts.port
    except ValueError as exc:
        raise ValueError(f"Invalid operator API base port: {exc}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(
            "operator API base must be an absolute http(s) URL with a hostname"
        )

    from config import settings as _settings

    configured = None
    if not ignore_configured_override:
        # System > Connection and logs: a saved address wins, a saved empty value means
        # "this server's address" whatever the environment says.
        from flowgate.account.settings.system import runtime_values
        saved = runtime_values.stored_text("agent_api_base")
        configured = (saved or None) if saved is not None else getattr(_settings, "FLOWGATE_AGENT_API_BASE", None)
    if configured is not None:
        setting = str(configured).strip()
        if not setting:
            raise ValueError(
                "FLOWGATE_AGENT_API_BASE must not be empty or whitespace"
            )
        agent = urlsplit(setting)
        try:
            agent_port = agent.port
        except ValueError as exc:
            raise ValueError(f"Invalid FLOWGATE_AGENT_API_BASE port: {exc}") from exc
        if (
            agent.scheme not in ("http", "https")
            or not agent.hostname
            or agent.username is not None
            or agent.password is not None
            or agent.path not in ("", "/")
            or agent.query
            or agent.fragment
        ):
            raise ValueError(
                "FLOWGATE_AGENT_API_BASE must be an http(s) origin "
                "(scheme://host[:port])"
            )
        netloc = agent.hostname
        if ":" in netloc:
            netloc = f"[{netloc}]"
        if agent_port is not None:
            netloc += f":{agent_port}"
        path = parts.path.rstrip("/")
        return urlunsplit((agent.scheme, netloc, path, parts.query, ""))

    # This server only ever listens in plain http on FLOWGATE_PORT; it has no TLS
    # listener of its own. An https operator origin therefore means a TLS-terminating
    # proxy sits in front, and both its scheme and its explicit port belong to that
    # proxy, not to this process: dialing https://127.0.0.1:<port> hits the plain
    # listener (or the proxy's port) and fails the TLS handshake. Loopback is reached
    # as http on FLOWGATE_PORT in that case. A plain-http operator origin keeps its
    # explicit port, as before.
    port = operator_port if parts.scheme == "http" else None
    if port is None:
        port = int(_settings.FLOWGATE_PORT)
        if not 1 <= port <= 65535:
            raise ValueError("FLOWGATE_PORT must be between 1 and 65535")
    path = parts.path.rstrip("/")
    return urlunsplit(("http", f"127.0.0.1:{port}", path, parts.query, ""))


def _sanitize_diagnostic_base(url: Optional[str]) -> Optional[str]:
    """Strip a live `api_base_url` down to a safe diagnostic snapshot.

    `operator_api_base`/`transport_api_base` store what this returns, never the raw
    value: run["api_base_url"] is browser/operator-supplied and unvalidated end to end
    (ai_invoke_routes._operator_facing_api_base -> token_routes._build_api_base ->
    str(request.base_url) -> ai_invoke_service.start_run(api_base_url=...)), and
    _resolve_agent_api_base's userinfo check only fires on its FLOWGATE_AGENT_API_BASE
    branch -- CLI providers, never this API path. Anything that fails to parse as an
    absolute http(s) URL, has no hostname, or carries an unparsable port becomes None
    outright rather than a partially-sanitized value: a NULL diagnostic column is
    honest about "could not be read safely"; a best-effort fragment is not.
    """
    if not url:
        return None
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    netloc = parts.hostname
    if ":" in netloc:
        netloc = f"[{netloc}]"
    if port is not None:
        netloc += f":{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def _resolve_transport_api_base(run: dict) -> str:
    """The address this hop's server-mediated self-HTTP should dial.

    All six mediated self-HTTP call sites (conversation_context, conversation_turn_
    register, api_bound_request, inbox_register, resolve_conflict, workflow_decide)
    used to send `run["api_base_url"]` -- the operator/browser origin -- straight
    back to themselves. That is fine when operator and agent origins coincide, but
    wrong in exactly the topology the regression hit for the CLI path: a public/proxy
    origin that this server cannot dial as itself. `_resolve_agent_api_base` already
    solved this for CLI launch; this wraps it for the API provider's self-HTTP and
    caches the result on `run` so every site that asks agrees within one hop. (The
    list above is that history's six; the earlier implementation has since moved two of them --
    conversation_context and read_document -- off self-HTTP to direct in-process
    calls, and they keep resolving here anyway so the per-hop diagnostic does not
    depend on which site runs first. See the branch note below the try/except.)

    a `FLOWGATE_AGENT_API_BASE` that is configured but unusable (typo,
    missing scheme, a path/query it must not carry) used to make this function fall
    back to `operator_base` -- silently reinstating the exact cross-instance/public
    topology the review traced the original 401 "Token is invalid" to, just reached
    through a broken override instead of a missing one. The override existing at
    all signals prod-type intent (operator and agent origins do NOT coincide), so
    that fallback is never safe. Retrying with the override ignored degrades to the
    same loopback+`FLOWGATE_PORT` address dev-type already trusts; only when no safe
    address can be computed at all is there truly nothing safer to fall back to than
    returning the operator base unchanged.

    ``operator_base_unsafe`` covers an unparseable operator base and a missing
    operator port when the server's configured port is also unusable.
    """
    cached = run.get("_transport_api_base_resolved")
    if cached:
        return cached
    operator_base = run.get("api_base_url") or ""
    try:
        resolved = _svc()._resolve_agent_api_base(operator_base)
        fallback_kind = "none"
    except ValueError:
        try:
            resolved = _svc()._resolve_agent_api_base(
                operator_base, ignore_configured_override=True,
            )
            fallback_kind = "override_ignored"
            logger.warning(
                "ai-invoke %s: FLOWGATE_AGENT_API_BASE could not be resolved for "
                "operator base %r, falling back to loopback for self-HTTP "
                "(operator base is never reused as a self-HTTP target here)",
                run.get("run_id"), operator_base,
            )
        except ValueError:
            fallback_kind = "operator_base_unsafe"
            logger.warning(
                "ai-invoke %s: transport base resolution failed for operator base %r, "
                "falling back to operator base for self-HTTP",
                run.get("run_id"), operator_base,
            )
            resolved = operator_base
    run["_transport_api_base_resolved"] = resolved
    # which of the three branches above just ran, so a caller that
    # persists transport_api_base (worker.py's seven "FIRST in this hop wins" sites:
    # the five that dial -- conversation_turn_register, api_bound_request,
    # resolve_conflict, workflow_decide, inbox_register -- plus the two the earlier implementation
    # moved in-process, the conversation_context prefetch in `_api_execute` and
    # `_api_read_document`, which resolve without dialing so the per-hop value does
    # not depend on call order) can persist WHY that base was
    # chosen alongside it -- "none" (no override involved, or a working override),
    # "override_ignored" (a configured-but-broken override was retried away, landing on
    # the safe loopback+FLOWGATE_PORT answer), or "operator_base_unsafe" (no safe
    # address could be computed -- the operator base itself failed to parse, or
    # FLOWGATE_PORT is unusable -- so the operator base rides through unchanged, the
    # one branch the review traced the original 401 to). A string, not a boolean: the two
    # exception branches are both "a fallback happened" but are not equally safe, and
    # collapsing them would hide exactly the distinction the earlier implementation exists to surface.
    run["_transport_fallback_kind_resolved"] = fallback_kind
    return resolved


# ── API adapter: minimal agent loop ─────────────────────────────

def _api_system_prompt() -> str:
    """Non-negotiable API-agent contract shared by OpenAI-compatible providers."""
    return (
        "You are a FlowGate API agent. Use the supplied tools to perform the bound work. "
        "A natural-language claim of completion never registers, replies, decides, or completes "
        "the work: call the required tool with its complete payload. Only use exposed tools and "
        "their declared JSON schemas. Use ordinary FlowGate read/search/git and "
        "Merge Context for reads, comparisons, history, and merge analysis. "
        "Persistent edits use canonical source mutation tools."
    )


def _api_help_prompt(prompt: str) -> str:
    """Match API-provider guidance to mediated tools; CLI mentions remain unchanged."""
    # Preserve item-specific pointers when converting CLI help addresses to tools.
    import re
    lines = []
    for line in prompt.splitlines():
        if "GET " in line and "/help" in line:
            match = re.search(r"/help/items/([a-zA-Z_]+)(?:/([a-zA-Z_]+))?", line)
            if match:
                pointer = f"read_help with item={match.group(1)}"
                if match.group(2):
                    pointer += f" and child={match.group(2)}"
                lines.append(re.sub(r"GET \S*/help/items/[a-zA-Z_]+(?:/[a-zA-Z_]+)?", pointer, line))
        else:
            lines.append(line)
    guidance = (
        "Use the `read_help` tool for personalized FlowGate help: empty input returns "
        "the index, item returns one item, and item plus child returns one child."
    )
    return guidance + "\n\n" + "\n".join(lines)


def _api_conflict_guidance(tool_names: list[str]) -> str:
    """how a resolve_conflict API run reaches what its (CLI-shaped) mention
    addresses over HTTP. Same contract, tool names instead of URLs."""
    # Tool schemas already enumerate names and parameters. Keep only the
    # transport mapping and read/submit contract here; do not repeat that list.
    return (
        "Use tools, not HTTP: remote/read maps to `read_source_file` (path, "
        "start_line/end_line, ref); other remote operations map to `*_source`; "
        "resolve-token maps to `resolve_git_conflict`. Read only needed lines "
        "(16,000-character result limit). Never resolve unread chunks; fix failed "
        "reads or stop. Submit each file as `chunks`, a few files per call with "
        "complete=false. Check remaining_conflicts; complete=true ends the job."
    )



def _is_glm_openai_provider(provider: dict) -> bool:
    """Identify GLM even when its OpenAI-compatible endpoint is configured as custom."""
    kind = str(provider.get("kind") or "").lower()
    base_url = str(provider.get("api_base_url") or "").lower()
    model = str(provider.get("api_model") or "").lower()
    return (
        kind in {"glm", "zhipu", "zai"}
        or model.startswith("glm-")
        or "bigmodel.cn" in base_url
        or "z.ai" in base_url
    )


def _is_transient_startup_transport_error(exc: BaseException) -> bool:
    """Return whether a pre-response failure is safe to retry on the same provider.

    HTTP errors, TLS/certificate failures, parsing/validation errors, and configuration
    errors intentionally stay outside this predicate. ``URLError`` is only transient
    when its wrapped reason is one of the socket conditions below.
    """
    transient_errnos = {
        errno.EAGAIN, errno.ECONNABORTED, errno.ECONNREFUSED, errno.ECONNRESET,
        errno.EHOSTUNREACH, errno.ENETDOWN, errno.ENETUNREACH, errno.ETIMEDOUT,
        # Windows resolver/socket codes are not consistently exposed through errno.
        10035, 10051, 10053, 10054, 10060, 10061, 11001, 11002,
    }
    seen: set[int] = set()
    current: object = exc
    while isinstance(current, BaseException) and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, urllib.error.HTTPError):
            return False
        if isinstance(current, (TimeoutError, socket.timeout, ConnectionError)):
            return True
        if isinstance(current, socket.gaierror):
            return True
        if isinstance(current, OSError) and current.errno in transient_errnos:
            return True
        if isinstance(current, urllib.error.URLError):
            current = current.reason
            continue
        current = current.__cause__ or current.__context__
    return False


def _abort_connection(conn) -> None:
    sock = getattr(conn, "sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        # A blocked reader holds a makefile() reference, so close() alone leaves the OS
        # handle open (and a timed recv asleep on Windows); _real_close() drops it now.
        try:
            getattr(sock, "_real_close", sock.close)()
        except OSError:
            pass
    try:
        conn.close()
    except OSError:
        pass


def _tracked_connection(base, handle):
    class _TrackedConnection(base):
        def connect(self):
            if not handle.bind(lambda: _abort_connection(self)):
                raise ProbeCancelled()
            super().connect()
            if handle.cancelled:
                _abort_connection(self)
                raise ProbeCancelled()

    return _TrackedConnection


class _TrackedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, handle):
        super().__init__()
        self._handle = handle

    def http_open(self, req):
        return self.do_open(_tracked_connection(http.client.HTTPConnection, self._handle), req)


class _TrackedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, handle):
        super().__init__()
        self._handle = handle

    def https_open(self, req):
        return self.do_open(
            _tracked_connection(http.client.HTTPSConnection, self._handle), req,
            context=self._context)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """A redirect answer stays an HTTPError: a public endpoint cannot bounce the call inward."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _public_connection(base, handle):
    """``base`` (abortable through ``handle`` when given) that connects only to checked public
    addresses (endpoint_guard.create_connection resolves the host at connect time)."""
    from flowgate.ai.providers import endpoint_guard
    cls = _tracked_connection(base, handle) if handle is not None else base

    class _PublicConnection(cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._create_connection = endpoint_guard.create_connection

    return _PublicConnection


class _PublicHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, handle):
        super().__init__()
        self._handle = handle

    def http_open(self, req):
        return self.do_open(_public_connection(http.client.HTTPConnection, self._handle), req)


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, handle):
        super().__init__()
        self._handle = handle

    def https_open(self, req):
        return self.do_open(
            _public_connection(http.client.HTTPSConnection, self._handle), req,
            context=self._context)


def public_http_post(url: str, headers: dict, body: dict, timeout: Optional[float], handle=None) -> dict:
    """the wire of a personal local API connection (a user's own API AI this server
    calls). Same answer and errors as ``_http_post_json``, but only public addresses are
    connected to, no redirect is followed and no environment proxy is used; a refused
    address ends as ``URLError`` whose reason is ``endpoint_guard.BlockedAddressError``."""
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirectHandler(),
        _PublicHTTPHandler(handle), _PublicHTTPSHandler(handle))
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def is_blocked_address_error(exc: BaseException) -> bool:
    """A call refused by the personal local API endpoint guard."""
    from flowgate.ai.providers.endpoint_guard import BlockedAddressError
    if isinstance(exc, urllib.error.URLError):
        exc = exc.reason
    return isinstance(exc, BlockedAddressError)


def _http_post_json(url: str, headers: dict, body: dict, timeout: float, handle=None) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    if handle is None:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    opener = urllib.request.build_opener(
        _TrackedHTTPHandler(handle), _TrackedHTTPSHandler(handle))
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_timeout_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: object = exc
    while isinstance(current, BaseException) and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (TimeoutError, socket.timeout)):
            return True
        if isinstance(current, urllib.error.URLError) and isinstance(current.reason, BaseException):
            current = current.reason
            continue
        current = current.__cause__ or current.__context__
    return False


_ERROR_BODY_SCAN_BYTES = 4096


def _http_error_body(exc: urllib.error.HTTPError) -> str:
    """Lower-cased head of an error body, for classification only (never logged or returned)."""
    try:
        return (exc.read(_ERROR_BODY_SCAN_BYTES) or b"").decode("utf-8", "replace").lower()
    except Exception:  # noqa: BLE001 - an unreadable body just means "no hint"
        return ""


def classify_http_error(exc: BaseException) -> Optional[str]:
    """Map an HTTP error status to a user-facing probe cause, or None.

    401/403 → the key; 429 → rate limit; 404 → the model when the provider's error names it
    (OpenAI `model_not_found`, Anthropic `model: ...`, Gemini `models/... is not found`),
    otherwise the address; a 400/422 that names the model is a model error too. Any other
    status stays a transport failure."""
    if not isinstance(exc, urllib.error.HTTPError):
        return None
    status = exc.code
    if status in (401, 403):
        return PROBE_AUTH_FAILED
    if status == 429:
        return PROBE_RATE_LIMITED
    if status in (400, 404, 422):
        body = _http_error_body(exc)
        if "model" in body:
            return PROBE_MODEL_NOT_FOUND
        if status == 404:
            return PROBE_ENDPOINT_NOT_FOUND
    return None


_IMAGE_WORDS = ("image", "mmproj", "multimodal")
_OTHER_REFUSAL_WORDS = ("model_not_found", "not_found_error", "invalid model", "unknown model", "api key", "api_key",
                        "authentication_error", "permission_error", "credit balance", "billing", "quota",
                        "rate_limit", "rate limit", "overloaded")
# "The model `name` does not exist", "model name not found": at most the name stands between the words.
_MISSING_MODEL = re.compile(r"\bmodels?\b\W*(?:\S+\s+)?(?:does not exist|(?:is |was )?not found)")


def is_image_refusal(exc: urllib.error.HTTPError) -> bool:
    """Whether the model server refused a request because of its images; ask only about a request that held some.

    Servers differ: vLLM answers 400 (``... is not a multimodal model``), llama.cpp 500 (``image input is not
    supported``), a size limit 413. A body that names another cause (a missing model, the key, a quota) decides
    first, also when it says "image": that may be part of the model's name. The words of a 4xx are not known for
    every server, so without such a cause one of these statuses is enough; a 5xx has to name images.
    ``classify_http_error`` cannot tell: it reads any 400 that says "model" as a missing model."""
    if exc.code not in (400, 413, 415, 422, 500, 501):
        return False
    body = _http_error_body(exc)
    if any(word in body for word in _OTHER_REFUSAL_WORDS) or _MISSING_MODEL.search(body):
        return False
    return exc.code < 500 or any(word in body for word in _IMAGE_WORDS)


# Why a 2xx answer carried no text (``ProbeOutcome.empty_reason``). Decided from the shape of
# the response only -- never from the model name -- so it holds for any compatible endpoint.
EMPTY_OUTPUT_LIMIT = "output_limit_reached"  # generation stopped at the output / context limit
EMPTY_REASONING_ONLY = "reasoning_only"  # reasoning came back, but no answer text
_LIMIT_FINISH_REASONS = frozenset({
    "length", "max_tokens", "max_output_tokens", "model_context_window_exceeded"})
_FINISH_REASON_CODE = re.compile(r"[a-z_]{1,40}\Z")
_USAGE_COUNT_KEYS = ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens")


def _count(value) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _openai_choice(data: dict) -> dict:
    choices = data.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    return first if isinstance(first, dict) else {}


def _openai_message_text(message: dict) -> str:
    """The answer text of an OpenAI-compatible message: a string, or a list of text parts."""
    content = message.get("content")
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content
                         if isinstance(part, dict) and part.get("type") in (None, "text", "output_text"))
    return str(content or "")


def _empty_answer_cause(kind: str, data: dict) -> tuple[str, str]:
    """``(empty_reason, diagnostic)`` of a 2xx answer without text. For an answer with text the
    reason still tells whether generation stopped at the output limit.

    The diagnostic carries the finish reason and counts only (tokens, length of the reasoning);
    no part of the response body is ever copied into it."""
    reasoning_chars = 0
    if kind == "claude":
        finish = data.get("stop_reason")
        for part in data.get("content") or []:
            if isinstance(part, dict) and part.get("type") in ("thinking", "redacted_thinking"):
                reasoning_chars += len(str(part.get("thinking") or part.get("data") or ""))
    else:
        choice = _openai_choice(data)
        finish = choice.get("finish_reason")
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        # llama.cpp and others answer with ``reasoning_content``, newer vLLM with ``reasoning``.
        reasoning_chars = max((len(message[key]) for key in ("reasoning_content", "reasoning")
                               if isinstance(message.get(key), str)), default=0)
    finish = finish if isinstance(finish, str) and _FINISH_REASON_CODE.fullmatch(finish) else ""
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    parts = ["finish_reason=" + (finish or "unknown")]
    for key in _USAGE_COUNT_KEYS:
        if _count(usage.get(key)) is not None:
            parts.append(f"{key}={usage[key]}")
    details = usage.get("completion_tokens_details")
    reasoning_tokens = _count(details.get("reasoning_tokens")) if isinstance(details, dict) else None
    if reasoning_tokens is not None:
        parts.append(f"reasoning_tokens={reasoning_tokens}")
    if reasoning_chars:
        parts.append(f"reasoning_chars={reasoning_chars}")
    if finish in _LIMIT_FINISH_REASONS:
        reason = EMPTY_OUTPUT_LIMIT
    elif reasoning_chars or reasoning_tokens:
        reason = EMPTY_REASONING_ONLY
    else:
        reason = ""
    return reason, " ".join(parts)


def probe_api_completion(
    *, kind: str, base_url: Optional[str], model: Optional[str], credential: Optional[str],
    prompt: str, timeout: float, handle, max_tokens: int = 100, post=None,
) -> ProbeOutcome:
    """One prompt/response round trip over the ai_invoke wire, abortable through `handle`.

    ``post``: the wire to use instead of this server's ``_http_post_json`` -- a remote API
    connection passes its Agent transport (``remote_api.AgentTransport``). A failure of the
    Agent leg itself ends as PROBE_LAUNCH_FAILED with its secret-free code in ``detail``."""
    if not base_url or not model or not credential:
        return ProbeOutcome(PROBE_LAUNCH_FAILED)
    base = base_url.rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ProbeOutcome(PROBE_TRANSPORT_FAILED)
    messages = [{"role": "user", "content": prompt}]
    if kind == "claude":
        url = base + "/v1/messages"
        headers = {"x-api-key": credential, "anthropic-version": ANTHROPIC_VERSION}
        body = {"model": model, "max_tokens": max_tokens, "messages": messages}
    else:
        url = base + "/chat/completions"
        headers = {"Authorization": "Bearer " + credential}
        body = {"model": model, "messages": messages}
    try:
        data = (post or _http_post_json)(url, headers, body, timeout, handle=handle)
    except ProbeCancelled:
        return ProbeOutcome(PROBE_CANCELLED)
    except Exception as exc:  # noqa: BLE001 - classified below, never surfaced with secrets
        if handle.cancelled:
            return ProbeOutcome(PROBE_CANCELLED)
        from flowgate.ai.invoke.engine.providers.remote_api import RemoteApiError
        if isinstance(exc, RemoteApiError):
            return ProbeOutcome(PROBE_LAUNCH_FAILED, detail=str(exc))
        if is_blocked_address_error(exc):
            # a personal local API address that is not public; nothing was sent.
            from flowgate.ai.providers.endpoint_guard import CODE_BLOCKED
            return ProbeOutcome(PROBE_LAUNCH_FAILED, detail=CODE_BLOCKED)
        if _is_timeout_error(exc):
            return ProbeOutcome(PROBE_TIMEOUT)
        cause = classify_http_error(exc)
        if cause:
            return ProbeOutcome(cause)
        if isinstance(exc, ValueError):
            # 2xx but not JSON: a web page or proxy answered, not the API (wrong base URL).
            return ProbeOutcome(PROBE_ENDPOINT_NOT_FOUND)
        return ProbeOutcome(PROBE_TRANSPORT_FAILED)
    if not isinstance(data, dict):
        return ProbeOutcome(PROBE_ENDPOINT_NOT_FOUND)
    if kind == "claude":
        text = "\n".join(part.get("text", "") for part in data.get("content", [])
                         if part.get("type") == "text")
    else:
        message = _openai_choice(data).get("message")
        text = _openai_message_text(message) if isinstance(message, dict) else ""
    if not text.strip():
        # No answer text: say why (output limit reached, reasoning only) instead of a bare
        # "empty response". Callers that only look at ``text`` are unaffected.
        empty_reason, diagnostic = _empty_answer_cause(kind, data)
        return ProbeOutcome(PROBE_OK, text, empty_reason=empty_reason, diagnostic=diagnostic)
    limit_reason, diagnostic = _empty_answer_cause(kind, data)
    if limit_reason == EMPTY_OUTPUT_LIMIT:
        # There is text, but generation stopped at the output limit: the answer is cut off.
        return ProbeOutcome(PROBE_OK, text, diagnostic=diagnostic, truncated=True)
    return ProbeOutcome(PROBE_OK, text)


def _call_anthropic(
    base_url: str, model: str, key: str, conversation: list[dict], timeout: float,
    tool_name: str, tool_desc: str, tool_schema: dict, force_tool: bool = False,
    max_tokens: Optional[int] = None, post=None, system_apart: bool = False,
) -> tuple[Optional[str], Optional[dict], dict]:
    # ``post``: a remote API connection's Agent transport; None = this server's wire.
    # ``system_apart``: send the leading system message as the top-level ``system`` field, where the Messages API
    # documents it (a system message with content may not be the first of ``messages``).
    apart = system_apart and bool(conversation) and conversation[0].get("role") == "system"
    multi = isinstance(tool_name, list)
    specs = tool_name if multi else [{"name": tool_name, "description": tool_desc, "schema": tool_schema}]
    data = (post or _svc()._http_post_json)(
        f"{base_url}/v1/messages",
        {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION},
        {
            "model": model,
            "max_tokens": max_tokens or API_MAX_TOKENS,
            **({"system": conversation[0]["content"]} if apart else {}),
            "messages": conversation[1:] if apart else conversation,
            "tools": [{"name": spec["name"], "description": spec["description"], "input_schema": spec["schema"]} for spec in specs],
            **({"tool_choice": ({"type": "any"} if multi else {"type": "tool", "name": specs[0]["name"]})} if force_tool else {}),
        },
        timeout,
    )
    from flowgate.ai.roles.invocations import ModelResponse
    body = data
    # Keep malformed response bodies on the worker's existing exception path.
    content = data.get("content") or []
    text_parts = [b.get("text", "") for b in content if b.get("type") == "text"]
    tool_calls = []
    exposed = {spec["name"] for spec in specs}
    for block in content:
        if block.get("type") == "tool_use":
            name = block.get("name")
            tool_calls.append({"id": block.get("id"), "name": name, "input": block.get("input")})
    assistant_msg = {"role": "assistant", "content": content}
    return ModelResponse(("\n".join(p for p in text_parts if p) or None), tool_calls, assistant_msg, body)


def _call_openai(
    base_url: str, model: str, key: str, conversation: list[dict], timeout: float,
    tool_name: str, tool_desc: str, tool_schema: dict, force_tool: bool = False, post=None,
) -> tuple[Optional[str], Optional[dict], dict]:
    # ``post``: a remote API connection's Agent transport; None = this server's wire.
    multi = isinstance(tool_name, list)
    specs = tool_name if multi else [{"name": tool_name, "description": tool_desc, "schema": tool_schema}]
    data = (post or _svc()._http_post_json)(
        f"{base_url.rstrip('/')}/chat/completions",
        {"Authorization": f"Bearer {key}"},
        {
            "model": model,
            "messages": conversation,
            "tools": [{"type": "function", "function": {"name": spec["name"], "description": spec["description"], "parameters": spec["schema"]}} for spec in specs],
            **({"tool_choice": ("required" if multi else {"type": "function", "function": {"name": specs[0]["name"]}})} if force_tool else {}),
        },
        timeout,
    )
    from flowgate.ai.roles.invocations import ModelResponse
    body = data
    # Keep malformed response bodies on the worker's existing exception path.
    choices = data.get("choices") or []
    message = (choices[0].get("message") if choices else None) or {}
    tool_calls = []
    for tc in message.get("tool_calls") or []:
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments", {})
        if isinstance(raw_args, dict):
            args = raw_args
        elif isinstance(raw_args, str):
            try:
                args = json.loads(raw_args or "{}")
            except (TypeError, ValueError):
                args = None
        else:
            args = None
        tool_calls.append({"id": tc.get("id"), "name": fn.get("name"), "input": args})
    # Keep every received call, including unknown names and malformed inputs, so the
    # dispatcher can emit a call-id-specific error instead of misclassifying it as a miss.
    return ModelResponse(message.get("content"), tool_calls, message, body)
