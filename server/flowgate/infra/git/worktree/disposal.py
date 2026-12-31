"""Group slot disposal: line slots, the flow work folder and the group worktree.

Moved out of ``service`` unchanged; ``service`` imports these names back, so
``from flowgate.infra.git.worktree.service import _cleanup_group_slot`` keeps working.
"""
from __future__ import annotations

import logging
import os
import shutil
import stat
import sys
from pathlib import Path
from typing import Optional

from flowgate.infra.storage.attempt_dirs import holds_attempts
from flowgate.infra.storage.paths import get_storage_root
from flowgate.infra.storage.readonly_dirs import allow_owner_in_tree

from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.worktree.branch_names import line_branch_no, line_branch_pattern

# Kept under the name of the module these functions came from.
_log = logging.getLogger("flowgate.infra.git.worktree.service")

# `worktree remove` recursively deletes a FULL source checkout
# (measured: 864 files / 112 MB) and the storage root is routinely an SMB share,
# where every unlink is a round trip. Under the 30 s local budget the subprocess
# was killed MID-DELETE, leaving a half-erased tree whose `.git` file was already
# gone — the state that then failed every retry forever. Deletion gets its own,
# far larger budget; it is a local filesystem walk, not a network call.
GIT_WORKTREE_RM_TIMEOUT_SEC = 300


def _force_rmtree(path: Path) -> bool:
    """Delete a directory tree that git could not, best-effort. True when gone.

    Used for paths git does not own (orphan slots, the Flow's work folder). Read-only
    files are a normal Windows leftover — clear the attribute and retry rather than
    aborting the whole sweep on one file, which is exactly how the corpse trees were
    born. Elsewhere the directories decide (those of a Go module cache are read-only):
    when something is left, the owner gets access to every directory of the tree and the
    delete runs once more. A tree that stays keeps the access it had."""

    def _retry(func, target, _exc):
        if os.name != "nt":
            _log.debug("rmtree could not remove %s: %s", target, _exc)
            return
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except Exception:
            _log.debug("rmtree could not remove %s", target, exc_info=True)

    def _delete() -> bool:
        try:
            # `onerror` is deprecated since 3.12 in favour of `onexc`; the runtime is
            # already on 3.14, so prefer the supported hook and keep the old one as a
            # fallback rather than letting a removed kwarg fail the whole teardown.
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=_retry)
            else:
                shutil.rmtree(path, onerror=_retry)
        except Exception:
            _log.warning("rmtree failed for %s", path, exc_info=True)
        return not path.exists()

    return _delete() or (allow_owner_in_tree(path) and _delete())


def _is_group_disposed(group_id: str) -> bool:
    """Whether the group has been disposed (terminal DC discard). Lazy import to
    avoid a process_service ↔ git_service import cycle; fail-closed on error so a
    lookup failure never force-deletes a live group's branch."""
    try:
        from flowgate.workspace.document.workflow import process as process_service
        return bool(process_service.is_group_disposed(group_id))
    except Exception:
        return False


# ``context.abort_failure.trigger`` when a disposed group's
# merge could not be aborted.
DISPOSED_GROUP_ABORT_TRIGGER = "disposed_group_abort"


