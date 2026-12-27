"""The join card's run (requirement 3.3 / 3.7).

A join card (``graph_model.JOIN_NODE_TYPE``) is the one card that takes arrows from two or more lines. It hands no work
out (no token, no AI, ``dispatch`` null, as a confirm card does) and opens only once every incoming arrow is done (the
AND join policy, as before). Its executor (``dispatch.dispatch_join`` -> ``open_join``, inside the opening's Flow
guard) requests its merge: the attempt the opening made becomes ``pending`` (reason ``join``) and the Flow's drain is
asked after the commit. From there it rides the integration of ``result.merge`` -- the same drain, the same G, the same
``graph_attempt_merge`` session and conflict screen, the same Stop and server start recovery -- with its own steps
(``integrate``, ``finish``, ``target_root``), which ``result.merge`` hands a join card's attempt to:

- with git (the run's mode is ``worktree``): each incoming line branch -- the branch ``<Flow branch>_0N`` of every line
  an incoming arrow carries other than the join card's own line (``line_model``) -- is merged into the join card's line
  branch (line 1: the Flow branch in the group worktree; line N: its own worktree) with ``git merge --no-ff``, one line
  at a time under G, in line order. A line branch that does not exist (a line with no card of its own, a line whose
  cards never worked in a worktree) has nothing to merge; one the target already holds is skipped (a retried join).
  then every predecessor result (``workspace._inputs``: what the card after the join would otherwise
  have started from) that neither the join card's branch nor a line branch still to merge holds -- a result that
  never reached its line branch, a line branch that is gone -- is merged by its commit the same way (``missing``,
  ``RESULT_LINE``). The join card is never done while one of them is outside its branch: ``finish`` checks it again
  and fails the join (``join_input_missing``, the cards named) instead.
  The join card's own line N >= 2 with no branch yet (its cards so far confirm cards only, or none) gets one at the
  line's start commit (``_line_start``: what its first worktree card would have started from), pinned and made as a
  card's preparation does (``lines.reserve`` / ``lines.ensure``), before the incoming lines are merged into it.
- a conflict stops the join: the merge stays in flight as the group's ``graph_attempt_merge`` session (the existing
  screen: AI resolution / a choice per file). No automatic AI resolution is started -- the join card works with no AI.
  The attempt is ``conflict`` and the run waits (idle ``merge_conflict`` once nothing else works); nothing starts from
  the Flow branch HEAD silently. The session's commit closes it and the join goes on (``finish``: the next line, else
  done); an abort fails it (``conflict_aborted``) and the next command asks it again, as for a card's merge.
- every merge commit is recorded as the join card's reflection with the line it brought in and that line's last card
  (``_record_merges``; the conflict window records the one it commits). ``merges`` finds them all again in Git.
- once every line is merged: in one Flow guard the attempt is ``integrated`` with the target's tip as its
  ``result_commit`` -- so the card after the join starts from the merged lines (``workspace._inputs``), never merges
  the lines again in its own worktree -- and the node is done by the node event ``join_merged`` (``frontier``:
  ``open -> done``, propagated as an approval). Then, outside the guard, each merged line is closed
  (``lines.close_line``: its worktree removed, its branch deleted when the target holds it, else kept).
- without git (``document_only``, requirement 3.7): nothing to merge, no conflict. Every line has ended when the join
  card opens (the AND join), so it is done at once.

Either way the card after a join card is handed each line's result documents (``handed_documents``, the reference
documents of its AI start): for every arrow into the join card, its source's result document, or -- a source with none
(a confirm card, another join card) -- that of the source's own predecessors.

The end card of a subflow goes the same way: the lines inside the subflow are merged into the subflow's own line, which
is its start card's. With one line only there is nothing to merge and it is done at once.

A plain card that takes arrows of two lines (a Flow drawn before the join rule, requirement 3.4) is not a join card and
keeps the old way: its inputs merged in its attempt worktree (``workspace._join``), a conflict recorded as
``join_input_conflict``.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from flowgate.delivery.gate.merge import review as git
from flowgate.delivery.gate.merge import commit as git_commit, conflict
from flowgate.delivery.gate.merge.branches import catalog as branches
from flowgate.delivery.report.reflection import history, record as reflection, store as reflections
from flowgate.flow.graph.model.frontier import RunEvent
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.line_model import MERGING_TYPES
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.flow.graph.run.execution import fencing, lines, workspace
from flowgate.flow.graph.run.result import merge as result_merge
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.infra.db import tables
from flowgate.infra.git.credentials import GitServiceError

log = logging.getLogger(__name__)

JOIN_REASON = "join"            # the integration reason of a join card's requested merge (its opening)
NEXT_LINE = "join_next"         # a session's commit merged one line; the drain asks the next one
PAUSED_REASON = "join_paused"   # the run stopped opening between two lines; the rest waits for the drain
EVENT = "join_merged"           # the frontier's node event that makes an open join card done
INPUT_MISSING = "join_input_missing"   # the end found a predecessor's result outside the join card's branch
RESULT_LINE = 0                 # the "line" of a predecessor's result merged by its commit (no line branch holds it)
WORKTREE, DOCUMENT_ONLY = "worktree", "document_only"

PENDING, INTEGRATING = result_merge.PENDING, result_merge.INTEGRATING
INTEGRATED, CONFLICT, FAILED = result_merge.INTEGRATED, result_merge.CONFLICT, result_merge.FAILED
SKIPPED = result_merge.SKIPPED

_a = tables.graph_node_attempts.c
_v = tables.graph_run_events.c


# -- which attempt, which target ---------------------------------------------------------------------------------------

def _record(group_id: str, revision_no) -> dict:
    try:
        return definition_store.revision(group_id, int(revision_no)) or {}
    except Exception:  # noqa: BLE001 -- a read only: no revision, no join card
        return {}


def _run_record(group_id: str, revision_no) -> dict:
    """``_record`` with its subflows expanded: the arrows the run follows."""
    return dict(subflow.expand(_record(group_id, revision_no)))


def is_join(row: Optional[dict]) -> bool:
    """The attempt ``row`` (``workspace.attempt``) is a join card's or a subflow's end card's: its node is one of them
    in the attempt's revision. Never raises (an unreadable revision is no join card)."""
    if not row or not row.get("group_id") or row.get("revision_no") is None or not row.get("node_key"):
        return False
    return any(n.get("node_key") == row["node_key"] and n.get("node_type") in MERGING_TYPES
               for n in _record(row["group_id"], row["revision_no"]).get("nodes") or [])


