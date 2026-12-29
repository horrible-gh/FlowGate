"""Durable manual Git sequences. The browser submits once and only observes.

Each effect has a persisted phase. Child publish jobs use deterministic identities;
the parent never holds a Git lock while waiting. Ambiguous crash evidence parks the
run for recovery rather than replaying a commit or update against new user edits.
"""
from __future__ import annotations

import json
import logging

from flowgate.infra.db import operation_job as jobs
from flowgate.infra.db.connection import now_iso
from flowgate.delivery.gate.merge import review as gs
from flowgate.delivery.gate.jobs import store as store, runner as runner
from flowgate.infra.git.locks import instance_registry
from flowgate.infra.git.worktree import manual as manual
from flowgate.delivery.gate.merge.branches import manual as manual_merge
from flowgate.delivery.gate.merge.finalize import service as finalize
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.delivery.gate.merge import commit_suggest
from flowgate.infra.git import remote_refresh
from flowgate.delivery.gate.publish import base as base_publish
from flowgate.infra.git.locks import manager as lock_manager
from flowgate.infra.git.base import scope as scope_base
from flowgate.infra.git.credentials import GitServiceError
from flowgate.shared import ai_run_ports, commit_style

KIND = "git_execution"
STEPS = {"commit": ["commit"], "merge": ["commit", "update", "merge"],
         "push": ["commit", "update", "merge", "push"]}
UPDATE_SKIP = frozenset(("git_error", "base_dirty", "base_diverged", "merge_conflict_open",
    "update_unavailable", "group_work_base_unverified", "group_work_base_diverged",
    "group_work_base_source_rewritten", "group_work_base_record_failed"))
WAIT_CODES = frozenset(("git_busy", "group_lease_active", "run_already_active",
                       "branch_merge_claim_active", "graph_execution_active"))
# A transient remote / network failure is retried where every git command runs
# (``infra.git.command._run_git``, REMOTE_RETRY_DELAYS), for every step of a run alike - the fetch of
# the update step as much as the fetch around a push. Do not wrap the fetch in another retry loop
# (the two loops would multiply to 9 tries). The retry waits inside the same claim, never in retry_wait.

_log = logging.getLogger(__name__)


def _json(value):
    return json.loads(value) if isinstance(value, str) and value else value or {}


def _jobs(group_id):
    return jobs.jobs_of_group(group_id, KIND, (*jobs.WAITING_STATUSES,
        *jobs.EXECUTING_STATUSES, *jobs.TERMINAL_STATUSES, "recovery_required"))


def _conflict_ai(group_id, merge_id):
    """The AI resolver of the conflict session this run waits on -
    ``{"state": "running"}`` while one works, ``{"state": "failed", code, path, lines, ...}`` after one
    ended with conflicts left (``rejected`` = refused but its run is not over), else None. Read only."""
    try:
        from flowgate.ai.invoke.engine import diagnostics
        from flowgate.delivery.gate.merge import conflict
        live = diagnostics.get_active_status(group_id)
        if live.get("active") and live.get("action_scope") == "resolve_conflict":
            return {"state": "running", "runId": live.get("run_id")}
        session = gs.db_git.get_session(merge_id)
        going_on = conflict.resolver_continuing(session) if session and session["status"] == "open" else None
        if going_on is not None:   # Keep the resolver active between runs.
            return {"state": "running", "runId": going_on.get("run_id")}
        attempt = conflict.resolver_attempt(session) if session and session["status"] == "open" else None
        if not attempt:
            return None
        return {"state": "failed", "runId": attempt.get("run_id"), "code": attempt.get("code"),
                "path": attempt.get("path"), "lines": attempt.get("lines") or [],
                "lineCount": attempt.get("line_count") or 0, "provider": attempt.get("provider")}
    except Exception:
        return None


