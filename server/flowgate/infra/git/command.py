"""Raw git subprocess execution: prompt-free auth injection, secret scrubbing,
and the one-shot ASKPASS helper.

Extracted from git_service.py (Appendix A).
"""
from __future__ import annotations

import contextvars
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, Optional

from flowgate.infra.git import lockfile
from flowgate.infra.git.credentials import GitServiceError, _scrub

GIT_LOCAL_TIMEOUT_SEC = 30

# flowgate.v02test.0128: every git command that talks to a remote goes through ``_run_git`` (an
# architecture test keeps it so), and ``_run_git`` retries such a command itself when it fails on
# a passing remote / network fault: ``REMOTE_RETRY_DELAYS`` seconds before each further try (3 tries
# in all). One place for every screen and step -- fetch before an update, push, ls-remote of a status,
# clone of a base -- instead of a retry loop per caller (F120 had put one around one fetch only).
# A failure that would fail the same way again (auth, a refused push, a missing ref / repository)
# stops at once.
REMOTE_GIT_COMMANDS = frozenset({"fetch", "push", "pull", "ls-remote", "clone"})
_DEFAULT_REMOTE_RETRY_DELAYS: tuple[float, ...] = (2, 5)


def _remote_retry_delays(raw: Optional[str]) -> tuple[float, ...]:
    """``FLOWGATE_GIT_REMOTE_RETRY_DELAYS`` ("2,5"; "" = no retry) overrides the waits -- the test
    suite sets "0,0" so a failing test remote is still retried, without the seconds."""
    if raw is None:
        return _DEFAULT_REMOTE_RETRY_DELAYS
    try:
        return tuple(max(float(x), 0.0) for x in raw.split(",") if x.strip())
    except ValueError:
        return _DEFAULT_REMOTE_RETRY_DELAYS


REMOTE_RETRY_DELAYS: tuple[float, ...] = _remote_retry_delays(os.environ.get("FLOWGATE_GIT_REMOTE_RETRY_DELAYS"))
_sleep = time.sleep
_log = logging.getLogger(__name__)


class GitBudget:
    """flowgate.v02.0098 T#1 (D0004 §3.2): one wall-clock budget shared by every git call made inside
    ``git_budget``. Each call gets at most the time left (``subprocess.run`` kills a call that outlives it); once the
    budget is spent no further git process starts and ``expired`` stays true, so the caller discards what it read."""

    def __init__(self, seconds: float):
        self.deadline = time.monotonic() + max(float(seconds), 0.0)
        self.expired = False

    def remaining(self) -> float:
        left = self.deadline - time.monotonic()
        if left <= 0:
            self.expired = True
        return left

    def cancel(self) -> None:
        """Spend what is left now: no further git process starts under this budget; a call
        already running keeps the timeout it started with."""
        self.deadline = time.monotonic()
        self.expired = True


_BUDGET: contextvars.ContextVar[Optional[GitBudget]] = contextvars.ContextVar("flowgate_git_budget", default=None)


@contextmanager
def bind_git_budget(budget: GitBudget) -> Iterator[GitBudget]:
    """Bound every ``_run_git`` of this context (thread) to an existing budget -- one its creator may still
    ``cancel`` from another thread (flowgate.v02test.0020: a background candidate computation). Nested: the inner one
    only."""
    token = _BUDGET.set(budget)
    try:
        yield budget
    finally:
        _BUDGET.reset(token)


@contextmanager
def git_budget(seconds: float) -> Iterator[GitBudget]:
    """Bound every ``_run_git`` of this context (thread) to one shared budget. Nested: the inner one only."""
    with bind_git_budget(GitBudget(seconds)) as budget:
        yield budget


_STOP_CHECK: contextvars.ContextVar[Optional[Callable[[], bool]]] = contextvars.ContextVar(
    "flowgate_git_stop_check", default=None)


