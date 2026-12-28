"""Deleting inside directories whose owner has no write access (a Go module cache makes its own read-only)."""
from __future__ import annotations

import os
import stat
from pathlib import Path

_OWNER_DELETE = stat.S_IWUSR | stat.S_IXUSR


def make_parent_writable(path, tree) -> bool:
    """Give the owner the access to the directory holding *path* that deleting *path* needs.

    Only for a directory that is *tree* or inside it and is reached from *tree* through no link.
    True when the access was added, so the delete is worth one more try. False when nothing was
    changed: the directory is outside *tree*, a link is on the way, the owner already has the
    access (the delete failed for another reason) or the directory belongs to someone else.
    """
    parent = Path(os.path.abspath(str(path))).parent
    top = Path(os.path.abspath(str(tree)))
    if parent != top and top not in parent.parents:
        return False
    try:
        current = parent
        while stat.S_ISDIR(os.lstat(current).st_mode):
            if current == top:
                break
            current = current.parent
        else:
            return False
        mode = stat.S_IMODE(os.lstat(parent).st_mode)
        if mode & _OWNER_DELETE == _OWNER_DELETE:
            return False
        os.chmod(parent, mode | _OWNER_DELETE)
    except OSError:
        return False
    return True
