"""Remote API execution boundary.

An API connection whose ``exec_location`` is ``remote`` never calls the model endpoint
from this server. Every HTTP POST the API transport makes -- one model turn of a run
(``worker._api_execute``), one execution check / connection test, one title request -- becomes
one Agent Job on the connection's ``target_agent_id``:

  pre-check (the Agent is usable for this owner, reports ``ai_api``, has a working
  directory) -> Job (command line ``curl -q -K -``; URL, headers with the key and the JSON
  body travel only in the Job's stdin) -> watch (cancel / deadline) -> retrieve the result
  as its owner -> scrub -> hand the HTTP answer back exactly as the local transport would
  see it: a dict on 2xx, ``urllib.error.HTTPError`` carrying the body otherwise,
  ``TimeoutError``, ``urllib.error.URLError`` or ``ValueError`` (2xx that is not JSON).

So the tool loop, every document/source tool, the failure classification (auth_failed,
model_not_found, ...) and the judging stay on this server unchanged; only the wire to the
model moves to the Agent. The Agent needs no new code: the Job is an ordinary
``remote_cli`` Job and ``curl`` ships with Windows 10+, macOS and Linux.

A failure of the Agent leg itself (offline, refused, never claimed, curl missing...) is a
``RemoteApiError``. Inside a run it is a *remote final failure* like remote CLI: the
provider chain stops and the same request is not handed to another connection.

Secrets: the key is never on the command line. The Job input is emptied when the Agent
claims it, and the output is scrubbed when it is collected (``agents.jobs``).
"""
from __future__ import annotations

import http.client
import io
import json
import math
import secrets
import time
import urllib.error
from typing import Callable, Optional

from flowgate.ai.invoke.engine.runtime import ProbeCancelled, logger
from flowgate.ai.invoke.engine.providers import remote as provider_remote

POLL_SEC = 0.5
# The image files of one run's conversation together: what the Agent and a proxy before it take is not known.
IMAGE_BYTES_MAX = 10 * 1024 * 1024
# What the statement that stores a Job holds beside its input: the SQL text, the command line and the ids.
_STATEMENT_REST_BYTES = 64 * 1024
# Taken when a MySQL or MariaDB does not tell its own limit: the default of MariaDB, the smaller of the two.
ASSUMED_STATEMENT_BYTES = 16 * 1024 * 1024
# A call its caller left unbounded (a chat without a timeout) still gets a curl ceiling.
UNBOUNDED_CALL_SEC = 1800
# The Agent's own execution timer runs a little past curl's --max-time.
AGENT_MARGIN_SEC = 30
# Past the queue's stage limits (claim, start, run, cancel) the watch stops waiting.
WATCH_GRACE_SEC = 60

# Failure codes of the Agent leg (no secrets, no paths).
CAPABILITY_MISSING = "ai_api_capability_missing"
CURL_MISSING = "remote_api_curl_missing"
CURL_EXIT_TIMEOUT = 28
_CURL_NOT_FOUND_EXITS = frozenset({127, 9009})
_NOT_FOUND_WORDS = ("not found", "not recognized", "no such file", "cannot find")
_STATUS_MARK = "__FLOWGATE_HTTP_STATUS_"
_MESSAGE_MAX = 400


def is_remote_api(provider: dict) -> bool:
    """An API connection configured to run on a remote Agent."""
    return provider.get("exec_type") == "api" and provider.get("exec_location") == "remote"


class RemoteApiError(Exception):
    """The Agent leg failed before any HTTP answer existed. ``str()`` is secret-free."""

    def __init__(self, code: str, reason: str, *, cause: Optional[str] = None,
                 message: Optional[str] = None):
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.cause, self.message = code, reason, cause, message


# ── Agent checks ─────────────────────────────────────────────────────────────

def _agent(target_agent_id: str) -> dict:
    from flowgate.ai.agents.registry import AgentService
    return AgentService(provider_remote._store()).get(target_agent_id)