@contextmanager
def git_stop_check(check: Callable[[], bool]) -> Iterator[None]:
    """F175-10: inside it, a failed ``_run_git`` asks ``check`` before it would start git again (the re-run after a
    stale lock, a remote retry); True returns the failure it has and starts no further process. A git already
    running is not cut short. A check that raises reads as False. Nested: the inner one only."""
    token = _STOP_CHECK.set(check)
    try:
        yield
    finally:
        _STOP_CHECK.reset(token)


def _stop_requested() -> bool:
    check = _STOP_CHECK.get()
    if check is None:
        return False
    try:
        return bool(check())
    except Exception:  # noqa: BLE001 — a broken stop check never fails the command
        return False

# git commands that write objects
# (merge, commit, fetch) end by running auto maintenance. Git for Windows cannot
# detach it, so a `git gc --auto` repack of the whole object store ran INSIDE the
# approval's `git merge --no-ff`, held the process ~35s after the merge commit
# already existed, and `_run_git`'s 30s kill turned a successful merge into a
# git_error. Every FlowGate git call runs on a request path, so auto gc/maintenance
# is switched off per invocation through git's command-scope environment config
# (GIT_CONFIG_COUNT/KEY_n/VALUE_n, the env twin of `-c`; same precedence, argv
# untouched). The repository's own config is never written. FlowGate has no other
# gc/maintenance path of its own — see the 0607 TR for the follow-up note.
_REQUEST_PATH_GIT_CONFIG: tuple[tuple[str, str], ...] = (
    ("gc.auto", "0"),
    ("maintenance.auto", "false"),
)


def _suppress_auto_maintenance(env: dict) -> None:
    """Append the request-path overrides after any env config already present."""
    try:
        count = max(int(env.get("GIT_CONFIG_COUNT") or 0), 0)
    except (TypeError, ValueError):
        count = 0
    for key, value in _REQUEST_PATH_GIT_CONFIG:
        env[f"GIT_CONFIG_KEY_{count}"] = key
        env[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)


def git_available() -> bool:
    return shutil.which("git") is not None


def _write_askpass() -> tuple[Path, Path]:
    """One-shot ASKPASS helper pair (launcher + python echo script).

    The secret itself is NEVER written to disk — the helper echoes the
    FLOWGATE_GIT_ASK_USER / FLOWGATE_GIT_ASK_PASS env vars of the git child
    process. Both files are deleted right after the git call.
    """
    tmpdir = Path(tempfile.mkdtemp(prefix="fg-askpass-"))
    helper = tmpdir / "askpass.py"
    helper.write_text(
        "import os, sys\n"
        "prompt = (sys.argv[1] if len(sys.argv) > 1 else '').lower()\n"
        "key = 'FLOWGATE_GIT_ASK_USER' if 'username' in prompt else 'FLOWGATE_GIT_ASK_PASS'\n"
        "sys.stdout.write(os.environ.get(key, '') + '\\n')\n",
        encoding="utf-8",
    )
    if os.name == "nt":
        launcher = tmpdir / "askpass.bat"
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{helper}" %*\r\n', encoding="utf-8"
        )
    else:
        launcher = tmpdir / "askpass.sh"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "$@"\n', encoding="utf-8"
        )
        os.chmod(launcher, 0o700)
    return launcher, tmpdir



def git_failure_cause(proc: subprocess.CompletedProcess) -> str:
    """Conservative stderr classification.

    Network/auth phrases come from status.py's existing probes; bare HTTP status
    numbers and generic 'unable to access' are ambiguous and stay unknown.
    Ref locks require Git's lock diagnostic, never a generic 'permission denied'.
    """
    stderr = (proc.stderr or "").strip().lower()
    if proc.returncode == -1 and stderr == "timeout_expired":
        return "timeout"
    if any(p in stderr for p in (
        "authentication failed", "invalid username", "could not read username",
        "permission denied (publickey",
    )):
        return "auth"
    if any(p in stderr for p in _CONNECT_FAILURES) or any(p in stderr for p in _TRANSFER_DROPS):
        return "network"
    if "index.lock'" in stderr and "file exists" in stderr:
        # flowgate.v02test.0128 F128-3: a checkout's index lock (a commit / add / reset met it), told
        # apart from a ref lock so the screen can say "workspace lock file", not "overlapped a fetch".
        return "index_lock"
    if "cannot lock ref" in stderr or (".lock" in stderr and "file exists" in stderr):
        return "ref_lock"
    return "unknown"


