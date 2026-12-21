"""How a remote Agent's refusal or pre-start failure is classified and redacted.

Moved out of ``remote`` unchanged; ``remote`` re-exports every name, so ``remote.<name>``
keeps working.
"""
from __future__ import annotations

import re
from typing import Optional


# Causes of an Agent's refusal / pre-start failure, read from its own end_reason and
# diagnostics (first match wins). The GUI words each one; anything else stays the
# generic agent_rejected / agent_failed with the Agent's own text.
CAUSE_WORKDIR_UNSET = "workdir_unset"
_CAUSES = (
    ("permission_denied", ("permission denied", "access is denied", "access denied", "eacces", "eperm",
                           "operation not permitted", "not permitted", "read-only file system", "erofs")),
    ("workdir_create_failed", ("cannot create", "can't create", "could not create", "couldn't create",
                               "failed to create", "unable to create", "create failed", "creation failed",
                               "mkdir")),
    ("workdir_missing", ("does not exist", "doesn't exist", "not exist", "no such file", "enoent",
                         "not found", "missing")),
    ("path_invalid", ("invalid", "outside", "escape", "symlink", "link", "not a directory", "enotdir",
                      "absolute", "relative", "name too long", "enametoolong", "illegal")),
)
# A directory cause needs the text to be about the directory ("command not found" is not).
_DIRECTORY_WORDS = ("workspace", "workdir", "working dir", "cwd", "directory", "folder", "path", "mkdir")
_DIRECTORY_CAUSES = frozenset({"workdir_create_failed", "workdir_missing", "path_invalid"})
_GENERIC_AGENT_REASONS = frozenset({"rejected", "failed", "failed_before_start", "error"})
_AGENT_MESSAGE_MAX = 400
_SECRET_VALUE_RE = re.compile(r"(?i)\b(agc|enr|fgt|tok)_[A-Za-z0-9_\-]{8,}")
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api[_-]?key|credential)(\s*[=:]\s*)[^\s,;\"']+")


def _add_variable_mask(run: dict, mask) -> None:
    """Every recorded output of the run goes through ``mask`` too (no_mask adds nothing)."""
    from flowgate.workspace.project.settings.command_template import combine_masks, no_mask
    if mask is no_mask:
        return
    held = run.get("_variable_mask")
    run["_variable_mask"] = mask if held is None else combine_masks(held, mask)


def _variable_mask(run: dict):
    """The run's mask for substituted variables; the identity when none was substituted."""
    from flowgate.workspace.project.settings.command_template import no_mask
    return run.get("_variable_mask") or no_mask


def _redact(text: str, run: dict) -> str:
    """No credential, run token or prompt echo leaves in a failure text; paths stay."""
    from flowgate.ai.invoke.engine.runtime import _known_run_prompts, _known_run_raw_tokens, _redact_secrets
    tokens = _known_run_raw_tokens(run) | {t for t in (run.get("raw_token"),) if t}
    text = _redact_secrets(text, tokens, _known_run_prompts(run)) or ""
    # a substituted variable may have put a secret into the command or directory
    text = _variable_mask(run)(text)
    text = _SECRET_VALUE_RE.sub("[redacted]", text)
    return _SECRET_ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + "[redacted]", text)


def classify_agent_failure(text: str, default: str, workdir: Optional[str] = None) -> str:
    """The cause of an Agent refusal / pre-start failure from its own words."""
    lowered = (text or "").lower()
    about_directory = (any(word in lowered for word in _DIRECTORY_WORDS)
                       or bool(workdir and workdir.lower() in lowered))
    for cause, needles in _CAUSES:
        if cause in _DIRECTORY_CAUSES and not about_directory:
            continue
        if any(needle in lowered for needle in needles):
            return cause
    return default


def _agent_reported(run: dict, result: dict, default_cause: str, fallback: str) -> tuple[str, str, str]:
    """(reason, cause, message) of an Agent's REJECTED / FAILED-before-start report.

    The Agent may put its cause in ``end_reason``, in ``diagnostics`` or in both; the
    server used to read ``end_reason`` only, so a cause in ``diagnostics`` ended as a bare
    "rejected". Both are read, generic words dropped, secrets redacted, the working
    directory kept.
    """
    parts = []
    for key in ("end_reason", "diagnostics"):
        value = " ".join(str(result.get(key) or "").split())
        if value and value.lower() not in _GENERIC_AGENT_REASONS and value not in parts:
            parts.append(value)
    message = _redact(" · ".join(parts), run)
    if len(message) > _AGENT_MESSAGE_MAX:
        message = message[:_AGENT_MESSAGE_MAX - 1] + "…"
    workdir = (run.get("remote_job") or {}).get("workdir")
    cause = classify_agent_failure(message, default_cause, workdir)
    reason = f"{cause}: {message or fallback}"
    if workdir and workdir not in reason:
        reason += f" (workdir: {workdir})"
    return reason, cause, message or fallback
