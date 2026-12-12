"""Git integration service.

Bridges FlowGate projects and remote Git repositories:

  - per-project config + reversibly-encrypted credentials
  - connection test (ls-remote, the earlier implementation)
  - base-slot provisioning: clone into an empty slot, or LOSSLESS adopt of an
    occupied slot + last-attempt ledger + manual trigger
    
  - per-group branch/worktree provisioning (·; hooks H1/H2)
  - effective source-root resolution for workers (the earlier implementation — fallback first:
    a non-integrated project NEVER changes behavior)
  - finalize state machine merge/push/wait, conflict sessions
    and the project-level git mutex (DB-backed)

Secret invariant: the plaintext secret never appears in responses,
logs, git argv, or repository URLs. Git authentication is injected via a
one-shot ASKPASS helper whose values travel in child-process env vars; stderr
is scrubbed before storage/return.
"""
from __future__ import annotations

import base64
import hashlib
import importlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Optional, Sequence

from Crypto.Cipher import AES as _AES

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_documents
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.gate.repository.git_integration import (  # pure session readers
    MERGE_REVIEW_SESSION_KINDS as _MERGE_REVIEW_KINDS,
    is_branch_merge_session as _is_branch_merge_session,
    session_owner_type as _session_owner_type,
    session_project_id as _session_project_id_of,
)
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.ai.invoke.repository import project_ai_leases as db_project_ai_leases
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.account.settings.repository import system_settings as db_settings
from flowgate.workspace.terminal.repository import terminal_cleanup_snapshots as db_terminal_cleanup
from flowgate.delivery.report.repository import tr_commit_ledger as db_tr_ledger
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.ai.source import path_exclusion_rules
from flowgate.delivery.gate.publish import approval_intent
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git import preserve
from flowgate.delivery.gate.merge.finalize import reconcile_plan
from flowgate.delivery.gate.merge import review_messages
from flowgate.infra.storage.paths import get_storage_root, src_root

_log = logging.getLogger(__name__)

# ── Parameters ─────────────────────────────────────────────────────

GIT_TEST_TIMEOUT_SEC = 15
GIT_NET_TIMEOUT_SEC = 120
# Group branch file explorer — checkout-free ref/tree/blob reads.
GIT_READ_TIMEOUT_SEC = 15          # local ls-tree / cat-file timeout (no network)
from flowgate.delivery.gate.merge.review_diff_side import (
    BLOB_MAX_RETURN_BYTES, BLOB_BINARY_SNIFF_BYTES, _diff_side_payload, _diff_side_missing,
    _diff_side_from_commit, _diff_side_from_disk, _diff_status,
)

from flowgate.delivery.gate.merge.commit import (
    COMMIT_SUBJECT_MAX,
    FINALIZE_ARTIFACT_LIST_MAX,
    FIXED_FALLBACK_SUBJECT,
    TR_FALLBACK_SUBJECT,
    _absorb_worker_edits,
    _artifact_payload,
    _cancel_prelock_gate,
    _ledger_group_by_merge_sha,
    _merge_commit_subject,
    _revert_one,
    _stage_worker_edits,
    _translate_guard,
    _try_translate,
    build_auto_commit_message,
    cancel_blocking_dirty,
    cancel_body,
    cancel_group_status,
    cancel_subject,
    close_cancel_session,
    conventional_subject,
    create_tr_commit,
    derive_commit_type,
    is_conventional_subject,
    open_cancel_session,
    open_terminal_reopen_session,
    reapply_body,
    reapply_subject,
    reapply_tr_commit,
    resolve_commit_message,
    restore_after_failed_revert,
    revert_tr_commit,
    uncommit_tr_suffix,
)


SESSION_ACTION_DEFAULT = "merge"
# L — group git status subsets.
PENDING_STATUSES = ("awaiting_choice", "waiting", "conflict")  # "finalize pending"
# "merging" is a transient state: recorded, but its transition is not broadcast
# (it would flicker the badge n→n-1→n before the terminal event lands, L §2.3).
TRANSIENT_STATUSES = ("merging",)
# terminal statuses whose slot leftovers
# (worktree dir, local work branch, ledger registration) are cleanup targets.
CLEANUP_STATUSES = ("merged", "pushed")

