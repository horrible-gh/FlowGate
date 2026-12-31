"""Line branches and worktrees of a run.

With a git repository a line is a branch and a worktree:

- line 1 is the Flow branch and its group worktree, as before;
- line N (N >= 2) is the branch ``fg/line/<module>/<number>/0N`` of a ``fg/flow/<module>/<number>`` Flow branch, or
  ``<Flow branch>_0N`` of an older one (``worktree.service.line_branch_name``), checked out in a worktree of its own
  beside the group worktree (``src_root(<project>, <line branch>)``).

Branching (called by ``workspace._materialize`` under the attempt's Git locks, G and M included): an
attempt takes its input as before (the branching card's result commit, the run base for a start card of its own, a
join's merged input). When its card is on a line N >= 2 of the run's revision (``planned``), the owner marker pins that
line when it is made (``plan``), and once the input is final the line branch is made at it and its worktree added
(``ensure``). A line branch that already exists is

- reused when it holds the input already (a later card of the line, a card prepared again),
- moved forward when the input holds it (a new run whose branching card went on from the line's last end),
- moved to the input when it holds no work any more (every card of the line was rewound: its commits and the ones that
  undo them leave the files it was branched with),
- refused otherwise (``line_branch_diverged``): the branch holds work the input does not have, an unmerged line of
  an earlier run. Nothing is overwritten; a person merges the line (the branch merge) or removes the branch.

The line's number is pinned with its first card before any branch of the line can exist: the
preparation of a card on a line N >= 2 pins it in a Flow guard of its own before it takes the Git locks (``reserve``),
and ``ensure`` makes or takes no line branch whose number is not pinned to that card (``line_pin_missing`` /
``line_pin_conflict``). So no failure between a branch and its pin (a process end, a failed worktree add) leaves a
branch whose number a later definition could give to another line, and arrows edited afterwards never rename it. The
attempt's owner marker and workspace record keep its line (``line_no``, ``line_branch``, ``line_head``); the record's
Flow guard pins again (``pin``, a no-op then). A worktree attempt on line 1 records ``line_no`` 1 and no branch.

Merging (``result.merge``): an attempt's result is merged into the branch its record names, in that branch's worktree
(``merge_branch``); an attempt with no line branch in its record (line 1, without line information, document-only) goes
to the Flow branch as before. The merges of one line branch go one at a time in attempt order (``queue_key``): a merge
waits while an earlier merge of its line is not done, whatever holds it; another line's waiting merge never holds them.
The Flow branch (line 1, every card of a revision with no arrow) keeps the order-free drain it had.

A line with no card of its own (a branch arrow straight into a join point: ``head_node_key`` null on the Canvas) never
gets a branch: no card works on it, and the join card takes the branching card's result as its input.

Without git (document-only, requirement 3.7) nothing here runs: an attempt has no worktree, so no line branch. The
lines of a definition are still computed (``line_model``) for the Canvas and the placement rules, and the run follows
the arrows as before. A run keeps the mode its first preparation pinned (``workspace._mode``).

Closing (``close_line``: the join integration calls it once a join card merged the line; the run's end calls it for a line merged
meanwhile): the line worktree is removed, and the branch is deleted only when it is contained in the branch it was
merged into (the group slot cleanup rule for a merged branch), else kept. A line still unmerged when the run completes
(``end_of_run``) keeps its branch and loses its worktree, so the existing branch merge can take it as an ordinary
branch (requirement 3.6); ``wire`` tells the run read about it (``unmerged_lines`` / ``has_unmerged_lines``).

Locks: the line branch and worktree are made under the attempt's preparation locks (G, W, M); merges take G as before;
closing takes G and M without waiting. A run's end that found them busy is not lost: the Flow is kept (``_later``)
and its line cleanup runs again once a G of the Flow or an M of its project is released (``after_release``, from the
release dispatch of ``result.merge``), and at the server start for every completed run (``recover``).
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.model import line_model, subflow_lines
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.flow.graph.store import definition_store, line_store
from flowgate.infra import log_counts
from flowgate.infra.git.locks import manager as locks
from flowgate.infra.git.worktree import service as worktree_names

log = logging.getLogger(__name__)

FIRST_LINE = line_model.FIRST_LINE
_MARKER_KEYS = ("line_no", "line_branch", "line_head")


# -- names ------------------------------------------------------------------------------------------------------------

def branch_of(flow_branch: str, line_no: Optional[int]) -> str:
    """The branch of a line: the Flow branch for line 1; for line N ``fg/line/<module>/<number>/0N`` of a
    ``fg/flow/...`` Flow branch, ``<Flow branch>_0N`` of an older one."""
    if line_no is None or line_no <= FIRST_LINE:
        return flow_branch
    return worktree_names.line_branch_name(flow_branch, line_no)


def line_no_of(flow_branch: str, name: str) -> Optional[int]:
    """The line number a branch name stands for (N >= 2), else None. Only the exact name ``branch_of`` gives counts
    (``_002``, ``_2``, ``/002`` or ``/2`` is not a line branch)."""
    return worktree_names.line_branch_no(flow_branch, name)


def _flow_branch(flow_id: str) -> str:
    return str((git.db_git.get_state(flow_id) or {}).get("branch") or "").strip()


def flow_branch(flow_id: str) -> str:
    """The Flow branch (line 1), empty without a git branch (document-only). The Canvas names line branches."""
    return _flow_branch(flow_id)


# -- the line of an attempt -------------------------------------------------------------------------------------------

def of_definition(flow_id: str, record: Optional[dict]) -> line_model.Lines:
    """The lines of a stored definition with the Flow's stored choices, pins and arrow connection order (as
    ``line_service.lines_of``), told with the cards a run has: ``record`` is the definition as stored, and its subflows
    are expanded here (the start and end cards stand for the subflow card)."""
    record = record or {}
    return subflow_lines.expanded(record.get("nodes") or [], record.get("edges") or [], line_store.mainlines(flow_id),
                                  line_store.pins(flow_id), line_store.edge_order(flow_id))


def planned(row: dict) -> tuple[int, Optional[str]]:
    """``(line number, the line's first card)`` of the attempt's node in its run's revision; ``(1, None)`` for line 1
    or a node on no line. A revision with no arrow is one line and reads nothing more."""
    record = definition_store.revision(row["group_id"], int(row["revision_no"]))
    if not record or not record.get("edges"):
        return FIRST_LINE, None
    lines = of_definition(row["group_id"], record)
    number = lines.line_of.get(row["node_key"])
    if not number or number <= FIRST_LINE:
        return FIRST_LINE, None
    return int(number), lines.heads.get(number) or row["node_key"]


def planned_branch(row: dict) -> Optional[str]:
    """The line branch of the attempt's node (``planned``); None on line 1 or without a git branch."""
    number, _head = planned(row)
    flow_branch = _flow_branch(row["group_id"]) if number > FIRST_LINE else ""
    return branch_of(flow_branch, number) if flow_branch else None


def recorded(record: Optional[dict]) -> tuple[int, Optional[str]]:
    """``(line number, line branch)`` of an attempt's workspace record (``workspace._mode``); ``(1, None)`` for the Flow
    branch (line 1, or a record without line information)."""
    record = record or {}
    number, branch = record.get("line_no"), record.get("line_branch")
    if isinstance(number, int) and number > FIRST_LINE and isinstance(branch, str) and branch:
        return number, branch
    return FIRST_LINE, None


def merge_branch(record: Optional[dict], flow_branch: str) -> Optional[str]:
    """The line branch an attempt's result is merged into, None for the Flow branch. A record naming a branch that is
    not this Flow's line branch is refused (``GraphSourceError``), never merged elsewhere."""
    number, branch = recorded(record)
    if number <= FIRST_LINE:
        return None
    if not flow_branch or branch != branch_of(flow_branch, number):
        raise port.GraphSourceError("graph_worktree_unavailable", reason="line_branch_mismatch", line_branch=branch)
    return branch


def queue_key(attempt_id: str, record: Optional[dict]):
    """The merge queue an attempt waits in: its line branch (``line_no`` N >= 2 of its record), whose cards follow one
    another, or the attempt itself for the Flow branch -- line 1, a revision with no arrow (every card on line 1, side
    by side) and a record without a line (without line information) -- which keeps the order-free drain it had, so a
    Flow with no branch drains exactly as before."""
    number = (record or {}).get("line_no")
    return ("line", number) if isinstance(number, int) and number > FIRST_LINE else ("attempt", attempt_id)


def event_fields(line: Optional[dict]) -> dict:
    """The workspace record's line fields of a marker's ``line``: {} for a marker without one."""
    if not isinstance(line, dict) or not isinstance(line.get("line_no"), int):
        return {}
    return {k: line[k] for k in _MARKER_KEYS if line.get(k) is not None}


# -- branching (under the attempt's Git locks) ------------------------------------------------------------------------

def _stderr(proc) -> dict:
    from flowgate.infra.git.credentials import _scrub
    text = _scrub(((getattr(proc, "stderr", "") or "").strip()))[:500]
    return {"git_stderr": text} if text else {}


def _git(args: list, cwd: Path, reason: str, **detail):
    proc = git._run_git(args, cwd=cwd)
    if proc.returncode:
        raise port.GraphSourceError("graph_worktree_unavailable", reason=reason, **detail, **_stderr(proc))
    return proc


def line_root(project_id: str, branch: str) -> Path:
    name = git._project_name(project_id)
    if not name:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="line_branch_unavailable")
    return git.src_root(name, branch)


