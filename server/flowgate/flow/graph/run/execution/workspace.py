"""Attempt-owned linked worktrees.

Git changes precede journal changes. Git locks are never acquired inside a Flow
guard/transaction and are released before admission or any provider is started.

the attempt starts from its predecessors' results (``_inputs``): a start node from the group branch HEAD
(``run_base``), a card on line 1 from the group branch HEAD once that holds those results (``_after_join``), one
predecessor on another line or with a result the HEAD lacks from its ended attempt's ``result_commit``, a Join from
those results merged in the attempt worktree in node_key order (``predecessors``); a predecessor with no attempt commit
(a gate) hands its own input on. Inputs that reach the start without a commit (an approved root, a gate) start from
the run's base (``_run_base``): the commit a valid (not invalidated) ``run_base`` attempt of the current base window recorded, not
the group branch HEAD that has moved since, so a branch integrated meanwhile stays out of the window; a window with no
such attempt starts from the group branch HEAD. The window is what follows the run's
last command start -- a ``user_start`` / ``user_command`` / ``user_resume`` run status event to ``running`` not from
``paused`` / legacy ``stopped`` (not ``command_result._is_command_start``: a paused re-command and an idle
acknowledge keep the base) -- so a person's new command on an idle run starts its first card from the group HEAD of
that moment. An attempt belongs to the window its owner marker pinned its base in (``base_since``, copied to its
workspace event); an event without it (a marker made before) only when its attempt was created in the window.
an automatic wake (``work_resumed``: an approval, a gate publish, a question answered) or an
automatic settle opens no window, by intent: a card it opens after the run waited idle takes the base of the last
person's command, also when the group HEAD moved meanwhile; a newer base needs a person's command. F1: a base pinned
in a valid attempt's owner marker and not recorded yet is the window's base too (``_pinned_base``), so start cards
prepared across that gap share it.
Every predecessor attempt in the input is recorded, also those
sharing a commit; the merge uses each commit once. A Join whose results conflict starts from the group branch HEAD,
which holds them all (``integration_head``, recorded by a run event). An ended attempt whose integration ended
(``integrated``) loses its tree and branch (``cleanup_ended``; its result stays a parent on the group branch), as an
invalidated one does; the server start and the periodic sweep remove both (``cleanup_finished``). An active attempt's
tree is never removed.
An ended test card attempt done with no merge (integration ``none``, ``_merge_skipped``) is cleaned up
in the same way, through the same check; as an input it hands on its predecessors' results (``_inputs``).

Every removal (``cleanup``, which ``cleanup_ended`` and ``cleanup_finished`` go through) first
makes sure, under the Git locks, that the attempt's source is kept elsewhere: uncommitted changes and commits only the
attempt holds are snapshotted under ``refs/flowgate/preserved``. An attempt it cannot make sure of keeps its
tree and branch and is a run event ``cleanup_preserved`` (``unpreserved_commits`` / ``unverifiable`` /
``executing``).

A newly prepared attempt has no branch. Its commits live on the dedicated ref
``refs/flowgate/attempts/<key>`` and its worktree is added with a detached HEAD (``worktree add --detach``), so no
``refs/heads`` entry -- the branch catalog, an external Git UI's branch list -- ever shows it. The owner marker names
that ``ref``; the tree is valid while its HEAD is detached at the ref or ahead of it on the attempt's own commits; the
attempt commit moves the ref to its result; a removal deletes it (``update-ref -d``) after the same source-preservation check, which
counts neither ``graph_attempt_*`` branches nor ``refs/flowgate/attempts/*`` refs as keeping a commit. An attempt
prepared before keeps its ``graph_attempt_<key>`` branch (its marker names ``branch``) and is checked, committed and
removed as it was: nothing is migrated or renamed.

a new attempt never takes what an earlier attempt of its node left uncommitted (its
input is its predecessors' results or the run base). Its owner marker pins those earlier attempts and their changed
files (``uncarried``, read under the Git locks from the kept tree or its snapshot), its preparation records
them (``prior_changes_not_carried``) and the card's run read counts them (``uncarried_wire``); nothing is carried over.

(lines): an attempt whose card is on a line N >= 2 of its run's revision first pins the line's number with the
line's first card in a Flow guard of its own (``lines.reserve``, before the Git locks, so no line branch ever exists
unpinned), pins that line in its owner marker (``line``: ``lines.plan``) and, once its input is final, finds the line
branch ``<Flow branch>_0N`` and its worktree
at that input (made at the branching card's result, reused, moved forward, or refused when it holds other work:
``lines.ensure``). Its workspace record keeps ``line_no`` / ``line_branch`` (line 1: ``line_no`` only), the merge
target of its result; a join that takes a predecessor of another line takes that line branch as it then was
(``_line_input``), and a join whose inputs conflict starts from its own line branch (``lines.join_fallback``).
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.infra import log_counts
from flowgate.infra.git.locks import manager as locks
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.delivery.gate.merge.branches import catalog as branches
from flowgate.infra.git.worktree.service import _force_rmtree
from flowgate.infra.git.base.slot import _record_attempt
from flowgate.infra.storage import attempt_dirs
from flowgate.infra.storage.paths import project_dir_name
from flowgate.flow.graph.run.execution import store as ledger, lines

# Moved out of this module; re-exported so ``workspace.<name>`` keeps working for callers and tests.
from flowgate.flow.graph.run.execution.workspace_tree import (
    ATTEMPT_REF_PREFIX, ATTEMPT_TREE, BRANCH_LAYOUT, CAUSE, EVENT, NEW_LAYOUT, REF_LAYOUT, _common_dir, _event,
    _finished, _git_locks, _head, _integrated, _layout, _marker, _merge_skipped, _mode, _owner, _project,
    _removable, _test_node, _validate_detached, _validate_tree, attempt, attempt_head, judged_source, location,
    mutation, source_root, test_card_attempt,
)
from flowgate.flow.graph.run.execution.workspace_input import (
    _after_join, _base_window, _in_window, _inputs, _join, _line_input, _pinned_base, _prior, _run_base, _start,
    _utc, _write_marker,
)
from flowgate.flow.graph.run.execution.workspace_preserve import (
    PRESERVED, PRESERVED_REF_PREFIX, UNCARRIED, UNCARRIED_PATHS, _Preserved, _kept_elsewhere, _left_over,
    _note_preserved, _porcelain_paths, _recorded, _snapshot_stopped, _tip, _uncarried, _unkept_commit, _unverifiable,
    uncarried_wire,
)

log = logging.getLogger(__name__)
# what a failed preparation keeps for its diagnosis (the run event and the log), beyond its reason.
_FAILURE_DETAILS = ("provision_error", "git_stderr")

_e = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c
_n = tables.graph_node_runs.c
_map = tables.graph_run_token_map.c


def _equals(column, value):
    """As in SQL text, a missing value matches no row; ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def _git_error(proc):
    """a failed Git command's stderr (credentials scrubbed, bounded) for the failure's details."""
    from flowgate.infra.git.credentials import _scrub
    try:
        stderr = proc.stderr
    except AttributeError:
        stderr = ""
    text = _scrub((stderr or "").strip())[:500]
    return {"git_stderr": text} if text else {}