def view(job):
    if not job:
        return None
    p, ev = _json(job.get("payload")), _json(job.get("evidence"))
    completed = ev.get("completed", p.get("completed", []))
    status = job["status"]
    result = _json(job.get("result"))
    waiting_on = ev.get("merge_id") if status not in jobs.TERMINAL_STATUSES else None
    conflict_ai = _conflict_ai(job["group_id"], waiting_on) if waiting_on else None
    return {"conflictAi": conflict_ai,
        "jobId": job["job_id"], "scope": p["scope"], "target": p.get("target"),
        "steps": p["steps"], "completed": completed, "cursor": len(completed),
        "status": (result.get("status", "complete") if status == "succeeded" else
                   "stopped" if status in ("failed", "cancelled", "recovery_required") else "running"),
        "error": job.get("last_error_code"), "detail": ev.get("detail"), "pushReject": ev.get("push_reject"),
        "skipped": ev.get("skipped", {}), "skippedDetail": ev.get("skipped_detail", {}),
        "mergeId": ev.get("merge_id"),
        "jobStatus": status, "childJobId": ev.get("child_id")}


def latest(group_id):
    rows = _jobs(group_id)
    active = [j for j in rows if j["status"] not in jobs.TERMINAL_STATUSES]
    return view(max(active or rows, key=lambda j: _json(j.get("payload")).get("sequence", 0))) if rows else None


def start(group_id, *, scope, target=None, message="", styled=False, provider_id=None, user_id=None,
          paths=None, all=False, request_id, resume_from=None, commit_remaining=False):
    """``user_id``: who started it; an AI-written message follows this person's commit message style. ``styled``:
    ``message`` is such a message already."""
    if scope not in STEPS or bool(paths is not None) == bool(all) or (paths is not None and not paths):
        raise GitServiceError(422, "invalid_request", "Choose a scope and files")
    project_id = gs._project_of_group(group_id)
    install()
    outcome, lock = lock_manager.acquire_group(project_id, group_id, holder_kind="source_mutation")
    if not outcome.ok:
        raise GitServiceError(409, "git_busy", "Another Git operation is in progress")
    try:
        rows = _jobs(group_id)
        request = dict(group_id=group_id, scope=scope, target_branch=target, message=message,
                       provider_id=provider_id, paths=paths, all=all, resume_from=resume_from,
                       commit_remaining=commit_remaining, client_request_key=request_id)
        key = store.derive_request_key(KIND, project_id, request)
        existing = jobs.get_job_by_key(project_id, KIND, store._sha256_hex(key))
        if existing:
            if existing["request_fingerprint"] != store.fingerprint(KIND, project_id, request):
                raise GitServiceError(409, "request_key_conflict", "Request identity has different inputs")
            return view(existing)
        active = [j for j in rows if j["status"] not in jobs.TERMINAL_STATUSES]
        if active:
            # Duplicate clicks / another browser attach to the run that already owns this Flow.
            return view(active[-1])
        completed = []
        skipped = {}
        skipped_detail = {}
        retry_sync = False
        merged_id = None
        if resume_from:
            old = store.get_job(resume_from)
            if not old or old.get("group_id") != group_id or old.get("kind") != KIND or old["status"] not in jobs.TERMINAL_STATUSES:
                raise GitServiceError(409, "invalid_execution", "Execution cannot be resumed")
            previous = _json(old["payload"])
            scope, target = previous["scope"], previous.get("target")
            completed = list(_json(old.get("evidence")).get("completed", []))
            skipped = _json(old.get("evidence")).get("skipped", {})
            skipped_detail = _json(old.get("evidence")).get("skipped_detail", {})
            retry_sync = (_json(old.get("evidence")).get("push_reject") or {}).get("kind") == "remote_ahead"
            merged_id = _json(old.get("evidence")).get("merged_id")
            if commit_remaining:
                completed = []
            elif "merge" in completed and target and _rolled_back(group_id, target, merged_id):
                # A rolled-back merge is merged again before the push.
                completed = [s for s in completed if s not in ("merge", "push")]
            if "merge" not in completed:
                merged_id = None
        state = manual.worktree_status(group_id)
        if not state["worktree_available"]:
            raise GitServiceError(409, "git_unavailable", "Worktree is unavailable")
        if scope != "commit" and not target:
            target = manual_merge.merge_view(group_id)["default_target"]
        payload = dict(scope=scope, target=target, steps=STEPS[scope], message=message,
            styled=styled, provider_id=provider_id, user_id=user_id, selection={"paths": paths} if paths is not None else {"all": True},
            worktree_token=state["worktree_token"], completed=completed, skipped=skipped,
            skipped_detail=skipped_detail, retry_sync=retry_sync, merged_id=merged_id,
            sequence=max((_json(j.get("payload")).get("sequence", 0) for j in rows), default=0)+1)
        cr = store.create_or_get_job(KIND, project_id, request, group_id=group_id,
                                    payload=payload, wake=False)
        if not cr.ok:
            raise GitServiceError(503, "job_store_unavailable", "Could not register execution")
    finally:
        lock_manager.release(lock, outcome.lock_key)
    store.notify_created(cr.job)
    return view(cr.job)