def _on_branch(root: Path, branch: str) -> bool:
    head = git._run_git(["symbolic-ref", "--short", "HEAD"], cwd=root)
    return head.returncode == 0 and head.stdout.strip() == branch


def attach(repo: Path, root: Path, branch: str) -> Path:
    """The line's worktree at ``root`` on ``branch``: added when absent (the branch exists), checked otherwise."""
    if root.is_dir() and any(root.iterdir()):
        if not git._worktree_link_ok(root) or not _on_branch(root, branch):
            raise port.GraphSourceError("graph_worktree_unavailable", reason="line_worktree_mismatch",
                                        line_branch=branch)
        return root
    proc = git._run_git(["worktree", "add", str(root), branch], cwd=repo)
    if proc.returncode:
        # a registration left by a removed directory blocks the add: dropped, then the add once more.
        git._run_git(["worktree", "prune"], cwd=repo)
        _git(["worktree", "add", str(root), branch], repo, "line_worktree_add_failed", line_branch=branch)
    if not _on_branch(root, branch):
        raise port.GraphSourceError("graph_worktree_unavailable", reason="line_worktree_mismatch", line_branch=branch)
    return root


def stopped_root(attempt_id: str, *, project_id: Optional[str] = None, group_id: Optional[str] = None,
                 locale: str = "ko") -> Path:
    """Read only: the worktree the runs of a stopped card are judged on while no attempt carries the card on
    (``graph_source_hooks.judged_source``): its line's worktree (N >= 2) while it stands, else the Group worktree --
    the source the card starts from again, never the invalidated attempt's own tree. Raises ``GraphSourceError``."""
    from flowgate.ai.source import source_fingerprint
    from flowgate.flow.graph.run.execution import workspace
    row = workspace.attempt(attempt_id)
    if not row:
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale, reason="attempt_missing")
    project_id = workspace._project(row, project_id, group_id)
    branch = merge_branch(workspace._mode(row), _flow_branch(row["group_id"]))
    if branch:
        root = line_root(project_id, branch)
        if root.is_dir() and git._worktree_link_ok(root) and _on_branch(root, branch):
            return root.resolve()
    try:
        return source_fingerprint.resolve_worktree(project_id, row["group_id"])
    except source_fingerprint.SourceFingerprintError as exc:
        raise port.GraphSourceError("graph_worktree_unavailable", locale=locale,
                                    reason="repository_missing") from exc


