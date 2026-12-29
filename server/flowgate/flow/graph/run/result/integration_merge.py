"""The merge of one attempt's result into its group branch, its end and the conflict reads.

Split out of ``merge.py`` (see its docstring for the whole integration): the merge itself under G (``_merge``),
its end in one Flow guard (``_finish``), a test card's merge dropped (``_drop_test_merge``), the verification
refusal, the deferred conflict reads, the drain's waiting queue reads and the server start recovery of one
``integrating`` attempt (``_recover_one``). ``merge`` re-exports every name here.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.document.repository import documents
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.flow.graph.model.frontier import RunEvent, resolve
from flowgate.flow.graph.model.run_policies import policies_of
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.gate.merge.branches import catalog as branches
from flowgate.delivery.gate.merge import commit as git_commit, conflict
from flowgate.infra.git.credentials import GitServiceError
from flowgate.flow.graph.run.execution import fencing, lines, workspace
from flowgate.flow.graph.run.result import commit as result_commit, verify as result_verify
from flowgate.delivery.report.reflection import record as reflection
from flowgate.flow.graph.run.result.integration_state import (
    CAUSE, CONFLICT, CONFLICT_DEFERRED, DEFERRED, FAILED, HOLDER, INTEGRATED, INTEGRATING, MERGE_SKIPPED, NONE,
    PENDING, SESSION_KIND, SESSION_REASON, SKIPPED, STOPPING, TEST_CARD_NO_MERGE, WAITING, _equals, _group_root,
    _join_card, _line_target, _merge_id, _node, _note, _session_blocks, _session_open, _set, _status, _trailer,
)

# The logger of ``merge.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.flow.graph.run.result.merge")

_a = tables.graph_node_attempts.c
_v = tables.graph_run_events.c


# a confirm accepted with a publish job holds the group branch until its job pinned the
# snapshot - an integration then waits (``pending``, retried by the release of the job's G like any busy one), so a
# result integrated after the acceptance never enters that decision's snapshot; it is the next confirm's.
GATE_SNAPSHOT_RESERVED = "gate_snapshot_reserved"


def _gate_snapshot_reserved(flow_id: str) -> bool:
    from flowgate.delivery.gate.decisions import repository as gate_decisions
    return bool(gate_decisions.snapshot_reservations(flow_id))


# The merge session an ``integrating`` attempt opened in this process (its ``conflict`` not recorded yet): a close
# of exactly that session is the attempt's, however early it comes.
_opened: dict[str, int] = {}
_opened_lock = threading.Lock()
# (D2-b, S-D2-5): the session an ``integrate`` opened whose ``conflict`` it could not record (the attempt left
# ``integrating``; attempt -> (Flow, merge_id)), kept by that ``integrate`` itself before its drain lets the Flow go. A
# close of that session, whenever it comes and whoever takes it, is the attempt's (``_settle_closed``: a person's abort
# -> ``failed`` / ``conflict_aborted``, a commit -> (e)) - never a reason to merge it again, even when it closes while a
# recovery judges the attempt (``_closed_meanwhile``). Dropped at the attempt's next ``_begin`` and once a recovery
# took it.
_left_open: dict[str, tuple[str, int]] = {}


def _merge(row: dict, keep_session: bool = False, *, automatic: bool = False) -> tuple[str, object]:
    """(d) under G: ``(INTEGRATED, merge commit)``, ``(DEFERRED, files)``, ``(CONFLICT, merge_id)``, ``(PENDING,
    reason)`` or ``(FAILED, reason)``. The lock is held for this one merge only. a conflict is
    undone and deferred (no session, ``CONFLICT_DEFERRED``) unless ``keep_session`` (a person asked for its
    resolution, ``RESOLVE_REQUESTED``): only then is it kept as the group's session."""
    project_id, root, group_branch = _group_root(row)
    if root is None:
        return FAILED, "no_group_worktree"
    flow_id, result = row["group_id"], row["result_commit"]
    lock = git_commit._acquire_group_lock(project_id, flow_id, HOLDER, no_wait=True)
    if lock is None:
        return PENDING, "git_busy"
    try:
        if _session_blocks(git.db_git.get_open_session_by_group(flow_id), group_branch):
            return PENDING, "session_busy"
        if git.get_branch_merge_group_claim(flow_id) is not None:
            return PENDING, "git_busy"
        if _gate_snapshot_reserved(flow_id):
            return PENDING, GATE_SNAPSHOT_RESERVED
        line = _line_target(row, group_branch)
        if line and not root.is_dir():
            # A line worktree the run's end let go comes back on its branch (G is held)
            try:
                lines.reattach(project_id, flow_id, group_branch)
            except port.GraphSourceError as exc:
                why = (exc.details or {}).get("reason")
                return FAILED, str(why or "line_worktree_unavailable")
        if not root.is_dir():
            return FAILED, "no_group_worktree"
        if branches.check_git_operation_in_progress(root):
            return PENDING, "session_busy"
        if git._is_ancestor(root, result, "HEAD"):
            return INTEGRATED, _merge_commit_of(root, result)     # already merged (a retried integration)
        if git._dirty(root, include_untracked=False):
            return FAILED, "group_worktree_dirty"
        _directory, _root, attempt_branch = workspace.location(row, project_id)
        # the result commit is merged by its SHA in either layout; a ref-layout attempt has no branch to name.
        attempt_ref = workspace.attempt_head(row, project_id)
        if attempt_ref:
            attempt_branch = attempt_ref
            subject = f"Merge attempt ref '{attempt_ref}' into {group_branch}"
        else:
            subject = f"Merge branch '{attempt_branch}' into {group_branch}"
        try:
            files = branches.merge_no_ff(root, result, subject + "\n\n" + _trailer(row),
                                         attempt_branch, group_branch)
        except GitServiceError as exc:
            return FAILED, exc.code
        if not files:
            head = git._rev_parse(root, "HEAD")
            if not head or not git._is_ancestor(root, result, head):
                return FAILED, "merge_verification_failed"
            return INTEGRATED, head
        if not keep_session:
            # undone at once — the group stays free for the other cards' merges. How each file
            # overlaps (both changed it / one side deleted it) is read first: the card's tab says it per file.
            kinds = conflict_kinds(root)
            proc = git._abort_merge(root)
            if proc.returncode != 0 or git._rev_parse(root, "MERGE_HEAD") is not None:
                return FAILED, "merge_abort_failed"          # the merge state stays: a person must clear it
            paths = sorted(files)
            return DEFERRED, {"files": paths, "file_kinds": {p: kinds.get(p, KIND_BOTH) for p in paths}}
        doc = documents.get_by_id((_node(row) or {}).get("result_doc_id")) or {}
        ledger = tr_commit_ledger.by_attempt(row["attempt_id"]) or {}
        session = conflict.open_tr_conflict_session(
            {"wt_path": root}, kind=SESSION_KIND, group_id=flow_id, ledger_row_id=int(ledger.get("id") or 0),
            doc_id=doc.get("doc_id") or "", doc_code=tr_commit_service.doc_code(doc) if doc else "",
            target_sha=result, original_sha=None, subject=subject, body=_trailer(row),
            extra_context={"attempt_id": row["attempt_id"], "node_key": row["node_key"], "run_id": row["run_id"],
                           "result_commit": result, "auto_resolve_requested": automatic,
                           # The session's files live in the line worktree (``conflict._session_context``)
                           **({"line_branch": group_branch} if line else {})})
        if session is None:
            proc = git._abort_merge(root)
            if proc.returncode != 0 or git._rev_parse(root, "MERGE_HEAD") is not None:
                return FAILED, "merge_abort_failed"          # the merge state stays: a person must clear it
            return PENDING, "session_busy"
        with _opened_lock:
            _opened[row["attempt_id"]] = int(session["merge_id"])
        return CONFLICT, int(session["merge_id"])
    finally:
        git_commit._release_group_lock(lock)


