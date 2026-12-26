"""An attempt's input: its predecessors' results, the run's base window and the Join of several results.

Split out of ``workspace.py`` (see its docstring for the input and the base window): the predecessors an attempt
takes (``_inputs``), the base of the run's current window (``_run_base``, ``_pinned_base``), the start commit of
an attempt (``_start``, ``_after_join``) and the Join merge in its worktree (``_join``). ``workspace`` re-exports
every name here.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.line_model import MERGING_TYPES
from flowgate.flow.graph.ports import card_document_ports as document_write_ports
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.delivery.gate.merge.branches import catalog as branches
from flowgate.flow.graph.run.execution import store as ledger, lines
from flowgate.flow.graph.run.execution.workspace_tree import (
    CAUSE, REF_LAYOUT, _layout, _mode, _project, _test_node, location,
)

_a = tables.graph_node_attempts.c
_ev = tables.graph_run_events.c


def _prior(run_id, node_key):
    """The node's current attempt once it is done: its last ended one."""
    return run_store._one(
        sa.select(_a.attempt_id, _a.run_id, _a.node_key, _a.result_commit, _a.integrated_commit,
                  _a.integration_status)
        .where(_a.run_id == run_id, _a.node_key == node_key, _a.status == "ended")
        .order_by(_a.created_at.desc(), _a.attempt_id.desc()).limit(1))


def _line_input(prior):
    """The commit a join takes from a predecessor that worked on a line of its own (N >= 2): the merge commit
    that put its result on that line branch (``integrated_commit``), so the join holds the line branch as it was then
    and merging the join closes the line; its ``result_commit`` otherwise (line 1, a record without line information, no merge)."""
    if prior.get("integration_status") != "integrated" or not prior.get("integrated_commit"):
        return prior["result_commit"]
    number, _branch = lines.recorded(_mode(prior))
    return prior["integrated_commit"] if number > lines.FIRST_LINE else prior["result_commit"]


def _inputs(row):
    """``[(node_key, attempt_id, result_commit)]`` the attempt starts from, in node_key order, one per
    predecessor attempt (two may share a commit; each is recorded): each predecessor's ended attempt with a result
    commit; a predecessor with none (a gate, a document-only or never prepared attempt) hands on its own
    predecessors' results. [] -> the run base (``_run_base``)."""
    record = definition_store.run_revision(row["group_id"], int(row["revision_no"])) or {"nodes": [], "edges": []}
    keys = {n["node_key"] for n in record["nodes"]}
    preds = {}
    for e in record["edges"]:
        if e["source"] in keys and e["target"] in keys:
            preds.setdefault(e["target"], set()).add(e["source"])
    found, seen = [], set()

    def follow(key):
        for pred in sorted(preds.get(key, ())):
            if pred in seen:
                continue
            seen.add(pred)
            prior = _prior(row["run_id"], pred)
            # A test card done with no merge hands on its predecessors' results, never a result commit an
            # earlier merge wait made (it is in no branch)
            if prior and prior.get("result_commit") and not (
                    (prior.get("integration_status") or "none") == "none" and _test_node(record, pred)):
                found.append((pred, prior["attempt_id"], prior["result_commit"], prior))
            else:
                follow(pred)
    follow(row["node_key"])
    if len(found) >= 2:
        # A join (two or more inputs) takes a line's predecessor as that line branch held it (``_line_input``)
        return sorted(((key, attempt_id, _line_input(prior)) for key, attempt_id, _sha, prior in found),
                      key=lambda i: i[0])
    return sorted(((key, attempt_id, sha) for key, attempt_id, sha, _prior_row in found), key=lambda i: i[0])


# the run status events that open a new base window -- a person's command that moves
# the run to ``running`` from a new run (no ``from_status``) or from idle. Deliberately not
# ``command_result._is_command_start``: a re-command of a paused run and an idle -> idle acknowledge cut the command
# window but keep the base (the cards still open of a paused command, and none opened by an acknowledge).
# an automatic wake -- ``work_resumed`` (an approval, a gate publish, a question
# answered) or an automatic settle (``run_idle`` to ``running``) -- opens no window either. A card such a wake opens on
# a run that waited idle (``waiting_confirm`` ...) since a person's command takes that command's base even if the group
# HEAD moved meanwhile; a newer base needs a person's command. Do not widen the causes below.
_WINDOW_START = (
    _ev.event_type == "graph_run_status_changed", _ev.to_status == "running",
    _ev.cause.in_(["user_start", "user_command", "user_resume"]),
    sa.or_(_ev.from_status.is_(None), _ev.from_status.not_in(["paused", "stopped"])))


