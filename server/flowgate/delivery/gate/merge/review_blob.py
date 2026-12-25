"""Group branch blob reads and the single-file change view of a group branch (moved from ``review``)."""
from __future__ import annotations

import re
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_READ_TIMEOUT_SEC, GitServiceError, _cat_file_blob_head, _cat_file_size, _is_hidden_source_path,
    _ls_tree_entry, _run_git, _validate_blob_path, db_git, resolve_group_ref, resolve_group_work_base_ref,
    resolve_scope_floor,
)
from flowgate.delivery.gate.merge.review_diff_side import (
    BLOB_BINARY_SNIFF_BYTES, BLOB_MAX_RETURN_BYTES, _diff_side_from_commit, _diff_side_from_disk,
    _diff_side_missing, _diff_status,
)
from flowgate.delivery.gate.merge.review_tree import (
    _compare_base_merge_base, _group_merges, _group_untracked_visible, _group_worktree_path, _merged_file_spans,
    _requested_base, _validate_compare_base,
)


_REF_PIN_RE = re.compile(r"^[0-9a-f]{40}$")


def _read_group_untracked_blob(
    project_id: str, group_id: str, branch: str, path: str
) -> Optional[dict]:
    """Read an untracked worktree file for the group explorer, or None when the path
    is not an exposed untracked file (the caller then 404s as before).

    git objects hold committed content only, so a not-yet-committed file
    can be read solely off the worktree disk. The read is gated three ways — the
    exposure filter, git's own untracked list, and a resolved-path containment check
    against the worktree root — so it can never serve a tracked, hidden, or out-of-tree
    file. Binary sniff / truncation mirror read_group_blob. The response carries
    commit=None + untracked=True: it has no point-in-time, so it must not be pinned."""
    wt_path = _group_worktree_path(project_id, group_id, branch)
    if wt_path is None:
        return None
    normalized = path.replace("\\", "/")
    if _is_hidden_source_path(normalized):
        return None
    try:
        if normalized not in set(_group_untracked_visible(wt_path)):
            return None
    except GitServiceError:
        return None
    try:
        wt_resolved = wt_path.resolve()
        file_path = (wt_resolved / normalized).resolve()
        file_path.relative_to(wt_resolved)
    except (ValueError, OSError):
        return None
    if not file_path.is_file():
        return None
    try:
        size = file_path.stat().st_size
        with open(file_path, "rb") as handle:
            head = handle.read(BLOB_MAX_RETURN_BYTES)
    except OSError:
        return None
    if b"\x00" in head[:BLOB_BINARY_SNIFF_BYTES]:
        return {"ok": True, "data": {
            "group_id": group_id, "branch": branch, "commit": None, "path": path,
            "size": size, "binary": True, "truncated": False,
            "encoding": None, "content": None, "untracked": True,
        }}
    truncated = size > BLOB_MAX_RETURN_BYTES
    body = head[:BLOB_MAX_RETURN_BYTES] if truncated else head[:size]
    content = body.decode("utf-8", errors="replace")
    return {"ok": True, "data": {
        "group_id": group_id, "branch": branch, "commit": None, "path": path,
        "size": size, "binary": False, "truncated": truncated,
        "encoding": "utf-8", "content": content, "untracked": True,
    }}


def read_group_blob(
    project_id: str, group_id: str, path: str, ref: Optional[str] = None
) -> dict:
    """checkout-free single-file read from a group branch."""
    _validate_blob_path(path)
    base_root, branch, head_commit = resolve_group_ref(project_id, group_id)
    commit = head_commit
    if ref:
        if not _REF_PIN_RE.match(ref):
            raise GitServiceError(400, "invalid_ref", "ref must be a full 40-hex commit sha")
        tproc = _run_git(["cat-file", "-t", ref], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC)
        if tproc.returncode != 0 or (tproc.stdout or "").strip() != "commit":
            raise GitServiceError(404, "not_found", f"commit '{ref}' not found")
        commit = ref
    entry = _ls_tree_entry(base_root, commit, path)
    if entry is None or entry[0] != "blob":
        # the path may be a new file that lives only in the group
        # worktree (no commit object yet). Fall back to reading it off disk before
        # giving up — this is what makes a just-created file openable from the tree.
        fallback = _read_group_untracked_blob(project_id, group_id, branch, path)
        if fallback is not None:
            return fallback
        raise GitServiceError(404, "not_found", f"path '{path}' not found in commit {commit}")
    sha = entry[1]
    size = _cat_file_size(base_root, sha)
    head = _cat_file_blob_head(base_root, sha, BLOB_MAX_RETURN_BYTES)
    if b"\x00" in head[:BLOB_BINARY_SNIFF_BYTES]:
        return {"ok": True, "data": {
            "group_id": group_id, "branch": branch, "commit": commit, "path": path,
            "size": size, "binary": True, "truncated": False,
            "encoding": None, "content": None,
        }}
    truncated = size > BLOB_MAX_RETURN_BYTES
    body = head[:BLOB_MAX_RETURN_BYTES] if truncated else head[:size]
    content = body.decode("utf-8", errors="replace")
    return {"ok": True, "data": {
        "group_id": group_id, "branch": branch, "commit": commit, "path": path,
        "size": size, "binary": False, "truncated": truncated,
        "encoding": "utf-8", "content": content,
    }}