def _merge_commit_of(root: Path, result: str) -> Optional[str]:
    """The first commit of the group branch that took ``result`` as a parent, else HEAD."""
    proc = git._run_git(["rev-list", "--reverse", "--ancestry-path", "--parents", f"{result}..HEAD"], cwd=root)
    for line in (proc.stdout or "").splitlines() if proc.returncode == 0 else []:
        shas = line.split()
        if result in shas[1:]:
            return shas[0]
    return git._rev_parse(root, "HEAD")


def _finish(attempt_id: str, integrated: Optional[str], expect, *, merge_skipped: bool = False) -> str:
    """(e) in one Flow guard: integrated, the held approval applied (done, the attempt ended, the run settled). A
    run holding for its integrations keeps the done's propagation waiting and opens nothing. a join card's
    attempt ends its own way (``join.finish``: its next line, else done by ``join_merged``). With ``merge_skipped``
    (a test card's waiting merge dropped with no merge in flight) the integration goes back to ``none``
    (``TEST_CARD_NO_MERGE``, no merge commit) instead, only while the run may open (never on a stopping run: its
    Stop invalidates the attempt), and the outcome is ``MERGE_SKIPPED``."""
    from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
    row = workspace.attempt(attempt_id)
    if not row:
        return SKIPPED
    if merge_skipped:
        to_status, to_reason, done, integrated = NONE, TEST_CARD_NO_MERGE, MERGE_SKIPPED, None
    else:
        to_status, to_reason, done = INTEGRATED, None, INTEGRATED
    if _join_card(row) and not merge_skipped:
        from flowgate.flow.graph.run.result import join as join_card
        return join_card.finish(attempt_id, integrated, expect)
    if integrated:
        # the card's merge commit (none when the result was already on the branch) is recorded before the
        # integration, the done and its propagation are stored below, so the card is never seen done without its
        # merge's reflection — or its unrecorded row / journal entry when the reflection failed. The merge commit
        # is already in the group branch, so it is recorded even when the finish below is skipped. Never raises.
        reflection.record_merge_commit(group_id=row["group_id"], node_key=row["node_key"], merge_sha=integrated,
                                       result_sha=row.get("result_commit"), attempt_id=attempt_id,
                                       doc_id=(_node(row) or {}).get("result_doc_id"))
    jobs: list = []

    def body() -> str:
        current = workspace.attempt(attempt_id)
        before = _status(current)
        if not current or current["status"] != "active" or before not in expect:
            return SKIPPED
        run = run_store.run_by_id(current["run_id"])
        # A merge in progress or kept as a session goes on to its end on a stopping run (done stays done); an
        # integration with no merge yet (pending) finishes only while the run may start one.
        allowed = fencing.OPENING if before == PENDING or merge_skipped else (*fencing.OPENING, STOPPING)
        if run is None or fencing._status(run["status"]) not in allowed:
            return SKIPPED
        if run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_equals(_a.attempt_id, attempt_id), _a.status == "active",
                       sa.func.coalesce(_a.integration_status, "none") == before)
                .values(integration_status=to_status, integration_reason=to_reason,
                        integrated_commit=integrated)) != 1:
            raise AssertionError("attempt integration changed while finishing")
        _note(current, to_status, to_reason, **({} if merge_skipped else {"integrated_commit": integrated}))
        ctx = run_apply.load_context(run_store.run_by_id(current["run_id"]), workspace._project(current), None, jobs)
        node = _node(current)
        if node and node["status"] == "review" and node.get("result_doc_id") and not _completed(ctx, node):
            # (P1): integrated stays integrated; the node stays in review until its card is
            # complete (its instruction approved again, its review ended) — the reconciliation then makes it done once
            log.warning("Graph integration found the node not complete yet attempt=%s node=%s", attempt_id,
                        current["node_key"])
            run_apply.settle_run(ctx)
            return done
        if node and node["status"] == "review" and node.get("result_doc_id"):
            event = RunEvent("review_approved", current["node_key"], doc_id=node["result_doc_id"])
            d = resolve(ctx.revision, run_apply.read_run_state(ctx), event,
                        policies_of(run_store.policy_entries(ctx.run_id)))
            if not d.ignored:
                run_apply.apply_decision(ctx, d)
                return done
        log.warning("Graph integration found no approval to apply attempt=%s node=%s", attempt_id,
                    current["node_key"])
        run_apply.settle_run(ctx)
        return done
    outcome = with_flow_guard(row["group_id"], body)
    run_service.run_jobs(jobs)
    if outcome == done:
        workspace.cleanup_ended(attempt_id)          # only once the attempt ended (the approval applied)
    return outcome


