"""Durable, bounded automatic resolution of graph_attempt_merge sessions only.

Each dispatch is recorded before the provider worker is registered. Recovery never
replays a dispatch: it follows its run/lease, or counts an interrupted admission as
one failed attempt. A database claim serializes coordinators across processes;
versioned writes fence human intervention. Git writes additionally hold G.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from urllib.parse import urlsplit

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.delivery.gate.repository import git_integration as sessions
from flowgate.delivery.gate.merge.resolver_continue import CONTINUE, ai_failure_values, decide, end_reason
from flowgate.flow.graph.store import run_store
from flowgate.infra.git.credentials import GitServiceError
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages

log = logging.getLogger(__name__)
TIMEOUT = 600
CLAIM_SECONDS = 900
_dispatch = ContextVar("graph_merge_auto_dispatch", default=None)
_commit = ContextVar("graph_merge_auto_commit", default=None)
_claim_owner = ContextVar("graph_merge_auto_claim", default=None)
_loop_lock = threading.Lock()
_loop = None
_m = tables.graph_merge_auto_resolve.c


def _of_merge(merge_id):
    """The row of ``merge_id``; no row for None (SQLite lets the key be NULL, and ``== None`` would be IS NULL)."""
    return sa.null() if merge_id is None else _m.merge_id == merge_id


def available():
    store = get_store()
    return bool(store and hasattr(store, "table_exists") and store.table_exists("graph_merge_auto_resolve"))


def get(merge_id):
    if not available():
        return None
    row = get_store()._fetch_one(sa.select(tables.graph_merge_auto_resolve).where(_of_merge(merge_id)))
    if row:
        row["data"] = json.loads(row["payload"])
    return row


def save(row):
    data = row["data"]
    n = get_store()._execute_affected(
        sa.update(tables.graph_merge_auto_resolve)
        .where(_of_merge(row["merge_id"]), _m.version == row["version"])
        .values(state=data["state"], payload=json.dumps(data, ensure_ascii=False), version=_m.version + 1))
    if n != 1:
        raise RuntimeError("auto_resolution_changed")
    row["version"] += 1
    row["state"] = data["state"]


def wire(row, *, stored=False):
    """The row as the screen reads it, the reasons in the request's language. ``stored``: the attempts as the row
    keeps them, for an event each subscriber reads in its own language."""
    if not row:
        return None
    d = row["data"]
    out = {k: d[k] for k in ("state", "attempt", "max_attempts", "attempts", "unresolved")}
    out["phase"] = d.get("phase")
    out["waiting"] = d.get("waiting")
    out["count"] = len(sessions.remaining_conflicts(row["merge_id"]))
    return out if stored else stored_messages.auto_resolve(out, request_locale.current_locale())


def view(flow_id, node_key, attempt_id=None):
    if not available():
        return None
    query = sa.select(_m.merge_id).where(_m.group_id == flow_id, _m.node_key == node_key)
    if attempt_id:
        query = query.where(_m.attempt_id == attempt_id)
    row = get_store()._fetch_one(query.order_by(_m.merge_id.desc()).limit(1))
    return wire(get(row["merge_id"])) if row else None


def working(run_id):
    return available() and bool(get_store()._fetch_one(
        sa.select(_m.merge_id).where(_m.run_id == run_id, _m.state == 'running')))


def start(attempt, merge_id):
    if not get(merge_id):
        run = run_store.run_by_id(attempt["run_id"])
        state = "skipped_paused" if not run or run["status"] in ("paused", "stopping") else "running"
        # ``locale``: the language of the execution that made this resolution; its later runs, on the coordinator's
        # thread, speak it too.
        d = dict(state=state, attempt=1, max_attempts=3, attempts=[], unresolved=[], phase="next", ai_run_id=None,
                 locale=request_locale.current_locale())
        try:
            get_store()._execute(sa.insert(tables.graph_merge_auto_resolve).values(
                merge_id=merge_id, attempt_id=attempt["attempt_id"], group_id=attempt["group_id"],
                node_key=attempt["node_key"], run_id=attempt["run_id"], state=state, payload=json.dumps(d)))
        except Exception:
            if not get(merge_id):
                raise
    ensure_loop()


def claim(merge_id, owner):
    return get_store()._execute_affected(
        sa.update(tables.graph_merge_auto_resolve)
        .where(_of_merge(merge_id), sa.or_(_m.owner.is_(None), _m.claim_until < int(time.time())),
               _m.state.in_(('running', 'skipped_paused')))
        .values(owner=owner, claim_until=int(time.time()) + CLAIM_SECONDS, version=_m.version + 1)) == 1


def assert_running(merge_id):
    row = get(merge_id)
    run = run_store.run_by_id(row["run_id"]) if row else None
    if not row or row["state"] != "running" or not run or run["status"] not in ("running", "idle"):
        raise GitServiceError(409, "auto_resolution_stopped", "Automatic conflict resolution stopped")
    owner = _claim_owner.get()
    if owner is not None and (row["owner"] != owner or row["claim_until"] < int(time.time())):
        raise GitServiceError(409, "auto_resolution_claim_lost", "Automatic coordinator ownership changed")
    return row


def before_resolve(merge_id, resolver_run_id):
    row = get(merge_id)
    if not row:
        return
    if resolver_run_id is None:
        stop_by_person(merge_id, locked=True)
    elif resolver_run_id in row["data"].get("run_ids", []):
        current = assert_running(merge_id)
        if current["data"].get("ai_run_id") != resolver_run_id:
            raise GitServiceError(409, "stale_auto_resolver", "This automatic attempt has ended")


def before_commit(merge_id, root):
    if _commit.get() != merge_id:
        return
    assert_running(merge_id)
    from flowgate.flow.graph.run.result import verify as result_verify
    from flowgate.delivery.gate.merge import review as git
    tree = git._run_git(["write-tree"], cwd=root)
    if tree.returncode:
        raise GitServiceError(409, "verification_failed", "Cannot read resolved index")
    verdict = result_verify.check(root, git._rev_parse(root, "HEAD"), tree.stdout.strip())
    if verdict["status"] != result_verify.PASSED:
        raise GitServiceError(422, "verification_failed", json.dumps(verdict, ensure_ascii=False))


def stop_by_person(merge_id, *, locked=False):
    row = get(merge_id)
    if not row or row["state"] not in ("running", "skipped_paused"):
        return
    if not locked:
        from flowgate.flow.graph.run.result import merge as rm
        from flowgate.flow.graph.run.execution import workspace
        project = rm._project_of(row["group_id"])
        lock = rm.git_commit._acquire_group_lock(project, row["group_id"], "graph_attempt_merge", no_wait=True)
        if lock is None:
            raise GitServiceError(409, "git_busy", "Automatic merge is completing; retry the human action")
        try:
            return stop_by_person(merge_id, locked=True)
        finally:
            rm.git_commit._release_group_lock(lock)
    while True:
        row = get(merge_id)
        if not row or row["state"] not in ("running", "skipped_paused"):
            return
        row["data"]["state"] = "stopped_by_person"
        try:
            save(row)
            cancel(row)
            return
        except RuntimeError:
            continue


def cancel(row):
    from flowgate.ai.invoke import service as ai
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.ai.invoke.repository import group_ai_leases
    run_id = row["data"].get("ai_run_id")
    if not run_id:
        return
    lease = group_ai_leases.get_active(row["group_id"])
    if lease and lease.get("run_id") == run_id and lease.get("token_id"):
        token_service.revoke(lease["token_id"], reason="graph_auto_resolution_stopped")
    try:
        ai.cancel_run(run_id)
    except Exception:
        log.info("Automatic resolver %s no longer local; token fenced", run_id)


def admission_requested(merge_id):
    if merge_id is not None and _dispatch.get() is None:
        stop_by_person(merge_id)


def bind_run(run):
    dispatch = _dispatch.get()
    if dispatch is None:
        return
    merge_id, no = dispatch
    row = assert_running(merge_id)
    if row["data"]["attempt"] != no or row["data"]["phase"] != "launching":
        raise RuntimeError("auto_resolution_changed")
    row["data"].update(ai_run_id=run["run_id"], phase="waiting")
    row["data"].setdefault("run_ids", []).append(run["run_id"])
    save(row)  # before the worker can run; a failed write refuses admission


def notify(row):
    from flowgate.delivery.gate.merge import review as git
    from flowgate.flow.graph.run.execution import service as execution
    from flowgate.flow.graph.run.result import merge as result_merge
    project = result_merge._project_of(row["group_id"])
    try:
        git._emit("git_status_changed", project, row["group_id"],
                  {"group_id": row["group_id"], "merge_id": row["merge_id"],
                   "reason": "conflict_auto_" + row["data"]["state"], "auto_resolve": wire(row, stored=True)})
    finally:
        result_merge._after(row["attempt_id"])
        execution.settle(row["group_id"])


def unresolved(row):
    from flowgate.delivery.gate.merge import conflict
    from flowgate.infra.storage.safe_path import resolve_in_root
    _, _, _, root = conflict._session_context(row["group_id"], row["merge_id"])
    out = []
    for path in sessions.remaining_conflicts(row["merge_id"]):
        hunks, start_line = [], None
        target = resolve_in_root(root, path) if root else None
        try:
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines() if target else []
        except OSError:
            lines = []
        for no, line in enumerate(lines, 1):
            if line.startswith("<<<<<<<"):
                start_line = no
            elif line.startswith(">>>>>>>") and start_line is not None:
                hunks.append(dict(start_line=start_line, end_line=no))
                start_line = None
        if start_line is not None:
            hunks.append(dict(start_line=start_line, end_line=len(lines)))
        out.append(dict(path=path, hunks=hunks))
    return out


def reopen_candidate(row):
    # A human edit and reopening a rejected candidate use the same G as commit/resolve.
    from flowgate.flow.graph.run.result import merge as rm
    project = rm._project_of(row["group_id"])
    lock = rm.git_commit._acquire_group_lock(project, row["group_id"], "graph_attempt_merge", no_wait=True)
    if lock is None:
        raise GitServiceError(409, "git_busy", "Candidate is being edited")
    try:
        fresh = assert_running(row["merge_id"])
        if fresh["version"] != row["version"]:
            raise RuntimeError("auto_resolution_changed")
        paths = [f["path"] for f in sessions.session_files(row["merge_id"])]
        sessions.replace_session_files(row["merge_id"], paths)
        session = sessions.get_session(row["merge_id"])
        context = sessions.session_context(session)
        context["review_state"] = "open"
        context.pop("review_fingerprint", None)
        sessions.set_session_context(row["merge_id"], context)
    finally:
        rm.git_commit._release_group_lock(lock)


def check_failure_values(result, reason):
    """The code and values of a failed merge check's verdict, None when ``reason`` is not one."""
    if result != "check_failed" or not reason:
        return None
    try:
        verdict = json.loads(str(reason))
    except (ValueError, TypeError):
        return None
    if not isinstance(verdict, dict):
        return None
    failures = []
    for failure in (verdict.get("failures") or [])[:100]:       # far past what the one-line summary holds
        location = failure.get("path") or "unknown file"
        if failure.get("line") is not None:
            location += ":" + str(failure["line"])
        checker, message = failure.get("checker"), failure.get("message")
        failures.append({"checker": str(checker)[:1000] if checker else None, "location": str(location)[:1000],
                         "message": str(message)[:1000] if message else None})
    return {"code": stored_messages.CHECK_FAILED, "failures": failures,
            "status": str(verdict.get("status") or "unknown")}


