"""AI-provider connection test / launch probe.

The AI-provider settings had no way to check whether a registered `cli_command` actually
runs on THIS host before a real document run fired it. The only feedback was
a document run failing deep in the chain with `end_reason == "all_providers_failed"`, which
reads to the operator as "the provider just doesn't work". This module ports the pattern
Git settings already uses — `git_service.test_connection()` driven by GitSettingsView's
"Test connection" button, which tests the CURRENT form values before saving —
to the AI-provider path.

It is a *launch* probe, not an end-to-end model call: it starts `cli_command` through the
same executor a real run uses (`process_runner.popen_kwargs`, shell=True), feeds the prompt
on stdin as UTF-8 bytes (the invoke path's contract — args are forbidden, cp932 truncation,
), waits a few seconds, and reports what happened:

    - login_required : the CLI says it has no login or the login expired (see
                       `login_required_in`); not a wrong command, the operator has to log in
                       as the service user.
    - command_failed : exited non-zero quickly (e.g. codex's platform-specific
                       `--sandbox` rejecting Windows — the review H1). stderr tail is the
                       diagnostic the operator could not otherwise see.
    - ok             : exited 0 within the window AND printed the model answer (the one-time
                       token the default prompt asks for; with a caller-supplied prompt, any
                       non-blank stdout). A command that exits 0 without an answer (help or
                       version text, no output) is `command_failed` / `no_response`.
    - launched       : still running at timeout (killed). The binary resolved and did not
                       fail immediately — the most a short probe can confirm for an
                       interactive CLI.

Every result also carries `permission_skip`: whether the command that was tested runs with
permission confirmation switched off. A CLI parked on an approval prompt
and a CLI thinking hard about the prompt are the same observation from out here, so the
probe states the mode rather than letting `launched` be read as "unattended runs work".

Nothing is persisted. Requires the same permission as saving the provider, so it grants no
new ability — saving already lets that principal register an arbitrary shell command.
"""
from __future__ import annotations

import logging
import re
import secrets
import subprocess
import time
import uuid
from pathlib import Path

from flowgate.infra.process import process_runner
from flowgate.infra.storage import temp_root
from flowgate.delivery.verify.runs import command as _tcs
from flowgate.account.settings.ai import service as _ai_settings

logger = logging.getLogger(__name__)

# Short by design: we are checking that the command *starts* and does not fail immediately,
# not that a model round-trip completes. Long enough to let a doomed launch (bad flag,
# unsupported sandbox, command-not-found) surface its non-zero exit and stderr.
PROBE_TIMEOUT_SEC = 12
# stdout/stderr are truncated to a tail — matches the 500-char fallback_history detail the
# invoke path already keeps, but a little roomier for interactive diagnosis.
OUTPUT_TAIL_CHARS = 2000
# Fed on stdin when the form carries no prompt. Codex / Copilot exit non-zero on an empty stdin
# ("No prompt provided"), so an empty probe reported every non-Claude CLI as broken.
# {token} is random per test: finding it in stdout shows a model answered this prompt, which
# help / version text printed by a command that ignores stdin never does.
DEFAULT_PROBE_PROMPT = "Reply with exactly this text and nothing else: {token}"


def _answered(stdout: str, token: str) -> bool:
    """A model answer was printed: the token when we asked for one, else any non-blank output."""
    return (token in stdout) if token else bool((stdout or "").strip())