def plan(row: dict) -> dict:
    """Under the attempt's Git locks, when its owner marker is made: the line the attempt works on, pinned in the
    marker as its input is (``line_no``, ``line_branch``, ``line_head``); ``{"line_no": 1}`` for line 1, which the
    marker does not keep (its merge target is the Flow branch, as for a marker without line information)."""
    number, head = planned(row)
    if number <= FIRST_LINE:
        return {"line_no": FIRST_LINE}
    flow_branch = _flow_branch(row["group_id"])
    if not flow_branch:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="line_branch_unavailable")
    return {"line_no": number, "line_branch": branch_of(flow_branch, number), "line_head": head}


def reserve(row: dict) -> bool:
    """Inside a Flow guard of its own, before the attempt's Git locks (``workspace._materialize``): the number of the
    line N >= 2 the attempt's card is on is pinned with the line's first card (``line_store.pin``) before any
    branch of the line can be made. Pinning again is a no-op; nothing to pin for line 1 or before migration 218
    (False)."""
    number, head = planned(row)
    if number <= FIRST_LINE or not head or not line_store.available():
        return False
    return line_store.pin(row["group_id"], number, head)


def _require_pin(flow_id: str, number: int, head: Optional[str], branch: str) -> None:
    """Before a line branch is made or taken: its number is pinned to the line's first card (``reserve``). A number
    pinned to no card or to another card is refused with nothing made (``line_pin_missing`` / ``line_pin_conflict``).
    Before migration 218 there is no pin to read."""
    if not line_store.available():
        return
    pinned = line_store.pins(flow_id).get(number)
    if pinned is None or pinned != head:
        raise port.GraphSourceError("graph_worktree_unavailable",
                                    reason="line_pin_missing" if pinned is None else "line_pin_conflict",
                                    line_branch=branch, line_no=number, line_head=head, pinned_head=pinned)