def reason_summary(result, reason):
    """Readable display text, with the original diagnostic kept in reason."""
    if not reason:
        return None
    values = check_failure_values(result, reason)
    raw = str(reason) if values is None else stored_messages.failure_text(values, "ko")
    return stored_messages.summary_line(raw)


def finish_attempt(row, result, reason=None, failure=None):
    """``failure``: the code and values of a ``reason`` the server worded, kept to word it for each reader."""
    d = row["data"]
    d["attempts"][-1].update(result=result, reason=" ".join(str(reason).splitlines())[:2000] if reason else None,
                              reason_summary=reason_summary(result, reason), ended_at=now_iso())
    failure = failure or check_failure_values(result, reason)
    if failure:
        d["attempts"][-1][stored_messages.FAILURE_KEY] = failure
    d["ai_run_id"] = None
    if result == "check_failed":
        reopen_candidate(row)
    if result == "resolved":
        d["state"] = "succeeded"
    elif d["attempt"] >= 3:
        d["state"] = "exhausted"
        d["unresolved"] = unresolved(row)
    else:
        d["phase"] = "next"
    save(row)
    try:
        notify(row)
    except Exception:
        log.exception("Automatic resolution outcome recorded; notification failed for %s", row["merge_id"])


def provider_identity(provider):
    """Keep nullable names nullable, including legacy stringified nulls."""
    from flowgate.ai.providers.repository import ai_providers
    def text(value):
        value = value.strip() if isinstance(value, str) else None
        return value if value and value.lower() not in ("none", "null") else None
    provider = provider or {}
    pid = text(provider.get("id"))
    if not pid:
        return None
    name = text(provider.get("name"))
    if not name:
        name = text(ai_providers.get_name_any(pid))
    return {"id": pid, "name": name}