# `login_required` rules. Only clear "no login / login expired" wording counts, so a wrong flag
# or a missing binary stays `command_failed`. Not verified against the real CLIs (none could be
# run here); a miss falls back to `command_failed`, never to a pass.
_LOGIN_RULES = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\bnot\s+(?:currently\s+)?(?:logged|signed)\s*in\b",
    r"\bnot\s+authenticated\b",
    r"\b(?:please|must|need\s+to)\s+(?:log|sign)[\s-]*in\b",
    r"\brun\s+[`'\"]?(?:/login\b|(?:claude|codex|copilot|gh|agy|gemini)\s+(?:auth\s+)?login\b)",
    r"\b(?:log[\s-]?in|sign[\s-]?in|authentication)\s+(?:is\s+)?required\b",
    r"\bunauthori[sz]ed\b",
    r"\b(?:login|session|credentials?|auth(?:entication)?\s+token|access\s+token|oauth\s+token)\s+(?:has\s+|have\s+)?(?:expired|is\s+invalid|are\s+invalid)\b",
    r"\binvalid\s+(?:credentials|authentication)\b",
))
# 126/127: the shell could not run / find the command; no login text can apply.
_NOT_RUNNABLE_EXIT = (126, 127)


def login_required_in(stdout: str, stderr: str, exit_code: "int | None") -> bool:
    """True when the output of a failed (or hung) CLI launch clearly asks for a login."""
    if exit_code == 0 or exit_code in _NOT_RUNNABLE_EXIT:
        return False
    text = f"{stderr or ''}\n{stdout or ''}"
    return any(rule.search(text) for rule in _LOGIN_RULES)


