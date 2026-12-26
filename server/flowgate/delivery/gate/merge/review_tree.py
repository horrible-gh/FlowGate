"""Group branch file explorer: the tree and the change list of a group branch (moved from ``review``)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

from flowgate.delivery.gate.merge.branches import history
from flowgate.delivery.gate.merge.review import (
    GIT_READ_TIMEOUT_SEC, GitServiceError, _is_hidden_source_path, _log, _project_name, _ref_exists, _run_git,
    _worktree_untracked_paths, db_git, db_groups, describe_group_work_base, path_exclusion_rules, resolve_group_ref,
    resolve_group_work_base_ref, resolve_scope_floor, src_root,
)
from flowgate.delivery.gate.merge.review_common import (
    _one_line_subject,
)


def _tree_sort_key(name: str, is_dir: bool) -> tuple:
    # Reuse the exact file-tree ordering (folders-first, natural, case-insensitive)
    # so the group explorer matches the base-branch tree. Lazy import avoids a
    # module-load cycle with process_service.
    from flowgate.workspace.document.workflow.process import _file_tree_sort_key
    return _file_tree_sort_key(name, is_dir)


def _build_tree_nodes(files: list[str], dirs: Sequence[str] = ()) -> list[dict]:
    """FileNode list (same contract as process_service.get_file_tree) from a flat
    list of visible blob paths.

    *dirs* carries directory paths that hold no file at all.
    Git has no way to express an empty directory, so a folder just created in a
    group worktree is invisible to every file-based listing — the new folder the
    user asked for would silently not appear. Those paths are registered with
    every segment forced to folder so the tree shows them.
    """
    children: dict[str, dict[str, bool]] = {"": {}}

    def register(path: str, leaf_is_dir: bool) -> None:
        segs = [seg for seg in path.split("/") if seg]
        for i, name in enumerate(segs):
            parent = "/".join(segs[:i])
            is_dir = leaf_is_dir or i < len(segs) - 1
            children.setdefault(parent, {})
            prev = children[parent].get(name)
            children[parent][name] = bool(prev) or is_dir
            if is_dir:
                children.setdefault("/".join(segs[: i + 1]), {})

    for path in files:
        register(path, False)
    for path in dirs:
        register(path, True)
    nodes: list[dict] = []
    counter = [0]

    def walk(dirpath: str, parent_id: Optional[str]) -> None:
        entries = sorted(
            children.get(dirpath, {}).items(),
            key=lambda kv: _tree_sort_key(kv[0], kv[1]),
        )
        for name, is_dir in entries:
            counter[0] += 1
            cur = str(counter[0])
            full = f"{dirpath}/{name}" if dirpath else name
            if is_dir:
                nodes.append({
                    "id": cur, "parent_id": parent_id, "type": "folder",
                    "name": name, "label": name, "path": full,
                    "permissions": ["read"], "children": [],
                })
                walk(full, cur)
            else:
                nodes.append({
                    "id": cur, "parent_id": parent_id, "type": "file",
                    "name": name, "label": name, "path": full,
                    "permissions": ["read", "download"],
                })

    walk("", None)
    return nodes


def _group_worktree_path(project_id: str, group_id: str, branch: str) -> Optional[Path]:
    """Absolute path of a group's live worktree, or None when it is unavailable.

    the checkout-free explorer reads committed git objects only, so a new
    file the worker has not committed is invisible until finalize. The tree/changes/
    blob readers use this worktree to surface those untracked files. A finalized or
    not-yet-provisioned group has no worktree — a normal, non-fatal state (returns
    None), so the committed view still renders on its own."""
    state = db_git.get_state(group_id) or {}
    project_name = _project_name(project_id)
    if not project_name:
        return None
    wt_path = src_root(project_name, state.get("branch") or branch)
    return wt_path if wt_path.exists() else None


def _group_untracked_visible(wt_path: Path) -> list[str]:
    """Exposed untracked (never-committed) paths in a group worktree, sorted.

    ``git diff`` / ``ls-tree`` never report untracked files, so
    these are collected with ``ls-files --others --exclude-standard`` and filtered by
    the same exposure rule as the committed tree. git emits '/'-separated paths."""
    proc = _run_git(
        ["ls-files", "--others", "--exclude-standard", "-z"],
        cwd=wt_path, timeout=GIT_READ_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        raise GitServiceError(
            500, "git_error", _one_line_subject(proc.stderr) or "ls-files failed"
        )
    out: list[str] = []
    for path in (proc.stdout or "").split("\0"):
        if path and not _is_hidden_source_path(path):
            out.append(path)
    return sorted(out)


def _group_empty_dirs_visible(wt_path: Path) -> list[str]:
    """Exposed untracked directories that contain no file anywhere beneath them.

    creating a folder in a group worktree used to leave no
    trace in the explorer — git tracks files, so an empty directory is reported by
    no file listing and the new folder simply never appeared. ``ls-files --others
    --directory`` names the shallowest untracked directory; the ones that do hold
    files are already covered by ``_group_untracked_visible`` (their file paths
    imply the folders), so only the file-less ones are expanded here, together
    with their equally empty subdirectories.
    """
    proc = _run_git(
        ["ls-files", "--others", "--exclude-standard", "--directory", "-z"],
        cwd=wt_path, timeout=GIT_READ_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        raise GitServiceError(
            500, "git_error", _one_line_subject(proc.stderr) or "ls-files failed"
        )
    out: list[str] = []
    for entry in (proc.stdout or "").split("\0"):
        rel = entry.rstrip("/")
        # Only collapsed directory entries ('dir/') are of interest; plain files
        # come from the untracked-file scan.
        if not entry.endswith("/") or not rel or _is_hidden_source_path(rel):
            continue
        root = wt_path / rel
        if not root.is_dir():
            continue
        if any(p.is_file() for p in root.rglob("*")):
            continue  # holds files → its untracked file paths already imply it
        out.append(rel)
        for sub in root.rglob("*"):
            if not sub.is_dir():
                continue
            sub_rel = sub.relative_to(wt_path).as_posix()
            if not _is_hidden_source_path(sub_rel):
                out.append(sub_rel)
    return sorted(set(out))


def _group_empty_dirs_safe(project_id: str, group_id: str, branch: str) -> list[str]:
    """``_group_empty_dirs_visible`` for a resolved group, degrading to ``[]``.

    Same contract as ``_group_untracked_safe``: a supplemental channel must never
    break the committed tree read that worked before it existed."""
    try:
        wt_path = _group_worktree_path(project_id, group_id, branch)
        if wt_path is None:
            return []
        return _group_empty_dirs_visible(wt_path)
    except Exception:  # noqa: BLE001 — supplemental channel, never fatal
        _log.warning("group empty-dir scan failed for %s", group_id, exc_info=True)
        return []


def _group_untracked_safe(project_id: str, group_id: str, branch: str) -> list[str]:
    """``_group_untracked_visible`` for a resolved group, degrading to ``[]`` on any
    failure. Untracked files SUPPLEMENT the committed view: a worktree hiccup must
    never break the tree/changes read that worked before this channel existed."""
    try:
        wt_path = _group_worktree_path(project_id, group_id, branch)
        if wt_path is None:
            return []
        return _group_untracked_visible(wt_path)
    except Exception:  # noqa: BLE001 — supplemental channel, never fatal
        _log.warning("group untracked scan failed for %s", group_id, exc_info=True)
        return []
# per-file +/- line counts for the changes list. `git diff --numstat`
# already reports them for tracked paths; an untracked file has no diff entry at
# all, so its "added" count is read off disk. Both channels degrade to None (=
# "unknown", e.g. binary) rather than 0, so the client never shows a made-up 0.
_UNTRACKED_STAT_MAX_BYTES = 1_000_000


def _untracked_added_lines(wt_path: Path, rel_path: str) -> Optional[int]:
    """Line count of an untracked file, or None when it is binary/oversized/unreadable."""
    try:
        target = wt_path / rel_path
        if not target.is_file() or target.stat().st_size > _UNTRACKED_STAT_MAX_BYTES:
            return None
        data = target.read_bytes()
    except OSError:
        return None
    if b"\0" in data:  # same binary heuristic git uses for --numstat's "-"
        return None
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def _diff_line_stats(
    wt_path: Path, merge_base: str, after: Optional[str] = None
) -> dict[str, tuple[Optional[int], Optional[int]]]:
    """path -> (insertions, deletions) from ``git diff --numstat``, up to ``after`` or the working tree.

    Supplemental like the untracked channel: a failure here must not break the
    changes list, so an unusable run yields an empty map and every file falls
    back to None.
    """
    proc = _run_git(
        ["diff", "--numstat", "--no-renames", "-z", merge_base, *([after] if after else []), "--"],
        cwd=wt_path, timeout=GIT_READ_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        _log.warning("numstat failed in %s: %s", wt_path, _one_line_subject(proc.stderr))
        return {}
    stats: dict[str, tuple[Optional[int], Optional[int]]] = {}
    # -z record shape (renames excluded): "<added>\t<deleted>\t<path>\0".
    # Binary files report "-" for both counts.
    for record in (proc.stdout or "").split("\0"):
        if not record:
            continue
        added, sep, rest = record.partition("\t")
        deleted, sep2, path = rest.partition("\t")
        if not sep or not sep2 or not path:
            continue
        stats[path] = (
            int(added) if added.isdigit() else None,
            int(deleted) if deleted.isdigit() else None,
        )
    return stats


def read_group_tree(project_id: str, group_id: str) -> dict:
    """checkout-free recursive tree of a group branch's HEAD commit."""
    base_root, branch, commit = resolve_group_ref(project_id, group_id)
    proc = _run_git(
        ["ls-tree", "-r", "-z", commit], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC
    )
    if proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git tree lookup failed", diagnostic=_one_line_subject(proc.stderr))
    visible_files: list[str] = []
    for record in (proc.stdout or "").split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        if not path:
            continue
        parts = meta.split()
        # entry: "<mode> <type> <sha>"; only blobs are files.
        if len(parts) < 2 or parts[1] != "blob":
            continue
        segments = path.split("/")
        # Same exposure rule as the base-branch tree: hide dotfiles and *.db.
        if any(seg.startswith(".") for seg in segments) or segments[-1].lower().endswith(".db"):
            continue
        visible_files.append(path)
    untracked = _group_untracked_safe(project_id, group_id, branch)
    # folders created in the group worktree that hold no file
    # yet — they exist on disk but in no file listing, so they need their own channel.
    empty_dirs = _group_empty_dirs_safe(project_id, group_id, branch)
    # _build_tree_nodes dedups by name per directory, so committed + untracked paths
    # can be concatenated directly. worktree_untracked is ALSO returned as a separate
    # channel: the client caches the tree by commit, but untracked
    # files change without advancing the commit, so this list must not be cached there.
    nodes = _build_tree_nodes(visible_files + untracked, empty_dirs)
    return {"ok": True, "data": {
        "group_id": group_id, "branch": branch, "commit": commit, "nodes": nodes,
        "worktree_untracked": untracked,
        "worktree_untracked_dirs": empty_dirs,
    }}