def agent_failure(target_agent_id: Optional[str], requester: Optional[str]) -> Optional[tuple[str, str]]:
    """Execution-time availability of the target Agent for a remote API call. None = usable.

    Same owner / registration / protocol / online rules as remote CLI (the Job is claimed
    through the same queue, which also needs ``ai_cli``), plus the ``ai_api`` capability."""
    failure = provider_remote.agent_failure(target_agent_id, requester)
    if failure is not None:
        return failure
    try:
        agent = _agent(target_agent_id)
    except Exception:  # noqa: BLE001 - vanished between the two reads
        return provider_remote.UNAVAILABLE, "agent_not_found"
    if not (agent.get("effective_capabilities") or {}).get("ai_api"):
        return provider_remote.UNAVAILABLE, CAPABILITY_MISSING
    return None


def binding(provider: dict) -> dict:
    """target Agent + requester from the stored connection (the authority at run time)."""
    return provider_remote._binding(provider)


def provider_secret(provider: dict, secret_scope: Optional[str] = None) -> Optional[str]:
    """The key of a remote API connection: a personal one is read as its owner's row."""
    from flowgate.account.settings.ai import service as ai_settings_service
    requester = binding(provider)["requester"]
    if requester:
        return ai_settings_service.get_user_provider_secret(requester, provider.get("id"))
    return ai_settings_service.get_provider_secret(secret_scope, provider.get("id"))


# ── curl wire ────────────────────────────────────────────────────────────────

def curl_command(agent_os: Optional[str]) -> str:
    """``curl.exe`` on Windows (PowerShell aliases bare ``curl``); ``-q`` skips any .curlrc."""
    program = "curl.exe" if (agent_os or "").strip().lower().startswith("win") else "curl"
    return program + " -q -K -"


def _quote(value: object) -> str:
    text = str(value)
    for raw, escaped in (("\\", "\\\\"), ('"', '\\"'), ("\n", "\\n"), ("\r", "\\r"), ("\t", "\\t")):
        text = text.replace(raw, escaped)
    return '"' + text + '"'


def curl_config(url: str, headers: dict, body: dict, max_time: int, nonce: str, body_behind: bool = False) -> str:
    """The curl config the Agent's curl reads from stdin (``-K -``).

    ``body_behind``: the body follows the config as it is instead of being one of its lines. curl refuses a config
    line above 10 MiB (above 100 KiB before 8.2), which a request with images passes; at ``data-binary = "@-"``,
    therefore the last line, it takes the rest of stdin as the body.

    The caller's whole limit bounds the connection too, as ``urlopen(timeout=...)`` does on the
    local transport: a fixed shorter connect timeout would end a 60/120-minute call early with
    curl exit 28, which ``http_answer`` reports as a timeout of the whole call."""
    lines = [
        f"url = {_quote(url)}",
        'request = "POST"',
        "globoff",
        "silent",
        "show-error",
        f"max-time = {int(max_time)}",
        f"connect-timeout = {max(1, int(max_time))}",
        f"header = {_quote('Content-Type: application/json')}",
    ]
    for name, value in headers.items():
        lines.append(f"header = {_quote(f'{name}: {value}')}")
    write_out = f"write-out = {_quote(chr(10) + _STATUS_MARK + nonce + '__%{http_code}' + chr(10))}"
    if body_behind:
        return "\n".join([*lines, write_out, 'data-binary = "@-"', json.dumps(body, ensure_ascii=True)])
    lines.append(f"data-binary = {_quote(json.dumps(body, ensure_ascii=True))}")
    lines.append(write_out)
    return "\n".join(lines) + "\n"


def stored_size(text: str) -> int:
    """Bytes of ``text`` inside the statement pymysql sends: it writes a backslash before these characters."""
    return len(text.encode("utf-8")) + sum(text.count(char) for char in "\0\n\r\x1a\"'\\")


