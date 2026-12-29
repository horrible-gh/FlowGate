"""A card of source changes no card made, run again after it was taken back. The server does it: no token, no AI, no
review and no approval.

Such a card opens like any other once a rewind made it pending. Its opening (``dispatch.dispatch_source_card`` ->
``open_card``) asks for its integration, and from there it rides the drain of ``result.merge`` as a join card does, with
its own steps in the places the drain asks for them:

    integrate       a chat card's commits are put into the Flow branch again (``put_back``), a pull card pulls the
                    upstream branch as it is now (``pull_again``, ``finalize.update_from_base``)
    settle_closed   its conflict window closed: resolved, it goes on; given up, the source is as it was before this run
                    of the card and the card waits as right after its rewind, until a person runs the Flow again
    recover         the server stopped in the middle: what is on the branch is taken, the rest is asked for again
    finish          the commits, the ledger row and the end of the card (``source_put_in``) in one Flow guard

A card whose work is in the source already is done without a commit of its own. A pull is refused while an AI works in
the Flow; the card then stays pending and is tried again when the AI has ended (``watch``). It never fails for that.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from flowgate.delivery.gate.merge import commit as git_commit, conflict, conflict_abort, review as git
from flowgate.delivery.gate.merge.branches import catalog as branches
from flowgate.delivery.gate.merge.conflict_state import UPDATE_START_KEY
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.reflection import record as reflection
from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.flow.graph.model.frontier import SOURCE_PUT_IN, RunEvent
from flowgate.flow.graph.model.graph_model import BASE_PULL_PALETTE_ID, SOURCE_CARD_PALETTE_IDS
from flowgate.flow.graph.run.execution import fencing, workspace
from flowgate.flow.graph.run.result import merge as result_merge
from flowgate.flow.graph.run.source_card import pull_again, put_back
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.infra.db import tables
from flowgate.infra.git.credentials import GitServiceError

log = logging.getLogger(__name__)

OPENED = "source_card"              # the integration reason of an opened card
NEXT = "source_card_next"           # its conflict was resolved; the drain goes on with the rest
AI_WORKING = "group_lease_active"
GIVEN_UP = "conflict_aborted"
ENDED = "source_card_given_up"      # why the attempt ended, and the cause of its card's way back to pending
RERUN = "source_card_rerun"         # in the session's context: given up only to run the card anew at once
# why ``update_from_base`` refuses for now: an AI, another Git operation or another merge is in the way
_LATER = frozenset({AI_WORKING, "run_already_active", "git_busy", "merge_conflict_open", "branch_merge_claim_active"})
_FIRST_WAIT_SEC, _LONGEST_WAIT_SEC = 1.0, 30.0

PENDING, INTEGRATING = result_merge.PENDING, result_merge.INTEGRATING
INTEGRATED, CONFLICT, FAILED = result_merge.INTEGRATED, result_merge.CONFLICT, result_merge.FAILED
SKIPPED = result_merge.SKIPPED

_a = tables.graph_node_attempts.c
_l = tables.tr_commit_ledger.c


@dataclass(frozen=True)
class Commits:
    """What the attempt names. ``before`` .. ``integrated``: what a rewind takes back; ``result``: what the next card
    starts from (None: from the cards before this one)."""
    before: str
    integrated: str
    result: Optional[str]
    reason: Optional[str] = None


def palette(row: Optional[dict]) -> Optional[str]:
    """The palette id of a source card's attempt, None for any other. An unreadable definition is no such card."""
    if not row or not row.get("group_id") or row.get("revision_no") is None:
        return None
    try:
        nodes = (definition_store.revision(row["group_id"], int(row["revision_no"])) or {}).get("nodes") or ()
    except Exception:  # noqa: BLE001 -- a read only
        return None
    found = next((n.get("palette_item_id") for n in nodes if n["node_key"] == row.get("node_key")), None)
    return found if found in SOURCE_CARD_PALETTE_IDS else None


def is_source_card(row: Optional[dict]) -> bool:
    return palette(row) is not None