def _validate_compare_base(base_root: Path, base_ref: str) -> str:
    """An explicitly requested comparison base: an existing local branch, nothing else.

    ``/changes`` and ``/diff`` take the base as a parameter, or compare against the
    group's own work base. Revision expressions, remote-only refs and
    option-looking values are refused rather than handed to ``git merge-base``.
    """
    ref = base_ref.strip() if isinstance(base_ref, str) else ""
    if not ref or ref != base_ref or ref == "HEAD" or ref.startswith("-"):
        raise GitServiceError(422, "invalid_base", "base must be a local branch name")
    checked = _run_git(
        ["check-ref-format", "--branch", ref], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC
    )
    if checked.returncode != 0:
        raise GitServiceError(422, "invalid_base", "base must be a local branch name")
    if not _ref_exists(base_root, f"refs/heads/{ref}"):
        raise GitServiceError(404, "base_not_found", f"base branch '{ref}' not found")
    return ref


def _compare_base_merge_base(base_root: Path, base_ref: str, commit: str) -> tuple[str, str]:
    """(branch, merge-base) for an explicitly requested comparison branch."""
    base_branch = _validate_compare_base(base_root, base_ref)
    merge_proc = _run_git(
        ["merge-base", f"refs/heads/{base_branch}", commit],
        cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC,
    )
    merge_base = (merge_proc.stdout or "").strip()
    if merge_proc.returncode != 0 or not merge_base:
        raise GitServiceError(
            500, "git_error", _one_line_subject(merge_proc.stderr) or "merge-base failed"
        )
    return base_branch, merge_base