# Identity for commits the SERVER makes (auto-commit / merge commits). Without
# an explicit identity `git commit` fails on hosts with no global user config.
# This is the COMMITTER (and the author fallback) — it stays "FlowGate" because the
# server really is what ran the commit.
_GIT_IDENT = ["-c", "user.name=FlowGate", "-c", "user.email=flowgate@localhost"]


from flowgate.infra.git.credentials import (
    GitServiceError,
    _author_env_for,
    _author_env_from_cfg,
    _get_current_key,
    _key_file_path,
    _load_key_material,
    _load_secret_for,
    _scrub,
    decrypt_secret,
    encrypt_secret,
    mask_secret,
)


# ── Branch naming ────────────────────────────────────────────────


def _project_of_group(group_id: str) -> str:
    return (group_id or "").split(".", 1)[0]


from flowgate.infra.git.command import git_failure_cause
from flowgate.infra.git.locks.instance_registry import current_instance_id
from flowgate.infra.git.command import (
    GIT_LOCAL_TIMEOUT_SEC,
    _run_git,
    _write_askpass,
    git_available,
)


# ── SSE emission (· events) ────────────────────────────────────────

def _emit(event_type: str, project: str, group_id: Optional[str], payload: dict) -> None:
    """Best-effort FlowEvent broadcast; never breaks the calling operation."""
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )

        broadcast_event_threadsafe(FlowEvent(
            event_type=event_type,
            payload=payload,
            audience="*",
            project=project,
            group_id=group_id,
            doc_id=None,
        ))
    except Exception:
        _log.warning("git SSE emit failed (%s)", event_type, exc_info=True)


def _announce_update_session_closed(merge_id, status) -> None:
    """A closed Fetch (group_update) session is announced, whatever closed it.

    An update conflict never writes the group status, so no ``git_pending_changed`` follows its end:
    an abort, a resolve, a failed record or the sweep closed the session silently and a screen that
    read the conflict on ``git_merge_conflict`` (the Flow tab's conflict mark, another browser's Git
    tab) kept showing it. Every close goes through ``db_git.close_session``, so this one listener
    covers them all. Sent after the surrounding transaction commits, so a reader never sees the
    session still open.
    """
    session = db_git.get_session(int(merge_id))
    if session is None or db_git.session_kind(session) != db_git.SESSION_KIND_GROUP_UPDATE:
        return
    group_id = session.get("group_id")
    project_id = _project_of_group(group_id) if group_id else None
    if not project_id:
        return

    def announce() -> None:
        _emit("git_status_changed", project_id, group_id, {
            "project": project_id, "group_id": group_id, "merge_id": int(merge_id),
            "reason": "update_session_closed", "session_status": status,
        })

    from flowgate.infra.db.connection import after_commit
    if not after_commit(announce):
        announce()


if not any(getattr(_cb, "__name__", "") == "_announce_update_session_closed"
           for _cb in db_git._close_listeners):
    db_git.on_session_closed(_announce_update_session_closed)


# ── Project lock ────────────────────────────────────────────────


from flowgate.infra.git.locks.mutex import (
    LOCK_WAIT_SEC,
    base_merge_in_progress,
    guard_base_free,
    guard_group_branch_merge_free,
    open_merge_session_of_project,
)


# ── Base-protection gate (P scenario 3 / L) ────────


from flowgate.delivery.gate.merge.branches.catalog import (
    MergeEndpointIdentity,
    ResolvedSource,
    ResolvedTarget,
    check_branch_delete,
    check_git_operation_in_progress,
    create_branch,
    delete_branch,
    internal_slot_owner,
    list_branches,
    merge_branches,
    resolve_source,
    resolve_target,
    read_local_branch_blob,
    read_local_branch_tree,
    resolve_local_branch_ref,
    validate_new_branch_name,
)


from flowgate.infra.git.config import (
    PROVIDER_VALUES,
    DEFAULT_FINALIZE_ACTION_VALUES,
    _base_root_of,
    _config_view,
    _require_enabled_config,
    _resolve_author,
    _validate_repo_url,
    base_branch_for,
    base_src_root,
    delete_config,
    ensure_origin_matches_config,
    get_config_view,
    save_config,
)


# ── Worktree provisioning (hooks H1/H2) ─────────────────────────

