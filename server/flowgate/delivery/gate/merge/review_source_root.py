"""Worktree liveness and the effective source-root resolution for workers (moved from ``review``)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    SRC_ROOT_DIR_BROKEN, SRC_ROOT_DIR_MISSING, SRC_ROOT_ERROR, SRC_ROOT_INTEGRATION_OFF, SRC_ROOT_NO_BRANCH,
    SRC_ROOT_NO_GROUP, SRC_ROOT_NO_PROJECT_NAME, SRC_ROOT_NO_STATE, SRC_ROOT_UNREGISTERED, SRC_ROOT_WORKTREE,
    _last_line, _log, _project_name, db_git, src_root,
)
from flowgate.infra import log_counts
from flowgate.infra.git.worktree.registry import read_worktrees


# ── Worktree liveness: is that directory a REAL worktree? ──────
# Every gate in this module used to equate "the directory exists" with "a healthy
# registered worktree exists". A `worktree remove` interrupted mid-delete breaks
# that equivalence: the directory survives while its `.git` link and most of its
# content are already gone. Two corpse shapes were observed in the field —
#   B) admin dir still in .git/worktrees, worktree `.git` file gone → `prunable`
#   C) admin dir pruned away too → git no longer knows the path at all
# — and BOTH pass `is_dir()`. These helpers tell the three states apart.


def _worktree_link_ok(wt_path: Path) -> bool:
    """Whether *wt_path* still carries its worktree `.git` link.

    Cheap local check (one stat) and the discriminator that matters to readers:
    without this link the directory is a half-deleted corpse, not a source tree.
    A normal worktree has `.git` as a FILE ('gitdir: …'); the base checkout has it
    as a directory. Both count as linked — callers may hand either one in."""
    try:
        return (wt_path / ".git").exists()
    except OSError:
        return False


def _registered_worktrees(base_root: Path) -> Optional[set[Path]]:
    """Resolved paths git currently accepts as live worktrees, or None if unknown.

    Reads `git worktree list`. An entry flagged `prunable` is git's
    own statement that the registration is stale, so it is EXCLUDED — for cleanup
    purposes a prunable entry is an orphan, not a worktree.

    Paths are compared resolved, never as strings: `git worktree list` reports the
    real path (e.g. a UNC share `//host/share/…`) while `src_root()` builds the
    junction/mapped form (`C:\\…\\storage\\…`), so the two spellings of one
    directory never match textually.

    Returns None — meaning "cannot tell" — when git fails or times out, so callers
    can stay conservative instead of mistaking silence for "not registered"."""
    proc, entries = read_worktrees(base_root)
    if proc.returncode != 0:
        _log.warning(
            "worktree list failed in %s: %s", base_root, _last_line(proc.stderr)
        )
        return None
    live: set[Path] = set()
    for entry in entries:
        if entry.prunable:
            continue
        try:
            live.add(Path(entry.path).resolve())
        except OSError:
            continue
    return live


def _classify_worktree_dir(base_root: Path, wt_path: Path) -> str:
    """'live' | 'orphan' | 'unknown' for an EXISTING directory.

    'live'    — git lists it as a non-prunable worktree AND its `.git` link is intact
    'orphan'  — the directory is there but git does not (or no longer can) own it:
                unregistered, prunable, or link destroyed by an interrupted delete
    'unknown' — git could not answer; the caller must not assume either way
    """
    if not _worktree_link_ok(wt_path):
        # Decisive on its own: `worktree remove` refuses such a path outright
        # ("validation failed, cannot remove working tree: '…/.git' does not exist").
        return "orphan"
    live = _registered_worktrees(base_root)
    if live is None:
        return "unknown"
    try:
        resolved = wt_path.resolve()
    except OSError:
        return "orphan"
    return "live" if resolved in live else "orphan"


_RESOLUTION = "effective_src_root"


def _warn_fallback(message: str, group_id: str, reason: str, *details: object) -> None:
    """Log why a Flow falls back to the base tree, once until its reason or ``details`` change.

    Every read of a Flow resolves its source root again, so an unchanged fallback would repeat its line each time."""
    if log_counts.changed(_RESOLUTION, group_id, (reason, *details)):
        _log.warning(message, group_id, reason, *details)


def effective_src_root_ex(
    project_id: Optional[str],
    group_id: Optional[str],
    state: Optional[dict] = None,
) -> tuple[Optional[Path], str]:
    """``effective_src_root`` plus the reason, and a log line on every fallback.

    Returns ``(worktree_path, "worktree")`` or ``(None, <SRC_ROOT_* reason>)``.
    each fallback below used to be a bare ``return None`` with
    no log, no DB column and no UI trace, so a group that silently dropped to the
    base tree left zero evidence. Two of them are routine (integration off / no
    group context) and log at debug; the rest mean a worktree was *expected* and
    is not there — notably ``worktree_unregistered``, which is what a post-merge
    re-run hits (CLEANUP_STATUSES clears the flag) — so they log at warning,
    once per Flow until the outcome changes (``_warn_fallback``), not on every
    read. Never raises.

    (NR Set D): ``state`` lets a caller that ALREADY holds this
    group's ``group_git_state`` row hand it in instead of paying another
    ``SELECT * FROM group_git_state WHERE group_id = ?``. It is a pure read here —
    only ``worktree_registered`` / ``branch`` decide anything, and ``status`` is
    used solely in a fallback log line — so a supplied row cannot change the
    verdict, only who paid for the read. ``None`` means "not supplied" and keeps
    the original lookup verbatim, so every existing two-argument caller (and every
    test that patches this function with a two-parameter stub) is untouched.
    Reuse is the caller's own request/response assembly; nothing is cached here.
    """
    if not project_id or not group_id:
        return None, SRC_ROOT_NO_GROUP
    try:
        cfg = db_git.get_config(project_id)
        if cfg is None or not cfg.get("enabled"):
            _log.debug(
                "effective_src_root: base tree for %s (%s)",
                group_id,
                SRC_ROOT_INTEGRATION_OFF,
            )
            return None, SRC_ROOT_INTEGRATION_OFF
        if state is None:
            state = db_git.get_state(group_id)
        if state is None:
            _warn_fallback(
                "effective_src_root: base tree for %s (%s) — git integration is on "
                "but the group has no git state row",
                group_id,
                SRC_ROOT_NO_STATE,
            )
            return None, SRC_ROOT_NO_STATE
        if not state.get("worktree_registered"):
            # The server start asks for every completed Flow and logs their number instead.
            status = state.get("status")
            if not log_counts.counted(SRC_ROOT_UNREGISTERED, status):
                _warn_fallback(
                    "effective_src_root: base tree for %s (%s, status=%s) — the worktree "
                    "was never registered or was released (merged/pushed cleanup)",
                    group_id,
                    SRC_ROOT_UNREGISTERED,
                    status,
                )
            return None, SRC_ROOT_UNREGISTERED
        branch = (state.get("branch") or "").strip()
        if not branch:
            _warn_fallback(
                "effective_src_root: base tree for %s (%s)", group_id, SRC_ROOT_NO_BRANCH
            )
            return None, SRC_ROOT_NO_BRANCH
        project_name = _project_name(project_id)
        if not project_name:
            _warn_fallback(
                "effective_src_root: base tree for %s (%s, project_id=%s)",
                group_id,
                SRC_ROOT_NO_PROJECT_NAME,
                project_id,
            )
            return None, SRC_ROOT_NO_PROJECT_NAME
        wt_path = src_root(project_name, branch)
        if not wt_path.is_dir():
            # E7/E13: ledger without directory → fallback
            _warn_fallback(
                "effective_src_root: base tree for %s (%s, expected=%s branch=%s)",
                group_id,
                SRC_ROOT_DIR_MISSING,
                wt_path,
                branch,
            )
            return None, SRC_ROOT_DIR_MISSING
        if not _worktree_link_ok(wt_path):
            # a directory is not a source tree. Without its `.git`
            # link the path is what an interrupted teardown left behind, and
            # returning it here is what silently pointed a suite at a half-erased
            # checkout while the TSR still labelled the root "worktree".
            _warn_fallback(
                "effective_src_root: base tree for %s (%s, path=%s branch=%s) — the "
                "directory has no .git link (leftover of an interrupted worktree "
                "teardown); it is NOT a usable source tree",
                group_id,
                SRC_ROOT_DIR_BROKEN,
                wt_path,
                branch,
            )
            return None, SRC_ROOT_DIR_BROKEN
        # Remember the usable worktree too: losing it later is a new outcome and logs again.
        log_counts.changed(_RESOLUTION, group_id, (SRC_ROOT_WORKTREE,))
        return wt_path.resolve(), SRC_ROOT_WORKTREE
    except Exception:
        _log.warning("effective_src_root failed for %s", group_id, exc_info=True)
        return None, SRC_ROOT_ERROR


def group_worktree_writable(
    project_id: Optional[str],
    group_id: Optional[str],
    state: Optional[dict] = None,
) -> bool:
    """True when *group_id* has a live worktree that may be written to.

    the explorer used to treat "a group is
    selected" as "read-only", so create/upload stayed blocked even for the group
    the user is actively working in — while the server could already tell the two
    apart. This is that answer, in the one shape the client needs, so the UI stops
    guessing. Groups with no worktree (finalized, disposed, never provisioned)
    remain fully read-only, exactly as before (recommendation 5).

    ``state`` is passed straight through to ``effective_src_root_ex``
    — see its docstring for what an already-read ledger row does and does not
    change. Positional so a stub of the shape ``lambda *args: True`` keeps working.
    """
    return effective_src_root_ex(project_id, group_id, state)[0] is not None


def effective_src_root(project_id: Optional[str], group_id: Optional[str]) -> Optional[Path]:
    """Group worktree path when it must be used, else None (= caller falls back).

    Fallback-first: missing config, disabled integration, missing
    ledger entry, or a vanished directory all yield None so the caller resolves
    the ordinary project-branch folder. Never raises. Thin wrapper over
    ``effective_src_root_ex`` — callers that need to record WHY the worktree was
    skipped use that one directly.
    """
    return effective_src_root_ex(project_id, group_id)[0]
