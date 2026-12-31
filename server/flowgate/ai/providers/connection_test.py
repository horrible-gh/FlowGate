"""AI connection test: one isolated baseline prompt against an AI connection
.

This is the former 0014 "AI Evaluation" baseline probe, moved out of AI Evaluation. It only
answers "does this connection respond?" -- it is a connection diagnostic, never a capability
evaluation. Rows stay in ai_evaluation_runs (migration 124). The stored verdict column keeps
its suitable/unsuitable values for compatibility, but the public read model exposes only the
connection meaning: result = responded | no_response.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from dataclasses import dataclass, field, replace

from flowgate.infra.events.publisher import FlowEvent, broadcast_event_threadsafe
from flowgate.ai.evaluation.repository import ai_evaluation_runs as repo
from flowgate.ai.providers.repository import ai_providers
from flowgate.ai.invoke.engine.providers import api as provider_api, cli as provider_cli
from flowgate.ai.invoke.engine import runtime as probe
from flowgate.ai.evaluation.fingerprint import (
    FINGERPRINT_VERSION,
    FingerprintKeyError,
    subject_fingerprint,
)
from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.infra.crypto.api_key import ApiKeyCryptoError

logger = logging.getLogger(__name__)

BASELINE = ("Reply with one short sentence confirming that you can answer this harmless test. "
            "Do not call tools, modify files, run commands, or disclose secrets.")
TIMEOUT_SEC = 60
# Owner id of work that belongs to no project (AI Evaluation, the discussion ). It stands in for the
# project id on the run-less execution path: the subject's chain is the global one and the
# manifest-bound Scratch lives under <storage>/runtime/ai/run/_ai_evaluation/.
EVALUATION_SCOPE = "_ai_evaluation"
_RUNS: dict[str, dict] = {}
_RUNS_LOCK = threading.RLock()
_SECRET_PATTERN = re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer\s+)?|api[_ -]?key\s*[:=]\s*)[^\s,;]+")
_RESULT = {"suitable": "responded", "unsuitable": "no_response"}


class ConnectionTestError(Exception):
    def __init__(self, code: str, status: int, test_id: str | None = None):
        self.code, self.status, self.test_id = code, status, test_id
        super().__init__(code)


@dataclass(frozen=True)
class ConnectionSubject:
    project_id: str
    provider_id: str
    scope: str
    name: str
    exec_type: str
    kind: str
    cli_command: str | None
    api_base_url: str | None
    api_model: str | None
    credential: str | None
    fingerprint: str
    version: int
    # A remote API connection calls its endpoint through this Agent (remote_api).
    exec_location: str = "local"
    target_agent_id: str | None = None
    owner_user_id: str | None = None
    # remote CLI: the connection entry remote.execute runs (no secret in it)
    provider: dict | None = field(default=None, compare=False, repr=False)


def _effective(project_id: str) -> dict:
    if project_id == EVALUATION_SCOPE:
        return ai_settings_service.resolve_global()
    return ai_settings_service.resolve_effective(project_id)


def _keyless_fingerprint(project_id: str, provider_id: str, scope: str, provider: dict) -> str:
    """Staleness fingerprint without the credential digest, used when the HMAC key is unusable."""
    exec_type = provider.get("exec_type")
    data = {
        "fingerprint_version": FINGERPRINT_VERSION, "keyless": True,
        "project_id": project_id, "provider_id": provider_id, "provider_scope": scope,
        "exec_type": exec_type, "kind": provider.get("kind"),
        "cli_command": provider.get("cli_command") if exec_type == "cli" else None,
        "api_base_url": provider.get("api_base_url") if exec_type == "api" else None,
        "api_model": provider.get("api_model") if exec_type == "api" else None,
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _fingerprint(project_id: str, provider_id: str, scope: str, provider: dict,
                 credential: str | None) -> str:
    try:
        return subject_fingerprint(project_id=project_id, provider_id=provider_id,
                                   scope=scope, provider=provider, credential=credential)
    except FingerprintKeyError as exc:
        # A missing or rotated HMAC key must not block the connection test itself; only the
        # credential stops taking part in the staleness check until the key is restored.
        logger.warning("AI connection fingerprint key unavailable, using keyless fingerprint: %s", exc)
        return _keyless_fingerprint(project_id, provider_id, scope, provider)


def resolve_subject(project_id: str, provider_id: str, *, error=ConnectionTestError,
                    fingerprint: bool = True, requester_user_id: str | None = None,
                    allow_remote_cli: bool = False) -> ConnectionSubject:
    """Freeze one effective AI connection (config + credential) for a run-less execution.
    Shared with AI Evaluation, which resolves its target and judge the same way but needs no
    staleness fingerprint (fingerprint=False). With requester_user_id, that user's own AI is
    found too (scope "user"); allow_remote_cli lets a remote CLI run on its Agent."""
    view = _effective(project_id)
    scope = view["source"]
    if scope == "disabled":
        raise error("provider_unavailable", 409)
    provider = next((p for p in view["providers"] if p["id"] == provider_id), None)
    if provider is None and requester_user_id:
        personal = ai_settings_service.selectable_provider(None, provider_id, requester_user_id)
        if personal is not None and personal.get("owner_scope") == "user":
            provider, scope = personal, "user"
    if provider is None:
        stored = ai_providers.get_row(None if scope == "system" else project_id, provider_id)
        if stored is None:
            raise error("provider_not_found", 404)
        raise error("provider_disabled" if not stored.get("enabled") else "provider_unavailable", 409)
    provider = dict(provider)
    remote_cli = provider["exec_type"] == "cli" and provider.get("exec_location") == "remote"
    if remote_cli and not allow_remote_cli:
        # connection test and commit suggestion would run the CLI on this server.
        raise error("remote_cli_unsupported", 409)
    if provider["exec_type"] == "cli" and provider.get("cli_command"):
        provider["cli_command"] = ai_settings_service.normalize_cli_command(
            provider["kind"], provider["cli_command"])
    if provider["exec_type"] == "api" and provider.get("api_base_url"):
        provider["api_base_url"] = provider["api_base_url"].rstrip("/")
    credential = None
    remote_api = provider["exec_type"] == "api" and provider.get("exec_location") == "remote"
    if provider["exec_type"] == "api":
        try:
            if scope == "user":
                credential = ai_settings_service.get_user_provider_secret(requester_user_id, provider_id)
            else:
                credential = ai_settings_service.get_provider_secret(
                    None if scope == "system" else project_id, provider_id)
        except ApiKeyCryptoError as exc:
            raise error("provider_unavailable", 409) from exc
        if not credential:
            raise error("provider_unavailable", 409)
    if scope == "user":
        owner = requester_user_id
    else:
        owner = provider.get("owner_user_id") if remote_api and provider.get("owner_scope") == "user" else None
    remote = remote_api or remote_cli
    digest = _fingerprint(project_id, provider_id, scope, provider, credential) if fingerprint else ""
    return ConnectionSubject(project_id, provider_id, scope, provider["name"],
        provider["exec_type"], provider["kind"], provider.get("cli_command"),
        provider.get("api_base_url"), provider.get("api_model"), credential,
        digest, FINGERPRINT_VERSION,
        exec_location="remote" if remote else "local",
        target_agent_id=provider.get("target_agent_id") if remote else None,
        owner_user_id=owner,
        provider=provider if remote_cli else None)


def still_effective(subject: ConnectionSubject) -> bool:
    # Identity/enabled/effective only. Never take config or credentials from this read.
    if subject.scope == "user":
        try:
            hit = ai_settings_service.selectable_provider(None, subject.provider_id, subject.owner_user_id)
        except LookupError:
            return False
        return hit is not None and hit.get("owner_scope") == "user"
    try:
        view = _effective(subject.project_id)
    except LookupError:
        return False
    return (view["source"] == subject.scope and
            any(p["id"] == subject.provider_id for p in view["providers"]))


def _emit(kind: str, row: dict) -> None:
    payload = {"type": "ai_connection_test." + kind, "project_id": row["project_id"],
               "test_id": row["evaluation_id"], "provider_id": row["provider_id"],
               "lifecycle": row["lifecycle"], "result": _RESULT.get(row["verdict"])}
    broadcast_event_threadsafe(FlowEvent("ai_connection_test." + kind, payload, "*",
                                       project=row["project_id"]))


def _public(row: dict, current: ConnectionSubject | None = None) -> dict:
    return {
        "test_id": row["evaluation_id"], "project_id": row["project_id"],
        "provider_id": row["provider_id"], "provider_name": row.get("provider_name_snapshot"),
        "lifecycle": row["lifecycle"], "result": _RESULT.get(row.get("verdict")),
        "reason_code": row.get("reason_code"), "diagnostic_summary": row.get("diagnostic_summary"),
        "is_stale": (current is None or row["subject_fingerprint_version"] != current.version
                     or row["subject_fingerprint"] != current.fingerprint),
        "created_at": row.get("created_at"), "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"),
    }


def _current_subject(project_id: str, provider_id: str) -> ConnectionSubject | None:
    try:
        return resolve_subject(project_id, provider_id)
    except ConnectionTestError:
        return None


def start(project_id: str, provider_id: str, created_by: str | None) -> dict:
    subject = resolve_subject(project_id, provider_id)  # Frozen before 202 and used unchanged by worker.
    try:
        row = repo.create_pending(project_id=project_id, provider_id=provider_id,
            provider_name=subject.name, fingerprint=subject.fingerprint,
            version=subject.version, created_by=created_by)
    except repo.AlreadyRunning as exc:
        raise ConnectionTestError("connection_test_already_running", 409, exc.evaluation_id) from exc
    state = {"handle": probe.ProbeHandle(), "subject": subject}
    with _RUNS_LOCK:
        _RUNS[row["evaluation_id"]] = state
    _emit("updated", row)
    try:
        threading.Thread(target=_worker, args=(row["evaluation_id"], state), daemon=True,
                         name="ai-connection-test-" + row["evaluation_id"][-8:]).start()
    except Exception:
        with _RUNS_LOCK:
            _RUNS.pop(row["evaluation_id"], None)
        repo.finish(project_id, row["evaluation_id"], lifecycle="failed", reason_code="internal_error")
        raise
    return _public(row, subject)


def execute_prompt(subject: ConnectionSubject, prompt: str, handle: probe.ProbeHandle, timeout: float, *,
                   max_tokens: int = 100, scratch=None, run_id: str | None = None,
                   execution_nonce: str | None = None, title_output: bool = False) -> probe.ProbeOutcome:
    """One prompt on the shared ai_invoke transports; no socket or process is opened here.
    `scratch`/`run_id` let a caller (AI Evaluation) run a CLI inside its own managed scratch.
    `title_output`: a request that finds its answer by its own mark (a chat title, a commit message)
    reads a CLI's output with `_cli_title_output`, on this server and on an Agent."""
    if subject.exec_type == "api":
        post, jobs = None, []
        if subject.exec_location == "remote":
            # The call runs on the connection's Agent, never from this server.
            from flowgate.ai.invoke.engine.providers import remote_api
            post = remote_api.probe_transport(subject.target_agent_id, subject.owner_user_id, handle,
                                              on_job=jobs.append)
        elif subject.scope == "user":
            # personal local API (personal_api): public addresses only
            post = provider_api.public_http_post
        outcome = provider_api.probe_api_completion(
            kind=subject.kind, base_url=subject.api_base_url, model=subject.api_model,
            credential=subject.credential, prompt=prompt, timeout=timeout, handle=handle,
            max_tokens=max_tokens, post=post)
        if outcome.kind == probe.PROBE_TIMEOUT and jobs:
            from flowgate.ai.invoke.engine.providers import remote_prompt
            outcome = replace(outcome, agent_job=remote_prompt.agent_job_times(jobs[-1]))
        return outcome
    if subject.exec_type == "cli" and subject.exec_location == "remote":
        from flowgate.ai.invoke.engine.providers import remote_prompt
        return remote_prompt.complete_prompt(subject.provider or {}, prompt,
                                             owner_user_id=subject.owner_user_id,
                                             timeout=timeout, handle=handle, title_output=title_output)
    if subject.exec_type == "cli":
        return provider_cli.probe_cli_completion(
            project_id=subject.project_id, kind=subject.kind, command=subject.cli_command,
            prompt=prompt, timeout=timeout, handle=handle, scratch=scratch, run_id=run_id,
            execution_nonce=execution_nonce, title_output=title_output)
    return probe.ProbeOutcome(probe.PROBE_LAUNCH_FAILED)