def run_started(d):
    """TIMEOUT counts per run; a run again in the same attempt counts from its own start."""
    return datetime.fromisoformat(d.get("run_started_at") or d["attempts"][-1]["started_at"])


def progressed(d, remaining, record):
    """Continue this attempt only if the run reduced the number of conflicted files."""
    start = d.get("run_remaining")
    return (start is not None and remaining > 0
            and decide(int(start), remaining, 0, end_reason(record or {}), limit=1)[0] == CONTINUE)


def wait_for_run(row, run_id, *, refused=False):
    """Persist admission backpressure separately from actual attempt history."""
    d = row["data"]
    if refused:
        d["pending_attempt"] = d["attempts"].pop()
        d["resume_phase"] = "prepare"  # attempt 2 already replayed; do not replay it twice
    elif d["phase"] != "waiting_for_run":
        d["resume_phase"] = d["phase"]
    waiting = d.get("waiting") or {}
    changed = d["phase"] != "waiting_for_run" or waiting.get("run_id") != run_id
    d.update(phase="waiting_for_run", ai_run_id=None,
             waiting={"reason": "run_in_progress", "run_id": run_id,
                      "since": waiting.get("since") or now_iso()})
    if changed:
        save(row)
        try:
            notify(row)
        except Exception:
            log.exception("Automatic resolution wait notification failed for %s", row["merge_id"])


