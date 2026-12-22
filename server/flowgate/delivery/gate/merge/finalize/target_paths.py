"""Deterministic managed merge-target workspace paths: the workspace key of a branch, the owner marker folder in
the base repository's git common dir, the folder a merge runs in, and the owner marker reader.

Split out of ``target.py``, which imports these names back and re-exports them. This module imports
nothing from ``target``.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError

# Managed target workspace layout. The merge folder of an ordinary branch is that branch's own
# source folder (``src_root(project_name, branch)``). Its owner marker never sits in ``src``: it lives
# in the base repository's git common dir under ``flowgate/merge_targets/<workspace_key>/``. A
# base-target branch merge cannot use the base branch's source folder (that is the shared base
# checkout), so its temporary detached folder is ``DETACHED_TREE`` next to its marker.
MERGE_TARGETS_DIR = ("flowgate", "merge_targets")
DETACHED_TREE = "detached"
OWNER_MARKER = "owner.json"
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SLUG_MAX = 40
_DIGEST_LEN = 16


# ── Deterministic managed workspace path ─────────────────────────────────────

def workspace_key(branch: str) -> str:
    """Filesystem-safe, collision-free directory name for one target branch.

    ``<slug>-<sha256(branch)[:16]>``: the slug keeps the path readable (``/``,
    unicode and every other character outside ``[A-Za-z0-9._-]`` fold to ``_``),
    and the digest of the FULL, unmodified name keeps two branches that fold to the
    same slug (``a/b`` vs ``a_b``) apart. The slug never contains a separator and
    never starts with a dot, so the key cannot escape its parent directory."""
    digest = hashlib.sha256(branch.encode("utf-8")).hexdigest()[:_DIGEST_LEN]
    slug = _SLUG_RE.sub("_", branch).strip("._-")[:_SLUG_MAX].strip("._-") or "branch"
    return f"{slug}-{digest}"


# base checkout path -> its git common dir, as ``git rev-parse --git-common-dir`` answered.
_COMMON_DIRS: dict[str, Path] = {}


def _git_common_dir(project_id: str) -> Path:
    """The git common dir of the project's base repository (``git rev-parse --git-common-dir``
    run in the base checkout). Remembered per base checkout path once git answered; while git
    cannot answer, the checkout's own ``.git`` (the common dir of a primary checkout) is used
    and nothing is remembered."""
    from flowgate.delivery.gate.merge import review as _gs
    base_root = _gs._base_root_of(project_id)
    if base_root is None:
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    key = str(base_root)
    known = _COMMON_DIRS.get(key)
    if known is not None and known.is_dir():
        return known
    try:
        proc = _gs._run_git(["rev-parse", "--git-common-dir"], cwd=base_root)
        out = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    except Exception:  # noqa: BLE001 -- an unreadable checkout falls back to its .git path
        out = ""
    if not out:
        return base_root / ".git"
    common = (base_root / out).resolve()
    _COMMON_DIRS[key] = common
    return common


def marker_dir(project_id: str, branch: str) -> Path:
    """``<git common dir>/flowgate/merge_targets/<workspace_key>``: where ``branch``'s owner marker
    (and the detached folder of a base-target merge) lives.

    Outside ``{storage}/src`` and outside the OS temp directory; recomputable from
    (project, branch) alone after a restart."""
    root = _git_common_dir(project_id).joinpath(*MERGE_TARGETS_DIR)
    path = root / workspace_key(branch)
    # the marker folder itself is never a link: its marker and detached folder are removed through it.
    if path.is_symlink() or root.resolve() not in path.resolve().parents:
        raise GitServiceError(422, "invalid_request", "unsafe merge target workspace path")
    return path


def merge_tree_dir(project_id: str, branch: str, *, detached: bool = False) -> Path:
    """The folder a merge into ``branch`` runs in.

    An ordinary branch merges in its own source folder, ``src_root(project_name, branch)``
    (the folder is the branch's dedicated worktree, kept between merges). A base-target
    branch merge (``detached``) merges in ``DETACHED_TREE`` under :func:`marker_dir`, because
    the base branch's source folder is the shared base checkout. The folder must stay inside
    the area ``src_root`` puts branch folders in, and the shared base checkout is never
    returned. The detached folder must be a real folder directly inside the marker folder:
    a link there (or anything resolving elsewhere) is refused, so preparing and removing it
    never reaches outside the marker folder."""
    if detached:
        wdir = marker_dir(project_id, branch)
        path = wdir / DETACHED_TREE
        if path.is_symlink() or path.resolve().parent != wdir.resolve():
            raise GitServiceError(422, "invalid_request", "unsafe merge target workspace path")
        return path
    from flowgate.delivery.gate.merge import review as _gs
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(409, "invalid_state", "project name is not available")
    parts = branch.split("/")
    if not branch or any(part in ("", ".", "..") for part in parts):
        raise GitServiceError(422, "invalid_request", "unsafe merge target workspace path")
    path = _gs.src_root(project_name, branch)
    root = path
    for _ in parts:
        root = root.parent
    resolved = path.resolve()
    if root.resolve() not in resolved.parents:
        raise GitServiceError(422, "invalid_request", "unsafe merge target workspace path")
    base_root = _gs._base_root_of(project_id)
    if base_root is not None and resolved == base_root.resolve():
        raise GitServiceError(422, "invalid_request", "the base checkout is not a merge target workspace")
    return path


def read_owner_marker(wdir: Path) -> Optional[dict]:
    """The marker dict, ``None`` when absent, ``{"_invalid": True}`` when unreadable."""
    marker = wdir / OWNER_MARKER
    try:
        if not marker.exists():
            return None
        data = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:
        return {"_invalid": True}
    return data if isinstance(data, dict) else {"_invalid": True}