def _spent(repo: Path, tip: str, input_commit: str) -> bool:
    """The branch at ``tip`` has the files of the commit it left ``input_commit``'s history at: no work is on it."""
    base = _git(["merge-base", tip, input_commit], repo, "line_branch_diverged").stdout.strip()
    return git._run_git(["diff", "--quiet", base, tip], cwd=repo).returncode == 0


def ensure(row: dict, project_id: str, repo: Path, line: Optional[dict], input_commit: str) -> bool:
    """Under the attempt's Git locks, once its input is final: the branch and worktree of the marker's ``line``
    (N >= 2) at ``input_commit`` -- made, reused, moved forward or refused (``line_branch_diverged``) as the module
    says, and only once its number is pinned to the line's first card (``_require_pin``). True when the branch was made
    now; False for line 1 or an existing branch."""
    number, _branch = recorded(line)
    if number <= FIRST_LINE:
        return False
    branch = merge_branch(line, _flow_branch(row["group_id"]))
    _require_pin(row["group_id"], number, (line or {}).get("line_head"), branch)
    root = line_root(project_id, branch)
    ref = "refs/heads/" + branch
    tip = git._rev_parse(repo, ref + "^{commit}") if git._ref_exists(repo, ref) else None
    created = forward = spent = False
    if tip is None:
        _git(["update-ref", "-m", "flowgate: line branch", ref, input_commit, ""], repo, "line_branch_create_failed",
             line_branch=branch)
        created = True
    elif tip != input_commit and git._is_ancestor(repo, input_commit, tip) is not True:
        spent = git._is_ancestor(repo, tip, input_commit) is not True
        if spent and not _spent(repo, tip, input_commit):
            raise port.GraphSourceError("graph_worktree_unavailable", reason="line_branch_diverged",
                                        line_branch=branch, line_tip=tip, input_commit=input_commit)
        forward = True
    if forward and not (root.is_dir() and any(root.iterdir())):
        _git(["update-ref", "-m", "flowgate: line branch forward", ref, input_commit, tip], repo,
             "line_branch_forward_failed", line_branch=branch)
        forward = False
    attach(repo, root, branch)
    if forward:
        if git._dirty(root, include_untracked=False):
            raise port.GraphSourceError("graph_worktree_unavailable", reason="line_worktree_dirty",
                                        line_branch=branch)
        _git(["reset", "--keep", input_commit] if spent else ["merge", "--ff-only", input_commit], root,
             "line_branch_forward_failed", line_branch=branch)
    if created:
        log.info("line branch %s made at %s for attempt %s", branch, input_commit, row["attempt_id"])
    return created


def prepare(row: dict, project_id: str, repo: Path, input_commit: str) -> dict:
    """``plan`` then ``ensure``: the attempt's line, with ``line_created`` when its branch was made now."""
    line = plan(row)
    return {**line, "line_created": True} if ensure(row, project_id, repo, line, input_commit) else line


def join_fallback(line: Optional[dict], repo: Path) -> Optional[str]:
    """Under the Git locks: the commit a join whose inputs conflict starts from (``workspace._join``) -- the tip of
    the join card's own line branch when the line has one, else the Flow branch HEAD (as before). A legacy plain card
    taking two lines (requirement 3.4, a Flow drawn before the join rule) so goes on from its own line; the other line
    stays on its branch and is told unmerged at the run's end."""
    _number, branch = recorded(line)
    if branch:
        tip = git._rev_parse(repo, "refs/heads/" + branch + "^{commit}")
        if tip:
            return tip
    return git._rev_parse(repo, "HEAD^{commit}")


