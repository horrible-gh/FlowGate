"""Flow archive/restore: the archive mark and, for a Flow with a live Git worktree, its source folders.

Archive: in the Flow guard ``archive_eligibility`` is judged as before (a Flow with work in progress is refused). A Flow
without Git integration or without a live worktree changes only its mark. Any other Flow is marked and, in the same
transaction, gets an archive *transition* (``flow.archive.transition.<flow_id>``, op ``archive``); then, outside every
guard and transaction, the existing Git group archive preserve runs as an ``archive_preserve`` job
(``routes_git_archive._archive_group_git``: the branch head, the line branches and the uncommitted work of the Flow
worktree and of every line worktree pinned under ``refs/flowgate/archive/...``, the slot released -- the ``flow`` and
line worktrees, ``work`` and the branches --, then, still in the job and under its M, what is left of the Flow's folder
(``flow_folders.remove``)). The transition is settled by that job's outcome only:

- succeeded: the transition is dropped, the archive event goes out -- the Flow is archived;
- failed or cancelled: the mark is taken back (the Flow is not archived; nothing was deleted, since the slot is
  released only after every byte is pinned) -- unless the job had already written its archive record, which means
  work was moved into the archive refs; then the Flow stays in the transition and a new archive request resumes it;
- still waiting (a busy G or M, or recovery_required): the Flow stays in the transition -- marked, so nothing new
  starts in it, but reported ``archived: false`` with ``transition`` -- and the request answers the job's 409
  (``git_busy`` / ``recovery_required``, ``queued``) instead of success. The job ends later in the Runner and settles
  the transition through ``archive_publish.register_settled``; every request and read of the Flow settles it too.

Restore: a Flow with a Git archive record (and Git integration on) gets a restore transition the same way and the
existing restore job (``_restore_group_git_archive``: the branch, its line branches, the worktree and the line worktrees
that held work, the preserved changes applied); the mark is cleared only when that job succeeded. A Flow without a Git
archive record changes only its mark, as before.

Only one transition at a time: an archive request while a restore is under way (or the other way round) is refused
with 409 ``archive_in_progress``; a second request of the same kind drives the same job. Documents are never touched.

The folder cleanup of a Flow archived before its source was cleaned up (``archived_flow_folders.clean``) runs the same
preserve job in an archive transition marked ``cleanup``: the Flow stays archived throughout and whatever the job's
outcome (a failed preserve deletes nothing and takes no mark back).

The Group archive (``group_archive``) archives and restores each Flow of the Group through the same path
(``archive_member`` / ``restore_member``, with the Group request's permission check and, for an archive, the Group's
member record written in the transaction that marks the Flow). When it stops, ``take_back`` takes each of its Flows
back: an archive job still waiting is cancelled if it pinned nothing yet; otherwise its transition is marked ``undo``
(one that stopped after it pinned work is resumed): once its job succeeded, a restore transition (``undo``) begins at
once and its job runs right away, or, inside the lock context of the job that just ended (its settle hook in the
Runner), is queued for the Runner (``archive_publish.enqueue``) -- no later read or request of the Flow is needed. A
new archive request of the Flow itself drops ``undo``. Every archive or restore job that ended tells the Group archive
(``group_archive.member_settled``), which updates the record of the Group whose rollback or restore waited for it.
"""
from __future__ import annotations

import json
import logging
from typing import Callable, Optional

from flowgate.account.settings.repository import system_settings as db_settings
from flowgate.delivery.gate.decisions.publish import cleanup
from flowgate.delivery.gate.decisions import repository as decisions
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.document.repository import documents
from flowgate.workspace.project.repository import groups
from flowgate.workspace.document.core.roots.live import is_live_root
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.canvas import canvas_events, canvas as canvas_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import after_release, with_flow_guard, with_read_snapshot

_log = logging.getLogger(__name__)

ARCHIVE = "archive"
RESTORE = "restore"
_TRANSITION_PREFIX = "flow.archive.transition."