def providers(row):
    from flowgate.ai.invoke import service as ai
    from flowgate.workspace.project.repository import groups
    from flowgate.flow.card.merge.service import _default_provider
    group = groups.get_by_id(row["group_id"]) or {}
    user = group.get("owner_id") or (run_store.run_by_id(row["run_id"]) or {}).get("started_by")
    catalog = ai.list_runtime_providers(group["project_id"], user)
    chosen = _default_provider(row["group_id"], row["node_key"]) or {"id": catalog.get("default_provider_id")}
    candidates = [p for p in (catalog.get("providers") or [])
                  if p.get("id") and str(p["id"]).strip().lower() not in ("none", "null")]
    if row["data"]["attempt"] == 3:
        # The current attempt may already hold its selection after a 409 wait.
        # Only completed earlier attempts exclude a provider from this attempt.
        used = {a["provider"]["id"] for a in row["data"]["attempts"][:-1] if a.get("provider")}
        chosen = next((p for p in candidates if p.get("id") not in used), None)
    else:
        chosen = next((p for p in candidates if p.get("id") == chosen.get("id")), chosen)
    return group, user, provider_identity(chosen)


def launch(row, group, user, provider):
    from starlette.requests import Request
    from flowgate.flow.graph.engine.nodes.ai_node_starter import api_base_url
    from flowgate.delivery.gate.git_routes import _resolve_conflict_mention_builder
    from flowgate.ai.invoke import service as ai
    base = api_base_url(user)
    parsed = urlsplit(base)
    locale = request_locale.normalize(row["data"].get("locale"))
    request = Request({"type": "http", "method": "POST", "scheme": parsed.scheme,
                       "server": (parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)),
                       "path": parsed.path, "root_path": "", "query_string": b"", "headers": []})
    messages = ["Resolve this card result against the latest flow branch. Preserve both intents. "
                "The server automatically validates and merges the result; no human approval is required."]
    messages += [f"Attempt {a['no']} ({a['mode']}) failed: {a['result']}: {a['reason']}"
                 for a in row["data"]["attempts"][:-1]]
    token = _dispatch.set((row["merge_id"], row["data"]["attempt"]))
    try:
        assert_running(row["merge_id"])
        ai.start_run(project_id=group["project_id"], module=group.get("module"), group_id=row["group_id"],
                     doc_ref="", action_scope="resolve_conflict", mode="single", continuation_target_seq=None,
                     continuation_review_mode=False, continuation_instruction_mode=None, continuation_locale=locale,
                     issued_to=user, api_base_url=base, provider_id=provider["id"], provider_pinned=True,
                     continuation_step_timeout_sec=TIMEOUT, continuation_restart_max_attempts=0,
                     merge_id=row["merge_id"], mention_builder=_resolve_conflict_mention_builder(
                         group_id=row["group_id"], project_id=group["project_id"], merge_id=row["merge_id"],
                         request=request, locale=locale, messages=messages))
    finally:
        _dispatch.reset(token)