# -- the opening (inside its Flow guard) -------------------------------------------------------------------------------

def open_card(ctx, row: dict) -> None:
    """``graph_execution_hooks`` ``source_card_open``: the opened attempt asks for its integration."""
    attempt_id = run_store.active_attempt_id(ctx.run_id, row["node_key"])
    if attempt_id and run_store._affected(
            sa.update(tables.graph_node_attempts)
            .where(_a.attempt_id == attempt_id, _a.status == "active",
                   sa.func.coalesce(_a.integration_status, "none") == "none")
            .values(integration_status=PENDING, integration_reason=OPENED)) == 1:
        ctx.jobs.append(lambda flow_id=ctx.flow_id: result_merge.request(flow_id))


# -- the work (the Flow's drain, outside every guard) ------------------------------------------------------------------

def _update(attempt_id: str, flow_id: str, expect: str, **values) -> bool:
    def body() -> bool:
        return run_store._affected(
            sa.update(tables.graph_node_attempts)
            .where(_a.attempt_id == attempt_id, _a.status == "active", _a.integration_status == expect)
            .values(**values)) == 1
    return result_merge.with_flow_guard(flow_id, body)


def _begin(attempt_id: str, flow_id: str) -> bool:
    def body() -> bool:
        if not result_merge._runnable(attempt_id) or run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_a.attempt_id == attempt_id, _a.status == "active", _a.integration_status == PENDING)
                .values(integration_status=INTEGRATING, integration_reason=None)) != 1:
            return False
        result_merge._note(workspace.attempt(attempt_id), INTEGRATING, None)
        return True
    return result_merge.with_flow_guard(flow_id, body)


def integrate(attempt_id: str) -> str:
    """``result.merge.integrate`` of a source card's pending attempt (its ``_after`` follows). Returns the outcome."""
    row = workspace.attempt(attempt_id)
    node = result_merge._node(row) if row else None
    if not node or node["status"] != "open" or not _begin(attempt_id, row["group_id"]):
        return SKIPPED
    try:
        project_id, root, branch = result_merge._group_root(row)
        if root is None or not root.is_dir():
            status, value = FAILED, "no_group_worktree"
        elif palette(row) == BASE_PULL_PALETTE_ID:
            status, value = _pull(row, project_id, root)
        else:
            status, value = _put_back(row, project_id, root, branch)
    except GitServiceError as exc:
        log.warning("source card could not be run again attempt=%s", attempt_id, exc_info=True)
        status, value = FAILED, exc.code
    except Exception as exc:  # noqa: BLE001 -- it ends as failed, never stays integrating
        log.exception("source card could not be run again attempt=%s", attempt_id)
        status, value = FAILED, type(exc).__name__
    if status == INTEGRATED:
        return finish(attempt_id, value, (INTEGRATING,))
    if status == CONFLICT:
        result_merge._set(attempt_id, CONFLICT, result_merge.SESSION_REASON + str(value), (INTEGRATING,))
        current = workspace.attempt(attempt_id)
        if result_merge._status(current) == CONFLICT and not result_merge._session_open(int(value)):
            return settle_closed(current, (CONFLICT,))      # it closed before its conflict was recorded
        return CONFLICT
    result_merge._set(attempt_id, status, str(value), (INTEGRATING,))
    if status == PENDING:
        watch(row["group_id"])
    return status


def _locked(row: dict, project_id: str, branch: Optional[str], root: Path):
    """``(lock, None)`` with the Group's Git lock held and nothing else going on in the source, else ``(None, why)``."""
    flow_id = row["group_id"]
    lock = git_commit._acquire_group_lock(project_id, flow_id, result_merge.HOLDER, no_wait=True)
    if lock is None:
        return None, "git_busy"
    why = None
    if result_merge._session_blocks(db_git.get_open_session_by_group(flow_id), branch):
        why = "session_busy"
    elif git.get_branch_merge_group_claim(flow_id) is not None:
        why = "git_busy"
    elif result_merge._gate_snapshot_reserved(flow_id):
        why = result_merge.GATE_SNAPSHOT_RESERVED
    if why:
        git_commit._release_group_lock(lock)
        return None, why
    return lock, None


