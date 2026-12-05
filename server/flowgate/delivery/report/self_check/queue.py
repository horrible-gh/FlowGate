"""The Self-check queue.

``run_self_check`` puts the request in this queue and returns at once (status ``queued``); the
caller goes on with its work. What the request tests is a copy of the worktree taken at that
moment (the *snapshot*, uncommitted changes included), so the run never takes the Group lock
(G), a Group may have any number of runs queued or running, and nothing written to the worktree
afterwards changes what is tested.

Rules
- Order: oldest request first, projects alternating (``db.claim_next_queued``).
- Workers: queue threads inside this server, as many as the host cap
  (``tr_self_check_policy.host_capacity``); a run starts only when its processor reservation fits
  under that cap -- otherwise it waits (no 409 ``selfcheck_host_capacity_exhausted``).
- The same card (Graph attempt / TR / draft owner, ``card_key``) queuing again cancels its older
  requests that have not started; a started one runs to its end. The insert and that cancel
  are one transaction serialized on the capacity row (``db.create_queued(supersede_code=...)``),
  and only requests older than the new one are cancelled, so concurrent requests of one card
  leave exactly the last stored one waiting.
- Wait limit (``wait_limit_sec``, 30 minutes): a request still waiting is re-queued once by the
  system; waiting past the limit again, it fails (``selfcheck_queue_wait_expired``).
- Restart: queued requests stay in the store. A run that was executing is ended by the existing
  recovery rules (``tr_self_check_service.recover`` / ``reap``) and then queued again with its
  snapshot. A claim whose lease lapsed before anything was spawned goes back to the queue for
  another worker.
- Claim fence: every claim stores a new token (``queue_lease_owner``); the worker passes it to
  every write it makes on the run (spawn stamp, process records, running, terminal, recovery
  hold), so a worker that resumes after its claim was handed over spawns nothing and writes
  nothing. Its lease keeper stops renewing and signals the loss as soon as a renewal fails.
- Snapshot: failing to take one fails only that request, at once, with the reason. Failing to
  remove one leaves ``cleanup_pending`` and the next maintenance pass retries.
- A run whose process tree is not proved gone keeps only its own execution slot (its
  reservation) as recovery_incomplete and is re-checked periodically by the reaper; it holds no
  Group lock.

Server functions for 1-C / 1-D (no HTTP route or screen here):
``card_key``, ``card_status``, ``cancel_waiting``, ``force_stop``.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.report.self_check import policy as policy
from flowgate.infra.storage import filesystem as storage_fs

_log = logging.getLogger(__name__)

SNAPSHOT_DIR_ENV = "FLOWGATE_SELFCHECK_SNAPSHOT_DIR"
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
TREE_DIR = "tree"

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
    """What a claimed request may still wait (F127-3: for the server's command RAM budget): its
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
    (System > Command execution, F127-3), within the host cap. 0 = the line is refused."""
    from flowgate.infra.process import command_limits
    line = command_limits.limits(command_limits.SELFCHECK)
    return max(0, min(policy.host_capacity()[0], line.concurrency))


def worker_pool_size() -> int:
    """The threads the queue starts: one per logical processor, the most the host cap can ever
    be. A worker whose number is at or above ``worker_count()`` stays idle, so a cap saved on
    the System > AI run screen applies without a restart."""
    return max(1, len(policy.processor_ids()) or 1)


def snapshot_root() -> Path:
    raw = os.environ.get(SNAPSHOT_DIR_ENV)
    root = Path(raw) if raw else Path(tempfile.gettempdir()) / "flowgate-selfcheck-queue"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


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


# ── snapshot ────────────────────────────────────────────────────────────────

def _git_list(root: Path, *args: str) -> list[str]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    result = subprocess.run(["git", "-C", str(root), "ls-files", "-z", *args], shell=False,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
                            check=False, env=env)
    if result.returncode != 0:
        raise QueueError(SNAPSHOT_FAILED, "git ls-files failed: "
                         + result.stderr.decode("utf-8", "replace").strip()[:300])
    return [item for item in result.stdout.decode("utf-8").split("\0") if item]


def _inside(base: Path, rel: str) -> Path:
    target = base / rel
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise QueueError(SNAPSHOT_FAILED, f"path outside the tree: {rel!r}")
    return target


def take_snapshot(root: Path, run_id: str) -> Path:
    """Copy the worktree as it is now into ``<snapshot_root>/<run_id>/tree``: tracked files and
    untracked files that are not ignored, as they are on disk (uncommitted changes included,
    deleted files left out). Ignored dependency folders (``SHARED_DIRS``) are linked, not
    copied. ``.git`` is not part of the copy. Returns the run's snapshot folder; on any failure
    the partial copy is removed and ``QueueError(selfcheck_snapshot_failed)`` is raised."""
    base = snapshot_root() / run_id
    tree = base / TREE_DIR
    try:
        tree.mkdir(parents=True, exist_ok=False)
        for rel in _git_list(root, "--cached", "--others", "--exclude-standard"):
            source, target = _inside(root, rel), _inside(tree, rel)
            if source.is_symlink():
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(os.readlink(source), target)
            elif source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            # a tracked file deleted in the worktree is simply not in the snapshot
        for rel in _git_list(root, "--others", "--ignored", "--exclude-standard", "--directory"):
            rel = rel.rstrip("/")
            if Path(rel).name not in SHARED_DIRS:
                continue
            source, target = _inside(root, rel), _inside(tree, rel)
            if source.is_dir() and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                _link_dir(source.resolve(), target)
        return base
    except QueueError:
        remove_snapshot_dir(base)
        raise
    except Exception as exc:
        remove_snapshot_dir(base)
        raise QueueError(SNAPSHOT_FAILED, f"{type(exc).__name__}: {exc}"[:300]) from exc


def _link_dir(source: Path, target: Path) -> None:
    """A directory link: a symlink, or on Windows without the symlink right a junction.
    Removing the snapshot removes the link only (``shutil.rmtree`` never follows either)."""
    try:
        os.symlink(source, target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi
        _winapi.CreateJunction(str(source), str(target))


def remove_snapshot_dir(path: str | Path | None) -> None:
    """Remove a snapshot folder (inside ``snapshot_root`` only). Raises on failure."""
    if not path:
        return
    storage_fs.remove_managed_tree(Path(path), snapshot_root(), missing_ok=True)


def _write_meta(base: Path, meta: dict) -> None:
    (base / META_FILE).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def read_meta(row: dict) -> dict:
    base = Path(row.get("snapshot_path") or "")
    try:
        return json.loads((base / META_FILE).read_text(encoding="utf-8"))
    except Exception as exc:
        raise QueueError(SNAPSHOT_MISSING, f"snapshot meta unreadable: {type(exc).__name__}") from exc


def snapshot_exists(row: dict) -> bool:
    base = row.get("snapshot_path")
    return bool(base) and (Path(base) / TREE_DIR).is_dir() and (Path(base) / META_FILE).is_file()


def cleanup_snapshot(row: dict | None) -> bool:
    """Remove an ended run's snapshot; a failure is recorded as ``cleanup_pending`` for the next
    maintenance pass. True = removed (or nothing to remove)."""
    if not row or not row.get("snapshot_path"):
        return True
    rid = row["self_check_run_id"]
    try:
        remove_snapshot_dir(row["snapshot_path"])
    except Exception as exc:
        error = "snapshot_cleanup_failed %s: %s" % (type(exc).__name__, exc)
        _log.warning("selfcheck %s: %s", rid, error)
        try:
            db_runs.set_cleanup_result(rid, cleanup_pending=True, cleanup_error=error)
        except Exception:
            _log.warning("selfcheck %s: recording snapshot cleanup failure failed", rid, exc_info=True)
        return False
    if row.get("cleanup_pending"):
        db_runs.set_cleanup_result(rid, cleanup_pending=False, cleanup_error=None)
    return True


# ── enqueue (run_self_check) ────────────────────────────────────────────────

def _env_keys(path_value: str, base: Path) -> list[str]:
    probe = Path(tempfile.mkdtemp(prefix="envkeys-", dir=str(base)))
    try:
        return [*policy.scrubbed_env(path_value, probe), *policy.SLOT_ENV_KEYS]
    finally:
        shutil.rmtree(probe, ignore_errors=True)


def enqueue(target: dict, *, program: str, args: list[str], relative_cwd: str, timeout: int,
            share: int, command: "policy.ResolvedCommand", path_value: str, root: Path,
            requested_by: str | None) -> dict:
    """Queue one request: snapshot the worktree, insert the ``queued`` row and cancel the card's
    older waiting requests in the same transaction, wake a worker. Returns the stored row. No
    Group lock is taken.

    A snapshot that cannot be taken fails this request only: the row is recorded as
    ``failed(selfcheck_snapshot_failed)`` with the reason in ``stderr_tail`` and returned."""
    from flowgate.delivery.report.self_check import proof as proof
    from flowgate.delivery.report.self_check import service as service

    run_id = f"scr_{uuid.uuid4().hex[:24]}"
    key = _target_card(target)
    before = service._probe(root)
    snapshot_error = None
    base = snapshot_root() / run_id
    env_keys: list[str] = []
    try:
        from flowgate.infra.process import command_limits
        if command_limits.limits(command_limits.SELFCHECK).concurrency == 0:
            # Concurrency 0 = the Self-check line is refused (F127-3): fail now, never wait.
            raise QueueError(LINE_DISABLED, "selfcheck command line is refused (concurrency 0)")
        take_snapshot(root, run_id)
        # executable_target: the real file the executable path led to when resolve_command checked
        # it; the run starts only if the path still leads there (policy.confirm_target in execute).
        # executable_target_id: that file's (device, inode); the spawn runs that very file
        # (service._finish -> executor.ExecTarget), never what the path names by then.
        target_id = getattr(command, "target_id", None)
        _write_meta(base, {"path_value": path_value, "argv_prefix": list(command.argv_prefix),
                           "source_before": before, "worktree": str(root), "program": program,
                           "executable_target": getattr(command, "target", "") or None,
                           "executable_target_id": list(target_id) if target_id else None})
        env_keys = _env_keys(path_value, base)
    except Exception as exc:
        snapshot_error = exc if isinstance(exc, QueueError) else QueueError(
            SNAPSHOT_FAILED, f"{type(exc).__name__}: {exc}"[:300])
        try:
            remove_snapshot_dir(base)
        except Exception:
            _log.warning("selfcheck %s: removing a partial snapshot failed", run_id)
    try:
        row = db_runs.create_queued(
            target["project_id"], target["group_id"], target.get("tr_doc_id"), requested_by,
            policy.POLICY_VERSION, program, args, command.executable, command.name, command.origin,
            relative_cwd, timeout, env_keys, run_id=run_id, snapshot_path=str(base), queue_key=key,
            owner_token_id=target.get("owner_token_id"), draft_doc_ref=target.get("draft_doc_ref"),
            attempt_id=target.get("attempt_id"), input_commit=target.get("input_commit"),
            cpu_share_requested=share, owner_marker=proof.owner_marker(run_id), source_before=before,
            progress_owner=target.get("progress_owner"), verify_limits=target.get("verify_limits"),
            # rev2: a request without a snapshot supersedes nothing (it fails at once below).
            supersede_code=None if snapshot_error is not None else SUPERSEDED)
    except Exception:
        try:
            remove_snapshot_dir(base)
        except Exception:
            _log.warning("selfcheck %s: removing the snapshot of a refused request failed", run_id)
        raise
    if snapshot_error is not None:
        row.pop("superseded_runs", None)
        failed = db_runs.fail_queued(run_id, snapshot_error.code, snapshot_error.detail)
        row = failed or db_runs.get_run(run_id) or row
        _log.warning("selfcheck %s: not queued: %s", run_id, snapshot_error.detail)
        service._emit(row)
        return row
    for ended in row.pop("superseded_runs", None) or []:
        cleanup_snapshot(ended)
        service._emit(ended)
    service._emit(row)
    wake()
    return row


# ── cancel / force stop / status (for 1-C, 1-D) ─────────────────────────────

def cancel_waiting(run_id: str, reason: str = CANCELLED_WAITING) -> dict | None:
    """Cancel a request that has not started (``queued -> cancelled``, error ``reason``) and
    remove its snapshot. None = the run is not waiting (already started or ended)."""
    from flowgate.delivery.report.self_check import service as service
    ended = db_runs.cancel_queued(run_id, reason)
    if ended is None:
        return None
    cleanup_snapshot(ended)
    service._emit(ended)
    return db_runs.get_run(run_id) or ended


#: run id -> error code a forced stop records instead of ``cancelled`` (read by
#: ``tr_self_check_service._finish``).
_forced: dict[str, str] = {}
_forced_lock = threading.Lock()


def forced_code(run_id: str) -> str | None:
    with _forced_lock:
        return _forced.get(run_id)


def force_stop(run_id: str, reason: str = FORCE_STOPPED, wait_sec: float = 10.0) -> dict:
    """Cancel waiting requests or retry verified termination of executing requests.

    Return the stored run plus stop_reason (None after termination). Unconfirmed
    cancellation keeps protection and records its bounded reason; other service
    errors become QueueError. A recovered cancellation may end cancelled, while
    the active worker may record failed with the requested force-stop reason.
    """
    from flowgate.delivery.report.self_check import service as service
    row = db_runs.get_run(run_id)
    if row is None:
        raise QueueError("selfcheck_run_not_found")
    if row["status"] == db_runs.QUEUED:
        return dict(cancel_waiting(run_id, reason) or db_runs.get_run(run_id), stop_reason=None)
    if row["status"] not in ("pending", "running"):
        return dict(row, stop_reason=None)
    with _forced_lock:
        _forced[run_id] = reason
    try:
        db_runs.request_cancel(run_id)
        with service._controls_lock:
            item = service._controls.get(run_id)
        if item is None:
            try:
                service._cancel(run_id, lambda: db_runs.get_run(run_id))
            except service.SelfCheckError as exc:
                if exc.code != "selfcheck_cancel_unconfirmed":
                    raise QueueError(exc.code) from exc
                current = db_runs.get_run(run_id)
                if current is None:
                    raise QueueError("selfcheck_run_not_found") from exc
                why = service.stop_reason(current, exc.details.get("cancel", {}).get("reason"))
                db_runs.record_stop_reason(run_id, why)
                latest = db_runs.get_run(run_id)
                if latest is None:
                    raise QueueError("selfcheck_run_not_found")
                return dict(latest, stop_reason=service.stop_reason(latest, why))
            current = db_runs.get_run(run_id)
            if current is None:
                raise QueueError("selfcheck_run_not_found")
            if service.stop_overdue(current):
                service._reprove(current)
                current = db_runs.get_run(run_id)
            if current is None:
                raise QueueError("selfcheck_run_not_found")
            why = service.stop_reason(current)
            db_runs.record_stop_reason(run_id, why)
            return dict(current, stop_reason=why)
        item[1].set()
        item[0].cancel()
        deadline = _now() + timedelta(seconds=wait_sec)
        while _now() < deadline:
            current = db_runs.get_run(run_id)
            if current is None:
                raise QueueError("selfcheck_run_not_found")
            if current["status"] not in ("pending", "running"):
                return dict(current, stop_reason=None)
            threading.Event().wait(0.1)
        current = db_runs.get_run(run_id)
        if current and current["status"] in ("pending", "running"):
            service._reprove(current)
            current = db_runs.get_run(run_id)
        if current is None:
            raise QueueError("selfcheck_run_not_found")
        why = service.stop_reason(current)
        db_runs.record_stop_reason(run_id, why)
        return dict(current, stop_reason=why)
    finally:
        with _forced_lock:
            _forced.pop(run_id, None)


FORCE_ENDED = "selfcheck_force_ended"


def force_end(run_id: str, actor_user_id: str | None, wait_sec: float = 5.0) -> dict | None:
    """명령 실행 screen [강제종료]: end the run now, whatever holds it. Waiting -> cancelled.
    Started -> its worker here (if any) is told to stop; what is still provably its own on this
    host is killed (best effort); then the row is written cancelled (``selfcheck_force_ended``)
    without the owner-server proof the reaper needs, its G / W are released and its RAM and
    concurrency room go back. None = no such run; an ended run is returned as it is."""
    from flowgate.delivery.report.self_check import proof
    from flowgate.delivery.report.self_check import service as service
    row = db_runs.get_run(run_id)
    if row is None:
        return None
    if row["status"] == db_runs.QUEUED:
        return cancel_waiting(run_id, FORCE_ENDED) or db_runs.get_run(run_id)
    if row["status"] not in ("pending", "running"):
        return row
    db_runs.request_cancel(run_id)
    with service._controls_lock:
        item = service._controls.get(run_id)
    if item is not None:
        item[1].set()
        item[0].cancel()
        deadline = _now() + timedelta(seconds=wait_sec)
        while _now() < deadline:
            current = db_runs.get_run(run_id)
            if current is None or current["status"] not in ("pending", "running"):
                return current
            threading.Event().wait(0.1)
    current = db_runs.get_run(run_id) or row
    try:
        from flowgate.infra.git.locks import instance_registry
        if current.get("host_node_key") in (None, instance_registry.node_key()):
            proof.terminate_tree(current)
    except Exception:  # noqa: BLE001 -- the operator ends it anyway
        _log.warning("selfcheck %s: killing its processes before the forced end failed", run_id, exc_info=True)
    ended = db_runs.force_end_by_user(run_id, actor_user_id)
    if ended is None:
        return db_runs.get_run(run_id)
    try:
        service.lock_manager.selfcheck_release_recovered(row["project_id"], row["group_id"], run_id)
    except Exception:  # noqa: BLE001
        _log.warning("selfcheck %s: releasing its locks after the forced end failed", run_id, exc_info=True)
    if service._is_queue_run(ended):
        cleanup_snapshot(ended)
    wake()
    service._emit(ended)
    return ended


def _brief(row: dict) -> dict:
    return {"self_check_run_id": row["self_check_run_id"], "status": row["status"],
            "enqueued_at": row.get("enqueued_at"), "started_at": row.get("started_at"),
            "finished_at": row.get("finished_at"), "exit_code": row.get("exit_code"),
            "timed_out": row.get("timed_out"), "error_code": row.get("error_code"),
            "recovery_state": row.get("recovery_state"), "tr_doc_id": row.get("tr_doc_id")}


def card_status(key: str, limit: int = 20) -> dict:
    """A card's queue state: ``state`` is ``running`` (a run executes; ``started_at`` set),
    ``queued`` (waiting only), ``ended`` (its last run ended) or ``idle`` (no run), with the
    waiting runs (and their place in the whole queue), the executing runs and the last ended run."""
    rows = db_runs.card_runs(key, limit=limit)
    waiting = [dict(_brief(r), position=db_runs.queue_position(r["self_check_run_id"]))
               for r in reversed(rows) if r["status"] == db_runs.QUEUED]
    running = [_brief(r) for r in rows if r["status"] in ("pending", "running")]
    ended = next((_brief(r) for r in rows if r["status"] in db_runs.QUEUE_TERMINAL), None)
    state = "running" if running else "queued" if waiting else "ended" if ended else "idle"
    return {"card_key": key, "state": state, "queued": waiting, "running": running, "last_ended": ended}


# ── workers ─────────────────────────────────────────────────────────────────

_wake = threading.Event()
_stop = threading.Event()
_threads: list[threading.Thread] = []
_threads_lock = threading.Lock()
_last_maintain = [0.0]


def autostart_enabled() -> bool:
    """Whether the server's startup starts the queue workers: always, outside a test run."""
    from flowgate.shared import fixed_tuning
    return (fixed_tuning.override(AUTOSTART_ENV) or "1").strip().lower() not in ("0", "false", "no", "off")


def wake() -> None:
    """A request was queued or a slot freed: wake a sleeping worker. Workers are started by the
    server's startup (``lifecycle.recover_git_sessions``) or explicitly by ``start``; a request
    queued while none runs waits in the store (the wait limit still applies)."""
    _wake.set()


def start(count: int | None = None) -> int:
    """Start the queue workers (idempotent). Returns the number of live workers."""
    with _threads_lock:
        _threads[:] = [t for t in _threads if t.is_alive()]
        if _threads:
            return len(_threads)
        _stop.clear()
        for index in range(count or worker_pool_size()):
            thread = threading.Thread(target=_worker_loop, args=(index, count is None), daemon=True,
                                      name=f"selfcheck-queue-{index}")
            thread.start()
            _threads.append(thread)
        return len(_threads)


def shutdown(timeout: float = 5.0) -> None:
    _stop.set()
    _wake.set()
    with _threads_lock:
        threads = list(_threads)
        _threads.clear()
    for thread in threads:
        if thread is not threading.current_thread():
            thread.join(timeout=timeout)


IDLE_WORKER_POLL_SEC = 5.0


def _worker_loop(index: int = 0, follow_cap: bool = False) -> None:
    while not _stop.is_set():
        if follow_cap and index >= worker_count():
            _stop.wait(IDLE_WORKER_POLL_SEC)        # above the cap in force: take nothing
            continue
        handled = False
        try:
            if _due_maintenance():
                maintain()
            handled = dispatch_once()
        except Exception:
            _log.warning("selfcheck queue worker step failed", exc_info=True)
        if not handled:
            _wake.wait(POLL_SEC)
            _wake.clear()


def _due_maintenance() -> bool:
    import time
    now = time.monotonic()
    if now - _last_maintain[0] < MAINTAIN_EVERY_SEC:
        return False
    _last_maintain[0] = now
    return True


def _instance() -> tuple[str, str | None]:
    """This server's instance id (registered lazily, as a lock acquire does, when the process
    never ran server startup) -- the owner recovery proves a claimed run by -- and its host."""
    from flowgate.infra.git.locks import instance_registry, manager as lock_manager
    instance_id = (instance_registry.current_instance_id() or lock_manager._register_lazily()
                   or f"proc:{os.getpid()}")
    return instance_id, instance_registry.node_key()


def dispatch_once() -> bool:
    """Claim the next queued run this host has room for and drive it to its end (in this
    thread). False = nothing was claimed."""
    from flowgate.infra.process import command_limits
    instance_id, node = _instance()
    line = command_limits.limits(command_limits.SELFCHECK)
    row = db_runs.claim_next_queued(instance_id, _stamp(lease_sec()), node, policy.host_capacity(),
                                    max_runs=line.concurrency, max_share=line.cpu)
    if row is None:
        return False
    execute(row, instance_id)
    return True


class _LeaseKeeper:
    """Renews a worker's claim every third of the lease from the moment it is claimed. A renewal
    that matches nothing (``renew_lease`` False: the claim was handed over or the run ended)
    sets ``lost`` and stops renewing; the worker stops on it (``execute``, ``_finish``)."""

    def __init__(self, run_id: str, claim: str):
        self.run_id, self.claim = run_id, claim
        self.lost = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"selfcheck-lease-{run_id}")

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self._stop.set()
        self._thread.join(timeout=5)

    def renew(self) -> bool:
        try:
            held = db_runs.renew_lease(self.run_id, self.claim, _stamp(lease_sec()))
        except Exception:
            _log.warning("selfcheck %s: lease renewal failed", self.run_id, exc_info=True)
            return True                      # unknown: the store fences the writes anyway
        if not held and not self._stop.is_set():
            _log.warning("selfcheck %s: queue claim lost (lease handed over or run ended)", self.run_id)
            self.lost.set()
        return held

    def _loop(self) -> None:
        interval = max(1.0, lease_sec() / 3.0)
        while not self._stop.wait(interval):
            if not self.renew():
                return