def _project_name(project_id: str) -> Optional[str]:
    row = db_projects.get_by_id(project_id)
    name = (row.get("project_name") or "").strip() if row else ""
    return name or None


# ── Base-slot provisioning: lossless adopt + attempt ledger ─────

from flowgate.infra.git.base.slot import (
    _judge_base_slot,
    _record_attempt,
    _load_attempt_record,
    _provision_failed,
    _adopt,
    _absorb_snapshot,
    _remote_is_empty,
    _remote_lacks_base_branch,
    _bootstrap_empty_remote,
    _provision_base_locked,
    provision_base,
    provision_view,
    provision_manual,
    manual_fetch,
    default_base_commit_message,
    _require_base_checkout,
    _base_commit_locked,
    base_commit,
    _base_revert_locked,
    base_revert,
    base_remove,
)


from flowgate.infra.git.base.group_work import (
    apply_group_work_base_ref,
    change_group_work_base_ref,
    default_work_base_ref_for_new_group,
    group_work_base_locked,
    group_work_base_view,
    list_group_work_base_options,
    locked_group_ids,
    resolve_group_work_base_ref,
    validate_group_work_base_ref,
)
from flowgate.infra.git.base.scope import (
    backfill_project as backfill_group_work_base,
    classify_group as classify_group_work_base,
    confirm_work_base as confirm_group_work_base,
    describe as describe_group_work_base,
    resolve_scope_floor,
)


from flowgate.infra.git.worktree.service import (
    BRANCH_MAX_LEN,
    GIT_WORKTREE_RM_TIMEOUT_SEC,
    sanitize_branch,
    worktree_branch_name,
    _force_rmtree,
    ensure_worktree,
    TRANSIENT_WORKTREE_FAILURES,
    take_worktree_failure_reason,
    _ensure_worktree_locked,
    _worktree_start_point,
    _emit_worktree_ready,
    _emit_worktree_failed,
    _fail_worktree,
    ensure_worktree_async,
    _has_legacy_source_history,
    ensure_initial_group_source_sync,
    _is_group_disposed,
    _abort_disposed_merge_session,
    _cleanup_group_slot,
)


# ── Effective source-root resolution ───────────────────────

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


# ── Finalize state ───────────────────────────────────

from flowgate.delivery.gate.merge.finalize.service import (
    ACTION_VALUES,
    APPROVAL_FINALIZE_ACTIONS,
    ApprovalFinalizeContext,
    DISCARDED_STATUS,
    FINALIZE_AUX_CHOICES,
    FINALIZE_MAIN_CHOICES,
    _auto_discard_group,
    _decide_pending_transition,
    _finalize_context,
    _finalize_result,
    _group_ac_doc_id,
    _group_ac_doc_ids,
    _group_has_changes,
    _merge_commit_landed,
    _resolve_pending_noop,
    approval_git_in_flight,
    group_finalize_is_noop,
    NOOP_CONVERGEABLE_STATUSES,
    _group_root_wf_done,
    _groups_root_wf_done,
    _tracked_merge_blockers,
    _untracked_merge_blockers,
    _validate_approval_context,
    finalize,
    get_finalize_state,
    group_update_untracked_recover,
    manual_push,
    precheck_approve_git_action,
    precheck_approve_git_target,
    finish_terminal_reopen,
    raise_if_git_session_blocks_reopen,
    realize_wf_done_transition,
    reopen_group_git,
    run_approve_git_action,
    complete_approve_git_action,
    unmerge,
    update_from_base,
)


# ── Group branch file explorer: checkout-free ref/tree/blob ──
#
# Pure read layer. The group worktree shares base_root/.git with the base
# checkout (git worktree add), so a group branch's ref/tree/blob objects can be
# served straight from the shared object store WITHOUT switching a checkout.
# These functions acquire no git_project_lock, never provision a branch, and
# write no DB row — a missing / disabled / unregistered group is a 409.


