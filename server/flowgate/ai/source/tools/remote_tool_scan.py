"""Remote tool step 5, tree scans: grep and glob.

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

from flowgate.infra.storage.safe_path import (
    resolve_in_root,
    _under_root,
)
from flowgate.ai.source.tools.remote_tool_common import (
    _GREP_FILE_SKIP_BYTES,
    _OpError,
    _SCAN_EXCLUDE_DIRS,
)


def _is_excluded(real: str, base_real: str) -> bool:
    """True when `real` sits inside an excluded directory *below* `base_real`.

    the check is relative to the requested base, not to the source
    root, so pointing a scan AT `.venv` (path=".venv") still scans it — only
    incidental descent into one of these directories is skipped.
    """
    rel = os.path.relpath(real, base_real)
    if rel.startswith(".."):
        return False
    segments = rel.replace("\\", "/").split("/")[:-1]  # directory segments only
    return any(seg in _SCAN_EXCLUDE_DIRS for seg in segments)


def _iter_files(root: Path, base: Path, glob_filter: Optional[str]):
    """Yield (posix_relpath_from_root, abspath) for files under base, jailed to root."""
    root_real = os.path.realpath(str(root))
    base_real = os.path.realpath(str(base))
    candidates = base.glob(glob_filter) if glob_filter else base.rglob("*")
    for cand in candidates:
        real = os.path.realpath(str(cand))
        if not _under_root(real, root_real):
            continue  # symlink escape — skip
        if _is_excluded(real, base_real):
            continue  # dependency/VCS directory — not project source
        if not os.path.isfile(real):
            continue
        rel = os.path.relpath(real, root_real).replace("\\", "/")
        yield rel, real


def _exec_grep(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    base = resolve_in_root(root, body.get("path") or "")
    if base is None:
        raise _OpError(422)
    if not base.is_dir():
        # pathlib's glob/rglob silently yield nothing for a file
        # or a nonexistent path, so a wrong `path` used to look identical to a
        # genuine zero-match search (both `ok:true, total:0`). Mirror _exec_read's
        # precedent (a bad target collapses to 404, whether missing or wrong type).
        raise _OpError(404)
    flags = re.IGNORECASE if body.get("ignore_case") else 0
    pattern = re.compile(body["pattern"], flags)
    max_results = body.get("max_results")
    glob_filter = body.get("glob")

    matches: list[dict] = []
    total = 0
    truncated = False
    # scanning used to continue after max_results was
    # reached so that `total` was an exact full count. That made a max_results=1
    # call walk the entire source root — the measured 40s freeze was exactly such
    # a call, and the cost grew linearly as the repo grew. Stop at the first file
    # that fills the quota instead.
    #
    # `total` therefore changes meaning: it is exact when truncated is False, and a
    # LOWER BOUND (matches counted before the scan stopped) when truncated is True.
    # A truncated response already told the caller the result set was incomplete, so
    # no caller could have been relying on an exact count in that branch.
    for rel, real in _iter_files(root, base, glob_filter):
        try:
            if os.path.getsize(real) > _GREP_FILE_SKIP_BYTES:
                continue
            with open(real, "rb") as fh:
                blob = fh.read()
            if b"\x00" in blob:
                continue  # binary — skip
            text = blob.decode("utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                total += 1
                if max_results is not None and len(matches) >= max_results:
                    truncated = True
                else:
                    matches.append({"file": rel, "line": lineno, "text": line})
        if truncated:
            # Finish the current file (its matches are already counted), then stop
            # walking the tree — the quota is full and every further file is pure cost.
            break
    return ({"matches": matches, "total": total, "truncated": truncated}, None)


def _exec_glob(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    base = resolve_in_root(root, body.get("path") or "")
    if base is None:
        raise _OpError(422)
    if not base.is_dir():
        # same silent-zero defect as _exec_grep, same fix.
        raise _OpError(404)
    root_real = os.path.realpath(str(root))
    base_real = os.path.realpath(str(base))
    paths: list[str] = []
    for cand in sorted(base.glob(body["pattern"])):
        real = os.path.realpath(str(cand))
        if not _under_root(real, root_real):
            continue
        if _is_excluded(real, base_real):
            continue  # dependency/VCS directory — not project source
        rel = os.path.relpath(real, root_real).replace("\\", "/")
        paths.append(rel)
    return ({"paths": paths, "total": len(paths)}, None)
