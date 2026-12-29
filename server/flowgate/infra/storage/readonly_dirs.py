"""Owner access to directories that must be deleted.

A Go module cache makes its own directories read-only, and a directory can lose its read or
search access altogether: its owner may not empty it then, but may give the access back. Access
is only ever added, so a delete that still fails leaves nothing harder to delete than before.
POSIX only; on Windows nothing is changed and every answer is False.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path


def allow_owner(*directories) -> bool:
    """Give the owner full access to each of *directories*, in that order. True when any was changed.

    A link, a missing path and a directory of someone else are passed over.
    """
    if os.name == "nt":
        return False
    changed = False
    for directory in directories:
        try:
            st = os.lstat(directory)
            if not stat.S_ISDIR(st.st_mode) or st.st_mode & stat.S_IRWXU == stat.S_IRWXU:
                continue
            os.chmod(directory, stat.S_IMODE(st.st_mode) | stat.S_IRWXU)
            changed = True
        except OSError:
            continue
    return changed


def allow_owner_in_tree(tree) -> bool:
    """``allow_owner`` for *tree* and every directory below it; no link is followed. True when any
    was changed, so a delete that failed is worth one more try."""
    if os.name == "nt" or os.path.islink(tree):
        return False
    changed = False
    pending = [Path(tree)]
    while pending:
        directory = pending.pop()
        changed = allow_owner(directory) or changed
        try:
            with os.scandir(directory) as entries:
                pending.extend(Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False))
        except OSError:
            continue
    return changed