def probe_provider(form: dict) -> dict:
    """Run one connection test for the given editor form values.

    `form` keys: exec_type, kind, cli_command, api_base_url, prompt (all optional; an empty
    prompt falls back to DEFAULT_PROBE_PROMPT with a fresh token).
    Never raises — every failure mode is reported in the returned dict so the UI always has
    something to show.
    """
    exec_type = (form.get("exec_type") or "cli").strip()
    kind = (form.get("kind") or "").strip()
    host_os = _tcs.current_os()
    host_shell = _tcs.current_shell()

    base = {
        "ok": True,
        "exec_type": exec_type,
        "kind": kind,
        "os": host_os,
        "shell": host_shell,
        "launched": False,
        "timed_out": False,
        "permission_skip": False,
        "exit_code": None,
        "duration_ms": None,
        "stdout_tail": "",
        "stderr_tail": "",
    }

    # A saved system API connection gets one real prompt over the run transport.
    if exec_type == "api" and (form.get("provider_id") or "").strip():
        return _probe_saved_api(base, form["provider_id"].strip())

    # A saved remote CLI connection gets one prompt on its Agent.
    if exec_type == "cli" and (form.get("provider_id") or "").strip():
        remote = _probe_saved_remote_cli(base, form["provider_id"].strip())
        if remote is not None:
            return remote
        # A remote row whose saved connection is no longer a remote CLI is not run anywhere.
        if (form.get("exec_location") or "local") == "remote":
            return {**base, "status": "skipped", "reason": "provider_changed",
                    "message": "The saved connection is no longer a remote CLI; nothing was run."}

    # API providers are reached over HTTP, not spawned — a launch probe does not apply.
    # Report cleanly rather than pretending to test something (R1 scope is CLI).
    if exec_type != "cli":
        return {**base, "status": "skipped", "reason": "not_cli",
                "message": "Connection test currently supports CLI providers only."}

    # a remote CLI connection runs only on its Agent.
    # This launch probe would spawn it here, so it is refused like the other run-less paths.
    if (form.get("exec_location") or "local") == "remote":
        return {**base, "status": "skipped", "reason": "remote_cli_unsupported",
                "message": "Remote CLI connections run only on their Agent; this server does not launch them."}

    cli_command = (form.get("cli_command") or "").strip()
    if cli_command == "":
        return {**base, "status": "skipped", "reason": "required_for_cli",
                "message": "Enter a command before testing."}

    # probe the command the invoke path would actually spawn, not the raw
    # stored string. Without this the probe is not just inaccurate but inverted for codex —
    # the temp folder cwd below is never a git repo, so `codex exec` exits 1 before reading
    # stdin and every codex provider, however correct, comes back `command_failed`.
    cli_command = _ai_settings.normalize_cli_command(kind, cli_command)
    permission_rule = _ai_settings.permission_skip_rule(kind)
    permission_skip = _ai_settings.has_permission_skip(kind, cli_command)

    from flowgate.ai.invoke.engine.providers.cli import _agy_exit, _cli_stdin

    token = ""
    prompt_text = form.get("prompt") or ""
    if not prompt_text.strip():
        token = "fg-probe-" + secrets.token_hex(6)
        prompt_text = DEFAULT_PROBE_PROMPT.format(token=token)
    prompt = _cli_stdin(kind, prompt_text)

    # A throwaway scratch dir as cwd, so a command that writes files does not touch the
    # project tree. The env mirrors the three keys the invoke path injects (with harmless
    # values — this is not an authenticated run) plus FLOWGATE_OS / FLOWGATE_SHELL so the
    # child can tell which host it is on. GIT_CEILING_DIRECTORIES keeps a git the command
    # runs from finding a checkout the storage may sit inside.
    try:
        root = temp_root.make_in(temp_root.run_root(), "probe", uuid.uuid4().hex)
    except Exception as exc:  # noqa: BLE001 — the probe must never surface as a 500
        logger.warning("provider probe folder could not be made", exc_info=True)
        return {**base, "status": "command_failed", "reason": "command_failed",
                "message": f"Could not launch the command: {exc}",
                "stderr_tail": str(exc)[-OUTPUT_TAIL_CHARS:]}
    env = {
        "FLOWGATE_TOKEN": "",
        "FLOWGATE_SCRATCH": str(root),
        "FLOWGATE_API_BASE": (form.get("api_base_url") or "").strip(),
        "FLOWGATE_OS": host_os,
        "FLOWGATE_SHELL": host_shell,
        "GIT_CEILING_DIRECTORIES": str(temp_root.run_dir()),
    }

    started = time.monotonic()
    try:
        timed_out, exit_code, stdout, stderr = _run_probe(
            cli_command, root, PROBE_TIMEOUT_SEC, env, prompt,
        )
    except Exception as exc:  # noqa: BLE001 — the probe must never surface as a 500
        logger.warning("provider probe crashed", exc_info=True)
        return {**base, "status": "command_failed", "reason": "command_failed",
                "message": f"Could not launch the command: {exc}",
                "stderr_tail": str(exc)[-OUTPUT_TAIL_CHARS:]}
    finally:
        temp_root.remove(root)

    if kind == "gemini" and not timed_out:
        exit_code, stderr = _agy_exit(stdout or "", stderr or "", exit_code)
    duration_ms = int((time.monotonic() - started) * 1000)
    result = {
        **base,
        "duration_ms": duration_ms,
        "timed_out": timed_out,
        "permission_skip": permission_skip,
        "exit_code": exit_code,
        "stdout_tail": (stdout or "")[-OUTPUT_TAIL_CHARS:],
        "stderr_tail": (stderr or "")[-OUTPUT_TAIL_CHARS:],
    }

    if login_required_in(stdout or "", stderr or "", exit_code):
        return {**result, "launched": False, "status": "login_required",
                "reason": "login_required",
                "message": (
                    "The CLI has no valid login on this host (not logged in or expired). "
                    "Log in as the service user, then test again."
                )}
    if timed_out:
        # Still running when we pulled the plug: the binary resolved and did not fail fast.
        # For an interactive CLI waiting on a model, this is the healthy signal — and it is
        # also what a CLI stopped at an approval prompt looks like, which is why the mode is
        # spelled out for a kind that has one.
        waiting = "" if (permission_rule is None or permission_skip) else (
            " Note: this command still asks before it reads, writes or runs anything, and a"
            " FlowGate run has nobody to answer that prompt. Switch the permission-skip"
            " option on if this host needs unattended tool use."
        )
        return {**result, "launched": True, "status": "launched",
                "message": (
                    f"Command launched and was still running after {PROBE_TIMEOUT_SEC}s "
                    f"(then stopped). It did not fail immediately.{waiting}"
                )}
    if exit_code == 0:
        if not _answered(stdout or "", token):
            # Exit 0 is not a connection: help / version text or silence is no model answer.
            return {**result, "launched": True, "status": "command_failed", "reason": "no_response",
                    "message": (
                        f"Command exited 0 under {host_shell} but printed no model answer to the "
                        f"test prompt, so the AI connection is not confirmed."
                    )}
        return {**result, "launched": True, "status": "ok",
                "message": f"Command exited 0 under {host_shell} and answered."}
    return {**result, "launched": False, "status": "command_failed",
            "reason": "command_failed",
            "message": (
                f"Command exited with code {exit_code} under {host_shell}. "
                f"See the error output below."
            )}