# -- the record (inside the preparation's Flow guard) ----------------------------------------------------------------

def pin(flow_id: str, line: Optional[dict]) -> bool:
    """Inside the preparation's Flow guard: the record's line number pinned with its first card (line-model
    ``line_store.pin``). ``reserve`` pinned it before the branch was made, so this is a no-op then. Before migration
    218 there is nothing to pin with (False)."""
    fields = event_fields(line)
    if fields.get("line_no", FIRST_LINE) <= FIRST_LINE or not fields.get("line_head"):
        return False
    if not line_store.available():
        return False
    return line_store.pin(flow_id, fields["line_no"], fields["line_head"])


# -- the merge (under G) ----------------------------------------------------------------------------------------------

def reattach(project_id: str, flow_id: str, branch: str) -> Optional[Path]:
    """Under G, before a merge into a line branch whose worktree was let go (the run's end released it, a later
    command reopened a card of the line): the worktree back on the existing branch. None when the branch is gone."""
    group_root = git.effective_src_root(project_id, flow_id)
    if group_root is None:
        return None
    repo = Path(group_root)
    if not git._ref_exists(repo, "refs/heads/" + branch):
        return None
    return attach(repo, line_root(project_id, branch), branch)


# -- unmerged lines, closing ------------------------------------------------------------------------------------------

def _repo_of(project_id: str, flow_id: str) -> tuple[Optional[Path], str]:
    cfg = git.db_git.get_config(project_id) or {}
    if not cfg.get("enabled"):
        return None, ""
    flow_branch = _flow_branch(flow_id)
    root = git.effective_src_root(project_id, flow_id) if flow_branch else None
    return (Path(root) if root is not None else None), flow_branch


def line_branches(repo: Path, flow_branch: str) -> list[tuple[int, str, str]]:
    """``[(line number, branch, tip)]`` of the Flow's existing line branches, by number."""
    listed = git._run_git(["for-each-ref", "--format=%(refname:short) %(objectname)",
                           worktree_names.line_branch_pattern(flow_branch)], cwd=repo)
    if listed.returncode:
        return []
    found = []
    for text in (listed.stdout or "").splitlines():
        name, _sep, sha = text.strip().partition(" ")
        number = line_no_of(flow_branch, name)
        if number is not None and sha:
            found.append((number, name, sha))
    return sorted(found)


def unmerged(project_id: str, flow_id: str) -> list[dict]:
    """The Flow's line branches whose tip the Flow branch does not hold: ``[{line_no, suffix, branch, head,
    worktree}]``. [] without git, without a group worktree, or when the read fails (never raises)."""
    try:
        repo, flow_branch = _repo_of(project_id, flow_id)
        if repo is None or not flow_branch:
            return []
        out = []
        for number, branch, tip in line_branches(repo, flow_branch):
            if git._is_ancestor(repo, tip, "refs/heads/" + flow_branch) is True:
                continue
            root = line_root(project_id, branch)
            out.append({"line_no": number, "suffix": line_model.line_suffix(number), "branch": branch, "head": tip,
                        "worktree": root.is_dir() and git._worktree_link_ok(root)})
        return out
    except Exception:  # noqa: BLE001 -- a read only
        log.warning("unmerged lines of %s could not be read", flow_id, exc_info=True)
        return []


@contextmanager
def _close_locks(project_id: str, flow_id: str) -> Iterator[bool]:
    """G and M, never waited for: True when both are held."""
    ctx, held = locks.new_context("req"), []
    try:
        for domain, extra in (("G", {"group_id": flow_id}), ("M", {})):
            outcome = locks.acquire(domain, project_id, holder_kind="line_cleanup", ctx=ctx, mode=locks.NO_WAIT,
                                    **extra)
            if not outcome.ok:
                yield False
                return
            held.append(outcome.lock_key)
        yield True
    finally:
        for key in reversed(held):
            locks.release(ctx, key)