def statement_limit(store) -> tuple[Optional[int], bool]:
    """``(bytes, verified)``: the largest statement the database takes, and whether that is known.

    None bytes: there is no such limit (PostgreSQL, SQLite). Not verified: there is one, but it could not be read;
    the bytes are ``ASSUMED_STATEMENT_BYTES`` then."""
    from flowgate.infra.db import dialect
    if store.dialect != dialect.MYSQL:
        return None, True
    try:
        return int(store._fetch_one("SELECT @@max_allowed_packet AS packet_bytes")["packet_bytes"]), True
    except Exception as exc:  # noqa: BLE001 - any failure leaves the limit unknown
        logger.warning("remote API: the statement limit of the database is unreadable (%s); assuming %d bytes",
                       type(exc).__name__, ASSUMED_STATEMENT_BYTES)
        return ASSUMED_STATEMENT_BYTES, False


def fitted_input(build: Callable[[], str], images, limit: Optional[int], verified: bool = True) -> str:
    """The Job input ``build`` makes, with the oldest images left out until the statement storing it fits ``limit``.

    A request that is too large without any image is refused only by a ``verified`` limit: an assumed one may be
    smaller than the real one."""
    while True:
        text = build()
        size = stored_size(text) + _STATEMENT_REST_BYTES
        if limit is None or size <= limit:
            return text
        if not images.drop_oldest():
            if not verified:
                return text
            raise RemoteApiError(provider_remote.JOB_REFUSED, f"request_too_large: {size} > {limit} bytes")


def parse_output(stdout: str, nonce: str) -> tuple[Optional[int], str]:
    """(HTTP status or None when there was no HTTP answer, response body)."""
    mark = _STATUS_MARK + nonce + "__"
    at = stdout.rfind(mark)
    if at < 0:
        return None, stdout
    body = stdout[:at]
    if body.endswith("\n"):
        body = body[:-1]
    if body.endswith("\r"):
        body = body[:-1]
    digits = stdout[at + len(mark):at + len(mark) + 3]
    status = int(digits) if digits.isdigit() else 0
    return (status or None), body


def _redact(text: str, secrets_seen: tuple[str, ...]) -> str:
    text = " ".join(str(text or "").split())
    for value in secrets_seen:
        if value and len(value) >= 4:
            text = text.replace(value, "[redacted]")
    text = provider_remote._SECRET_VALUE_RE.sub("[redacted]", text)
    text = provider_remote._SECRET_ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + "[redacted]", text)
    return text if len(text) <= _MESSAGE_MAX else text[:_MESSAGE_MAX - 1] + "…"


def http_answer(url: str, result: dict, nonce: str, secrets_seen: tuple[str, ...] = ()) -> dict:
    """Turn a finished curl Job into what ``_http_post_json`` returns or raises."""
    stdout = result.get("stdout") or ""
    stderr = result.get("stderr") or ""
    exit_code = result.get("child_exit_code")
    status, body = parse_output(stdout, nonce)
    if result.get("status") == "TIMED_OUT" or exit_code == CURL_EXIT_TIMEOUT:
        raise TimeoutError("remote API call timed out on the Agent")
    if status is None:
        lowered = stderr.lower()
        if exit_code in _CURL_NOT_FOUND_EXITS or (
                exit_code not in (None, 0) and "curl" in lowered
                and any(word in lowered for word in _NOT_FOUND_WORDS)):
            raise RemoteApiError(CURL_MISSING, "curl_not_found_on_agent")
        raise urllib.error.URLError(
            f"remote curl exit {exit_code}: {_redact(stderr, secrets_seen) or 'no HTTP answer'}")
    if 200 <= status < 300:
        return json.loads(body)
    raise urllib.error.HTTPError(url, status, http.client.responses.get(status, "HTTP error"),
                                 http.client.HTTPMessage(), io.BytesIO(body.encode("utf-8", "replace")))


def _header_secrets(headers: dict) -> tuple[str, ...]:
    """Every header value and its last word (the bare key after ``Bearer``), for redaction."""
    seen: list[str] = []
    for value in headers.values():
        text = str(value)
        seen.append(text)
        if text.split():
            seen.append(text.split()[-1])
    return tuple(sorted(set(seen), key=len, reverse=True))


# ── One POST as one Agent Job ────────────────────────────────────────────────