@dataclass
class Target:
    """What a join card's attempt merges: ``mode`` (the run's), the worktree and branch of the join card's own line
    (``root``, ``branch``, ``line_no``) and the incoming lines that have a branch (``incoming``: ``[(number, branch)]``
    by number). ``reason``: why a git run has no target (the attempt then fails with it)."""
    mode: str
    project_id: Optional[str] = None
    repo: Optional[Path] = None
    root: Optional[Path] = None
    branch: Optional[str] = None
    line_no: int = lines.FIRST_LINE
    incoming: list = field(default_factory=list)
    reason: Optional[str] = None
    start: Optional[str] = None     # line N >= 2 with no branch yet: the commit its branch is made at (``_line_start``)
    sources: dict = field(default_factory=dict)     # line number -> the card whose arrow brings it here, its last one
    line_of: dict = field(default_factory=dict)     # card -> its line number

    @property
    def merges(self) -> bool:
        return self.mode == WORKTREE and self.reason is None

    def origin(self, number: int, branch: str) -> dict:
        """The line a merge brings in and its last card, as its reflection keeps them. A result merged by its commit
        (``RESULT_LINE``: ``branch`` is its card) is on the line of that card."""
        if number == RESULT_LINE:
            return {"line_no": self.line_of.get(branch) or lines.FIRST_LINE, "source_node_key": branch}
        return {"line_no": number, "source_node_key": self.sources.get(number)}


def _run_mode(row: dict, project_id: str) -> str:
    """The run's mode: the one its first workspace preparation pinned (``workspace._mode`` of any attempt of the run --
    a run keeps the mode it started with), else the project's git setting of now."""
    for event in run_store._all(
            sa.select(_v.payload_json)
            .where(_v.run_id == row["run_id"], _v.event_type == "graph_run_status_changed",
                   _v.cause == workspace.CAUSE, _v.reason.in_([WORKTREE, DOCUMENT_ONLY]))
            .order_by(_v.event_seq).limit(1)):
        try:
            mode = (json.loads(event["payload_json"] or "{}") or {}).get("mode")
        except (TypeError, ValueError):
            mode = None
        if mode in (WORKTREE, DOCUMENT_ONLY):
            return mode
    cfg = git.db_git.get_config(project_id) or {}
    return WORKTREE if cfg.get("enabled") else DOCUMENT_ONLY