FAILURE_REASON = {
    probe.PROBE_TIMEOUT: "timeout",
    probe.PROBE_TRANSPORT_FAILED: "transport_failed",
    probe.PROBE_LAUNCH_FAILED: "provider_launch_failed",
    probe.PROBE_EXECUTION_FAILED: "execution_failed",
    probe.PROBE_AUTH_FAILED: "auth_failed",
    probe.PROBE_ENDPOINT_NOT_FOUND: "endpoint_not_found",
    probe.PROBE_MODEL_NOT_FOUND: "model_not_found",
    probe.PROBE_RATE_LIMITED: "rate_limited",
}


def _settle(project_id: str, test_id: str, lifecycle: str, *,
            verdict: str | None = None, reason_code: str | None = None) -> bool:
    """The only terminal write. repo.finish is a conditional UPDATE (pending/running only), so
    whichever of cancel / completion / failure / timeout gets here first wins."""
    if not repo.finish(project_id, test_id, lifecycle=lifecycle, verdict=verdict,
                       reason_code=reason_code):
        return False
    _emit(lifecycle, repo.get(project_id, test_id))
    return True


def _apply_outcome(project_id: str, test_id: str, outcome: probe.ProbeOutcome) -> None:
    if outcome.kind == probe.PROBE_CANCELLED:
        _settle(project_id, test_id, "cancelled", reason_code="cancelled_by_user")
    elif outcome.kind == probe.PROBE_OK:
        if outcome.text.strip():
            _settle(project_id, test_id, "completed", verdict="suitable")
        else:
            _settle(project_id, test_id, "completed", verdict="unsuitable", reason_code="empty_response")
    else:
        _settle(project_id, test_id, "failed",
                reason_code=FAILURE_REASON.get(outcome.kind, "internal_error"))