class AgentTransport:
    """A ``_http_post_json``-shaped callable: each POST runs as one Job on the target Agent."""

    def __init__(self, *, target_agent_id: Optional[str], requester: Optional[str], ai_run_id: str,
                 project_id: Optional[str] = None, graph_exec_id: Optional[str] = None,
                 group_id: Optional[str] = None, token_id: Optional[str] = None,
                 cancelled: Callable[[], bool] = lambda: False,
                 on_job: Optional[Callable[[dict], None]] = None,
                 on_failure: Optional[Callable[[RemoteApiError], None]] = None,
                 limit_store=None):
        self.target = target_agent_id
        self.requester = requester
        self.ai_run_id = ai_run_id
        self.project_id = project_id
        self.graph_exec_id = graph_exec_id
        self.group_id = group_id
        self.token_id = token_id
        self.cancelled = cancelled
        self.on_job = on_job
        self.on_failure = on_failure
        # The database asked how large a statement may be. None: the one the Jobs are stored in.
        self.limit_store = limit_store
        self.calls = 0
        # The images of a chat run's conversation (``image_delivery.RequestImages``), set once it exists.
        self.images = None
        # The Job of the current call, once it may exist. None: the call has none (yet).
        self.job: Optional[dict] = None

    def __call__(self, url: str, headers: dict, body: dict, timeout: Optional[float], handle=None) -> dict:
        self.job = None
        try:
            return self._post(url, headers, body, timeout, handle)
        except RemoteApiError as exc:
            if self.on_failure is not None:
                self.on_failure(exc)
            raise

    def _is_cancelled(self, handle) -> bool:
        return bool(self.cancelled() or (handle is not None and handle.cancelled))

    def _post(self, url, headers, body, timeout, handle) -> dict:
        from flowgate.ai.agents import jobs as agent_jobs
        from flowgate.workspace.project.settings.command_template import UnresolvedVariableError

        if self._is_cancelled(handle):
            raise ProbeCancelled()
        failure = agent_failure(self.target, self.requester)
        if failure is not None:
            raise RemoteApiError(*failure)
        agent = _agent(self.target)
        template = (agent.get("remote_workdir") or "").strip() or None
        if template is None:
            raise RemoteApiError(provider_remote.WORKDIR_UNSET, "remote_workdir_not_set",
                                 cause=provider_remote.CAUSE_WORKDIR_UNSET)
        job_id = "job_" + secrets.token_urlsafe(20)
        attempt_id = "att_" + secrets.token_urlsafe(20)
        try:
            workdir, mask = provider_remote.job_workdir_masked(template, job_id)
        except UnresolvedVariableError as exc:
            raise RemoteApiError(provider_remote.UNKNOWN_VARIABLE, ", ".join(exc.names)) from None
        max_time = UNBOUNDED_CALL_SEC if timeout is None else max(1, int(math.ceil(timeout)))
        nonce = secrets.token_hex(8)
        svc = agent_jobs.AgentJobService()
        owner = agent_jobs.retrieval_owner_for(self.ai_run_id)
        info = {"job_id": job_id, "attempt_id": attempt_id, "target_agent_id": self.target,
                "claimed_agent_id": None, "status": None, "workdir": mask(workdir)}
        # Held from before enqueue until the result is released: a probe id has no run
        # record, and the supervisor must not take this Job for an orphan while we wait.
        with agent_jobs.holding_retrieval(owner):
            return self._run_job(svc, owner, agent, url, headers, body, workdir, max_time, nonce,
                                 job_id, attempt_id, info, handle)

    def _run_job(self, svc, owner, agent, url, headers, body, workdir, max_time, nonce,
                 job_id, attempt_id, info, handle) -> dict:
        from flowgate.ai.agents.registry import AgentError
        verified = True
        if self.images is not None and self.images.used:
            limit, verified = statement_limit(self.limit_store or provider_remote._store())
            if not verified:
                self.images.note_size_unverified()
            # ``body`` holds the messages the images are in, so it shrinks when one is left out.
            stdin_text = fitted_input(lambda: curl_config(url, headers, body, max_time, nonce, body_behind=True),
                                      self.images, limit, verified)
        else:
            stdin_text = curl_config(url, headers, body, max_time, nonce)
        enqueued = False
        try:
            svc.enqueue_remote_cli(
                command_line=curl_command(agent.get("os")),
                stdin_text=stdin_text,
                cwd=workdir, timeout_seconds=max_time + AGENT_MARGIN_SEC,
                job_id=job_id, attempt_id=attempt_id, target_agent_id=self.target,
                requested_by_user_id=self.requester, project_id=self.project_id,
                ai_run_id=self.ai_run_id, graph_exec_id=self.graph_exec_id,
                retrieval_owner=owner, ai_group_id=self.group_id, ai_token_id=self.token_id,
            )
            enqueued = True
        except AgentError as exc:
            raise RemoteApiError(provider_remote.JOB_REFUSED, exc.code) from None
        except Exception as exc:
            # The driver's text may quote the row, which holds the key and the prompt: never log it.
            logger.warning("remote API Job %s enqueue failed (%s, sqlstate %s)",
                           job_id, type(exc).__name__, getattr(exc, "pgcode", None))
        if not enqueued:
            # The Job may have been stored before the error: name it and ask it to stop. Outside the
            # handler, so that no error logged from here on carries the driver's text as its context.
            self.job = info
            if self.on_job is not None:
                self.on_job(info)
            provider_remote._cancel_quietly(svc, {"run_id": self.ai_run_id}, job_id, attempt_id)
            raise RemoteApiError(provider_remote.JOB_REFUSED,
                                 "enqueue_failed" if verified else "enqueue_failed: request_size_unverified")
        self.job = info
        self.calls += 1
        if self.on_job is not None:
            self.on_job(info)
        try:
            try:
                stop = self._watch(svc, job_id, attempt_id, info, handle, max_time)
            except RemoteApiError:
                raise
            except Exception:
                logger.warning("remote API Job %s watch failed", job_id, exc_info=True)
                provider_remote._cancel_quietly(svc, {"run_id": self.ai_run_id}, job_id, attempt_id)
                raise RemoteApiError(provider_remote.WATCH_LOST, "watch_failed") from None
            try:
                result = provider_remote._collect_result(svc, job_id, attempt_id, owner)
            except Exception:
                logger.warning("remote API Job %s result retrieval failed", job_id, exc_info=True)
                raise RemoteApiError(provider_remote.RESULT_LOST, "retrieval_failed") from None
        finally:
            try:
                svc.release_ai_retrieval(job_id, attempt_id, owner)
            except Exception:
                logger.warning("remote API Job %s scrub deferred", job_id, exc_info=True)
        info.update(status=result.get("status"), claimed_agent_id=result.get("lease_owner_agent_id"))
        if self.on_job is not None:
            self.on_job(info)
        return self._settle(url, result, nonce, stop, _header_secrets(headers))

    def _watch(self, svc, job_id: str, attempt_id: str, info: dict, handle, max_time: int) -> Optional[str]:
        """Wait until the Job is terminal. Returns why it was asked to stop (None = it was not).

        A round in which a queue call fails on a temporary database error is tried again
        (``remote.FailureStreak``); the cancel check and both time limits still run in it."""
        from flowgate.ai.agents.jobs import (AI_CANCEL_GRACE_SECONDS, AI_CLAIM_WAIT_SECONDS,
                                             AI_START_WAIT_SECONDS, TERMINAL)
        started = time.monotonic()
        give_up = started + AI_CLAIM_WAIT_SECONDS + AI_START_WAIT_SECONDS + max_time + AGENT_MARGIN_SEC + WATCH_GRACE_SEC
        stop: Optional[str] = None
        stop_at = 0.0
        cancel_sent = False
        streak = provider_remote.FailureStreak()
        while True:
            failure = row = None
            try:
                svc.advance_ai_jobs()
            except Exception as exc:
                if not provider_remote.is_tolerable_failure(exc):
                    raise
                failure = exc
            try:
                row = svc.get_ai_job(job_id, attempt_id)
            except Exception as exc:
                if not provider_remote.is_tolerable_failure(exc):
                    raise
                failure = exc
            if row is not None:
                if row.get("lease_owner_agent_id"):
                    info["claimed_agent_id"] = row["lease_owner_agent_id"]
                info["status"] = row["status"]
                if row["status"] in TERMINAL:
                    return stop
            now = time.monotonic()
            if stop is None:
                if self._is_cancelled(handle):
                    stop = "cancel"
                elif now > give_up:
                    stop = "deadline"
                if stop is not None:
                    stop_at = now
            elif now - stop_at > 2 * AI_CANCEL_GRACE_SECONDS + WATCH_GRACE_SEC:
                raise RemoteApiError(provider_remote.UNCONFIRMED, "job_not_terminal_after_cancel")
            if stop is not None and not cancel_sent:
                try:
                    svc.cancel_ai_job(job_id, attempt_id)
                except Exception as exc:
                    if not provider_remote.is_tolerable_failure(exc):
                        raise
                    failure = exc
                else:
                    cancel_sent = True
                    if failure is None:
                        streak.reset()
                        continue
            if failure is not None:
                delay = streak.failed(failure)
            else:
                streak.reset()
                delay = POLL_SEC
            time.sleep(delay)

    def _settle(self, url: str, result: dict, nonce: str, stop: Optional[str],
                secrets_seen: tuple[str, ...]) -> dict:
        from flowgate.ai.agents import jobs as agent_jobs
        claimed = result.get("lease_owner_agent_id")
        status = result.get("status")
        if claimed and claimed != self.target:
            raise RemoteApiError(provider_remote.AGENT_MISMATCH, "claimed_by_other_agent")
        if stop == "cancel":
            raise ProbeCancelled()
        if status == "CANCELLED" and not claimed:
            if stop == "deadline":
                raise RemoteApiError(provider_remote.NO_CLAIM, "timeout_before_claim")
            raise RemoteApiError(provider_remote.NO_CLAIM, "not_claimed",
                                 cause=result.get("claim_wait_cause"),
                                 message=_redact(result.get("diagnostics") or "", secrets_seen) or None)
        if result.get("terminal_cause") == agent_jobs.CAUSE_SERVER_EXPIRED:
            raise RemoteApiError(provider_remote.UNCONFIRMED, "no_terminal_report")
        if status == "REJECTED" or (not result.get("started_at") and status == "FAILED"):
            words = " · ".join(
                value for value in (" ".join(str(result.get(key) or "").split())
                                    for key in ("end_reason", "diagnostics"))
                if value and value.lower() not in provider_remote._GENERIC_AGENT_REASONS)
            message = _redact(words, secrets_seen)
            cause = provider_remote.classify_agent_failure(
                message, "agent_rejected" if status == "REJECTED" else "agent_failed")
            code = provider_remote.REJECTED if status == "REJECTED" else provider_remote.NOT_STARTED
            raise RemoteApiError(code, f"{cause}: {message or status.lower()}", cause=cause,
                                 message=message or None)
        if not result.get("collected"):
            raise RemoteApiError(provider_remote.RESULT_LOST, "retrieval_not_owned")
        if not result.get("started_at") and status == "CANCELLED":
            raise RemoteApiError(provider_remote.NO_CLAIM, "not_started")
        if stop == "deadline":
            raise TimeoutError("remote API call did not finish on the Agent in time")
        return http_answer(url, result, nonce, secrets_seen)


