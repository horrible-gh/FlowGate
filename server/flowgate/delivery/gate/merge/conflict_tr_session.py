"""TR / Time Machine conflict sessions: opening one (with line-ending-only files separated),
settling, aborting and reviewing it.

Split out of ``conflict.py``. This module imports ``conflict``; ``conflict`` re-exports
these names lazily (module ``__getattr__``), so importing them from
``flowgate.delivery.gate.merge.conflict`` keeps working without an import cycle.
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.repository.git_integration import session_owner_type as _session_owner_type
from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC
from flowgate.delivery.gate.merge.commit import _acquire_group_lock, _release_group_lock
from flowgate.infra.git.credentials import GitServiceError
# ``document_write_ports`` comes through ``conflict`` (its one import of the port) so the
# delivery -> flow import count stays as it was.
from flowgate.delivery.gate.merge.conflict import _eol_normalized_merge, document_write_ports
from flowgate.delivery.gate.merge.conflict_files import CONFLICT_KINDS_KEY, _conflict_kinds
from flowgate.delivery.gate.merge.conflict_state import (
    GRAPH_ATTEMPT_ABORT_TRIGGER,
    GRAPH_TIME_MACHINE_KEY,
    TR_CONFLICT_REVIEW_OPEN,
    _abort_failed_error,
    _graph_merge_owned,
    _merge_head_observed,
    _tr_review_context,
)

# The logger of ``conflict.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.conflict")


def separate_eol_conflicts(root: Path, paths: list[str], session: Optional[dict]) -> dict:
    """Take line-ending noise out of an in-flight merge's conflicts.

    For each unmerged path whose stages differ in CRLF/LF, merge again on LF-normalised
    text. A path that then merges cleanly is an **EOL-only** conflict: it is written in its
    own line ending, staged, and reported under ``eol_only`` — nothing is left for a
    resolver to decide there, and handing it over would mean re-typing the whole file.
    A path that still conflicts gets the normalised merge's (smaller, real) conflict
    markers written in place of the whole-file one git produced, under ``renormalized``;
    it stays unmerged, so the ordinary resolve contract and its validation apply as-is.
    """
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.storage.safe_path import resolve_in_root

    with document_write_ports.write_paths([root / path for path in paths]):
        eol_only: list[str] = []
        renormalized: list[str] = []
        for path in paths:
            target = resolve_in_root(root, path)
            if target is None:
                continue
            result = _eol_normalized_merge(root, path, session)
            if result is None:
                continue
            conflicts, merged = result
            try:
                before = target.read_bytes()
            except OSError:
                before = b""
            if conflicts == 0:
                document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(merged))
                proc = _gs._run_git(["add", "--", path], cwd=root)
                if proc.returncode != 0:
                    _log.warning("eol-only conflict %s could not be staged: %s",
                                 path, _gs._last_line(proc.stderr))
                    document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(before))
                    continue
                eol_only.append(path)
            elif merged != before:
                document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(merged))
                renormalized.append(path)
        return {"eol_only": eol_only, "renormalized": renormalized}


def apply_eol_separation(merge_id: int, root: Path) -> dict:
    """``separate_eol_conflicts`` over a session's files, recorded on the session: an
    EOL-only file is marked resolved and listed in ``context["eol_only_paths"]`` so the
    screen, the AI mention and the reviewer can all say why it needs no resolution.
    Best-effort — a failure here leaves the ordinary git conflict exactly as it was."""
    from flowgate.delivery.gate.merge import review as _gs

    try:
        paths = [row["path"] for row in _gs.db_git.session_files(merge_id)]
        # read before separation stages the EOL-only files.
        kinds = _conflict_kinds(root, paths)
        outcome = separate_eol_conflicts(root, paths, _gs.db_git.get_session(merge_id))
        for path in outcome["eol_only"]:
            _gs.db_git.mark_file_resolved(merge_id, path)
        session = _gs.db_git.get_session(merge_id)
        context = _gs.db_git.session_context(session)
        context[CONFLICT_KINDS_KEY] = kinds
        context["eol_only_paths"] = outcome["eol_only"]
        context["eol_renormalized_paths"] = outcome["renormalized"]
        _gs.db_git.set_session_context(merge_id, context)
        return outcome
    except Exception:
        _log.warning("eol separation failed for merge %s", merge_id, exc_info=True)
        return {"eol_only": [], "renormalized": []}


def open_tr_conflict_session(
    cancel_session: dict,
    *,
    kind: str,
    group_id: str,
    ledger_row_id: int,
    doc_id: str,
    doc_code: str,
    target_sha: str,
    original_sha: Optional[str],
    subject: str,
    body: str,
    extra_context: Optional[dict] = None,
) -> Optional[dict]:
    """Keep a conflicted revert alive as a conflict session instead of destroying it.

    a Graph attempt's conflicted merge is kept the same way (``kind``
    ``graph_attempt_merge``); ``extra_context`` adds what names it (the attempt, its node and result).

    Returns ``{"merge_id": int, "files": [...]}``, or **None** when the conflict cannot be
    kept — git reports no unmerged path (so the revert failed for some other reason and
    there is nothing for anyone to edit), or the session row could not be written (a merge
    session is already open for this group; one open session per group is a DB0007 I3
    invariant and not one to bend). None means the caller falls back to the old destroy,
    which is the only safe default: an in-flight revert nobody can see, finish or abort is
    worse than no revert at all.

    The group goes to ``status='conflict'`` with this ``merge_id``, exactly as a finalize
    merge does, because that is what makes the existing screen open on it. The status it
    came from is stored so the abort can put it back — the group was mid-rewind, not
    mid-merge, and 'waiting' would be a lie about which button to press next.
    """
    from flowgate.delivery.gate.merge import review as _gs
    wt_path: Path = cancel_session["wt_path"]
    paths = _gs._unmerged_paths(wt_path)
    if not paths:
        return None
    state = _gs.db_git.get_state(group_id) or {}
    try:
        merge_id = _gs.db_git.create_session(
            group_id, paths, kind=kind,
            context={
                "review_state": TR_CONFLICT_REVIEW_OPEN,
                "ledger_row_id": int(ledger_row_id),
                "doc_id": doc_id,
                "doc_code": doc_code,
                "target_sha": target_sha,
                "original_sha": original_sha,
                "subject": subject,
                "body": body,
                "prev_status": state.get("status") or "none",
                "branch": state.get("branch"),
                **(extra_context or {}),
            },
        )
    except Exception:
        _log.warning(
            "tr conflict session could not be opened for %s; falling back to restore",
            group_id, exc_info=True,
        )
        return None
    if not (extra_context or {}).get(GRAPH_TIME_MACHINE_KEY):
        # a Time Machine conflict's worktree files are never written before the person resolves them
        # (the window shows their stages: _conflict_text), so no EOL re-merge is written into them either.
        apply_eol_separation(merge_id, wt_path)
    _gs._set_status(group_id, "conflict", merge_id=merge_id)
    return {"merge_id": int(merge_id), "files": paths}


def settle_time_machine_conflict(group_id: str, operation_id: str) -> Optional[dict]:
    """server start: a Time Machine conflict whose resolution was committed but whose session stayed open (the
    server stopped between the commit and the close) is closed now — the group status put back first, as
    ``commit_tr_conflict`` does. Returns the session's ``graph_time_machine`` context when it closed one, else None."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.flow.graph.time_machine import git_revert
    session = _gs.db_git.get_open_session_by_group(group_id)
    if not session or _gs.db_git.session_kind(session) not in _gs.db_git.TR_SESSION_KINDS:
        return None
    context = _gs.db_git.session_context(session)
    tm = context.get(GRAPH_TIME_MACHINE_KEY)
    if not isinstance(tm, dict) or tm.get("operation_id") != operation_id:
        return None
    merge_id = int(session["merge_id"])
    _session, _cfg, project_id, root = _gs._session_context(group_id, merge_id)
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict", no_wait=True)
    if lock is None:
        return None
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            return None
        if not git_revert.resolution_committed(root, operation_id, str(tm.get("commit_sha") or "")):
            return None
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)
    _gs.db_git.close_session(merge_id, "done")
    return tm