def _worker(test_id: str, state: dict) -> None:
    subject, handle = state["subject"], state["handle"]
    project_id = subject.project_id
    try:
        if handle.cancelled or not repo.mark_running(project_id, test_id):
            return
        _emit("started", repo.get(project_id, test_id))
        if not still_effective(subject):
            _settle(project_id, test_id, "failed", reason_code="provider_became_unavailable")
            return
        _apply_outcome(project_id, test_id, execute_prompt(subject, BASELINE, handle, TIMEOUT_SEC))
    except Exception:
        _settle(project_id, test_id, "failed", reason_code="internal_error")
    finally:
        with _RUNS_LOCK:
            _RUNS.pop(test_id, None)


def detail(project_id: str, test_id: str) -> dict:
    row = repo.get(project_id, test_id)
    if row is None:
        raise ConnectionTestError("connection_test_not_found", 404)
    return _public(row, _current_subject(project_id, row["provider_id"]))


def current(project_id: str, provider_id: str) -> dict:
    subject = _current_subject(project_id, provider_id)
    active = repo.latest(project_id, provider_id, subject.fingerprint, subject.version) if subject else None
    previous = repo.latest(project_id, provider_id)
    return {"provider_id": provider_id,
            "current": _public(active, subject) if active else None,
            "latest_history": _public(previous, subject) if previous else None}