def _materialize(row, project_id):
    branch = merge_target.GRAPH_ATTEMPT_BRANCH_PREFIX + merge_target.workspace_key(row["attempt_id"])
    module = row["group_id"].split(".")[1]
    # Reuse the group provisioning/recovery contract only to obtain the required input.
    group_root = git.effective_src_root(project_id, row["group_id"])
    if group_root is None:
        # a slot a gate end cleanup let go comes back at its recorded real end HEAD.
        from flowgate.delivery.gate.decisions.publish import cleanup as gate_cleanup
        start_point, refused = gate_cleanup.restore_point(project_id, row["group_id"])
        if refused:
            raise port.GraphSourceError("graph_worktree_unavailable", reason=refused)
        restore = {"start_point": start_point} if start_point else {}
        git.take_worktree_failure_reason()  # no reason left over from an earlier call on this thread
        if git.ensure_worktree(project_id, module, row["group_id"], trigger="graph_attempt", **restore) != "ok":
            # a refusal that passes (another provision job queued / running, a branch merge holding the
            # group) is ``git_busy`` -- the attempt and its request stay and a later refill retries, as the gate
            # cleanup case below -- not a missing input that invalidates the attempt and idles the run.
            failure = git.take_worktree_failure_reason()
            if failure in git.TRANSIENT_WORKTREE_FAILURES:
                raise port.GraphSourceError("graph_worktree_unavailable", reason="git_busy", provision_error=failure)
            raise port.GraphSourceError("graph_worktree_unavailable", reason="group_input_missing",
                                        **({"provision_error": failure} if failure else {}))
    # A card on a line N >= 2 pins its line's number with the line's first card in a Flow guard of its own,
    # before the Git locks and before any branch of the line can exist (``lines.reserve``); ``lines.ensure`` makes or
    # takes no line branch whose number is not pinned so. Line 1 and a revision with no arrow take no guard here.
    if lines.planned(row)[0] > lines.FIRST_LINE:
        with_flow_guard(row["group_id"], lambda: lines.reserve(row))
    with _git_locks(row, project_id, branch):
        current = attempt(row["attempt_id"])
        if not current or current["status"] != "active":
            raise ledger.LeaseLost("attempt ended before workspace preparation")
        group_root = git.effective_src_root(project_id, row["group_id"])
        if group_root is None:
            # a gate end cleanup let the slot go while this waited for G (its G covers the final
            # check to the last delete): the next preparation restores it at the recorded end HEAD (``git_busy``
            # keeps the attempt and its request).
            from flowgate.delivery.gate.decisions.publish import cleanup as gate_cleanup
            if gate_cleanup.slot_released(row["group_id"]):
                raise port.GraphSourceError("graph_worktree_unavailable", reason="git_busy")
            raise port.GraphSourceError("graph_worktree_unavailable", reason="group_input_missing")
        group_root = Path(group_root).resolve()
        # told under the locks, once the Group has its branch: a new attempt goes into that Flow's folder.
        directory, root, _name = location(row, project_id)
        marker = merge_target.read_owner_marker(directory)
        if marker is None:
            owner = _owner(row, project_id, branch, NEW_LAYOUT)
            if directory.exists() or git._ref_exists(group_root, "refs/heads/" + branch) \
                    or git._ref_exists(group_root, ATTEMPT_REF_PREFIX + merge_target.workspace_key(row["attempt_id"])):
                raise port.GraphSourceError("graph_worktree_unavailable", reason="workspace_occupied")
            from flowgate.flow.graph.run.recovery.store import workspace_input
            selected = workspace_input(current, group_root, _start(current, group_root, project_id))
            marker = {**owner, **selected,
                      "repository": str(group_root), "common_dir": str(_common_dir(group_root))}
            if not marker.get("join_inputs"):
                marker.pop("join_inputs", None)
            # The line it works on is pinned with the input (line 1 is not kept: the Flow branch, as before)
            line = lines.plan(current)
            if line["line_no"] > lines.FIRST_LINE:
                marker["line"] = line
            # pinned with the input, so a recovery records the same notice.
            uncarried = _uncarried(current, project_id, group_root)
            if uncarried:
                marker["uncarried"] = uncarried
            directory.mkdir(parents=True, exist_ok=False)
            # Exclusive owner marker precedes branch/worktree creation, as in merge_target.
            with document_write_ports.write_paths([directory / merge_target.OWNER_MARKER]), (directory / merge_target.OWNER_MARKER).open("x", encoding="utf-8") as stream:
                json.dump(marker, stream, ensure_ascii=False)
        else:
            _marker(row, project_id)
            if _common_dir(group_root) != Path(marker["common_dir"]).resolve():
                raise port.GraphSourceError("graph_worktree_unavailable", reason="repository_mismatch")
        # Interrupted preparation may already have a marker. Never reuse an old
        # marker at another input merely because its DB journal was not written.
        from flowgate.flow.graph.run.recovery.store import workspace_input
        inspected = workspace_input(current, group_root, marker)
        if inspected["input_commit"] != marker["input_commit"]:
            raise port.GraphSourceError("graph_worktree_unavailable", reason="recovery_context_changed")
        sha = marker["input_commit"]
        if not root.exists():
            # Recovery can reuse an owned branch / ref left by an interrupted worktree add (or an interrupted join).
            head = _head(marker, branch)
            exists = git._ref_exists(group_root, head)
            if exists and not marker.get("join_inputs") and git._rev_parse(group_root, head + "^{commit}") != sha:
                raise port.GraphSourceError("graph_worktree_unavailable", reason="branch_occupied")
            if _layout(marker) == REF_LAYOUT:
                # the ref first (only if absent), then the tree detached at it; no branch is created.
                if not exists:
                    proc = git._run_git(["update-ref", "-m", "flowgate: attempt input", head, sha, ""], cwd=group_root)
                    if proc.returncode:
                        raise port.GraphSourceError("graph_worktree_unavailable", reason="ref_create_failed",
                                                    **_git_error(proc))
                args = ["worktree", "add", "--detach", str(root), head]
            else:
                args = ["worktree", "add"]
                args += [str(root), branch] if exists else ["-b", branch, str(root), sha]
            proc = git._run_git(args, cwd=group_root)
            if proc.returncode:
                raise port.GraphSourceError("graph_worktree_unavailable", reason="worktree_add_failed",
                                            **_git_error(proc))
        _validate_tree(root, branch, marker, moving=bool(marker.get("join_inputs")))
        if marker.get("join_inputs"):
            marker = _join(current, directory, root, branch, marker, group_root)
        # On a line N >= 2 the line branch and worktree exist at the final input before anything works on it
        lines.ensure(current, project_id, group_root, marker.get("line"), marker["input_commit"])
    return marker["input_commit"]