def _markers_left(merge_id: int, root: Path) -> list[str]:
    """The session's files that still hold conflict markers in ``root`` (a deleted file holds none)."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.storage.safe_path import resolve_in_root
    left = []
    for row in _gs.db_git.session_files(merge_id):
        target = resolve_in_root(root, row["path"])
        if target is None or not target.is_file():
            continue
        if _gs.has_conflict_markers(target.read_bytes().decode("utf-8", errors="replace")):
            left.append(row["path"])
    return left


def settle_committed_graph_merge(group_id: str) -> Optional[int]:
    """Close the group's open ``graph_attempt_merge`` session when its merge was committed outside the conflict
    screen (a chat resolved the files and its commit ended the merge), so the integration goes on at once instead of
    at the next sweep. Under the group's G nothing may be left of the merge: no ``MERGE_HEAD``, no unmerged path, the
    merged commit in ``HEAD`` and no conflict marker in the session's files. Anything else leaves the session as it
    is; this never aborts and never touches the worktree. Returns the closed session's id, else None."""
    from flowgate.delivery.gate.merge import review as _gs
    session = _gs.db_git.get_open_session_by_group(group_id)
    if not session or _gs.db_git.session_kind(session) != _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
        return None
    merge_id = int(session["merge_id"])
    _session, _cfg, project_id, root = _gs._session_context(group_id, merge_id)
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict")
    if lock is None:
        return None
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            return None
        context = _gs.db_git.session_context(fresh)
        merged = context.get("target_sha")
        if _merge_head_observed(root) is not False or _gs._unmerged_paths(root):
            return None
        if not merged or not _gs._is_ancestor(root, merged, "HEAD"):
            return None
        left = _markers_left(merge_id, root)
        if left:
            _log.warning("merge %s was committed with conflict markers in %s; its session stays open", merge_id, left)
            return None
        # as ``commit_tr_conflict``: closed under the same G, the close notice goes on once G is released.
        _gs.db_git.close_session(merge_id, "done")
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)
    return merge_id