def _put_back(row: dict, project_id: str, root: Path, branch: str) -> tuple[str, object]:
    lock, why = _locked(row, project_id, branch, root)
    if lock is None:
        return PENDING, why
    try:
        put_back.take_parked(row, project_id, root)
        if branches.check_git_operation_in_progress(root):
            return PENDING, "session_busy"
        if git._dirty(root, include_untracked=False):
            return (PENDING, AI_WORKING) if ai_working(row["group_id"]) else (FAILED, "group_worktree_dirty")
        put_back.catch_up(row, project_id, root)
        if not row.get("input_commit"):
            _update(row["attempt_id"], row["group_id"], INTEGRATING, input_commit=git._rev_parse(root, "HEAD"))
        merge_id = put_back.put(row, project_id, root)
        return (CONFLICT, merge_id) if merge_id is not None else (INTEGRATED, _put_in(row, root))
    except put_back.Unusable as exc:
        return FAILED, exc.code
    finally:
        git_commit._release_group_lock(lock)


def _put_in(row: dict, root: Path) -> Optional[Commits]:
    """The commits this run of the card put in: the attempt's, and those of an attempt of it that was stopped."""
    own = {r["attempt_id"] for r in run_store._all(
        sa.select(_a.attempt_id).where(_a.run_id == row["run_id"], _a.node_key == row["node_key"]))}
    held = [c for c in put_back.work(row["group_id"], row["node_key"], root).held if c["attempt_id"] in own]
    if not held:
        return None
    last = max(held, key=lambda c: c["reflection_id"] or 0)
    before = (workspace.attempt(row["attempt_id"]) or {}).get("input_commit")
    if last["attempt_id"] != row["attempt_id"] or not before or before == last["commit_sha"]:
        before = put_back.parent_of(root, last["commit_sha"])
    return Commits(before, last["commit_sha"], last["commit_sha"])


def _pull(row: dict, project_id: str, root: Path) -> tuple[str, object]:
    from flowgate.delivery.gate.merge.finalize import service as finalize
    attempt_id, flow_id = row["attempt_id"], row["group_id"]
    if db_git.get_open_session_by_group(flow_id) is not None:
        return PENDING, "session_busy"
    if result_merge._gate_snapshot_reserved(flow_id):
        return PENDING, result_merge.GATE_SNAPSHOT_RESERVED

    def starts_from(told: dict) -> dict:
        # a pull made before the server stopped stays the attempt's: this one then brings nothing more
        if pull_again.made(row, root) is None:
            _update(attempt_id, flow_id, INTEGRATING, input_commit=told["head"])
        return {UPDATE_START_KEY: told["head"]}         # its conflict is given up only while the branch stands there

    try:
        answer = finalize.update_from_base(flow_id, before_update=starts_from,
                                           actor=(run_store.run_by_id(row["run_id"]) or {}).get("started_by"))["result"]
    except GitServiceError as exc:
        if exc.code in _LATER or db_git.get_open_session_by_group(flow_id) is not None:
            return PENDING, exc.code
        return FAILED, exc.code
    if answer["status"] == "conflict":
        return CONFLICT, int(answer["merge_id"])
    return INTEGRATED, _pulled(workspace.attempt(attempt_id), project_id, root)


def _pulled(row: dict, project_id: str, root: Path) -> Optional[Commits]:
    """The pull the attempt made, recorded; else the card's earlier one that is in the source; else nothing."""
    pull = pull_again.made(row, root) or pull_again.held(row)
    if pull is None:
        return None
    if pull.earlier:
        return Commits(pull.before, pull.commit, None, pull.reason)
    reflection.record_pull_commit(group_id=row["group_id"], node_key=row["node_key"], commit_sha=pull.commit,
                                  resolved=pull.resolved, root=root, project_id=project_id,
                                  attempt_id=row["attempt_id"])
    return Commits(pull.before, pull.commit, pull.commit)