def _save(ctx, phase, ev):
    store.ensure_lease(ctx)
    store.job_write(ctx, phase=phase, evidence=ev, last_error_code=None)


def _wait(ctx, ev, code=None, seconds=3):
    # Polling children and human conflict review is not a failed attempt, nor a worker wait.
    store.job_write(ctx, evidence=ev, status="retry_wait", last_error_code=code,
        available_at=instance_registry.add_seconds(now_iso(), seconds),
        lease_owner=None, lease_token=None, lease_until=None)


def _fail(code):
    raise GitServiceError(409, code, code)


def _fetch(ctx, ev):
    """Refresh the remote-tracking refs. Transient failures are retried by ``_run_git``. A remaining failure
    keeps its cause in ``ev["detail"]`` for the stop reason and is logged with git's last line."""
    try:
        remote_refresh.fetch_refs(ctx.job["project_id"], ctx.job["group_id"])
    except GitServiceError as exc:
        details = exc.details or {}
        if exc.code == "git_error" and details.get("stage") == "fetch":
            ev["detail"] = details.get("cause") or "unknown"
            _log.warning("git_execution fetch failed after retries: job=%s cause=%s git=%s",
                         ctx.job_id, ev["detail"], exc.diagnostic)
        raise


def _advance(ctx, ev, step):
    ev["completed"] = [*ev.get("completed", []), step]
    for key in ("child_id", "child_payload", "merge_id", "commit", "update", "detail"):
        ev.pop(key, None)
    _save(ctx, "next", ev)


def _commit(ctx, p, ev):
    gid = ctx.job["group_id"]
    if ctx.job["phase"] != "commit_apply":
        state = manual.worktree_status(gid)
        if not state["worktree_available"]:
            _fail("git_unavailable")
        if not state["counts"]["changed"]:
            return
        if state["worktree_token"] != p["worktree_token"]:
            _fail("worktree_changed")
        selected = p["selection"]
        if "paths" in selected:
            excluded = [f["path"] for f in state["files"] if f["staged"] and f["path"] not in selected["paths"]]
            if excluded:
                manual.unstage(gid, paths=excluded, worktree_token=state["worktree_token"])
                state = manual.worktree_status(gid)
        manual.stage(gid, **selected, worktree_token=state["worktree_token"])
        state = manual.worktree_status(gid)
        if not state["counts"]["staged"]:
            _fail("nothing_staged")
        message, styled = p["message"], bool(p.get("styled"))
        if not message.strip():
            if not p.get("provider_id"):
                _fail("commit_message_required")
            suggestion = commit_suggest.suggest(gid, provider_id=p["provider_id"], user_id=p.get("user_id"))
            if suggestion["index_token"] != state["index_token"]:
                _fail("worktree_changed")
            message, styled = suggestion["suggested"], bool(suggestion.get("styled"))
        # The lines of a styled message are kept, and its characters judged, as they were written.
        ev["commit_message"], ev[commit_style.MARK] = message if styled else message.strip(), styled
        ev["commit_index"] = state["index_token"]
    def before_commit(root, snapshot):
        ev["commit"] = {"head": snapshot.head, "tree": manual._git(root, ["write-tree"]).strip()}
        _save(ctx, "commit_apply", ev)
    manual.commit(gid, message=ev["commit_message"], styled=bool(ev.get(commit_style.MARK)),
                  index_token=ev["commit_index"], before_commit=before_commit)


