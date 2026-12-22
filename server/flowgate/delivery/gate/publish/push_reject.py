"""why git refused a push, kept in the run record and shown as ``pushReject``."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Iterable, Optional

from flowgate.infra.git.command import git_failure_cause, remote_failure_retryable
from flowgate.infra.git.refs import _ahead_of_base, _is_ancestor
from util.secret_redaction import MASK, scrub_credentials

MAX_LINES, LINE_CHARS, MAX_LINKS = 5, 300, 3
PROTECTED_WORDS = ("protected branch", "pre-receive hook declined", "branch policy")
# A bare "403" may sit inside a pushed sha or a repository path: only git's own phrase counts.
AUTH_WORDS = ("authentication failed", "permission denied", "access denied", "returned error: 403",
              "could not read username", "publickey", "not allowed to push")
_REMOTE_AHEAD = ("non-fast-forward", "fetch first", "stale info")
_LARGE_FILE = ("gh001", "large files detected", "exceeds github's file size limit")
_RULE = ("gh013", "repository rule violation", "push protection", "push cannot contain secrets")
# GitHub refuses a push that touches .github/workflows/ when the token lacks the Workflows
# permission ("refusing to allow a Personal Access Token / GitHub App / OAuth App to create or update
# workflow ... without `workflow` scope"). Only that phrase counts: a branch or file name that merely
# contains "workflow" next to another "refusing to allow ..." refusal must stay its own kind.
_WORKFLOW = re.compile(r"refusing to allow an? [^\n()]{1,80}? to create or update workflow")
# "permission to " only counts after the hook phrases (``kind_of``); ``error_code`` does not read it.
_AUTH_LATE = AUTH_WORDS + ("permission to ",)
_LINK = re.compile(r"https://[^\s'\"<>()\[\]]+")


def _has(text: str, words: Iterable[str]) -> bool:
    return any(w in text for w in words)


def error_code(stderr: Optional[str]) -> str:
    """The run's error code."""
    text = (stderr or "").lower()
    if _has(text, PROTECTED_WORDS):
        return "push_protected_branch"
    if _has(text, AUTH_WORDS):
        return "push_authentication_required"
    return "push_rejected"


def measure(repo: Path, remote: Optional[str], head: str, local: str) -> tuple[Optional[bool], Optional[int]]:
    """(remote ahead of ``head``, commits ``local`` has over ``remote``) after the post-push read of the
    remote; ``remote`` None = absent there. None = cannot be told."""
    if not remote:
        return False, None
    contained = _is_ancestor(repo, remote, head)
    return (None if contained is None else not contained), _ahead_of_base(repo, remote, local)


def kind_of(proc: subprocess.CompletedProcess, remote_ahead: Optional[bool]) -> str:
    text = (proc.stderr or "").lower()
    cause = getattr(proc, "cause", None) or git_failure_cause(proc)
    if remote_ahead or (remote_ahead is None and _has(text, _REMOTE_AHEAD)):
        return "remote_ahead"
    if _WORKFLOW.search(text):
        return "workflow"
    if cause in ("network", "timeout"):
        return "network"
    if cause == "auth":
        return "auth"
    if _has(text, _LARGE_FILE):
        return "large_file"
    if _has(text, _RULE):
        return "rule"
    if _has(text, PROTECTED_WORDS):
        return "protected_branch"
    if _has(text, _AUTH_LATE):
        return "auth"
    return "other"


def _links(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        if not line.lower().startswith("remote:"):
            continue
        for url in _LINK.findall(line):
            url = url.rstrip(".,;:")[:LINE_CHARS]
            if MASK in url or "@" in url.split("/", 3)[2] or url in out:
                continue
            out.append(url)
            if len(out) == MAX_LINKS:
                return out
    return out


def build(proc: subprocess.CompletedProcess, secrets: Iterable[Optional[str]] = (), *,
          remote_ahead: Optional[bool] = None, local_ahead: Optional[int] = None) -> dict:
    lines = [l.strip() for l in scrub_credentials(proc.stderr, *secrets).splitlines() if l.strip()]
    kind = kind_of(proc, remote_ahead)
    return {"kind": kind, "retryable": kind == "network" and remote_failure_retryable(proc),
            "lines": [l[:LINE_CHARS] for l in lines[-MAX_LINES:]], "links": _links(lines),
            "localAhead": local_ahead}