def _completed(ctx, node: dict) -> bool:
    """(T-1): the held approval is applied only for the node's completion record (an existing
    run's approved result counts, ``card_completion_ports.completion_of``). Use the same completion condition every ``review_approved`` asks
    (``result_binder.completion_ready``), judged here in the same Flow guard right before the done — the card's required
    outputs (an instruction put back in review while the merge waited or its conflict was resolved holds the node) and no
    review of the result waiting; the merge itself is done (``merged``)."""
    from flowgate.flow.graph.engine.run import result_binder
    doc = documents.get_by_id(node["result_doc_id"])
    return doc is not None and result_binder.completion_ready(ctx, node["node_key"], doc, merged=True)


def _settle_closed(row: dict, expect) -> str:
    """The attempt's merge session is closed: its result in the group branch -> (e) with no second merge (the
    resolution's commit, or one made outside), else ``failed`` (``conflict_aborted``). A source card's ends its own way
    (``rerun.settle_closed``)."""
    from flowgate.flow.graph.run.source_card import rerun as source_rerun
    if source_rerun.is_source_card(row):
        return source_rerun.settle_closed(row, expect)
    _project_id, root, _branch = _group_root(row)
    result = row.get("result_commit")
    if root is not None and result and git._is_ancestor(root, result, "HEAD"):
        return _finish(row["attempt_id"], _merge_commit_of(root, result), expect)
    return FAILED if _set(row["attempt_id"], FAILED, "conflict_aborted", expect) else SKIPPED