def _update(ctx, ev):
    if ctx.job["phase"] == "update_record":
        proof = ev["update"]
        with manual.mutation_context(ctx.job["group_id"]) as (pid, cfg, _, root):
            store.ensure_lease(ctx)
            scope_base.record_update(pid, ctx.job["group_id"], root,
                source_ref=proof["source_ref"], source_sha=proof["source_sha"],
                floor_before=proof["floor_before"], path="clean", config=cfg,
                recorded_with=lambda head: store.insert_pull_card(
                    pid, ctx.job["group_id"], start_head=proof["head"], result_head=head,
                    requested_by=ctx.job.get("requested_by")))
        ai_run_ports.base_pulled(ctx.job["group_id"])
        return {"status": "updated"}
    def before_update(evidence):
        ev["update"] = evidence
        _save(ctx, "update_apply", ev)
    return finalize.update_from_base(ctx.job["group_id"], require_clean=True, before_update=before_update,
                                     actor=ctx.job.get("requested_by"))["result"]


def _sync(ctx, p, ev):
    from flowgate.delivery.gate.decisions import manual_sync
    def started(proof):
        ev["sync"] = proof
        _save(ctx, "sync_apply", ev)
    result = manual_sync.sync(ctx.job["group_id"], p["target"], on_started=started)
    if result["status"] == "conflict":
        ev.update(merge_id=result["merge_id"], sync_conflict=True)
        _save(ctx, "conflict", ev)
        _wait(ctx, ev, "merge_conflict")
        return False
    ev["sync_done"] = True
    _save(ctx, "push", ev)
    return True


def _rolled_back(group_id, target, merged_id):
    """Whether the merge this run completed (else the target's latest) was rolled back."""
    if merged_id is not None:
        row, _ = merge_target.manual_merge_standing(group_id, merged_id)
        return bool(row and row["rolled_back"])
    return merge_target.latest_manual_rolled_back(group_id, target)


def _merge_result(group_id, target):
    """The target's latest completed manual merge row, or None when the Flow never merged into it."""
    return next((r for r in manual_merge.merge_results_view(group_id)["results"]
                 if r["target"]["target_branch"] == target), None)


def _child(ctx, p, ev, step):
    gid = ctx.job["group_id"]
    if "child_payload" not in ev:
        if step == "merge":
            state = manual_merge.merge_view(gid, p["target"])
            if manual_merge.is_nothing_to_merge(state):
                return {}
            if not state["can_merge"]:
                _fail((state["blocked"] or [{"code": "merge_blocked"}])[0]["code"])
            child = dict(action=manual_merge.MANUAL_MERGE, git_action="merge_only", target_branch=p["target"])
        else:
            _fetch(ctx, ev)
            if _rolled_back(gid, p["target"], ev.get("merged_id")) and (
                    ev.get("merged_id") is not None
                    or not manual_merge.is_nothing_to_merge(manual_merge.merge_view(gid, p["target"]))):
                _fail("merge_target_moved")
            row = _merge_result(gid, p["target"])
            if row is None:
                # Never merged into the target: nothing ahead means nothing to push, not an unreadable status.
                if manual_merge.is_nothing_to_merge(manual_merge.merge_view(gid, p["target"])):
                    return {}
                _fail("merge_result_missing")
            if not row["remote"]["measured"]:
                _fail("status_unavailable")
            if row["remote"]["contains_merge_commit"] and row["remote"]["local_ahead_count"] == 0:
                return {}
            if not row["push_available"]:
                _fail(row["push_blocked_reason"] or "push_blocked")
            child = dict(action=manual_merge.MERGE_RESULT_PUSH, group_id=gid,
                merge_id=row["merge_id"], merge_commit=row["merge_commit"], target_branch=p["target"],
                is_project_base=row["target"]["is_project_base"])
        ev["child_payload"] = child
        _save(ctx, "child", ev)
    child = ev["child_payload"]
    cr = store.create_or_get_job(base_publish.KIND, ctx.job["project_id"],
        {"action": child["action"], "source_identity": f"execution:{ctx.job_id}:{step}"},
        group_id=gid, payload=child)
    if not cr.ok:
        _fail("job_store_unavailable")
    job = cr.job
    ev["child_id"] = job["job_id"]
    if job["status"] not in jobs.TERMINAL_STATUSES:
        _wait(ctx, ev, job.get("last_error_code"))
        return None
    if job["status"] != "succeeded":
        reject = _json(job.get("evidence")).get("push_reject")
        if reject:
            ev["push_reject"] = reject
        _fail(job.get("last_error_code") or "request_failed")
    return _json(job.get("result")).get("result", {})


