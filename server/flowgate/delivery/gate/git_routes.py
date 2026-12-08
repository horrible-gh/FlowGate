"""Git integration API.

GET/PUT/DELETE /api/v1/projects/{project_id}/git/config
POST           /api/v1/projects/{project_id}/git/test-connection
GET/POST /api/v1/projects/{project_id}/git/provision
GET            /api/v1/projects/{project_id}/git/status       (0162 P §2)
GET /api/v1/projects/{project_id}/git/branches
GET /api/v1/projects/{project_id}/git/work-base-options (project.document.create)
POST /api/v1/projects/{project_id}/git/branches
DELETE /api/v1/projects/{project_id}/git/branches/{name:path}
GET /api/v1/projects/{project_id}/git/branches/tree (checkout-free ordinary local branch)
GET /api/v1/projects/{project_id}/git/branches/blob (checkout-free ordinary local branch)
POST           /api/v1/projects/{project_id}/git/fetch        (0162 P §3-1)
POST           /api/v1/projects/{project_id}/git/push         (0162 P §3-2)
POST /api/v1/projects/{project_id}/git/cleanup
POST /api/v1/projects/{project_id}/git/base-commit
POST /api/v1/projects/{project_id}/git/base-revert
POST /api/v1/projects/{project_id}/git/base-remove
GET /api/v1/projects/{project_id}/git/diff
GET /api/v1/projects/{project_id}/git/groups/{group_id}/diff
GET/POST       /api/v1/groups/{group_id}/git/finalize
GET /api/v1/groups/{group_id}/git/finalize-target (target preview)
GET /api/v1/groups/{group_id}/git/work-base (recorded floor + audit)
POST /api/v1/groups/{group_id}/git/work-base/confirm (administrator only)
GET/POST /api/v1/projects/{project_id}/git/work-base-backfill (administrator only; GET = dry-run)
POST           /api/v1/groups/{group_id}/git/unmerge
GET            /api/v1/groups/{group_id}/git/merge/{merge_id}/conflicts
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/tr-commit
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/resolve
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/resolve-token
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/hold
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/abort
GET/POST /api/v1/groups/{group_id}/git/merge/{merge_id}/force-cleanup (v02test.0052 the earlier implementation — administrator only; GET = preview)
GET /api/v1/projects/{project_id}/git/merge-abort-failures (v02test.0052 the earlier implementation — administrator only)
GET /api/v1/groups/{group_id}/git/merge/{merge_id}/review
GET /api/v1/groups/{group_id}/git/merge/{merge_id}/review-diff
POST /api/v1/groups/{group_id}/git/merge/{merge_id}/approve (human only)
POST /api/v1/groups/{group_id}/git/merge/{merge_id}/reject (human only)
POST /api/v1/groups/{group_id}/git/merge/{merge_id}/review-message (human only)
POST /api/v1/groups/{group_id}/git/merge/{merge_id}/write-plan-token (item 1 — resolve_conflict worker token only)
GET /api/v1/projects/{project_id}/git/merge (open branch-merge attempts)
GET /api/v1/projects/{project_id}/git/merge/{merge_id} (attempt state)
GET /api/v1/projects/{project_id}/git/merge/{merge_id}/conflicts
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/resolve
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/resolve-token (worker token only)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/ai-resolve (re-invoke resolver)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/abort
GET /api/v1/projects/{project_id}/git/merge/{merge_id}/review
GET /api/v1/projects/{project_id}/git/merge/{merge_id}/review-diff
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/approve (human only)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/reject (human only)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/review-message (human only)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/write-plan-token (worker token only)

RBAC (common): repository settings and base-branch management = project.settings.read / project.settings.edit;
branches, changes and diffs = project.git.read; work-branch commits and work-base changes =
project.git.write; merging into a base branch, conflict handling and merge review = project.git.merge.
Group-scoped routes resolve the project from the group_id prefix and check the
same keys manually (require_permission needs a path param named project_id).
Errors follow the source-mode envelope {"ok": false, "error": {code, message}}.
"""
from __future__ import annotations