# ── Bindings ─────────────────────────────────────────────────────────────────

def _final(run: dict, provider: dict, exc: RemoteApiError) -> None:
    """Record a remote final failure the way remote CLI does (chain stops, GUI shows why)."""
    info = run.setdefault("remote_job", {})
    run["remote_final_failure"] = {
        "code": exc.code, "reason": exc.reason, "provider_id": provider.get("id"),
        "target_agent_id": info.get("target_agent_id"),
        "claimed_agent_id": info.get("claimed_agent_id"),
        "job_id": info.get("job_id"), "attempt_id": info.get("attempt_id"),
        "cause": exc.cause, "message": exc.message, "workdir": info.get("workdir"),
    }
    info["failure_code"] = exc.code
    logger.warning("ai-invoke %s: remote API final failure %s (%s)", run.get("run_id"), exc.code, exc.reason)


def precheck(provider: dict, run: dict) -> Optional[tuple[str, str]]:
    """Before the first model call: owner rule and target Agent. None = go on."""
    bound = binding(provider)
    target, requester = bound["target_agent_id"], bound["requester"]
    run["remote_job"] = {"provider_id": provider.get("id"), "target_agent_id": target,
                         "claimed_agent_id": None, "job_id": None, "attempt_id": None,
                         "status": None, "workdir": None, "transport": "remote_api"}
    failure = None
    if requester is not None and run.get("issued_to") != requester:
        failure = RemoteApiError(provider_remote.UNAVAILABLE, "requester_not_owner")
    else:
        found = agent_failure(target, requester)
        if found is not None:
            failure = RemoteApiError(*found)
    if failure is None:
        return None
    _final(run, provider, failure)
    return "spawn_failed", str(failure)