def resolve_group_ref(project_id: str, group_id: str) -> tuple[Path, str, str]:
    """(base_root, branch, commit) for a group branch. Pure read."""
    cfg = db_git.get_config(project_id)
    if cfg is None or not cfg.get("enabled"):
        raise GitServiceError(
            409, "invalid_state", f"Git integration is not active for group '{group_id}'"
        )
    state = db_git.get_state(group_id)
    if state is None or not state.get("worktree_registered"):
        raise GitServiceError(
            409, "invalid_state", f"Git integration is not active for group '{group_id}'"
        )
    # Guard against a project_id path param that does not own this group: the
    # config was looked up by project_id but the branch by group_id, so a mismatch
    # would resolve the wrong repository.
    if (state.get("project_id") or _project_of_group(group_id)) != project_id:
        raise GitServiceError(
            409, "invalid_state", f"group '{group_id}' does not belong to project '{project_id}'"
        )
    branch = state.get("branch")
    project_name = _project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = src_root(project_name, base_branch)
    if not (base_root / ".git").exists():
        raise GitServiceError(409, "invalid_state", "base checkout is not provisioned")
    if not git_available():
        raise GitServiceError(500, "git_unavailable", "git binary not found on server")
    proc = _run_git(
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC,
    )
    commit = (proc.stdout or "").strip()
    if proc.returncode != 0 or not commit:
        raise GitServiceError(409, "invalid_state", f"branch '{branch}' not found in repository")
    return base_root, branch, commit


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


from flowgate.infra.git.refs import (
    UNTRACKED_LIST_MAX,
    _ahead_of_base,
    _base_ahead_behind,
    _cat_file_blob_head,
    _cat_file_size,
    _commits_present,
    _dirty,
    _dirty_files,
    _full_sha_matches,
    _ignored_paths,
    _is_ancestor,
    _local_commit_count,
    _ls_tree_entry,
    _merge_in_progress,
    _normalize_git_status,
    _parse_name_status_manifest,
    _parse_name_status_z,
    _query_remote_ref,
    _query_remote_ref_detail,
    _ref_exists,
    _remote_base_missing,
    _rev_parse,
    _short_head,
    _unmerged_paths,
    _unmerged_paths_exact,
    _unpushed_commits,
    _unpushed_local_merge_of,
    _untracked_files,
    _validate_blob_path,
    _worktree_untracked_paths,
    probe_worktree_pending_changes,
    _worktree_untracked_summary_for_path,
    worktree_untracked_summary,
)


# ── Single-file change view ─────────────────────────
#
# The backend half of the requirement's complaint that you could only see "a file changed" and never
# "where and how". Option (b) of the review was chosen: the server builds no patch text, only
# serves one path's old/new contents, and the line diff is computed by the engine the client
# already has (useConflictChunks.buildChunkSideDiff). That overlaps cleanly with the existing
# blob reader (read_group_blob) rather than running `git diff` and parsing a patch, and
# switching between unified and split views needs no server round trip.
#
# There are two variants for the reason §4 gives: the base checkout reads the working tree on
# disk, while the group-branch view is checkout-free and must read from git objects.


def read_base_file_diff(project_id: str, path: str) -> dict:
    """old (HEAD blob) / new (working tree) content of one base-checkout file.

    The base file explorer's dirty/untracked markers come from ``project_git_status``
    (HEAD vs the checkout on disk), so the diff must be measured over exactly that
    same pair — otherwise a file the tree marks as changed could open with an empty
    diff."""
    _validate_blob_path(path)
    normalized = path.replace("\\", "/")
    cfg = _require_enabled_config(project_id)
    project_name = _project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")
    if _is_hidden_source_path(normalized):
        # Same exposure rule as the file tree (dotfiles / *.db are never listed);
        # a path the tree hides must not become readable through the diff view.
        raise GitServiceError(404, "not_found", f"path '{path}' not found")
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = src_root(project_name, base_branch)
    if not (base_root / ".git").exists():
        raise GitServiceError(409, "invalid_state", "base checkout is not provisioned")
    if not git_available():
        raise GitServiceError(500, "git_unavailable", "git binary not found on server")
    head_proc = _run_git(
        ["rev-parse", "--verify", "--quiet", "HEAD"],
        cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC,
    )
    # An empty repository (no HEAD yet) is not an error here — every file simply
    # reads as added.
    head_commit = (head_proc.stdout or "").strip() if head_proc.returncode == 0 else ""
    old = _diff_side_from_commit(base_root, head_commit or None, normalized)
    new = _diff_side_from_disk(base_root, normalized)
    return {"ok": True, "data": {
        "group_id": None, "branch": base_branch, "base_branch": base_branch,
        "commit": head_commit or None, "path": path,
        "status": _diff_status(old, new, path), "old": old, "new": new,
    }}