def _drop_test_merge(attempt_id: str) -> str:
    """A test card's already approved attempt still waiting for a merge it never needs is done with
    no merge. ``pending`` / ``failed`` and a conflict with no session (``conflict_deferred``) hold no merge in flight:
    the integration goes back to ``none`` and the held approval is applied (``_finish``, ``merge_skipped``). A conflict
    whose session is open has it aborted first as a Stop's is (its automatic resolution stopped, then
    ``conflict.abort_tr_conflict`` under G, no wait: ``merge --abort``, never ``reset --hard`` / ``git clean``); a
    session it cannot abort (G busy, the abort refused) stays open and the attempt waits for the next pass, and a
    person's commit that closed it first ends the attempt as that merge (``_settle_closed``). An ``integrating`` one
    (a merge in flight under G) is left to its end. The attempt's own commits and files stay on its ref / in its tree;
    its worktree is removed only by the source-preservation check (``workspace.cleanup_ended``). Returns ``MERGE_SKIPPED``,
    ``INTEGRATED`` (that commit) or ``SKIPPED``."""
    row = workspace.attempt(attempt_id)
    if not row or row["status"] != "active" or _join_card(row) or not workspace.test_card_attempt(row):
        return SKIPPED
    status = _status(row)
    if status not in (PENDING, CONFLICT, FAILED):
        return SKIPPED          # integrating: its merge under G goes on to its end; none / integrated: nothing waits
    if status == CONFLICT:
        merge_id = _merge_id(row)
        if _session_open(merge_id):
            from flowgate.flow.card.merge import auto_resolve
            try:
                auto_resolve.stop_by_person(merge_id)
                conflict.abort_tr_conflict(row["group_id"], merge_id, no_wait=True)
            except Exception:  # noqa: BLE001 — the session stays open; the next drain pass tries again
                log.warning("Graph test card merge session %s of attempt %s not aborted yet", merge_id, attempt_id,
                            exc_info=True)
            if _session_open(merge_id):
                return SKIPPED
        row = workspace.attempt(attempt_id)
        if not row or row["status"] != "active" or _status(row) != CONFLICT:
            return SKIPPED
        _project_id, root, _branch = _group_root(row)
        result = row.get("result_commit")
        if root is not None and result and git._is_ancestor(root, result, "HEAD"):
            return _settle_closed(row, (CONFLICT,))         # its session's commit won: merged, done as any merge
    return _finish(attempt_id, None, (status,), merge_skipped=True)


