"""The commit of a resolved TR revert/reapply conflict (``commit_tr_conflict``): the human
commit press that lands the frozen, reviewed candidate under the Group lock.

Split out of ``conflict.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.conflict`` still exports them. This module must not import
``conflict`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC
from flowgate.delivery.gate.merge.commit_cancel import _acquire_group_lock, _release_group_lock
from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg
from flowgate.delivery.gate.merge.conflict_state import (
    GRAPH_TIME_MACHINE_KEY,
    TR_CONFLICT_REVIEW_RESOLVED,
    _freeze_tr_candidate,
    _graph_merge_owned,
    _live_tr_candidate_matches,
)

# The logger of ``conflict.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.conflict")


def commit_tr_conflict(
    group_id: str, merge_id: int, *, review_fingerprint: Optional[str] = None,
) -> dict:
    """Commit a resolved TR conflict — the second press, and the reason there is one.

    A merge conflict may finish itself: both sides were written by people, "keep both" is
    close to the whole question, and a person still presses [Merge] at the end. A revert is
    not symmetric. One side says "remove what this TR did" and the other is every change
    that landed on top of it, so a resolver in a hurry — or an AI that is confidently
    wrong — can hand back a file with no conflict markers in it that undid half the TR.
    Marker-free is not the same claim as correct. If ``resolve_conflicts`` committed on the
    AI's say-so, the strip would draw "cancelled" over a tree that is neither the old state
    nor the new one, and that is worse than the dead end this whole block replaces.

    So: the session parks at ``review_state='resolved'``, the person reads the diff, and
    this is what they press. Returns the new commit and the session context; the ledger
    writes are the caller's (tr_commit_service owns the ledger, this module owns git).

    The common review screen's [Approve] arrives here with the
    ``review_fingerprint`` it showed. Under the lock the fingerprint must still be the
    session's and the live tree must still be the frozen one; otherwise nothing is
    committed, the candidate is re-frozen and ``stale_review`` asks for a fresh look —
    the same contract ``approve_merge_review`` gives a merge. The legacy ``tr-commit``
    route passes no fingerprint and keeps its old behaviour.
    """
    from flowgate.delivery.gate.merge import review as _gs
    session, cfg, project_id, root = _gs._session_context(group_id, merge_id)
    kind = _gs.db_git.session_kind(session)
    if kind not in _gs.db_git.TR_SESSION_KINDS:
        raise GitServiceError(409, "invalid_state", "not a TR conflict session")
    context = _gs.db_git.session_context(session)
    if context.get("review_state") != TR_CONFLICT_REVIEW_RESOLVED:
        raise GitServiceError(
            409, "conflict_markers_remain", "resolve every file in this session first"
        )
    remaining = _gs.db_git.remaining_conflicts(merge_id)
    if remaining:
        raise GitServiceError(
            409, "conflict_markers_remain",
            f"{len(remaining)} file(s) still unresolved in this session",
        )
    # Asked of git, not just of our own bookkeeping: the resolve endpoint marks a row
    # resolved, and between then and now somebody could have touched the worktree.
    unmerged = _gs._unmerged_paths(root)
    if unmerged:
        raise GitServiceError(
            409, "conflict_markers_remain",
            f"git still reports {len(unmerged)} unmerged path(s)",
        )

    # D 3.10: the Group's G — another Group's work no longer blocks this commit.
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict")
    if lock is None:
        raise GitServiceError(
            409, "git_busy", f"another git operation is in progress for '{project_id}'"
        )
    graph_merge = kind == _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE
    # a conflict the Graph Time Machine parked (its context names the operation). Its resolution is
    # committed even when it keeps the tree (the commit is what tells the operation the files are settled), recorded
    # as the card's conflict resolution, and the operation goes on from the session's close notice.
    time_machine = context.get(GRAPH_TIME_MACHINE_KEY) if not graph_merge else None
    try:
        if graph_merge:
            # under G the session must still be open and its merge the one in flight — an abort (a
            # person's, the sweep's, a Stop's) that won the lock leaves nothing to commit on.
            _graph_merge_owned(group_id, merge_id, root)
            from flowgate.flow.card.merge import auto_resolve
            auto_resolve.before_commit(merge_id, root)
        if review_fingerprint is not None:
            fresh = _gs.db_git.session_context(_gs.db_git.get_session(merge_id))
            if not fresh.get("review_fingerprint"):
                fresh.update(_freeze_tr_candidate(root, fresh))
                _gs.db_git.set_session_context(merge_id, fresh)
            stale = review_fingerprint != fresh.get("review_fingerprint")
            if not stale and not _live_tr_candidate_matches(root, fresh):
                fresh.update(_freeze_tr_candidate(root, fresh))
                fresh["last_error"] = {"code": "identity_mismatch"}
                _gs.db_git.set_session_context(merge_id, fresh)
                stale = True
            if stale:
                raise GitServiceError(
                    409, "stale_review",
                    "the reviewed tree has changed since this fingerprint was shown",
                    {"review_fingerprint": fresh.get("review_fingerprint")},
                )
        # A resolution that keeps the tree exactly as HEAD has it — "take ours" on every
        # chunk, which is a perfectly reasonable answer and one an AI will sometimes give.
        # There is nothing to commit then, and an empty commit is noise in the history
        #. It is not a failure either: the outcome the person asked for is
        # already true of the tree, and the ledger records it the same way the cancel loop
        # records its own empty reverts.
        staged = _gs._run_git(
            ["diff", "--cached", "--quiet"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC,
        )
        # a merge is committed even when its tree is HEAD's — its commit is what records the attempt's
        # result as a parent on the group branch, and it ends the in-flight merge.
        empty = (staged.returncode == 0 and kind != _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE
                 and not time_machine)
        commit = None
        if time_machine:
            # only the parked paths are committed (a person's staged changes elsewhere stay staged), by the
            # Time Machine's own plumbing: no `git commit`, no `git revert --quit` (REVERT_HEAD is dropped there).
            from flowgate.flow.graph.time_machine import git_revert
            try:
                commit = git_revert.commit_resolution(
                    root, str(time_machine.get("operation_id") or ""), context.get("subject") or "",
                    context.get("body") or "", _author_env_from_cfg(cfg))
            except git_revert.GitReadError as exc:
                raise GitServiceError(409, "invalid_state", "the parked Time Machine conflict cannot be committed",
                                      diagnostic=str(exc)[:200])
            # a commit laid on a moved branch again keeps its kind: the operation records it with the others
            if not time_machine.get("move"):
                try:        # never blocks: the operation's next step records it again (the first record stays)
                    from flowgate.delivery.report.reflection import record as reflection
                    reflection.record_commit(
                        group_id=group_id, node_key=time_machine.get("node_key") or "", commit_sha=commit,
                        commit_kind="conflict_resolution", root=root, project_id=project_id,
                        attempt_id=time_machine.get("attempt_id"))
                except Exception:  # noqa: BLE001
                    _log.warning("reflection of the resolution %s not recorded yet", commit, exc_info=True)
        elif not empty:
            proc = _gs._run_git(
                [*_gs._GIT_IDENT, "commit", "-m", context.get("subject") or "", "-m", context.get("body") or ""],
                cwd=root, author_env=_author_env_from_cfg(cfg), timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
            if proc.returncode != 0:
                raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
            head = _gs._run_git(["rev-parse", "HEAD"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
            commit = (head.stdout or "").strip() or None
            if graph_merge and commit:
                # a card's conflict resolution commit gets its reflection before the session closes
                # (the close notice records the same commit as the card's merge; the first record stays).
                from flowgate.delivery.report.reflection import record as reflection
                reflection.record_commit(
                    group_id=group_id, node_key=context.get("node_key") or "", commit_sha=commit,
                    commit_kind="conflict_resolution", root=root, project_id=project_id,
                    doc_id=context.get("doc_id") or None, attempt_id=context.get("attempt_id"),
                    **(context.get("join_origin") or {}))      # a join card's: the line it merged and its last card
        if not time_machine:
            # Either way the revert is over; the sequencer state is what is left of it.
            _gs._run_git(["revert", "--quit"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
        if graph_merge:
            # closed under the same G as the commit, so no abort can come between them.
            _gs.db_git.close_session(merge_id, "done")
            _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)

    if time_machine:
        # the status first: the close notice goes on with the operation, whose Git session needs the group free.
        # A server stop between the commit and the close is settled at the start (settle_time_machine_conflict).
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
        _gs.db_git.close_session(merge_id, "done")
    elif not graph_merge:
        _gs.db_git.close_session(merge_id, "done")
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    return {
        "ok": True,
        "result": {
            "status": "empty" if empty else "committed", "kind": kind, "commit": commit,
            GRAPH_TIME_MACHINE_KEY: time_machine,
            # the common review vocabulary, next to the TR-specific status.
            "review_state": "completed",
            "doc_id": context.get("doc_id"), "doc_code": context.get("doc_code"),
            "ledger_row_id": context.get("ledger_row_id"),
            "target_sha": context.get("target_sha"),
            "original_sha": context.get("original_sha"),
            "commit_subject": context.get("subject"),
        },
    }