def _input_record(row, project_id):
    """The input the marker recorded (a marker before the earlier implementation started from the group branch HEAD); its base
    window as pinned (``base_since``, None for a marker made before or a non-``run_base`` input); T2: the earlier
    attempts of the node whose uncommitted changes it does not take (``uncarried``, [] for none or a marker before)."""
    marker = merge_target.read_owner_marker(location(row, project_id)[0]) or {}
    uncarried = marker.get("uncarried")
    return {"input_source": marker.get("input_source") or "integration_head",
            "input_attempt_ids": list(marker.get("input_attempt_ids") or []),
            "join_conflict": marker.get("join_conflict"), "base_since": marker.get("base_since"),
            "uncarried": [p for p in uncarried if isinstance(p, dict)] if isinstance(uncarried, list) else [],
            "line": marker.get("line") or {"line_no": lines.FIRST_LINE}}


def _failed(exec_id, cause, **detail):
    """The runtime's invalidation of an attempt whose worktree failed. Committed under the exclusive hold of
    the Flow's Stop gate (``fencing.exclusive``, as the Stop's ``stopping``): a side effect of the attempt's token in
    flight (an inbox registration, a source write) completes before it, and none starts after it — it is judged
    again then and refused. Taken outside every Flow guard; this thread's own shared hold (an approval whose next
    node failed here) is not waited for."""
    from flowgate.flow.graph.run.execution import fencing
    row = ledger.get(exec_id)
    if not row:
        return
    original = attempt(row["attempt_id"])
    if not original:
        return
    def body():
        current = ledger.get(exec_id)
        node_attempt = attempt(row["attempt_id"])
        if not current or current["status"] != "requested" or not node_attempt or node_attempt["status"] != "active":
            return
        ledger.cancel(exec_id, None, "requested")
        run_store._affected(
            sa.update(tables.graph_node_attempts)
            .where(_equals(_a.attempt_id, row["attempt_id"]), _a.status == "active")
            .values(status="invalidated", active_node_key=None, invalidated_reason="worktree_failed",
                    ended_at=ledger.now()))
        from flowgate.ai.invoke import service as ai_invoke_service
        for token in run_store._all(sa.select(_map.token_id).where(_equals(_map.attempt_id, row["attempt_id"]))):
            ai_invoke_service._reclaim_orphan_lease_token(token, "worktree_failed")
        node = next((n for n in run_store.node_runs(row["run_id"]) if n["node_key"] == node_attempt["node_key"]), None)
        run_store._affected(
            sa.update(tables.graph_node_runs)
            .where(_n.run_id == row["run_id"], _n.node_key == node_attempt["node_key"], _n.status != "done")
            .values(status="pending", result_doc_id=None, opened_at=None, finished_at=None,
                    dispatch_token_issued=None, dispatch_issued_to=None, dispatch_mention_id=None,
                    dispatch_error_code=None, stage=None, instruction_doc_id=None, result_event_floor=None,
                    updated_at=ledger.now()))
        _event(attempt(row["attempt_id"]), "worktree_failed", reason=cause, **detail)
        if node and node["status"] != "done":
            from flowgate.flow.graph.engine.run import apply as run_apply
            ctx = run_apply.load_context(run_store.run_by_id(row["run_id"]), _project(original), None)
            run_apply.emit_node_state(ctx, node_attempt["node_key"], node["status"], "pending", "worktree_failed", None)
            # Do not immediately re-dispatch the same broken workspace.
            from flowgate.flow.graph.run.execution import settle
            if ctx.run["status"] == "running" and not settle.working(ctx, run_store.node_runs(ctx.run_id)):
                run_store.set_run_status(ctx.run_id, "running", "idle", "error")
                run_apply.emit_run_status(ctx, "running", "idle", "worktree_failed", "error")
    with fencing.exclusive(original["group_id"], own_ok=True):
        with_flow_guard(original["group_id"], body)
    cleanup(row["attempt_id"])


