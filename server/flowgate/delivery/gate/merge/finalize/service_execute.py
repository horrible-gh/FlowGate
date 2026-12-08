"""The body of a finalize after its gates: absorb, no-work check, push, merge attempt.

Split out of ``service.py``. ``service`` re-exports these names lazily (module ``__getattr__``),
so importing them from ``flowgate.delivery.gate.merge.finalize.service`` keeps working without
an import cycle.
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Callable, Optional, Sequence

from flowgate.delivery.gate.publish import approval_intent
from flowgate.delivery.gate.merge.commit import _absorb_worker_edits, _artifact_payload
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg
from flowgate.infra.git.refs import (
    _ahead_of_base,
    _dirty_files,
    _is_ancestor,
    _rev_parse,
    _unpushed_local_merge_of,
    _worktree_untracked_summary_for_path,
)
from flowgate.delivery.gate.merge.finalize.service import (
    ApprovalFinalizeContext,
    DEFAULT_EXECUTE,
    DISCARDED_STATUS,
    ExecuteOptions,
)
from flowgate.delivery.gate.merge.finalize.service_approval import _check_frozen_source
from flowgate.delivery.gate.merge.finalize.service_helpers import _attempt_error, _command_error
from flowgate.delivery.gate.merge.finalize.service_merge_attempt import _finalize_merge_attempt

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.service")


def _finalize_execute(
    group_id: str,
    action: str,
    commit_message: Optional[str],
    target_branch: Optional[str],
    *,
    cfg: dict,
    state: dict,
    project_id: str,
    base_root: Path,
    wt_path: Path,
    requested_target: Optional[str],
    provided_subject: str = "",
    approval_context: Optional[ApprovalFinalizeContext] = None,
    job_holder: Optional[str] = None,
    options: Optional["ExecuteOptions"] = None,
) -> dict:
    """finalize's body after its gates (moved out unchanged).

    ``options`` is None for finalize itself and for every legacy caller: that is the
    exact pre-0066 behavior. The manual merge job (``manual_merge``) passes
    ``MANUAL_MERGE_EXECUTE`` after its own admission (§3-6(6))."""
    from flowgate.delivery.gate.merge import review as _gs
    opts = options or DEFAULT_EXECUTE
    # (1st check): resolve + validate the target and its workspace
    # ownership before waiting on the lock — the authoritative check repeats below.
    target: Optional[merge_target.MergeTargetContext] = None
    if action in merge_target.MERGE_ACTIONS:
        target = merge_target.plan_finalize_target(group_id, project_id, cfg, requested_target)

    # L: a merge mutates the shared base checkout — refuse while another
    # group's unresolved conflict session holds it. Checked BEFORE the lock wait
    # (cheap reject) and again after (race close, below). push never touches base.
    # a non-base target merges in its own managed workspace instead.
    if target is not None and target.is_project_base:
        _gs.guard_base_free(project_id)

    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )
    # The attempt records its runner as ``job:{job_id}`` — the final approval's job
    # (0669 unit 6b) or the manual finalize's (unit 9a) — and attempt_phase asks that
    # job whether the runner is alive (asked the project lock table).
    attempt_owner = uuid.uuid4().hex
    if approval_context is None and job_holder is None:
        # unit 9a (D "ordinary finalize (non-approval)"): no project mutex. A base_publish
        # job (action finalize) takes G, then B or W for a merge, then R, and runs this
        # same function with ``job_holder``; it runs once here, and a busy domain leaves
        # it queued (git_busy + job id) for the Runner.
        from flowgate.delivery.gate.publish import finalize as finalize_publish
        return finalize_publish.request(project_id, group_id, action, commit_message, target_branch)
    holder = (
        approval_context.lock_holder
        if approval_context is not None
        else job_holder
    )
    _gs.guard_group_branch_merge_free(group_id)
    # every fetch/push this attempt may
    # issue below (unpushed-merge recovery fetch/push, the pinned-attempt merge
    # fetch, the work-branch push) shares this one repository's `origin` — sync
    # it once, up front, before any of them run.
    _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
    if action in merge_target.MERGE_ACTIONS:
        # (2nd check — the real guard): re-resolve the target,
        # re-validate the branch and re-read workspace ownership now that the
        # project lock is ours; a stale UI candidate or a racing attempt stops here.
        target = merge_target.plan_finalize_target(
            group_id, project_id, cfg, requested_target,
        )
        if target.is_project_base:
            # 2nd gate: a conflict session may have opened while we waited on the
            # lock (conflict no longer holds it — 0205 §2.1), so re-check now.
            _gs.guard_base_free(project_id)
    branch = state["branch"]
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    username = cfg.get("username")
    secret = _gs._load_secret_for(cfg) or ""
    author_env = _author_env_from_cfg(cfg)   # configured commit author
    resolved_subject: Optional[str] = None
    # proposal 1: paths the absorb commit refused to swallow. Reported on every
    # exit path below — a silently-dropped list is what let 261 files through.
    excluded_artifacts: list[str] = []
    staged_new_file_count = 0

    def finalize_subject() -> str:
        nonlocal resolved_subject
        if resolved_subject is None:
            resolved_subject = provided_subject or _gs.resolve_commit_message(group_id)[0]
        return resolved_subject

    def record_clean_approval_retry(status: str, merge_commit: Optional[str]) -> None:
        if approval_context is None or not approval_context.approval_intent_id:
            return
        intent = approval_intent.build_intent(
            approval_intent_id=approval_context.approval_intent_id,
            group_id=group_id,
            ac_doc_id=approval_context.doc_id,
            requested_by=approval_context.actor_user_id,
            git_action=action,
        )
        approval_intent.record_clean_retry(
            group_id=group_id,
            intent=intent,
            terminal_status=status,
            merge_commit=merge_commit,
        )

    def finish_merged(
        merge_commit: Optional[str], wants_push: bool,
        attempt: Optional["merge_target.MergeTargetContext"] = None,
        *, recovered: bool = False,
    ) -> dict:
        # The one terminal tail for a merge that is really in its target (and,
        # for `merge`, really on origin): a merge this request made, one it only
        # proved after a lost command result, or one an earlier request left
        # unpushed. Cleanup stays here, after the push.
        # a pinned attempt stays as history and the ledger
        # points at it, so the real target survives a restart. Ledger FIRST: a
        # crash between the two leaves an OPEN attempt that recovery reconciles
        # from its merge inputs — never a closed attempt with the group stuck.
        ledger_merge_id = attempt.merge_id if attempt is not None else None
        target_branch = attempt.target_branch if attempt is not None else base_branch
        # A retry can merge cleanly after its held base advances, so no new
        # conflict session exists to consume the old checkpoint by merge_id.
        # The target is proven merged (and pushed when requested) at this point.
        _gs.db_git.consume_active_resolution_checkpoint(project_id, group_id)
        if opts.on_success == "keep":
            # : a manual merge is not the group's completion. The
            # ledger goes back to ``none`` first, then the attempt row becomes the
            # merge history E10/E11 read; the slot, work branch and floor stay.
            assert attempt is not None
            merge_sha = _rev_parse(base_root, merge_commit) if merge_commit else None
            merge_target.finish_manual_attempt(
                attempt, merge_commit=merge_commit, merge_commit_sha=merge_sha,
                pushed=wants_push, recovered=recovered,
            )
            return {
                "ok": True,
                "result": {
                    "action": action, "status": "merged", "group_status": "none",
                    "worktree_kept": True, "merge_commit": merge_commit,
                    "merge_commit_sha": merge_sha, "pushed": wants_push,
                    "recovered": recovered, "merge_id": attempt.merge_id,
                    "conflict_files": [], "target_branch": target_branch,
                    "unmerge_supported": False,
                    **_artifact_payload(excluded_artifacts, staged_new_file_count),
                },
            }
        if approval_context is not None:
            record_clean_approval_retry("merged", merge_commit)
            if ledger_merge_id is not None:
                # The retry snapshot write above leaves merge_id empty; point
                # the ledger at the attempt without touching that snapshot.
                _gs.db_git.set_status(
                    group_id, "merged", merge_id=ledger_merge_id, merge_commit=merge_commit,
                )
        else:
            _gs._set_status(
                group_id, "merged", merge_id=ledger_merge_id, merge_commit=merge_commit,
            )
        if attempt is not None:
            merge_target.complete_attempt(attempt, merge_commit=merge_commit, pushed=wants_push)
        # Approval owns cleanup/notification after its atomic DB commit.
        if approval_context is None:
            # merged content lives in the target — remove the
            # group's worktree, work branch and ledger registration best-effort.
            _gs._cleanup_group_slot(project_id, group_id)
            _gs._emit("git_finalize_done", project_id, group_id, {
                "project": project_id, "group_id": group_id,
                "action": action, "status": "merged", "merge_commit": merge_commit,
                "pushed": wants_push, "target_branch": target_branch,
                **_artifact_payload(excluded_artifacts, staged_new_file_count),
            })
        return {
            "ok": True,
            "result": {
                "action": action, "status": "merged", "merge_commit": merge_commit,
                "pushed": wants_push, "merge_id": None, "conflict_files": [],
                "target_branch": target_branch,
                # an unattended non-base merge cannot be unmerged.
                "unmerge_supported": attempt.unmerge_supported if attempt is not None else True,
                **_artifact_payload(excluded_artifacts, staged_new_file_count),
            },
        }

    if not wt_path.is_dir():
        raise GitServiceError(409, "invalid_state", "group worktree directory is missing")

    # T4: freeze this group's migrated conversations
    # into their markdown files now, before any commit/absorb below, so the file
    # that lands in the git snapshot matches the DB record of truth from this
    # point on. Skipped for a bare `push` — that action requires an already-clean
    # worktree (see the dirty check right below) and must not be newly dirtied by
    # this write; a group with pending conversation writes should use commit_push
    # instead. A write failure here is logged and never blocks finalize — the DB
    # stays authoritative regardless of whether the file update landed.
    # unit 6b: an approval already did both at freeze F2 (approval_freeze._absorb);
    # what it publishes is the frozen SHA, so nothing written to the worktree after
    # the freeze may be absorbed into it here.
    if action != "push" and approval_context is None and opts.snapshot_conversations:
        try:
            from flowgate.workspace.conversation.turns import markdown as conversation_markdown_service
            conversation_markdown_service.snapshot_group_conversations(project_id, group_id)
        except Exception:
            _log.exception("conversation markdown snapshot failed for group %s", group_id)

    # NR the earlier change: `push` sends only commits that
    # already exist — it must never fabricate one. A dirty worktree under
    # `push` is rejected (409) instead of silently absorbed, so it stays
    # distinguishable from `commit_push` (which is allowed to commit first)
    # and so uncommitted work is never lost to a bare push. merge/merge_only/
    # commit_push/commit_only all still absorb leftover worker edits first;
    # the subject is the user-confirmed message, or the resolver result on
    # the unmanned path, resolved lazily
    # so a clean worktree never triggers a translate round-trip.
    if approval_context is not None:
        _check_frozen_source(approval_context, wt_path, branch)
    elif action == "push":
        if _gs._dirty(wt_path):
            raise GitServiceError(
                409, "dirty_worktree",
                "group worktree has uncommitted changes; use commit_push to "
                "commit and push together, or archive before pushing",
                details={"files": _dirty_files(wt_path)},
            )
    elif opts.absorb and _gs._dirty(wt_path):
        # Count accepted untracked paths before staging consumes that state. The
        # classifier is shared with submission-time visibility and staging itself.
        staged_new_file_count = _worktree_untracked_summary_for_path(
            wt_path
        )["staged_new_file_count"]
        # NOT `git add -A`. See _absorb_worker_edits — the unfiltered
        # form is how 261 test-scratch files reached main inside an unrelated
        # commit, invisible to every screen that could have caught them.
        excluded_artifacts = _absorb_worker_edits(
            wt_path, finalize_subject(), author_env
        )

    # no-change short-circuit. After absorbing any worker edits,
    # if the work branch still holds NO commit beyond base there is nothing to
    # merge or push — an explicit merge/push here would only stamp an empty
    # `--no-ff` commit on base or leak an empty branch to origin. Tear the slot
    # down with no merge and no push (mirrors the auto-discard transition).
    # ahead is None when it cannot be counted → fall through to the normal
    # merge/push path (never discard on doubt).
    work_base_ref = _gs.resolve_group_work_base_ref(
        project_id, group_id, config=cfg,
    )
    source_ref = _gs._worktree_start_point(base_root, work_base_ref or base_branch)
    if opts.no_work_basis == "target" and target is not None:
        #  ②: a manual merge counts against the local target it lands on.
        source_ref = f"refs/heads/{target.target_branch}"
    ahead = _ahead_of_base(base_root, source_ref, branch)
    if ahead is None and opts.no_work == "refuse":
        # A manual merge never guesses: an empty merge commit is worse than a refusal.
        raise GitServiceError(409, "invalid_state", "commits to merge cannot be counted",
                              details={"reason": "ahead_unmeasurable"})
    # (request B): ahead == 0 also describes a
    # branch whose merge commit is already in LOCAL base but never reached
    # origin — a merge whose result an earlier request lost. That is not "no
    # work": finish it (push for `merge`), and never discard/clean the slot
    # before the push has landed.
    unpushed_merge = (
        _unpushed_local_merge_of(base_root, base_branch, branch)
        if (
            ahead == 0 and work_base_ref == base_branch
            and action in ("merge", "merge_only")
            # the recovery reads the base checkout, so it can only
            # finish a merge whose target IS the base; a non-base target keeps
            # its own attempt path.
            and target is not None and target.is_project_base
        )
        else None
    )
    if unpushed_merge is not None and opts.record_recovery:
        assert target is not None
        return _finish_unpushed_merge_recovery(
            group_id, project_id, target, action, branch, base_root, base_branch,
            unpushed_merge, holder=holder, attempt_owner=attempt_owner, origin=opts.origin,
            username=username, secret=secret, finish_merged=finish_merged,
        )
    if unpushed_merge is not None:
        _log.warning(
            "finalize %s: branch %s is already merged into local %s by %s but "
            "not pushed — finishing that merge instead of discarding",
            group_id, branch, base_branch, unpushed_merge,
        )
        wants_push = action == "merge"
        already_published = False
        if wants_push:
            proc = _gs._run_git(
                ["fetch", "origin"],
                cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if proc.returncode != 0:
                raise _command_error(proc, "fetch")
            already_published = _is_ancestor(
                base_root, unpushed_merge, f"refs/remotes/origin/{base_branch}",
            ) is True
        if wants_push and not already_published:
            push = _gs._run_git(
                ["push", "origin", base_branch],
                cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if push.returncode != 0:
                # The merge predates this request: never rewind it (that would
                # drop the only copy of the work). Keep the slot and stay
                # retryable; a later finalize finds the same merge again.
                _gs._set_status(group_id, "waiting")
                raise _command_error(push, "push", "push_rejected", "Git push was rejected")
        return finish_merged(
            _rev_parse(base_root, unpushed_merge, short=True) or unpushed_merge[:7],
            wants_push,
        )
    if ahead == 0 and opts.no_work == "refuse":
        #  ②: no attempt row, no slot cleanup, no state change.
        raise GitServiceError(409, "nothing_to_merge", "the target already contains this group's commits")
    if ahead == 0:
        # Approval-coupled no-work is only labelled here.  Slot teardown is
        # delayed until the AC/root transaction commits, so a failed approval
        # can safely prove the same no-work condition again on retry.
        if approval_context is None:
            _gs._cleanup_group_slot(project_id, group_id, force_discard=True)
            _gs._set_status(group_id, "none")
            _gs._emit("git_finalize_done", project_id, group_id, {
                "project": project_id, "group_id": group_id,
                "action": action, "status": DISCARDED_STATUS, "merge_commit": None,
                **_artifact_payload(excluded_artifacts, staged_new_file_count),
            })
        else:
            record_clean_approval_retry(DISCARDED_STATUS, None)
        return {"ok": True, "result": {
            "action": action, "status": DISCARDED_STATUS, "merge_commit": None,
            "pushed": False, "merge_id": None, "conflict_files": [],
            **_artifact_payload(excluded_artifacts, staged_new_file_count),
        }}

    # Publish the work branch to origin ONLY for a bare push. A merge lands
    # the worker's commits into base/default locally (the work branch is a
    # worktree of the same repository, reachable by the base merge without a
    # remote round-trip) and pushes only base; the intermediate work branch
    # is never published to origin on a merge.
    # B the earlier change: the user pressed no push, yet the work
    # branch appeared on the remote and default moved. Only the final merge
    # into default is intended to reach origin.
    if action in ("push", "commit_push"):
        push_src = branch
        if approval_context is not None and approval_context.frozen_sha:
            # unit 6b: push exactly the frozen SHA, recorded before the push.
            push_src = f"{approval_context.frozen_sha}:refs/heads/{branch}"
            approval_context.phase("push_started", {
                "h0": _rev_parse(wt_path, f"refs/remotes/origin/{branch}"),
                "h1": approval_context.frozen_sha, "remote_ref": f"refs/heads/{branch}",
            })
        proc = _gs._run_git(
            ["push", "origin", push_src],
            cwd=wt_path, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
        )
        if proc.returncode != 0:
            raise _command_error(proc, "push", "push_rejected", "Git push was rejected")
        if approval_context is not None:
            approval_context.phase("pushed", {"remote_head": approval_context.frozen_sha})
            record_clean_approval_retry("pushed", None)
        else:
            _gs._set_status(group_id, "pushed")
        # Approval keeps the terminal ledger and slot intact until its DB
        # transaction decides; manual finalize preserves immediate cleanup.
        if approval_context is None:
            _gs._cleanup_group_slot(project_id, group_id)
        return _finalize_result(
            group_id, project_id, action, "pushed",
            pushed=True, artifacts=excluded_artifacts,
            staged_new_file_count=staged_new_file_count,
            emit=approval_context is None,
        )

    if action == "commit_only":
        # NR §3: a local-only commit cannot be followed by terminal cleanup
        # (nothing has left the worktree) — leave the group `waiting` so
        # merge/push/archive can still be chosen for it later.
        _gs._set_status(group_id, "waiting")
        return _finalize_result(
            group_id, project_id, "commit_only", "waiting",
            artifacts=excluded_artifacts,
            staged_new_file_count=staged_new_file_count,
        )

    # action == "merge" / "merge_only"
    # the attempt record exists BEFORE any merge work — clean
    # merges included — with the target pinned in it. Every exit below either
    # completes it, turns it into the conflict session, or closes it as failed.
    assert target is not None
    attempt = merge_target.open_attempt(
        group_id, target, action, holder, attempt_owner, origin=opts.origin,
    )
    try:
        return _finalize_merge_attempt(
            group_id, project_id, cfg, attempt, action, branch, base_root,
            username=username, secret=secret, author_env=author_env,
            excluded_artifacts=excluded_artifacts,
            staged_new_file_count=staged_new_file_count,
            approval_context=approval_context,
            finish_merged=finish_merged,
            recheck_after_sync=opts.recheck_after_sync,
        )
    except BaseException as exc:
        # Only an attempt still in progress is closed as failed — one that has
        # already become a conflict session or completed is left as it is.
        merge_target.fail_attempt(attempt, _attempt_error(exc))
        raise


def _finish_unpushed_merge_recovery(
    group_id: str, project_id: str, target: "merge_target.MergeTargetContext", action: str,
    branch: str, base_root: Path, base_branch: str, merge_commit: str, *,
    holder: str, attempt_owner: str, origin: Optional[str], username, secret,
    finish_merged: Callable[..., dict],
) -> dict:
    """: the manual path's unpushed-merge recovery (finalize's own
    recovery is unchanged). No new merge is made. The attempt row naming the old merge
    commit is written BEFORE any fetch or push, so E10/E11 and a restart can find it, and
    the merge is completed through that row."""
    from flowgate.delivery.gate.merge import review as _gs
    recorded = merge_target.recorded_manual_merge(group_id, target.target_branch, merge_commit)
    if recorded is not None:
        # The same merge already has its completed manual row: its push is E11's job.
        raise GitServiceError(
            409, "nothing_to_merge", "this merge is already recorded; push it from its merge result",
            details={"reason": "already_recorded", "merge_id": recorded,
                     "push_via": "merge_result_push"},
        )
    _log.warning(
        "manual merge %s: branch %s is already merged into local %s by %s but not "
        "recorded — completing that merge", group_id, branch, base_branch, merge_commit,
    )
    attempt = merge_target.open_attempt(
        group_id, target, action, holder, attempt_owner,
        origin=origin, recovery_merge_commit=merge_commit,
    )
    try:
        wants_push = action == "merge"
        already_published = False
        if wants_push:
            # Pruned: a Base branch deleted on origin must not look published through its
            # stale tracking ref (finalize()'s own recovery branch is unchanged).
            proc = _gs._run_git(
                ["fetch", "--prune", "origin"],
                cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if proc.returncode != 0:
                raise _command_error(proc, "fetch")
            already_published = _is_ancestor(
                base_root, merge_commit, f"refs/remotes/origin/{base_branch}",
            ) is True
        if wants_push and not already_published:
            push = _gs._run_git(
                ["push", "origin", base_branch],
                cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if push.returncode != 0:
                # As in finalize: the merge predates this request and is never rewound.
                _gs._set_status(group_id, "waiting")
                raise _command_error(push, "push", "push_rejected", "Git push was rejected")
        return finish_merged(
            _rev_parse(base_root, merge_commit, short=True) or merge_commit[:7],
            wants_push, attempt, recovered=True,
        )
    except BaseException as exc:
        merge_target.fail_attempt(attempt, _attempt_error(exc))
        raise


def _finalize_result(
    group_id: str, project_id: str, action: str, status: str, *,
    pushed: bool = False, artifacts: Sequence[str] = (),
    staged_new_file_count: int = 0, emit: bool = True,
) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    if emit and status in ("pushed", "merged"):
        _gs._emit("git_finalize_done", project_id, group_id, {
            "project": project_id, "group_id": group_id,
            "action": action, "status": status, "merge_commit": None,
            **_artifact_payload(artifacts, staged_new_file_count),
        })
    return {
        "ok": True,
        "result": {
            "action": action, "status": status, "merge_commit": None,
            "pushed": pushed, "merge_id": None, "conflict_files": [],
            **_artifact_payload(artifacts, staged_new_file_count),
        },
    }
