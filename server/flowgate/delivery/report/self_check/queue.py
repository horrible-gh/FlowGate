"""The Self-check queue.

``run_self_check`` puts the request in this queue and returns at once (status ``queued``); the
caller goes on with its work. What the request tests is the worktree as it was at that moment
(uncommitted changes included), so the run never takes the Group lock (G), a Group may have any
number of runs queued or running, and nothing written to the worktree afterwards changes what is
tested.

Test copy
- Each worktree has one copy without ``.git`` under the Flow's ``work`` folder
  (``storage.paths.flow_work_dir``): ``{work}/test/flow/`` for the Flow worktree, ``{work}/test/line/NN/``
  for a line worktree (a Graph attempt takes the copy of its line). Nothing under ``test/`` is a setting.
- The first request of a worktree takes a full copy (tracked, untracked and ignored files such as
  ``.env``); later requests take only the files that differ from the copy as it is on disk (the
  *capture*, the snapshot of the request, kept in ``{work}/test/req/<run>/``). The run applies its
  capture to the copy when it starts: the files it took are put in, files the worktree did not have
  (deleted, renamed, written by an earlier run) are removed. ``node_modules`` / ``.venv`` / ``venv``
  are linked, never copied, wherever they are and whether Git ignores them or not.
- An apply keeps the capture's files and the copy's state; an apply cut short (the worker stopped)
  is simply done again by the worker the run is handed to.
- A run's HOME / TMP / npm and pip caches are ``{work}/test/run/<run>/``, removed when it ends.
  Self-check uses no OS temp folder.

Rules
- Order: oldest request first, projects alternating (``db.claim_next_queued``).
- One run per worktree: a request whose test copy (``flow``, ``line/NN``: ``copy_of``) a
  pending or running run is using is skipped and the next request is taken; it is taken once
  that run ends. ``flow`` and a line, or two lines, run side by side. A copy is its folder with
  links resolved (``copy_key``); the claim stores it on the run (``copy_key`` column) for every
  worker until the run ends. A request whose meta names no copy is not held back: it fails on
  its own when it starts (``selfcheck_snapshot_missing``).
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
  remove one (its capture and its run folder) leaves ``cleanup_pending`` and the next maintenance
  pass retries.
- A run whose process tree is not proved gone keeps only its own execution slot (its
  reservation) as recovery_incomplete and is re-checked periodically by the reaper; it holds no
  Group lock.

Server functions for 1-C / 1-D (no HTTP route or screen here):
``card_key``, ``card_status``, ``cancel_waiting``, ``force_stop``.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.report.self_check import policy as policy
from flowgate.shared import locale as request_locale
from flowgate.delivery.report.self_check.queue_place import (  # noqa: F401 (re-exported)
    WAIT_LIMIT_ENV, LEASE_ENV, AUTOSTART_ENV, WAIT_LIMIT_DEFAULT, LEASE_DEFAULT, POLL_SEC, MAINTAIN_EVERY_SEC,
    SHARED_DIRS, META_FILE, TEST_DIR, FLOW_COPY, LINE_DIR, RUN_DIR, REQUEST_DIR, STATE_DIR, LIST_FILE,
    FILES_DIR, LEGACY_SNAPSHOT_DIR, COPY_LOCK_WAIT_SEC, RACY_NS, SUPERSEDED, WAIT_EXPIRED, SNAPSHOT_FAILED,
    SNAPSHOT_MISSING, CANCELLED_WAITING, FORCE_STOPPED, LINE_DISABLED, QueueError, _env_int, wait_limit_sec,
    wait_left_sec, lease_sec, worker_count, worker_pool_size, CopyPlace, copy_place, _copy_name, _attempt_line,
    _COPY_NAME, _meta_place, copy_key, _copy_locks, _copy_locks_guard, _copy_lock, _lock_handle, _now, _stamp,
    card_key, _target_card,
)
from flowgate.delivery.report.self_check.queue_snapshot import (  # noqa: F401 (re-exported)
    _inside, _sig, _is_junction, _put, _write_json, _read_json, _read_state, _shared_prefix, _under,
    _walk_ignored, _held, _Waiting, _waiting_captures, _copy_list, _remove_entry, _sync, _move_in,
    apply_snapshot, new_run_dir, _link_dir, remove_snapshot_dir, _write_meta, read_meta, snapshot_exists,
    cleanup_snapshot,
)
from flowgate.delivery.report.self_check.queue_control import (  # noqa: F401 (re-exported)
    _wake, wake, cancel_waiting, _forced, _forced_lock, forced_code, force_stop, FORCE_ENDED, force_end,
    _brief, card_status,
)

_log = logging.getLogger(__name__)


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


def _worktree_list(root: Path, state: dict | None) -> tuple[dict, dict]:
    """``(files, links)`` of the worktree as its copy takes them: tracked and untracked files
    that are not ignored, as they are on disk (a deleted file is not there); for a full copy
    (``state`` None) the ignored files too (``.env``, ...), else the ignored files the copy
    already holds while they are still there. Every dependency folder (``SHARED_DIRS``) is a link,
    whether Git ignores it or not and also when it appeared after the full copy (ignored folders
    are searched for them on every request); nothing inside one is a file of the copy."""
    files: dict[str, list] = {}
    links: dict[str, str] = {}

    def link(prefix: str) -> None:
        source = _inside(root, prefix)
        if prefix not in links and source.is_dir():
            links[prefix] = str(source.resolve())

    for rel in _git_list(root, "--cached", "--others", "--exclude-standard"):
        prefix = _shared_prefix(root, rel)
        if prefix is not None:
            link(prefix)
            continue
        sig = _sig(_inside(root, rel))
        if sig is not None:
            files[rel] = sig
    for rel in _git_list(root, "--others", "--ignored", "--exclude-standard", "--directory"):
        rel = rel.rstrip("/")
        source = _inside(root, rel)
        prefix = _shared_prefix(root, rel)
        if prefix is not None:
            link(prefix)
        elif source.is_dir() and not (source.is_symlink() or _is_junction(source)):
            _walk_ignored(root, rel, files if state is None else None, links)
        elif state is None and Path(rel).name != ".git":
            sig = _sig(source)
            if sig is not None:
                files[rel] = sig
    if state is not None:
        for rel in state["files"]:
            if rel not in files:
                sig = _sig(_inside(root, rel))
                if sig is not None:
                    files[rel] = sig
    outer: dict[str, str] = {}
    for rel in sorted(links):                       # a folder sorts before what lies in it
        if not _under(rel, outer):
            outer[rel] = links[rel]
    return {rel: sig for rel, sig in files.items() if not _under(rel, outer)}, outer


def take_snapshot(root: Path, run_id: str, place: CopyPlace) -> Path:
    """Capture the worktree as it is now for ``place``'s copy into ``{work}/test/req/<run_id>``:
    ``list.json`` (every file the copy must hold, with its signature, and the links) and
    ``files/`` (every file the copy on disk does not already hold as the worktree has it -- all of
    them when there is no copy yet). ``.git`` is not part of it. Returns the capture folder; on any
    failure the partial capture is removed and ``QueueError(selfcheck_snapshot_failed)`` is raised.
    The copy itself is changed only when the run starts (``apply_snapshot``)."""
    base = place.request_dir(run_id)
    try:
        base.parent.mkdir(parents=True, exist_ok=True)
        base.mkdir(exist_ok=False)
        stored = base / FILES_DIR
        stored.mkdir()
        with _copy_lock(place):
            taken = time.time_ns()
            state = _read_state(place)
            files, links = _worktree_list(root, state)
            for rel, sig in files.items():
                if state is None or not _held(place.tree, state, rel, sig):
                    _put(_inside(root, rel), _inside(stored, rel), sig)
            _write_json(base / LIST_FILE, {"copy": place.name, "full": state is None, "taken_ns": taken,
                                           "files": files, "links": links})
        return base
    except QueueError:
        remove_snapshot_dir(base)
        raise
    except Exception as exc:
        remove_snapshot_dir(base)
        raise QueueError(SNAPSHOT_FAILED, f"{type(exc).__name__}: {exc}"[:300]) from exc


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
    """Queue one request: capture the worktree for its test copy (``take_snapshot``), insert the ``queued`` row and cancel the card's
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
    base: Path | None = None
    env_keys: list[str] = []
    try:
        from flowgate.infra.process import command_limits
        if command_limits.limits(command_limits.SELFCHECK).concurrency == 0:
            # Concurrency 0 = the Self-check line is refused: fail now, never wait.
            raise QueueError(LINE_DISABLED, "selfcheck command line is refused (concurrency 0)")
        place = copy_place(target, root, before.get("branch"))
        base = place.request_dir(run_id)
        take_snapshot(root, run_id, place)
        # executable_target: the real file the executable path led to when resolve_command checked
        # it; the run starts only if the path still leads there (policy.confirm_target in execute).
        # executable_target_id: that file's (device, inode); the spawn runs that very file
        # (service._finish -> executor.ExecTarget), never what the path names by then.
        target_id = getattr(command, "target_id", None)
        _write_meta(base, {"path_value": path_value, "argv_prefix": list(command.argv_prefix),
                           "source_before": before, "worktree": str(root), "program": program,
                           "work": str(place.work), "copy": place.name,
                           "executable_target": getattr(command, "target", "") or None,
                           "executable_target_id": list(target_id) if target_id else None,
                           # the request's language, for what the server adds to the run's output
                           "locale": request_locale.current_locale()})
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
            relative_cwd, timeout, env_keys, run_id=run_id, snapshot_path=str(base) if base is not None else "", queue_key=key,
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