API_PROBE_TIMEOUT_SEC = 30


# Agent-leg failures of a remote API connection the screen words on its own; any other
# remote code is shown as the generic remote_agent_failed (the code stays in the message).
REMOTE_API_PROBE_REASONS = frozenset({
    "remote_agent_unassigned", "remote_agent_unavailable", "remote_agent_offline",
    "remote_agent_no_response", "remote_agent_rejected", "remote_agent_failed_before_start",
    "remote_agent_workdir_unset", "remote_api_curl_missing", "ai_api_capability_missing",
    "ai_cli_capability_missing",
})


def _remote_probe_reason(detail: str) -> str:
    code, _, rest = detail.partition(":")
    sub = rest.strip().split(" ")[0] if rest else ""
    if sub in REMOTE_API_PROBE_REASONS:
        return sub
    return code if code in REMOTE_API_PROBE_REASONS else "remote_agent_failed"


def _probe_saved_api(base: dict, provider_id: str) -> dict:
    """One baseline prompt to a saved system API connection, with its stored key.

    status: ok (answered) | api_failed (reason = connection-test cause: auth_failed,
    endpoint_not_found, model_not_found, rate_limited, transport_failed, timeout,
    empty_response, ... or, for a remote API connection, why its Agent could not make the
    call: remote_agent_offline, ai_api_capability_missing, remote_api_curl_missing, ...) |
    skipped (reason = why it could not be tried). A remote API connection is tried on its
    Agent, never from this server. Nothing is stored and neither the key nor the response
    body is returned."""
    from flowgate.ai.invoke.engine import runtime as rt
    from flowgate.ai.providers import connection_test as ct

    try:
        subject = ct.resolve_subject(ct.EVALUATION_SCOPE, provider_id, fingerprint=False)
    except ct.ConnectionTestError as exc:
        return {**base, "status": "skipped", "reason": exc.code,
                "message": "This API connection cannot be tested now (disabled, missing or no API key)."}
    except Exception:  # noqa: BLE001 — the probe must never surface as a 500
        logger.warning("api provider probe could not resolve %s", provider_id, exc_info=True)
        return {**base, "status": "skipped", "reason": "internal_error",
                "message": "Could not read this API connection."}
    if subject.exec_type != "api":
        return {**base, "status": "skipped", "reason": "not_api",
                "message": "This connection is not an API connection."}
    remote = subject.exec_location == "remote"
    base = {**base, "kind": subject.kind, "exec_location": subject.exec_location}
    started = time.monotonic()
    try:
        outcome = ct.execute_prompt(subject, ct.BASELINE, rt.ProbeHandle(), API_PROBE_TIMEOUT_SEC,
                                    max_tokens=100)
    except Exception:  # noqa: BLE001
        logger.warning("api provider probe crashed", exc_info=True)
        outcome = rt.ProbeOutcome(rt.PROBE_TRANSPORT_FAILED)
    return _api_probe_result(base, outcome, remote, started)


REMOTE_CLI_PROBE_TIMEOUT_SEC = 120