def _record_prepared(row, mode, sha, record, owned):
    """In the Flow guard: the attempt's first preparation is recorded -- its input on the attempt row and its mode
    event (with the Join conflict and the uncarried notice after it). ``owned()`` tells whether the preparing caller
    still may record it; an attempt that ended meanwhile, or a caller that lost it, is ``LeaseLost``. An attempt
    already recorded (another preparation won) is left as it is."""
    current = attempt(row["attempt_id"])
    if not current or current["status"] != "active" or not owned():
        raise ledger.LeaseLost("attempt ended while workspace was being prepared")
    if _mode(current):
        return
    run_store._affected(
        sa.update(tables.graph_node_attempts)
        .where(_equals(_a.attempt_id, row["attempt_id"]), _a.status == "active")
        .values(input_commit=sha, input_source=record["input_source"],
                input_attempt_ids=json.dumps(record["input_attempt_ids"])))
    # the base window the marker pinned (not the window read now: a recovery after a new
    # command would tag an old base with the new window); absent when the marker has none.
    window = {} if record.get("base_since") is None else {"base_since": record["base_since"]}
    # The attempt's line (its merge target) is recorded once, and a line branch pins its number
    line = lines.event_fields(record.get("line"))
    _event(current, mode, input_commit=sha, input_source=record["input_source"],
           input_attempt_ids=record["input_attempt_ids"], **window, **line)
    lines.pin(row["group_id"], line)
    if record["join_conflict"]:
        # After the mode record (``_mode`` reads the attempt's first event): the Join's results conflict,
        # so its input is the group branch HEAD and may hold branches unrelated to it (reads this).
        _event(current, "join_input_conflict", input_commit=sha, input_source=record["input_source"],
               input_attempt_ids=record["input_attempt_ids"], **record["join_conflict"])
    uncarried = record.get("uncarried") or []
    if uncarried:
        # after the mode record too; the earlier attempts' uncommitted
        # changes stay where they are kept and are not in this attempt's input -- told, not silent.
        _event(current, UNCARRIED, input_commit=sha, input_source=record["input_source"],
               prior_attempts=uncarried,
               changed_files=sum(p["changed_files"] for p in uncarried
                                 if isinstance(p.get("changed_files"), int)))