def _remaining(ctx, p, ev):
    gid = ctx.job["group_id"]
    state = manual.worktree_status(gid)
    remains = any(state["counts"].get(k) != 0 for k in ("changed", "staged", "hidden", "managed_dirty"))
    if p["scope"] != "commit":
        state = manual_merge.merge_view(gid, p["target"])
        remains |= not manual_merge.is_nothing_to_merge(state) or (not ev.get("skipped", {}).get("update") and state["work_base_behind"] != 0)
    if p["scope"] == "push":
        _fetch(ctx, ev)
        row = _merge_result(gid, p["target"])
        # No merge result: anything still to merge is already counted by is_nothing_to_merge above.
        if row is not None:
            remote = row["remote"]
            remains |= (not remote["measured"] or remote["contains_merge_commit"] is not True
                        or remote["local_ahead_count"] != 0)
    return bool(remains)


def run(ctx, entry):
    p, ev = _json(ctx.job["payload"]), _json(ctx.job.get("evidence"))
    ev.setdefault("completed", p.get("completed", []))
    ev.setdefault("skipped", p.get("skipped", {}))
    ev.setdefault("skipped_detail", p.get("skipped_detail", {}))
    ev.setdefault("merged_id", p.get("merged_id"))
    step = None
    try:
        if ctx.job["phase"] == "conflict":
            session = gs.db_git.get_session(ev["merge_id"])
            if not session or session["status"] not in ("open", "done"):
                # An accepted resolution that could not be recorded is
                # undone and its session aborted; say that, not "conflict session aborted".
                from flowgate.delivery.gate.merge import conflict
                failure = conflict.update_record_failure(session)
                _fail(failure["code"] if failure and failure.get("code") else "merge_aborted")
            if session["status"] == "open":
                _wait(ctx, ev, "merge_conflict")
                return
            if ev.pop("sync_conflict", False):
                ev["sync_done"] = True
                ev.pop("merge_id", None)
                _save(ctx, "push", ev)
            else:
                if p["steps"][len(ev["completed"])] == "merge":
                    ev["merged_id"] = ev["merge_id"]
                _advance(ctx, ev, p["steps"][len(ev["completed"])])
        while len(ev["completed"]) < len(p["steps"]):
            store.ensure_lease(ctx)
            step = p["steps"][len(ev["completed"])]
            if ctx.job["phase"] in ("start", "next"):
                _save(ctx, step, ev)
            result = {}
            if step == "commit":
                _commit(ctx, p, ev)
            elif step == "update":
                try:
                    result = _update(ctx, ev)
                except GitServiceError as exc:
                    if exc.code not in UPDATE_SKIP:
                        raise
                    ev.setdefault("skipped", {})["update"] = exc.code
                    # Explain why the update step's fetch still failed after the retries
                    # (timeout / network / auth / ...), so the result line can say it, not only the code.
                    cause = (exc.details or {}).get("cause") if exc.code == "git_error" else None
                    if cause:
                        ev.setdefault("skipped_detail", {})["update"] = cause
                    _log.warning("git_execution update skipped: job=%s code=%s cause=%s git=%s",
                                 ctx.job_id, exc.code, cause, exc.diagnostic)
            else:
                if step == "push" and p.get("retry_sync") and not ev.get("sync_done"):
                    if not _sync(ctx, p, ev):
                        return
                result = _child(ctx, p, ev, step)
                if result is None:
                    return
                if step == "merge" and result.get("status") == "merged" and result.get("merge_id"):
                    ev["merged_id"] = result["merge_id"]
            if result.get("status") == "conflict":
                ev["merge_id"] = result["merge_id"]
                _save(ctx, "conflict", ev)
                _wait(ctx, ev, "merge_conflict")
                return
            _advance(ctx, ev, step)
        _save(ctx, "verify", ev)
        result = {"status": "remaining" if _remaining(ctx, p, ev) else "complete"}
        return store.RunResult(store.SUCCESS, result=result)
    except GitServiceError as exc:
        if exc.code in WAIT_CODES:
            _wait(ctx, ev, exc.code)
            return
        if exc.code == "git_error" and step == "commit":
            # Explain why the commit step's git failed (index_lock, ref_lock,
            # timeout, ...) -- the run's ``detail`` the Git tab words, and the path-free git step / last
            # line in the run record. A stale lock was already cleared by ``_run_git`` when it could be.
            details = exc.details or {}
            ev["detail"] = details.get("cause") or "unknown"
            ev["git_failure"] = {k: details[k] for k in ("stage", "cause", "summary") if details.get(k)}
            _log.warning("git_execution commit failed: job=%s stage=%s cause=%s git=%s", ctx.job_id,
                         details.get("stage"), ev["detail"], details.get("summary"))
        store.job_write(ctx, evidence=ev)
        return store.RunResult(store.PERMANENT, code=exc.code)