def _probe_saved_remote_cli(base: dict, provider_id: str) -> "dict | None":
    """One baseline prompt of a saved system remote CLI on its (system) Agent.
    None when the saved connection is not a remote CLI."""
    from flowgate.ai.invoke.engine import runtime as rt
    from flowgate.ai.providers import connection_test as ct

    try:
        subject = ct.resolve_subject(ct.EVALUATION_SCOPE, provider_id, fingerprint=False,
                                     allow_remote_cli=True)
    except ct.ConnectionTestError as exc:
        return {**base, "status": "skipped", "reason": exc.code,
                "message": "This connection cannot be tested now (disabled or missing)."}
    except Exception:  # noqa: BLE001 — the probe must never surface as a 500
        logger.warning("remote cli probe could not resolve %s", provider_id, exc_info=True)
        return {**base, "status": "skipped", "reason": "internal_error",
                "message": "Could not read this connection."}
    if subject.exec_type != "cli" or subject.exec_location != "remote":
        return None
    base = {**base, "kind": subject.kind, "exec_location": "remote"}
    started = time.monotonic()
    try:
        outcome = ct.execute_prompt(subject, ct.BASELINE, rt.ProbeHandle(), REMOTE_CLI_PROBE_TIMEOUT_SEC)
    except Exception:  # noqa: BLE001
        logger.warning("remote cli probe crashed", exc_info=True)
        outcome = rt.ProbeOutcome(rt.PROBE_EXECUTION_FAILED)
    return _remote_cli_probe_result(base, outcome, started)


def _probe_my_remote_cli(base: dict, provider: dict, owner_user_id: str) -> dict:
    """One baseline prompt of the caller's own remote CLI on its Agent, as the owner."""
    from flowgate.ai.invoke.engine import runtime as rt
    from flowgate.ai.invoke.engine.providers import remote_prompt
    from flowgate.ai.providers import connection_test as ct

    provider = dict(provider)
    kind = provider.get("kind") or ""
    if provider.get("cli_command"):
        provider["cli_command"] = _ai_settings.normalize_cli_command(kind, provider["cli_command"])
    base = {**base, "exec_type": "cli", "kind": kind, "exec_location": "remote"}
    started = time.monotonic()
    try:
        outcome = remote_prompt.complete_prompt(provider, ct.BASELINE, owner_user_id=owner_user_id,
                                                timeout=REMOTE_CLI_PROBE_TIMEOUT_SEC)
    except Exception:  # noqa: BLE001
        logger.warning("personal remote cli probe crashed", exc_info=True)
        outcome = rt.ProbeOutcome(rt.PROBE_EXECUTION_FAILED)
    return _remote_cli_probe_result(base, outcome, started)


def _remote_cli_probe_result(base: dict, outcome, started: float) -> dict:
    """The probe answer of one remote CLI prompt: ok with the answer's head in stdout_tail,
    or command_failed with the Agent-side reason."""
    from flowgate.ai.invoke.engine import runtime as rt

    result = {**base, "duration_ms": int((time.monotonic() - started) * 1000),
              "timed_out": outcome.kind == rt.PROBE_TIMEOUT}
    text = (outcome.text or "").strip() if outcome.kind == rt.PROBE_OK else ""
    if text:
        return {**result, "launched": True, "status": "ok", "stdout_tail": text[:OUTPUT_TAIL_CHARS],
                "message": "The CLI answered through its Agent."}
    if outcome.kind == rt.PROBE_TIMEOUT:
        reason = "timeout"
    elif outcome.kind == rt.PROBE_OK:
        reason = "empty_response"
    else:
        # A remote CLI failure the screen has no Agent-leg wording for is remote_cli_failed,
        # not the remote API wording remote_agent_failed ("could not call the API").
        reason = _remote_probe_reason(outcome.detail or "")
        if reason == "remote_agent_failed":
            reason = "remote_cli_failed"
    return {**result, "status": "command_failed", "reason": reason,
            "message": f"The Agent could not run the CLI: {outcome.detail or reason}."}