def archive_eligibility(flow_id: str) -> dict:
    run = run_store.current_run(flow_id)
    if run is None:
        # A Flow with historical runs is not a legacy Flow.
        completed = False
        if not run_store.list_runs(flow_id, 1, 0)[1]:
            roots = documents.get_documents_by_group_id(flow_id)
            completed = any(is_live_root(doc) and doc.get("doc_review_status") == "wf_done" for doc in roots)
        reason = cleanup.activity_blocker(flow_id, None)
    else:
        rows = decisions.decisions_of_run(flow_id, run["run_id"])
        from flowgate.delivery.gate.decisions import engine_access  # noqa: PLC0415 — it reads the canvas
        completed = bool(run_store.completed(run) and any(
            row["status"] == decisions.SUCCEEDED for row in engine_access.main_decisions(flow_id, rows)))
        if any(row["status"] in decisions.RESERVING for row in rows):
            return {"eligible": False, "reason": "gate_job_unfinished", "completed": completed}
        reason = cleanup.activity_blocker(flow_id, run["run_id"])
        if reason is None and run["status"] == run_store.RUNNING:
            reason = "work_unfinished"
    return {"eligible": reason is None, "reason": reason, "completed": completed}


# ── the transition (one archive or restore under way) ────────────────────────

def _key(flow_id: str) -> str:
    return f"{_TRANSITION_PREFIX}{flow_id}"


def _transition(flow_id: str) -> Optional[dict]:
    raw = db_settings.get_value(_key(flow_id))
    if not raw:
        return None
    try:
        marker = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(marker, dict) or marker.get("flow_id") != flow_id or marker.get("op") not in (ARCHIVE, RESTORE):
        return None
    return marker


def _save_transition(marker: dict, actor: Optional[str]) -> None:
    db_settings.set_value(_key(marker["flow_id"]), json.dumps(marker, ensure_ascii=False, separators=(",", ":")),
                          value_type="json", description="FlowGate Flow archive/restore in progress",
                          updated_by=actor)


def _jobs():
    from flowgate.delivery.gate.jobs import store as job_store
    from flowgate.delivery.gate.publish import archive as archive_publish
    from flowgate.infra.db import operation_job as job_db
    return job_store, archive_publish, job_db


def _kind(op: str) -> str:
    _store, archive_publish, _db = _jobs()
    return archive_publish.PRESERVE if op == ARCHIVE else archive_publish.RESTORE


def _all_statuses() -> tuple:
    _store, _publish, job_db = _jobs()
    return job_db.WAITING_STATUSES + job_db.EXECUTING_STATUSES + job_db.TERMINAL_STATUSES + ("recovery_required",)


def _begin(flow_id: str, op: str, actor: str, *, cleanup: bool = False, undo: bool = False) -> None:
    """In the Flow guard: the transition, written with the mark (or before the restore). The jobs of its kind that
    already ended are not its own; one still waiting is (the request joins it). ``cleanup`` is the archive preserve of
    a Flow that is already archived (``archived_flow_folders``): its mark is never taken back, whatever the outcome.
    ``undo`` is the restore that takes back an archive which outlived its Group archive: no request drives it, so
    ``_settle`` does."""
    _store, _publish, job_db = _jobs()
    prior = [row["job_id"] for row in job_db.jobs_of_group(flow_id, _kind(op), job_db.TERMINAL_STATUSES)]
    marker = {"flow_id": flow_id, "op": op, "actor": actor, "since": now_iso(), "prior": prior}
    if cleanup:
        marker["cleanup"] = True
    if undo:
        marker["undo"] = True
    _save_transition(marker, actor)


def _is_cleanup(marker: Optional[dict]) -> bool:
    """The transition is the folder cleanup of an already archived Flow (an archive op that keeps the mark)."""
    return bool(marker and marker.get("op") == ARCHIVE and marker.get("cleanup"))