def _verification_refused(row: dict) -> Optional[str]:
    """after (b): the result commit's syntax check (``result_verify.check``) before any
    merge. A failure: ``failed`` / ``verification_failed`` (the failed files on the run event) and None merged — the
    outcome (``failed``, or ``skipped`` when the attempt moved meanwhile). None: the integration goes on (passed, or
    the commits unreadable or the check itself raising — never a reason to block). A requeued integration (the next
    command) is checked again; the result commit stays, so only a new attempt (a Stop, then a run) carries a new
    result."""
    try:
        _project_id, root, _branch = _group_root(row)
        verdict = result_verify.check(root, row.get("input_commit"), row.get("result_commit"))
    except Exception:  # noqa: BLE001 — the check never stops an integration by raising
        log.exception("Graph result verification raised attempt=%s", row["attempt_id"])
        return None
    if verdict["status"] == result_verify.UNAVAILABLE:
        log.warning("Graph result verification could not read the result attempt=%s", row["attempt_id"])
        return None
    if verdict["status"] != result_verify.FAILED:
        return None
    log.warning("Graph result verification failed attempt=%s files=%s", row["attempt_id"],
                [f["path"] for f in verdict["failures"]])
    recorded = _set(row["attempt_id"], FAILED, result_verify.REASON, (PENDING,), {"verification": verdict})
    return FAILED if recorded else SKIPPED


# how a conflicting file overlaps, as the card's tab says it. The group branch is ``ours``
# (HEAD, the latest code) and the card's result ``theirs`` (MERGE_HEAD).
KIND_BOTH, KIND_DELETED_LATEST, KIND_DELETED_CARD = "both", "deleted_latest", "deleted_card"
_KIND_OF_XY = {"DU": KIND_DELETED_LATEST, "UD": KIND_DELETED_CARD}


def conflict_kinds(root) -> dict[str, str]:
    """The unmerged paths of the merge in progress in ``root`` -> their kind (``KIND_*``). {} when unreadable."""
    try:
        proc = git._run_git(["status", "--porcelain=v1", "--untracked-files=no"], cwd=root)
    except Exception:  # noqa: BLE001 — a label only
        return {}
    if proc.returncode != 0:
        return {}
    out = proc.stdout.decode("utf-8", "replace") if isinstance(proc.stdout, bytes) else (proc.stdout or "")
    kinds: dict[str, str] = {}
    for line in out.splitlines():
        xy, path = line[:2], line[3:].strip().strip('"')
        if path and xy in ("DD", "AU", "UD", "UA", "DU", "AA", "UU"):
            kinds[path] = _KIND_OF_XY.get(xy, KIND_BOTH)
    return kinds


def deferred_conflict(attempt_id: str) -> tuple[list[str], dict[str, str]]:
    """the overlapping files of the attempt's latest deferred conflict (its run event) and
    their kinds, or ([], {})."""
    row = workspace.attempt(attempt_id) if attempt_id else None
    if not row:
        return [], {}
    import json
    for event in run_store._all(
            sa.select(_v.payload_json).where(_v.run_id == row["run_id"], _v.cause == CAUSE, _v.reason == CONFLICT)
            .order_by(_v.event_seq.desc()).limit(50)):
        try:
            payload = json.loads(event.get("payload_json") or "{}")
        except (TypeError, ValueError):
            continue
        if payload.get("attempt_id") == attempt_id and payload.get("integration_reason") == CONFLICT_DEFERRED:
            kinds = payload.get("file_kinds") if isinstance(payload.get("file_kinds"), dict) else {}
            return [str(p) for p in payload.get("files") or []], {str(k): str(v) for k, v in kinds.items()}
    return [], {}


def deferred_files(attempt_id: str) -> list[str]:
    """the overlapping files of the attempt's latest deferred conflict (its run event), or."""
    return deferred_conflict(attempt_id)[0]