# ── TR commit cancel ─────

# cancel_lock_wait_sec = 5, deliberately NOT the approval side's 0. An
# approval happens many times an hour and its commit is a by-product, so waiting is
# pure latency; a rewind is a person pressing [Rewind] once and the cancel IS the
# point of that press. Giving up because a finalize held the lock for two seconds
# would hand them a [Retry] button that does nothing new.
CANCEL_LOCK_WAIT_SEC = LOCK_WAIT_SEC


from flowgate.infra.git.rerere_checkpoint import hold as hold_merge

from flowgate.delivery.gate.merge.conflict import (
    TR_CONFLICT_REVIEW_OPEN,
    TR_CONFLICT_REVIEW_RESOLVED,
    _chunk_added_lines,
    _classify_conflict_chunks,
    _conflict_side_dropped,
    _find_subsequence,
    _resolver_run_provider,
    _revert_in_flight,
    _session_context,
    _set_tr_review_state,
    _split_conflict_chunks_with_base,
    abort_merge,
    abort_tr_conflict,
    apply_eol_separation,
    commit_tr_conflict,
    force_cleanup_merge,
    force_cleanup_preview,
    list_abort_failures,
    list_conflicts,
    open_tr_conflict_session,
    resolve_conflict_src_root,
    resolve_conflicts,
    separate_eol_conflicts,
    tr_conflict_review,
    tr_conflict_review_file_diff,
    tr_conflict_session,
)


def _last_line(text: Optional[str]) -> str:
    lines = [l for l in (text or "").strip().splitlines() if l.strip()]
    return lines[-1] if lines else "git command failed"


# ── General-merge review gate ─────
# TR revert/reapply conflicts have stopped at a human commit press since 0332 (see
# TR_CONFLICT_REVIEW_* above); this extends the same stop-and-look principle to an
# ordinary finalize merge, whose resolution used to commit and push itself the
# moment conflict markers were gone. The full state machine lives in the session's
# free-form `context` (no schema change, matching every TR field before it):
#
#   review_state          resolved_pending_review | re_review | applying |
#                         reconciling | completed
#   auto_authority        recorded ONLY by record_auto_authority, from a human's
#                         [Invoke AI] or direct [Submit resolution] press — never from a
#                         resolve/approve/reject request's own fields
#   snapshot_tree/_manifest, base_head, merge_head, expected_remote_head,
#   review_fingerprint    the ONE frozen commit-candidate the human reviews,
#                         approves against, and that is committed verbatim
#   resolver_baseline     {base_head, merge_head} captured at session creation —
#                         a reject re-runs THIS SAME merge to regenerate byte-
#                         identical conflict markers, rather than hand-snapshotting
#                         every conflicted file's raw index stage
#   approval_attempt_id, merge_commit, apply_phase   idempotent approval/push
#   reconciliation_kind, reconcile_next_at, reconcile_attempt_count   push outcome
#                         unknown → durable retry, survives a server restart
#   conversation          human/AI turns exchanged before approval

REVIEW_STATE_PENDING = "resolved_pending_review"
REVIEW_STATE_RE_REVIEW = "re_review"
REVIEW_STATE_APPLYING = "applying"
REVIEW_STATE_RECONCILING = "reconciling"
REVIEW_STATE_COMPLETED = "completed"
REVIEW_PENDING_STATES = (REVIEW_STATE_PENDING, REVIEW_STATE_RE_REVIEW)

