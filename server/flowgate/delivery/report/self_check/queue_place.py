"""Self-check queue settings, error codes and test copy places: the limits read from the
environment, the copy a request uses (``CopyPlace``) and the lock of that copy, the store's
time format, and the card identity of a request.

Split out of ``queue.py``, which imports every name here back, so
``flowgate.delivery.report.self_check.queue`` still exports them. This module must not import
``queue``.
"""
from __future__ import annotations

import contextlib
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flowgate.delivery.report.self_check import policy as policy

# The logger of ``queue.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.self_check.queue")


WAIT_LIMIT_ENV = "FLOWGATE_SELFCHECK_QUEUE_WAIT_SEC"
LEASE_ENV = "FLOWGATE_SELFCHECK_QUEUE_LEASE_SEC"
AUTOSTART_ENV = "FLOWGATE_SELFCHECK_QUEUE_AUTOSTART"
WAIT_LIMIT_DEFAULT = 1800
LEASE_DEFAULT = 60
POLL_SEC = 2.0
MAINTAIN_EVERY_SEC = 30.0
#: Ignored dependency folders the snapshot links to instead of copying (too large to copy; the
#: run reads them, it does not test them).
SHARED_DIRS = frozenset({"node_modules", ".venv", "venv"})
META_FILE = "meta.json"
#Folders below the Flow's ``work`` folder; made as needed, never configured.
TEST_DIR = "test"
FLOW_COPY = "flow"
LINE_DIR = "line"
RUN_DIR = "run"
REQUEST_DIR = "req"
STATE_DIR = "state"
#: Inside a request's capture: what the worktree held (``LIST_FILE``) and the files it took (``FILES_DIR``).
LIST_FILE = "list.json"
FILES_DIR = "files"
#: The folder of the legacy snapshots taken in OS temp; only removed, never written.
LEGACY_SNAPSHOT_DIR = "flowgate-selfcheck-queue"
COPY_LOCK_WAIT_SEC = 600.0
#: A file whose time is this close to (or after) the capture that recorded it may have been rewritten
#: within one tick of a coarse clock without its signature changing; the next capture takes it again.
RACY_NS = 2_000_000_000

# error codes recorded on a queue run
SUPERSEDED = "selfcheck_superseded"
WAIT_EXPIRED = "selfcheck_queue_wait_expired"
SNAPSHOT_FAILED = "selfcheck_snapshot_failed"
SNAPSHOT_MISSING = "selfcheck_snapshot_missing"
CANCELLED_WAITING = "selfcheck_queue_cancelled"
FORCE_STOPPED = "selfcheck_force_stopped"
LINE_DISABLED = "selfcheck_command_disabled"


class QueueError(Exception):
    def __init__(self, code: str, detail: str | None = None):
        super().__init__(detail or code)
        self.code, self.detail = code, detail or code


# ── parameters ──────────────────────────────────────────────────────────────

