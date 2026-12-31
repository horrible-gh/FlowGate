"""An attempt's worktree: where it lives, its owner marker and layout, and the source root a token reads and writes.

Split out of ``workspace.py`` (see its docstring for the whole attempt worktree): the attempt row, its location,
the ref / branch layout and owner marker, its workspace record (``_mode``, ``_event``), the Git locks, the tree
validation, ``source_root`` / ``judged_source`` / ``mutation``, and the reads of whether an ended attempt is
finished (``_finished``, ``_removable``). ``workspace`` re-exports every name here.
"""
from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from pathlib import Path

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.infra.git.locks import manager as locks
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.worktree.branch_names import worktree_branch_name
from flowgate.infra.storage import attempt_dirs
from flowgate.infra.storage.paths import flow_of_branch

# The logger of ``workspace.py``, where this code lived.
log = logging.getLogger("flowgate.flow.graph.run.execution.workspace")

_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c
_ev = tables.graph_run_events.c

EVENT = "graph_attempt_workspace"
# ``graph_run_events.event_type`` admits only the run / node status events (migration 144), so the
# attempt's workspace record is a run status event with the status unchanged, told by its cause.
CAUSE = "attempt_workspace"
# the two attempt layouts, told by the owner marker (``ref`` or ``branch``). A new preparation takes
# ``NEW_LAYOUT``; the branch layout stays for the attempts prepared before (and the tests that rebuild them).
ATTEMPT_REF_PREFIX = "refs/flowgate/attempts/"
REF_LAYOUT, BRANCH_LAYOUT = "ref", "branch"
NEW_LAYOUT = REF_LAYOUT
# an attempt's worktree folder inside its attempt directory (next to its owner marker).
ATTEMPT_TREE = "tree"


def attempt(attempt_id):
    named = sa.null() if attempt_id is None else _a.attempt_id == attempt_id    # ``== None`` would be IS NULL
    return run_store._one(
        sa.select(tables.graph_node_attempts, _r.group_id).select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id).where(named))


def _new_directory(row, project_id, key):
    """Where an attempt not on disk yet goes: ``attempts/<key>`` of its Flow. The Flow folder is that of the Flow
    branch in the Group's Git state; with none, that of the branch a new Flow of this module and number gets."""
    project_name = git._project_name(project_id)
    if not project_name:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="project_name_missing")
    group_id = row["group_id"]
    branch = str((git.db_git.get_state(group_id) or {}).get("branch") or "").strip()
    flow = flow_of_branch(branch) if branch else None
    if flow is None:
        from flowgate.delivery.gate.merge import review_common
        flow = flow_of_branch(worktree_branch_name(project_id, review_common._module_of(group_id), group_id))
    return attempt_dirs.flow_attempts(project_name, *flow) / key


def _safe(directory, key):
    if attempt_dirs.is_legacy(directory):
        return attempt_dirs.legacy_root().resolve() in directory.resolve().parents
    # no link between the Flow's number folder and the attempt may lead elsewhere.
    number = directory.parent.parent
    return not number.is_symlink() and directory.resolve() == number.resolve() / attempt_dirs.ATTEMPTS_DIR / key


def location(row, project_id):
    """(directory, tree, name): ``name`` is the attempt's W key in either layout and the branch of a branch-layout
    attempt only (``attempt_head`` is the ref its commits are on).

    The directory on disk (legacy ``graph_attempts`` or a Flow's ``attempts``), else the one a new preparation makes.
    Two directories for one attempt are refused and both stay."""
    key = merge_target.workspace_key(row["attempt_id"])
    number = str(row["group_id"]).rsplit(".", 1)[-1]
    there = attempt_dirs.found(project_id, number, key)
    if len(there) > 1:
        log.error("attempt %s has more than one directory: %s", row["attempt_id"],
                  ", ".join(str(path) for path in there))
        raise port.GraphSourceError("graph_worktree_unavailable", reason="duplicate_location")
    directory = there[0] if there else _new_directory(row, project_id, key)
    if not _safe(directory, key):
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
            sa.select(_ev.payload_json)
            .where(_ev.run_id == row["run_id"], _ev.event_type == "graph_run_status_changed", _ev.cause == CAUSE)
            .order_by(_ev.event_seq)):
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