# The remote was never reached: nothing was sent, so a retry cannot repeat an effect.
_CONNECT_FAILURES = (
    "could not resolve host", "connection refused", "connection timed out",
    "network is unreachable", "failed to connect to", "no route to host",
    "temporary failure in name resolution", "could not resolve hostname",
)
# flowgate.v02test.0128: the connection broke while talking (these were "unknown" before). A push may
# or may not have landed, so a push retry that is then refused gives back this first failure.
_TRANSFER_DROPS = (
    "the remote end hung up", "early eof", "rpc failed", "connection reset",
    "connection was reset", "broken pipe", "operation timed out", "ssl_read", "ssl_connect",
    "gnutls_handshake", "gnutls recv error", "tls connection was non-properly terminated",
    "unexpected disconnect", "returned error: 500", "returned error: 502",
    "returned error: 503", "returned error: 504", "http/2 stream",
)
# Answers the remote (or git) gives again on the next try: retrying only delays the same failure.
_PERMANENT_REMOTE_FAILURES = (
    "[rejected]", "[remote rejected]", "stale info", "non-fast-forward", "fetch first",
    "updates were rejected", "pre-receive hook declined",
    "protected branch", "couldn't find remote ref", "remote ref does not exist",
    "repository not found", "does not appear to be a git repository", "not a git repository",
    "invalid refspec", "is not a valid", "unknown revision", "bad revision",
    "already exists and is not an empty directory", "would be overwritten", "automatic merge failed",
    "not possible to fast-forward", "conflict (", "no such remote", "unsupported protocol",
    "returned error: 403", "returned error: 404",
)


def git_subcommand(args) -> Optional[str]:
    """The git subcommand of ``args`` (skipping ``-c k=v`` / ``-C dir`` and other options)."""
    it = iter(args or [])
    for arg in it:
        if arg in ("-c", "-C"):
            next(it, None)
            continue
        if not str(arg).startswith("-"):
            return str(arg)
    return None


def _remote_failure_permanent(stderr: str) -> bool:
    text = (stderr or "").lower()
    return any(p in text for p in _PERMANENT_REMOTE_FAILURES)


def remote_failure_retryable(proc: subprocess.CompletedProcess) -> bool:
    """Whether a failed remote command may pass on another try: everything but auth and
    the answers in ``_PERMANENT_REMOTE_FAILURES`` (judged on git's raw stderr)."""
    if proc.returncode == 0:
        return False
    cause = getattr(proc, "cause", None) or git_failure_cause(proc)
    if cause == "auth":
        return False
    if cause in ("timeout", "network", "ref_lock", "index_lock"):
        return True
    permanent = getattr(proc, "permanent", None)
    if permanent is None:
        permanent = _remote_failure_permanent(proc.stderr)
    return not permanent


def _never_reached_remote(proc: subprocess.CompletedProcess) -> bool:
    if getattr(proc, "connect_failure", None) is not None:
        return bool(proc.connect_failure)
    text = (proc.stderr or "").lower()
    return any(p in text for p in _CONNECT_FAILURES)


def git_failure_details(proc: subprocess.CompletedProcess, stage: str) -> dict:
    return {"stage": stage, "cause": getattr(proc, "cause", None) or git_failure_cause(proc)}


_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
_PATHLIKE = re.compile(r"(?:[A-Za-z]:)?[\\/][^\s'\",;:]+|\S+[\\/]\S+")


def git_failure_summary(stderr: Optional[str]) -> str:
    """git's last line with every quoted string and path replaced (flowgate.v02test.0128 F128-3): what
    went wrong, never which file -- safe for a response detail and the run record."""
    line = _last_stderr_line(stderr)
    return _PATHLIKE.sub("<path>", _QUOTED.sub("'<path>'", line))[:200]