def _outcome(flow_id: str, marker: dict) -> tuple[str, Optional[dict]]:
    """(``unregistered`` | ``pending`` | ``succeeded`` | ``failed``, the job) of the transition's own jobs."""
    _store, _publish, job_db = _jobs()
    prior = set(marker.get("prior") or ())
    rows = [row for row in job_db.jobs_of_group(flow_id, _kind(marker["op"]), _all_statuses())
            if row["job_id"] not in prior]
    if not rows:
        return "unregistered", None
    live = [row for row in rows if row.get("status") not in job_db.TERMINAL_STATUSES]
    if live:
        return "pending", live[-1]
    done = [row for row in rows if row.get("status") == "succeeded"]
    if done:
        return "succeeded", done[-1]
    return "failed", rows[-1]


def _archive_moved_work(flow_id: str) -> bool:
    """The preserve wrote its archive record: work may already live only in the archive refs."""
    record = _git_archive()._git_archive_record(flow_id)
    return record is not None and record.get("status") in _git_archive()._GIT_ARCHIVE_STATUSES


def _conclude(flow_id: str, seen: dict, state: str, job: Optional[dict]) -> Optional[dict]:
    """In the Flow guard: apply the ended transition ``seen``. Returns the transition still under way, if any."""
    marker = _transition(flow_id)
    if marker is None or (marker.get("op"), marker.get("since")) != (seen.get("op"), seen.get("since")):
        return marker                          # settled (or replaced) meanwhile
    group = canvas_service.load_flow(flow_id)
    actor = marker.get("actor") or (job or {}).get("requested_by") or ""
    if marker["op"] == ARCHIVE:
        cleanup = _is_cleanup(marker)          # an archived Flow's folder cleanup: the mark stays as it is
        if state == "succeeded":
            db_settings.delete(_key(flow_id))
            if marker.get("undo"):             # its Group archive stopped meanwhile: the Flow goes back
                _begin(flow_id, RESTORE, actor, undo=True)
                if not after_release(lambda: _undo_archive(flow_id, actor)):
                    _undo_archive(flow_id, actor)
                return _transition(flow_id)
            if group.get("archived_at") is not None and not cleanup:
                _publish(group, True, actor)
            return None
        if job is not None and _archive_moved_work(flow_id):
            error = job.get("last_error_code") or job.get("status")
            if marker.get("error") != error:
                marker = dict(marker, error=error)
                _save_transition(marker, actor)
            _log.warning("archive of %s stopped after its work was pinned (%s); a new archive request resumes it",
                         flow_id, error)
            return marker
        db_settings.delete(_key(flow_id))
        if not cleanup:
            groups.set_archive(flow_id, False, actor)
        return None
    db_settings.delete(_key(flow_id))
    if state == "succeeded" and groups.set_archive(flow_id, False, actor):
        _publish(group, False, actor)
    return None


def _settle(flow_id: str, *, fallback: Optional[str] = None, op: Optional[str] = None) -> Optional[dict]:
    """Outside every guard: apply the outcome of the transition's job once it ended. ``fallback`` (``succeeded`` /
    ``failed``) is the outcome of a request (of ``op``) that answered without a job of its own; it never applies to a
    transition of the other op (the ``undo`` restore its archive began). Returns the transition still under way (None
    when there is none)."""
    marker = _transition(flow_id)
    if marker is None:
        return None
    if op is not None and marker["op"] != op:
        fallback = None
    state, job = _outcome(flow_id, marker)
    if state == "unregistered" and fallback is None and marker["op"] == RESTORE and marker.get("undo"):
        _undo_archive(flow_id, marker.get("actor") or "")
        return _transition(flow_id)
    if state == "pending" or (state == "unregistered" and fallback is None):
        return marker
    if state == "unregistered":
        state = fallback
    return with_flow_guard(flow_id, lambda: _conclude(flow_id, marker, state, job))


def _on_job_settled(job: dict) -> None:
    """``archive_publish`` hook: an archive job ended in the Runner (or in a request)."""
    op = {"archive_preserve": ARCHIVE, "archive_restore": RESTORE}.get(job.get("kind") or "")
    flow_id = job.get("group_id")
    if op is None or not flow_id:
        return
    marker = _transition(flow_id)
    if marker is not None and marker["op"] == op and job.get("job_id") not in (marker.get("prior") or ()):
        _settle(flow_id)
    _tell_group(flow_id)