def _warn_uncarried(row, record):
    uncarried = record.get("uncarried") or []
    if uncarried:
        log.warning("attempt %s does not carry the uncommitted changes of earlier attempts %s", row["attempt_id"],
                    [(p.get("attempt_id"), p.get("kept"), p.get("changed_files")) for p in uncarried])


PREPARE_BUSY_RETRY_DELAYS = (1, 3, 5)


def prepare_attempt(attempt_id, *, project_id=None, group_id=None, locale="ko"):
    """A TEST card's code run (``ts_code_first``) on an attempt no AI execution has prepared yet -- a two-stage card
    whose scenario a person wrote, or a new attempt handed the approved scenario: the server runs the code Cases before
    any AI of the attempt starts, so the tree an AI execution's ``prepare`` would make is made here, the same way, with
    no execution. An attempt already prepared: nothing is done. A project without Git integration: nothing either
    (the run's admission refuses it), never a document-only record. A failure raises ``GraphSourceError`` and leaves
    the attempt as it is: the code run is refused with the cause, nothing is invalidated and no run goes idle."""
    row = attempt(attempt_id)
    if not row or row["status"] != "active":
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale, reason="attempt_not_active")
    project_id = _project(row, project_id, group_id)
    if _mode(row):
        return
    cfg = git.db_git.get_config(project_id)
    if not cfg or not cfg.get("enabled"):
        return
    try:
        delays = list(PREPARE_BUSY_RETRY_DELAYS)
        while True:
            try:
                sha = _materialize(row, project_id)
                break
            except port.GraphSourceError as exc:
                # a Git lock or a group provision held a moment (``git_busy``): tried again a few times, not refused
                if (exc.details or {}).get("reason") != "git_busy" or not delays:
                    raise
                time.sleep(delays.pop(0))
        record = _input_record(row, project_id)
        with_flow_guard(row["group_id"], lambda: _record_prepared(row, "worktree", sha, record, lambda: True))
    except ledger.LeaseLost as exc:
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale,
                                    reason="attempt_not_active") from exc
    except port.GraphSourceError as exc:
        details = exc.details if isinstance(exc.details, dict) else {}
        log.warning("attempt %s tree for its code run not prepared: %s %s", attempt_id,
                    details.get("reason") or exc.code, details.get("provision_error") or "")
        raise
    except Exception as exc:  # noqa: BLE001 -- the code run is refused with the cause, never a bare error
        log.warning("attempt %s tree for its code run not prepared", attempt_id, exc_info=True)
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale, reason="worktree_failed",
                                    cause=type(exc).__name__) from exc
    _warn_uncarried(row, record)