def _read_merged_file_diff(project_id: str, group_id: str, path: str, base_ref: str) -> dict:
    """One file of the list ``read_group_changes`` gives a merged group: before the first merge that changed the file
    against after the last one that did."""
    normalized = path.replace("\\", "/")
    base_root, branch, _ = resolve_group_ref(project_id, group_id)
    base_branch = _validate_compare_base(base_root, base_ref)
    spans = _merged_file_spans(base_root, _group_merges(project_id, group_id, base_root, base_branch))
    if normalized not in spans:
        raise GitServiceError(404, "not_found", f"path '{path}' not found")
    before, after = spans[normalized]
    old = _diff_side_from_commit(base_root, before, normalized)
    new = _diff_side_from_commit(base_root, after, normalized)
    return {"ok": True, "data": {
        "group_id": group_id, "branch": branch, "base_branch": base_branch,
        "work_base_ref": base_branch, "scope_base_sha": before,
        "commit": after, "merge_base": before, "path": path,
        "status": _diff_status(old, new, path), "old": old, "new": new, "merged": True,
    }}


def read_group_file_diff(
    project_id: str, group_id: str, path: str, ref: Optional[str] = None,
    base_ref: Optional[str] = None, against: Optional[str] = None, merged: bool = False,
) -> dict:
    """old (scope-floor blob) / new (group worktree, else branch commit) content.

    The old side is the group's recorded scope floor — the same
    reference ``read_group_changes`` diffs against, so the tree's changed markers and
    this view can never disagree. The new side prefers the live worktree file (which
    is what ``read_group_changes`` measures, so uncommitted work shows up) and falls
    back to the branch commit's blob for a finalized group whose worktree is gone.
    ``ref`` pins the commit exactly as ``read_group_blob`` does. ``base_ref`` is the
    same explicit comparison branch ``read_group_changes`` accepts, so a file opened
    from a Project-Base change list is diffed against that same merge-base. So is
    ``against``; with it, ``merged`` reads a file of the merged list."""
    base_ref = _requested_base(project_id, group_id, base_ref, against)
    _validate_blob_path(path)
    normalized = path.replace("\\", "/")
    if _is_hidden_source_path(normalized):
        raise GitServiceError(404, "not_found", f"path '{path}' not found")
    if merged and against is not None and base_ref is not None:
        return _read_merged_file_diff(project_id, group_id, path, base_ref)
    base_root, branch, head_commit = resolve_group_ref(project_id, group_id)
    commit = head_commit
    if ref:
        if not _REF_PIN_RE.match(ref):
            raise GitServiceError(400, "invalid_ref", "ref must be a full 40-hex commit sha")
        tproc = _run_git(["cat-file", "-t", ref], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC)
        if tproc.returncode != 0 or (tproc.stdout or "").strip() != "commit":
            raise GitServiceError(404, "not_found", f"commit '{ref}' not found")
        commit = ref

    cfg = db_git.get_config(project_id) or {}
    if base_ref is not None:
        # the same explicit comparison branch
        # _group_diff_context accepts, so this file diffs against that list's merge-base.
        base_branch, merge_base = _compare_base_merge_base(base_root, base_ref, commit)
        floor = {"work_base_ref": resolve_group_work_base_ref(project_id, group_id, config=cfg)}
    else:
        # #1 / in lockstep with _group_diff_context -- the group's
        # own work base, measured from its recorded floor.
        base_branch = resolve_group_work_base_ref(project_id, group_id, config=cfg) or "main"
        floor = resolve_scope_floor(project_id, group_id, base_root, config=cfg, head=commit)
        merge_base = floor["floor_sha"]

    old = _diff_side_from_commit(base_root, merge_base, normalized)
    wt_path = _group_worktree_path(project_id, group_id, branch)
    new = _diff_side_from_disk(wt_path, normalized) if wt_path is not None else _diff_side_missing()
    if not new["exists"] and wt_path is None:
        new = _diff_side_from_commit(base_root, commit, normalized)
    return {"ok": True, "data": {
        "group_id": group_id, "branch": branch, "base_branch": base_branch,
        "work_base_ref": floor["work_base_ref"], "scope_base_sha": merge_base,
        "commit": commit, "merge_base": merge_base, "path": path,
        "status": _diff_status(old, new, path), "old": old, "new": new,
        **({} if against is None else {"merged": False}),
    }}