def _tell_group(flow_id: str) -> None:
    from flowgate.flow.graph.canvas import group_archive
    try:
        group_archive.member_settled(flow_id)
    except Exception:  # noqa: BLE001 -- the Group's record is judged again by its next request
        _log.warning("group archive record of %s could not be updated", flow_id, exc_info=True)


def _install() -> None:
    _store, archive_publish, _db = _jobs()
    archive_publish.register_settled("flow_archive", _on_job_settled)


def _transition_view(flow_id: str, marker: Optional[dict]) -> Optional[dict]:
    if marker is None:
        return None
    _state, job = _outcome(flow_id, marker)
    return {"op": marker["op"], "since": marker.get("since"), "actor": marker.get("actor"),
            "job_id": (job or {}).get("job_id"), "job_status": (job or {}).get("status"),
            "error": (job or {}).get("last_error_code") or marker.get("error")}


def _in_progress(flow_id: str, marker: dict) -> GraphApiError:
    return GraphApiError(409, "archive_in_progress",
                         {"flow_id": flow_id, "transition": _transition_view(flow_id, marker)})


# ── state ────────────────────────────────────────────────────────────────────

def _view(group: dict) -> dict:
    marker = _transition(group["group_id"])
    # An archive under way is not an archive yet (its preserve has not finished); the folder cleanup of an archived
    # Flow is (it stays archived throughout).
    archived = (group.get("archived_at") is not None
                and not (marker and marker["op"] == ARCHIVE and not _is_cleanup(marker)))
    eligibility = archive_eligibility(group["group_id"])
    if marker is not None:
        eligibility.update(eligible=False, reason="archive_in_progress")
    elif archived:
        eligibility.update(eligible=False, reason="already_archived")
    return {"archived": archived, "archived_at": group.get("archived_at") if archived else None,
            "archived_by": group.get("archived_by") if archived else None,
            "transition": _transition_view(group["group_id"], marker), **eligibility}


def _settle_quietly(flow_id: str) -> None:
    try:
        _settle(flow_id)
    except Exception:  # noqa: BLE001 -- a read answers the stored state; the next request settles again
        _log.warning("archive transition of %s could not be settled", flow_id, exc_info=True)


def read(flow_id: str, actor: str, authorize) -> dict:
    _settle_quietly(flow_id)

    def body():
        group = canvas_service.load_flow(flow_id)
        authorize(actor, group, "read")
        return _view(group)
    return with_read_snapshot(body)


# ── the Flow's source (outside every guard) ─────────────────────────────────

def _git():
    from flowgate.delivery.gate.merge import review as git_service
    return git_service


def _git_archive():
    from flowgate.workspace.document.inbox import routes_git_archive
    return routes_git_archive


def _source_branch(group: dict) -> Optional[str]:
    """The Flow branch whose live worktree the archive preserves; None without Git integration or a live worktree
    (the archive then changes only the mark)."""
    git_service = _git()
    root, _reason = git_service.effective_src_root_ex(group.get("project_id"), group["group_id"])
    if root is None:
        return None
    state = git_service.db_git.get_state(group["group_id"]) or {}
    return (state.get("branch") or "").strip() or None


def _git_record(group: dict) -> Optional[dict]:
    """The Flow's Git group archive record (its project still has Git integration), else None."""
    cfg = _git().db_git.get_config(group.get("project_id") or "")
    if cfg is None or not cfg.get("enabled"):
        return None
    archive = _git_archive()
    record = archive._git_archive_record(group["group_id"])
    return record if record is not None and record.get("status") in archive._GIT_ARCHIVE_STATUSES else None