def prepare(exec_id, project_id, group_id):
    execution = ledger.get(exec_id)
    if not execution or execution["status"] not in ("requested", "running") or not ledger.eligible(execution):
        raise ledger.LeaseLost("execution is not eligible for workspace preparation")
    row = attempt(execution["attempt_id"])
    project_id = _project(row, project_id, group_id)
    try:
        record = _mode(row)
        if record:
            return source_root(row["attempt_id"], project_id=project_id, group_id=group_id, document_ok=True)
        cfg = git.db_git.get_config(project_id)
        mode = "worktree" if cfg and cfg.get("enabled") else "document_only"
        sha = _materialize(row, project_id) if mode == "worktree" else None
        # a document-only attempt has no start point (no input rule).
        record = _input_record(row, project_id) if mode == "worktree" else {
            "input_source": "document_only", "input_attempt_ids": [], "join_conflict": None}
        with_flow_guard(group_id, lambda: _record_prepared(
            row, mode, sha, record, lambda: ledger.eligible(ledger.get(exec_id))))
        _warn_uncarried(row, record)
        return source_root(row["attempt_id"], project_id=project_id, group_id=group_id, document_ok=True)
    except ledger.LeaseLost:
        cleanup(row["attempt_id"])
        raise
    except Exception as exc:
        try:
            details = exc.details
        except AttributeError:
            details = None
        details = details if isinstance(details, dict) else {}
        cause = details.get("reason") or type(exc).__name__
        if isinstance(exc, port.GraphSourceError) and cause == "git_busy":
            log.info("attempt %s workspace busy (%s); the request stays for a later refill",
                     row["attempt_id"], details.get("provision_error") or cause)
            raise  # Transient contention keeps the attempt and durable request intact.
        # the real cause is in the log, the run event and the 409 (``cause``), not only in the event.
        detail = {key: details[key] for key in _FAILURE_DETAILS if details.get(key)}
        log.warning("attempt %s workspace preparation failed: %s %s", row["attempt_id"], cause, detail or "",
                    exc_info=not isinstance(exc, port.GraphSourceError))
        _record_attempt(project_id, "failed", cause, "graph_attempt", "none")
        _failed(exec_id, cause, **detail)
        raise port.GraphSourceError("graph_worktree_unavailable", reason="worktree_failed", cause=cause) from exc


