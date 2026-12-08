"""Per-file facts of a conflict session: line-ending helpers, how each file conflicts
(``conflict_kinds``) and the path forms git reports.

Split out of ``conflict.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.conflict`` still exports them. This module must not import
``conflict`` (that would add an import cycle).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional


def _majority_eol(data: bytes) -> str:
    return "crlf" if data.count(b"\r\n") * 2 > data.count(b"\n") else "lf"


def _encode_eol(content: str, eol: str) -> bytes:
    text = content.replace("\r\n", "\n")
    if eol == "crlf":
        text = text.replace("\n", "\r\n")
    return text.encode("utf-8", errors="surrogateescape")


# `git merge-file` reports the number of conflicts as its exit status, capped at 127.
_MERGE_FILE_MAX_CONFLICT_EXIT = 127


# F161-2: how each session file conflicts, kept on the session. ``ours`` is the worktree's HEAD.
CONFLICT_KINDS_KEY = "conflict_kinds"
DELETED_PATHS_KEY = "deleted_paths"
KIND_BOTH, KIND_DELETED_OURS, KIND_DELETED_THEIRS = "both", "deleted_ours", "deleted_theirs"
DELETE_RESOLVABLE_KINDS = (KIND_DELETED_OURS, KIND_DELETED_THEIRS)


_UNMERGED_XY = frozenset(("DD", "AU", "UD", "UA", "DU", "AA", "UU"))
_SIDE_OF_XY = {"DU": KIND_DELETED_OURS, "UD": KIND_DELETED_THEIRS}


def _real_path(path: str) -> str:
    """The real worktree path behind a session row. A group-update session keeps Git's
    ``diff --name-only`` line, which is C-quoted for a non-ASCII or special-character
    name (``core.quotePath``); every other row is already the real path."""
    from flowgate.delivery.gate.merge.branches.manual import _git_unquote
    return _git_unquote(path) or path


def _unmerged_kinds(root: Path) -> dict[str, str]:
    """``{real path: KIND_*}`` of the merge in progress in ``root``; {} when unreadable.
    NUL-separated status, so a quoted name never becomes the key."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        proc = _gs._run_git(["status", "--porcelain=v1", "-z", "--untracked-files=no"],
                            cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    except Exception:  # noqa: BLE001 — a label only
        return {}
    if proc.returncode != 0:
        return {}
    out = proc.stdout.decode("utf-8", "surrogateescape") if isinstance(proc.stdout, bytes) else (proc.stdout or "")
    fields, kinds, i = out.split("\0"), {}, 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        if xy[0] in "RC":
            i += 1  # a rename / copy is followed by its origin path
        if xy in _UNMERGED_XY:
            kinds[path] = _SIDE_OF_XY.get(xy, KIND_BOTH)
    return kinds


def _conflict_kinds(root: Path, paths) -> dict[str, str]:
    """``{session path: KIND_*}`` of the unmerged ``paths`` in ``root``, keyed by the session's
    own spelling and matched on the real Git path (a quoted row and its file are one key)."""
    live = _unmerged_kinds(root)
    kinds = {}
    for path in paths:
        kind = live.get(_real_path(path))
        if kind:
            kinds[path] = kind
    return kinds


def session_conflict_kind(session: Optional[dict], root: Path, path: str) -> Optional[str]:
    """The kind recorded on the session, else read from the worktree (an older session)."""
    from flowgate.delivery.gate.merge import review as _gs
    recorded = _gs.db_git.session_context(session).get(CONFLICT_KINDS_KEY) or {}
    return recorded.get(path) or _conflict_kinds(root, [path]).get(path)


def _git_text(value) -> str:
    return value.decode("utf-8", "surrogateescape") if isinstance(value, bytes) else (value or "")