def _git_result(args, returncode, stdout, stderr, secret=None) -> subprocess.CompletedProcess:
    # Classify the transient raw result before scrubbing diagnostic words away.
    proc = subprocess.CompletedProcess(args, returncode, stdout, stderr)
    proc.cause = git_failure_cause(proc)
    proc.permanent = bool(returncode) and _remote_failure_permanent(stderr)
    proc.connect_failure = bool(returncode) and any(p in (stderr or "").lower() for p in _CONNECT_FAILURES)
    proc.stdout = _scrub(stdout, secret)
    proc.stderr = _scrub(stderr, secret)
    proc.args = ([_scrub(arg, secret) for arg in args]
                 if isinstance(args, (list, tuple)) else _scrub(args, secret))
    return proc


def _run_git(
    args: list[str],
    *,
    cwd: Optional[Path] = None,
    timeout: int = GIT_LOCAL_TIMEOUT_SEC,
    username: Optional[str] = None,
    secret: Optional[str] = None,
    author_env: Optional[dict] = None,
    extra_env: Optional[dict] = None,
) -> subprocess.CompletedProcess:
    """Run git once (see :func:`_run_git_once`); a remote command (``REMOTE_GIT_COMMANDS``) that
    fails on a passing fault is tried again after each of ``REMOTE_RETRY_DELAYS`` (flowgate.v02test.0128).

    The caller sees one result: the first success, else the last failure -- except a push whose
    retry was refused after an earlier try that may have reached the remote: that earlier
    (ambiguous) failure is returned, so the caller's own "push result unknown" handling still
    runs instead of reading its own landed push as a refusal. A git budget bounds the retries:
    no wait starts that the budget cannot cover, and no retry starts after a stop seen inside
    ``git_stop_check``."""
    def once() -> subprocess.CompletedProcess:
        return _run_git_once(args, cwd=cwd, timeout=timeout, username=username, secret=secret,
                             author_env=author_env, extra_env=extra_env)

    proc = once()
    if proc.returncode == 0:
        return proc
    sub = git_subcommand(args)
    if sub not in REMOTE_GIT_COMMANDS:
        # flowgate.v02test.0128 F128-3: a lock a dead git left behind (index.lock, HEAD.lock, the branch
        # ref lock) is removed when it is old and no git works in the checkout any more
        # (``lockfile.clear_stale``), and the command runs ONCE more. Anything unconfirmed keeps the lock
        # and the first failure (with its cause) goes back to the caller. A stop seen (``git_stop_check``) keeps
        # the lock and the failure too: no second process starts for a stopped caller (F175-10).
        if _stop_requested():
            return proc
        if lockfile.clear_stale(proc.stderr, lockfile.work_dir(args, cwd), command=sub):
            retry = once()
            _log.warning("git %s re-run after clearing a stale lock: %s", sub,
                         "ok" if retry.returncode == 0 else _last_stderr_line(retry.stderr))
            return retry
        return proc
    tries = [proc]
    for delay in REMOTE_RETRY_DELAYS:
        if not remote_failure_retryable(proc) or _stop_requested():
            break
        budget = _BUDGET.get()
        if budget is not None and (budget.expired or budget.remaining() <= delay):
            break
        _log.warning("git %s failed (try %d, cause=%s), retrying in %ss: %s", sub, len(tries),
                     getattr(proc, "cause", None), delay, _last_stderr_line(proc.stderr))
        _sleep(delay)
        proc = once()
        if proc.returncode == 0:
            _log.info("git %s succeeded on try %d", sub, len(tries) + 1)
            return proc
        tries.append(proc)
    if len(tries) > 1:
        _log.warning("git %s failed after %d tries (cause=%s): %s", sub, len(tries),
                     getattr(proc, "cause", None), _last_stderr_line(proc.stderr))
        if sub == "push" and getattr(proc, "permanent", False) and getattr(proc, "cause", None) != "auth":
            unsure = next((t for t in tries[:-1] if not _never_reached_remote(t)), None)
            if unsure is not None:
                return unsure
    return proc


def _last_stderr_line(stderr: Optional[str]) -> str:
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