def verify_execution(exec_id):
    execution = ledger.get(exec_id)
    if not execution:
        raise ledger.LeaseLost("execution disappeared")
    try:
        return source_root(execution["attempt_id"], document_ok=True)
    except port.GraphSourceError:
        # The tree can disappear between admission and acquire. Do not strand a
        # requested execution or let a duplicate launcher invalidate a running one.
        if execution["status"] == "requested":
            _failed(exec_id, "launch_workspace_unavailable")
        raise


def _cleanup(attempt_id):
    """``removed``, ``preserved`` (kept by the source-preservation check and recorded) or None (not to be removed, or the removal failed)."""
    row = attempt(attempt_id)
    if not _removable(row):
        return None
    removing = False
    try:
        project_id = _project(row)
        directory, root, branch = location(row, project_id)
        if not directory.exists():
            return "removed"
        with _git_locks(row, project_id, branch):
            current = attempt(attempt_id)
            if not _removable(current):
                return None
            # Never remove a worktree while an execution could still own a process.
            if run_store._one(sa.select(_e.exec_id).where(
                    _e.attempt_id == attempt_id, _e.status.in_(["requested", "running"]))):
                raise _Preserved("executing", "execution_active")
            directory, root, branch, repo, owned, head, tip = _kept_elsewhere(current, project_id)
            removing = True
            if owned:
                result = git._run_git(["worktree", "remove", "--force", str(root)], cwd=repo)
                if result.returncode or root.exists():
                    return None
            elif root.exists() and not _force_rmtree(root):
                return None
            if head.startswith(ATTEMPT_REF_PREFIX):
                # the dedicated ref, only at the tip just judged (W and M are held; nothing else moves it).
                if tip and git._run_git(["update-ref", "-d", head, tip], cwd=repo).returncode:
                    return None
            elif git._ref_exists(repo, head):
                result = git._run_git(["branch", "-D", branch], cwd=repo)
                if result.returncode:
                    return None
            if not merge_target._remove_workspace(directory, repo, tree=root):
                return None
            attempt_dirs.prune(directory)
            return "removed"
    except _Preserved as kept:
        _note_preserved(row, kept)
        return "executing" if kept.reason == "executing" else "preserved"
    except Exception as exc:  # noqa: BLE001
        if not removing:
            # The check itself failed (a Git / lock / ownership error): nothing is removed until it can be made.
            log.exception("Graph attempt workspace cleanup check failed: %s", attempt_id)
            _note_preserved(row, _unverifiable(exc))
            return "preserved"
        log.exception("Graph attempt workspace cleanup deferred: %s", attempt_id)
        return None


