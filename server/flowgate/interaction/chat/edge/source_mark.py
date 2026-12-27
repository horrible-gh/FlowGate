"""A short mark of the state of a Flow's work folder, to tell whether a call left the source as it found it.

The mark covers the current commit and every change that is not committed: the path, content and executable bit of each
changed or new file, a deleted one as deleted. Files Git ignores are left out; new files the commit leaves out as tool
debris are in. Only ``git status`` and the changed files are read, never the whole folder.
"""
from __future__ import annotations

import hashlib
import logging
import os
import stat
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)
_CHUNK = 1024 * 1024


def take(group_id: Optional[str]) -> Optional[str]:
    """The mark of the Flow's work folder now; None without Git, without a folder or when it cannot be read."""
    from flowgate.interaction.chat.runtime import commit
    if not group_id:
        return None
    try:
        root = commit.group_worktree(group_id)
        if root is None:
            return None
        head = commit._gs()._run_git(["rev-parse", "HEAD"], cwd=root)
        status = commit.read_status(root)
        if head.returncode != 0 or status is None:
            return None
        mark = hashlib.sha256((head.stdout or "").strip().encode("utf-8"))
        for path in sorted({*status[0], *status[1]}):
            mark.update(b"\0" + os.fsencode(path) + b"\0" + _state(Path(root) / path).encode("ascii"))
        return mark.hexdigest()
    except Exception:  # noqa: BLE001 -- an unknown state only means that nothing is carried on
        _log.warning("the work folder of %s could not be marked", group_id, exc_info=True)
        return None


def _state(path: Path) -> str:
    """What the changed file at ``path`` is now."""
    try:
        found = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return "deleted"
    if stat.S_ISLNK(found.st_mode):
        return "link:" + hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
    if stat.S_ISDIR(found.st_mode):     # a nested repository: its own commit is not read
        raise IsADirectoryError(path)
    content = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(_CHUNK):
            content.update(chunk)
    return f"{'x' if found.st_mode & 0o100 else '-'}:{content.hexdigest()}"