# -- waiting for an AI to end ------------------------------------------------------------------------------------------

def ai_working(flow_id: str) -> bool:
    """An AI works in the Flow's source: what ``update_from_base`` refuses for."""
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.ai.invoke.repository import group_ai_leases
    return ai_invoke_service.has_active_run(flow_id) or group_ai_leases.get_active(flow_id) is not None


_watch_lock = threading.Lock()
_watched: set[str] = set()


def _waits(flow_id: str) -> bool:
    run = run_store.active_run(flow_id)
    if run is None or fencing._status(run["status"]) not in fencing.OPENING:
        return False
    return any(is_source_card(workspace.attempt(r["attempt_id"])) for r in run_store._all(
        sa.select(_a.attempt_id).where(_a.run_id == run["run_id"], _a.status == "active",
                                       _a.integration_status == PENDING)))


def watch(flow_id: str) -> None:
    """The pending source card of the Flow is asked for again until it is not pending any more. The end of an AI run
    releases no Git lock, so nothing else would tell; the wait grows, and a server start asks by itself
    (``result.merge.recover``)."""
    with _watch_lock:
        if flow_id in _watched:
            return
        _watched.add(flow_id)
    threading.Thread(target=_watch, args=(flow_id,), name="source-card-again", daemon=True).start()


def _watch(flow_id: str) -> None:
    wait = threading.Event()                # never set: a pause of this thread only
    pause = _FIRST_WAIT_SEC
    try:
        while True:
            wait.wait(pause)
            if not ai_working(flow_id):
                result_merge.request(flow_id)
                pause = min(pause * 2, _LONGEST_WAIT_SEC)
            with _watch_lock:
                if not _waits(flow_id):
                    _watched.discard(flow_id)
                    return
    except Exception:  # noqa: BLE001 -- the next command or lock release asks again
        log.warning("source card of %s not watched any more", flow_id, exc_info=True)
        with _watch_lock:
            _watched.discard(flow_id)


# -- the conflict window and the server start --------------------------------------------------------------------------

def settle_closed(row: dict, expect) -> str:
    """``result.merge._settle_closed`` of a source card's attempt: its conflict window is closed."""
    attempt_id = row["attempt_id"]
    project_id, root, branch = result_merge._group_root(row)
    if root is None or not root.is_dir():
        return FAILED if result_merge._set(attempt_id, FAILED, "no_group_worktree", expect) else SKIPPED
    if palette(row) == BASE_PULL_PALETTE_ID:
        if pull_again.made(row, root) is not None:
            return finish(attempt_id, _pulled(row, project_id, root), expect)
        return _give_up(row, expect)
    lock, _why = _locked(row, project_id, branch, root)
    if lock is None:
        return SKIPPED                              # it stays a conflict: the lock's release asks again
    try:
        taken = put_back.take_parked(row, project_id, root)
    finally:
        git_commit._release_group_lock(lock)
    if taken == put_back.GIVEN_UP:
        return _give_up(row, expect)
    return PENDING if _go_on(row, expect) else SKIPPED


def _give_up(row: dict, expect) -> str:
    """The conflict was given up: the attempt ends and its card is pending as right after the rewind; what the Flow works
    on now goes on to its end, but no card opens before the next command. While a Stop ends the run, and for a card that
    is given up only to run anew at once (``RERUN``), the attempt fails as any other does. ``FAILED`` in every case: its
    integration is over and the drain does not ask for it again."""
    from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
    from flowgate.flow.graph.run import stop
    attempt_id, jobs = row["attempt_id"], []
    merge_id = result_merge._merge_id(row)
    session = db_git.get_session(merge_id) if merge_id else None
    anew = bool(session) and bool(db_git.session_context(session).get(RERUN))

    def body() -> Optional[str]:
        current = workspace.attempt(attempt_id)
        if not current or current["status"] != "active" or result_merge._status(current) not in expect:
            return SKIPPED
        run, node = run_store.run_by_id(current["run_id"]), result_merge._node(current)
        if anew or run is None or fencing._status(run["status"]) not in fencing.OPENING or not node:
            return None
        ctx = run_apply.load_context(run, workspace._project(current), None, jobs)
        run_store._affected(sa.update(tables.graph_node_attempts).where(_a.attempt_id == attempt_id)
                            .values(integration_status=result_merge.NONE, integration_reason=None))
        stop.invalidate_attempt(attempt_id, ENDED)
        stop.reset_node(ctx, node, ENDED)
        _stand_still(ctx)
        return FAILED

    outcome = result_merge.with_flow_guard(row["group_id"], body)
    run_service.run_jobs(jobs)
    if outcome is None:
        return FAILED if result_merge._set(attempt_id, FAILED, GIVEN_UP, expect) else SKIPPED
    return outcome


