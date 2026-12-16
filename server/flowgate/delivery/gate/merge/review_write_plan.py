"""Anchored write-plan engine of the merge review (moved from ``review``)."""
from __future__ import annotations

import base64
import json
import os
import re
import uuid
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_LOCAL_TIMEOUT_SEC, GIT_READ_TIMEOUT_SEC, GitServiceError, REVIEW_PENDING_STATES,
    REVIEW_STATE_RECONCILING, REVIEW_STATE_RE_REVIEW, _cat_file_blob_head, _cat_file_size,
    _git_hash_object_write, _last_line, _merge_in_progress, _parse_name_status_manifest, _run_git,
    _unmerged_paths, db_git,
)
from flowgate.delivery.gate.merge.review_candidate import (
    _freeze_commit_candidate, _live_candidate_matches_snapshot, _parse_ls_tree_z, _refreeze_for_re_review,
)
from flowgate.delivery.gate.merge.review_common import (
    _owner_kw,
)
from flowgate.delivery.gate.merge.review_session import (
    _merge_review_session,
)
from flowgate.delivery.gate.merge.review_validate import (
    _validate_review_changed_paths,
)


# ── Anchored write-plan engine (the earlier change the earlier implementation / the earlier implementation,
# Q&A on the earlier implementation) ─────────────────────────────────────────────────────────────
# The merge review's explicit [Apply changes] turn is the only conversation turn that
# may change the source tree. Its AI run has no write tool at all (SCOPE_BOUND_TOOLS
# demotes action_scope=resolve_conflict to "read") — the anchored plan it submits to
# `POST .../write-plan-token` (git_routes.post_merge_write_plan_token ->
# submit_review_write_plan below) is the only channel, and everything below builds
# and validates the result ENTIRELY off-tree before ever touching the live checkout.

WRITE_PLAN_SCHEMA_VERSION = "flowgate.write-plan.v1"
MAX_APPLY_OPERATIONS = 200


def _is_test_write_plan_path(path: str) -> bool:
    """'s "test file" definition for held_test_operations gating."""
    if path.startswith("server/tests/") or path.startswith("client/tests/"):
        return True
    return any(seg in ("test", "tests") for seg in path.split("/"))


def _validate_write_plan_path(path) -> None:
    if not isinstance(path, str) or not path:
        raise GitServiceError(422, "invalid_write_plan", "operation path must be a non-empty string")
    if "\\" in path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        raise GitServiceError(
            422, "invalid_write_plan",
            f"operation path must be a project-root-relative '/'-separated path: {path!r}",
        )
    segments = path.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        raise GitServiceError(422, "invalid_write_plan", f"operation path is not a clean relative path: {path!r}")
    if ".git" in segments:
        raise GitServiceError(422, "invalid_write_plan", f"operation path may not touch .git: {path!r}")