def _api_probe_result(base: dict, outcome, remote: bool, started: float) -> dict:
    """The probe answer of one API prompt (system or personal, local or remote)."""
    from flowgate.ai.invoke.engine import runtime as rt
    from flowgate.ai.providers import connection_test as ct
    from flowgate.ai.providers import endpoint_guard

    result = {**base, "duration_ms": int((time.monotonic() - started) * 1000),
              "timed_out": outcome.kind == rt.PROBE_TIMEOUT}
    if outcome.kind == rt.PROBE_OK and outcome.text.strip():
        where = " through its Agent" if remote else ""
        return {**result, "launched": True, "status": "ok", "message": f"The API answered{where}."}
    if outcome.kind == rt.PROBE_LAUNCH_FAILED and outcome.detail == endpoint_guard.CODE_BLOCKED:
        return {**result, "status": "api_failed", "reason": endpoint_guard.CODE_BLOCKED,
                "message": "The API address is not a public internet address; nothing was sent."}
    if remote and outcome.kind == rt.PROBE_LAUNCH_FAILED and outcome.detail:
        reason = _remote_probe_reason(outcome.detail)
        return {**result, "status": "api_failed", "reason": reason,
                "message": f"The Agent could not make the API call: {outcome.detail}."}
    reason = ((outcome.empty_reason or "empty_response") if outcome.kind == rt.PROBE_OK
              else ct.FAILURE_REASON.get(outcome.kind, "transport_failed"))
    return {**result, "status": "api_failed", "reason": reason,
            "message": f"The API connection test failed: {reason}."}


def probe_user_api(owner_user_id: str, provider_id: str, expected: "dict | None" = None) -> dict:
    """Execution check of the caller's own saved API connection (or remote CLI, on its
    Agent as the owner) -- one baseline prompt with
    its stored key. A local one is called by this server toward a public address only
    (personal_api); a remote one by its Agent (remote_api). Another user's AI or a system AI
    is never tried here. Same answer shape as the system probe; nothing is stored and
    neither the key nor the response body is returned.

    ``expected`` is the row the screen showed (exec_type / exec_location). When the saved
    connection no longer matches it (a remote CLI row saved as local meanwhile, ...), nothing
    is run and the answer is skipped / provider_changed, as on the system probe.

    ``exec_type`` in the answer is the saved row's (cli for a remote CLI, api for an API
    connection); it is empty when no saved row of the caller's could be read."""
    from flowgate.account.settings.ai import service as ai_settings
    from flowgate.ai.invoke.engine import runtime as rt
    from flowgate.ai.invoke.engine.providers import personal_api, remote_api
    from flowgate.ai.providers import connection_test as ct

    base = {
        "ok": True, "exec_type": "", "kind": "", "os": _tcs.current_os(),
        "shell": _tcs.current_shell(), "launched": False, "timed_out": False,
        "permission_skip": False, "exit_code": None, "duration_ms": None,
        "stdout_tail": "", "stderr_tail": "",
    }
    try:
        provider = ai_settings.selectable_provider(None, provider_id, owner_user_id)
    except Exception:  # noqa: BLE001 — the probe must never surface as a 500
        logger.warning("personal api probe could not resolve %s", provider_id, exc_info=True)
        return {**base, "status": "skipped", "reason": "internal_error",
                "message": "Could not read this API connection."}
    changed_row = _own_changed_row(owner_user_id, provider_id, expected) if provider is None else None
    if changed_row is not None:
        # selectable_provider leaves out a row no run may execute (a remote CLI saved as a
        # local CLI meanwhile, a remote row whose Agent was cleared, ...), so the check below never
        # sees it. When the caller's own saved row no longer matches what the screen showed, say so.
        return {**base, "exec_type": changed_row.get("exec_type") or "", "status": "skipped",
                "reason": "provider_changed",
                "message": "The saved connection changed since the list was loaded; nothing was run."}
    if provider is None or provider.get("owner_scope") != "user":
        return {**base, "status": "skipped", "reason": "provider_unavailable",
                "message": "This API connection cannot be tested now (disabled or missing)."}
    base = {**base, "exec_type": provider.get("exec_type") or ""}
    if _saved_row_changed(provider, expected):
        return {**base, "status": "skipped", "reason": "provider_changed",
                "message": "The saved connection changed since the list was loaded; nothing was run."}
    if provider.get("exec_type") == "cli" and provider.get("exec_location") == "remote":
        return _probe_my_remote_cli(base, provider, owner_user_id)
    if provider.get("exec_type") != "api":
        return {**base, "status": "skipped", "reason": "not_api",
                "message": "This connection is not an API connection."}
    if not provider.get("api_key_set"):
        return {**base, "status": "skipped", "reason": "api_key_not_set",
                "message": "This API connection has no API key."}
    remote = provider.get("exec_location") == "remote"
    base = {**base, "kind": provider.get("kind") or "", "exec_location": "remote" if remote else "local"}
    started = time.monotonic()
    try:
        complete = remote_api.complete_prompt if remote else personal_api.complete_prompt
        outcome = complete(provider, ct.BASELINE, timeout=API_PROBE_TIMEOUT_SEC, max_tokens=100)
    except Exception:  # noqa: BLE001
        logger.warning("personal api probe crashed", exc_info=True)
        outcome = rt.ProbeOutcome(rt.PROBE_TRANSPORT_FAILED)
    return _api_probe_result(base, outcome, remote, started)