def reapply(row):
    """Abort only this session's merge; replay the original result onto current HEAD under G.
    --no-commit keeps even a clean replay behind the existing candidate checks.
    """
    from flowgate.flow.graph.run.result import merge as rm
    from flowgate.flow.graph.run.execution import workspace
    from flowgate.delivery.gate.merge import review as git
    from flowgate.delivery.gate.merge import conflict
    attempt = workspace.attempt(row["attempt_id"])
    project, root, _ = rm._group_root(attempt)
    lock = rm.git_commit._acquire_group_lock(project, row["group_id"], "graph_attempt_merge", no_wait=True)
    if lock is None:
        return False
    try:
        assert_running(row["merge_id"])
        session = sessions.get_session(row["merge_id"])
        if not session or session["status"] != "open":
            raise RuntimeError("session_closed")
        head = git._rev_parse(root, "MERGE_HEAD")
        if head:
            if head != attempt["result_commit"]:
                raise RuntimeError("merge_identity_changed")
            if git._abort_merge(root).returncode:
                raise RuntimeError("merge_abort_failed")
        proc = git._run_git([*git._GIT_IDENT, "-c", "merge.conflictStyle=zdiff3",
                              "merge", "--no-commit", "--no-ff", attempt["result_commit"]], cwd=root)
        paths = git._unmerged_paths(root)
        if proc.returncode and not paths:
            raise RuntimeError("reapply_failed")
        context = sessions.session_context(session)
        context.pop("review_fingerprint", None)
        context.pop("snapshot_tree", None)
        context["review_state"] = "open"
        context["reapplied_head"] = git._rev_parse(root, "HEAD")
        previous_paths = [f["path"] for f in sessions.session_files(row["merge_id"])]
        sessions.replace_session_files(row["merge_id"], paths or previous_paths, resolved=not paths)
        if not paths:
            context.update(conflict._freeze_tr_candidate(root, context))
            context["review_state"] = "resolved"
        sessions.set_session_context(row["merge_id"], context)
        if not paths and git._rev_parse(root, "MERGE_HEAD") is None and git._is_ancestor(root, attempt["result_commit"], "HEAD"):
            from flowgate.flow.graph.run.result import verify as result_verify
            verdict = result_verify.check(root, attempt["input_commit"], git._rev_parse(root, "HEAD"))
            if verdict["status"] != result_verify.PASSED:
                raise GitServiceError(422, "verification_failed", json.dumps(verdict))
            sessions.close_session(row["merge_id"], "done")
            git._set_status(row["group_id"], context.get("prev_status") or "waiting")
        return True
    finally:
        rm.git_commit._release_group_lock(lock)


def commit_candidate(row):
    from flowgate.delivery.report.commit import commit as tr_commit_service
    token = _commit.set(row["merge_id"])
    try:
        context = sessions.session_context(sessions.get_session(row["merge_id"]))
        tr_commit_service.commit_conflict_resolution(row["group_id"], row["merge_id"],
                                                    review_fingerprint=context.get("review_fingerprint"))
    finally:
        _commit.reset(token)