def cleanup(attempt_id):
    """Only owned attempts that are invalidated or ended with their integration done; an active attempt's
    tree is never removed. Remove them only once their source is kept elsewhere: no requested / running execution,
    the owner marker, repository, registered worktree and branch matching, and every uncommitted or untracked change
    and every commit only the attempt holds snapshotted under refs/flowgate/preserved, all under the Git locks.
    Anything else, a failed snapshot included, keeps the tree and branch (False) and records ``cleanup_preserved``."""
    return _cleanup(attempt_id) == "removed"


def cleanup_for_stop(attempt_id):
    """Stop waits for processes, not resource disposal. Failed snapshots keep their originals.

    Only user_stop-invalidated attempts qualify; a requested/running execution still blocks Stop.
    The server start and periodic sweeps retry retained workspaces, independently of the next run's fresh attempts.
    """
    row = attempt(attempt_id)
    if not row or row["status"] != "invalidated" or row.get("invalidated_reason") != "user_stop":
        return False
    outcome = _cleanup(attempt_id)
    if outcome in ("removed", "preserved"):
        return True
    if outcome is None:
        _note_preserved(row, _Preserved("unverifiable", "stop_cleanup_deferred"))
        return True
    return False  # an execution is still live


def cleanup_invalidated():
    for row in run_store._all(sa.select(_a.attempt_id).where(_a.status == "invalidated")):
        cleanup(row["attempt_id"])


def cleanup_ended(attempt_id):
    """outside every Flow guard, DB transaction and Git lock: an ended attempt whose integration ended (merged,
    or no source change) loses its worktree and branch — its result commit stays a parent on the group branch. A
    failure is a run event (``cleanup_failed``, recorded once); the node keeps its state and the server start or the
    periodic sweep tries again.
    The same check as ``cleanup``; a kept attempt is ``cleanup_preserved``, not a failure. So does an ended
    test card attempt done with no merge (``_merge_skipped``), after its approval's commit."""
    row = attempt(attempt_id)
    if not _finished(row):
        return False
    record = _mode(row)
    if not record or record.get("mode") != "worktree":
        return True
    outcome = _cleanup(attempt_id)
    if outcome == "removed":
        return True
    if outcome in ("preserved", "executing"):
        return False
    log.warning("Graph attempt workspace cleanup failed: %s", attempt_id)

    def note():
        current = attempt(attempt_id)
        if _finished(current) and not _recorded(current, "cleanup_failed"):
            _event(current, "cleanup_failed")
    try:
        with_flow_guard(row["group_id"], note)
    except Exception:  # noqa: BLE001 — the record only
        log.exception("Graph attempt workspace cleanup failure not recorded: %s", attempt_id)
    return False


def _log_preserved(why, count):
    log.warning("Graph attempt workspaces preserved by the clean-up of ended attempts: %d reason=%s detail=%s", count,
                *why)


def cleanup_finished(pause: float = 0.0):
    """server start and periodic sweep, outside every guard: each attempt tree whose owner marker names an attempt
    that is invalidated or ended with its integration done goes through ``cleanup`` (removed only when its source is
    kept elsewhere, else kept, with its ``cleanup_preserved`` record). An active attempt's tree is left as it is.
    An ended test card attempt done with no merge goes the same way (``_finished``). ``pause``: seconds waited after
    each such tree, so a backlog cleared while the server serves leaves the Git locks free in between."""
    with log_counts.counting(PRESERVED, _log_preserved):
        for directory in sorted(attempt_dirs.all_directories()):
            try:
                marker = merge_target.read_owner_marker(directory)
                if not marker or marker.get("owner") != "graph_node_attempt" or not marker.get("attempt_id"):
                    continue
                row = attempt(marker["attempt_id"])
                if row and row["status"] == "invalidated":
                    cleanup(row["attempt_id"])
                elif _finished(row):
                    cleanup_ended(row["attempt_id"])
                else:
                    continue
                if pause:
                    time.sleep(pause)
            except Exception:  # noqa: BLE001 — the next pass tries again
                log.exception("Graph attempt workspace start-up cleanup failed: %s", directory)
    attempt_dirs.prune_empty()