def _abort_disposed_merge_session(project_id: str, group_id: str, base_root: Path) -> None:
    """Abort an in-progress merge for a disposed group and release its merge lock.

    A group discarded mid-conflict still owns an open git_merge_session and holds
    the project lock as ``merge:{merge_id}``. Abort the merge (clears the base
    checkout's MERGE_HEAD/index), close the session, and release that lock so slot
    teardown can proceed. Best-effort; idempotent (no open session → no-op)."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.finalize.target import release_workspace, resolve_session_target
    try:
        session = _gs.db_git.get_open_session_by_group(group_id)
        if session is None:
            return
        # the merge lives in the attempt's pinned target root — the
        # managed workspace for a non-base target, never the base checkout then.
        target = (
            resolve_session_target(session)
            if _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_MERGE else None
        )
        root = target.root if target is not None and target.root is not None else base_root
        merge_id = session.get("merge_id")
        if root.exists() and _gs._merge_in_progress(root):
            # The abort is audited on the session; a
            # failed abort never closes the DB session over a workspace that is still
            # merging — it stays open, marked as a cleanup failure with git's reason, for a person.
            proc = _gs._abort_merge(
                root, merge_id=int(merge_id) if merge_id is not None else None,
                reason="disposed_group_abort",
            )
            if proc.returncode != 0:
                if merge_id is not None:
                    _gs._record_abort_failure(int(merge_id), DISPOSED_GROUP_ABORT_TRIGGER, proc)
                _log.warning(
                    "disposed group %s: merge --abort failed (%s) — session %s left open",
                    group_id, proc.reason, merge_id,
                )
                return
        if merge_id is not None:
            _gs.db_git.close_session(int(merge_id), "aborted")
        if target is not None:
            release_workspace(target)
    except Exception:
        _log.warning("disposed merge-session abort failed for %s", group_id, exc_info=True)


def _cleanup_line_slots(base_root: Path, project_name: str, branch: str, *, force: bool) -> None:
    """Inside the slot cleanup (its lock held), before the Flow branch goes: every line worktree of the Flow
    (``src_root(project, line_branch_name(branch, N))``) is removed with ``--force`` as the group worktree is, and its
    branch deleted as the group branch would be -- always when ``force`` (a disposed or no-work group), otherwise only
    when the Flow branch or the base checkout's HEAD holds it. An unmerged line branch of a merged group is kept: it is
    the independent branch the Flow left (requirement 3.6) and the branch merge can still take it. Never raises."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        listed = _gs._run_git(["for-each-ref", "--format=%(refname:short) %(objectname)",
                               line_branch_pattern(branch)], cwd=base_root)
        if listed.returncode != 0:
            return
        for text in (listed.stdout or "").splitlines():
            name, _sep, tip = text.strip().partition(" ")
            if not tip or line_branch_no(branch, name) is None:
                continue
            line_root = _gs.src_root(project_name, name)
            if line_root.exists():
                proc = _gs._run_git(["worktree", "remove", "--force", str(line_root)],
                                    cwd=base_root, timeout=GIT_WORKTREE_RM_TIMEOUT_SEC)
                if proc.returncode != 0 or line_root.exists():
                    _log.warning("line worktree remove failed for %s: %s", name, _gs._last_line(proc.stderr))
                    continue
            else:
                _gs._run_git(["worktree", "prune"], cwd=base_root)
            contained = any(_gs._is_ancestor(base_root, tip, ref) is True for ref in (f"refs/heads/{branch}", "HEAD"))
            if force or contained:
                _gs._run_git(["update-ref", "-d", f"refs/heads/{name}", tip], cwd=base_root)
    except Exception:
        _log.warning("line slot cleanup failed for %s", branch, exc_info=True)


def _on_disk(path: Path, *, keep_name: bool = False) -> Path:
    """``path`` made absolute with every symlink resolved; with ``keep_name`` every one but its last component (a
    ``work`` that is itself a symlink is unlinked, never followed, so only the folders above it decide where it is)."""
    path = Path(os.path.normpath(Path(path).absolute()))
    if keep_name and path != Path(path.anchor):
        return Path(os.path.realpath(path.parent)) / path.name
    return Path(os.path.realpath(path))


def flow_work_collision(work: Path, worktree: Path, base_root: Optional[Path]) -> Optional[Path]:
    """The kept path that deleting ``work`` would take in whole or in part; None when there is none. Never raises.

    The storage root, the Flow's worktree and the base checkout may not be ``work`` or lie inside it, and ``work`` may
    not lie inside the worktree or the base checkout. Nor may it be, or lie inside, an attempt folder
    (``attempt_dirs.holds_attempts``); a folder above a Flow's ``attempts`` also holds its worktree, so it is
    covered already. Both sides are compared as spelled and where they are on disk,
    so a symlink on the way (say ``work``'s parent pointing at the base checkout's parent) cannot hide a kept path.
    A filesystem root, or a path that cannot be resolved, counts as a collision."""
    try:
        def forms(path: Path) -> set:
            return {Path(os.path.normpath(Path(path).absolute())), _on_disk(path)}

        inner = [worktree] + ([base_root] if base_root else [])
        for spot in {Path(os.path.normpath(Path(work).absolute())), _on_disk(work, keep_name=True)}:
            if spot == Path(spot.anchor) or holds_attempts(spot):
                return spot
            for kept in [get_storage_root()] + inner:
                for k in forms(kept):
                    if spot == k or spot in k.parents:
                        return k
            for kept in inner:
                for k in forms(kept):
                    if k in spot.parents:
                        return k
        return None
    except Exception:
        _log.warning("flow work folder %s could not be checked", work, exc_info=True)
        return Path(work)