def decide(job):
    phase, gid = job["phase"], job["group_id"]
    ev = _json(job.get("evidence"))
    if phase == "sync_apply":
        session = gs.db_git.get_session(ev["sync"]["merge_id"])
        if session and session["status"] == "done":
            return runner.Decision(runner.APPLIED_NEXT, next_phase="push", evidence={"sync_done": True})
        if session and session["status"] == "open":
            if merge_target.attempt_phase(session) == merge_target.PHASE_CONFLICT:
                return runner.Decision(runner.APPLIED_NEXT, next_phase="conflict",
                    evidence={"merge_id": session["merge_id"], "sync_conflict": True})
        return runner.Decision(runner.UNDECIDABLE, code="sync_evidence_unsettled")
    if phase not in ("commit_apply", "update_apply", "update_record"):
        return runner.Decision(runner.NOT_APPLIED)
    _, _, state, root = manual._context(gid)
    head = manual._git(root, ["rev-parse", "HEAD"]).strip()
    if phase == "commit_apply":
        proof = ev["commit"]
        if head == proof["head"]:
            snapshot = manual.read_index_snapshot(gid)
            if snapshot.index_token == ev["commit_index"]:
                return runner.Decision(runner.NOT_APPLIED)
        elif (manual._git(root, ["show", "-s", "--format=%P", head]).strip() == proof["head"]
              and manual._git(root, ["rev-parse", "HEAD^{tree}"]).strip() == proof["tree"]):
            return runner.Decision(runner.APPLIED_NEXT, next_phase="next",
                evidence={"completed": [*ev.get("completed", []), "commit"]})
    else:
        proof = ev["update"]
        session = gs.db_git.get_open_session_by_group(gid)
        if session and gs.db_git.session_context(session).get("source_sha") == proof["source_sha"]:
            return runner.Decision(runner.APPLIED_NEXT, next_phase="conflict", evidence={"merge_id": session["merge_id"]})
        if (state.get("work_base_sync_sha") == proof["source_sha"]
                and scope_base.is_ancestor(root, proof["source_sha"], head)):
            return runner.Decision(runner.APPLIED_NEXT, next_phase="next",
                evidence={"completed": [*ev.get("completed", []), "update"]})
        if (not session and not gs._rev_parse(root, "MERGE_HEAD")
                and manual._git(root, ["show", "-s", "--format=%P", head]).strip().split()
                    == [proof["head"], proof["source_sha"]]):
            return runner.Decision(runner.APPLIED_NEXT, next_phase="update_record")
        if head == proof["head"] and not session and not gs._rev_parse(root, "MERGE_HEAD") and not gs._unmerged_paths(root):
            return runner.Decision(runner.NOT_APPLIED, resume_phase="update")
    return runner.Decision(runner.UNDECIDABLE, code="execution_evidence_changed")


def install():
    base_publish.install()
    runner.register_executor(KIND, run)
    for phase in ("start", "next", "commit", "commit_apply", "update", "update_apply", "merge", "push", "child", "conflict", "verify", "sync_apply", "update_record"):
        runner.register_decider(KIND, phase, decide)