def run_transport(provider: dict, run: dict) -> AgentTransport:
    """The transport of one run's model calls (after ``precheck``)."""
    from flowgate.ai.invoke.engine.runtime import _absolute_remaining_sec
    bound = binding(provider)
    info = run.setdefault("remote_job", {})

    def on_job(job: dict) -> None:
        info.update(job)
        run["remote_api_jobs"] = transport.calls

    def cancelled() -> bool:
        if run["cancel_event"].is_set():
            return True
        if run.get("chat_timeout_policy") and run.get("chat_timeout_sec") is None:
            return False
        return _absolute_remaining_sec(run) <= 0

    def on_failure(exc: RemoteApiError) -> None:
        from flowgate.ai.agents.jobs import AgentJobService
        _final(run, provider, exc)
        # ``info`` may still name the Job of an earlier call; only this call's own Job counts.
        job = transport.job
        if job is not None and not provider_remote._job_settled(
                AgentJobService(), run, job["job_id"], job["attempt_id"], info):
            # Only set here: the supervisor clears it once the Job is settled.
            run["remote_job_active"] = True

    transport = AgentTransport(
        target_agent_id=bound["target_agent_id"], requester=bound["requester"],
        ai_run_id=str(run.get("run_id") or ""), project_id=run.get("project_id") or None,
        graph_exec_id=run.get("graph_exec_id"), group_id=run.get("group_id") or None,
        token_id=run.get("token_id") or None, cancelled=cancelled, on_job=on_job,
        on_failure=on_failure,
    )
    return transport