def _drive(flow_id: str, op: str, actor: str) -> None:
    """Run (or join) the transition's job once here; then settle. A job left waiting answers its 409 with
    ``queued`` and the transition stays; a refusal settles the transition as failed and is raised."""
    from flowgate.infra.git.credentials import GitServiceError
    _install()
    try:
        if op == ARCHIVE:
            _git_archive()._archive_group_git(flow_id, actor_user_id=actor, require_finalize_choice=False,
                                              flow_folders=True)
        else:
            _git_archive()._restore_group_git_archive(flow_id, actor)
    except GitServiceError as exc:
        if (exc.details or {}).get("queued"):
            marker = _settle(flow_id)
            if marker is not None:
                raise GraphApiError(exc.status, exc.code, {"flow_id": flow_id, **(exc.details or {}),
                                                           "transition": _transition_view(flow_id, marker)}) from exc
            return                             # it ended meanwhile
        _settle(flow_id, fallback="failed", op=op)
        raise GraphApiError(exc.status, exc.code, {"flow_id": flow_id, **(exc.details or {})}) from exc
    _settle(flow_id, fallback="succeeded", op=op)   # normally the job's hook already did


def _sweep(flow_id: str, project_id: str, branch: str) -> None:
    """An archived Flow asked to archive again: what is still left of its folder goes now, under M (409 ``git_busy``
    when M is held elsewhere, so the answer never claims a clean folder it did not get)."""
    from flowgate.infra.git.locks import manager as locks
    from flowgate.delivery.gate.merge import flow_folders
    git_service = _git()
    project_name = git_service._project_name(project_id)
    base_root = git_service._base_root_of(project_id)
    if not project_name or not flow_folders.leftovers(project_name, branch, base_root):
        return
    ctx = locks.new_context("req")
    held = locks.acquire("M", project_id, holder_kind="worktree_cleanup", ctx=ctx)
    if not held.ok:
        raise GraphApiError(409, "git_busy", {"flow_id": flow_id, **locks.outcome_details(held)})
    try:
        flow_folders.remove(project_name, branch, base_root)
    finally:
        locks.release(ctx, held.lock_key)


# ── archive / restore ────────────────────────────────────────────────────────

def _publish(group: dict, archived: bool, actor: str) -> None:
    canvas_events.publish_archive_changed(project_id=group["project_id"], flow_id=group["group_id"],
                                          archived=archived, actor_user_id=actor)


def _current_view(flow_id: str) -> dict:
    return with_read_snapshot(lambda: _view(canvas_service.load_flow(flow_id)))


def _mark(flow_id: str, actor: str, authorize, *, member: bool = False,
          on_marked: Optional[Callable[[], None]] = None) -> dict:
    """In the Flow guard: what an archive request does. ``member`` is one Flow of a Group archive: a Flow archived on
    its own already is left as it is (``separate``) and an archive or restore under way is refused, never joined.
    ``on_marked`` runs in this transaction once this request marked the Flow (the Group's member record): when it
    raises, nothing is marked."""
    group = canvas_service.load_flow(flow_id)
    authorize(actor, group, "write")
    marker = _transition(flow_id)
    if marker is not None:
        if member and _is_cleanup(marker):
            return {"separate": True}
        if marker["op"] != ARCHIVE or member:
            raise _in_progress(flow_id, marker)
        if marker.get("undo"):                 # asked for again: this archive is wanted after all
            _save_transition({key: value for key, value in marker.items() if key != "undo"}, actor)
        return {"drive": True}                 # the archive under way: its job is driven on
    if group.get("archived_at") is not None:
        if member:
            return {"separate": True}
        record = _git_record(group)
        if record is not None and record.get("status") == "archived" and record.get("branch"):
            return {"sweep": (group["project_id"], record["branch"])}
        return {}
    eligibility = archive_eligibility(flow_id)
    if not eligibility["eligible"]:
        raise GraphApiError(409, eligibility["reason"], {"flow_id": flow_id})
    branch = _source_branch(group)
    if not groups.set_archive(flow_id, True, actor):
        return {"separate": True} if member else {}
    if on_marked is not None:
        on_marked()
    if branch is None:
        _publish(group, True, actor)
        return {}
    _begin(flow_id, ARCHIVE, actor)
    return {"drive": True}


