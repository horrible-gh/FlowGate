"""Git lockfiles a dead git left behind, cleared by FlowGate itself (flowgate.v02test.0128 F128-3).

Why. A git that dies while it holds ``index.lock`` (or ``HEAD.lock`` / a branch ref lock) leaves the
file behind, and from then on every git command that needs it fails with ``Unable to create
'.../index.lock': File exists.`` -- for good, until a person deletes the file on the server. F57 lost
every commit that way: ``_run_git_once`` killed a ``git add`` at its 15 s limit while the server was
overloaded (``timeout_expired``) and nobody cleared the lock that git had taken.

The 0669 design decision ("``handle_lockfile`` never clears ... no spawn registry to prove FlowGate's
own children gone") is replaced here: FlowGate now keeps a registry of the git processes it is
running (``running``) and, on Linux, looks at the OS process list (``/proc``), so it CAN tell that no
git still works on a checkout. Both kinds of clearing live in this one module; ``command._run_git``
and ``approval_freeze.handle_lockfile`` use it.

Rules (the report of F128-3 has them as a table):

1. ``clear_after_kill``: a LOCAL git (never a remote command) that ``_run_git_once`` killed for its
   timeout. A lock is removed only when the killed run is shown to be its maker -- ALL hold:
   a. it is one of that checkout's own locks (``index.lock`` / ``HEAD.lock`` / the checked-out branch's
      ref lock, or the caller's ``GIT_INDEX_FILE`` lock when that index lies inside the checkout's own
      git dir -- a scratch index elsewhere is never touched);
   b. it did NOT exist when the run started (``watch`` looked right before git was started) and its
      mtime is not older than the start, read on the clock the kernel stamps files with (no slack: a
      file system with coarse times keeps the lock, rule 2 takes it later);
   c. no other FlowGate git of this process worked in the same repository at any time during the run
      (running when it started, started while it ran, or running now);
   d. the OS process list shows no git working in the repository (``live_git`` is NONE; UNKNOWN keeps).
2. ``clear_stale``: a local command failed with ``Unable to create '<lock>': File exists.`` The lock
   is removed (and the caller runs the command once more, never more) only when ALL hold:
   a. it is this checkout's ``index.lock`` / ``HEAD.lock`` or the ``.lock`` of the branch its HEAD names
      (paths from the checkout's own git dir / common dir), nothing else;
   b. it is older than ``stale_age_sec()``;
   c. no FlowGate git runs in the same repository (this process) and the OS process list shows no
      git working in it.
   Anything not confirmed keeps the lock and the failure goes back to the caller with its cause.

"The OS process list shows no git" means every process was looked into: a process whose
``cmdline``, ``cwd`` or ``environ`` (``GIT_DIR`` / ``GIT_COMMON_DIR``) cannot be read, a path that
cannot be resolved, ``/proc`` mounted with ``hidepid``, or no ``/proc`` at all (Windows, ...) is
"cannot confirm" (UNKNOWN), never "none".

No git process is started here (the file system alone tells the git dirs), so a caller's own
``subprocess.run`` stand-in in a test never sees an extra call.
"""
from __future__ import annotations

import collections
import itertools
import logging
import os
import re
import stat
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

_log = logging.getLogger(__name__)

# verdicts of ``judge``
GONE = "gone"                  # the lock is not there (any more)
WAIT = "wait"                  # young, or a git still works there: leave it
STALE = "stale"                # every condition of rule 2 holds: may be removed
UNCONFIRMED = "unconfirmed"    # old, but the owner could not be ruled out: leave it

# ``live_git`` answers
LIVE, NONE, UNKNOWN = "live", "none", "unknown"

_LOCK_PATH_RE = re.compile(r"Unable to create '([^']+\.lock)'")
_LOCK_EXISTS_RE = re.compile(r"Unable to create '([^']+\.lock)': File exists", re.IGNORECASE)


class _CannotTell(Exception):
    """A fact about a process or a path could not be read: its owner cannot be ruled out."""