def execute(row: dict, instance_id: str) -> dict | None:
    """Drive one claimed run in its snapshot through ``tr_self_check_service._finish`` (the same
    spawn / wait / tree proof / terminal record as before, without any lock). The run executes
    on a thread named ``selfcheck-<run_id>`` -- the name the reaper reads as "its worker is
    alive" -- and this thread waits for it. The snapshot is removed once the run has ended; an
    unsettled run keeps it (it may be queued again after recovery).

    rev2: ``row`` is the claimed row; its ``queue_lease_owner`` is this worker's claim. The lease
    is renewed from the start (preparation included) and every write is fenced to the claim. A
    worker whose claim is gone (its lease lapsed and the run was handed over) returns without
    spawning or writing anything; the run belongs to the worker that took it over."""
    from flowgate.delivery.report.self_check import proof as proof
    from flowgate.delivery.report.self_check import service as service

    rid = row["self_check_run_id"]
    claim = row.get("queue_lease_owner") or instance_id
    runtime = None
    with _LeaseKeeper(rid, claim) as keeper:
        try:
            if not snapshot_exists(row):
                raise QueueError(SNAPSHOT_MISSING, "the snapshot folder is gone")
            meta = read_meta(row)
            tree = Path(row["snapshot_path"]) / TREE_DIR
            cwd = policy.validate_cwd(tree, row["cwd_relative"])
            runtime = Path(tempfile.mkdtemp(prefix=f"flowgate-{rid}-"))
            env = policy.scrubbed_env(meta["path_value"], runtime)
            env[proof.MARKER_ENV] = rid
            if row.get("cpu_reservation"):
                env.update(policy.slot_pool_env(runtime, row["cpu_reservation"]))
            target = meta.get("executable_target") or ""
            target_id = meta.get("executable_target_id")
            target_id = (int(target_id[0]), int(target_id[1])) if target and target_id else None
            command = policy.ResolvedCommand(row["resolved_executable_path"], tuple(meta.get("argv_prefix") or ()),
                                             row["resolved_executable_name"], row["executable_origin"],
                                             meta["path_value"], target, target_id)
            # The stored path (a venv link, say) stays argv[0]; a link retargeted or a target
            # replaced while the run waited is refused here instead of running a file the request's
            # checks never saw. What changes after this check is caught at the spawn itself: the
            # process starts from the checked file (service._finish -> executor.ExecTarget).
            # resolve_command always records the target; a request queued before it was recorded
            # stored the real file itself as its executable.
            if target:
                policy.confirm_target(command)
            before = meta["source_before"]
        except Exception as exc:
            code = exc.code if isinstance(exc, (QueueError, policy.PolicyError)) else "selfcheck_internal_error"
            _log.warning("selfcheck %s: cannot start from its snapshot: %s", rid, exc)
            failed = db_runs.finish_failed(rid, error_code=code, claim=claim,
                                           stderr_tail=getattr(exc, "detail", None) or str(exc))
            if runtime is not None:
                service._cleanup_runtime(runtime, rid, tracked=failed is not None)
            if failed is not None:
                service._emit(failed)
                cleanup_snapshot(failed)
            return failed
        if keeper.lost.is_set() or not keeper.renew():
            # The claim went away while this worker prepared: nothing spawned, nothing written.
            service._cleanup_runtime(runtime, rid, tracked=False)
            return db_runs.get_run(rid)
        worker = threading.Thread(target=service._finish,
                                  args=(rid, None, None, None, before, runtime, command,
                                        list(row.get("args") or []), cwd, env, row["timeout_seconds"]),
                                  kwargs={"claim": claim, "lease_lost": keeper.lost},
                                  daemon=True, name=f"selfcheck-{rid}")
        worker.start()
        worker.join()
    final = db_runs.get_run(rid)
    if final is not None and final["status"] in db_runs.QUEUE_TERMINAL and final.get("queue_lease_owner") == claim:
        cleanup_snapshot(final)
    wake()
    return final