def target(row: dict) -> Target:
    """The join card's merge target and incoming lines, read from its run's revision (the line model with the Flow's
    stored choices, pins and arrow order) and the repository's branches."""
    try:
        project_id = workspace._project(row)
    except port.GraphSourceError:
        return Target(WORKTREE, reason="owner_scope_mismatch")
    if _run_mode(row, project_id) != WORKTREE:
        return Target(DOCUMENT_ONLY, project_id)
    state = git.db_git.get_state(row["group_id"]) or {}
    flow_branch = str(state.get("branch") or "").strip()
    name = git._project_name(project_id)
    repo = git.effective_src_root(project_id, row["group_id"])
    if not state.get("worktree_registered") or not flow_branch or not name or repo is None:
        return Target(WORKTREE, project_id, reason="no_group_worktree")
    repo = Path(repo)
    found = lines.of_definition(row["group_id"], _record(row["group_id"], row["revision_no"]))
    own = found.line_of.get(row["node_key"]) or lines.FIRST_LINE
    sources: dict = {}
    for edge_id, source, node in found.edges:
        number = found.carried(source, node, edge_id)
        if node == row["node_key"] and isinstance(number, int):
            sources.setdefault(number, source)
    incoming = []
    for number in sorted(n for n in sources if n != own):
        branch = lines.branch_of(flow_branch, number)
        if git._ref_exists(repo, "refs/heads/" + branch):
            incoming.append((number, branch))
    branch = lines.branch_of(flow_branch, own)
    start = None
    if own > lines.FIRST_LINE and not git._ref_exists(repo, "refs/heads/" + branch):
        start = _line_start(row, found, own)
    return Target(WORKTREE, project_id, repo, git.src_root(name, branch), branch, own, incoming, start=start,
                  sources=sources, line_of=dict(found.line_of))


def _line_start(row: dict, found, own: int) -> Optional[str]:
    """The commit the join card's own line N >= 2 starts from when the line has no branch yet -- its cards so far
    worked in no worktree (confirm cards only) or it has none (a branch arrow straight into the join card): what the
    line's first worktree card would have taken as its input (``workspace._inputs``). Walked back from the arrows
    into the join card that carry the line: the first predecessor with a result commit (``workspace._line_input``), a
    predecessor with none (a confirm card) handing on its own predecessors. No arrow carrying the line (only a
    line branched from it comes in): walked back from every arrow, past the cards of the lines merged here. None when
    none is found."""
    _types, preds = _graph(_run_record(row["group_id"], row["revision_no"]))
    into = [(edge_id, source) for edge_id, source, node in found.edges if node == row["node_key"]]
    merged = {found.carried(source, row["node_key"], edge_id) for edge_id, source in into} - {own}
    sources = sorted({source for edge_id, source in into if found.carried(source, row["node_key"], edge_id) == own}) \
        or sorted({source for _edge_id, source in into})
    seen: set = set()

    def follow(keys) -> Optional[str]:
        for key in keys:
            if key in seen:
                continue
            seen.add(key)
            prior = workspace._prior(row["run_id"], key)
            if prior and prior.get("result_commit") and found.line_of.get(key) not in merged:
                return workspace._line_input(prior)
            sha = follow(sorted(preds.get(key, ())))
            if sha:
                return sha
        return None
    return follow(sources)


def target_root(row: dict) -> tuple[Optional[str], Optional[Path], Optional[str]]:
    """``result.merge._group_root`` of a join card's attempt: (project_id, the worktree its lines are merged in, its
    branch), Nones when it has none (a document-only run, no group worktree)."""
    found = target(row)
    if not found.merges:
        return found.project_id, None, None
    return found.project_id, found.root, found.branch


def _tip(repo: Path, branch: str) -> Optional[str]:
    return git._rev_parse(repo, "refs/heads/" + branch + "^{commit}")