def _own_changed_row(owner_user_id: str, provider_id: str, expected: "dict | None") -> "dict | None":
    """The caller's own saved row (read directly, runnable or not) when it differs from the
    row the screen showed, else None. Another user's row, a system row or a missing row is never
    reported as changed -- those stay provider_unavailable."""
    if not expected:
        return None
    from flowgate.ai.providers.repository import ai_providers as _ai_db
    try:
        row = _ai_db.get_public_row(provider_id)
    except Exception:  # noqa: BLE001 — the probe must never surface as a 500
        logger.warning("personal probe could not read the saved row %s", provider_id, exc_info=True)
        return None
    if not row or row.get("owner_scope") != _ai_db.OWNER_USER or row.get("owner_user_id") != owner_user_id:
        return None
    return row if _saved_row_changed(row, expected) else None


def _saved_row_changed(provider: dict, expected: "dict | None") -> bool:
    """True when the screen named the row it showed and the saved connection differs from
    it in exec_type or exec_location. Without an expectation (older clients) nothing is checked."""
    if not expected:
        return False
    for field in ("exec_type", "exec_location"):
        want = (expected.get(field) or "").strip()
        if not want:
            continue
        have = provider.get(field) or ("local" if field == "exec_location" else "")
        if want != have:
            return True
    return False


def _run_probe(
    cmd: str,
    root: Path,
    timeout: int,
    env: dict,
    prompt: str,
) -> tuple[bool, "int | None", str, str]:
    """Spawn cmd, feed `prompt` on stdin (UTF-8), and wait up to `timeout` seconds.

    Returns (timed_out, exit_code, stdout, stderr). On timeout the whole process tree is
    killed (reusing the invoke path's primitives) and partial output is recovered.
    """
    kwargs = process_runner.popen_kwargs(root, env, include_stdio=True,
                                         policy=process_runner.CHILD_ENV_POLICY_CLI)
    kwargs["stdin"] = subprocess.PIPE

    proc = subprocess.Popen(cmd, **kwargs)
    try:
        stdout, stderr = proc.communicate(input=prompt.encode("utf-8"), timeout=timeout)
        return (
            False,
            proc.returncode,
            process_runner.safe_decode(stdout),
            process_runner.safe_decode(stderr),
        )
    except subprocess.TimeoutExpired:
        process_runner.kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except Exception:
            stdout, stderr = b"", b""
        return (
            True,
            None,
            process_runner.safe_decode(stdout),
            process_runner.safe_decode(stderr),
        )
