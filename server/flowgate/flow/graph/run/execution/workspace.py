"""Attempt-owned linked worktrees.

Git changes precede journal changes. Git locks are never acquired inside a Flow
guard/transaction and are released before admission or any provider is started.

the attempt starts from its predecessors' results (``_inputs``): a start node from the group branch HEAD
(``run_base``), one predecessor from its ended attempt's ``result_commit``, a Join from those results merged in the
attempt worktree in node_key order (``predecessors``); a predecessor with no attempt commit (a gate) hands its own
input on. Inputs that reach the start without a commit (an approved root, a gate) start from the run's base
(``_run_base``): the commit a valid (not invalidated) ``run_base`` attempt of the current base window recorded, not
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
invalidated one does; the server start removes both (``cleanup_finished``). An active attempt's tree is never removed.
An ended test card attempt done with no merge (integration ``none``, ``_merge_skipped``) is cleaned up
in the same way, through the same check; as an input it hands on its predecessors' results (``_inputs``).

Every removal (``cleanup``, which ``cleanup_ended`` and ``cleanup_finished`` go through) first
proves, under the Git locks, that the attempt's source is kept elsewhere; an attempt it cannot prove that for keeps its
tree and branch and is a run event ``cleanup_preserved`` (``dirty`` / ``unpreserved_commits`` / ``unverifiable`` /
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
files (``uncarried``, read under the Git locks from the kept tree or the user_stop snapshot), its preparation records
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

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.infra.git.locks import manager as locks
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.delivery.gate.merge.branches import catalog as branches
from flowgate.infra.git.worktree.service import _force_rmtree
from flowgate.infra.git.base.slot import _record_attempt
from flowgate.infra.storage.paths import project_dir_name
from flowgate.flow.graph.run.execution import store as ledger, lines

log = logging.getLogger(__name__)
EVENT = "graph_attempt_workspace"
# ``graph_run_events.event_type`` admits only the run / node status events (migration 144), so the
# attempt's workspace record is a run status event with the status unchanged, told by its cause.
CAUSE = "attempt_workspace"
# the two attempt layouts, told by the owner marker (``ref`` or ``branch``). A new preparation takes
# ``NEW_LAYOUT``; the branch layout stays for the attempts prepared before (and the tests that rebuild them).
ATTEMPT_REF_PREFIX = "refs/flowgate/attempts/"
REF_LAYOUT, BRANCH_LAYOUT = "ref", "branch"
NEW_LAYOUT = REF_LAYOUT
# an attempt's worktree folder inside its ``graph_attempts`` directory (next to its owner marker).
ATTEMPT_TREE = "tree"


def attempt(attempt_id):
    return run_store._one(
        "SELECT a.*, r.group_id FROM graph_node_attempts a JOIN graph_runs r ON r.run_id = a.run_id "
        "WHERE a.attempt_id = ?", [attempt_id])


def location(row, project_id):
    """(directory, tree, name): ``name`` is the attempt's W key in either layout and the branch of a branch-layout
    attempt only (``attempt_head`` is the ref its commits are on)."""
    key = merge_target.workspace_key(row["attempt_id"])
    base = git.get_storage_root() / "graph_attempts"
    directory = base / project_dir_name(project_id) / key
    if base.resolve() not in directory.resolve().parents:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="unsafe_path")
    root = directory / ATTEMPT_TREE
    if root.resolve().parent != directory.resolve():
        raise port.GraphSourceError("graph_worktree_unavailable", reason="unsafe_path")
    return directory, root, merge_target.GRAPH_ATTEMPT_BRANCH_PREFIX + key


def _layout(marker):
    return REF_LAYOUT if marker and "ref" in marker else BRANCH_LAYOUT


def _head(marker, name):
    """The ref the attempt's commits are on: the marker's dedicated ref, else the ``graph_attempt_*`` branch."""
    return marker["ref"] if _layout(marker) == REF_LAYOUT else "refs/heads/" + name


def _owner(row, project_id, name, layout):
    owner = {"owner": "graph_node_attempt", "attempt_id": row["attempt_id"],
             "project_id": project_id, "group_id": row["group_id"]}
    if layout == REF_LAYOUT:
        owner["ref"] = ATTEMPT_REF_PREFIX + merge_target.workspace_key(row["attempt_id"])
    else:
        owner["branch"] = name
    return owner


def _marker(row, project_id):
    directory, root, name = location(row, project_id)
    marker = merge_target.read_owner_marker(directory)
    if not marker or any(marker.get(k) != v for k, v in _owner(row, project_id, name, _layout(marker)).items()):
        raise port.GraphSourceError("graph_worktree_unavailable", reason="owner_mismatch")
    return directory, root, name, marker


def attempt_head(row, project_id):
    """the dedicated ref of a ref-layout attempt (its commit moves it), None for a branch-layout one."""
    marker = merge_target.read_owner_marker(location(row, project_id)[0])
    return marker["ref"] if _layout(marker) == REF_LAYOUT and isinstance(marker.get("ref"), str) else None


def _mode(row):
    # The first successful preparation pins document-only mode even if Git is enabled later.
    for event in run_store._all(
        "SELECT payload_json FROM graph_run_events WHERE run_id = ? AND event_type = 'graph_run_status_changed' "
        "AND cause = ? ORDER BY event_seq", [row["run_id"], CAUSE]):
        data = json.loads(event["payload_json"])
        if data.get("attempt_id") == row["attempt_id"]:
            return data
    return None


def _project(row, project_id=None, group_id=None):
    group = db_groups.get_by_id(row["group_id"]) or {}
    actual = group.get("project_id")
    if not actual or (project_id and project_id != actual) or (group_id and group_id != row["group_id"]):
        raise port.GraphSourceError("graph_worktree_unavailable", reason="owner_scope_mismatch")
    return actual


def _event(row, mode, **extra):
    from flowgate.flow.graph.engine.run import events as run_events
    run = run_store.run_by_id(row["run_id"])
    seq = int(run["last_event_seq"]) + 1
    payload = {"kind": EVENT, "flow_id": run["group_id"], "run_id": run["run_id"],
               "revision_no": run.get("revision_no"), "event_seq": seq, "from": run["status"], "to": run["status"],
               "cause": CAUSE, "reason": mode, "attempt_id": row["attempt_id"], "node_key": row["node_key"],
               "mode": mode, **extra}
    run_store.append_event(
        row["run_id"], seq, run_events.RUN_STATUS, payload, node_key=None, from_status=run["status"],
        to_status=run["status"], cause=CAUSE, result_doc_id=None, canvas_state=None, actor_user_id=None,
        reason=mode)


@contextmanager
def _git_locks(row, project_id, branch):
    ctx, held = locks.new_context("req"), []
    try:
        for domain, extra in (("G", {"group_id": row["group_id"]}),
                              ("W", {"target_key": branch}), ("M", {})):
            outcome = locks.acquire(domain, project_id, holder_kind="worktree_provision", ctx=ctx, **extra)
            if not outcome.ok:
                raise port.GraphSourceError("graph_worktree_unavailable", reason="git_busy")
            held.append(outcome.lock_key)
        yield
    finally:
        for key in reversed(held):
            locks.release(ctx, key)


def _common_dir(root):
    result = git._run_git(["rev-parse", "--git-common-dir"], cwd=root)
    if result.returncode:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="repository_missing")
    return (root / result.stdout.strip()).resolve()


def _validate_detached(root, ref, *, moving=False):
    """a ref-layout tree's HEAD is detached (``symbolic-ref -q`` answers 1, not a branch) at the attempt's
    ref or ahead of it on commits of its own (made in the tree before the attempt commit records them, as a branch
    would have followed). ``moving``: the Join is about to reset the tree under the Git locks, so where HEAD stands
    is not judged, only that the ref exists."""
    attached = git._run_git(["symbolic-ref", "-q", "HEAD"], cwd=root)
    if attached.returncode != 1:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="ref_mismatch")
    tip = git._rev_parse(root, ref + "^{commit}")
    if not tip:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="ref_missing")
    if moving:
        return
    head = git._rev_parse(root, "HEAD")
    if not head or (head != tip and git._is_ancestor(root, tip, head) is not True):
        raise port.GraphSourceError("graph_worktree_unavailable", reason="ref_mismatch")


def _validate_tree(root, branch, marker, *, moving=False):
    if not root.is_dir() or not git._worktree_link_ok(root):
        raise port.GraphSourceError("graph_worktree_unavailable", reason="worktree_missing")
    if _layout(marker) == REF_LAYOUT:
        _validate_detached(root, marker["ref"], moving=moving)
    else:
        actual = git._run_git(["symbolic-ref", "--short", "HEAD"], cwd=root)
        if actual.returncode or actual.stdout.strip() != branch:
            raise port.GraphSourceError("graph_worktree_unavailable", reason="branch_mismatch")
    if _common_dir(root) != Path(marker["common_dir"]).resolve():
        raise port.GraphSourceError("graph_worktree_unavailable", reason="repository_mismatch")


def source_root(attempt_id, *, project_id=None, group_id=None, locale="ko", document_ok=False):
    row = attempt(attempt_id)
    if not row or row["status"] != "active":
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale, reason="attempt_not_active")
    project_id = _project(row, project_id, group_id)
    record = _mode(row)
    if record and record["mode"] == "document_only":
        if document_ok:
            return None
        raise port.GraphSourceError("graph_git_required", locale=locale, attempt_id=attempt_id)
    if not record or record["mode"] != "worktree" or not row.get("input_commit"):
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale, reason="not_prepared")
    _directory, root, branch, marker = _marker(row, project_id)
    if marker.get("input_commit") != row["input_commit"]:
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale, reason="input_mismatch")
    _validate_tree(root, branch, marker)
    return root.resolve()


def judged_source(attempt_id, *, project_id=None, group_id=None, locale="ko", ended_only=False):
    """Read only: the source a test run made in the attempt is judged against (``graph_source_hooks.judged_source``).
    An active attempt: its tree (``source_root``). An attempt that ended (not invalidated) has no tree of its own
    any more (``cleanup_ended`` may have removed it, and what it left uncommitted is not its result): the commit it
    left, its ``result_commit`` or, with none, its ``input_commit`` (``source_fingerprint.CommitTree``), read in the
    Group worktree's repository, which holds it. An ended attempt with neither (document-only) or no Group worktree
    raises ``GraphSourceError``. Nothing is written: ``source_root`` / ``mutation`` keep refusing an attempt that is
    not active. ``ended_only``: an attempt that did not end is None (its tree is neither resolved nor checked)."""
    row = attempt(attempt_id)
    if not row or row["status"] != "ended":
        if ended_only:
            return None
        return source_root(attempt_id, project_id=project_id, group_id=group_id, locale=locale)
    project_id = _project(row, project_id, group_id)
    commit = row.get("result_commit") or row.get("input_commit")
    if not commit:
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale, reason="result_missing")
    from flowgate.ai.source import source_fingerprint
    from flowgate.delivery.gate import run_folders
    try:
        repo = source_fingerprint.resolve_worktree(project_id, row["group_id"])
        tmp_root = run_folders.tmp_root(project_id, row["group_id"])
    except (source_fingerprint.SourceFingerprintError, run_folders.NoWorkFolder) as exc:
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale,
                                    reason="repository_missing") from exc
    return source_fingerprint.CommitTree(repo=repo, commit=commit, tmp_root=tmp_root)


@contextmanager
def mutation(attempt_id, *, project_id, group_id):
    from flowgate.flow.graph.run.execution import fencing
    row = attempt(attempt_id)
    if not row:
        raise port.GraphSourceError("graph_worktree_unavailable")
    # a stopping run's or an inactive attempt's source write / remove is refused (409 graph_attempt_inactive)
    # and recorded before the Git lock (its record takes the Flow guard). The write itself runs under the Stop
    # gate's shared hold (taken before the Git lock), judged again once both are held: ``stopping`` cannot commit
    # between that judgement and the write. A refusal there is recorded after both are released.
    fencing.require(attempt_id, "source_mutation")
    project_id = _project(row, project_id, group_id)
    _directory, _root, branch = location(row, project_id)

    @contextmanager
    def w_lock():
        ctx = locks.new_context("req")
        outcome = locks.acquire("W", project_id, target_key=branch, holder_kind="source_mutation", ctx=ctx)
        if not outcome.ok:
            raise port.GraphSourceError("graph_worktree_unavailable", reason="git_busy")
        try:
            yield
        finally:
            locks.release(ctx, outcome.lock_key)

    with fencing.hold(attempt_id, "source_mutation", before=w_lock):
        yield source_root(attempt_id, project_id=project_id, group_id=group_id)


def _prior(run_id, node_key):
    """The node's current attempt once it is done: its last ended one."""
    return run_store._one("SELECT attempt_id, run_id, node_key, result_commit, integrated_commit, integration_status "
                          "FROM graph_node_attempts WHERE run_id = ? AND node_key = ? AND status = 'ended' "
                          "ORDER BY created_at DESC, attempt_id DESC LIMIT 1", [run_id, node_key])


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
    record = definition_store.revision(row["group_id"], int(row["revision_no"])) or {"nodes": [], "edges": []}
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
_BASE_WINDOW_SQL = (
    "SELECT MAX(event_seq) AS seq FROM graph_run_events WHERE run_id = ? "
    "AND event_type = 'graph_run_status_changed' AND to_status = 'running' "
    "AND cause IN ('user_start', 'user_command', 'user_resume') "
    "AND (from_status IS NULL OR from_status NOT IN ('paused', 'stopped'))")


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
    found = run_store._one(_BASE_WINDOW_SQL, [run_id])
    since = int(found["seq"]) if found and found.get("seq") is not None else 0
    if not since:
        return 0, None
    event = run_store._one("SELECT created_at FROM graph_run_events WHERE run_id = ? AND event_seq = ?",
                           [run_id, since])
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
    for other in run_store._all(
            "SELECT attempt_id, created_at FROM graph_node_attempts WHERE run_id = ? AND attempt_id <> ? "
            "AND input_commit IS NULL AND status <> 'invalidated' ORDER BY created_at, attempt_id",
            [row["run_id"], row["attempt_id"]]):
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
            "SELECT payload_json FROM graph_run_events WHERE run_id = ? AND event_type = 'graph_run_status_changed' "
            "AND cause = ? AND reason = 'worktree' AND event_seq > ? ORDER BY event_seq", [row["run_id"], CAUSE, since]):
        try:
            data = json.loads(event["payload_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("input_source") != "run_base" or not data.get("input_commit") \
                or not data.get("attempt_id"):
            continue
        base = run_store._one(
            "SELECT input_commit, created_at FROM graph_node_attempts WHERE attempt_id = ? AND run_id = ? "
            "AND input_source = 'run_base' AND input_commit IS NOT NULL AND status <> 'invalidated'",
            [data["attempt_id"], row["run_id"]])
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
    predecessor is a join card (a card after a done join), so what reached the Flow branch since the join is in its
    input; None otherwise or when the HEAD lacks an input. An explicit retry's basis takes it too
    (``recovery.basis.candidate``).

    A test card on line 1 takes it whatever its predecessors are, its first attempt and every later one alike (a rerun
    after its review rejected the report, a retry): it tests the Flow's code as it is now -- what reached the Flow branch
    after its predecessor ended (a chat's fix included) -- never its predecessor's older result again. It commits
    nothing (integration ``none``), so taking the HEAD adds no merge of its own."""
    from flowgate.flow.graph.model.graph_model import JOIN_NODE_TYPE
    record = definition_store.revision(row["group_id"], int(row["revision_no"])) or {}
    types = {n["node_key"]: n.get("node_type") for n in record.get("nodes") or []}
    preds = {e["source"] for e in record.get("edges") or []
             if e.get("target") == row["node_key"] and e.get("source") in types}
    if not preds or lines.planned(row)[0] > lines.FIRST_LINE:
        return None
    if any(types[p] != JOIN_NODE_TYPE for p in preds) and not _test_node(record, row["node_key"]):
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


# what a failed preparation keeps for its diagnosis (the run event and the log), beyond its reason.
_FAILURE_DETAILS = ("provision_error", "git_stderr")

# an attempt starts from its predecessors' results or the run base
# (``_start``), never from an earlier attempt of its own node, and an attempt's changes are committed only when its
# result is integrated -- so what an earlier (invalidated) attempt of the node left uncommitted is not carried into the
# new one. It is kept (``cleanup``'s preservation check keeps a dirty tree; a user_stop snapshot keeps it under
# ``refs/flowgate/preserved``) and, from now on, told: the new attempt's preparation records those attempts and their
# changed files (``prior_changes_not_carried``) and the card's run read shows the count (``uncarried_wire``). Nothing
# is carried over automatically.
UNCARRIED = "prior_changes_not_carried"
UNCARRIED_PATHS = 20


def _porcelain_paths(text):
    """The paths of ``status --porcelain -z`` entries (a rename / copy names its new path; its old one follows)."""
    items, paths, index = (text or "").split("\0"), [], 0
    while index < len(items):
        entry = items[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC":
            index += 1
    return paths


def _left_over(prior, project_id, group_root):
    """What an earlier attempt of the node left uncommitted, or None (nothing, or no source of it left): its kept tree's
    uncommitted and untracked files, else (the tree removed after a user_stop snapshot) the files its latest snapshot
    changed against the tree's HEAD (``_snapshot_stopped``: snapshot -> index commit -> HEAD). ``changed_files`` None:
    the source is there but could not be read."""
    _directory, root, _name = location(prior, project_id)
    if root.is_dir() and git._worktree_link_ok(root):
        status = git._run_git(["--no-optional-locks", "status", "--porcelain", "-z", "--untracked-files=all"],
                              cwd=root)
        if status.returncode:
            return {"kept": "worktree", "changed_files": None, "paths": []}
        paths = _porcelain_paths(status.stdout)
        return {"kept": "worktree", "changed_files": len(paths), "paths": paths[:UNCARRIED_PATHS]} if paths else None
    listed = git._run_git(["for-each-ref", "--sort=-creatordate", "--count=1", "--format=%(refname)",
                           PRESERVED_REF_PREFIX + merge_target.workspace_key(prior["attempt_id"])], cwd=group_root)
    ref = "" if listed.returncode else listed.stdout.strip()
    if not ref:
        return None
    diff = git._run_git(["diff", "--name-only", "-z", ref + "^1^1", ref], cwd=group_root)
    if diff.returncode:
        return {"kept": "preserved_ref", "ref": ref, "changed_files": None, "paths": []}
    paths = [path for path in diff.stdout.split("\0") if path]
    return {"kept": "preserved_ref", "ref": ref, "changed_files": len(paths),
            "paths": paths[:UNCARRIED_PATHS]} if paths else None


def _uncarried(row, project_id, group_root):
    """v02gui.0015 T2, under the Git locks (G: no cleanup removes an earlier tree meanwhile), when the owner marker is
    made: the node's earlier invalidated attempts of the run whose uncommitted changes the new attempt does not take,
    oldest first -- ``[{attempt_id, invalidated_reason, kept, changed_files, paths, (ref)}]``. A notice only: a failed
    read is told as unknown (``changed_files`` None) and never stops the preparation."""
    found = []
    for prior in run_store._all(
            "SELECT a.*, r.group_id FROM graph_node_attempts a JOIN graph_runs r ON r.run_id = a.run_id "
            "WHERE a.run_id = ? AND a.node_key = ? AND a.attempt_id <> ? AND a.status = 'invalidated' "
            "ORDER BY a.created_at, a.attempt_id", [row["run_id"], row["node_key"], row["attempt_id"]]):
        try:
            left = _left_over(prior, project_id, group_root)
        except Exception:  # noqa: BLE001 — the notice only; the preparation goes on
            log.warning("earlier attempt %s of %s not read for uncarried changes", prior["attempt_id"],
                        row["attempt_id"], exc_info=True)
            left = {"kept": "unknown", "changed_files": None, "paths": []}
        if left:
            found.append({"attempt_id": prior["attempt_id"], "invalidated_reason": prior.get("invalidated_reason"),
                          **left})
    return found


def uncarried_wire(run_id, attempt_id):
    """``{"uncarried_changes": {"attempts", "files", "unknown"}}`` -- the earlier attempts of the node
    whose uncommitted changes the attempt did not take (its ``prior_changes_not_carried`` record), their changed files
    and whether a count could not be read; null when there are none. A failed read tells none; the run read goes on."""
    if not run_id or not attempt_id:
        return {"uncarried_changes": None}
    try:
        for event in run_store._all(
                "SELECT payload_json FROM graph_run_events WHERE run_id = ? AND event_type = 'graph_run_status_changed' "
                "AND cause = ? AND reason = ? ORDER BY event_seq DESC", [run_id, CAUSE, UNCARRIED]):
            data = json.loads(event["payload_json"] or "{}")
            if not isinstance(data, dict) or data.get("attempt_id") != attempt_id:
                continue
            prior = [p for p in data.get("prior_attempts") or [] if isinstance(p, dict)]
            if not prior:
                break
            return {"uncarried_changes": {
                "attempts": len(prior),
                "files": sum(int(p["changed_files"]) for p in prior if isinstance(p.get("changed_files"), int)),
                "unknown": any(not isinstance(p.get("changed_files"), int) for p in prior)}}
    except Exception:  # noqa: BLE001 — the run read goes on
        log.warning("uncarried changes read failed run=%s attempt=%s", run_id, attempt_id, exc_info=True)
    return {"uncarried_changes": None}


def _git_error(proc):
    """a failed Git command's stderr (credentials scrubbed, bounded) for the failure's details."""
    from flowgate.infra.git.credentials import _scrub
    text = _scrub(((getattr(proc, "stderr", "") or "").strip()))[:500]
    return {"git_stderr": text} if text else {}


def _materialize(row, project_id):
    directory, root, branch = location(row, project_id)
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
            "UPDATE graph_node_attempts SET status = 'invalidated', active_node_key = NULL, "
            "invalidated_reason = 'worktree_failed', ended_at = ? WHERE attempt_id = ? AND status = 'active'",
            [ledger.now(), row["attempt_id"]])
        from flowgate.ai.invoke import service as ai_invoke_service
        for token in run_store._all("SELECT token_id FROM graph_run_token_map WHERE attempt_id = ?", [row["attempt_id"]]):
            ai_invoke_service._reclaim_orphan_lease_token(token, "worktree_failed")
        node = next((n for n in run_store.node_runs(row["run_id"]) if n["node_key"] == node_attempt["node_key"]), None)
        run_store._affected(
            "UPDATE graph_node_runs SET status = 'pending', result_doc_id = NULL, opened_at = NULL, "
            "finished_at = NULL, dispatch_token_issued = NULL, dispatch_issued_to = NULL, "
            "dispatch_mention_id = NULL, dispatch_error_code = NULL, stage = NULL, "
            "instruction_doc_id = NULL, result_event_floor = NULL, updated_at = ? "
            "WHERE run_id = ? AND node_key = ? AND status <> 'done'",
            [ledger.now(), row["run_id"], node_attempt["node_key"]])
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
    run_store._affected("UPDATE graph_node_attempts SET input_commit = ?, input_source = ?, "
                        "input_attempt_ids = ? WHERE attempt_id = ? AND status = 'active'",
                        [sha, record["input_source"], json.dumps(record["input_attempt_ids"]),
                         row["attempt_id"]])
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
        details = getattr(exc, "details", None)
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


def _integrated(row):
    return bool(row) and row["status"] == "ended" and row.get("integration_status") == "integrated"


def _test_node(record, node_key):
    """``node_key`` is a test card (TS, ``slots.is_test_card``) in the revision ``record``."""
    from flowgate.flow.card.documents import slots
    node = next((n for n in (record or {}).get("nodes") or () if n.get("node_key") == node_key), None) or {}
    return slots.is_test_card(node.get("node_type"), node.get("doc_type"))


def test_card_attempt(row):
    """The attempt is a test card's in its run's revision: it has no code result to merge."""
    if not row or row.get("revision_no") is None:
        return False
    return _test_node(definition_store.revision(row["group_id"], int(row["revision_no"])), row["node_key"])


def _merge_skipped(row):
    """An ended test card attempt done with no merge (its integration ``none``): its tree is finished with
    as an integrated one's is."""
    return bool(row) and row["status"] == "ended" and (row.get("integration_status") or "none") == "none" \
        and test_card_attempt(row)


def _finished(row):
    """An ended attempt whose tree is no longer needed: integrated, or a test card's done with no merge."""
    return _integrated(row) or _merge_skipped(row)


def _removable(row):
    return bool(row) and (row["status"] == "invalidated" or _finished(row))


PRESERVED = "cleanup_preserved"
PRESERVED_REF_PREFIX = "refs/flowgate/preserved/"


class _Preserved(Exception):
    """The attempt's tree and branch stay, told by ``reason`` -- ``dirty`` (an uncommitted or
    untracked change), ``unpreserved_commits`` (a commit no other lasting ref reaches), ``executing`` (a requested /
    running execution) or ``unverifiable`` (the check could not be made: a Git error, a broken worktree link, an
    owner mismatch)."""

    def __init__(self, reason, detail):
        super().__init__(reason, detail)
        self.reason, self.detail = reason, detail


def _unverifiable(exc):
    details = getattr(exc, "details", None)
    return _Preserved("unverifiable", (details.get("reason") if isinstance(details, dict) else None)
                      or type(exc).__name__)


def _tip(repo, head):
    """Under the Git locks: the commit ``head`` (the attempt's branch or ref) points at, "" when it is absent."""
    listed = git._run_git(["for-each-ref", "--format=%(objectname)", head], cwd=repo)
    if listed.returncode:
        raise _Preserved("unverifiable", "branch_unreadable")
    return listed.stdout.strip()


def _unkept_commit(repo, tips):
    """Under the Git locks: whether the attempt's tips hold a commit no lasting ref reaches. Every ref counts
    (group / user branches, tags, remotes, FlowGate's own refs) except the ``graph_attempt_*`` branches and, the earlier implementation, the
    ``refs/flowgate/attempts/*`` refs, which go with their attempts; HEADs are not counted (a branch-layout tree's HEAD
    is its own branch; a ref-layout tree's detached HEAD is passed in ``tips``)."""
    tips = [tip for tip in dict.fromkeys(tips) if tip]
    if not tips:
        return False
    result = git._run_git(["rev-list", "--max-count=1", *tips, "--not",
                           "--exclude=refs/heads/" + merge_target.GRAPH_ATTEMPT_BRANCH_PREFIX + "*",
                           "--exclude=" + ATTEMPT_REF_PREFIX + "*", "--glob=refs/*"],
                          cwd=repo)
    if result.returncode:
        raise _Preserved("unverifiable", "rev_list_failed")
    return bool(result.stdout.strip())


def _snapshot_stopped(row, root, repo, tips):
    """keep HEAD, the index and non-ignored working files without changing any of them.

    Called only for user_stop, after ownership and process checks, under G/W/M. A private index and
    commit-tree avoid hooks, signing and mutations of the real index/HEAD. Content-addressed refs never
    overwrite an earlier backup. Unmerged indexes and submodules fail closed (their files need more than
    a superproject commit). A failed check leaves the original workspace for a later cleanup.
    """
    from flowgate.delivery.gate import run_folders

    def checked(args, *, env=None):
        result = git._run_git(args, cwd=root, extra_env=env)
        if result.returncode:
            raise _Preserved("unverifiable", "stop_snapshot_" + args[0])
        return result.stdout.strip()

    def commit(tree, parents, message):
        args = ["-c", "user.name=FlowGate", "-c", "user.email=flowgate@localhost",
                "commit-tree", tree]
        for parent in dict.fromkeys(p for p in parents if p):
            args.extend(["-p", parent])
        return checked([*args, "-m", message])

    own_head = checked(["rev-parse", "HEAD^{commit}"])
    index_tree = checked(["write-tree"])
    indexed = commit(index_tree, [own_head, *tips], "Preserve stopped attempt index " + row["attempt_id"])
    with run_folders.temporary(_project(row), row["group_id"], "stopped") as scratch:
        env = {"GIT_INDEX_FILE": str(scratch / "index")}
        checked(["read-tree", index_tree], env=env)
        checked(["add", "--all", "--", "."], env=env)
        if any(line.startswith("160000 ") for line in checked(["ls-files", "--stage"], env=env).splitlines()):
            raise _Preserved("unverifiable", "stop_snapshot_submodule")
        tree = checked(["write-tree"], env=env)
        snapshot = commit(tree, [indexed], "Preserve stopped attempt files " + row["attempt_id"])
        ref = PRESERVED_REF_PREFIX + merge_target.workspace_key(row["attempt_id"]) + "/" + snapshot
        checked(["update-ref", ref, snapshot])
        if git._rev_parse(repo, ref + "^{tree}") != tree:
            raise _Preserved("unverifiable", "stop_snapshot_verify")
        # Check again before removal; an unexpected writer must not lose a change made during the snapshot.
        checked(["add", "--all", "--", "."], env=env)
        if (checked(["write-tree"], env=env) != tree or checked(["write-tree"]) != index_tree
                or checked(["rev-parse", "HEAD^{commit}"]) != own_head):
            raise _Preserved("unverifiable", "stop_snapshot_changed")
    return ref


def _kept_elsewhere(row, project_id, *, snapshot_stop=False):
    """Under the Git locks, before anything is removed: the owner marker, repository, registration
    and branch still match (else ``unverifiable``); the tree has no uncommitted or untracked change (``status
    --porcelain --untracked-files=all`` prints nothing; ignored files are not judged and go with the tree) and the
    branch no commit only it holds. a ref-layout attempt the same way -- its registered tree detached (no branch),
    its ref and its tree's HEAD the tips judged. Returns what the removal needs; raises ``_Preserved`` otherwise."""
    try:
        directory, root, branch, marker = _marker(row, project_id)
        detached = _layout(marker) == REF_LAYOUT
        repo = Path(marker["repository"])
        # A stale owner marker can name a removed worktree or a path now occupied by a file.
        # Keep the attempt without starting Git with an invalid working directory.
        if not repo.is_dir():
            raise _Preserved("unverifiable", "repository_missing" if not repo.exists()
                             else "repository_not_directory")
        if _common_dir(repo) != Path(marker["common_dir"]).resolve():
            raise _Preserved("unverifiable", "repository_mismatch")
        registered = branches._registered_worktrees_for_delete(repo)
        if registered is None:
            raise _Preserved("unverifiable", "worktree_list_failed")
        owned = [entry for entry in registered if Path(entry["path"]).resolve() == root.resolve()]
        if any(entry["branch"] != (None if detached else branch) for entry in owned):
            raise _Preserved("unverifiable", "ref_mismatch" if detached else "branch_mismatch")
        head, own_head = _head(marker, branch), None
        dirty = False
        if owned:
            _validate_tree(root, branch, marker)
            status = git._run_git(["--no-optional-locks", "status", "--porcelain", "--untracked-files=all"],
                                  cwd=root)
            if status.returncode:
                raise _Preserved("unverifiable", "status_failed")
            dirty = bool(status.stdout.strip())
            if dirty and not snapshot_stop:
                raise _Preserved("dirty", "status")
            if detached:
                own_head = git._rev_parse(root, "HEAD")
                if not own_head:
                    raise _Preserved("unverifiable", "head_unreadable")
        elif root.exists() and (git._worktree_link_ok(root) or any(root.iterdir())):
            # A tree Git no longer lists (a lost link, an interrupted add): what it holds cannot be told.
            raise _Preserved("unverifiable", "worktree_unregistered")
        tip = _tip(repo, head)
        unkept = _unkept_commit(repo, [tip, own_head])
        if snapshot_stop and (dirty or unkept) and owned:
            _snapshot_stopped(row, root, repo, [tip, own_head])
            unkept = _unkept_commit(repo, [tip, own_head])
        if unkept:
            raise _Preserved("unpreserved_commits", "rev_list")
        return directory, root, branch, repo, owned, head, tip
    except port.GraphSourceError as exc:
        raise _unverifiable(exc) from None


def _note_preserved(row, kept):
    """Outside the Git locks: an attempt kept by the source-preservation check is a run event ``cleanup_preserved`` with its reason. Only the
    same check again (the next cleanup call, the next server start) removes it."""
    log.warning("Graph attempt workspace preserved: %s reason=%s detail=%s", row["attempt_id"], kept.reason,
                kept.detail)

    def note():
        current = attempt(row["attempt_id"])
        if _removable(current):
            _event(current, PRESERVED, reason=kept.reason, detail=kept.detail)
    try:
        with_flow_guard(row["group_id"], note)
    except Exception:  # noqa: BLE001 — the record only
        log.exception("Graph attempt workspace preservation not recorded: %s", row["attempt_id"])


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
            if run_store._one("SELECT exec_id FROM graph_attempt_runs WHERE attempt_id = ? "
                              "AND status IN ('requested', 'running')", [attempt_id]):
                raise _Preserved("executing", "execution_active")
            directory, root, branch, repo, owned, head, tip = _kept_elsewhere(
                current, project_id, snapshot_stop=current["status"] == "invalidated"
                and current.get("invalidated_reason") == "user_stop")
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
            return "removed" if merge_target._remove_workspace(directory, repo, tree=root) else None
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
    tree is never removed. Remove them only once their source is kept elsewhere -- no uncommitted or
    untracked change, no commit only the attempt branch holds, no requested / running execution, the owner marker,
    repository, registered worktree and branch matching, all judged under the Git locks. Anything else keeps the tree
    and branch (False) and records ``cleanup_preserved``. user_stop-invalidated attempts alone
    may automatically snapshot their source under refs/flowgate/preserved before removal; a failed snapshot
    keeps the original tree. Other invalidation and integrated cleanup retain the original source-preservation rule."""
    return _cleanup(attempt_id) == "removed"


def cleanup_for_stop(attempt_id):
    """Stop waits for processes, not resource disposal. Failed snapshots keep their originals.

    Only user_stop-invalidated attempts qualify; a requested/running execution still blocks Stop.
    Startup cleanup can retry retained workspaces, independently of the next run's fresh attempts.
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
    for row in run_store._all("SELECT attempt_id FROM graph_node_attempts WHERE status = 'invalidated'", []):
        cleanup(row["attempt_id"])


def cleanup_ended(attempt_id):
    """outside every Flow guard, DB transaction and Git lock: an ended attempt whose integration ended (merged,
    or no source change) loses its worktree and branch — its result commit stays a parent on the group branch. A
    failure is a run event (``cleanup_failed``); the node keeps its state and the server start tries again.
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
        if _finished(current):
            _event(current, "cleanup_failed")
    try:
        with_flow_guard(row["group_id"], note)
    except Exception:  # noqa: BLE001 — the record only
        log.exception("Graph attempt workspace cleanup failure not recorded: %s", attempt_id)
    return False


def cleanup_finished():
    """server start, outside every guard: each attempt tree whose owner marker names an attempt that is
    invalidated or ended with its integration done goes through ``cleanup`` (removed only when its source is
    kept elsewhere, else kept and recorded ``cleanup_preserved`` again). An active attempt's tree is left as it is.
    An ended test card attempt done with no merge goes the same way (``_finished``)."""
    base = git.get_storage_root() / "graph_attempts"
    if not base.is_dir():
        return
    for directory in sorted(d for project in base.iterdir() if project.is_dir()
                            for d in project.iterdir() if d.is_dir()):
        try:
            marker = merge_target.read_owner_marker(directory)
            if not marker or marker.get("owner") != "graph_node_attempt" or not marker.get("attempt_id"):
                continue
            row = attempt(marker["attempt_id"])
            if row and row["status"] == "invalidated":
                cleanup(row["attempt_id"])
            elif _finished(row):
                cleanup_ended(row["attempt_id"])
        except Exception:  # noqa: BLE001 — the next start tries again
            log.exception("Graph attempt workspace start-up cleanup failed: %s", directory)