def _utc(value):
    """a stored timestamp (``+00:00`` or ``Z``) as a UTC instant, compared as such and never as text;
    None when it cannot be read (no value, no zone, not ISO 8601)."""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        text = text[:-1] + "+00:00" if text[-1:] in ("Z", "z") else text
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    return moment.astimezone(timezone.utc) if moment.tzinfo is not None else None


def _base_window(run_id):
    """``(since, since_at)`` -- the event_seq of the run's last base window start and that event's
    ``created_at``; ``(0, None)`` for a run with none (before migration 151, a bare harness): the whole run."""
    found = run_store._one(
        sa.select(sa.func.max(_ev.event_seq).label("seq")).where(_ev.run_id == run_id, *_WINDOW_START))
    since = int(found["seq"]) if found and found.get("seq") is not None else 0
    if not since:
        return 0, None
    event = run_store._one(sa.select(_ev.created_at).where(_ev.run_id == run_id, _ev.event_seq == since))
    return since, (event or {}).get("created_at")


def _in_window(data, attempt_row, since, since_at):
    """whether a ``run_base`` workspace event's attempt belongs to the current window. A
    tagged event by its ``base_since`` (the window its marker pinned the base in, kept by a recovery); an untagged one
    (a marker made before the tag) never by its event_seq, only in a run with no window or when its attempt was
    created at or after the window start. Anything unreadable is not in it: the card then starts from the group HEAD."""
    tag = data.get("base_since")
    if tag is not None:  # 0 is a window (a run with no command start), so never a falsy test
        try:
            return int(tag) == since
        except (TypeError, ValueError):
            return False
    if since == 0:
        return True
    created, start = _utc(attempt_row.get("created_at")), _utc(since_at)
    return created is not None and start is not None and created >= start


def _pinned_base(row, project_id, since, since_at):
    """v02gui.0025 (NR,, F1), under the Git locks: the base a valid (not invalidated) ``run_base``
    attempt of the run pinned in its owner marker in the current window but has not recorded yet (``input_commit``
    still NULL: its workspace event is written by ``record_ready`` only once the Git locks are released). Without it a
    start card prepared in that gap read the group HEAD of its own moment, so one window had two bases. The marker
    belongs to the window by its ``base_since`` as an event does (``_in_window``); the first by ``created_at``,
    ``attempt_id``. None when there is none."""
    # ``!= None`` would be IS NOT NULL: without an id no attempt is another one.
    another = sa.null() if row["attempt_id"] is None else _a.attempt_id != row["attempt_id"]
    for other in run_store._all(
            sa.select(_a.attempt_id, _a.created_at)
            .where(_a.run_id == row["run_id"], another, _a.input_commit.is_(None), _a.status != "invalidated")
            .order_by(_a.created_at, _a.attempt_id)):
        try:
            marker = merge_target.read_owner_marker(location({**row, "attempt_id": other["attempt_id"]},
                                                             project_id)[0])
        except (port.GraphSourceError, OSError, ValueError):
            continue
        if not isinstance(marker, dict) or marker.get("attempt_id") != other["attempt_id"] \
                or marker.get("input_source") != "run_base" or not marker.get("input_commit"):
            continue
        if _in_window(marker, other, since, since_at):
            return marker["input_commit"]
    return None