def _decode_write_plan_bytes(value, field: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise GitServiceError(422, "invalid_write_plan", f"{field} must be a non-empty base64 string")
    try:
        return base64.b64decode(value, validate=True)
    except ValueError:
        raise GitServiceError(422, "invalid_write_plan", f"{field} is not valid base64")


def _validate_write_plan_structure(plan: dict, *, allow_test_edits: bool) -> None:
    """Structural/shape validation only — everything that does not require reading
    the live tree (Q&A on the earlier implementation's schema). ``_apply_write_plan_locked``
    separately re-validates each operation's claims (expected blob, anchor
    occurrence count, path absence) against the tree it is actually about to
    touch; a plan can pass this and still fail there."""
    if not isinstance(plan, dict):
        raise GitServiceError(422, "invalid_write_plan", "write plan must be a JSON object")
    if plan.get("schema_version") != WRITE_PLAN_SCHEMA_VERSION:
        raise GitServiceError(422, "invalid_write_plan", f"schema_version must be {WRITE_PLAN_SCHEMA_VERSION!r}")
    base_fingerprint = plan.get("base_fingerprint")
    if not isinstance(base_fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", base_fingerprint):
        raise GitServiceError(422, "invalid_write_plan", "base_fingerprint must be a 64-char lowercase sha256 hex string")
    operations = plan.get("operations")
    if operations is None:
        operations = []
    if not isinstance(operations, list):
        raise GitServiceError(422, "invalid_write_plan", "operations must be an array")
    if len(operations) > MAX_APPLY_OPERATIONS:
        raise GitServiceError(422, "invalid_write_plan", f"operations exceeds the {MAX_APPLY_OPERATIONS}-operation limit")
    held = plan.get("held_test_operations") or []
    if not isinstance(held, list):
        raise GitServiceError(422, "invalid_write_plan", "held_test_operations must be an array")
    # (AI review finding 2): a plan whose AI proposed ONLY test-path
    # edits is legitimate — every proposed operation lands in held_test_operations
    # and operations is empty. the earlier implementation's held-edit flow requires that to be
    # SHOWN, not rejected outright; the plan is only meaningless if BOTH arrays
    # are empty.
    if not operations and not held:
        raise GitServiceError(422, "invalid_write_plan", "plan must contain at least one operation or held_test_operation")

    seen_ids: set = set()
    seen_paths: set = set()
    for op in [*operations, *held]:
        if not isinstance(op, dict):
            raise GitServiceError(422, "invalid_write_plan", "each operation must be a JSON object")
        operation_id = op.get("operation_id")
        if not isinstance(operation_id, str) or not operation_id:
            raise GitServiceError(422, "invalid_write_plan", "operation_id must be a non-empty string")
        if operation_id in seen_ids:
            raise GitServiceError(422, "invalid_write_plan", f"duplicate operation_id: {operation_id!r}")
        seen_ids.add(operation_id)
        purpose = op.get("purpose")
        if not isinstance(purpose, str) or not purpose.strip():
            raise GitServiceError(422, "invalid_write_plan", f"{operation_id}: purpose must be a non-empty string")
        path = op.get("path")
        _validate_write_plan_path(path)
        kind = op.get("kind")
        if kind == "edit":
            if not isinstance(op.get("expected_before_blob"), str) or not op["expected_before_blob"]:
                raise GitServiceError(422, "invalid_write_plan", f"{operation_id}: edit requires expected_before_blob")
            anchor = op.get("anchor")
            if not isinstance(anchor, dict):
                raise GitServiceError(422, "invalid_write_plan", f"{operation_id}: edit requires anchor")
            _decode_write_plan_bytes(anchor.get("body_base64"), f"{operation_id}.anchor.body_base64")
            expected_count = anchor.get("expected_count")
            if not isinstance(expected_count, int) or isinstance(expected_count, bool) or expected_count < 1:
                raise GitServiceError(422, "invalid_write_plan", f"{operation_id}: anchor.expected_count must be a positive integer")
            _decode_write_plan_bytes(op.get("replacement_bytes_base64"), f"{operation_id}.replacement_bytes_base64")
        elif kind == "create_file":
            if op.get("absent") is not True:
                raise GitServiceError(422, "invalid_write_plan", f"{operation_id}: create_file requires absent=true")
            _decode_write_plan_bytes(op.get("content_bytes_base64"), f"{operation_id}.content_bytes_base64")
            if op.get("mode") not in ("100644", "100755"):
                raise GitServiceError(422, "invalid_write_plan", f"{operation_id}: mode must be '100644' or '100755'")
        else:
            raise GitServiceError(422, "invalid_write_plan", f"{operation_id}: kind must be 'edit' or 'create_file'")
        if path in seen_paths:
            raise GitServiceError(422, "invalid_write_plan", f"duplicate/overlapping path across operations: {path!r}")
        seen_paths.add(path)
        if not allow_test_edits and op not in held and _is_test_write_plan_path(path):
            raise GitServiceError(
                422, "invalid_write_plan",
                f"{operation_id}: test-path operations must go in held_test_operations unless "
                "this turn was started with the human's second explicit authorization "
                "(allow_test_edits)",
            )

    encoded_size = len(json.dumps(plan, ensure_ascii=False).encode("utf-8"))
    if encoded_size > _WRITE_PLAN_MAX_SERIALIZED_BYTES:
        raise GitServiceError(422, "invalid_write_plan", "write plan is too large to persist")
# Mirrors db.ai_invoke_runs._WRITE_PLAN_MAX_SERIALIZED_BYTES (MySQL TEXT's 65,535-byte
# ceiling) — enforced here too so an oversized plan is rejected at submission with a
# clear 422 instead of silently losing operations at the storage layer later.
_WRITE_PLAN_MAX_SERIALIZED_BYTES = 65000


def submit_review_write_plan(
    group_id: Optional[str], merge_id: int, *, plan: dict, ai_run_id: Optional[str] = None,
    project_id: Optional[str] = None,
) -> dict:
    """``POST .../write-plan-token`` (git_routes.post_merge_write_plan_token) — the
    ONLY entry point by which a review-message write turn's AI run can change the
    source tree. Attaches ``plan`` to whichever run this session's pending write
    turn is currently waiting on; the plan is VALIDATED here (structure only) but
    not applied — apply happens once the run is observed finished
    (`_materialize_pending_conversation_run` -> `_apply_write_plan_locked`), never
    synchronously from this worker-token call.

    (AI review finding 1): ``ai_run_id`` is the SUBMITTING token's
    own bound run — the caller (git_routes) reads it from the verified worker
    token, never from the request body. A resolve_conflict token that is still
    valid for this group/merge but belongs to a different (stale, or simply
    another) run must not be able to attach a plan to the CURRENT pending write
    turn, so this is checked against ``pending_conversation_run_id`` before the
    plan is recorded — the same run-bound authority the rest of this session's
    state machine already assumes."""
    session, context, _project_id, _base_root, _base_branch = _merge_review_session(
        group_id, merge_id, **_owner_kw(project_id),
    )
    if context.get("review_state") not in REVIEW_PENDING_STATES:
        raise GitServiceError(409, "review_not_ready", f"session is in state {context.get('review_state')!r}")
    run_id = context.get("pending_conversation_run_id")
    if not run_id or not context.get("pending_conversation_write_requested"):
        raise GitServiceError(
            409, "write_plan_not_requested",
            "no pending write turn on this session is waiting for a plan",
        )
    if not ai_run_id or ai_run_id != run_id:
        raise GitServiceError(
            403, "write_plan_run_mismatch",
            "this token's ai_run_id does not match the session's pending write turn",
        )
    allow_test_edits = bool(context.get("pending_conversation_allow_test_edits"))
    _validate_write_plan_structure(plan, allow_test_edits=allow_test_edits)

    from flowgate.ai.invoke import service as ai_invoke_service

    ai_invoke_service.record_run_write_plan(run_id, plan)
    return {"ok": True, "result": {"status": "accepted", "run_id": run_id}}


def _tree_manifest_map(base_root: Path, tree: str) -> dict[str, dict]:
    ls = _run_git(["ls-tree", "-r", "-z", tree], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC)
    if ls.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_last_line(ls.stderr))
    return {entry["path"]: entry for entry in _parse_ls_tree_z(ls.stdout or "")}


def _count_nonoverlapping(haystack: bytes, needle: bytes) -> int:
    return haystack.count(needle) if needle else 0


def _build_write_plan_tree(
    base_root: Path, before_tree: str, operations: list[dict],
) -> tuple[Optional[str], list[dict]]:
    """Materializes ``operations`` (already structurally valid) into a NEW tree
    object entirely inside an isolated scratch git index — ``GIT_INDEX_FILE``
    points at a temp file only this function touches, so neither the real
    ``.git/index`` nor the working tree are read or written no matter what this
    returns (``isolated_apply_area``). Returns ``(new_tree, errors)``;
    ``new_tree`` is ``None`` whenever ``errors`` is non-empty."""
    before_map = _tree_manifest_map(base_root, before_tree)
    errors: list[dict] = []
    updates: list[tuple[str, str, str]] = []  # (mode, oid, path)
    for op in operations:
        path = op["path"]
        if op["kind"] == "edit":
            entry = before_map.get(path)
            if entry is None or entry.get("kind") != "blob":
                errors.append({"operation_id": op["operation_id"], "path": path,
                                "message": "path does not exist in the reviewed candidate"})
                continue
            if entry["oid"] != op["expected_before_blob"]:
                errors.append({"operation_id": op["operation_id"], "path": path,
                                "message": "expected_before_blob does not match the current blob"})
                continue
            size = _cat_file_size(base_root, entry["oid"])
            content = _cat_file_blob_head(base_root, entry["oid"], size)
            anchor_bytes = base64.b64decode(op["anchor"]["body_base64"])
            expected_count = op["anchor"]["expected_count"]
            actual_count = _count_nonoverlapping(content, anchor_bytes)
            if actual_count != expected_count:
                errors.append({
                    "operation_id": op["operation_id"], "path": path,
                    "message": f"anchor occurs {actual_count} time(s) in the current file, expected {expected_count}",
                })
                continue
            replacement = base64.b64decode(op["replacement_bytes_base64"])
            new_content = content.replace(anchor_bytes, replacement)
            updates.append((entry["mode"], _git_hash_object_write(base_root, new_content), path))
        else:  # kind == "create_file" (the only other structurally-valid kind)
            if path in before_map:
                errors.append({"operation_id": op["operation_id"], "path": path,
                                "message": "path already exists in the reviewed candidate"})
                continue
            content = base64.b64decode(op["content_bytes_base64"])
            updates.append((op["mode"], _git_hash_object_write(base_root, content), path))
    if errors:
        return None, errors

    index_path = str(base_root / ".git" / f"flowgate-writeplan-{uuid.uuid4().hex}.index")
    extra_env = {"GIT_INDEX_FILE": index_path}
    try:
        read = _run_git(["read-tree", before_tree], cwd=base_root, extra_env=extra_env)
        if read.returncode != 0:
            return None, [{"message": f"isolated read-tree failed: {_last_line(read.stderr)}"}]
        for mode, oid, path in updates:
            upd = _run_git(
                ["update-index", "--add", "--cacheinfo", f"{mode},{oid},{path}"],
                cwd=base_root, extra_env=extra_env,
            )
            if upd.returncode != 0:
                return None, [{"message": f"isolated update-index failed for {path!r}: {_last_line(upd.stderr)}"}]
        write = _run_git(["write-tree"], cwd=base_root, extra_env=extra_env)
        if write.returncode != 0:
            return None, [{"message": f"isolated write-tree failed: {_last_line(write.stderr)}"}]
        return (write.stdout or "").strip(), []
    finally:
        try:
            os.unlink(index_path)
        except OSError:
            pass


def _restore_write_plan_worktree(base_root: Path, before_tree: str) -> bool:
    """Best-effort restore + VERIFIED check — used only when the one real-tree
    step (the final ``read-tree --reset -u`` in ``_apply_write_plan_locked``) itself
    fails partway. Every earlier step only reads blobs/builds an isolated tree,
    so there is nothing to restore if THEY fail."""
    _run_git(["read-tree", "--reset", "-u", before_tree], cwd=base_root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    check = _run_git(["write-tree"], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC)
    if check.returncode != 0:
        return False
    return (check.stdout or "").strip() == before_tree and not _unmerged_paths(base_root)


def _apply_write_plan_locked(
    group_id: str, merge_id: int, plan: dict, base_root: Path, base_branch: str,
) -> dict:
    """``apply_write_plan`` — the anchored write-plan engine's atomic
    apply/rollback core. Never reached
    directly by a route: `_materialize_pending_conversation_run` applies a plan
    once a review-message write turn's AI run finishes with a ``write_plan``
    attached (Q&A on the earlier implementation's ``GET /ai-invoke/{run_id}`` contract). The new
    candidate tree is built ENTIRELY off-tree (`_build_write_plan_tree`'s
    isolated scratch index) and validated (real syntax/py_compile checks,
    reusing `_validate_review_changed_paths`) before the live checkout is ever
    touched — a plan that fails validation leaves the real index/worktree
    completely untouched, so recovery is only ever needed for the one step that
    DOES touch them (the final ``read-tree --reset -u``).

    the project git lock is the CALLER's to hold, not this
    function's. the earlier implementation opens with `acquire project_git_lock`, but the only
    caller must decide staleness and apply in the SAME critical
    section, and the lock is non-reentrant single-owner — so a
    self-locking wrapper could not be called from inside that decision at all,
    and having one for nobody would be dead code that invites exactly the
    check-then-act split this revision removes. Every piece of session state
    decided on here is re-read from the DB inside the caller's hold, so the
    view of review_state/review_fingerprint is consistent from the check right
    through to the tree swap."""
    session = db_git.get_session(merge_id)
    context = db_git.session_context(session)
    if context.get("review_state") not in REVIEW_PENDING_STATES:
        return {"status": "apply_failed",
                "errors": [{"message": f"session is in state {context.get('review_state')!r}"}]}
    if plan.get("base_fingerprint") != context.get("review_fingerprint"):
        return {"status": "apply_failed",
                "errors": [{"message": "base_fingerprint does not match the current review_fingerprint"}]}
    if not _live_candidate_matches_snapshot(base_root, context):
        return _refreeze_for_re_review(group_id, merge_id, base_root, base_branch, context, "identity_mismatch")

    held_test_operations = plan.get("held_test_operations") or []
    operations = plan.get("operations") or []
    if not operations:
        # (AI review finding 2): a plan whose only content is
        # held test edits touches nothing — there is no tree to build or
        # apply. Persist the held operations onto the session so the review
        # screen can show them (the earlier implementation's "show the reasons and expected verification
        # on screen") instead of silently discarding them, and leave
        # review_state/review_fingerprint exactly where they were: nothing
        # changed, so nothing needs re-review.
        context["held_test_operations"] = held_test_operations
        db_git.set_session_context(merge_id, context)
        return {"status": "held_only", "held_test_operations": held_test_operations}

    before_write = _run_git(["write-tree"], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC)
    if before_write.returncode != 0:
        return {"status": "apply_failed", "errors": [{"message": _last_line(before_write.stderr)}]}
    before_tree = (before_write.stdout or "").strip()

    new_tree, build_errors = _build_write_plan_tree(base_root, before_tree, operations)
    if build_errors:
        return {"status": "apply_failed", "errors": build_errors}

    # step 6: nothing outside the plan's own paths may have moved —
    # checked here directly against the two isolated manifests (no git diff
    # needed for this check, and no live tree involved yet).
    before_map = _tree_manifest_map(base_root, before_tree)
    new_map = _tree_manifest_map(base_root, new_tree)
    plan_paths = {op["path"] for op in operations}
    drifted = [
        path for path in set(before_map) | set(new_map)
        if path not in plan_paths
        and (before_map.get(path, {}).get("oid"), before_map.get(path, {}).get("mode"))
            != (new_map.get(path, {}).get("oid"), new_map.get(path, {}).get("mode"))
    ]
    if drifted:
        return {"status": "apply_failed",
                "errors": [{"message": f"unexpected change outside the plan: {sorted(drifted)[:5]}"}]}

    diff_proc = _run_git(
        ["diff", "--name-status", "-M", "-z", before_tree, new_tree, "--"],
        cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC,
    )
    if diff_proc.returncode != 0:
        return {"status": "apply_failed", "errors": [{"message": _last_line(diff_proc.stderr)}]}
    plan_changes = _parse_name_status_manifest(diff_proc.stdout or "")
    syntax_errors = _validate_review_changed_paths(
        base_root, {"snapshot_manifest": list(new_map.values()), "changes": plan_changes},
    )
    if syntax_errors:
        return {"status": "apply_failed", "errors": syntax_errors}

    # The one step that touches the REAL index/worktree — everything above only
    # read blobs or built the isolated tree above.
    apply_proc = _run_git(["read-tree", "--reset", "-u", new_tree], cwd=base_root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    if apply_proc.returncode != 0:
        if not _restore_write_plan_worktree(base_root, before_tree):
            context["review_state"] = REVIEW_STATE_RECONCILING
            context["reconciliation_kind"] = "apply_restore_failed"
            context["last_error"] = {"code": "rollback_verification_failed"}
            db_git.set_session_context(merge_id, context)
            return {"status": "rollback_verification_failed"}
        return {"status": "apply_failed", "errors": [{"message": _last_line(apply_proc.stderr)}]}

    if not _merge_in_progress(base_root) or _unmerged_paths(base_root):
        # Should be unreachable — read-tree --reset -u never touches MERGE_HEAD
        # and this plan never introduces conflict markers — but this is the one
        # invariant _freeze_commit_candidate below requires, verified explicitly
        # rather than letting IT raise mid-apply with the tree already swapped.
        context["review_state"] = REVIEW_STATE_RECONCILING
        context["reconciliation_kind"] = "apply_restore_failed"
        context["last_error"] = {"code": "merge_state_lost_after_apply"}
        db_git.set_session_context(merge_id, context)
        return {"status": "rollback_verification_failed"}

    snapshot = _freeze_commit_candidate(base_root, base_branch)
    context.update(snapshot)
    context["review_state"] = REVIEW_STATE_RE_REVIEW
    context["instruction_generation"] = int(context.get("instruction_generation") or 0) + 1
    context["approval_attempt_id"] = None
    context["merge_commit"] = None
    context["apply_phase"] = None
    context["last_error"] = None
    # (AI review finding 2): a MIXED plan (some operations applied,
    # some test-path proposals held) must not silently drop the held half —
    # persist it alongside the freshly-applied candidate so it stays visible.
    context["held_test_operations"] = held_test_operations
    db_git.set_session_context(merge_id, context)
    return {
        "status": "re_review", "review_state": REVIEW_STATE_RE_REVIEW,
        "review_fingerprint": snapshot["review_fingerprint"],
        "changed_paths": sorted(plan_paths),
        "held_test_operations": held_test_operations,
    }