import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.decorators import _has_permission, require_permission
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.review import review_package as review_package_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.ai.source.auth_outbound import verify_bearer
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.infra.git.credentials import git_error_envelope
from flowgate.delivery.gate.merge.finalize import target as git_merge_target
from flowgate.delivery.gate.merge.branches import merge as git_branch_merge
from flowgate.delivery.gate.git_routes_common import (
    router,
    _UUID_RE,
    _error_response,
    _guard,
    _check_group_permission,
    _user_id,
)
from flowgate.delivery.gate.git_routes_project import (
    get_git_config,
    GitConfigPut,
    put_git_config,
    delete_git_config,
    GitTestBody,
    test_git_connection,
    get_git_provision,
    post_git_provision,
    BranchCreateBody,
    MergeEndpointIdentity,
    BranchMergeBody,
    get_git_branches,
    get_git_work_base_options,
    BranchImportBody,
    post_import_remote_branch,
    post_git_branch,
    post_git_branch_merge,
    delete_git_branch,
    DefaultMergeTargetBody,
    put_git_default_merge_target,
    get_local_branch_tree,
    get_local_branch_blob,
    get_git_status,
    post_git_fetch,
    GitPushBody,
    post_git_push,
    post_git_cleanup,
    BaseCommitBody,
    post_git_base_commit,
    BaseRevertBody,
    post_git_base_revert,
    BaseRemoveBody,
    post_git_base_remove,
)
from flowgate.delivery.gate.git_routes_group import (
    get_group_branch_tree,
    get_group_review_package,
    get_group_branch_changes,
    get_base_file_diff,
    get_group_file_diff,
    get_group_branch_blob,
    get_group_finalize_state,
    post_group_update_from_base,
    post_worktree_update_from_base,
    post_worktree_reconstruct,
    GroupUntrackedBody,
    _group_untracked_recover,
    post_group_untracked_commit,
    post_group_untracked_revert,
    post_group_untracked_remove,
    FinalizeBody,
    post_group_finalize,
    get_group_finalize_target,
    get_group_work_base,
    WorkBaseConfirmBody,
    post_group_work_base_confirm,
    get_work_base_backfill,
    post_work_base_backfill,
    UnmergeBody,
    post_group_unmerge,
)
from flowgate.delivery.gate.git_routes_merge import (
    get_merge_conflicts,
    ResolveSupersede,
    ResolveChunk,
    ResolveCompanion,
    ResolveFile,
    ResolveBody,
    ResolveBodyHuman,
    post_merge_resolve,
    post_merge_resolve_token,
    post_merge_hold,
    post_merge_abort,
    get_merge_force_cleanup,
    post_merge_force_cleanup,
    get_merge_abort_failures,
    post_tr_conflict_commit,
    _review_group_parts,
    _resolve_conflict_mention_builder,
    _CONFLICT_KINDS_TEXT,
    _conflict_kinds_section,
    _start_resolve_conflict_run,
    get_merge_review,
    get_merge_review_diff,
    RecoveryBody,
    get_merge_recovery,
    _recovery_action,
    post_merge_recovery_retry,
    post_merge_recovery_abort,
    ApproveBody,
    post_merge_review_approve,
    RejectBody,
    post_merge_review_reject,
    ReviewMessageBody,
    post_merge_review_message,
    WritePlanAnchor,
    WritePlanOperation,
    WritePlanBody,
    post_merge_write_plan_token,
)
from flowgate.delivery.gate.git_routes_branch_merge import (
    _branch_merge_project_run_key,
    _start_branch_merge_resolve_run,
    _branch_merge_starter,
    _worker_token_for_branch_merge,
    get_branch_merge_attempts,
    get_branch_merge_attempt,
    get_branch_merge_conflicts,
    post_branch_merge_resolve,
    post_branch_merge_resolve_token,
    BranchMergeAiBody,
    post_branch_merge_ai_resolve,
    post_branch_merge_abort,
    get_branch_merge_review,
    get_branch_merge_review_diff,
    post_branch_merge_approve,
    post_branch_merge_reject,
    post_branch_merge_review_message,
    post_branch_merge_write_plan_token,
)
from flowgate.delivery.gate.git_routes_worktree import (
    WorktreeRequestRoute,
    _worktree_mutations,
    WorktreePathsBody,
    get_group_worktree_status,
    post_group_worktree_stage,
    post_group_worktree_unstage,
    WorktreeCommitBody,
    WorktreeFilesBody,
    post_group_worktree_commit,
    post_group_worktree_revert,
    post_group_worktree_remove,
    CommitSuggestBody,
    post_group_commit_suggest,
    GitExecutionBody,
    get_git_execution,
    post_git_execution,
    _manual_guard,
    ManualMergeBody,
    MergeResultPushBody,
    MergeRollbackBody,
    FetchRefsBody,
    get_group_manual_merge,
    post_group_manual_merge,
    get_group_merge_result,
    post_group_merge_result_push,
    get_group_merge_rollback,
    post_group_merge_rollback,
    post_git_fetch_refs,
)
