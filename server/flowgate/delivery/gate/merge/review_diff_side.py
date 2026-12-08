"""One side of a single-file diff read from a commit or from disk (moved from ``review``; imports nothing from it)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.refs import _cat_file_blob_head, _cat_file_size, _ls_tree_entry


BLOB_MAX_RETURN_BYTES = 1048576    # 1 MiB blob content cap; over → truncated=true
BLOB_BINARY_SNIFF_BYTES = 8000     # NUL-scan window for binary detection (git heuristic)


def _diff_side_payload(head: bytes, size: int) -> dict:
    """One side of a diff from raw bytes. Binary sniff / 1 MiB cap mirror read_group_blob:
    a diff of a binary or oversize file must degrade to a flag, never to a wall of
    replacement characters."""
    if b"\x00" in head[:BLOB_BINARY_SNIFF_BYTES]:
        return {"exists": True, "binary": True, "truncated": False, "size": size, "content": None}
    truncated = size > BLOB_MAX_RETURN_BYTES
    body = head[:BLOB_MAX_RETURN_BYTES] if truncated else head[:size]
    return {
        "exists": True, "binary": False, "truncated": truncated, "size": size,
        "content": body.decode("utf-8", errors="replace"),
    }


def _diff_side_missing() -> dict:
    """The absent side of an add (no old) or a delete (no new)."""
    return {"exists": False, "binary": False, "truncated": False, "size": 0, "content": None}


def _diff_side_from_commit(base_root: Path, commit: Optional[str], path: str) -> dict:
    """Blob content of ``path`` in ``commit``; missing path/commit → the absent side."""
    if not commit:
        return _diff_side_missing()
    entry = _ls_tree_entry(base_root, commit, path)
    if entry is None or entry[0] != "blob":
        return _diff_side_missing()
    sha = entry[1]
    size = _cat_file_size(base_root, sha)
    return _diff_side_payload(_cat_file_blob_head(base_root, sha, BLOB_MAX_RETURN_BYTES), size)


def _diff_side_from_disk(root: Path, path: str) -> dict:
    """Working-tree content of ``path`` under ``root``, containment-checked.

    Mirrors _read_group_untracked_blob's resolve+relative_to guard so a symlink or a
    crafted path can never read outside the checkout; anything unreadable is reported
    as the absent side (i.e. "deleted"), never as a 500."""
    try:
        root_resolved = root.resolve()
        file_path = (root_resolved / path).resolve()
        file_path.relative_to(root_resolved)
    except (ValueError, OSError):
        return _diff_side_missing()
    if not file_path.is_file():
        return _diff_side_missing()
    try:
        size = file_path.stat().st_size
        with open(file_path, "rb") as handle:
            head = handle.read(BLOB_MAX_RETURN_BYTES)
    except OSError:
        return _diff_side_missing()
    return _diff_side_payload(head, size)


def _diff_status(old: dict, new: dict, path: str) -> str:
    """git --name-status letter for the pair. Neither side existing is a 404: the
    caller asked about a path that is neither in the old snapshot nor on disk."""
    if not old["exists"] and not new["exists"]:
        raise GitServiceError(404, "not_found", f"path '{path}' not found")
    if not old["exists"]:
        return "A"
    if not new["exists"]:
        return "D"
    return "M"
