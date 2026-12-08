"""Steps of the reconcile state machine: probe, fetch, re-push, integration and hand-off (moved from ``review``)."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_LOCAL_TIMEOUT_SEC, GIT_NET_TIMEOUT_SEC, GIT_READ_TIMEOUT_SEC, GitServiceError,
    INTEGRATION_COMMITS_MAX, PUSH_RECONCILE_DELAYS_SEC, RECONCILE_KIND_PUSH_REMOTE_THIRD,
    RECONCILE_KIND_RESET_FAILED, REVIEW_STATE_RE_REVIEW, _GIT_IDENT, _cat_file_blob_head, _cat_file_size,
    _emit, _parse_name_status_manifest, _query_remote_ref_detail, _rev_parse, _run_git, _unmerged_paths,
    _unmerged_paths_exact, current_instance_id, db_git, git_failure_cause, now_iso, preserve, reconcile_plan,
)
from flowgate.delivery.gate.merge.review_candidate import (
    _freeze_commit_candidate, _parse_ls_tree_z, has_conflict_markers,
)
from flowgate.delivery.gate.merge.review_complete import (
    _complete_merge_review, _enter_preserve_failed,
)
from flowgate.delivery.gate.merge.review_diff_side import (
    BLOB_BINARY_SNIFF_BYTES, BLOB_MAX_RETURN_BYTES,
)
from flowgate.delivery.gate.merge.review_reconcile_state import (
    _ReconcileRun, _enter_auth_required, _enter_local_mismatch, _enter_user_intervention, _is_sha40,
    _prior_push_error, _reconcile_ancestry, _reconcile_claim_lost, _reconcile_claim_ok, _reconcile_detail,
    _reconcile_secret, _reconcile_transient,
)
from flowgate.delivery.gate.merge.review_session_git import (
    _abort_merge, _run_session_git,
)
from flowgate.delivery.gate.merge.review_validate import (
    _review_markers_are_inherited, _validate_review_changed_paths,
)


def _reconcile_probe(run: _ReconcileRun) -> dict:
    """The existing three ``ls-remote`` probes (``PUSH_RECONCILE_DELAYS_SEC``); an
    auth/permission refusal stops at once — another probe cannot fix it."""
    result: dict = {"sha": None, "cause": "unknown", "returncode": None, "detail": None}
    for delay in PUSH_RECONCILE_DELAYS_SEC:
        if delay:
            time.sleep(delay)
        result = _query_remote_ref_detail(run.root, run.cfg, run.branch)
        if result.get("sha"):
            break
        refused = reconcile_plan.classify_read_failure(result.get("cause"), result.get("stderr"))
        if refused:
            result = {**result, "cause": refused}
            break
    return result


def _reconcile_fetch(run: _ReconcileRun) -> dict:
    """§3.2-7: ``fetch --no-tags origin refs/heads/<b>`` (no force refspec) → FETCH_HEAD."""
    secret = _reconcile_secret(run)
    proc = _run_session_git(
        run.merge_id, run.context, "fetch", "reconcile_fetch",
        ["fetch", "--no-tags", "origin", f"refs/heads/{run.branch}"],
        cwd=run.root, timeout=GIT_NET_TIMEOUT_SEC,
        username=run.cfg.get("username"), secret=secret,
    )
    if proc.returncode != 0:
        cause = getattr(proc, "cause", None) or git_failure_cause(proc)
        refused = reconcile_plan.classify_read_failure(cause, proc.stderr)
        return {"sha": None, "cause": refused or cause, "returncode": proc.returncode,
                "detail": _reconcile_detail(proc.stderr, secret)}
    head = _run_git(["rev-parse", "--verify", "--quiet", "FETCH_HEAD^{commit}"],
                    cwd=run.root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    sha = (head.stdout or "").strip() if head.returncode == 0 else ""
    if not _is_sha40(sha):
        return {"sha": None, "cause": "fetch_head_unreadable", "returncode": head.returncode,
                "detail": _reconcile_detail(head.stderr)}
    return {"sha": sha, "cause": None, "returncode": 0, "detail": None}


def _reconcile_complete(run: _ReconcileRun, tip: Optional[str], *, published: Optional[str] = None) -> dict:
    """(b): the remote holds the resolution. No new commit, merge, approval or push —
    the common completer only (intent consumption and the AC decision live there). The
    local branch is NOT moved to the remote tip and every preservation ref stays."""
    if not _reconcile_claim_ok(run.merge_id, "reconcile_complete"):
        return _reconcile_claim_lost("reconcile_complete")
    context = run.context
    merge_commit = context.get("merge_commit")
    publish = context.get("publish_commit") or merge_commit
    if published is None:
        published = merge_commit
        if publish and publish != merge_commit and tip and (
                publish == tip or _reconcile_ancestry(run.root, publish, tip) == reconcile_plan.YES):
            published = publish
    context["published_commit"] = published
    context.pop("reconciliation_kind", None)
    context.pop("reconcile_next_at", None)
    if run.is_branch:
        # the push landed; a base target still has its local ref to apply.
        from flowgate.delivery.gate.merge.branches import merge as _branch_merge
        _branch_merge._apply_local_target(
            run.project_id, context.get("branch_merge") or {}, run.root,
            published, required=False, merge_id=run.merge_id, context=context,
        )
        return _branch_merge.complete_reviewed(run.merge_id, context, pushed=True)
    # _complete_merge_review → _finish_reviewed_attempt: the ledger
    # points at the attempt and only its own workspace is released.
    return _complete_merge_review(run.group_id, run.merge_id, run.project_id, context, pushed=True)


def _reconcile_repush(run: _ReconcileRun, inputs) -> dict:
    """(a): push the SAME preserved commit again, CAS on the exact remote SHA."""
    context = run.context
    verified = preserve.verify_round(run.root, run.merge_id, context)
    if not verified.get("ok"):
        return _enter_preserve_failed(run.merge_id, context, verified, preserve.STAGE_REPUSH)
    publish = context.get("publish_commit")
    lease = context.get("publish_lease")
    if not _is_sha40(lease) or not _is_sha40(publish):
        return _enter_local_mismatch(run, "invalid_lease", {
            "expected_head": publish, "observed_head": run.local.get("observed_head"),
            "publish_lease": lease,
        })
    if not _reconcile_claim_ok(run.merge_id, "reconcile_repush"):
        return _reconcile_claim_lost("reconcile_repush")
    secret = _reconcile_secret(run)
    push = _run_session_git(
        run.merge_id, context, "push", "reconcile_repush",
        ["push", f"--force-with-lease=refs/heads/{run.branch}:{lease}", "origin",
         f"{publish}:refs/heads/{run.branch}"],
        cwd=run.root, timeout=GIT_NET_TIMEOUT_SEC,
        username=run.cfg.get("username"), secret=secret,
    )
    cause = getattr(push, "cause", None) or git_failure_cause(push)
    verdict = reconcile_plan.classify_push(push.returncode, cause, push.stderr)
    if verdict == reconcile_plan.PUSH_SUCCESS:
        return _reconcile_complete(run, publish, published=publish)
    if verdict in (reconcile_plan.PUSH_AUTH, reconcile_plan.PUSH_PERMISSION):
        return _enter_auth_required(run, "push", verdict, push.returncode,
                                    _reconcile_detail(push.stderr, secret))
    if verdict == reconcile_plan.PUSH_LEASE_REJECTED:
        # The remote moved: the next cycle's decision handles it. No reset, no refreeze.
        return _reconcile_transient(run, inputs, reconcile_plan.OUT_PUSH_LEASE_REJECTED)
    # Result unknown (timeout and the rest): the the earlier implementation evidence shape plus the stage.
    context["last_error"] = {
        "code": "push_remote_unknown", "returncode": push.returncode, "cause": cause,
        "detail": _reconcile_detail(push.stderr, secret),
        "local_sha": publish, "expected_remote_head": lease,
        "at": now_iso(), "instance_id": current_instance_id(),
        "stage": "reconcile_repush",
    }
    return _reconcile_transient(run, inputs, reconcile_plan.OUT_PUSH_RESULT_UNKNOWN)


def _reconcile_rewritten(run: _ReconcileRun, observed: Optional[str]) -> dict:
    """§3.2-10: neither the resolution nor the lease is in the remote history any more.
    Nothing is pushed or reset; the existing manual-reconciliation response is kept."""
    context = run.context
    context["reconciliation_kind"] = RECONCILE_KIND_PUSH_REMOTE_THIRD
    context["reconcile_next_at"] = None
    error = {"code": "remote_rewritten", "observed": observed,
             "publish_lease": context.get("publish_lease"),
             "at": now_iso(), "instance_id": current_instance_id()}
    prior = _prior_push_error(context)
    if prior is not None:
        error["prior_push_error"] = prior
    context["last_error"] = error
    db_git.set_session_context(run.merge_id, context)
    _emit("git_merge_review_manual_reconciliation", run.project_id, run.group_id, {
        "project": run.project_id, "group_id": run.group_id, "merge_id": run.merge_id,
        "observed": observed,
    })
    return {"ok": True, "result": {"status": "manual_reconciliation_needed"}}


def _integration_tree_problems(run: _ReconcileRun, publish: str, remote_tip: str,
                               tree: str) -> Optional[list]:
    """§3.3 (c)-2 re-verification of the off-tree integration result ``tree``. None when a
    Git read failed (transient); otherwise the list of failed checks (empty = verified)."""
    root = run.root

    def names(args):
        proc = _run_git(args, cwd=root, timeout=GIT_READ_TIMEOUT_SEC)
        if proc.returncode != 0:
            return None
        return {p for p in (proc.stdout or "").split("\0") if p}

    base = _run_git(["merge-base", publish, remote_tip], cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    merge_base = (base.stdout or "").strip() if base.returncode == 0 else ""
    if not _is_sha40(merge_base):
        return None
    ours = names(["diff", "--name-only", "-z", publish, tree, "--"])
    theirs = names(["diff", "--name-only", "-z", merge_base, remote_tip, "--"])
    if ours is None or theirs is None:
        return None
    problems: list = []
    outside = sorted(ours - theirs)
    if outside:
        problems.append({"check": "resolution_paths_changed", "paths": outside})
    ls = _run_git(["ls-tree", "-r", "-z", tree], cwd=root, timeout=GIT_READ_TIMEOUT_SEC)
    status = _run_git(["diff", "--name-status", "-M", "-z", publish, tree, "--"],
                      cwd=root, timeout=GIT_READ_TIMEOUT_SEC)
    if ls.returncode != 0 or status.returncode != 0:
        return None
    probe_context = {
        "snapshot_manifest": _parse_ls_tree_z(ls.stdout or ""),
        "changes": _parse_name_status_manifest(status.stdout or ""),
        "base_head": publish, "merge_head": remote_tip,
    }
    # The approval validator: UTF-8, conflict markers (only markers inherited unchanged
    # from a parent are exempt) and the per-extension parsers.
    try:
        errors = _validate_review_changed_paths(root, probe_context, unregistered_extension="skip")
        marked = _integration_marker_paths(root, publish, probe_context)
    except GitServiceError:
        return None  # a blob read failed: transient, like the reads above
    if errors:
        problems.append({"check": "syntax", "files": errors})
    if marked:
        problems.append({"check": "conflict_markers", "paths": marked})
    return problems


def _integration_marker_paths(root: Path, publish: str, probe_context: dict) -> list:
    """§3.3 (c)-2-3, a check of its own: the integration result carries no conflict marker
    the human-reviewed resolution ``publish`` did not already carry.

    The approval validator above exempts marker lines inherited unchanged from EITHER
    parent, so a marker block arriving with the remote tip F passes there as "inherited
    from F" — and would be integrated and pushed unattended. Here only the reviewed side
    lends an exemption: the same marker grammar and per-parent alignment
    (``_review_markers_are_inherited``) with ``publish`` as the only parent. The approval
    validator's own exemption contract is unchanged. Binary blobs are skipped like there;
    a text blob too large to read is reported, because an unverifiable path is not pushed
    without a person. Returns the offending paths, sorted (empty = no new marker)."""
    manifest_by_path = {e["path"]: e for e in (probe_context.get("snapshot_manifest") or [])}
    reviewed_only = {"base_head": publish, "merge_head": None}
    found: list = []
    for change in probe_context.get("changes") or []:
        if change.get("status") == "D":
            continue
        path = change.get("path") or ""
        entry = manifest_by_path.get(path)
        if entry is None or entry.get("kind") != "blob":
            continue
        size = _cat_file_size(root, entry["oid"])
        if b"\x00" in _cat_file_blob_head(root, entry["oid"], min(size, BLOB_BINARY_SNIFF_BYTES)):
            continue
        if size > BLOB_MAX_RETURN_BYTES:
            found.append(path)
            continue
        text = _cat_file_blob_head(root, entry["oid"], size).decode("utf-8", errors="replace")
        if has_conflict_markers(text) and not _review_markers_are_inherited(
                root, reviewed_only, change, text):
            found.append(path)
    return sorted(found)


def _integration_problem_paths(problems: Optional[list]) -> list:
    """The paths a failed §3.3 (c)-2 re-verification names (every check), sorted."""
    paths: set = set()
    for problem in problems or []:
        paths.update(p for p in problem.get("paths") or [] if p)
        paths.update(f.get("path") for f in problem.get("files") or [] if f.get("path"))
    return sorted(paths)


def _reconcile_integrate(run: _ReconcileRun, inputs, remote_tip: str) -> dict:
    """(c): the remote moved ahead with another group's commit F. Integrate off-tree,
    re-verify, pin the integration commit, fast-forward the local branch, push again."""
    from dataclasses import replace as _replace
    context = run.context
    root = run.root
    publish = context.get("publish_commit")
    merged = _run_git(["merge-tree", "--write-tree", "--name-only", publish, remote_tip],
                      cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    if merged.returncode == 1:
        return _handoff_to_human(run, remote_tip, problems=None)
    tree = ((merged.stdout or "").strip().splitlines() or [""])[0].strip()
    if merged.returncode != 0 or not _is_sha40(tree):
        return _reconcile_transient(run, inputs, reconcile_plan.OUT_MERGE_TREE_FAILED)
    problems = _integration_tree_problems(run, publish, remote_tip, tree)
    if problems is None:
        return _reconcile_transient(run, inputs, reconcile_plan.OUT_MERGE_TREE_FAILED)
    if problems:
        return _handoff_to_human(run, remote_tip, problems=problems)
    message = f"flowgate: integrate origin/{run.branch} {remote_tip[:12]} into merge {run.merge_id}"
    made = _run_git([*_GIT_IDENT, "commit-tree", tree, "-p", publish, "-p", remote_tip, "-m", message],
                    cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    integration = (made.stdout or "").strip()
    if made.returncode != 0 or not _is_sha40(integration):
        return _reconcile_transient(run, inputs, reconcile_plan.OUT_MERGE_TREE_FAILED)
    if not _reconcile_claim_ok(run.merge_id, "reconcile_integrate"):
        return _reconcile_claim_lost("reconcile_integrate")
    k = len(preserve.round_integrations(run.merge_id, context)) + 1
    pinned = preserve.ensure_integration_preserved(
        root, run.merge_id, context, integration, [publish, remote_tip], k)
    if not pinned.get("ok"):
        # Nothing moved yet: HEAD is still the publish commit.
        return _enter_preserve_failed(run.merge_id, context, pinned, preserve.STAGE_INTEGRATION)
    entry = {"sha": integration, "ref": pinned["ref"], "parents": [publish, remote_tip],
             "onto": remote_tip, "at": now_iso(), "instance_id": current_instance_id()}
    context["integration_commits"] = [*(context.get("integration_commits") or []), entry][-INTEGRATION_COMMITS_MAX:]
    db_git.set_session_context(run.merge_id, context)
    ff = _run_session_git(run.merge_id, context, "merge", "reconcile_integrate",
                          ["merge", "--ff-only", integration], cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    head = _rev_parse(root, "HEAD")
    if ff.returncode != 0 or head != integration:
        return _enter_local_mismatch(run, "integration_fast_forward", {
            "expected_head": integration, "observed_head": head, "returncode": ff.returncode})
    context["publish_commit"] = integration
    context["publish_lease"] = remote_tip
    context["apply_phase"] = "integrated_local"
    db_git.set_session_context(run.merge_id, context)
    run.local = {**run.local, "observed_head": integration}
    return _reconcile_repush(run, _replace(inputs, publish_commit=integration, publish_lease=remote_tip))


def _verified_reset(run: _ReconcileRun, target_sha: str, reason: str) -> Optional[dict]:
    """§3.5: the ONLY reset of the reconcile path. None when the reset ran and every
    post-condition holds; otherwise the parked response (nothing is written as a
    normal state: merge_commit, apply_phase, approval_attempt_id and the preservation
    stay, and the round is not closed)."""
    context = run.context
    root = run.root
    verified = preserve.verify_round(root, run.merge_id, context)
    if not verified.get("ok"):
        return _enter_preserve_failed(run.merge_id, context, verified, preserve.STAGE_RESET_GATE)
    head = _rev_parse(root, "HEAD")
    preserved = [context.get("merge_commit")] + [
        e.get("sha") for e in preserve.round_integrations(run.merge_id, context)]
    reachable = _is_sha40(head) and any(
        head == sha or _reconcile_ancestry(root, head, sha) == reconcile_plan.YES
        for sha in preserved if _is_sha40(sha))
    if not _is_sha40(target_sha) or not reachable:
        return _enter_local_mismatch(run, f"{reason}_precondition", {
            "expected_head": context.get("publish_commit"), "observed_head": head,
            "target": target_sha})
    if not _reconcile_claim_ok(run.merge_id, "reconcile_verified_reset"):
        return _reconcile_claim_lost("reconcile_verified_reset")
    proc = _run_session_git(run.merge_id, context, "reset", "reconcile_verified_reset",
                            ["reset", "--hard", target_sha], cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    observed = _rev_parse(root, "HEAD")
    failed = []
    if proc.returncode != 0:
        failed.append("returncode")
    if observed != target_sha:
        failed.append("head")
    if not run.is_branch:
        symbolic = _run_git(["symbolic-ref", "-q", "HEAD"], cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
        if (symbolic.stdout or "").strip() != f"refs/heads/{run.branch}":
            failed.append("branch")
    if _rev_parse(root, "MERGE_HEAD"):
        failed.append("merge_head")
    if _unmerged_paths(root):
        failed.append("unmerged")
    if not failed:
        return None
    detail = _reconcile_detail(proc.stderr) if proc.returncode != 0 else "post_condition:" + ",".join(failed)
    return _enter_user_intervention(run.merge_id, context, RECONCILE_KIND_RESET_FAILED, {
        "code": "reconcile_reset_failed", "target": target_sha, "observed_head": observed,
        "returncode": proc.returncode, "detail": detail,
        "at": now_iso(), "instance_id": current_instance_id(),
    })


def _handoff_to_human(run: _ReconcileRun, remote_tip: str, *, problems: Optional[list]) -> dict:
    """§3.5 hand-off ((c) re-verification failure, (d) real conflict): move the local
    branch to the remote tip with the verified reset (the preservation refs keep the
    resolution), then re-merge the RESOLUTION commit itself, so the human resolution
    stays and only the paths the remote really changed against it conflict again."""
    context = run.context
    root = run.root
    merge_commit = context.get("merge_commit")
    parked = _verified_reset(run, remote_tip, "reconcile_handoff")
    if parked is not None:
        return parked
    merge = _run_session_git(
        run.merge_id, context, "merge", "reconcile_handoff_merge",
        [*_GIT_IDENT, "-c", "merge.conflictStyle=zdiff3", "-c", "rerere.enabled=false",
         "-c", "rerere.autoupdate=false", "merge", "--no-commit", "--no-ff", merge_commit],
        cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC,
    )
    # The REAL path strings (NUL-separated): they are stored as the session's files, read
    # back by the resolver from disk and compared by reject_merge_review with the same query.
    unmerged = _unmerged_paths_exact(root)
    merge_head = _rev_parse(root, "MERGE_HEAD")
    expected = merge_head == merge_commit and (
        (merge.returncode == 0 and not unmerged) or (merge.returncode != 0 and bool(unmerged)))
    snapshot = None
    if expected and not unmerged:
        try:
            snapshot = _freeze_commit_candidate(root, run.branch)
        except GitServiceError:
            expected = False
    if not expected:
        _abort_merge(root, merge_id=run.merge_id, context=context,
                     reason="reconcile_handoff_merge", timeout=GIT_LOCAL_TIMEOUT_SEC)
        head = _rev_parse(root, "HEAD")
        return _enter_local_mismatch(run, "handoff_merge_unexpected", {
            "expected_head": remote_tip, "observed_head": head, "returncode": merge.returncode})
    # Both hand-offs re-base the session on F: the previous baseline goes to the history
    # and the new one names the merge reject_merge_review must restore (F + the resolution
    # commit, by SHA). A clean hand-off is marked ``clean`` — restoring it means the same
    # CLEAN merge again, not a conflict.
    history = list(context.get("resolver_baseline_history") or [])
    if context.get("resolver_baseline"):
        history.append(context["resolver_baseline"])
    context["resolver_baseline_history"] = history[-20:]
    if unmerged:
        db_git.replace_session_files(run.merge_id, unmerged)
        context["resolver_baseline"] = {
            "base_head": remote_tip, "merge_head": merge_commit, "merge_ref": merge_commit,
            "source": "reconcile_remote_conflict",
        }
        for key in ("snapshot_tree", "snapshot_manifest", "review_fingerprint", "changes"):
            context.pop(key, None)
        context["base_head"] = remote_tip
        context["merge_head"] = merge_commit
        context["review_state"] = None
        context["last_error"] = {"code": "remote_conflict", "paths": list(unmerged)}
        close_reason = preserve.CLOSE_REMOTE_CONFLICT
        result = {"status": "returned_to_resolver", "review_state": None,
                  "conflict_paths": list(unmerged), "error": "remote_conflict"}
    else:
        context.update(snapshot)
        context["resolver_baseline"] = {
            "base_head": remote_tip, "merge_head": merge_commit, "merge_ref": merge_commit,
            "source": "reconcile_remote_unverified", "clean": True,
        }
        # Nothing is unmerged, so every row is resolved; the paths the re-verification
        # failed on join the session's files so a rejection can hand them to the resolver
        # (the resolve contract only writes registered paths).
        db_git.replace_session_files(
            run.merge_id,
            sorted({row["path"] for row in db_git.session_files(run.merge_id)}
                   | set(_integration_problem_paths(problems))),
            resolved=True,
        )
        context["review_state"] = REVIEW_STATE_RE_REVIEW
        context["instruction_generation"] = int(context.get("instruction_generation") or 0) + 1
        context["last_error"] = {"code": "remote_integration_unverified"}
        if problems:
            context["integration_verification"] = problems
        close_reason = preserve.CLOSE_REMOTE_UNVERIFIED
        result = {"status": "re_review", "review_state": REVIEW_STATE_RE_REVIEW,
                  "review_fingerprint": snapshot["review_fingerprint"],
                  "changed_paths": [c["path"] for c in snapshot["changes"]],
                  "error": "remote_integration_unverified"}
    # The resolution leaves the session: close its round (refs kept), a re-approval pins
    # the next round. The approval intent stays for the re-approval; a person, not
    # an automatic approval, decides the handed-back merge.
    from flowgate.delivery.gate.merge.finalize import recovery
    recovery.archive_attempt(context, "superseded")
    preserve.close_round(context, close_reason, now=now_iso())
    context["merge_commit"] = None
    context["publish_commit"] = None
    context["publish_lease"] = None
    context["apply_phase"] = None
    context["approval_attempt_id"] = None
    context["reconcile_cycle_count"] = 0
    context["reconcile_integration_budget_start"] = 0
    context["auto_authority"] = False
    context.pop("reconciliation_kind", None)
    context.pop("reconcile_next_at", None)
    db_git.set_session_context(run.merge_id, context)
    return {"ok": True, "result": result}