def _remove_worktree(repo: Path, root: Path) -> bool:
    """The line worktree removed when it holds no uncommitted change (an unmerged line keeps its tree otherwise)."""
    if not root.exists():
        git._run_git(["worktree", "prune"], cwd=repo)
        return True
    if git._worktree_link_ok(root):
        status = git._run_git(["--no-optional-locks", "status", "--porcelain", "--untracked-files=all"], cwd=root)
        if status.returncode or status.stdout.strip():
            return False
        proc = git._run_git(["worktree", "remove", str(root)], cwd=repo)
        return proc.returncode == 0 and not root.exists()
    return False


def close_line(project_id: str, flow_id: str, line_no: int, into_branch: Optional[str] = None) -> dict:
    """Once a line is merged (a join card merged it into ``into_branch``, default the Flow branch): its worktree is
    removed, its branch deleted only when ``into_branch`` contains it, else kept. Outside every Flow guard and DB
    transaction; takes G and M without waiting. Returns ``{closed, worktree_removed, branch_deleted, reason}``."""
    out = {"closed": False, "worktree_removed": False, "branch_deleted": False, "reason": None}
    repo, flow_branch = _repo_of(project_id, flow_id)
    if repo is None or not flow_branch or line_no is None or line_no <= FIRST_LINE:
        out["reason"] = "no_line"
        return out
    branch = branch_of(flow_branch, line_no)
    target = into_branch or flow_branch
    with _close_locks(project_id, flow_id) as held:
        if not held:
            out["reason"] = "git_busy"
            return out
        root = line_root(project_id, branch)
        out["worktree_removed"] = _remove_worktree(repo, root)
        ref = "refs/heads/" + branch
        if git._ref_exists(repo, ref):
            tip = git._rev_parse(repo, ref + "^{commit}")
            if tip and out["worktree_removed"] and git._is_ancestor(repo, tip, "refs/heads/" + target) is True:
                out["branch_deleted"] = git._run_git(["update-ref", "-d", ref, tip], cwd=repo).returncode == 0
            elif not out["worktree_removed"]:
                out["reason"] = "worktree_kept"
            else:
                out["reason"] = "not_contained"
        out["closed"] = out["worktree_removed"]
    return out


def _release(project_id: str, flow_id: str, line_no: int) -> Optional[str]:
    """``release`` with its reason: None once the worktree is gone, ``git_busy`` (G or M held elsewhere),
    ``worktree_kept`` (the tree has changes) or ``no_line``."""
    repo, flow_branch = _repo_of(project_id, flow_id)
    if repo is None or not flow_branch or line_no <= FIRST_LINE:
        return "no_line"
    with _close_locks(project_id, flow_id) as held:
        if not held:
            return "git_busy"
        removed = _remove_worktree(repo, line_root(project_id, branch_of(flow_branch, line_no)))
        return None if removed else "worktree_kept"


def release(project_id: str, flow_id: str, line_no: int) -> bool:
    """An unmerged line at the run's end: its worktree goes (a clean tree only), its branch stays for the branch merge.
    G and M without waiting; False when busy or the tree has changes."""
    return _release(project_id, flow_id, line_no) is None


# Flows whose run's end found G or M busy -> their project: the line cleanup runs again once such a lock is released
# (``after_release``). In memory only; the server start settles every completed run again (``recover``).
_later: dict[str, str] = {}
_later_lock = threading.Lock()


def end_of_run(project_id: Optional[str], flow_id: str) -> dict:
    """After a run completed (a job of ``settle``'s completion, outside every guard): each line branch the Flow branch
    holds is closed (worktree and branch removed), each unmerged one released (worktree removed, branch kept). A line
    left because G or M was busy keeps the Flow for ``after_release`` (``busy`` in the result). Never raises."""
    out = {"closed": [], "released": [], "kept": []}
    busy = False
    try:
        if not project_id:
            return out
        repo, flow_branch = _repo_of(project_id, flow_id)
        if repo is None or not flow_branch:
            return out
        for number, _branch, tip in line_branches(repo, flow_branch):
            if git._is_ancestor(repo, tip, "refs/heads/" + flow_branch) is True:
                closed = close_line(project_id, flow_id, number)
                (out["closed"] if closed["closed"] else out["kept"]).append(number)
                busy = busy or closed["reason"] == "git_busy"
                continue
            reason = _release(project_id, flow_id, number)
            (out["released"] if reason is None else out["kept"]).append(number)
            busy = busy or reason == "git_busy"
    except Exception:  # noqa: BLE001 -- a job after the commit never fails the completion it follows
        log.exception("line cleanup at the end of a run of %s failed", flow_id)
    with _later_lock:
        if busy and project_id:
            _later[flow_id] = project_id
        else:
            _later.pop(flow_id, None)
    if busy:
        out["busy"] = True
    if out["released"] or out["kept"]:
        log.info("lines of %s left unmerged at the run's end: released=%s kept=%s busy=%s", flow_id, out["released"],
                 out["kept"], busy)
    return out