def _waiting(flow_id: str, skip, statuses) -> list[str]:
    run = run_store.active_run(flow_id)
    if run is None or fencing._status(run["status"]) not in fencing.OPENING:
        return []
    return [r["attempt_id"] for r in run_store._all(
        sa.select(_a.attempt_id)
        .where(_a.run_id == run["run_id"], _a.status == "active", _a.integration_status.in_(list(statuses)))
        .order_by(_a.created_at, _a.attempt_id))
        if r["attempt_id"] not in skip]


def _queue_of(attempt_id: str):
    """The merge queue of an attempt -- its line (``lines.queue_key``). The drain takes each queue in attempt
    order and one merge at a time; an earlier merge of the line that is not done holds the later merges of its line,
    never another line's (``_unfinished``)."""
    row = workspace.attempt(attempt_id)
    return lines.queue_key(attempt_id, workspace._mode(row) if row else None)


def _unfinished(flow_id: str) -> list[str]:
    """Every approved attempt of the run whose merge is not done (``WAITING``: pending, integrating, conflict,
    failed), in attempt order -- the order a line's merges keep. One the pass does not ask (a conflict with or without
    a session, an integrating one, a failed one of a pending-only drain, one this drain aborted) still holds the later
    merges of its line."""
    return _waiting(flow_id, (), WAITING)


# ── the session close notice ──────────────────────────────────────────────────

def _groups_of(session: Optional[dict]) -> list[str]:
    """The Flows a closed session kept busy: its group, or the target group a branch merge claimed."""
    if not session:
        return []
    groups = [session.get("group_id")]
    if db_git.is_branch_merge_session(session):
        from flowgate.delivery.gate.merge.branches import merge as branch_merge
        from flowgate.delivery.gate.merge.finalize import target as merge_target
        context = db_git.session_context(session)
        groups += [(context.get(merge_target.TARGET_RECORD_KEY) or {}).get("target_group_id"),
                   (context.get(branch_merge.BRANCH_MERGE_KEY) or {}).get("target_group_id")]
    return [g for g in dict.fromkeys(groups) if g]


def integrating(run_id: str) -> list[dict]:
    """The run's attempts whose merge is in progress: a Stop leaves them to their end."""
    return run_store._all(
        sa.select(_a.attempt_id, _a.node_key)
        .where(_a.run_id == run_id, _a.status == "active", _a.integration_status == "integrating"))


def _recover_one(row: dict) -> None:
    from flowgate.flow.graph.run.source_card import rerun as source_rerun
    if source_rerun.is_source_card(row):
        source_rerun.recover(row)
        return
    project_id, root, _branch = _group_root(row)
    open_session = git.db_git.get_open_session_by_group(row["group_id"])
    if open_session is not None and db_git.session_kind(open_session) == SESSION_KIND and \
            db_git.session_context(open_session).get("attempt_id") == row["attempt_id"]:
        _set(row["attempt_id"], CONFLICT, SESSION_REASON + str(open_session["merge_id"]), (INTEGRATING,))
        return
    result = row.get("result_commit")
    if root is not None and result and git._is_ancestor(root, result, "HEAD"):
        _finish(row["attempt_id"], _merge_commit_of(root, result), (INTEGRATING,))
        return
    if root is not None and result and open_session is None and git._rev_parse(root, "MERGE_HEAD") == result:
        # The merge was left in flight with no session: it is undone before the integration is asked again.
        lock = git_commit._acquire_group_lock(project_id, row["group_id"], HOLDER, no_wait=True)
        if lock is None:
            return                                   # stays integrating: the next start recovers it
        try:
            proc = git._abort_merge(root)
            if proc.returncode != 0 or git._rev_parse(root, "MERGE_HEAD") is not None:
                log.warning("Graph integration recovery could not undo the merge of %s", row["attempt_id"])
                return                               # stays integrating: the next start recovers it
        finally:
            git_commit._release_group_lock(lock)
    _set(row["attempt_id"], PENDING, "recovered", (INTEGRATING,))