def step(row):
    from flowgate.ai.invoke.repository import group_ai_leases, ai_invoke_runs
    from flowgate.ai.invoke import service as ai
    d, merge_id = row["data"], row["merge_id"]
    session = sessions.get_session(merge_id)
    if not session or session["status"] != "open":
        if d["attempts"] and session and session["status"] == "done":
            finish_attempt(row, "resolved")
        else:
            d["state"] = "skipped_paused"
            save(row)
        return
    run = run_store.run_by_id(row["run_id"])
    if not run or run["status"] not in ("running", "idle"):
        d["state"] = "skipped_paused"
        save(row)
        cancel(row)
        return
    if row["state"] == "skipped_paused":
        d["state"] = "running"
        save(row)
        notify(row)
    lease = group_ai_leases.get_active(row["group_id"])
    if d["phase"] == "waiting_for_run":
        if lease:
            wait_for_run(row, lease.get("run_id"))
            return
        pending = d.pop("pending_attempt", None)
        if pending:
            pending["started_at"] = now_iso()  # admission wait is not execution time
            d["attempts"].append(pending)
        d["phase"] = d.pop("resume_phase", "next")
        d.pop("waiting", None)
        d.pop("run_started_at", None)
        save(row)
    if d["attempts"] and d["phase"] not in ("next", "waiting", "launching"):
        if (datetime.now(timezone.utc) - run_started(d)).total_seconds() >= TIMEOUT:
            finish_attempt(row, "timeout", "Attempt exceeded 600 seconds while replaying or validating")
            return
    if d["phase"] == "next":
        if lease:
            wait_for_run(row, lease.get("run_id"))
            return
        no = len(d["attempts"]) + 1
        if no > 3:
            return
        d.update(attempt=no, phase="rebase" if no == 2 else "prepare", ai_run_id=None)
        for key in ("run_started_at", "run_remaining", "same_ai"):
            d.pop(key, None)
        d["attempts"].append(dict(no=no, mode={1:"ai", 2:"rebase", 3:"switch_ai"}[no], provider=None,
                                  result="running", reason=None, started_at=now_iso(), ended_at=None))
        save(row)
    if d["phase"] == "rebase":
        if not reapply(row):
            return
        if sessions.get_session(merge_id)["status"] == "done":
            finish_attempt(row, "resolved")
            return
        d["phase"] = "prepare"
        save(row)
    if d["phase"] == "prepare":
        remaining = sessions.remaining_conflicts(merge_id)
        if not remaining:
            d["phase"] = "commit"
            save(row)
        else:
            group, user, provider = providers(row)
            if d.get("same_ai") and d["attempts"][-1].get("provider"):
                provider = d["attempts"][-1]["provider"]
            if provider is None:
                d["attempts"][-1]["reason_code"] = "no_other_ai" if d["attempt"] == 3 else "no_available_ai"
                finish_attempt(row, "no_other_ai" if d["attempt"] == 3 else "ai_error",
                               stored_messages.NO_AI_REASONS[d["attempts"][-1]["reason_code"]]["ko"])
                return
            d["attempts"][-1]["provider"] = provider
            d["attempts"][-1]["reason_code"] = None if provider.get("name") else "provider_name_unavailable"
            if d["attempt"] == 2:
                d["attempts"][-1]["mode"] = "rebase_ai"
            d.update(phase="launching", run_started_at=now_iso(), run_remaining=len(remaining))
            save(row)
            try:
                launch(row, group, user, provider)
            except Exception as exc:
                detail = exc.detail if hasattr(exc, "detail") else None
                # Admission raises HTTPException, not GitServiceError. Match the
                # structured code only; other 409s remain actual errors.
                if (hasattr(exc, "status_code") and exc.status_code == 409
                        and isinstance(detail, dict) and detail.get("code") == "run_in_progress"):
                    fresh = assert_running(merge_id)
                    if fresh["version"] != row["version"] or fresh["data"].get("ai_run_id"):
                        raise
                    wait_for_run(row, detail.get("run_id"), refused=True)
                else:
                    raise
            return
    if d["phase"] in ("launching", "waiting"):
        run_id = d.get("ai_run_id")
        elapsed = (datetime.now(timezone.utc) - run_started(d)).total_seconds()
        if lease and (not run_id or lease.get("run_id") == run_id):
            if elapsed >= TIMEOUT:
                d["timed_out"] = True
                save(row)
                cancel(row)
            return  # never overlap a worker, even while cancellation is settling
        record = (ai.get_run_record(run_id) or ai_invoke_runs.get(run_id)) if run_id else None
        actual = (record or {}).get("provider")
        if not isinstance(actual, dict):
            actual = {"id": (record or {}).get("provider_id"),
                      "name": (record or {}).get("provider_name")}
        if actual.get("id"):
            identity = provider_identity(actual)
            if identity and identity != d["attempts"][-1].get("provider"):
                d["attempts"][-1]["provider"] = identity
                d["attempts"][-1]["reason_code"] = None if identity["name"] else "provider_name_unavailable"
                save(row)
        if record and record.get("status") not in (None, "finished"):
            if elapsed >= TIMEOUT:
                d["timed_out"] = True
                save(row)
                cancel(row)
            return
        if d.pop("timed_out", False):
            finish_attempt(row, "timeout", "Resolver exceeded 600 seconds")
            return
        failure = ai_failure_values(record)
        remaining = len(sessions.remaining_conflicts(merge_id))
        if progressed(d, remaining, record):
            # Same attempt, same AI, a fresh TIMEOUT; no new attempts entry.
            d.update(phase="prepare", same_ai=True, ai_run_id=None, run_started_at=now_iso())
            save(row)
            return
        if failure:
            finish_attempt(row, "ai_error", stored_messages.failure_text(failure, "ko"), failure=failure)
            return
        if remaining:
            rejection = sessions.session_context(session).get("resolver_attempt") or {}
            finish_attempt(row, "conflicts_left", rejection.get("code") or "remaining_conflicts is not empty")
            return
        d["phase"] = "commit"
        save(row)
    if d["phase"] == "commit":
        try:
            commit_candidate(row)
        except Exception as exc:
            if hasattr(exc, "code") and exc.code == "git_busy":
                return
            finish_attempt(row, "check_failed", (exc.message if hasattr(exc, "message") else None) or str(exc))
        else:
            finish_attempt(row, "resolved")