def _stand_still(ctx) -> None:
    """No card opens by itself any more: the command of the run is a step whose cards are open already. A paused run opens
    none before a person resumes it, with the command it has."""
    if ctx.run["status"] == run_store.PAUSED:
        return
    keys = sorted(n["node_key"] for n in run_store.node_runs(ctx.run_id) if n["status"] in ("open", "review"))
    run_store._affected(
        sa.update(tables.graph_runs).where(tables.graph_runs.c.run_id == ctx.run_id)
        .values(run_mode=run_store.MODE_STEP, updated_at=run_store.utc_now_ms(),
                step_node_keys=run_store.command_json(keys, ctx.run.get("command_subflow"))))
    ctx.run.update(run_mode=run_store.MODE_STEP, step_node_keys=keys)


def _go_on(row: dict, expect) -> bool:
    """The conflict is resolved: the drain goes on with the rest. A person resolved it, so a run that was idle for it is
    running again, as an approval held back for its merge wakes one (``command.wake_approval``)."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    from flowgate.flow.graph.run import command

    def body() -> bool:
        current = workspace.attempt(row["attempt_id"])
        before = result_merge._status(current)
        if before not in expect or run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_a.attempt_id == row["attempt_id"], _a.status == "active", _a.integration_status == before)
                .values(integration_status=PENDING, integration_reason=NEXT)) != 1:
            return False
        result_merge._note(current, PENDING, NEXT)
        ctx = run_apply.load_context(run_store.run_by_id(row["run_id"]), workspace._project(row), None)
        if command.approval_wakes(ctx):
            command.wake_approval(ctx)
        return True
    return result_merge.with_flow_guard(row["group_id"], body)


def _own_session(row: dict) -> Optional[int]:
    session = db_git.get_open_session_by_group(row["group_id"])
    if session is None:
        return None
    if palette(row) == BASE_PULL_PALETTE_ID:
        own = db_git.session_kind(session) == db_git.SESSION_KIND_GROUP_UPDATE
    else:
        told = db_git.session_context(session).get(put_back.git_revert.CONTEXT_KEY)
        own = isinstance(told, dict) and told.get("operation_id") == row["attempt_id"]
    return int(session["merge_id"]) if own else None


def recover(row: dict) -> None:
    """``result.merge._recover_one``: an integrating attempt nothing works on any more."""
    attempt_id = row["attempt_id"]
    merge_id = _own_session(row)
    if merge_id is not None:
        result_merge._set(attempt_id, CONFLICT, result_merge.SESSION_REASON + str(merge_id), (INTEGRATING,))
        return
    project_id, root, _branch = result_merge._group_root(row)
    if palette(row) == BASE_PULL_PALETTE_ID and root is not None and root.is_dir():
        lock = git_commit._acquire_group_lock(project_id, row["group_id"], result_merge.HOLDER, no_wait=True)
        if lock is None:
            return                                  # stays integrating: the next drain or start recovers it
        try:
            if not pull_again.clean_up(row, root):
                log.warning("the stopped pull of %s could not be undone", attempt_id)
                return
        finally:
            git_commit._release_group_lock(lock)
    result_merge._set(attempt_id, PENDING, "recovered", (INTEGRATING,))


def recover_conflict(row: dict) -> None:
    """Server start: a resolution that was committed right before the stop closes its window now."""
    if palette(row) not in (None, BASE_PULL_PALETTE_ID):
        conflict.settle_time_machine_conflict(row["group_id"], row["attempt_id"])


def abort_session(row: dict, merge_id: int) -> bool:
    """A Stop gives up what a source card's conflict window is open on. Work that cannot be taken out of the source any
    more stays there: a Stop always comes to its end. False: not a source card's."""
    if not is_source_card(row):
        return False
    try:
        conflict_abort.abort_merge(row["group_id"], merge_id)
    except GitServiceError as exc:
        if exc.details.get("reason") != put_back.BRANCH_MOVED:
            raise
        conflict_abort.abort_merge(row["group_id"], merge_id, keep_commits=True)
    return True