_OTHER_FLOW = "~other"


def _flow_work_shared(template: str, project_name: str, module: str, number: str, work: Path) -> bool:
    """True when the ``flow_work_dir`` value can give another Flow the folder ``work``, or one that holds it or lies
    inside it. A Flow is its project, module and number (numbers are counted per project and module), so each of the
    three is changed in turn; deleting a folder another Flow also gets would take that Flow's copies with it."""
    from flowgate.infra.storage.paths import expand_flow_work_dir
    own = Path(os.path.normpath(work))
    for other in ((project_name + _OTHER_FLOW, module, number), (project_name, module + _OTHER_FLOW, number),
                  (project_name, module, number + _OTHER_FLOW)):
        theirs = Path(os.path.normpath(expand_flow_work_dir(template, *other)))
        if theirs == own or theirs in own.parents or own in theirs.parents:
            return True
    return False


def flow_work_target(project_name: str, branch: str, base_root: Optional[Path] = None) -> Optional[Path]:
    """The ``work`` folder the Flow of ``branch`` leaves behind, when the slot cleanup may delete it; else None.

    The folder is the one ``paths.flow_work_dir`` computes (the system setting ``flow_work_dir``, so a moved
    ``work`` is deleted where it was moved to). None for a branch that is not a Flow or line branch, for a
    relative path, for a value that does not give each Flow a folder of its own (``_flow_work_shared``: a path
    without the variables that tell the Flow's project, module and number apart), and for a folder that would take
    the storage root, the base checkout or the Flow's worktree with it (``flow_work_collision``). Never raises."""
    from flowgate.infra.storage.paths import expand_flow_work_dir, flow_of_branch, flow_work_dir, flow_work_dir_template
    from flowgate.infra.storage.paths import src_root
    try:
        flow = flow_of_branch(branch)
        work = flow_work_dir(project_name, branch)
        if flow is None or work is None or not work.is_absolute():
            return None
        template = flow_work_dir_template()
        if expand_flow_work_dir(template, project_name, *flow) != work:
            return None  # the setting changed between the two reads: decide on the next cleanup
        work = Path(os.path.normpath(work))
        if _flow_work_shared(template, project_name, *flow, work):
            _log.warning("flow work folder %s is not the Flow's own (shared with other Flows) -- not deleted", work)
            return None
        kept = flow_work_collision(work, src_root(project_name, branch), base_root)
        if kept is not None:
            _log.warning("flow work folder %s would take %s -- not deleted", work, kept)
            return None
        return work
    except Exception:
        _log.warning("flow work folder of %s could not be resolved", branch, exc_info=True)
        return None

def _cleanup_flow_work(project_name: str, branch: str, base_root: Path) -> None:
    """Inside the slot cleanup, with the Flow's worktree gone: delete the Flow's ``work`` folder (self-check
    copies and run folders, see ``flow_work_target``). Best-effort: a folder that cannot be deleted is logged
    and does not hold the slot teardown back -- it holds only copies of the worktree. Never raises."""
    work = flow_work_target(project_name, branch, base_root)
    if work is None or not os.path.lexists(work):
        return
    try:
        if work.is_symlink() or not work.is_dir():
            work.unlink()
        elif not _force_rmtree(work):
            _log.warning("flow work folder could not be removed: %s", work)
    except Exception:
        _log.warning("flow work folder cleanup failed for %s", branch, exc_info=True)