def _requested_base(
    project_id: str, group_id: str, base_ref: Optional[str], against: Optional[str]
) -> Optional[str]:
    """The comparison branch a request names: ``base`` itself, or the group's work base for ``against=work_base``."""
    if against is None:
        return base_ref
    if base_ref is not None or against != "work_base":
        raise GitServiceError(422, "invalid_against", "against must be 'work_base' and cannot be sent with base")
    return resolve_group_work_base_ref(project_id, group_id)


def _group_merges(project_id: str, group_id: str, base_root: Path, base_branch: str) -> list[tuple[str, str]]:
    """``(first parent, merge)`` of every merge of the group on the branch's first-parent line, oldest first.

    Whose merge it is gets read exactly as the commit history reads it.
    """
    groups = {group["group_id"]: group for group in db_groups.get_groups_by_projects([project_id])}
    _, _, project_base = history._branch_context(project_id)
    names = history._FlowNames(project_id, db_git.list_states_of_project_any(project_id), groups, project_base)
    hidden = history._run_prefixes()
    listed = history._git_read(base_root, [
        "log", "--first-parent", "--merges", "--reverse", "--format=%H%x00%P%x00%s%x00", f"refs/heads/{base_branch}", "--",
    ])
    merges: list[tuple[str, str]] = []
    for line in listed.split("\n"):
        fields = line.split("\0")
        if len(fields) < 3:
            continue
        sha, parents, subject = fields[:3]
        if history._mainline_merge(subject, names, hidden) == ("flow_merge", group_id):
            merges.append((parents.split()[0], sha))
    return merges


