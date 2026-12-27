"""What an attempt's worktree keeps: the earlier attempts' uncommitted changes and the source-preservation check.

Split out of ``workspace.py`` (see its docstring for the removal and the uncarried changes): the changed files an
earlier attempt of the node left (``_uncarried``, ``uncarried_wire``) and the proof, under the Git locks, that an
attempt's source is kept elsewhere before its tree goes (``_kept_elsewhere``, ``_note_preserved``). ``workspace``
re-exports every name here.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.infra import log_counts
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.delivery.gate.merge.branches import catalog as branches
from flowgate.flow.graph.run.execution.workspace_tree import (
    ATTEMPT_REF_PREFIX, CAUSE, REF_LAYOUT, _common_dir, _event, _head, _layout, _marker, _project, _removable,
    _validate_tree, attempt, location,
)

# The logger of ``workspace.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.flow.graph.run.execution.workspace")

_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c
_ev = tables.graph_run_events.c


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
    # ``!= None`` would be IS NOT NULL: without an id no attempt is another one.
    another = sa.null() if row["attempt_id"] is None else _a.attempt_id != row["attempt_id"]
    for prior in run_store._all(
            sa.select(tables.graph_node_attempts, _r.group_id).select_from(tables.graph_node_attempts)
            .join(tables.graph_runs, _r.run_id == _a.run_id)
            .where(_a.run_id == row["run_id"], _a.node_key == row["node_key"], another, _a.status == "invalidated")
            .order_by(_a.created_at, _a.attempt_id)):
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
                sa.select(_ev.payload_json)
                .where(_ev.run_id == run_id, _ev.event_type == "graph_run_status_changed", _ev.cause == CAUSE,
                       _ev.reason == UNCARRIED)
                .order_by(_ev.event_seq.desc())):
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


PRESERVED = "cleanup_preserved"
PRESERVED_REF_PREFIX = "refs/flowgate/preserved/"
# What a clean-up of every ended attempt logs as a number per reason; any other reason is a fault, logged per attempt.
_ROUTINE = {("dirty", "status"), ("unpreserved_commits", "rev_list"), ("executing", "execution_active"),
            ("unverifiable", "repository_missing")}


class _Preserved(Exception):
    """The attempt's tree and branch stay, told by ``reason`` -- ``dirty`` (an uncommitted or
    untracked change), ``unpreserved_commits`` (a commit no other lasting ref reaches), ``executing`` (a requested /
    running execution) or ``unverifiable`` (the check could not be made: a Git error, a broken worktree link, an
    owner mismatch)."""

    def __init__(self, reason, detail):
        super().__init__(reason, detail)
        self.reason, self.detail = reason, detail


def _unverifiable(exc):
    try:
        details = exc.details
    except AttributeError:
        details = None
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
    why = (kept.reason, kept.detail)
    if why not in _ROUTINE or not log_counts.counted(PRESERVED, why):
        log.warning("Graph attempt workspace preserved: %s reason=%s detail=%s", row["attempt_id"], *why)

    def note():
        current = attempt(row["attempt_id"])
        if _removable(current):
            _event(current, PRESERVED, reason=kept.reason, detail=kept.detail)
    try:
        with_flow_guard(row["group_id"], note)
    except Exception:  # noqa: BLE001 — the record only
        log.exception("Graph attempt workspace preservation not recorded: %s", row["attempt_id"])