class _Ended(Exception):
    """The process ended while it was looked at."""


STALE_AGE_SEC = 15          # default of ``stale_age_sec`` (60 s = 2 x the git limit before 2026-12-03)
STALE_AGE_MIN_SEC = 10


def stale_age_sec() -> int:
    """How old a lock must be before rule 2 may remove it: 15 s (``FLOWGATE_LOCKFILE_STALE_AGE_SEC``, a
    fixed tuning value, 10 s .. 1 day). Age is never enough on its own: rule 2 also needs no FlowGate git
    and no git in the OS process list working in the repository, so a git still running after 15 s keeps
    its lock. It was twice the longest local git limit (60 s) before; that made a person wait a minute
    for a lock nobody held, so it is no longer tied to the git limits."""
    return int(_fixed_num("FLOWGATE_LOCKFILE_STALE_AGE_SEC", STALE_AGE_SEC, STALE_AGE_MIN_SEC, 86400))


def _fixed_num(name: str, default: float, low: float, high: float) -> float:
    """``locks.manager._fixed_num`` (same value, same clamp) without importing the lock manager: this
    module sits under ``command``, and the manager's DB imports would close an import cycle here."""
    from flowgate.shared import fixed_tuning
    raw = fixed_tuning.override(name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(low, min(high, value))


def lockfile_in(stderr: Optional[str]) -> Optional[Path]:
    """The lock git could not create, from its diagnostic (any reason)."""
    m = _LOCK_PATH_RE.search(stderr or "")
    return Path(m.group(1)) if m else None


def existing_lockfile_in(stderr: Optional[str]) -> Optional[Path]:
    """The lock git could not create because the file already exists (the only case clearing helps)."""
    m = _LOCK_EXISTS_RE.search(stderr or "")
    return Path(m.group(1)) if m else None


# ── where a checkout keeps its locks (file system only) ─────────────────────

def effective_cwd(args, cwd) -> Optional[Path]:
    """The directory git works in: ``cwd`` with every ``-C <dir>`` of ``args`` applied."""
    base = Path(cwd) if cwd else None
    it = iter(args or [])
    for arg in it:
        if arg == "-C":
            nxt = next(it, None)
            if nxt is not None:
                base = Path(nxt) if Path(nxt).is_absolute() or base is None else base / nxt
            continue
        if arg == "-c":
            next(it, None)
            continue
        if not str(arg).startswith("-"):
            break
    return base


def work_dir(args, cwd) -> Optional[Path]:
    """Where a git of ``args`` run in ``cwd`` works: its ``--git-dir`` if given, else ``effective_cwd``."""
    where = effective_cwd(args, cwd)
    args = list(args or [])
    for i, arg in enumerate(args):
        if not str(arg).startswith("-") and (i == 0 or args[i - 1] not in ("-c", "-C")):
            break                                # the subcommand: its own arguments follow
        value = None
        if str(arg).startswith("--git-dir="):
            value = str(arg).split("=", 1)[1]
        elif arg == "--git-dir" and i + 1 < len(args):
            value = str(args[i + 1])
        if value:
            target = Path(value)
            return target if target.is_absolute() or where is None else where / target
    return where


def _read(path: Path, strict: bool = False) -> Optional[str]:
    """The stripped text of ``path``; None when it does not exist. Any other read failure is None,
    or ``_CannotTell`` when ``strict``."""
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        if strict:
            raise _CannotTell(str(path)) from exc
        return None


def _kind(path: Path) -> Optional[str]:
    """"dir" / "file" / None (not there); ``_CannotTell`` when it cannot be looked at."""
    try:
        mode = os.stat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise _CannotTell(str(path)) from exc
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_ISREG(mode):
        return "file"
    return None


def git_dirs(start, *, strict: bool = False) -> Optional[tuple[Path, Path]]:
    """(git dir, common dir) of the checkout ``start`` lies in, both resolved; None if not a checkout.
    A path that cannot be looked into is None too, or ``_CannotTell`` when ``strict`` (the owner
    checks must not read "could not look" as "not this repository")."""
    try:
        return _git_dirs(start)
    except _CannotTell:
        if strict:
            raise
        return None


def _git_dirs(start) -> Optional[tuple[Path, Path]]:
    if start is None:
        return None
    try:
        here = Path(start).resolve()
    except (OSError, RuntimeError) as exc:
        raise _CannotTell(str(start)) from exc
    gitdir = None
    for d in (here, *here.parents):
        dotgit = d / ".git"
        kind = _kind(dotgit)
        if kind == "dir":
            gitdir = dotgit
        elif kind == "file":
            text = _read(dotgit, strict=True) or ""
            if not text.lower().startswith("gitdir:"):
                return None
            target = Path(text[len("gitdir:"):].strip())
            gitdir = target if target.is_absolute() else d / target
        elif _kind(d / "HEAD") == "file" and _kind(d / "objects") == "dir" and _kind(d / "refs") == "dir":
            gitdir = d                           # a git dir itself (bare, or run with --git-dir)
        if gitdir is not None:
            break
    if gitdir is None:
        return None
    try:
        gitdir = gitdir.resolve()
        common = gitdir
        pointer = _read(gitdir / "commondir", strict=True)
        if pointer:
            target = Path(pointer)
            common = (target if target.is_absolute() else gitdir / target).resolve()
    except (OSError, RuntimeError) as exc:
        raise _CannotTell(str(gitdir)) from exc
    return gitdir, common


def checkout_locks(gitdir: Path, common: Path) -> list[Path]:
    """The locks rule 1 and 2 may touch: index.lock, HEAD.lock and the checked-out branch's ref lock."""
    paths = [gitdir / "index.lock", gitdir / "HEAD.lock"]
    head = _read(gitdir / "HEAD") or ""
    if head.startswith("ref: refs/heads/"):
        ref = head[len("ref: "):].strip()
        parts = [p for p in ref.split("/") if p]
        if parts and all(p not in (".", "..") for p in parts):
            paths.append(common.joinpath(*parts[:-1], parts[-1] + ".lock"))
    return paths


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except (OSError, RuntimeError):
        return False


def _inside(path: Path, root: Path) -> bool:
    """Whether ``path`` (its directory resolved, symlinks and '..' followed) lies inside ``root``."""
    try:
        resolved = Path(path).parent.resolve() / Path(path).name
    except (OSError, RuntimeError):
        return False
    return resolved != root and (resolved.parent == root or root in resolved.parents)


# ── who still works on a repository ─────────────────────────────────────────

_running_lock = threading.Lock()
_running: dict[int, Optional[str]] = {}          # start number -> where a FlowGate git runs now
_starts = itertools.count(1)
_HISTORY_SIZE = 4096
_history: collections.deque = collections.deque(maxlen=_HISTORY_SIZE)   # (start number, where)


@dataclass(frozen=True)
class Run:
    """One FlowGate git while it runs: its start number and the places of the gits already running
    when it started (rule 1 asks whether any of them, or a later one, shared its repository)."""
    seq: int
    where: Optional[str]
    peers: tuple


@contextmanager
def running(where: Optional[Path]) -> Iterator[Run]:
    """Registers one FlowGate git process working in ``where`` while it runs (this server process)."""
    key = str(where) if where is not None else None
    with _running_lock:
        seq = next(_starts)
        peers = tuple(_running.values())
        _running[seq] = key
        _history.append((seq, key))
    try:
        yield Run(seq, key, peers)
    finally:
        with _running_lock:
            _running.pop(seq, None)


def flowgate_git_running(common: Path) -> bool:
    """Whether a git this server process started still runs in the repository of ``common``."""
    with _running_lock:
        places = [place for place in _running.values() if place is not None]
    for place in places:
        dirs = git_dirs(place)
        if dirs is not None and dirs[1] == common:
            return True
    return False


def _may_share(place: Optional[str], common: Path) -> bool:
    """Whether a FlowGate git working in ``place`` may have worked in the repository of ``common``.
    Unknown (no place: the server's own cwd, or a path that cannot be looked into) counts as yes."""
    if place is None:
        return True
    try:
        dirs = git_dirs(place, strict=True)
    except _CannotTell:
        return True
    return dirs is not None and dirs[1] == common


def _overlap(run: Run, common: Path) -> Optional[str]:
    """Why another FlowGate git may have touched the repository while ``run`` ran; None if none did."""
    if any(_may_share(place, common) for place in run.peers):
        return "flowgate_git_overlapped"
    with _running_lock:
        history = list(_history)
    if not history or history[0][0] > run.seq + 1:
        return "flowgate_history_lost"           # starts after this run fell out of the record
    if any(_may_share(place, common) for seq, place in history if seq > run.seq):
        return "flowgate_git_overlapped"
    if flowgate_git_running(common):
        return "flowgate_git_running"
    return None


_PROC = Path("/proc")
_HIDEPID_RE = re.compile(r"(?:^|,)hidepid=([^,]+)")


def _git_program(argv: list[str]) -> bool:
    prog = os.path.basename(argv[0]).lower() if argv else ""
    return prog in ("git", "git.exe") or prog.startswith("git-")


def _relative(value: str, where: Optional[Path]) -> Path:
    target = Path(value)
    return target if target.is_absolute() or where is None else where / target


def _process_places(base: Path, argv: list[str], cwd: str) -> list[Path]:
    """Where a running git works: its --git-dir / -C (else its GIT_DIR, else its cwd), and its
    GIT_COMMON_DIR. ``_Ended`` if it ended meanwhile; ``_CannotTell`` if its environment cannot be
    read -- a git started elsewhere with GIT_DIR pointing at this repository would look unrelated."""
    where = work_dir(argv[1:], cwd)
    try:
        raw = (base / "environ").read_bytes()
    except (FileNotFoundError, ProcessLookupError) as exc:
        raise _Ended(str(base)) from exc
    except OSError as exc:
        raise _CannotTell(str(base / "environ")) from exc
    env: dict[bytes, str] = {}
    for item in raw.split(b"\0"):
        name, sep, value = item.partition(b"=")
        if sep and name in (b"GIT_DIR", b"GIT_COMMON_DIR") and value:
            env[name] = value.decode("utf-8", "replace")
    explicit = any(str(a).startswith("--git-dir") for a in argv[1:])
    places = [_relative(env[b"GIT_DIR"], where) if b"GIT_DIR" in env and not explicit else where]
    if b"GIT_COMMON_DIR" in env:
        places.append(_relative(env[b"GIT_COMMON_DIR"], where))
    return [place for place in places if place is not None]


def _proc_hides_processes() -> Optional[bool]:
    """Whether ``/proc`` is mounted with ``hidepid`` (other users' processes hidden or closed), from
    ``/proc/self/mounts``; None when that cannot be read."""
    try:
        text = (_PROC / "self" / "mounts").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    hides = False
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[1] == "/proc" and fields[2] == "proc":
            m = _HIDEPID_RE.search(fields[3])
            hides = bool(m) and m.group(1) not in ("0", "off")   # the last /proc mount is the one seen
    return hides


def live_git(common: Path) -> str:
    """LIVE if the OS shows a git process working in the repository of ``common``, NONE only if every
    process could be looked into and none does, UNKNOWN otherwise (no ``/proc``, ``hidepid``, or a
    process whose cmdline / cwd / environment / work dir cannot be read)."""
    if os.name == "nt" or not _PROC.is_dir():
        return UNKNOWN
    try:
        pids = [name for name in os.listdir(_PROC) if name.isdigit()]
    except OSError:
        return UNKNOWN
    me = os.getpid()
    answer = NONE
    for pid in pids:
        if int(pid) == me:
            continue
        base = _PROC / pid
        try:
            raw = (base / "cmdline").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue                             # ended meanwhile
        except OSError:
            answer = UNKNOWN                     # cannot even tell whether it is a git
            continue
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]
        if not argv or not _git_program(argv):
            continue                             # kernel thread, zombie, or not git
        try:
            cwd = os.readlink(base / "cwd")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            answer = UNKNOWN                     # a git of another user: cannot tell where it works
            continue
        try:
            for place in _process_places(base, argv, cwd):
                dirs = git_dirs(place, strict=True)
                if dirs is not None and dirs[1] == common:
                    return LIVE
        except _Ended:
            continue
        except _CannotTell:
            answer = UNKNOWN
    if answer == NONE and _proc_hides_processes() is not False:
        return UNKNOWN                           # hidden processes could not be looked at
    return answer


