"""The records that name a commit follow it when its branch was moved.

``prepare`` reads what the change needs from Git and the content store, ``record`` writes everything in the caller's
transaction (the one that puts the cards back). A record of something that is still in use names the new commit; what
tells history keeps the old one: run events, finished decisions and checks, the reflections that were replaced (they
name their successor) and the slot a gate cleanup let go, which ``current`` follows when it is read.
"""
from __future__ import annotations

import json
from typing import Mapping, Optional

import sqlalchemy as sa

from flowgate.delivery.gate.merge import review as git
from flowgate.delivery.report.reflection import record as reflection, rewound, store as reflections
from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.time_machine.repository import OPERATION_CAUSE
from flowgate.infra.db import tables

_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c
_v = tables.graph_run_events.c
_i = tables.graph_recovery_inputs.c
_l = tables.tr_commit_ledger.c
_p = tables.tr2_approval_attempts.c


def _floor(flow_id: str, root, moves: list[dict]) -> Optional[dict]:
    """The upstream commit the Flow holds up to now, when the move took the recorded one out: of those ever recorded the
    last one the new head holds. The upstream only goes on, so the last one holds the others; the times do not tell it
    (two records can have the same). ``after`` None: nothing pulled is left, the commit the Flow started from counts."""
    state = git.db_git.get_state(flow_id) or {}
    before, branch = state.get("work_base_sync_sha"), state.get("branch")
    head = next((move["new_tip"] for move in moves if move["branch"] == branch), None)
    if not before or not head or git._is_ancestor(root, before, head) is True:
        return None
    start = after = state.get("work_base_sha")
    for sha in dict.fromkeys(row["source_sha"] for row in git.db_git.list_work_base_log(flow_id) if row["source_sha"]):
        if git._is_ancestor(root, sha, head) is True and (not after or git._is_ancestor(root, after, sha) is True):
            after = sha
    return {"before": before, "after": None if after == start else after, "head": head}


def prepare(flow_id: str, moved: Mapping[str, str], moves: list[dict]) -> dict:
    """Outside every transaction, once the branches are moved."""
    _project_id, root = reflection.group_root(flow_id)
    if root is None:
        raise RuntimeError("the group worktree is gone")
    return {"contents": rewound.replayed_contents(flow_id, moved, root) if moved and reflections.available() else [],
            "floor": _floor(flow_id, root, moves)}


def _attempts(flow_id: str, names: Mapping[str, str]) -> list[str]:
    """Returns the ended ones that changed: a worktree left of one is marked with the old commit."""
    ended = []
    for row in run_store._all(
            sa.select(_a.attempt_id, _a.status, _a.input_commit, _a.result_commit, _a.integrated_commit)
            .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
            .where(_r.group_id == flow_id, _a.status.in_(["active", "ended"]))):
        new = [names.get(row[key], row[key]) for key in ("input_commit", "result_commit", "integrated_commit")]
        if new != [row["input_commit"], row["result_commit"], row["integrated_commit"]]:
            run_store._affected(
                sa.update(tables.graph_node_attempts).where(_a.attempt_id == row["attempt_id"])
                .values(input_commit=new[0], result_commit=new[1], integrated_commit=new[2]))
            if row["status"] == "ended":
                ended.append(row["attempt_id"])
    return ended


def _recovery_inputs(flow_id: str, moved: Mapping[str, str], placed: Mapping[str, str], gone: set[str]) -> None:
    if not run_store.get_store().table_exists("graph_recovery_inputs"):
        return
    for row in run_store._all(sa.select(_i.owner_id, _i.input_json).where(_i.group_id == flow_id)):
        value = json.loads(row["input_json"])
        before = [list(item) for item in value.get("predecessors") or []]
        named = {value.get("commit"), value.get("ref"), *(item[2] for item in before)}
        if row["owner_id"] in gone or named & set(placed):
            run_store._affected(sa.delete(tables.graph_recovery_inputs).where(_i.owner_id == row["owner_id"]))
            continue
        if not named & set(moved):
            continue
        value.update({key: moved.get(value[key], value[key]) for key in ("commit", "ref") if key in value})
        if before:
            value["predecessors"] = [[*item[:2], moved.get(item[2], item[2]), *item[3:]] for item in before]
        run_store._affected(sa.update(tables.graph_recovery_inputs).where(_i.owner_id == row["owner_id"])
                            .values(input_json=json.dumps(value)))