def _cleanup_group_slot(
    project_id: str, group_id: str, *, force_discard: bool = False
) -> bool:
    """Best-effort removal of one terminal slot's leftovers. Never raises.

    Removes, in order: the worktree directory (`git worktree remove --force` —
    merged/pushed content already lives in base/origin, and stray build
    artifacts must not park the leftovers forever), the Flow's line worktrees and
    its ``work`` folder (``flow_work_target``, best-effort), the local work branch, a
    legacy leftover origin work branch (merged groups only — a PUSHED branch
    on origin is the user's chosen outcome and is never touched), and finally
    the ledger registration (status/merge_commit stay as history).

    Scope guard: only a ledger-registered slot that is in a
    terminal status (merged/pushed), belongs to a disposed group, OR is being
    force-discarded (a no-work group, branch at base) is touched — an
    unregistered directory is never deleted. A disposed or force-discarded work
    branch is force-deleted; for a disposed group its unmerged content is
    intentionally thrown away, and for a no-work group the branch holds no unique
    commit so nothing is lost, and origin was never pushed. The caller must hold
    the project git lock. Returns True when the slot ended up unregistered.

    the worktree step is three-way, not two-way. A slot whose
    directory git no longer owns (registration pruned, or the `.git` link
    destroyed by a delete that was interrupted mid-run) is an ORPHAN: `worktree
    remove` rejects it on every attempt, so it is pruned + deleted directly and
    the teardown continues to the branch and the ledger. That does not widen the
    cleanup scope — we are past the gates above, so the ledger itself says this path is
    THIS group's slot and the group is terminal/disposed/no-work. An undeterminable
    registration (git unavailable/timed out) still defers rather than deleting.
    """
    from flowgate.delivery.gate.merge import review as _gs
    try:
        cfg = _gs.db_git.get_config(project_id)
        project_name = _gs._project_name(project_id)
        if cfg is None or not cfg.get("enabled") or not project_name:
            return False
        state = _gs.db_git.get_state(group_id)
        if state is None or not state.get("worktree_registered"):
            return False
        try:
            if _gs.get_branch_merge_group_claim(group_id) is not None:
                return False
        except Exception:
            return False
        # A worktree_cleanup job in flight owns this slot.
        from flowgate.infra.git.worktree.cleanup import owns_slot
        if owns_slot(group_id):
            return False
        status = (state.get("status") or "none")
        # a DISPOSED group's slot is a cleanup target regardless of
        # status. dispose_group never touched git, and the ledger gate below was
        # merged/pushed-only, so a discarded group's worktree dir + local work
        # branch + ledger row survived forever (and the stale row kept polluting
        # the slot dropdown). Its work branch is UNMERGED, so it is force-deleted
        # (-D) — the discarded work is intentionally lost, matching the meaning of
        # disposal.
        disposed = _gs._is_group_disposed(group_id)
        # a force-discarded no-work slot is cleaned up exactly like a
        # disposed one — worktree torn down and the (base-tip, no-unique-commit)
        # local work branch force-deleted, with NO merge and NO push.
        if status not in _gs.CLEANUP_STATUSES and not disposed and not force_discard:
            return False
        branch = (state.get("branch") or "").strip()
        if not branch:
            return False
        base_branch = (cfg.get("base_branch") or "main").strip() or "main"
        base_root = _gs.src_root(project_name, base_branch)
        if not (base_root / ".git").exists() or not _gs.git_available():
            return False
        # A disposed group may still hold an in-progress merge session (conflict/
        # merging): abort it so base checkout's MERGE_HEAD/index are clean before
        # the worktree teardown, and close the ledger session. Idempotent — a no-op
        # once the session is already closed (e.g. cleanup_disposed_group aborted it
        # before taking the lock).
        if disposed and status in ("conflict", "merging"):
            _abort_disposed_merge_session(project_id, group_id, base_root)
        wt_path = _gs.src_root(project_name, branch)

        if wt_path.is_dir():
            # this used to be a two-state branch — directory present
            # meant "healthy worktree, call remove". The third state (directory
            # present, git registration missing or destroyed) fell into the remove
            # path, where git rejects it every single time ("is not a working tree"
            # / "validation failed … '.git' does not exist"), and the bare
            # `return False` below then skipped the branch delete AND the ledger
            # unregister — so the slot could never leave this state. Classify first.
            kind = _gs._classify_worktree_dir(base_root, wt_path)
            if kind == "live":
                proc = _gs._run_git(
                    ["worktree", "remove", "--force", str(wt_path)],
                    cwd=base_root, timeout=GIT_WORKTREE_RM_TIMEOUT_SEC,
                )
                if proc.returncode != 0 or wt_path.exists():
                    # A remove that fails HALFWAY leaves an orphan behind (that is
                    # how B/C above are created), so re-classify instead of giving
                    # up: if git no longer owns the path, finish the job ourselves.
                    kind = _gs._classify_worktree_dir(base_root, wt_path)
                    if kind == "live":
                        # Still a genuine registered worktree — something outside
                        # our control blocked it (file lock, permissions). Preserve
                        # the ledger row so a later sweep retries, as before.
                        _log.warning(
                            "worktree remove failed for %s (rc=%s, still registered): %s",
                            group_id, proc.returncode, _gs._last_line(proc.stderr),
                        )
                        return False
                    _log.warning(
                        "worktree remove for %s left an orphan directory (rc=%s: %s) — "
                        "reclaiming it directly",
                        group_id, proc.returncode, _gs._last_line(proc.stderr),
                    )
            if kind == "unknown":
                # git could not tell us whether the path is registered. Deleting a
                # possibly-live worktree is the one irreversible mistake here, so
                # stay conservative and let the next sweep retry.
                _log.warning(
                    "worktree registration for %s is undeterminable — cleanup deferred",
                    group_id,
                )
                return False
            if kind == "orphan" and wt_path.exists():
                # Orphan: git refuses to own this path, so `worktree remove` can
                # never clear it. Drop the stale bookkeeping, then delete the
                # directory ourselves and CONTINUE to the branch/ledger teardown.
                _gs._run_git(["worktree", "prune"], cwd=base_root)
                if not _force_rmtree(wt_path):
                    _log.warning(
                        "orphan worktree directory for %s could not be removed: %s",
                        group_id, wt_path,
                    )
                    return False
                _log.info("orphan worktree directory reclaimed for %s: %s", group_id, wt_path)
        else:
            # Directory already gone (manual removal) — just drop the stale
            # worktree bookkeeping so the branch delete below can proceed.
            _gs._run_git(["worktree", "prune"], cwd=base_root)

        # The Flow's line worktrees (``<branch>_02``, ``fg/line/.../02``) go with the slot, before its branch.
        _cleanup_line_slots(base_root, project_name, branch, force=disposed or force_discard)
        # The Flow's ``work`` folder (self-check copies, where the flow_work_dir setting puts it) goes with them.
        _cleanup_flow_work(project_name, branch, base_root)

        if _gs._ref_exists(base_root, f"refs/heads/{branch}"):
            if disposed or force_discard:
                # disposed: unmerged work intentionally thrown away.
                # force_discard: branch sits at base tip with no unique
                # commit, so -D loses nothing; origin was never pushed, so no
                # origin ref to retro-delete below. Force-delete (`-d` refuses).
                proc = _gs._run_git(["branch", "-D", branch], cwd=base_root)
            elif status == "merged":
                proc = _gs._run_git(["branch", "-d", branch], cwd=base_root)
                if proc.returncode != 0:
                    # a merge into a NON-base target is not reachable
                    # from the base HEAD, so `-d` refuses it. Force-delete only when
                    # the ledger's completed attempt proves the branch is fully
                    # contained in that target; otherwise keep the ref.
                    from flowgate.delivery.gate.merge.finalize.target import completed_target_of_state
                    done = completed_target_of_state(state)
                    if done is not None and not done.is_project_base:
                        contained = _gs._run_git(
                            ["merge-base", "--is-ancestor", branch,
                             f"refs/heads/{done.target_branch}"],
                            cwd=base_root,
                        )
                        if contained.returncode == 0:
                            proc = _gs._run_git(["branch", "-D", branch], cwd=base_root)
            elif _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}"):
                # pushed: origin retains the content, the local ref is disposable.
                proc = _gs._run_git(["branch", "-D", branch], cwd=base_root)
            else:
                proc = None  # pushed but no origin ref visible — keep the local ref
            if proc is not None and proc.returncode != 0:
                _log.warning(
                    "branch delete failed for %s: %s", group_id, _gs._last_line(proc.stderr)
                )

        if status == "merged" and _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}"):
            # Legacy work branches left behind by merge finalization were never meant to be
            # published; retro-delete best-effort (failure is not a cleanup failure).
            try:
                # this is the one origin push in
                # this module, so it needs the same invariant as the fetch above —
                # kept best-effort like the push itself (a sync failure here must
                # not block the branch/ledger teardown below).
                _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
                _gs._run_git(
                    ["push", "origin", "--delete", branch],
                    cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC,
                    username=cfg.get("username"), secret=_gs._load_secret_for(cfg) or "",
                )
            except GitServiceError:
                pass

        _gs.db_git.unregister_worktree(group_id)
        return True
    except Exception:
        _log.warning("slot cleanup failed for %s", group_id, exc_info=True)
        return False