# ── the verdict ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Verdict:
    kind: str
    reason: str


def judge(path: Path, checkout) -> Verdict:
    """Rule 2 for ``path`` as seen from ``checkout`` (a directory of the checkout git ran in)."""
    path = Path(path)
    try:
        st = path.stat()
    except FileNotFoundError:
        return Verdict(GONE, "gone")
    except OSError:
        return Verdict(WAIT, "stat_failed")
    young = time.time() - st.st_mtime < stale_age_sec()
    dirs = git_dirs(checkout)
    if dirs is None or not any(_same_file(path, p) for p in checkout_locks(*dirs)):
        # never removed: not this checkout's index / HEAD / branch lock (or the checkout is unknown)
        return Verdict(WAIT, "young") if young else Verdict(UNCONFIRMED, "not_a_checkout_lock")
    if young:
        return Verdict(WAIT, "young")
    if flowgate_git_running(dirs[1]):
        return Verdict(WAIT, "flowgate_git_running")
    live = live_git(dirs[1])
    if live == LIVE:
        return Verdict(WAIT, "git_process_running")
    if live != NONE:
        return Verdict(UNCONFIRMED, "process_check_unavailable")
    return Verdict(STALE, "stale")


def _remove(path: Path, before: os.stat_result) -> bool:
    """Unlink ``path`` only if it is still the very regular file that was judged."""
    try:
        now = os.lstat(path)
        if not stat.S_ISREG(now.st_mode):
            return False
        if (now.st_ino, now.st_mtime_ns, now.st_size) != (before.st_ino, before.st_mtime_ns, before.st_size):
            return False
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        _log.warning("git_lockfile_remove_failed: %s", path, exc_info=True)
        return False


