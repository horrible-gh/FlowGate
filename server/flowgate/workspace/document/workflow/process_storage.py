"""FlowGate — File tree and storage create of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Any

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.document.workflow.process_helpers import document_write_ports

# Keeps the logger name of process.py, where this code came from.
logger = logging.getLogger("flowgate.workspace.document.workflow.process")


# ── Tree API queries ──────────────────────────────────────────────────────────

_FILE_TREE_NATURAL_RE = re.compile(r"(\d+)")


def _file_tree_sort_key(name: str, is_dir: bool) -> tuple:
    """Sort key for file-tree entries (fix).

    Folders are grouped before files (folders-first convention), and within
    each group entries are ordered case-insensitively with numeric-aware
    ("natural") comparison so that, e.g., ``file2`` precedes ``file10`` and
    ``Zebra`` is not forced ahead of ``apple``. This replaces the previous bare
    ``sorted(os.listdir(...))`` which interleaved folders and files in raw
    Unicode codepoint order — causing numeric/uppercase-named files to float
    above lowercase-named folders.
    """
    parts = _FILE_TREE_NATURAL_RE.split(name.lower())
    # re.split with a capturing group yields text at even indices and digit
    # runs at odd indices; cast digit runs to int for natural ordering.
    natural = [int(part) if i % 2 else part for i, part in enumerate(parts)]
    return (0 if is_dir else 1, natural)


def get_file_tree(project_id: str) -> dict:
    """Return the project's file tree.

    Recursively scan the src/{project_name}/branches/{branch} path (the base checkout, see ``base_src_root``).
    Return an empty node list when the directory does not exist.
    Entries are ordered folders-first, then by natural case-insensitive name
    (see :func:`_file_tree_sort_key`).
    """
    from flowgate.workspace.project.repository import projects as _proj
    from flowgate.delivery.gate.merge import review as git_service

    row = _proj.get_by_id(project_id)
    project_name = (row.get("project_name") or "").strip() if row else ""
    settings = _proj.get_settings(project_id)
    branch = (settings.get("branch") or "main").strip() if settings else "main"

    if not project_name:
        return {"nodes": [], "complete": True, "scan_failures": []}

    # a git-integrated project's base checkout lives under the git
    # base_branch, not project_settings.branch (which stays "main"); resolve it so
    # the base file explorer shows the connected repo's source. A non-integrated or
    # disabled project keeps the settings-branch folder — behaviour unchanged.
    docs_root = str(git_service.base_src_root(project_id, project_name, branch))
    if not os.path.isdir(docs_root):
        return {"nodes": [], "complete": True, "scan_failures": []}

    nodes: list[dict] = []
    node_id = 0
    scan_failures: list[str] = []

    def _list_dir_with_retry(
        path: str, retries: int = 3, delay: float = 0.3, failure_paths: list[str] | None = None,
    ) -> list:
        # (causes 2 and 3): remote/UNC storage can raise a transient
        # OSError/PermissionError mid-walk — a network hiccup, or a worker writing the
        # same directory (Windows sharing violation). The write path already defends
        # against this (storage.filesystem.safe_rename retries on PermissionError); the
        # read/tree path had no such guard and silently swallowed the error, collapsing
        # the tree into an empty/partial result with no diagnostic. Mirror safe_rename's
        # bounded retry+backoff, and only after it is exhausted log a warning and return
        # an empty listing (degrading this subtree, never the whole request).
        last_exc: Exception | None = None
        for attempt in range(retries):
            try:
                with os.scandir(path) as it:
                    return list(it)
            except (OSError, PermissionError) as exc:
                last_exc = exc
                time.sleep(delay * (attempt + 1))
        logger.warning(
            "get_file_tree: could not list %s after %d attempts: %s",
            path, retries, last_exc,
        )
        if failure_paths is not None:
            failure_paths.append(path)
        return []

    def walk_directory(path: str, parent_id: str | None = None) -> None:
        nonlocal node_id

        visible: list[tuple[str, str, bool]] = []
        for entry in _list_dir_with_retry(path, failure_paths=scan_failures):
            name = entry.name
            # Do not expose DB files or hidden items in the tree
            if name.startswith(".") or name.lower().endswith(".db"):
                continue
            try:
                # os.scandir caches the dirent type, so is_dir() usually needs no extra
                # network round-trip (unlike os.path.isdir, which always stat()s).
                is_dir = entry.is_dir()
            except OSError:
                # Transient stat failure on one entry: keep it visible as a file rather
                # than dropping it or aborting the whole walk.
                is_dir = False
            visible.append((name, entry.path, is_dir))

        # Folders-first + natural, case-insensitive ordering.
        visible.sort(key=lambda item: _file_tree_sort_key(item[0], item[2]))

        for entry, full_path, is_dir in visible:
            node_id += 1
            current_id = str(node_id)

            try:
                rel_path = os.path.relpath(full_path, docs_root)
            except ValueError:
                # Windows: relpath across different drives raises ValueError. Fall back
                # to the absolute path rather than 500-ing the entire tree request.
                rel_path = full_path

            if is_dir:
                node: dict[str, Any] = {
                    "id": current_id,
                    "parent_id": parent_id,
                    "type": "folder",
                    "name": entry,
                    "label": entry,
                    "path": rel_path,
                    "permissions": ["read"],
                    "children": [],
                }
                nodes.append(node)
                walk_directory(full_path, current_id)
            else:
                nodes.append({
                    "id": current_id,
                    "parent_id": parent_id,
                    "type": "file",
                    "name": entry,
                    "label": entry,
                    "path": rel_path,
                    "permissions": ["read", "download"],
                })

    walk_directory(docs_root)
    # keep 0283's HTTP-200 partial-success behaviour, but make a
    # retry-exhausted subtree explicit so consumers never mistake this for an
    # authoritative complete snapshot.
    return {
        "nodes": nodes,
        "complete": not scan_failures,
        "scan_failures": [
            {"path": os.path.relpath(path, docs_root), "reason": "scan_failed"}
            for path in scan_failures
        ],
    }


def _storage_create_target(
    project_id: str, parent_path: str, name: str, group_id: str | None
):
    """Resolve where a new file/folder must be created, or return an error dict.

    Returns ``(target_path, None)`` on success and ``(None, error_dict)`` otherwise.

    *group_id* routes the creation into that
    group's live worktree instead of the base checkout, which is what makes "new folder /
    new file" work while a group branch is selected in the explorer. It is
    fail-closed on purpose — a group whose worktree is gone gets an error rather
    than a silent write into the base checkout, matching the src-content contract
    (inbox_routes._editable_source_root). No group_id keeps the base behaviour.
    """
    import re as _re
    from flowgate.workspace.project.repository import projects as _proj
    from flowgate.delivery.gate.merge import review as git_service

    name = name.strip()
    if not name:
        return None, {"status": "error", "message": "Enter a name."}
    if _re.search(r'[/\\:*?"<>|]', name):
        return None, {"status": "error", "message": "The name contains invalid characters."}

    group_id = (group_id or "").strip() or None
    if group_id:
        group = db_groups.get_by_id(group_id)
        if group is None or group.get("project_id") != project_id:
            return None, {"status": "error", "message": "Group not found in this project."}
        root, reason = git_service.effective_src_root_ex(project_id, group_id)
        if root is None:
            return None, {
                "status": "error",
                "message": f"Group worktree is unavailable ({reason}); nothing was created.",
            }
        docs_root = root.resolve()
    else:
        row = _proj.get_by_id(project_id)
        project_name = (row.get("project_name") or "").strip() if row else ""
        settings = _proj.get_settings(project_id)
        branch = (settings.get("branch") or "main").strip() if settings else "main"
        if not project_name:
            return None, {"status": "error", "message": "Project not found."}
        # create inside the git base_branch checkout when integrated, so a
        # new file/folder lands in the same tree the base file explorer shows.
        docs_root = git_service.base_src_root(project_id, project_name, branch).resolve()

    # parent_path arrives from the request, so it is guarded here rather than
    # trusted to be the tree node path the UI happens to send.
    segments = [seg for seg in (parent_path or "").replace("\\", "/").split("/") if seg]
    if any(seg == ".." for seg in segments):
        return None, {"status": "error", "message": "The parent path is invalid."}
    target = docs_root.joinpath(*segments, name)
    try:
        target.relative_to(docs_root)
    except ValueError:
        return None, {"status": "error", "message": "The parent path is invalid."}

    if target.exists():
        return None, {"status": "error", "message": "An item with the same name already exists."}
    return target, None


def create_storage_folder(
    project_id: str, parent_path: str, name: str, group_id: str | None = None
) -> dict:
    """Create an empty folder inside the src tree (base checkout or group worktree)."""
    target, err = _storage_create_target(project_id, parent_path, name, group_id)
    if err is not None:
        return err

    try:
        target.mkdir(parents=True, exist_ok=False)
    except Exception as e:
        return {"status": "error", "message": str(e)}

    return {"status": "success"}


def create_storage_file(
    project_id: str, parent_path: str, name: str, group_id: str | None = None
) -> dict:
    """Create an empty file inside the src tree (base checkout or group worktree)."""
    group_id = (group_id or "").strip() or None
    if not group_id:
        target, err = _storage_create_target(project_id, parent_path, name, None)
        if err is not None:
            return err
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            document_write_ports.write_gate("paths", [target], lambda: target.touch())
        except Exception as e:
            return {"status": "error", "message": str(e)}
        return {"status": "success"}

    # Keep the established validation/error wording, then repeat the authoritative
    # resolution while holding the project mutex before touching the filesystem.
    _pre_target, err = _storage_create_target(project_id, parent_path, name, group_id)
    if err is not None:
        return err
    segments = [seg for seg in (parent_path or "").replace("\\", "/").split("/") if seg]
    rel = "/".join([*segments, name.strip()])

    from flowgate.delivery.report.tr2 import file_policy as tr2_policy
    try:
        with tr2_policy.general_source_mutation(
            project_id,
            group_id,
            exact_paths=[rel],
            allow_missing_leaf=True,
        ) as mutation:
            target, err = _storage_create_target(project_id, parent_path, name, group_id)
            if err is not None:
                return err
            guarded_target = mutation.exact_targets[0][1]
            if target != guarded_target:
                return {"status": "error", "code": tr2_policy.SOURCE_PATH_ALIAS_NOT_ALLOWED,
                        "message": "Source mutation target changed during validation."}
            try:
                guarded_target.parent.mkdir(parents=True, exist_ok=True)
                document_write_ports.write_gate("paths", [guarded_target], lambda: guarded_target.touch())
            except Exception as e:
                return {"status": "error", "message": str(e)}
    except tr2_policy.Tr2FilePolicyError as exc:
        return {
            "status": "error",
            "code": exc.code,
            "message": (
                "TR2-managed source paths can only be changed through TR2."
                if exc.code == tr2_policy.TR2_MANAGED_FILE
                else "Source mutation path is not allowed."
            ),
            "details": exc.details,
        }
    return {"status": "success"}
