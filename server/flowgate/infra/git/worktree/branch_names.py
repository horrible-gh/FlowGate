"""Group, line and legacy worktree branch names.

Moved out of ``service`` unchanged; ``service`` imports these names back, so
``from flowgate.infra.git.worktree.service import worktree_branch_name`` keeps working.
"""
from __future__ import annotations

import re
from typing import Optional

from flowgate.infra.git.branch_namespace import FG_BRANCH_PREFIX
from flowgate.infra.git.credentials import GitServiceError

BRANCH_MAX_LEN = 100


def sanitize_branch(raw: str) -> str:
    s = (raw or "").lower()
    s = re.sub(r"[^a-z0-9._-]", "-", s)
    s = re.sub(r"-{2,}", "-", s)
    s = s.strip("-.")
    s = s[:BRANCH_MAX_LEN]
    if not s or ".." in s or "@{" in s:
        raise GitServiceError(422, "invalid_branch_name", f"cannot derive a branch name from {raw!r}")
    return s


FG_FLOW_PREFIX = FG_BRANCH_PREFIX + "flow/"
FG_LINE_PREFIX = FG_BRANCH_PREFIX + "line/"


def _module_segment(module: str) -> str:
    """``sanitize_branch(module)``; a valid module id it would empty (``-``, ``--``) is kept as it is."""
    try:
        return sanitize_branch(module)
    except GitServiceError:
        if re.fullmatch(r"[a-z0-9_-]{1,%d}" % BRANCH_MAX_LEN, module or ""):
            return module
        raise


def worktree_branch_name(project_id: str, module: str, group_id: str) -> str:
    """A new Flow branch: ``fg/flow/<module>/<number>`` (no project id). A group with a ledger branch keeps it."""
    group_no = (group_id or "").rsplit(".", 1)[-1]
    return f"{FG_FLOW_PREFIX}{_module_segment(module)}/{sanitize_branch(group_no)}"


def legacy_worktree_branch_name(project_id: str, module: str, group_id: str) -> str:
    """The Flow branch name used before ``fg/``: ``<project>_<module>_<number>``."""
    group_no = (group_id or "").rsplit(".", 1)[-1]
    return sanitize_branch(f"{project_id}_{module}_{group_no}")


def _line_stem(flow_branch: str) -> str:
    """What a line branch name has before its ``NN``: ``fg/line/<module>/<number>/`` for ``fg/flow/...``, else
    ``<Flow branch>_``. Lines of ``fg/`` Flows live under ``fg/line/``: Git cannot add refs under an existing ref, and
    the line worktree must not sit inside the Flow worktree."""
    if flow_branch.startswith(FG_FLOW_PREFIX) and len(flow_branch) > len(FG_FLOW_PREFIX):
        return FG_LINE_PREFIX + flow_branch[len(FG_FLOW_PREFIX):] + "/"
    return flow_branch + "_"


def line_branch_name(flow_branch: str, line_no: int) -> str:
    """The branch of line N (N >= 2) of ``flow_branch``."""
    return f"{_line_stem(flow_branch)}{line_no:02d}"


def line_branch_no(flow_branch: str, name: str) -> Optional[int]:
    """The line number (N >= 2) ``name`` stands for, only when it is exactly ``line_branch_name``'s name; else None."""
    if not flow_branch or not name:
        return None
    stem = _line_stem(flow_branch)
    digits = name[len(stem):] if name.startswith(stem) else ""
    if not re.fullmatch(r"[0-9]{2,}", digits):
        return None
    number = int(digits)
    return number if number >= 2 and line_branch_name(flow_branch, number) == name else None


def line_branch_pattern(flow_branch: str) -> str:
    """``for-each-ref`` pattern listing the candidates for ``flow_branch``'s line branches (filter with
    ``line_branch_no``)."""
    return f"refs/heads/{_line_stem(flow_branch)}*"