def missing(row: dict, found: Target) -> list[tuple[str, str, str]]:
    """``[(node_key, attempt_id, commit)]`` of the predecessor results (``workspace._inputs``) the join card's branch
    does not hold. [] while that branch does not exist yet (a line N >= 2 none of whose cards worked in a worktree:
    nothing is merged into it, and the card after the join takes the predecessors' results itself)."""
    if not found.merges or not _tip(found.repo, found.branch):
        return []
    held = "refs/heads/" + found.branch
    return [(key, attempt_id, sha) for key, attempt_id, sha in workspace._inputs(row)
            if git._is_ancestor(found.repo, sha, held) is not True]


def remaining(found: Target, row: Optional[dict] = None) -> list[tuple[int, str, str]]:
    """``[(number, branch, tip)]`` of the incoming lines the join card's branch does not hold yet, by number. With the
    join card's attempt ``row``: then ``(RESULT_LINE, node_key, commit)`` of each predecessor result neither that
    branch nor one of those lines holds (``missing``), by node key, a commit once."""
    if not found.merges:
        return []
    out = []
    for number, branch in found.incoming:
        tip = _tip(found.repo, branch)
        if tip and git._is_ancestor(found.repo, tip, "refs/heads/" + found.branch) is not True:
            out.append((number, branch, tip))
    if row is not None:
        tips = [tip for _number, _branch, tip in out]
        for key, _attempt_id, sha in missing(row, found):
            if any(sha == tip or git._is_ancestor(found.repo, sha, tip) is True for tip in tips):
                continue
            tips.append(sha)
            out.append((RESULT_LINE, key, sha))
    return out


# -- the merge commits it left -----------------------------------------------------------------------------------------

_ORIGIN = ("line_no", "source_node_key")


def _asked(row: dict) -> dict[str, dict]:
    """``{line tip: its line and last card}`` of every merge the attempt began (``_begin``'s run events)."""
    asked = {}
    for event in run_store._all(
            sa.select(_v.payload_json)
            .where(_v.run_id == row["run_id"], _v.cause == result_merge.CAUSE, _v.reason == INTEGRATING)
            .order_by(_v.event_seq)):
        try:
            payload = json.loads(event["payload_json"] or "{}") or {}
        except (TypeError, ValueError):
            continue
        if payload.get("attempt_id") == row["attempt_id"] and payload.get("join_input"):
            asked[payload["join_input"]] = payload.get("join_origin") or {}
    return asked


def merges(row: dict, found: Optional[Target] = None) -> list[dict]:
    """Every merge commit the join card's (or subflow end card's) attempt left on its branch, oldest first:
    ``{commit_sha, parent_commit, line_tip, line_no, source_node_key}``. The attempt row keeps only the tip after the
    last one. ``line_tip`` is the merge's second parent, never an id written in a message, so it holds after the branch
    was moved too. A line that was merged already left none. Raises when the repository cannot be read
    (``GraphSourceError``, ``reflection.ReflectionError``): no answer is not "no merge"."""
    found = found or target(row)
    if found.mode == DOCUMENT_ONLY:
        return []
    if found.reason:
        raise port.GraphSourceError("graph_worktree_unavailable", reason=found.reason)
    tip = row.get("integrated_commit") or _tip(found.repo, found.branch)
    if not tip:
        return []
    recorded = {r["commit_sha"]: r for r in reflections.card_rows(row["group_id"], row["node_key"])
                if r["attempt_id"] == row["attempt_id"] and not r["replaced_by_sha"]
                and r["commit_kind"] in ("merge", "conflict_resolution")}
    asked = _asked(row)
    out = []
    for merge in history.attempt_merges(found.repo, tip, row["attempt_id"], line_tips=asked, commits=recorded):
        told = [recorded.get(merge["commit_sha"]) or {}, asked.get(merge["line_tip"]) or {}, merge]
        if merge["source_node_key"]:                # a result merged by its commit: the message names its card
            told.append(found.origin(RESULT_LINE, merge["source_node_key"]))
        elif merge["line_no"]:
            told.append(found.origin(merge["line_no"], ""))
        out.append({**merge, **{key: next((t[key] for t in told if t.get(key) is not None), None) for key in _ORIGIN}})
    return out