def probe_transport(target_agent_id: Optional[str], requester: Optional[str], handle,
                    project_id: Optional[str] = None,
                    on_job: Optional[Callable[[dict], None]] = None) -> AgentTransport:
    """A run-less transport (execution check, connection test, title): one probe id per call site."""
    return AgentTransport(target_agent_id=target_agent_id, requester=requester,
                          ai_run_id="probe_" + secrets.token_urlsafe(16), project_id=project_id,
                          cancelled=lambda: bool(handle is not None and handle.cancelled), on_job=on_job)


def complete_prompt(provider: dict, prompt: str, *, timeout: float, max_tokens: int, handle=None,
                    project_id: Optional[str] = None):
    """One prompt on a remote API connection (title requests). Returns a ProbeOutcome."""
    from flowgate.ai.invoke.engine import runtime as rt
    from flowgate.ai.invoke.engine.providers import api as provider_api
    from flowgate.infra.crypto.api_key import ApiKeyCryptoError
    handle = handle or rt.ProbeHandle()
    bound = binding(provider)
    try:
        credential = provider_secret(provider)
    except ApiKeyCryptoError:
        return rt.ProbeOutcome(rt.PROBE_LAUNCH_FAILED)
    return provider_api.probe_api_completion(
        kind=provider.get("kind") or "openai", base_url=provider.get("api_base_url"),
        model=provider.get("api_model"), credential=credential, prompt=prompt, timeout=timeout,
        handle=handle, max_tokens=max_tokens,
        post=probe_transport(bound["target_agent_id"], bound["requester"], handle, project_id))