# ── maintenance (worker loop and the sweeper's reaper step) ─────────────────

def maintain() -> dict:
    """One pass of the queue rules that depend on time: lapsed claims back to the queue, the
    wait limit (re-queue once, then fail), and snapshot cleanups that failed before."""
    from flowgate.delivery.report.self_check import service as service
    out = {"released": 0, "requeued": 0, "expired": 0, "cleaned": 0}
    try:
        out["released"] = len(db_runs.release_expired_claims(_stamp()))
    except Exception:
        _log.warning("selfcheck queue: releasing lapsed claims failed", exc_info=True)
    cutoff = _stamp(-wait_limit_sec())
    for row in db_runs.queued_waiting_since(cutoff):
        rid = row["self_check_run_id"]
        try:
            if int(row.get("queue_requeue_count") or 0) < 1:
                again = db_runs.requeue_waited(rid, row["enqueued_at"])
                if again is not None:
                    out["requeued"] += 1
                    _log.warning("selfcheck %s: waited past the queue limit; queued again once", rid)
                    service._emit(again)
                continue
            failed = db_runs.fail_queued(rid, WAIT_EXPIRED)
            if failed is not None:
                out["expired"] += 1
                _log.warning("selfcheck %s: waited past the queue limit twice; failed", rid)
                cleanup_snapshot(failed)
                service._emit(failed)
        except Exception:
            _log.warning("selfcheck %s: queue wait rule failed", rid, exc_info=True)
    for row in db_runs.snapshot_cleanup_pending():
        if cleanup_snapshot(row):
            out["cleaned"] += 1
    if out["released"]:
        wake()
    return out