# -- the end ------------------------------------------------------------------------------------------------------------

def finish(attempt_id: str, commits: Optional[Commits], expect) -> str:
    """In one Flow guard: the attempt names its commits, the ledger has their row and the card is done. ``commits`` None:
    its work was in the source, or there was nothing to pull; the attempt then names none."""
    from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
    row = workspace.attempt(attempt_id)
    if not row:
        return SKIPPED
    named = {"input_commit": commits.before if commits else None, "result_commit": commits.result if commits else None,
             "integrated_commit": commits.integrated if commits else None}
    subject = _subject_of(row, commits)
    jobs: list = []

    def body() -> str:
        current = workspace.attempt(attempt_id)
        before = result_merge._status(current)
        if not current or current["status"] != "active" or before not in expect:
            return SKIPPED
        run = run_store.run_by_id(current["run_id"])
        if run is None or fencing._status(run["status"]) not in (*fencing.OPENING, result_merge.STOPPING):
            return SKIPPED
        if run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_a.attempt_id == attempt_id, _a.status == "active", _a.integration_status == before)
                .values(integration_status=INTEGRATED, integration_reason=commits.reason if commits else None,
                        **named)) != 1:
            raise AssertionError("source card integration changed while finishing")
        if commits and tr_commit_ledger.by_attempt(attempt_id) is None:
            tr_commit_ledger.record_commit(
                group_id=current["group_id"], doc_id=_document(current), commit_sha=commits.integrated,
                commit_subject=subject, attempt_id=attempt_id, node_key=current["node_key"])
        result_merge._note(current, INTEGRATED, None, integrated_commit=named["integrated_commit"])
        ctx = run_apply.load_context(run_store.run_by_id(current["run_id"]), workspace._project(current), None, jobs)
        node = result_merge._node(current)
        if node and node["status"] == "open":
            d = result_merge.resolve(ctx.revision, run_apply.read_run_state(ctx),
                                     RunEvent(SOURCE_PUT_IN, current["node_key"]),
                                     result_merge.policies_of(run_store.policy_entries(ctx.run_id)))
            if not d.ignored:
                run_apply.apply_decision(ctx, d)
                return INTEGRATED
        log.warning("source card is no longer open attempt=%s node=%s", attempt_id, current["node_key"])
        run_apply.settle_run(ctx)
        return INTEGRATED

    outcome = result_merge.with_flow_guard(row["group_id"], body)
    run_service.run_jobs(jobs)
    return outcome


def _subject_of(row: dict, commits: Optional[Commits]) -> str:
    if commits is None:
        return ""
    _project_id, root = reflection.group_root(row["group_id"])
    return put_back._subject(root, commits.integrated) if root is not None else commits.integrated[:12]


def _document(row: dict) -> str:
    """The document of the ledger row: the one the card's last row named, as long as the card has none of its own."""
    from flowgate.flow.graph.run.source_card import write
    named = run_store._one(
        sa.select(_l.doc_id).where(_l.group_id == row["group_id"], _l.node_key == row["node_key"])
        .order_by(_l.id.desc()).limit(1))
    return write.ledger_document(row["group_id"], row["node_key"], (named or {}).get("doc_id"))
