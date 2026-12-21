"""Direct base-checkout operations: explicit commit, per-file revert and remove.

Moved out of ``slot`` unchanged; ``slot`` imports these names back, so
``from flowgate.infra.git.base.slot import base_commit`` keeps working.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError, _author_env_for
from flowgate.infra.git.refs import _dirty_files, _ignored_paths, _merge_in_progress, _untracked_files

# ── Base-checkout explicit commit / revert ────
# Default subject for an explicit base-checkout commit: "fix: a.py, b.py", or the
# abbreviated "fix: a.py and N more" when the joined list overflows COMMIT_SUBJECT_MAX.
BASE_COMMIT_MSG_PREFIX = "fix: "

BASE_COMMIT_MSG_JOINER = ", "


@contextmanager
def _domain_locks(project_id: str, *domains: str):
    """B (base checkout) / R (remote) for the
    direct base operations. Taken in order, held for the block, released in reverse. A
    refusal is the old git_busy 409, with the lock manager's reason (lock_busy /
    recovery_required / store_error) and blocker in details."""
    from flowgate.infra.git.locks import manager as locks
    ctx = locks.current_context() or locks.new_context("req")
    taken: list[str] = []
    try:
        for domain in domains:
            o = locks.acquire(domain, project_id, ctx=ctx,
                              holder_kind="publish" if domain == "R" else "base_mutation")
            if not o.ok:
                raise GitServiceError(
                    409, "git_busy",
                    f"Another git operation is in progress for project '{project_id}' (try again shortly)",
                    details=locks.outcome_details(o),
                )
            taken.append(o.lock_key)
        yield
    finally:
        for key in reversed(taken):
            if ctx.find_held(key) is not None:
                locks.release(ctx, key)


# ── Base-checkout explicit commit / revert ────
# A src-content save writes straight into the base checkout (an admin edit),
# leaving it dirty and tripping the dirty-base merge guard for EVERY group of the
# project. These operations are the sanctioned way OUT of that state: an
# explicit, visible commit onto the base branch (no push — the next merge
# finalize carries it), or a per-file restore to HEAD. Scope always matches the
# dirty-base guard exactly: tracked-file changes only.


def default_base_commit_message(files: list[str]) -> str:
    """Deterministic default subject for a base-checkout commit.

    "fix: a.py, b.py"; when the joined list overflows COMMIT_SUBJECT_MAX the
    abbreviated "fix: a.py and N more" is used (hard-cut as a last resort so the
    result is always a valid subject). The FE seeds its input with the same
    rule, so either side may materialize the message with identical output.
    """
    from flowgate.delivery.gate.merge import review as _gs
    subject = BASE_COMMIT_MSG_PREFIX + BASE_COMMIT_MSG_JOINER.join(files)
    if len(subject) <= _gs.COMMIT_SUBJECT_MAX:
        return subject
    subject = f"{BASE_COMMIT_MSG_PREFIX}{files[0]} and {len(files) - 1} more"
    return subject[:_gs.COMMIT_SUBJECT_MAX]


def _require_base_checkout(project_id: str) -> tuple[dict, Path]:
    """(cfg, base_root) for base-commit/-revert, or 404/409 per the shared rules."""
    from flowgate.delivery.gate.merge import review as _gs
    cfg = _gs._require_enabled_config(project_id)
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    project_name = _gs._project_name(project_id)
    base_root = _gs.src_root(project_name, base_branch) if project_name else None
    if base_root is None or _gs._judge_base_slot(base_root, base_branch) != "checkout":
        raise GitServiceError(
            409, "invalid_state", "base checkout is not available"
        )
    return cfg, base_root


def _base_commit_locked(
    project_id: str, base_root: Path, subject: str, selected: list[str]
) -> dict:
    """Body of `base_commit` that runs under an already-held project git lock.

    Split out so `resolve_base_dirty` can acquire the project lock
    once and hold it across baseline capture, discard, and commit — see the
    `_holder` parameter on `base_commit` below."""
    from flowgate.delivery.gate.merge import review as _gs
    _gs.guard_base_free(project_id)   # — 2nd gate (race close, after lock)
    if _merge_in_progress(base_root):
        raise GitServiceError(
            409, "invalid_state", "a merge is in progress; resolve or abort it first"
        )
    tracked = _dirty_files(base_root, include_untracked=False)
    if selected:
        # Explicit selection: accept anything git currently reports as a
        # pending change — tracked edits/deletions AND untracked new files.
        # An unbounded scan here (limit=0) is right: this is a one-shot
        # user-initiated commit, not a status poll, and silently refusing a
        # file only because it fell past the display cap would be a bug.
        untracked = set(_untracked_files(base_root, limit=0))
        allowed = set(tracked) | untracked
        unknown = [p for p in selected if p not in allowed]
        if unknown:
            # `.gitignore` first: "not a pending change" would be a lie for an
            # ignored file that plainly exists on disk. It cannot be committed
            # at all — say so, and never force with `add -f`.
            ignored = _ignored_paths(base_root, unknown)
            if ignored:
                raise GitServiceError(
                    422, "path_ignored",
                    "these paths are excluded by .gitignore and cannot be committed",
                    details={"files": ignored},
                )
            raise GitServiceError(
                422, "invalid_request",
                "these paths have no pending change to commit",
                details={"files": unknown},
            )
        files = selected
    else:
        files = tracked
    if not files:
        return {"ok": True, "result": {
            "committed": False, "commit": None, "subject": None,
            "files": [], "remaining": [],
            "remaining_untracked": _untracked_files(base_root),
        }}
    if not subject:
        subject = default_base_commit_message(files)
    if selected:
        # Literal argv pathspecs (no shell, no globbing) matching the unquoted
        # porcelain form the two listers produced — same contract as
        # base_revert's `checkout HEAD -- <path>`.
        proc = _gs._run_git(["add", "--", *files], cwd=base_root)
    else:
        # `add -u` = stage tracked changes only (mod/delete), never untracked
        # build artifacts — the exact dirty-base guard / _dirty_files scope.
        proc = _gs._run_git(["add", "-u"], cwd=base_root)
    if proc.returncode == 0:
        proc = _gs._run_git(
            [*_gs._GIT_IDENT, "commit", "-m", subject], cwd=base_root,
            author_env=_author_env_for(project_id),
        )
    if proc.returncode != 0:
        # The checkout stays dirty (staged-but-uncommitted is still porcelain
        # output), so the dirty-base guard keeps holding and a retry re-stages.
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
    head = _gs._run_git(["rev-parse", "--short", "HEAD"], cwd=base_root)
    return {"ok": True, "result": {
        "committed": True,
        "commit": (head.stdout or "").strip() or None,
        "subject": subject,
        "files": files,
        "remaining": _dirty_files(base_root, include_untracked=False),
        # Kept separate from `remaining` so the FE's "base is clean → resume
        # the parked merge" test stays the guard's test. Leftover untracked
        # files never blocked the merge and must not block the resume.
        "remaining_untracked": _untracked_files(base_root),
    }}


def base_commit(
    project_id: str, message: Optional[str], paths: Optional[list[str]] = None,
    _holder: Optional[str] = None,
) -> dict:
    """POST …/projects/{id}/git/base-commit — commit the base checkout.

    Two modes, and the distinction is the whole point of the earlier implementation:

    * `paths` omitted — unchanged legacy behaviour: commit ALL dirty **tracked**
      files via `add -u`. Untracked build artifacts are never swept in; this is
      the dirty-base guard / _dirty_files scope.
    * `paths` given — commit exactly those paths via `add -- <paths>`, and they
      MAY be untracked. A group worktree is checked out from a
      commit, so a file that was never committed is invisible to every
      worker — yet the only in-app commit affordance refused to stage it, leaving
      "commit it and it appears" true but impossible without a terminal.

    `add -A` is deliberately NOT an option in either mode: it would drag
    `__pycache__`/`.pytest_cache` into base history and violate the tracked-only default commit scope.
    Only paths the operator explicitly picked are staged.

    No push: the local commit rides on the next merge finalize's base push
    (ff-only against origin stays a no-op while origin/base remains an ancestor).
    An empty dirty set is an idempotent success so the FE's commit-then-merge
    retry never turns a lost race into an error.

    `_holder` (internal): when the caller already holds the base checkout's B
    (its lock key), reuse it
    instead of acquiring a fresh one — lets `resolve_base_dirty` keep
    baseline capture, discard, and commit atomic under a single lock instead of
    three independently-locked calls that leave a race window between them.
    """
    from flowgate.delivery.gate.merge import review as _gs
    _, base_root = _gs._require_base_checkout(project_id)
    subject = _gs.normalize_subject(message)
    if len(subject) > _gs.COMMIT_SUBJECT_MAX:
        raise GitServiceError(
            422, "invalid_request",
            "message must be a single line of at most 200 characters.",
        )
    # Normalize + validate BEFORE the lock (a 422 must have no side effects),
    # mirroring base_revert: nothing may reach outside the base checkout.
    selected: list[str] = []
    for raw in (paths or []):
        p = str(raw or "").strip().replace("\\", "/")
        if not p:
            continue
        if p.startswith("/") or re.match(r"^[A-Za-z]:", p) or ".." in p.split("/"):
            raise GitServiceError(422, "invalid_request", f"invalid path: {raw!r}")
        if p not in selected:
            selected.append(p)
    _gs.guard_base_free(project_id)   # — 1st gate (before lock)
    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )
    if _holder is not None:
        return _gs._base_commit_locked(project_id, base_root, subject, selected)
    with _domain_locks(project_id, "B"):
        return _gs._base_commit_locked(project_id, base_root, subject, selected)


def _base_revert_locked(project_id: str, base_root: Path, cleaned: list[str]) -> dict:
    """Body of `base_revert` that runs under an already-held project git lock.

    Split out so `resolve_base_dirty` can acquire the project lock
    once and hold it across baseline capture, discard, and commit — see the
    `_holder` parameter on `base_revert` below."""
    from flowgate.delivery.gate.merge import review as _gs
    _gs.guard_base_free(project_id)   # — 2nd gate (race close, after lock)
    if _merge_in_progress(base_root):
        raise GitServiceError(
            409, "invalid_state", "a merge is in progress; resolve or abort it first"
        )
    dirty = set(_dirty_files(base_root, include_untracked=False))
    results: list[dict] = []
    for f in cleaned:
        if f not in dirty:
            results.append({"path": f, "result": "not_dirty"})
            continue
        # checkout HEAD -- <path> restores worktree AND index from HEAD; the
        # path travels as a literal argv element (no shell), matching the
        # unquoted porcelain form _dirty_files produced.
        proc = _gs._run_git(["checkout", "HEAD", "--", f], cwd=base_root)
        results.append({"path": f, "result": "reverted" if proc.returncode == 0 else "error"})
    remaining = _dirty_files(base_root, include_untracked=False)
    return {
        "ok": all(r["result"] != "error" for r in results),
        "result": {"results": results, "remaining": remaining},
    }


def base_revert(project_id: str, files: list[str], _holder: Optional[str] = None) -> dict:
    """POST …/projects/{id}/git/base-revert — restore the named files of the
    base checkout to HEAD (worktree + index; undoes edits and deletions alike,
    ). Per-file results; a file that is not dirty reports "not_dirty"
    and counts as success (idempotent against races and double clicks).

    `_holder` (internal): when the caller already holds the base checkout's B,
    reuse it instead of acquiring a fresh one — see `base_commit`'s `_holder`
    docstring for why.
    """
    from flowgate.delivery.gate.merge import review as _gs
    _, base_root = _gs._require_base_checkout(project_id)
    cleaned = [str(f or "").strip() for f in (files or [])]
    cleaned = [f for f in cleaned if f]
    if not cleaned:
        raise GitServiceError(422, "invalid_request", "files must name at least one path")
    for f in cleaned:
        # Reject absolute paths and parent traversal BEFORE the lock — the
        # operation must never reach outside the base checkout.
        norm = f.replace("\\", "/")
        if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm) or ".." in norm.split("/"):
            raise GitServiceError(422, "invalid_request", f"invalid path: {f!r}")
    _gs.guard_base_free(project_id)   # — 1st gate (before lock)
    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )
    if _holder is not None:
        return _gs._base_revert_locked(project_id, base_root, cleaned)
    with _domain_locks(project_id, "B"):
        return _gs._base_revert_locked(project_id, base_root, cleaned)


def base_remove(project_id: str, files: list[str]) -> dict:
    """POST …/projects/{id}/git/base-remove — delete untracked files from the base
    checkout.

    The `base_untracked_conflict` 409 has always told the operator to "commit or
    remove them", but only the commit half (`base_commit(..., paths=...)`) ever
    shipped. This is the missing remove: for a base-checkout file that was never
    meant to be kept (a stray local experiment, a build artifact that slipped past
    .gitignore), deleting it is the only way to clear a merge that wants to create
    the same path — committing it would just relocate the conflict into base's own
    history.

    Deliberately its own function/route, never folded into `base_revert` (which
    restores TRACKED content to HEAD): revert is non-destructive by construction
    (the content survives in HEAD), while this discards the only copy of a file
    that was never committed anywhere. Kept behind the same base-root
    containment/lock/merge-in-progress gates as base_commit/base_revert, and
    revalidates every path as untracked-and-not-ignored right before deleting —
    never trusts a caller-supplied list on its own.
    """
    from flowgate.delivery.gate.merge import review as _gs
    _, base_root = _gs._require_base_checkout(project_id)
    cleaned = [str(f or "").strip() for f in (files or [])]
    cleaned = [f for f in cleaned if f]
    if not cleaned:
        raise GitServiceError(422, "invalid_request", "files must name at least one path")
    for f in cleaned:
        # Reject absolute paths and parent traversal BEFORE the lock — the
        # operation must never reach outside the base checkout.
        norm = f.replace("\\", "/")
        if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm) or ".." in norm.split("/"):
            raise GitServiceError(422, "invalid_request", f"invalid path: {f!r}")
    _gs.guard_base_free(project_id)   # — 1st gate (before lock)
    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )
    with _domain_locks(project_id, "B"):
        _gs.guard_base_free(project_id)   # — 2nd gate (race close, after lock)
        if _merge_in_progress(base_root):
            raise GitServiceError(
                409, "invalid_state", "a merge is in progress; resolve or abort it first"
            )
        # Re-derive "untracked" right now (not from what the caller remembers) —
        # the same freshness discipline as base_commit's `paths` mode. A path that
        # is tracked or already gone is never a valid delete target.
        untracked = set(_untracked_files(base_root, limit=0))
        unknown = [p for p in cleaned if p not in untracked]
        if unknown:
            # `.gitignore` first, same as base_commit: an ignored file needs its own
            # honest error, never a silent `clean -f -x`.
            ignored = _ignored_paths(base_root, unknown)
            if ignored:
                raise GitServiceError(
                    422, "path_ignored",
                    "these paths are excluded by .gitignore and cannot be removed",
                    details={"files": ignored},
                )
            raise GitServiceError(
                422, "invalid_request",
                "these paths are not untracked files in the base checkout",
                details={"files": unknown},
            )
        results: list[dict] = []
        for f in cleaned:
            # `git clean -f` is a second, git-enforced guard on top of the
            # revalidation above (it refuses tracked/ignored paths on its own) and
            # runs as a literal argv pathspec — no shell, no globbing — matching
            # base_commit's `add -- <files>` / base_revert's `checkout HEAD -- <path>`.
            proc = _gs._run_git(["clean", "-f", "-q", "--", f], cwd=base_root)
            results.append({"path": f, "result": "removed" if proc.returncode == 0 else "error"})
        return {
            "ok": all(r["result"] != "error" for r in results),
            "result": {
                "results": results,
                "remaining_untracked": _untracked_files(base_root),
            },
        }