# ── workers ─────────────────────────────────────────────────────────────────

_stop = threading.Event()
_threads: list[threading.Thread] = []
_threads_lock = threading.Lock()
_last_maintain = [0.0]
_cleanup_pass = threading.Lock()        # the workers and the sweeper both call ``maintain``


def autostart_enabled() -> bool:
    """Whether the server's startup starts the queue workers: always, outside a test run."""
    from flowgate.shared import fixed_tuning
    return (fixed_tuning.override(AUTOSTART_ENV) or "1").strip().lower() not in ("0", "false", "no", "off")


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


_copy_places: dict[str, CopyPlace] = {}
_copy_places_guard = threading.Lock()
_COPY_PLACES_MAX = 4096


def copy_of(row: dict) -> str | None:
    """the test copy a queue run uses -- ``{work}/test/flow`` or ``{work}/test/line/NN``
    as its request recorded it (``meta.json``), as ``copy_key`` (links resolved) -- the
    key of "the same worktree" for the one-run-per-worktree rule (``db.claim_next_queued``, which
    stores the claimed run's key for every worker). None when the run has no readable request of
    the known shape (not a queue run, its capture is gone, its meta is malformed: it fails on its
    own when it starts); it never raises, so one request's files never stop a claim. A request's
    recorded copy never changes, so it is kept by its capture folder; the links are resolved on
    every call."""
    base = row.get("snapshot_path")
    if not base:
        return None
    try:
        with _copy_places_guard:
            place = _copy_places.get(base)
        if place is None:
            place = _meta_place(read_meta(row))
            with _copy_places_guard:
                if len(_copy_places) >= _COPY_PLACES_MAX:
                    _copy_places.clear()
                _copy_places[base] = place
        return copy_key(place)
    except QueueError:
        return None
    except Exception:  # noqa: BLE001 -- a claim never fails on one request's files
        _log.warning("selfcheck %s: reading its test copy failed", row.get("self_check_run_id"), exc_info=True)
        return None