def _record_merges(row: dict, found: Target, resolved: Optional[str] = None) -> None:
    """The reflections of the merges made so far; one recorded already stays as it is. ``resolved``: the line tip whose
    conflict was just settled -- its commit, when the conflict window did not make it, is that resolution. Never raises:
    a join is not stopped by its record."""
    try:
        for merge in merges(row, found):
            reflection.record_merge_commit(
                group_id=row["group_id"], node_key=row["node_key"], attempt_id=row["attempt_id"],
                merge_sha=merge["commit_sha"], result_sha=merge["line_tip"], resolved=merge["line_tip"] == resolved,
                **{key: merge[key] for key in _ORIGIN})
    except Exception:  # noqa: BLE001 -- the reads list a merge without a record as unrecorded
        log.warning("Graph join merges not recorded attempt=%s", row["attempt_id"], exc_info=True)


# -- the opening (inside its Flow guard) -------------------------------------------------------------------------------

def open_join(ctx, row: dict) -> None:
    """``graph_execution_hooks`` ``join_open``: the join card's executor (``dispatch.dispatch_join``), inside the
    opening's Flow guard right after its attempt opened. Its merge is requested (``pending`` / ``join``; a running run
    so keeps working, ``result_merge.in_progress``) and the Flow's drain asked after the commit. Nothing is handed
    out. No run event is written here: the node's ``opened`` event follows in this guard."""
    attempt_id = run_store.active_attempt_id(ctx.run_id, row["node_key"])
    if not attempt_id:
        return
    if run_store._affected(
            sa.update(tables.graph_node_attempts)
            .where(result_merge._equals(_a.attempt_id, attempt_id), _a.status == "active",
                   sa.func.coalesce(_a.integration_status, "none") == "none")
            .values(integration_status="pending", integration_reason=JOIN_REASON)) != 1:
        return
    ctx.jobs.append(lambda flow_id=ctx.flow_id: result_merge.request(flow_id))


# -- the merge (the Flow's drain, outside every guard) -----------------------------------------------------------------

def _begin(attempt_id: str, flow_id: str, tip: str, expect, origin: dict) -> bool:
    """In the Flow guard: the attempt goes (or stays) ``integrating`` with the line's tip as its ``result_commit`` (what
    its session names and its close is judged by). The first line only while the run may start a merge
    (``_runnable``); a later one while the run is still opening (a Stop's ``stopping`` lets the merged lines stand)."""
    def body() -> bool:
        current = workspace.attempt(attempt_id)
        before = result_merge._status(current)
        if not current or current["status"] != "active" or before not in expect:
            return False
        if before == PENDING and not result_merge._runnable(attempt_id):
            return False
        run = run_store.run_by_id(current["run_id"])
        if run is None or fencing._status(run["status"]) not in fencing.OPENING:
            return False
        found = (result_merge._equals(_a.attempt_id, attempt_id), _a.status == "active",
                 sa.func.coalesce(_a.integration_status, "none") == before)
        if run_store._matched(     # an attempt that stays integrating with the same tip changes nothing
                sa.update(tables.graph_node_attempts).where(*found)
                .values(integration_status="integrating", integration_reason=None, result_commit=tip),
                sa.select(_a.attempt_id).where(*found)) != 1:
            return False
        result_merge._note(current, INTEGRATING, None, join_input=tip, join_origin=origin)
        return True
    return result_merge.with_flow_guard(flow_id, body)


def _trailer(row: dict, number: int, tip: str, branch: str = "") -> str:
    source = f"FlowGate-Join-Node: {branch}" if number == RESULT_LINE else f"FlowGate-Join-Line: {number}"
    return f"FlowGate-Attempt: {row['attempt_id']}\n{source}\nFlowGate-Join-Input: {tip}"