def tick(merge_id):
    owner = uuid.uuid4().hex
    if not claim(merge_id, owner):
        return
    token = _claim_owner.set(owner)
    try:
        row = get(merge_id)
        try:
            step(row)
        except Exception as exc:
            fresh = get(merge_id)
            if fresh and fresh["state"] == "running" and fresh["version"] == row["version"] and fresh["data"]["attempts"] and not fresh["data"].get("ai_run_id"):
                failed_check = hasattr(exc, "code") and exc.code == "verification_failed"
                finish_attempt(fresh, "check_failed" if failed_check else "ai_error", str(exc))
            else:
                log.info("Automatic resolution changed during tick %s", merge_id)
    finally:
        _claim_owner.reset(token)
        get_store()._execute(sa.update(tables.graph_merge_auto_resolve)
                             .where(_of_merge(merge_id), _m.owner == owner).values(owner=None, claim_until=0))


def ensure_loop():
    global _loop
    with _loop_lock:
        if _loop is None or not _loop.is_alive():
            _loop = threading.Thread(target=_run, name="graph-merge-auto", daemon=True)
            _loop.start()


def _run():
    while True:
        try:
            rows = get_store()._fetch_all(
                sa.select(_m.merge_id).where(_m.state.in_(('running', 'skipped_paused'))))
            for row in rows:
                tick(row["merge_id"])
        except Exception:
            log.exception("Automatic card merge recovery failed")
        time.sleep(2)


def recover():
    if not available():
        return
    from flowgate.flow.graph.run.execution import workspace
    for session in sessions.list_open_sessions():
        context = sessions.session_context(session)
        if (sessions.session_kind(session) == sessions.SESSION_KIND_GRAPH_ATTEMPT_MERGE
                and context.get("auto_resolve_requested") and not get(session["merge_id"])):
            attempt = workspace.attempt(context.get("attempt_id"))
            if attempt and attempt["status"] == "active":
                start(attempt, session["merge_id"])
    ensure_loop()