def _env_int(name: str, default: int, low: int, high: int, fixed: bool = False) -> int:
    """``fixed``: an internal timing -- the value in the code (flowgate.shared.fixed_tuning)."""
    from flowgate.shared import fixed_tuning
    try:
        value = int((fixed_tuning.override(name) if fixed else os.environ.get(name)) or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def wait_limit_sec() -> int:
    from flowgate.account.settings.system import runtime_values
    saved = runtime_values.stored_int("selfcheck_queue_wait_sec")
    if saved is not None:
        return saved
    return _env_int(WAIT_LIMIT_ENV, WAIT_LIMIT_DEFAULT, 1, 24 * 3600)


def wait_left_sec(row: dict | None) -> float:
    """What a claimed request may still wait (for the server's command RAM budget): its
    wait limit counted from its wait clock (``enqueued_at``, restarted only by the queue's own
    re-queue), so the queue wait and the RAM wait share one deadline. A run without a wait clock
    (not a queue run) gets the whole limit; a request past its deadline gets 0 -- it starts only
    if the RAM is there at once."""
    limit = float(wait_limit_sec())
    since = (row or {}).get("enqueued_at")
    if not since:
        return limit
    try:
        from flowgate.infra.db.connection import now_iso
        waited = (datetime.fromisoformat(now_iso()) - datetime.fromisoformat(since)).total_seconds()
    except (TypeError, ValueError):
        return limit
    return max(0.0, limit - max(0.0, waited))


def lease_sec() -> int:
    return _env_int(LEASE_ENV, LEASE_DEFAULT, 5, 3600, fixed=True)


def worker_count() -> int:
    """How many queue workers may take runs right now: the Self-check command line's concurrency
    (System > Command execution), within the host cap. 0 = the line is refused."""
    from flowgate.infra.process import command_limits
    line = command_limits.limits(command_limits.SELFCHECK)
    return max(0, min(policy.host_capacity()[0], line.concurrency))


def worker_pool_size() -> int:
    """The threads the queue starts: one per logical processor, the most the host cap can ever
    be. A worker whose number is at or above ``worker_count()`` stays idle, so a cap saved on
    the System > AI run screen applies without a restart."""
    return max(1, len(policy.processor_ids()) or 1)


@dataclass(frozen=True)
class CopyPlace:
    """Where a worktree's test copy lives: ``{work}/test/<name>``, ``name`` being ``flow`` or
    ``line/NN``. ``{work}`` is the Flow's work folder (``storage.paths.flow_work_dir``)."""
    work: Path
    name: str

    @property
    def test_root(self) -> Path:
        return self.work / TEST_DIR

    @property
    def tree(self) -> Path:
        return self.test_root.joinpath(*self.name.split("/"))

    @property
    def state_file(self) -> Path:
        """What the copy holds (``_read_state``); absent or unreadable = no usable copy."""
        return self.test_root / STATE_DIR / (self.name.replace("/", "-") + ".json")

    @property
    def lock_file(self) -> Path:
        return self.test_root / STATE_DIR / (self.name.replace("/", "-") + ".lock")

    def request_dir(self, run_id: str) -> Path:
        return self.test_root / REQUEST_DIR / run_id

    def run_dir(self, run_id: str) -> Path:
        return self.test_root / RUN_DIR / run_id


def copy_place(target: dict, root: Path, branch: str | None) -> CopyPlace:
    """The test copy of the worktree ``root`` (checked out on ``branch``) of ``target``'s Flow.

    ``{work}``: ``flow_work_dir`` of the Flow's branch (the Group's Git state), or of ``branch``
    when that is the Flow's or one of its lines'. The copy: ``line/NN`` for a line worktree (its
    branch) or a Graph attempt on line N >= 2 (its owner marker), else ``flow``. A Flow without a
    Flow branch has no work folder: ``QueueError(selfcheck_snapshot_failed)``."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.storage import paths as storage_paths
    project_name = git_service._project_name(target["project_id"])
    if not project_name:
        raise QueueError(SNAPSHOT_FAILED, "no work folder: the project has no name")
    state = git_service.db_git.get_state(target["group_id"]) or {}
    work = None
    for name in (str(state.get("branch") or "").strip(), (branch or "").strip()):
        if name and storage_paths.flow_of_branch(name) is not None:
            work = storage_paths.flow_work_dir(project_name, name)
            break
    if work is None:
        raise QueueError(SNAPSHOT_FAILED, "no work folder: the Flow has no Flow branch")
    return CopyPlace(Path(os.path.abspath(work)), _copy_name(target, root, branch))


def _copy_name(target: dict, root: Path, branch: str | None) -> str:
    if target.get("attempt_id"):
        number = _attempt_line(root)
        return f"{LINE_DIR}/{number:02d}" if number is not None and number > 1 else FLOW_COPY
    if branch:
        from flowgate.infra.storage import paths as storage_paths
        folder = storage_paths._src_branch_dir(branch).parts
        if len(folder) == 5 and folder[0] == "flows" and folder[3] == LINE_DIR:
            return f"{LINE_DIR}/{folder[4]}"
    return FLOW_COPY


def _attempt_line(root: Path) -> int | None:
    """The line a Graph attempt tree works on (its owner marker's ``line_no``); None when unknown."""
    try:
        from flowgate.delivery.gate.merge.finalize import target as merge_target
        number = (merge_target.read_owner_marker(Path(root).parent) or {}).get("line_no")
    except Exception:
        _log.warning("selfcheck: reading the attempt's line failed", exc_info=True)
        return None
    return number if isinstance(number, int) and not isinstance(number, bool) else None


#: A copy name a request may record (``_copy_name``): ``flow`` or ``line/<one folder name>``.
_COPY_NAME = re.compile(r"flow|line/[^/\\\x00]+")


def _meta_place(meta: dict) -> CopyPlace:
    """The test copy a request recorded. Anything else than an object naming an absolute work
    folder (text) and a copy of the known shape (``flow``, ``line/NN``) names no test copy:
    ``QueueError(selfcheck_snapshot_missing)``, so the run fails on its own when it starts."""
    if not isinstance(meta, dict):
        raise QueueError(SNAPSHOT_MISSING, "the snapshot meta is not an object")
    work, name = meta.get("work"), meta.get("copy")
    if (not isinstance(work, str) or not work or "\x00" in work or not os.path.isabs(work)
            or not isinstance(name, str) or not _COPY_NAME.fullmatch(name) or name.split("/")[-1] in (".", "..")):
        raise QueueError(SNAPSHOT_MISSING, "the snapshot names no test copy")
    return CopyPlace(Path(work), name)


def copy_key(place: CopyPlace) -> str:
    """the identity of a test copy -- its folder with every link resolved
    (``os.path.realpath``: symlinks, junctions) and case folded as the OS does, so two work
    folder paths that lead to one folder name one copy."""
    return os.path.normcase(os.path.realpath(place.tree))


_copy_locks: dict[str, threading.Lock] = {}
_copy_locks_guard = threading.Lock()


@contextlib.contextmanager
def _copy_lock(place: CopyPlace):
    """One capture or apply of a copy at a time: a thread lock here and a file lock (other
    processes) on ``state/<copy>.lock``."""
    with _copy_locks_guard:
        lock = _copy_locks.setdefault(str(place.lock_file), threading.Lock())
    with lock:
        place.lock_file.parent.mkdir(parents=True, exist_ok=True)
        with open(place.lock_file, "a+b") as handle:
            _lock_handle(handle)
            yield


def _lock_handle(handle) -> None:
    """An exclusive lock on ``handle``, released when it is closed."""
    if os.name != "nt":
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return
    import msvcrt
    deadline = time.monotonic() + COPY_LOCK_WAIT_SEC
    while True:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(offset_sec: float = 0.0) -> str:
    """A time in the store's ``now_iso`` format (JST, seconds) -- the format of ``enqueued_at``
    and ``queue_lease_until`` -- shifted by ``offset_sec``, so the two compare as strings."""
    from flowgate.infra.db.connection import now_iso
    return (datetime.fromisoformat(now_iso()) + timedelta(seconds=offset_sec)).isoformat(timespec="seconds")


# ── card identity ───────────────────────────────────────────────────────────

def card_key(*, attempt_id: str | None = None, tr_doc_id: str | None = None,
             owner_token_id: str | None = None) -> str:
    """The queue identity of the card a request comes from: its Graph attempt when it has one,
    else its TR, else (a TR not registered yet) its draft owner token."""
    if attempt_id:
        return f"attempt:{attempt_id}"
    if tr_doc_id:
        return f"tr:{tr_doc_id}"
    if owner_token_id:
        return f"draft:{owner_token_id}"
    raise ValueError("a card needs an attempt, a TR or a draft owner token")


def _target_card(target: dict) -> str:
    return card_key(attempt_id=target.get("attempt_id"), tr_doc_id=target.get("tr_doc_id"),
                    owner_token_id=target.get("owner_token_id"))