def _merge_line(row: dict, found: Target, number: int, branch: str, tip: str) -> tuple[str, object]:
    """Under G, one incoming line -- or one predecessor result by its commit (``RESULT_LINE``: ``branch`` is its node
    key): ``(INTEGRATED, merge commit)``, ``(CONFLICT, merge_id)`` (kept as the group's session), ``(PENDING,
    reason)`` or ``(FAILED, reason)`` -- the boundaries of ``result_merge._merge``."""
    flow_id = row["group_id"]
    lock = git_commit._acquire_group_lock(found.project_id, flow_id, result_merge.HOLDER, no_wait=True)
    if lock is None:
        return PENDING, "git_busy"
    try:
        if result_merge._session_blocks(git.db_git.get_open_session_by_group(flow_id), found.branch):
            return PENDING, "session_busy"
        if git.get_branch_merge_group_claim(flow_id) is not None:
            return PENDING, "git_busy"
        if result_merge._gate_snapshot_reserved(flow_id):
            return PENDING, result_merge.GATE_SNAPSHOT_RESERVED
        root = found.root
        if found.line_no > lines.FIRST_LINE and not root.is_dir():
            # a line worktree the run let go comes back on its branch (G is held); a line with no branch yet (its
            # cards so far worked in no worktree) gets one at its start commit, pinned before G (``integrate``)
            try:
                if lines.reattach(found.project_id, flow_id, found.branch) is None:
                    if not found.start:
                        return FAILED, "line_start_unavailable"
                    lines.ensure(row, found.project_id, found.repo, lines.plan(row), found.start)
            except port.GraphSourceError as exc:
                why = (exc.details or {}).get("reason")
                return FAILED, str(why or "line_worktree_unavailable")
        if not root.is_dir():
            return FAILED, "no_group_worktree"
        if branches.check_git_operation_in_progress(root):
            return PENDING, "session_busy"
        if git._is_ancestor(root, tip, "HEAD"):
            return INTEGRATED, git._rev_parse(root, "HEAD")      # merged already (a retried join)
        if git._dirty(root, include_untracked=False):
            return FAILED, "group_worktree_dirty"
        subject = (f"Merge result of card '{branch}' into {found.branch}" if number == RESULT_LINE
                   else f"Merge line branch '{branch}' into {found.branch}")
        body = _trailer(row, number, tip, branch)
        try:
            files = branches.merge_no_ff(root, tip, subject + "\n\n" + body, branch, found.branch)
        except GitServiceError as exc:
            return FAILED, exc.code
        if not files:
            head = git._rev_parse(root, "HEAD")
            if not head or not git._is_ancestor(root, tip, head):
                return FAILED, "merge_verification_failed"
            return INTEGRATED, head
        # the join stops here: the merge stays in flight as the group's session (the conflict screen), no AI started
        session = conflict.open_tr_conflict_session(
            {"wt_path": root}, kind=result_merge.SESSION_KIND, group_id=flow_id, ledger_row_id=0, doc_id="",
            doc_code="", target_sha=tip, original_sha=None, subject=subject, body=body,
            extra_context={"attempt_id": row["attempt_id"], "node_key": row["node_key"], "run_id": row["run_id"],
                           "result_commit": tip, "auto_resolve_requested": False, "join_card": True,
                           "join_line": number, "join_branch": branch, "join_origin": found.origin(number, branch),
                           **({"line_branch": found.branch} if found.line_no > lines.FIRST_LINE else {})})
        if session is None:
            proc = git._abort_merge(root)
            if proc.returncode != 0 or git._rev_parse(root, "MERGE_HEAD") is not None:
                return FAILED, "merge_abort_failed"          # the merge state stays: a person must clear it
            return PENDING, "session_busy"
        with result_merge._opened_lock:
            result_merge._opened[row["attempt_id"]] = int(session["merge_id"])
        return CONFLICT, int(session["merge_id"])
    finally:
        git_commit._release_group_lock(lock)