def clear(path: Path, checkout, *, command: Optional[str] = None) -> Verdict:
    """Judge ``path`` and remove it when STALE. Returns the verdict; STALE means it was removed."""
    path = Path(path)
    try:
        before = os.lstat(path)
    except OSError:
        before = None
    verdict = judge(path, checkout)
    if verdict.kind != STALE:
        if verdict.kind == UNCONFIRMED:
            _log.error("git_lockfile_owner_unconfirmed: %s (reason=%s, command=%s, checkout=%s)",
                       path, verdict.reason, command, checkout)
        elif verdict.kind == WAIT:
            _log.warning("git_lockfile_kept: %s (reason=%s, command=%s, checkout=%s)",
                         path, verdict.reason, command, checkout)
        return verdict
    if before is None or not _remove(path, before):
        return Verdict(WAIT, "changed_while_judged")
    _log.warning("git_lockfile_cleared: removed stale %s (age>=%ss, no git running; command=%s, checkout=%s)",
                 path, stale_age_sec(), command, checkout)
    return verdict


def clear_stale(stderr: Optional[str], checkout, *, command: Optional[str] = None) -> bool:
    """Rule 2 after a failed local git command: True when its lock was removed (run it once more)."""
    path = existing_lockfile_in(stderr)
    if path is None or checkout is None:
        return False
    try:
        return clear(path, checkout, command=command).kind == STALE
    except Exception:
        _log.warning("git_lockfile_check_failed: %s", path, exc_info=True)
        return False