def dispatch_once() -> bool:
    """Claim the next queued run this host has room for and drive it to its end (in this
    thread). False = nothing was claimed. a request whose worktree (its test copy) an
    active run is using is skipped for the next one (``copy_of``)."""
    from flowgate.infra.process import command_limits
    instance_id, node = _instance()
    line = command_limits.limits(command_limits.SELFCHECK)
    row = db_runs.claim_next_queued(instance_id, _stamp(lease_sec()), node, policy.host_capacity(),
                                    max_runs=line.concurrency, max_share=line.cpu, copy_of=copy_of)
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
    """Drive one claimed run in its test copy (its capture applied: ``apply_snapshot``) through
    ``tr_self_check_service._finish`` (the same spawn / wait / tree proof / terminal record as
    before, without any lock). The run executes
    on a thread named ``selfcheck-<run_id>`` -- the name the reaper reads as "its worker is
    alive" -- and this thread waits for it. The capture and the run folder are removed once the
    run has ended (the copy stays for the next request); an unsettled run keeps them (it may be
    queued again after recovery).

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
            # the request's capture goes into the worktree's test copy now; the run
            # executes there, with its own folder {work}/test/run/<run> for HOME, TMP and caches.
            tree = apply_snapshot(row, meta)
            cwd = policy.validate_cwd(tree, row["cwd_relative"])
            runtime = new_run_dir(row, meta)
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
                                  kwargs={"claim": claim, "lease_lost": keeper.lost, "locale": meta.get("locale")},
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
    if _cleanup_pass.acquire(blocking=False):       # else the other caller is deleting these folders now
        try:
            for row in db_runs.snapshot_cleanup_pending():
                if cleanup_snapshot(row):
                    out["cleaned"] += 1
        finally:
            _cleanup_pass.release()
    if out["released"]:
        wake()
    return out