def integrate(attempt_id: str) -> str:
    """``result_merge.integrate`` of a join card's ``pending`` attempt (its ``_wake`` / ``_runnable`` judged, its
    ``_after`` follows): the incoming lines merged one by one, then ``finish``. Returns the outcome."""
    row = workspace.attempt(attempt_id)
    node = result_merge._node(row) if row else None
    if not node or node["status"] != "open":
        return SKIPPED
    found = target(row)
    if found.mode == DOCUMENT_ONLY:
        return result_merge._finish(attempt_id, None, (PENDING,))
    if found.reason:
        result_merge._set(attempt_id, FAILED, found.reason, (PENDING,))
        return FAILED
    if found.start:
        # the join card's own line has no branch yet: its number pinned with its first card before the branch is made
        # under G (``lines.reserve``, as a card's preparation does)
        result_merge.with_flow_guard(row["group_id"], lambda: lines.reserve(row))
    expect = (PENDING,)
    for number, branch, tip in remaining(found, row):
        if not _begin(attempt_id, row["group_id"], tip, expect, found.origin(number, branch)):
            if expect == (INTEGRATING,) and result_merge._set(attempt_id, PENDING, PAUSED_REASON, (INTEGRATING,)):
                return PENDING
            return SKIPPED
        expect = (INTEGRATING,)
        recorded = False
        try:
            try:
                status, value = _merge_line(workspace.attempt(attempt_id), found, number, branch, tip)
            except Exception as exc:  # noqa: BLE001 -- the merge ends as failed, never stays integrating
                log.exception("Graph join merge failed attempt=%s line=%s", attempt_id, number)
                status, value = FAILED, type(exc).__name__
            if status == INTEGRATED:
                _record_merges(row, found)
                continue
            if status == CONFLICT:
                result_merge._set(attempt_id, CONFLICT, result_merge.SESSION_REASON + str(value), (INTEGRATING,))
                recorded = True
                # a session closed before its conflict was recorded is settled here, never lost and never twice
                current = workspace.attempt(attempt_id)
                if result_merge._status(current) == CONFLICT and result_merge._merge_id(current) == int(value) \
                        and not result_merge._session_open(int(value)):
                    return result_merge._settle_closed(current, (CONFLICT,))
                return CONFLICT
            result_merge._set(attempt_id, status, str(value), (INTEGRATING,))
            return status
        finally:
            with result_merge._opened_lock:
                merge_id = result_merge._opened.pop(attempt_id, None)
                if merge_id is not None and not recorded:      # its conflict's record raised: the session stays its
                    result_merge._left_open[attempt_id] = (row["group_id"], merge_id)
    return result_merge._finish(attempt_id, None, expect)


# -- the end ------------------------------------------------------------------------------------------------------------

def finish(attempt_id: str, _integrated: Optional[str], expect) -> str:
    """``result_merge._finish`` of a join card's attempt: an incoming line still to merge (a session's commit merged
    one) -> ``pending`` again for the drain (``NEXT_LINE``); a predecessor result still outside the target ->
    ``failed`` (``INPUT_MISSING``, never done); else, in one Flow guard, ``integrated`` with the target's tip as its
    result and the node done (``join_merged``), then the merged lines closed outside the guard."""
    from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
    row = workspace.attempt(attempt_id)
    if not row:
        return SKIPPED
    found = target(row)
    head, merged = None, []
    if found.merges:
        _record_merges(row, found, row.get("result_commit") if result_merge._status(row) == CONFLICT else None)
        if remaining(found, row):
            return PENDING if result_merge._set(attempt_id, PENDING, NEXT_LINE, expect) else SKIPPED
        lost = missing(row, found)
        if lost:
            # never done with a predecessor's result outside its branch: the card shows the failed merge instead
            log.error("Graph join found results outside %s attempt=%s: %s", found.branch, attempt_id, lost)
            extra = {"join_missing": [{"node_key": key, "attempt_id": prior, "commit": sha}
                                      for key, prior, sha in lost]}
            return FAILED if result_merge._set(attempt_id, FAILED, INPUT_MISSING, expect, extra) else SKIPPED
        head = _tip(found.repo, found.branch)
        merged = [number for number, _branch in found.incoming]
    jobs: list = []
    told: dict = {}

    def body() -> str:
        current = workspace.attempt(attempt_id)
        before = result_merge._status(current)
        if not current or current["status"] != "active" or before not in expect:
            return SKIPPED
        run = run_store.run_by_id(current["run_id"])
        # a merge in progress or kept as a session goes on to its end on a stopping run; a pending one only while
        # the run may start one (as ``result_merge._finish``)
        allowed = fencing.OPENING if before == PENDING else (*fencing.OPENING, result_merge.STOPPING)
        if run is None or fencing._status(run["status"]) not in allowed:
            return SKIPPED
        if run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(result_merge._equals(_a.attempt_id, attempt_id), _a.status == "active",
                       sa.func.coalesce(_a.integration_status, "none") == before)
                .values(integration_status="integrated", integration_reason=None, integrated_commit=head,
                        result_commit=sa.func.coalesce(head, _a.result_commit))) != 1:
            raise AssertionError("join card integration changed while finishing")
        documents = line_documents(current["run_id"], current["group_id"], current["revision_no"],
                                   current["node_key"])
        told.update(lines=merged, documents=documents, commit=head)
        result_merge._note(current, INTEGRATED, None, integrated_commit=head, join_lines=merged,
                           join_documents=documents)
        ctx = run_apply.load_context(run_store.run_by_id(current["run_id"]), found.project_id, None, jobs)
        node = result_merge._node(current)
        if node and node["status"] == "open":
            d = result_merge.resolve(ctx.revision, run_apply.read_run_state(ctx), RunEvent(EVENT, current["node_key"]),
                                     result_merge.policies_of(run_store.policy_entries(ctx.run_id)))
            if not d.ignored:
                run_apply.apply_decision(ctx, d, note={"payload": {"join": dict(told)}})
                return INTEGRATED
        log.warning("Graph join found its card no longer open attempt=%s node=%s", attempt_id, current["node_key"])
        run_apply.settle_run(ctx)
        return INTEGRATED

    outcome = result_merge.with_flow_guard(row["group_id"], body)
    run_service.run_jobs(jobs)
    if outcome == INTEGRATED:
        for number in merged:
            if number <= lines.FIRST_LINE:
                continue
            try:
                closed = lines.close_line(found.project_id, row["group_id"], number, found.branch)
            except Exception:  # noqa: BLE001 -- the join stands; the run's end settles the line again
                log.exception("Graph join could not close line %s of %s", number, row["group_id"])
                continue
            if not closed.get("closed"):
                # G / M busy or a changed tree: the run's end (``lines.end_of_run``) closes a merged line again
                log.info("Graph join left line %s of %s open: %s", number, row["group_id"], closed.get("reason"))
    return outcome