# ── rule 1: the locks of a git FlowGate killed ──────────────────────────────

@dataclass(frozen=True)
class Watch:
    """What rule 1 knows about one local git run, taken right before git was started."""
    checkout: Path
    gitdir: Path
    common: Path
    started_ns: int                  # on the clock the kernel stamps file times with
    absent: frozenset                # the candidate locks (str) that did not exist at the start
    index_file: Optional[str] = None


def _file_clock_ns() -> int:
    """Now, on the clock file times are stamped with (Linux: the coarse real-time clock, which may lag
    ``time.time()`` by a tick -- a lock made after this moment never carries an older mtime)."""
    clock = getattr(time, "CLOCK_REALTIME_COARSE", None)
    if clock is not None:
        try:
            return time.clock_gettime_ns(clock)
        except OSError:
            pass
    return time.time_ns()


def _candidates(gitdir: Path, common: Path, checkout, index_file: Optional[str]) -> list[Path]:
    """Rule 1's locks: the checkout's own, and a ``GIT_INDEX_FILE`` lock only inside its git dir."""
    paths = checkout_locks(gitdir, common)
    if index_file:
        target = Path(index_file)
        if not target.is_absolute() and checkout is not None:
            target = Path(checkout) / target
        lock = Path(str(target) + ".lock")
        if _inside(lock, gitdir):
            paths.append(lock)
    return paths