def _merged_file_spans(base_root: Path, merges: Sequence[tuple[str, str]]) -> dict[str, tuple[str, str]]:
    """``{path: (before the first merge that changed it, after the last one that did)}``."""
    spans: dict[str, tuple[str, str]] = {}
    for before, after in merges:
        listed = history._git_read(base_root, ["diff", "--name-only", "--no-renames", "-z", before, after, "--"])
        for path in filter(None, listed.split("\0")):
            spans[path] = (spans[path][0] if path in spans else before, after)
    return spans


def _merged_changes(base_root: Path, merges: Sequence[tuple[str, str]]) -> list[dict]:
    """The files the merges brought into the branch; a file that ended up as it was is left out."""
    paths_of: dict[tuple[str, str], set[str]] = {}
    for path, span in _merged_file_spans(base_root, merges).items():
        paths_of.setdefault(span, set()).add(path)
    changes: list[dict] = []
    for (before, after), paths in paths_of.items():
        listed, _ = _diff_changes(base_root, before, after)
        changes.extend(change for change in listed if change["path"] in paths)
    return sorted(changes, key=lambda change: change["path"])


def _group_diff_context(
    project_id: str, group_id: str, base_ref: Optional[str] = None
) -> tuple[str, str, str, Path, str]:
    """(base_branch, branch, commit, worktree_path, scope_floor) for group diffs.

    Shared by the changes list and the per-file diff reader so both
    compare against the SAME floor — otherwise the summary and the diff a reviewer
    opens from it could disagree about what this group changed.

    (W2): the floor is the group's RECORDED work-base
    commit (:func:`resolve_scope_floor`), not ``merge-base(<project base>, HEAD)`` --
    a group forked from another branch otherwise lists that branch's whole history
    as its own change.  An unverified/diverged floor is a 409, never a guess.

    ``base_ref`` overrides that with an explicitly requested local branch, compared at
    its merge-base; omitted, the recorded floor is used.
    """
    base_root, branch, commit = resolve_group_ref(project_id, group_id)
    cfg = db_git.get_config(project_id) or {}
    state = db_git.get_state(group_id) or {}
    project_name = _project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")
    wt_path = src_root(project_name, state.get("branch") or branch)
    if not wt_path.exists():
        raise GitServiceError(409, "invalid_state", "group worktree is not available")

    if base_ref is not None:
        base_branch, merge_base = _compare_base_merge_base(base_root, base_ref, commit)
        return base_branch, branch, commit, wt_path, merge_base
    # #1: this project pins some groups (e.g. v02) to a rolling
    # integration branch via groups.work_base_ref, which is where the group's own
    # worktree actually forked from -- so that, not the project-wide base_branch, is
    # the branch reported as compared against.
    base_branch = resolve_group_work_base_ref(project_id, group_id, config=cfg) or "main"
    floor = resolve_scope_floor(project_id, group_id, base_root, state=state, config=cfg, head=commit)
    return base_branch, branch, commit, wt_path, floor["floor_sha"]