def _run_git_once(
    args: list[str],
    *,
    cwd: Optional[Path] = None,
    timeout: int = GIT_LOCAL_TIMEOUT_SEC,
    username: Optional[str] = None,
    secret: Optional[str] = None,
    author_env: Optional[dict] = None,
    extra_env: Optional[dict] = None,
) -> subprocess.CompletedProcess:
    """Run git with prompt-free auth injection and secret-scrubbed output.

    ``author_env`` carries GIT_AUTHOR_NAME/GIT_AUTHOR_EMAIL for a project-configured
    commit author (0237); None keeps git's own default, which the `-c user.*` ident
    on commit/merge argv resolves to the FlowGate identity. ``extra_env`` is a plain
    passthrough for anything else a caller needs set for one call — currently only
    ``GIT_INDEX_FILE``, which `_apply_write_plan_locked`'s isolated scratch-index helpers use
    to build/inspect a tree without ever touching this checkout's real index.
    """
    budget = _BUDGET.get()
    if budget is not None:
        left = budget.remaining()
        if left <= 0:
            return _git_result(["git", *args], returncode=-1, stdout="", stderr="timeout_expired", secret=secret)
        timeout = min(timeout, left)
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.pop("GIT_ASKPASS", None)
    env.pop("SSH_ASKPASS", None)
    # Never inherit an operator's ambient author from the server process env: the
    # author is either the project's configured one or the FlowGate default.
    env.pop("GIT_AUTHOR_NAME", None)
    env.pop("GIT_AUTHOR_EMAIL", None)
    if author_env:
        env.update(author_env)
    if extra_env:
        env.update(extra_env)
    # App ref movement must never inherit a person's committer, even through
    # extra_env. Project author attribution remains independent and unchanged.
    env["GIT_COMMITTER_NAME"] = "FlowGate"
    env["GIT_COMMITTER_EMAIL"] = "flowgate@localhost"
    _suppress_auto_maintenance(env)
    askpass_dir: Optional[Path] = None
    if secret is not None:
        launcher, askpass_dir = _write_askpass()
        env["GIT_ASKPASS"] = str(launcher)
        env["FLOWGATE_GIT_ASK_USER"] = username or ""
        env["FLOWGATE_GIT_ASK_PASS"] = secret
    where = lockfile.work_dir(args, cwd)
    # flowgate.v02test.0128 F128-3: only a LOCAL git's locks are ever cleared after a kill; a remote
    # command (fetch/push/...) keeps its own retry and nothing else.
    local = git_subcommand(args) not in REMOTE_GIT_COMMANDS
    run: Optional[lockfile.Run] = None
    seen: Optional[lockfile.Watch] = None
    try:
        try:
            # The registry ``lockfile`` asks before it removes a lock; ``watch`` notes, after this git
            # is registered and right before it starts, which of its checkout's locks are not there yet.
            with lockfile.running(where) as run:
                if local:
                    seen = lockfile.watch(where, index_file=(extra_env or {}).get("GIT_INDEX_FILE"))
                proc = subprocess.run(
                    ["git", *args],
                    cwd=str(cwd) if cwd else None,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    env=env,
                )
        except subprocess.TimeoutExpired:
            if budget is not None and budget.remaining() <= 0:
                budget.expired = True
            # ``subprocess.run`` killed git and waited for it. A lock it is shown to have made (not there
            # at its start, no other git in the repository meanwhile or now) is FlowGate's own and nobody
            # else would ever remove it (F57's index.lock); anything not shown stays for rule 2.
            if local:
                lockfile.clear_after_kill(seen, run, command=git_subcommand(args))
            return _git_result(
                ["git", *args], returncode=-1, stdout="", stderr="timeout_expired", secret=secret
            )
        except FileNotFoundError:
            raise GitServiceError(
                500, "git_unavailable",
                "git binary not found on server (install git in the runtime image)",
            )
        proc = _git_result(
            proc.args, proc.returncode, proc.stdout, proc.stderr, secret,
        )
        return proc
    finally:
        if askpass_dir is not None:
            shutil.rmtree(askpass_dir, ignore_errors=True)