def _run_base(row, group_root, project_id=None):
    """under the Git locks: ``(sha, since)`` -- the run's base for an attempt with no input commit, and the base
    window it belongs to (``since``, pinned in the marker as ``base_since``). the
    commit a valid (not invalidated) ``run_base`` attempt recorded first in the window that follows the run's last
    command start (``_base_window``); an attempt done meanwhile in the window and integrated (under the same root) is
    so not in the input of the window's later start cards. With none recorded yet, the commit such an
    attempt already pinned in its owner marker (``_pinned_base``), so the window's start cards share one base whatever
    the order and timing of their preparations. With no such attempt -- the window's first card, a new command on an
    idle run, only invalidated ones left -- the group branch HEAD: a result of the window is integrated only after an
    attempt that started from its base pinned it. ``since`` is read before the HEAD, so a HEAD read once a new command
    committed is never tagged with the window before it (the two reads are outside the Flow guard and not atomic; the
    worst case leaves the attempt out of the newer window). Only a person's command opens a window: an automatic wake
    (``work_resumed``: an approval, a gate publish, a question answered) or an automatic settle keeps it (Q #622)."""
    since, since_at = _base_window(row["run_id"])
    sha = None
    for event in run_store._all(
            sa.select(_ev.payload_json)
            .where(_ev.run_id == row["run_id"], _ev.event_type == "graph_run_status_changed", _ev.cause == CAUSE,
                   _ev.reason == "worktree", _ev.event_seq > since)
            .order_by(_ev.event_seq)):
        try:
            data = json.loads(event["payload_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("input_source") != "run_base" or not data.get("input_commit") \
                or not data.get("attempt_id"):
            continue
        base = run_store._one(
            sa.select(_a.input_commit, _a.created_at)
            .where(_a.attempt_id == data["attempt_id"], _a.run_id == row["run_id"], _a.input_source == "run_base",
                   _a.input_commit.is_not(None), _a.status != "invalidated"))
        if base and _in_window(data, base, since, since_at):
            sha = base["input_commit"]
            break
    if sha is None:
        sha = _pinned_base(row, project_id or _project(row), since, since_at)
    if sha is None:
        sha = git._rev_parse(group_root, "HEAD^{commit}")
    if not sha or git._rev_parse(group_root, sha + "^{commit}") != sha:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="input_missing")
    return sha, since


def _after_join(row, inputs, group_root, head=None):
    """the Flow branch HEAD (``head``, else read in ``group_root``) for a card on line 1 whose every
    predecessor is a join card or a subflow's end card (a card after a done join), so what reached the Flow branch since
    the join is in its input; None otherwise or when the HEAD lacks an input. An explicit retry's basis takes it too
    (``recovery.basis.candidate``). A subflow's start card is seen through (``subflow.before``).

    A test card on line 1 takes it whatever its predecessors are, its first attempt and every later one alike (a rerun
    after its review rejected the report, a retry): it tests the Flow's code as it is now -- what reached the Flow branch
    after its predecessor ended (a chat's fix included) -- never its predecessor's older result again. It commits
    nothing (integration ``none``), so taking the HEAD adds no merge of its own."""
    record = definition_store.run_revision(row["group_id"], int(row["revision_no"])) or {}
    types = {n["node_key"]: n.get("node_type") for n in record.get("nodes") or []}
    incoming: dict = {}
    for e in record.get("edges") or []:
        if e.get("source") in types and e.get("target") in types:
            incoming.setdefault(e["target"], []).append(e["source"])
    preds = subflow.before(row["node_key"], types, incoming)
    if not preds or lines.planned(row)[0] > lines.FIRST_LINE:
        return None
    if any(types[p] not in MERGING_TYPES for p in preds) and not _test_node(record, row["node_key"]):
        return None
    head = head or git._rev_parse(group_root, "HEAD^{commit}")
    if not head or any(git._is_ancestor(group_root, sha, head) is not True for _key, _attempt_id, sha in inputs):
        return None
    return head


def _start(row, group_root, project_id=None):
    """The marker's input half, under the Git locks: ``input_commit`` (the worktree's first commit), its source, the
    attempts in it, and the Join's other heads still to merge (``join_inputs``); a ``run_base`` one also its base
    window (``base_since``), pinned with the base so a recovery keeps both."""
    inputs = _inputs(row)
    if not inputs:
        sha, since = _run_base(row, group_root, project_id)
        return {"input_commit": sha, "input_source": "run_base", "input_attempt_ids": [], "base_since": since}
    # Predecessors sharing a result commit are all recorded; the merge takes the commit once.
    shas = list(dict.fromkeys(sha for _key, _attempt_id, sha in inputs))
    if any(git._rev_parse(group_root, sha + "^{commit}") != sha for sha in shas):
        raise port.GraphSourceError("graph_worktree_unavailable", reason="input_missing")
    head = _after_join(row, inputs, group_root)
    if head:
        return {"input_commit": head, "input_source": "predecessors",
                "input_attempt_ids": [attempt_id for _key, attempt_id, _sha in inputs]}
    # A result another input already holds adds nothing to the merge.
    heads = [sha for sha in shas if not any(other != sha and git._is_ancestor(group_root, sha, other)
                                            for other in shas)]
    return {"input_commit": heads[0], "input_source": "predecessors",
            "input_attempt_ids": [attempt_id for _key, attempt_id, _sha in inputs], "join_inputs": heads[1:]}


def _write_marker(directory, marker):
    with document_write_ports.write_paths([directory / merge_target.OWNER_MARKER, directory / (merge_target.OWNER_MARKER + ".tmp")]):
        temp = directory / (merge_target.OWNER_MARKER + ".tmp")
        document_write_ports.write_gate("paths", [temp], lambda: temp.write_text(json.dumps(marker, ensure_ascii=False), encoding="utf-8"))
        document_write_ports.write_gate("paths", [temp,directory / merge_target.OWNER_MARKER], lambda: os.replace(temp, directory / merge_target.OWNER_MARKER))


def _join(row, directory, root, branch, marker, group_root):
    """under the Git locks: the Join's other heads merged one by one in the attempt worktree (an interrupted
    join starts again from ``input_commit``). A conflict aborts the merge and the attempt starts from the group
    branch HEAD (every predecessor is done, so it holds them all): ``integration_head``. The marker then records the
    final input and loses ``join_inputs``."""
    def run(args, reason):
        if git._run_git(args, cwd=root).returncode:
            raise port.GraphSourceError("graph_worktree_unavailable", reason=reason)

    def reset(sha):
        if git._rev_parse(root, "MERGE_HEAD") is not None and git._abort_merge(root).returncode:
            raise port.GraphSourceError("graph_worktree_unavailable", reason="join_abort_failed")
        run(["reset", "--hard", sha], "join_reset_failed")
        if git._rev_parse(root, "HEAD") != sha or git._rev_parse(root, "MERGE_HEAD") is not None:
            raise port.GraphSourceError("graph_worktree_unavailable", reason="join_reset_failed")

    reset(marker["input_commit"])
    final = {"input_commit": None}
    into = marker["ref"] if _layout(marker) == REF_LAYOUT else branch
    for sha in marker["join_inputs"]:
        message = (f"Merge join input {sha} into {into}\n\n"
                   f"FlowGate-Attempt: {row['attempt_id']}\nFlowGate-Join-Input: {sha}")
        files = branches.merge_no_ff(root, sha, message, sha, into)
        if files:
            # The join card's own line branch when it has one, else the group branch HEAD (as before)
            head = lines.join_fallback(marker.get("line"), group_root)
            if not head:
                raise port.GraphSourceError("graph_worktree_unavailable", reason="input_missing")
            reset(head)
            final = {"input_commit": head, "input_source": "integration_head",
                     "join_conflict": {"conflict_commit": sha, "files": files[:50], "join_inputs":
                                       [marker["input_commit"], *marker["join_inputs"]]}}
            break
    if final["input_commit"] is None:
        final["input_commit"] = git._rev_parse(root, "HEAD")
        if not final["input_commit"]:
            raise port.GraphSourceError("graph_worktree_unavailable", reason="input_missing")
    if _layout(marker) == REF_LAYOUT:
        # the ref follows the reset / merges as the branch did (before the marker, so a retry starts over).
        run(["update-ref", "-m", "flowgate: attempt join input", marker["ref"], final["input_commit"]],
            "join_ref_update_failed")
    marker = {**{k: v for k, v in marker.items() if k != "join_inputs"}, **final}
    _write_marker(directory, marker)
    return marker