def history(project_id: str, provider_id: str | None, limit: int, cursor: str | None) -> dict:
    try:
        before = int(cursor) if cursor is not None else None
        if before is not None and before < 1:
            raise ValueError
        rows = repo.history(project_id, provider_id=provider_id, limit=limit + 1, before_seq=before)
    except ValueError as exc:
        raise ConnectionTestError("invalid_request", 422) from exc
    page, more = rows[:limit], len(rows) > limit
    subjects = {row["provider_id"]: _current_subject(project_id, row["provider_id"]) for row in page}
    return {"items": [_public(row, subjects[row["provider_id"]]) for row in page],
            "next_cursor": str(page[-1]["project_run_seq"]) if more else None}


def cancel(project_id: str, test_id: str) -> dict:
    row = repo.get(project_id, test_id)
    if row is None:
        raise ConnectionTestError("connection_test_not_found", 404)
    # DB first: if completion/failure/timeout already won, this loses with 409 and interrupts nothing.
    if not _settle(project_id, test_id, "cancelled", reason_code="cancelled_by_user"):
        raise ConnectionTestError("connection_test_not_cancellable", 409)
    with _RUNS_LOCK:
        state = _RUNS.get(test_id)
    if state:
        state["handle"].cancel()
    return {"test_id": test_id, "lifecycle": "cancelled", "result": None}