def abort_tr_conflict(group_id: str, merge_id: int, *, no_wait: bool = False, keep_commits: bool = False) -> dict:
    """Give up on a TR conflict: restore the worktree, close the session, keep the row.

    The body is the old :func:`restore_after_failed_revert` — ``revert --quit`` then
    ``reset --hard HEAD``, and still never ``git clean`` (0382). The ledger row is left
    exactly as it was, because nothing about it changed: the commit it names is still live
    (a cancel that gave up) or still cancelled (a reapply that gave up).

    a ``graph_attempt_merge`` session is aborted under the group's G
    (:func:`_abort_graph_attempt_merge`; ``no_wait`` for the sweep). ``keep_commits``: see ``git_revert.abort_conflict``.
    """
    from flowgate.delivery.gate.merge import review as _gs
    session, _cfg, project_id, root = _gs._session_context(group_id, merge_id)
    kind = _gs.db_git.session_kind(session)
    if kind not in _gs.db_git.TR_SESSION_KINDS:
        raise GitServiceError(409, "invalid_state", "not a TR conflict session")
    if kind == _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
        return _abort_graph_attempt_merge(group_id, merge_id, project_id, root, no_wait=no_wait)
    context = _gs.db_git.session_context(session)
    if isinstance(context.get(GRAPH_TIME_MACHINE_KEY), dict):
        return _abort_time_machine_conflict(group_id, merge_id, project_id, root, context, no_wait=no_wait,
                                            keep_commits=keep_commits)
    _gs._run_git(["revert", "--quit"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    _gs._run_git(["reset", "--hard", "HEAD"], cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    _gs.db_git.close_session(merge_id, "aborted")
    _gs._set_status(group_id, context.get("prev_status") or "waiting")
    return {
        "ok": True,
        "result": {
            "status": "aborted", "kind": kind,
            "doc_id": context.get("doc_id"), "doc_code": context.get("doc_code"),
            "ledger_row_id": context.get("ledger_row_id"),
        },
    }


def _abort_time_machine_conflict(
    group_id: str, merge_id: int, project_id: str, root: Path, context: dict, *, no_wait: bool = False,
    keep_commits: bool = False,
) -> dict:
    """give up on a conflict the Graph Time Machine parked. Under the group's G its files go back exactly as
    the step found them — index and worktree of those paths only (``git_revert.abort_conflict``); never
    ``reset --hard``, never ``git clean``, uncommitted changes elsewhere untouched. The status is put back before the
    close, whose notice lets the operation compensate what it made and end ``blocked``."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.flow.graph.time_machine import git_revert
    time_machine = context.get(GRAPH_TIME_MACHINE_KEY) or {}
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict", no_wait=no_wait)
    if lock is None:
        raise GitServiceError(
            409, "git_busy", f"another git operation is in progress for '{project_id}'"
        )
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            raise GitServiceError(409, "invalid_state", f"merge session {merge_id} is no longer open")
        if not git_revert.abort_conflict(root, str(time_machine.get("operation_id") or ""), keep_commits=keep_commits):
            raise GitServiceError(500, "git_error", "the conflict state remains after the abort",
                                  details={"merge_id": merge_id})
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)
    _gs.db_git.close_session(merge_id, "aborted")
    return {
        "ok": True,
        "result": {
            "status": "aborted", "kind": _gs.db_git.session_kind(fresh),
            "doc_id": context.get("doc_id"), "doc_code": context.get("doc_code"),
            "ledger_row_id": context.get("ledger_row_id"),
            GRAPH_TIME_MACHINE_KEY: time_machine,
        },
    }


def _abort_graph_attempt_merge(
    group_id: str, merge_id: int, project_id: str, root: Path, *, no_wait: bool = False,
) -> dict:
    """give up on a Graph attempt's conflicted merge — a person's abort, the sweep's (TTL,
    orphan) and a Stop's alike. Under the group's G (the lock its resolution and commit take): the session must still
    be open and the merge in flight its own; ``merge --abort`` must succeed and leave no ``MERGE_HEAD`` and no
    unmerged path before the session closes. A refused lock or a failed abort raises and keeps the session open (the
    caller retries); a commit that won the lock closed the session first (409 ``invalid_state``) and its close
    finishes the integration. Never ``reset --hard`` and never ``git clean``."""
    from flowgate.delivery.gate.merge import review as _gs
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict", no_wait=no_wait)
    if lock is None:
        raise GitServiceError(
            409, "git_busy", f"another git operation is in progress for '{project_id}'"
        )
    try:
        context = _graph_merge_owned(group_id, merge_id, root)
        if _gs._rev_parse(root, "MERGE_HEAD") is not None:
            # task 3(b): audited on the session
            # (``ref_operations[].stderr_tail``) and, on failure, marked "Cleanup failed"
            # (``context.abort_failure``, trigger ``graph_attempt_abort``) — a person's
            # abort, the sweep's and a Stop's all come through here.
            proc = _gs._abort_merge(
                root, merge_id=merge_id, context=context, reason="graph_attempt_abort",
                timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
            if proc.returncode != 0:
                _gs._record_abort_failure(merge_id, GRAPH_ATTEMPT_ABORT_TRIGGER, proc)
                # The admin force cleanup covers finalize merge sessions only.
                raise _abort_failed_error(proc, merge_id, recovery=None)
        if _gs._rev_parse(root, "MERGE_HEAD") is not None or _gs._unmerged_paths(root):
            remains = subprocess.CompletedProcess(
                ["git", "merge", "--abort"], 0, "",
                "error: the merge state remains after the abort",
            )
            _gs._record_abort_failure(merge_id, GRAPH_ATTEMPT_ABORT_TRIGGER, remains)
            raise GitServiceError(500, "git_error", "the merge state remains after the abort",
                                  details={"reason": "the merge state remains after the abort",
                                           "merge_id": merge_id},
                                  params={"reason": "the merge state remains after the abort"})
        _gs.db_git.close_session(merge_id, "aborted")
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)
    return {
        "ok": True,
        "result": {
            "status": "aborted", "kind": _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE,
            "doc_id": context.get("doc_id"), "doc_code": context.get("doc_code"),
            "ledger_row_id": context.get("ledger_row_id"),
        },
    }


def tr_conflict_review(group_id: str, merge_id: int) -> dict:
    """GET …/review for a TR conflict: the common review screen's payload.

    Same shape as ``get_merge_review`` so one screen serves both. What a TR review does
    not have is said with the capability flags rather than with a different screen: no
    review conversation and no reject (there is no resolver baseline to re-run a revert
    from — the resolver itself is where a TR resolution is redone), only approve.

    task 4(c): opening (reading) the review is NOT activity;
    it never calls ``touch_session`` and leaves ``touched_at`` (the sweep TTL basis) as it is.
    """
    from flowgate.delivery.gate.merge import review as _gs
    session, context, _root = _tr_review_context(group_id, merge_id)
    return {
        "ok": True,
        "result": {
            "group_id": group_id,
            "merge_id": merge_id,
            "kind": _gs.db_git.session_kind(session),
            "review_state": _gs.REVIEW_STATE_PENDING,
            "review_fingerprint": context.get("review_fingerprint"),
            "instruction_generation": 0,
            "base_head": context.get("base_head"),
            "merge_head": None,
            "snapshot_tree": context.get("snapshot_tree"),
            "changes": context.get("changes") or [],
            "conflict_origins": [],
            "conflict_supersedes": [],
            "conversation": [],
            "held_test_operations": [],
            "pending_conversation": None,
            "resolver_provider": context.get("resolver_provider"),
            "auto_authority": False,
            "reconciliation_kind": None,
            "last_error": context.get("last_error"),
            "can_approve": True,
            "can_reject": False,
            "can_send": False,
            "owner_type": _session_owner_type(session),
            "tr_conflict": {
                "doc_id": context.get("doc_id"),
                "doc_code": context.get("doc_code"),
                "target_sha": (context.get("target_sha") or "")[:7] or None,
                "subject": context.get("subject"),
            },
        },
    }