def _archive(flow_id: str, actor: str, authorize) -> dict:
    _settle(flow_id)
    plan = with_flow_guard(flow_id, lambda: _mark(flow_id, actor, authorize))
    if plan.get("drive"):
        _drive(flow_id, ARCHIVE, actor)
    elif plan.get("sweep"):
        _sweep(flow_id, *plan["sweep"])
    return _current_view(flow_id)


def _restore(flow_id: str, actor: str, authorize) -> dict:
    _settle(flow_id)

    def check():
        group = canvas_service.load_flow(flow_id)
        authorize(actor, group, "write")
        marker = _transition(flow_id)
        if marker is not None:
            if marker["op"] != RESTORE:
                raise _in_progress(flow_id, marker)
            return {"drive": True}
        if group.get("archived_at") is None:
            return {}
        if _git_record(group) is None:
            if groups.set_archive(flow_id, False, actor):
                _publish(group, False, actor)
            return {}
        _begin(flow_id, RESTORE, actor)
        return {"drive": True}

    plan = with_flow_guard(flow_id, check)
    if plan.get("drive"):
        _drive(flow_id, RESTORE, actor)
    return _current_view(flow_id)


def change(flow_id: str, actor: str, archived: bool, authorize) -> dict:
    # Check access before taking a guard, then again against the row read under it.
    authorize(actor, canvas_service.load_flow(flow_id), "write")
    return _archive(flow_id, actor, authorize) if archived else _restore(flow_id, actor, authorize)


# ── one Flow of a Group archive (``group_archive``) ─────────────────────────

def archive_member(flow_id: str, actor: str, authorize, on_marked: Callable[[], None]) -> bool:
    """Archive one Flow of a Group as the Flow archive does. True when this call archived it (``on_marked`` ran in the
    transaction that marked it), False when it was archived on its own already. Raises as the Flow archive does: a
    refusal, or a preserve left waiting (``queued``)."""
    _settle(flow_id)
    plan = with_flow_guard(flow_id, lambda: _mark(flow_id, actor, authorize, member=True, on_marked=on_marked))
    if plan.get("separate"):
        return False
    if plan.get("drive"):
        _drive(flow_id, ARCHIVE, actor)
    return True


def resume_member(flow_id: str, actor: str, authorize, on_marked: Callable[[], None]) -> None:
    """A member of a Group archive whose request stopped, taken over: its archive is completed -- the archive under way
    driven on, or, when a failed preserve took its mark back, the Flow archived again. Raises as ``archive_member``."""
    _settle(flow_id)
    marker = _transition(flow_id)
    if marker is not None and not _is_cleanup(marker):
        if marker["op"] != ARCHIVE:
            raise _in_progress(flow_id, marker)
        authorize(actor, canvas_service.load_flow(flow_id), "write")
        _drive(flow_id, ARCHIVE, actor)
    elif not groups.is_archived(flow_id):
        archive_member(flow_id, actor, authorize, on_marked)


def restore_member(flow_id: str, actor: str, authorize) -> dict:
    """Restore one Flow of a Group as the Flow restore does; returns its view. Raises as the Flow restore does."""
    return _restore(flow_id, actor, authorize)


def _enqueue_restore(flow_id: str, actor: str) -> None:
    """The restore job of the transition, left to the Runner (woken now): this thread runs inside the lock context of
    the job that just ended, where no job of its own can run."""
    _store, archive_publish, _db = _jobs()
    group = groups.get_by_id(flow_id) or {}
    try:
        archive_publish.enqueue(archive_publish.RESTORE, group.get("project_id") or "", flow_id,
                                {"actor_user_id": actor})
    except Exception:  # noqa: BLE001 -- the transition stays unregistered: the next settle queues it again
        _log.warning("undo restore of %s could not be queued", flow_id, exc_info=True)