REVIEW_FINGERPRINT_VERSION = "flowgate-review-fingerprint-v1"
MAX_CHAT_TURNS = 20
MAX_CHAT_MESSAGE_CHARS = 4000
PUSH_RECONCILE_DELAYS_SEC = (0, 1, 3)
PUSH_RECONCILE_RETRY_INTERVAL_SEC = 60
# Reconciliation kinds a durable worker (§2.8.1) is allowed to keep retrying.
RECONCILE_AUTO_RETRY_KINDS = ("push_remote_unknown", "post_push_cleanup")
# the approved resolution commit could not be pinned/verified under
# refs/flowgate/preserve/. Deliberately NOT auto-retried: nothing is pushed, synced or
# reset until a person re-runs the idempotent preserve.ensure_preserved.
RECONCILE_KIND_PRESERVE_FAILED = "preserve_failed"
# the non-destructive reconcile state machine (git/reconcile_plan.py).
RECONCILE_MAX_CYCLES = reconcile_plan.RECONCILE_MAX_CYCLES            # 5 cycles per round
RECONCILE_MAX_INTEGRATIONS = reconcile_plan.RECONCILE_MAX_INTEGRATIONS  # 2 per round
RECONCILE_BACKOFF_MAX_SEC = reconcile_plan.RECONCILE_BACKOFF_MAX_SEC    # 900
RECONCILE_KIND_PUSH_REMOTE_THIRD = "push_remote_third"
RECONCILE_KIND_AUTH_REQUIRED = "reconcile_auth_required"
RECONCILE_KIND_RETRY_EXHAUSTED = "reconcile_retry_exhausted"
RECONCILE_KIND_RESET_FAILED = "reconcile_reset_failed"
RECONCILE_KIND_LOCAL_STATE_MISMATCH = "reconcile_local_state_mismatch"
# Every kind here waits for a person: review_state=reconciling, reconcile_next_at=None,
# and none of them is in RECONCILE_AUTO_RETRY_KINDS (asserted by the the earlier implementation tests).
RECONCILE_USER_INTERVENTION_KINDS = (
    RECONCILE_KIND_PRESERVE_FAILED, RECONCILE_KIND_PUSH_REMOTE_THIRD,
    RECONCILE_KIND_AUTH_REQUIRED, RECONCILE_KIND_RETRY_EXHAUSTED,
    RECONCILE_KIND_RESET_FAILED, RECONCILE_KIND_LOCAL_STATE_MISMATCH,
)
INTEGRATION_COMMITS_MAX = 20


_FLOWGATE_REPO_ROOT = Path(__file__).resolve().parents[5]
# client_gui is FlowGate's only client (v0.1's client/ is gone); the
# checker script and the compiler packages it imports live there.
_FLOWGATE_CLIENT_DIR = _FLOWGATE_REPO_ROOT / "client_gui"
_SYNTAX_CHECK_SCRIPT = _FLOWGATE_CLIENT_DIR / "scripts" / "git-review-syntax-check.mjs"
_NODE_SYNTAX_CHECK_TIMEOUT_SEC = 20


def _run_node_syntax_check(ext: str, text: str) -> Optional[dict]:
    """Real-parser syntax check for JS/TS/CSS/SCSS/Vue:
    shells out to ``client_gui/scripts/git-review-syntax-check.mjs``, which parses
    ``text`` with the SAME compiler packages the client build already depends on
    (typescript's no-emit `transpileModule`, `@vue/compiler-sfc`, `postcss`,
    `@babel/parser`) — a real ECMAScript/TypeScript/Vue-SFC/CSS grammar check,
    not a delimiter-balance heuristic. Runs against THIS server's own
    ``client_gui/node_modules`` (``cwd=_FLOWGATE_CLIENT_DIR``), never the reviewed
    project's own checkout — ``text`` goes over stdin and nothing touches disk,
    so this works for any target project regardless of whether it has a JS
    toolchain of its own. Returns ``None`` on success, or
    ``{"line": int | None, "message": str}`` on the first syntax error."""
    node = shutil.which("node")
    if not node:
        return {"line": None, "message": "node executable not found on PATH — cannot run the real syntax checker"}
    try:
        proc = subprocess.run(
            [node, str(_SYNTAX_CHECK_SCRIPT)],
            input=json.dumps({"ext": ext, "content": text}),
            capture_output=True, text=True, encoding="utf-8",
            cwd=str(_FLOWGATE_CLIENT_DIR), timeout=_NODE_SYNTAX_CHECK_TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"line": None, "message": f"syntax checker subprocess failed: {exc}"}
    try:
        payload = json.loads(proc.stdout or "{}")
    except ValueError:
        detail = (proc.stderr or proc.stdout or "").strip()[:500]
        return {"line": None, "message": f"syntax checker returned invalid output: {detail}"}
    if payload.get("ok"):
        return None
    return {"line": payload.get("line"), "message": payload.get("message") or "syntax error"}


