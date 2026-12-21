"""Why a group's source root did not resolve to its worktree, and which source paths the group explorer hides.

Split out of ``review.py``, which imports these names back and re-exports them. This module imports
nothing from ``review``.
"""
from __future__ import annotations

from flowgate.ai.source import path_exclusion_rules


# B: every reason the worktree is NOT used. The fallback itself is
# intended design; what was missing is any record of WHICH condition fired, so a
# "tests ran in main" report could never be confirmed or refuted after the fact.
# These constants are persisted (test_runs.source_root_kind) and rendered in TSR.
SRC_ROOT_WORKTREE = "worktree"
SRC_ROOT_NO_GROUP = "no_group_context"
SRC_ROOT_INTEGRATION_OFF = "git_integration_off"
SRC_ROOT_NO_STATE = "no_group_git_state"
SRC_ROOT_UNREGISTERED = "worktree_unregistered"
SRC_ROOT_NO_BRANCH = "state_branch_empty"
SRC_ROOT_NO_PROJECT_NAME = "project_name_missing"
SRC_ROOT_DIR_MISSING = "worktree_dir_missing"
# the directory is there but it is a corpse — an interrupted
# `worktree remove` took its `.git` link and most of its content with it. Distinct
# from *_dir_missing because the failure looks nothing alike in a TSR: the suite
# runs, finds a tree with its test files but not its modules, and reports import
# errors that read like product bugs.
SRC_ROOT_DIR_BROKEN = "worktree_dir_broken"
SRC_ROOT_ERROR = "resolution_error"


def _is_hidden_source_path(path: str) -> bool:
    """Group-explorer exposure rule (shared by tree/changes/blob).

    proposal 3: this used to be a *second*, hand-rolled rule that disagreed
    with the submission check — it hid ``server/.test-tmp-0313/...`` while
    ``tr_scope_service`` demanded those same 261 paths be reported. The shared rule
    in ``path_exclusion_rules`` is now the base, so a path the explorer hides as
    "tool debris" is one the submission check also drops.

    The one addition on top of the shared rule is a nested dotfile
    (``server/.env.local``): the shared rule deliberately keeps those reportable so a
    genuinely edited ``client/src/.eslintrc.json`` is still cross-checked, but the
    explorer must not serve a secret-shaped file through the blob/write endpoints.
    That direction is safe — it never hides debris the check would then demand.
    The repository's own policy files (``.gitattributes`` …) are not secret-shaped and
    are committed by ``git add -u``, so they stay visible.
    """
    if path_exclusion_rules.is_excluded_path(path):
        return True
    if path_exclusion_rules.is_repo_config_file(path):
        return False
    return path.split("/")[-1].startswith(".")