def _exists(path: Path) -> bool:
    try:
        os.lstat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True                              # cannot tell: counts as there before (never ours)


def watch(checkout, *, index_file: Optional[str] = None) -> Optional[Watch]:
    """Rule 1's look before a local git starts (call it inside ``running``); None if no checkout."""
    try:
        dirs = git_dirs(checkout)
        if dirs is None:
            return None
        started_ns = _file_clock_ns()
        absent = frozenset(str(p) for p in _candidates(*dirs, checkout, index_file) if not _exists(p))
        return Watch(Path(checkout), dirs[0], dirs[1], started_ns, absent, index_file)
    except Exception:
        _log.warning("git_lockfile_watch_failed: %s", checkout, exc_info=True)
        return None


def clear_after_kill(seen: Optional[Watch], run: Optional[Run], *,
                     command: Optional[str] = None) -> list[Path]:
    """Rule 1: remove the locks the killed git ``run`` is shown to have made (see the module doc)."""
    if seen is None or run is None:
        return []
    try:
        removed: list[Path] = []
        shared: Optional[str] = None
        checked = False
        for path in _candidates(seen.gitdir, seen.common, seen.checkout, seen.index_file):
            try:
                st = os.lstat(path)
            except OSError:
                continue                         # no lock there
            if str(path) not in seen.absent:
                reason = "existed_before_the_run"
            elif not stat.S_ISREG(st.st_mode):
                reason = "not_a_file"
            elif st.st_mtime_ns < seen.started_ns:
                reason = "older_than_the_run"
            else:
                if not checked:
                    checked = True
                    shared = _overlap(run, seen.common)
                    if shared is None:
                        live = live_git(seen.common)
                        if live == LIVE:
                            shared = "git_process_running"
                        elif live != NONE:
                            shared = "process_check_unavailable"
                reason = shared
                if reason is None and not _remove(path, st):
                    reason = "changed_while_judged"
            if reason is not None:
                _log.warning("git_lockfile_kept: %s after killing git %s (reason=%s, checkout=%s)",
                             path, command, reason, seen.checkout)
                continue
            removed.append(path)
            _log.warning("git_lockfile_cleared: removed %s left by git %s killed at its timeout "
                         "(checkout=%s)", path, command, seen.checkout)
        return removed
    except Exception:
        _log.warning("git_lockfile_cleanup_failed after killing git %s in %s", command, seen.checkout,
                     exc_info=True)
        return []