def _git_hash_object_write(base_root: Path, content: bytes) -> str:
    """Writes ``content`` as a new blob, byte-exact — a raw-bytes subprocess call,
    deliberately NOT routed through ``_run_git`` (whose ``text=True`` UTF-8
    decode/re-encode is safe for valid UTF-8 but must never be trusted with
    arbitrary plan-supplied bytes)."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"], cwd=str(base_root),
            input=content, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=GIT_LOCAL_TIMEOUT_SEC, env=env,
        )
    except FileNotFoundError:
        raise GitServiceError(500, "git_unavailable", "git binary not found on server")
    except subprocess.TimeoutExpired:
        raise GitServiceError(500, "git_error", "hash-object timed out")
    if proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_last_line((proc.stderr or b"").decode("utf-8", "replace")))
    return proc.stdout.decode("ascii", "strict").strip()


def record_auto_authority(group_id: str, merge_id: int, requested_auto: bool) -> None:
    """``record_auto_authority`` — the ONLY place
    ``auto_authority`` is ever written. Called from a human-authenticated request
    at the exact moment a resolution run starts ([Invoke AI]) or a human submits a
    direct [Submit resolution], with THAT request's checkbox value; a worker token's own
    resolve submission never reaches this function.

    A TR revert/reapply conflict silently ignores this call — "does not apply to
    TR sessions" is modeled as a no-op here, not an error, because the
    generic [Invoke AI] start path calls this unconditionally for every
    resolve_conflict invocation and must not regress the pre-existing,
    already-working TR conflict AI-call flow (the earlier implementation completion criteria: no
    regression in the TR/group-update flows)."""
    session = db_git.get_session(merge_id)
    if session is None or session.get("group_id") != group_id:
        raise GitServiceError(404, "review_not_found", f"merge session {merge_id} not found")
    if db_git.session_kind(session) != db_git.SESSION_KIND_MERGE:
        return
    context = db_git.session_context(session)
    context["auto_authority"] = bool(requested_auto)
    db_git.set_session_context(merge_id, context)


# ── Auto-recovery sweep (P scenario 6 / L) ─────────

# sweep-daemon startup flag. Before decomposition this was a git_service global,
# and callers could re-arm the daemon with `git_service._sweep_daemon_started = False`.
# Re-exporting by import only snapshots the value at import time and cannot restore that contract. Keep it here;
# git/cleanup.py reads and writes it through `_gs.`.
_sweep_daemon_started = False

from flowgate.delivery.gate.merge.cleanup import (
    cleanup_disposed_group,
    cleanup_terminal_slots,
    _ttl_expired,
    _emit_auto_aborted,
    _close_orphan,
    _auto_abort_session,
    _sweep_tr_session,
    _sweep_group_update_session,
    merge_session_sweep,
    _open_sessions_after,
    _start_sweep_daemon,
    startup_recovery,
)


# ── Project git status aggregation ──────


from flowgate.infra.git.status import (
    test_connection,
    base_checkout_dirty_status,
    _build_unpushed,
    project_git_status,
)


# ── names that moved to modules importing this one ─────────────────────────────────────
#
# These modules import ``review`` at load time, so importing them here would add an import cycle.
# ``review.<name>`` and ``from ...review import <name>`` load them on first use instead (module
# ``__getattr__``, PEP 562).
_LAZY_EXPORTS = {
    "review_blob": (
        "_REF_PIN_RE", "_read_group_untracked_blob", "read_group_blob", "read_group_file_diff",
    ),
    "review_candidate": (
        "_CONFLICT_OPEN_RE", "_CONFLICT_CLOSE_RE", "has_conflict_markers", "_parse_ls_tree_z",
        "_canonical_encode_manifest", "_compute_review_fingerprint", "_freeze_commit_candidate",
        "_live_candidate_matches_snapshot", "_refreeze_for_re_review",
    ),
    "review_common": (
        "_module_of", "merge_session_owner_args", "merge_route_prefix", "_owner_kw", "_session_project",
        "_one_line_subject", "normalize_subject", "_is_ascii", "_count_pending", "_emit_pending_changed",
        "_set_status", "get_branch_merge_group_claim",
    ),
    "review_complete": (
        "_complete_merge_review", "_finish_reviewed_attempt", "_enter_reconciling",
        "_PRESERVE_VALIDATION_REASONS", "_enter_preserve_failed", "_preserve_gate", "_preserve_reset_gate",
        "_conditionally_push_or_reconcile", "get_merge_recovery", "mutate_merge_recovery",
    ),
    "review_conversation": (
        "get_merge_review", "_conversation_run_detail", "_pending_conversation_view",
        "_materialize_pending_conversation_run", "send_review_message",
    ),
    "review_decision": (
        "approve_merge_review", "reject_merge_review",
    ),
    "review_reconcile": (
        "_reconcile_backoff_seconds", "reconcile_push_session", "_reconcile_cycle",
        "reconcile_due_merge_review_sessions",
    ),
    "review_reconcile_state": (
        "_seconds_from_now_iso", "_iso_is_due", "_SHA40_RE", "_is_sha40", "_reconcile_claim_ok",
        "_reconcile_claim_lost", "_ReconcileRun", "_reconcile_detail", "_reconcile_secret",
        "_prior_push_error", "_enter_user_intervention", "_enter_local_mismatch", "_enter_retry_exhausted",
        "_enter_auth_required", "_reconcile_transient", "_reconcile_ancestry", "_reconcile_local_state",
    ),
    "review_reconcile_steps": (
        "_reconcile_probe", "_reconcile_fetch", "_reconcile_complete", "_reconcile_repush",
        "_reconcile_rewritten", "_integration_tree_problems", "_integration_marker_paths",
        "_integration_problem_paths", "_reconcile_integrate", "_verified_reset", "_handoff_to_human",
    ),
    "review_scope": (
        "collect_scope_changes", "_scope_entries", "collect_scope_changes_at",
    ),
    "review_session": (
        "_review_session_of_owner", "_merge_review_session", "_touch_review_activity",
        "_is_tr_conflict_merge", "_branch_merge_review_fields", "review_conversation_brief",
        "read_merge_review_file_diff",
    ),
    "review_session_git": (
        "_run_session_git", "_NETWORK_GIT_COMMANDS", "_git_subcommand", "_audit_keeps_stderr",
        "GIT_REASON_MAX_CHARS", "_git_reason_line", "MergeAbortResult", "_abort_merge",
        "_record_abort_failure", "_session_claim_require",
    ),
    "review_source_root": (
        "_worktree_link_ok", "_registered_worktrees", "_classify_worktree_dir", "effective_src_root_ex",
        "group_worktree_writable", "effective_src_root",
    ),
    "review_tree": (
        "_tree_sort_key", "_build_tree_nodes", "_group_worktree_path", "_group_untracked_visible",
        "_group_empty_dirs_visible", "_group_empty_dirs_safe", "_group_untracked_safe",
        "_UNTRACKED_STAT_MAX_BYTES", "_untracked_added_lines", "_diff_line_stats", "read_group_tree",
        "_validate_compare_base", "_compare_base_merge_base", "_group_diff_context", "read_group_changes",
    ),
    "review_validate": (
        "_JS_LIKE_EXTENSIONS", "_CSS_LIKE_EXTENSIONS", "_VOID_HTML_ELEMENTS", "_check_html_syntax",
        "_marker_orphans", "_review_markers_are_inherited", "_validate_review_changed_paths",
    ),
    "review_write_plan": (
        "WRITE_PLAN_SCHEMA_VERSION", "MAX_APPLY_OPERATIONS", "_is_test_write_plan_path",
        "_validate_write_plan_path", "_decode_write_plan_bytes", "_validate_write_plan_structure",
        "_WRITE_PLAN_MAX_SERIALIZED_BYTES", "submit_review_write_plan", "_tree_manifest_map",
        "_count_nonoverlapping", "_build_write_plan_tree", "_restore_write_plan_worktree",
        "_apply_write_plan_locked",
    ),
}
_LAZY_OWNER = {name: module for module, names in _LAZY_EXPORTS.items() for name in names}


def __getattr__(name: str):
    module = _LAZY_OWNER.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__package__}.{module}"), name)
    globals()[name] = value
    return value