def _undo_archive(flow_id: str, actor: str) -> None:
    """Outside every guard: drive the ``undo`` restore of a Flow whose archive succeeded after its Group archive was
    taken back -- here, or, inside a job's lock context (the settle hook of the job that just ended), by the Runner."""
    from flowgate.infra.git.locks import manager as locks
    if locks.current_context() is not None:
        _enqueue_restore(flow_id, actor)
        return
    try:
        _drive(flow_id, RESTORE, actor)
    except GraphApiError as exc:
        if not exc.params.get("queued"):       # a waiting restore ends in the Runner
            _log.warning("archive of %s outlived its Group archive and was not taken back (%s)", flow_id, exc.code)
    except Exception:  # noqa: BLE001 -- the job that ended is settled; the Flow stays archived and says so
        _log.warning("archive of %s outlived its Group archive and was not taken back", flow_id, exc_info=True)


def _mark_undo(flow_id: str, seen: dict, actor: str) -> bool:
    """In the Flow guard: the archive transition ``seen``, if still under way, restores the Flow once it succeeded.
    False when it ended (or was replaced) meanwhile."""
    marker = _transition(flow_id)
    if marker is None or (marker.get("op"), marker.get("since")) != (seen.get("op"), seen.get("since")):
        return False
    if not marker.get("undo"):
        _save_transition(dict(marker, undo=True), actor)
    return True


def member_state(flow_id: str) -> str:
    """``archive_pending`` / ``restore_pending`` (a transition under way), ``archived`` or ``not_archived``."""
    marker = _transition(flow_id)
    if marker is not None and not _is_cleanup(marker):
        return "archive_pending" if marker["op"] == ARCHIVE else "restore_pending"
    return "archived" if groups.is_archived(flow_id) else "not_archived"


def take_back(flow_id: str, actor: str, authorize) -> tuple[str, Optional[str]]:
    """Take back one Flow a stopped Group archive archived (or began to). (outcome, reason): ``restored`` /
    ``not_archived`` -- it went back; ``archive_pending`` / ``restore_pending`` -- a job of it still runs, and the
    Runner takes it back when the job ends; ``archived`` -- refused (``reason``): a new Group request takes it back.

    An archive job that pinned nothing yet is cancelled (the mark goes back with it); a transition whose job was never
    registered settles as failed. Any other archive under way is marked ``undo``, and one that stopped after it pinned
    work is resumed, so the ``undo`` restore follows. Each step is judged again on what is stored, so a job that ended
    meanwhile is restored here."""
    from flowgate.delivery.gate.jobs import store as job_store
    restored = False
    for _attempt in range(4):
        _settle_quietly(flow_id)
        marker = _transition(flow_id)
        if marker is None:
            if not groups.is_archived(flow_id):
                return ("restored" if restored else "not_archived"), None
            try:
                _restore(flow_id, actor, authorize)
            except GraphApiError as exc:
                return member_state(flow_id), exc.code
            restored = True
            continue
        if _is_cleanup(marker):
            return "archived", "archive_in_progress"
        if marker["op"] == RESTORE:            # an undo restore queued for the Runner, or a member's restore: joined
            try:
                _drive(flow_id, RESTORE, actor)
            except GraphApiError as exc:
                return member_state(flow_id), (None if exc.params.get("queued") else exc.code)
            restored = True
            continue
        state, job = _outcome(flow_id, marker)
        if state == "unregistered":
            _settle(flow_id, fallback="failed")
            continue
        if (state == "pending" and job is not None and not _archive_moved_work(flow_id)
                and job_store.request_cancel(job["job_id"], by=actor) == job_store.CANCELLED):
            continue                           # settled as cancelled at the next step: the mark goes back
        if not with_flow_guard(flow_id, lambda: _mark_undo(flow_id, marker, actor)):
            continue                           # its job ended meanwhile
        if state == "pending":
            return "archive_pending", None
        try:
            _drive(flow_id, ARCHIVE, actor)    # resumed; once it succeeded the undo restore runs
        except GraphApiError as exc:
            if not exc.params.get("queued"):
                return member_state(flow_id), exc.code
        restored = True
    return member_state(flow_id), None


try:
    _install()
except Exception:  # noqa: BLE001 -- every request installs it again (``_drive``) and every read settles lazily
    _log.warning("flow archive settle hook not installed at import", exc_info=True)