def _run_completed(flow_id: str) -> bool:
    """The Flow's run is still the completed one (a new run's own end settles its lines)."""
    from flowgate.flow.graph.store import run_store
    return run_store.completed(run_store.current_run(flow_id))


def after_release(project_id: Optional[str], group_id: Optional[str], seen: set) -> list[str]:
    """``result.merge``'s release dispatch (the releasing thread holds no Git lock and no transaction): a G of
    ``group_id`` or an M of ``project_id`` (``group_id`` None) was released, so the Flows ``end_of_run`` left busy in
    that scope are settled again, each once per dispatch (``seen``: its own G / M releases never spin it). A Flow whose
    run is no longer the completed one is dropped. Returns the Flows taken. Never raises."""
    with _later_lock:
        flows = [f for f, p in _later.items()
                 if p == project_id and (group_id is None or f == group_id) and f not in seen]
        for flow_id in flows:
            _later.pop(flow_id, None)
    taken = []
    for flow_id in flows:
        seen.add(flow_id)
        try:
            if _run_completed(flow_id):
                end_of_run(project_id, flow_id)
                taken.append(flow_id)
        except Exception:  # noqa: BLE001 -- a release never fails its original operation
            log.exception("line cleanup after a lock release failed for %s", flow_id)
    return taken


def _log_unregistered(status, count: int) -> None:
    log.warning("effective_src_root: base tree for %d completed Flow(s) at the server start (%s, status=%s)", count,
                git.SRC_ROOT_UNREGISTERED, status)


def recover() -> list[str]:
    """Server start (``execution.recover``): the line cleanup of every Flow whose run is completed runs again, so a
    run's end that found G or M busy before a restart is settled with no later run. Returns the Flows taken. Never
    raises."""
    taken = []
    try:
        from flowgate.flow.graph.store import run_store
        from flowgate.workspace.project.repository import groups as db_groups
        if not run_store.available():
            return taken
        rows = run_store._all("SELECT DISTINCT group_id FROM graph_runs WHERE active_group_id IS NOT NULL "
                              "AND status = 'idle' AND idle_reason = 'completed'", [])
        with log_counts.counting(git.SRC_ROOT_UNREGISTERED, _log_unregistered):
            for row in rows:
                flow_id = row["group_id"]
                project_id = (db_groups.get_by_id(flow_id) or {}).get("project_id")
                # asked again per Flow: this may run beside the serving server, where a new run can have started
                if project_id and _run_completed(flow_id):
                    end_of_run(project_id, flow_id)
                    taken.append(flow_id)
    except Exception:  # noqa: BLE001 -- the server start goes on
        log.exception("line cleanup at the server start failed")
    return taken


def wire(run_id: str, flow_id: str) -> dict:
    """The run read's line fields: ``unmerged_lines`` (the line branches the Flow branch does not hold) and
    ``has_unmerged_lines`` (the run completed with such a line still unmerged). Never raises."""
    try:
        from flowgate.flow.graph.store import run_store
        from flowgate.workspace.project.repository import groups as db_groups
        project_id = (db_groups.get_by_id(flow_id) or {}).get("project_id")
        found = unmerged(project_id, flow_id) if project_id else []
        run = run_store.run_by_id(run_id) if found else None
        completed = bool(run) and (run.get("status") == "completed"
                                   or (run.get("status") == "idle" and run.get("idle_reason") == "completed"))
        return {"unmerged_lines": found, "has_unmerged_lines": bool(found) and completed}
    except Exception:  # noqa: BLE001 -- a read only
        log.warning("line read of run %s failed", run_id, exc_info=True)
        return {"unmerged_lines": [], "has_unmerged_lines": False}