def _ledger(flow_id: str, moved: Mapping[str, str], placed: Mapping[str, str], attempts: set[str]) -> list[int]:
    canceled = []
    for row in run_store._all(
            sa.select(_l.id, _l.state, _l.attempt_id, _l.commit_sha, _l.cancel_commit).where(_l.group_id == flow_id)):
        if row["state"] == "live" and (row["attempt_id"] in attempts or row["commit_sha"] in placed):
            if tr_commit_ledger.mark_canceled(int(row["id"]), cancel_commit=None, reason=None):
                canceled.append(int(row["id"]))
        elif row["commit_sha"] in moved or row["cancel_commit"] in moved:
            run_store._affected(
                sa.update(tables.tr_commit_ledger).where(_l.id == row["id"])
                .values(commit_sha=moved.get(row["commit_sha"], row["commit_sha"]),
                        cancel_commit=moved.get(row["cancel_commit"], row["cancel_commit"])))
    return canceled


def _approvals(flow_id: str, names: Mapping[str, str]) -> None:
    for row in run_store._all(
            sa.select(_p.attempt_id, _p.commit_sha, _p.pre_apply_head_sha).where(_p.group_id == flow_id)):
        if row["commit_sha"] in names or row["pre_apply_head_sha"] in names:
            run_store._affected(
                sa.update(tables.tr2_approval_attempts).where(_p.attempt_id == row["attempt_id"])
                .values(commit_sha=names.get(row["commit_sha"], row["commit_sha"]),
                        pre_apply_head_sha=names.get(row["pre_apply_head_sha"], row["pre_apply_head_sha"])))


def record(ctx, plan: dict, moved: Mapping[str, str], placed: Mapping[str, str], prepared: dict,
           invalidated: list[str]) -> dict:
    """In the operation's transaction, after ``rewind`` ended the attempts of the range (``invalidated``: they keep the
    commits they had). ``canceled``: the ledger rows of the work that went out with the joins; ``attempts``: the ended
    attempts whose commits changed."""
    flow_id, operation_id = ctx.flow_id, plan["operation_id"]
    names = {**placed, **moved}
    out = {t["attempt_id"] for t in plan["targets"] if t["commit_sha"] in placed and t.get("attempt_id")}
    attempts = _attempts(flow_id, names)
    _recovery_inputs(flow_id, moved, placed, set(invalidated))
    canceled = _ledger(flow_id, moved, placed, out)
    _approvals(flow_id, names)
    if reflections.available():
        rewound.record_replayed(prepared["contents"], operation_id)
        rewound.mark_removed(flow_id, list(placed), operation_id)
    floor = prepared["floor"]
    if floor and not git.db_git.rewind_work_base_sync(
            flow_id, ctx.project_id, floor["after"], floor["before"], result_head=floor["head"], actor=ctx.actor,
            evidence={"operation_id": operation_id, "floor_before": floor["before"]}):
        raise RuntimeError("the recorded work base changed during the rewind")
    return {"canceled": canceled, "attempts": attempts}


def current(flow_id: str, commit_sha: str) -> str:
    """The commit that stands now for one recorded before the Flow's branches were moved."""
    for event in run_store._all(
            sa.select(_v.payload_json).select_from(tables.graph_run_events)
            .join(tables.graph_runs, _r.run_id == _v.run_id)
            .where(_r.group_id == flow_id, _v.event_type == "graph_run_status_changed", _v.cause == OPERATION_CAUSE,
                   _v.reason == "completed").order_by(_v.created_at, _v.run_id, _v.event_seq)):
        try:
            told = json.loads(event["payload_json"])
        except (TypeError, ValueError):
            continue
        for names in (told.get("map"), told.get("placed")):
            if isinstance(names, dict) and names.get(commit_sha):
                commit_sha = names[commit_sha]
                break
    return commit_sha