def _diff_changes(cwd: Path, before: str, after: Optional[str] = None) -> tuple[list[dict], list[str]]:
    """``(exposed changes, excluded tool artifacts)`` of the tracked paths from ``before`` to ``after`` (default: the
    working tree of ``cwd``)."""
    diff_proc = _run_git(
        ["diff", "--name-status", "--no-renames", "-z", before, *([after] if after else []), "--"],
        cwd=cwd, timeout=GIT_READ_TIMEOUT_SEC,
    )
    if diff_proc.returncode != 0:
        raise GitServiceError(
            500, "git_error", _one_line_subject(diff_proc.stderr) or "git diff failed"
        )

    # the final-approval sidebar summarizes "how big is this change",
    # which --name-status cannot answer. A second read-only pass over the same
    # merge-base supplies the per-file +/- counts.
    line_stats = _diff_line_stats(cwd, before, after)

    fields = (diff_proc.stdout or "").split("\0")
    changes: list[dict] = []
    # proposal 3: hide the debris but **never pretend it does not exist**. The whole
    # incident was 261 files being approved and merged without appearing on any screen, so what
    # is filtered out is counted on a separate channel and the screen always shows a "N tool-left files" line.
    tool_artifacts: list[str] = []
    for index in range(0, len(fields) - 1, 2):
        status, path = fields[index], fields[index + 1]
        if not status or not path:
            continue
        if _is_hidden_source_path(path):
            if path_exclusion_rules.is_excluded_path(path):
                tool_artifacts.append(path)
            continue
        insertions, deletions = line_stats.get(path, (None, None))
        changes.append({
            "path": path, "status": status[:1],
            "insertions": insertions, "deletions": deletions,
        })
    return changes, tool_artifacts


def read_group_changes(
    project_id: str, group_id: str, base_ref: Optional[str] = None, against: Optional[str] = None
) -> dict:
    """Tracked paths changed from the group's recorded floor through its worktree.

    ``base_ref`` names the comparison branch explicitly (see ``_group_diff_context``);
    the response's ``base_branch`` always reports the branch actually compared against.
    ``against="work_base"`` names the group's work base and adds ``merged``: true when nothing
    differs any more and the group was merged there; ``changes`` are then the files its merges brought in.
    """
    base_branch, branch, commit, wt_path, merge_base = _group_diff_context(
        project_id, group_id, base_ref=_requested_base(project_id, group_id, base_ref, against)
    )
    work_base_ref = resolve_group_work_base_ref(project_id, group_id) or base_branch
    work_base = describe_group_work_base(db_git.get_state(group_id))

    changes, tool_artifacts = _diff_changes(wt_path, merge_base)
    # git diff never lists untracked files, so a brand-new file would be
    # absent from the changes list entirely — the exact "edits show up but new files do not"
    # asymmetry the regression reports. Surface each with "?" (git porcelain's untracked marker).
    existing = {change["path"] for change in changes}
    # Untracked debris never reaches _group_untracked_safe (it filters by the same
    # exposure rule), so the artifact channel reads the raw list once more.
    tool_artifacts.extend(
        path for path in _worktree_untracked_paths(wt_path)
        if path_exclusion_rules.is_excluded_path(path)
    )
    for path in _group_untracked_safe(project_id, group_id, branch):
        if path not in existing:
            # A never-added file deletes nothing, so 0 here is a fact, not a guess.
            changes.append({
                "path": path, "status": "?",
                "insertions": _untracked_added_lines(wt_path, path), "deletions": 0,
            })
    merges = [] if against is None or changes else _group_merges(project_id, group_id, wt_path, base_branch)
    if merges:
        changes = _merged_changes(wt_path, merges)
    return {"ok": True, "data": {
        "group_id": group_id, "branch": branch, "commit": commit,
        # the changes viewer titles itself "<branch> ↔ <base>", and
        # the base branch is a project setting the client had no other way to read.
        "base_branch": base_branch, "changes": changes,
        # what the list was actually measured against — the group's work
        # base name and the exact recorded floor commit.
        "work_base_ref": work_base_ref, "scope_base_sha": merge_base,
        "work_base_sha": work_base.get("work_base_sha"),
        "work_base_sync_sha": work_base.get("work_base_sync_sha"),
        "work_base_state": work_base.get("work_base_state"),
        # proposal 3: the list may be collapsed but the count is always visible — nothing is pretended away.
        "tool_artifacts": sorted(set(tool_artifacts)),
        **({} if against is None else {"merged": bool(merges)}),
    }}