# -- the documents a join card hands on ----------------------------------------------------------------------------------

def _graph(record: dict) -> tuple[dict, dict]:
    keys = {n["node_key"] for n in record.get("nodes") or []}
    preds: dict = {}
    for e in record.get("edges") or []:
        if e.get("source") in keys and e.get("target") in keys:
            preds.setdefault(e["target"], []).append(e["source"])
    return {n["node_key"]: n.get("node_type") for n in record.get("nodes") or []}, preds


def _collect(preds: dict, docs: dict, key: str) -> list[str]:
    """The result documents of the lines into ``key``: per incoming arrow (stored order) its source's result document,
    or that of the source's own predecessors when it has none (a confirm card, a join card)."""
    found, seen = [], set()

    def follow(node: str) -> None:
        for source in preds.get(node, ()):
            if source in seen:
                continue
            seen.add(source)
            if docs.get(source):
                found.append(docs[source])
            else:
                follow(source)
    follow(key)
    return list(dict.fromkeys(found))


def line_documents(run_id: str, group_id: str, revision_no, node_key: str) -> list[str]:
    """The result documents of the lines the join card ``node_key`` brings together (``_collect``) in its run."""
    _types, preds = _graph(_run_record(group_id, revision_no))
    docs = {r["node_key"]: r.get("result_doc_id") for r in run_store.node_runs(run_id)}
    return _collect(preds, docs, node_key)


def handed_documents(run_id: Optional[str], node_key: str) -> list[str]:
    """``graph_execution_hooks`` ``join_documents`` (the reference documents of a card's AI start): the line documents
    of every join card and subflow end card right before ``node_key`` in its run's revision, each once; [] for none.
    The first card inside a subflow gets what a card in the subflow card's place would get. Never raises."""
    try:
        run = run_store.run_by_id(run_id) if run_id else None
        if not run:
            return []
        record = _run_record(run["group_id"], run.get("revision_no"))
        types, preds = _graph(record)
        joins = [p for p in subflow.before(node_key, types, preds) if types.get(p) in MERGING_TYPES]
        if not joins:
            return []
        docs = {r["node_key"]: r.get("result_doc_id") for r in run_store.node_runs(run_id)}
        found = [doc for key in joins for doc in _collect(preds, docs, key)]
        return list(dict.fromkeys(found))
    except Exception:  # noqa: BLE001 -- the AI start goes on with the references it had
        log.warning("join documents of %s not read run=%s", node_key, run_id, exc_info=True)
        return []
