"""The Git step of a rewind that moves branches: back up, lay again, move, undo, or put everything back.

``apply`` runs the phases of ``branch_move`` on the ``started`` plan (``targets``, ``commits``, ``drop``, ``moves``,
``upstream``) under the group's G and answers as ``git_revert.apply`` does, with ``map`` (each commit laid again: old -> new) and
``placed`` (each commit taken out: what stands in its place) when it is done. It is repeated after a server stop: the
journal tells how far it came, and each phase leaves alone what it already did.

* back up: the tip of every branch in a hidden ref that is never deleted;
* replay: the new commits as objects (``replay``); their ids go to the journal before any branch moves, and from then on
  the journal is the truth. A change that does not fit stops here: its branch stands at the commit before it, the merged
  files and the conflict's index entries are in its worktree and the conflict window opens (``_park``). The window's
  commit makes the new commit (``commit_resolution``) and the replay goes on;
* move: index and files, then the ref. A line branch its join deleted is made again;
* revert: the commits left to undo, branch by branch (``git_revert.apply_in``);
* give up: a step that cannot be done, or a conflict somebody gave up, brings every branch back to the tip it had, and
  only then is the operation ``blocked``. The journal tells so before the first branch goes back, so a stop in between
  never goes forward again.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from flowgate.delivery.gate.merge import review as git
from flowgate.delivery.report.reflection import store as reflections
from flowgate.flow.graph.run.execution import lines
from flowgate.flow.graph.time_machine import branch_move as contract, git_revert, journal, pulls, replay
from flowgate.flow.graph.time_machine.git_revert import (
    BLOCKED, CONFLICT, CONTEXT_KEY, DEFERRED, OK, STEP_MOVE, GitReadError, _Refused, _changes, _delete, _failed,
    _hash_worktree, _head, _index_entries, _journal, _lines, _mark, _marker, _pre_of, _put, _raw, _restore_pre,
    _run_raw, _set_index, _subject, _tree_entry, _unkeep, _unmark, _wt_state,
)
from flowgate.infra.db.connection import now_iso

log = logging.getLogger(__name__)

REF_LOG = "flowgate: graph time machine"


class Unexpected(Exception):
    """A branch or a worktree is not as the operation left it."""


def _tip(repo, branch: str) -> Optional[str]:
    return git._rev_parse(repo, f"refs/heads/{branch}^{{commit}}") if git._ref_exists(repo, "refs/heads/" + branch) \
        else None


def _tree(repo, rev: str) -> str:
    return _raw(repo, ["rev-parse", rev + "^{tree}"]).decode("ascii").strip()


def _set_ref(repo, branch: str, new: str, old: str) -> None:
    _raw(repo, ["update-ref", "-m", REF_LOG, "refs/heads/" + branch, new, old])


def _content(root, raw: bytes) -> Optional[tuple[str, str]]:
    """``(mode, blob)`` of a file as it is in the worktree; None when absent, a directory never matches."""
    state = _wt_state(root, raw)
    if state is None:
        return None
    return (state[0], _hash_worktree(root, raw, state[0])) if state[0] != "dir" else ("dir", "")


def _put_back_leftovers(root, revs: list[str]) -> None:
    """The files a switch between ``revs`` wrote before it was cut off get the content the index has again. A file with
    any other content is somebody's and stays."""
    changed = [(raw, True) for raw in _raw(root, ["diff-files", "--name-only", "-z"]).split(b"\0") if raw]
    changed += [(raw, False) for raw in _raw(root, ["ls-files", "-o", "-z", "--exclude-standard"]).split(b"\0") if raw]
    for raw, tracked in changed:
        entries = [_tree_entry(root, rev, raw) for rev in revs]
        if not tracked and not any(entries):
            continue
        if _content(root, raw) not in entries:
            continue
        index = _index_entries(root, raw)
        if index:
            _put(root, raw, index[0][0], index[0][1])
        else:
            _delete(root, raw)


def _checkout(root, want: str, others: list[str]) -> None:
    """The index and the files become those of ``want``; a change of somebody else that is in the way raises."""
    _run_raw(root, ["update-index", "-q", "--refresh"])
    target, index = _tree(root, want), _raw(root, ["write-tree"]).decode("ascii").strip()
    revs = [want, *others]
    if index != target:
        switch = ["read-tree", "-m", "-u", index, target]
        if _run_raw(root, switch).returncode != 0:
            _put_back_leftovers(root, revs)
            _raw(root, switch)
        return
    _put_back_leftovers(root, revs)


class _Work:
    def __init__(self, session: dict, flow_id: str, run_id: str, operation_id: str, plan: dict,
                 record: Callable[..., None], resume: bool):
        self.session, self.flow_id, self.run_id, self.operation_id = session, flow_id, run_id, operation_id
        self.repo, self.plan, self.record, self.resume = Path(session["wt_path"]), plan, record, resume
        self.moves = [dict(move) for move in plan["moves"]]
        self.dropped = set(plan["drop"])
        self.map: dict[str, str] = {}
        self.placed: dict[str, str] = {}
        self.heads: set[str] = set()            # where a branch stood while a conflict was open
        self.entries = journal.entries(run_id, operation_id)
        self.commits: Optional[replay.Span] = None

    # -- the branches ------------------------------------------------------------------------------------------------

    def root_of(self, move: dict) -> Optional[Path]:
        """The worktree the branch is checked out in, None when it has none now."""
        if move["line_no"] <= lines.FIRST_LINE:
            return self.repo
        root = lines.line_root(self.session["project_id"], move["branch"])
        there = root.is_dir() and git._worktree_link_ok(root) and lines._on_branch(root, move["branch"])
        return root if there else None

    def attached(self, move: dict) -> Path:
        if move["line_no"] <= lines.FIRST_LINE:
            return self.repo
        return lines.attach(self.repo, lines.line_root(self.session["project_id"], move["branch"]), move["branch"])

    def known(self, move: dict) -> set[str]:
        """Every commit this operation may have put the branch on, but its own reverts."""
        return {sha for sha in (move["old_tip"], move["start_tip"], move["new_tip"]) if sha} | set(self.map.values()) \
            | set(self.placed.values()) | self.heads

    def point(self, move: dict, new: str) -> None:
        """The branch and its worktree go to ``new``: files first, then the ref, so that a stop between them is seen."""
        tip = _tip(self.repo, move["branch"])
        if tip == new:
            return
        if tip is None:
            if move["old_tip"]:
                raise Unexpected("branch_missing")
            _set_ref(self.repo, move["branch"], new, "")
            return
        if tip not in self.known(move):
            raise Unexpected("branch_moved")
        root = self.root_of(move)
        if root is not None:
            _checkout(root, new, [tip])
        _set_ref(self.repo, move["branch"], new, tip)

    # -- the phases --------------------------------------------------------------------------------------------------

    def go(self) -> dict:
        given_up = self.read_journal()
        given_up = self.settle_marker() or given_up
        if given_up:
            return self.give_up(given_up)
        self.back_up()
        parked = self.lay_again()
        if parked:
            return parked
        self.move()
        return self.revert()

    def read_journal(self) -> Optional[str]:
        """What ``replayed`` entries tell; the reason when the operation was being put back already."""
        given_up = None
        for entry in self.entries:
            if entry.get("operation_status") != contract.REPLAYED:
                continue
            self.map, self.placed = dict(entry.get("map") or {}), dict(entry.get("placed") or {})
            self.moves = [dict(move) for move in entry.get("moves") or self.moves]
            if entry.get("conflict_at"):
                self.heads.add(entry["conflict_at"]["head"])
            given_up = entry.get("giving_up") or given_up
        return given_up

    def note(self, **extra) -> None:
        self.record(contract.REPLAYED, map=self.map, placed=self.placed, moves=self.moves, **extra)

    def settle_marker(self) -> Optional[str]:
        """A conflict of the replay whose window is closed: resolved -> its new commit is taken; else given up."""
        for move in self.moves:
            root = self.root_of(move)
            step = _marker(root, self.operation_id) if root is not None else None
            if step is None or step.get("kind") != STEP_MOVE:
                continue
            if not step.get("resolved"):
                _restore_pre(root, step.get("pre") or [])
                _unmark(root, self.operation_id)
                return "conflict_aborted"
            _finish_resolution(root, step)
            self.map[step["commit"]] = step["resolved"]
            self.note(conflict_at=None)
            _unmark(root, self.operation_id)
        return None

    def back_up(self) -> None:
        for move in self.moves:
            if not move["backup_ref"]:
                continue
            kept = git._rev_parse(self.repo, move["backup_ref"]) if git._ref_exists(self.repo, move["backup_ref"]) \
                else None
            if kept is None:
                _raw(self.repo, ["update-ref", "-m", REF_LOG, move["backup_ref"], move["old_tip"], ""])
            elif kept != move["old_tip"]:
                raise Unexpected("backup_conflict")

    def span(self) -> replay.Span:
        if self.commits is None:
            self.commits = replay.span(self.repo, [move["start_tip"] for move in self.moves], self.dropped,
                                       pulls.bases(self.plan["targets"]), self.plan.get("upstream") or ())
        return self.commits

    def lay_again(self) -> Optional[dict]:
        """The new commits, recorded. The answer of a parked conflict when one does not fit."""
        replay.verify(self.repo, self.span(), self.dropped, self.map)
        if all(move["new_tip"] for move in self.moves):
            return None
        names = dict(self.map)
        conflict = replay.lay(self.repo, self.span(), self.dropped, names)
        self.map = {old: new for old, new in names.items() if old not in self.dropped}
        self.placed = {old: new for old, new in names.items() if old in self.dropped}
        if conflict:
            return self.park(conflict)
        for move in self.moves:
            move["new_tip"] = names.get(move["start_tip"], move["start_tip"])
        self.note(conflict_at=None)
        return None

    def move(self) -> None:
        if journal.last(self.entries, contract.MOVED):
            return
        for move in self.moves:
            self.point(move, move["new_tip"])
        self.record(contract.MOVED, moves=self.moves)

    def revert(self) -> dict:
        applied = journal.last(self.entries, journal.GIT_APPLIED) or {}
        recorded = [r for r in applied.get("reverts") or () if isinstance(r, dict)]
        names = {**self.placed, **self.map}
        inputs = [{**item, "input_commit": names.get(item.get("input_commit"), item.get("input_commit"))}
                  for item in self.plan.get("integration_head_inputs") or ()]
        reverts: list[dict] = []
        left = [(move, [c for c in self.plan["commits"] if c["branch"] == move["branch"]]) for move in self.moves]
        left = [(move, commits) for move, commits in left if commits]
        for at, (move, commits) in enumerate(left):
            named = {c["commit_sha"] for c in commits}
            line = {"line_branch": move["branch"]} if move["line_no"] > lines.FIRST_LINE else {}
            outcome = git_revert.apply_in(
                {**self.session, "wt_path": self.attached(move), **line}, self.flow_id, self.operation_id, commits,
                recorded=[r for r in recorded if r.get("commit_sha") in named], resume=self.resume,
                integration_head_inputs=inputs, context={"run_id": self.run_id})
            if outcome["status"] == CONFLICT:
                later = [{"node_key": c["node_key"], "commit_sha": c["commit_sha"]}
                         for _move, commits in left[at + 1:] for c in commits]
                return {**outcome, "reverts": reverts + (outcome.get("reverts") or []),
                        "pending": (outcome.get("pending") or []) + later}
            if outcome["status"] == BLOCKED:
                told = {k: outcome[k] for k in ("commit_sha", "node_key") if outcome.get(k)}
                return self.give_up(outcome.get("reason") or "restore_blocked", **told)
            if outcome["status"] != OK:
                return outcome
            reverts += outcome["reverts"]
        return {"status": OK, "reverts": reverts, "pre_head": self.moves[0]["old_tip"], "map": self.map,
                "placed": self.placed, "moves": self.moves}

    # -- a conflict of the replay ------------------------------------------------------------------------------------

    def card_of(self, commit_sha: str) -> dict:
        for row in reflections.group_rows(self.flow_id) if reflections.available() else ():
            if row["commit_sha"] == commit_sha and row["node_key"]:
                return {"node_key": row["node_key"], "attempt_id": row["attempt_id"]}
        return {"node_key": self.plan["node_key"], "attempt_id": None}

    def park(self, conflict: replay.Conflict) -> dict:
        """The branch stands at the commit before the conflict, the change that fits is in its worktree and the files
        that do not are unmerged index entries only (the window reads those; the file keeps its content)."""
        from flowgate.delivery.gate.merge.conflict import open_tr_conflict_session
        onto, sha = conflict.parents[0], conflict.commit
        move = next(m for m in self.moves if replay.reaches(self.span(), m["start_tip"], sha))
        self.heads.add(onto)
        self.note(conflict_at={"commit": sha, "branch": move["branch"], "head": onto})
        self.point(move, onto)
        root = self.attached(move)
        try:
            pre = put_down(root, self.operation_id, conflict)
        except _Refused as refused:
            return self.give_up(refused.code, commit_sha=sha)
        card = self.card_of(sha)
        line = {"line_branch": move["branch"]} if move["line_no"] > lines.FIRST_LINE else {}
        parked = open_tr_conflict_session(
            {**self.session, "wt_path": root}, kind=git.db_git.SESSION_KIND_TR_REAPPLY, group_id=self.flow_id,
            ledger_row_id=0, doc_id="", doc_code=str(card["node_key"] or ""), target_sha=sha, original_sha=sha,
            subject=_subject(root, sha), body="",
            extra_context={CONTEXT_KEY: {"operation_id": self.operation_id, "flow_id": self.flow_id,
                                         "run_id": self.run_id, "commit_sha": sha, "move": True, **card}, **line})
        if not parked:
            _restore_pre(root, pre)
            _unmark(root, self.operation_id)
            return self.give_up("conflict_not_parked", commit_sha=sha)
        return {"status": CONFLICT, "reason": "conflict", "commit_sha": sha, "reverts": [],
                "conflict_session": {"merge_id": parked["merge_id"], "files": parked["files"], "commit_sha": sha,
                                     "node_key": card["node_key"]},
                "pending": [{"node_key": c["node_key"], "commit_sha": c["commit_sha"]} for c in self.plan["commits"]]}

    # -- putting everything back -------------------------------------------------------------------------------------

    def give_up(self, reason: str, **told) -> dict:
        self.note(conflict_at=None, giving_up=reason)
        made: set[str] = set()
        for move in self.moves:
            made |= self.restore(move)
        try:                                            # what it committed is on no branch any more
            for row in reflections.group_rows(self.flow_id) if made and reflections.available() else ():
                if row["commit_sha"] in made:
                    reflections.mark_removed(row["id"], self.operation_id, now_iso())
        except Exception:  # noqa: BLE001 -- the branches are back; the reads tell the same from Git
            log.warning("Graph Time Machine could not mark its own commits operation=%s", self.operation_id,
                        exc_info=True)
        return {"status": BLOCKED, "reason": reason, "compensated": True, "reverts": [], **told,
                "restored": [{key: move[key] for key in ("branch", "old_tip", "backup_ref")} for move in self.moves]}

    def restore(self, move: dict) -> set[str]:
        """The branch and its worktree as they were. Returns the commits of the operation that leave the branch."""
        tip, old = _tip(self.repo, move["branch"]), move["old_tip"]
        root = self.root_of(move)
        if tip is None and old is None:
            return set()
        if tip is None:
            raise Unexpected("branch_missing")
        if root is not None:
            step = _marker(root, self.operation_id)
            if step is not None and _head(root) == step.get("head"):
                _restore_pre(root, step.get("pre") or [])
            _unmark(root, self.operation_id)
            _unkeep(root, self.operation_id)
        made = set()
        if tip not in self.known(move):
            base = move["new_tip"] or move["start_tip"]
            made = set(_lines(self.repo, ["rev-list", tip, "^" + base]))
            own = {sha for sha, _trailers in _journal(root, self.operation_id)} if root is not None else set()
            if made - own:
                raise Unexpected("branch_moved")
        if old is None:
            if root is not None and not lines._remove_worktree(self.repo, root):
                raise Unexpected("worktree_changed")
            _raw(self.repo, ["update-ref", "-d", "refs/heads/" + move["branch"], tip])
            return made
        if root is not None:
            _checkout(root, old, [sha for sha in (tip, move["new_tip"]) if sha])
        if tip != old:
            _set_ref(self.repo, move["branch"], old, tip)
        return made


def put_down(root, operation_id: str, conflict: replay.Conflict, *, message: Optional[str] = None) -> list[dict]:
    """The change that does not fit, laid on HEAD (``conflict.parents[0]``) for the conflict window: what fits of it is
    written, the files that do not are unmerged index entries only. Noted in the step before anything is written.
    ``message``: of the commit the window makes, else the original's. Returns what the paths held before."""
    onto = conflict.parents[0]
    fits = [(raw, new) for raw, _old, new in _changes(root, onto, conflict.tree) if raw not in conflict.stages]
    pre = [_pre_of(root, raw) for raw in [*(raw for raw, _new in fits), *conflict.stages]]
    _mark(root, operation_id, {"kind": STEP_MOVE, "commit": conflict.commit, "head": onto, "parents": conflict.parents,
                               "pre": pre, **({"message": message} if message else {})})
    for raw, new in fits:
        if new:
            _put(root, raw, *new)
        else:
            _delete(root, raw)
    for raw, stages in conflict.stages.items():
        _set_index(root, raw, stages)
    _raw(root, ["update-ref", "REVERT_HEAD", conflict.commit])      # in flight for the sweeps and gates, as a revert's
    return pre


def _finish_resolution(root, step: dict) -> None:
    """The branch goes on to the resolved commit, whose files and index are there already. Idempotent."""
    if _head(root) == step["head"] != step["resolved"]:
        _raw(root, ["update-ref", "-m", REF_LOG, "HEAD", step["resolved"], step["head"]])
    _run_raw(root, ["update-ref", "-d", "REVERT_HEAD"])


def commit_resolution(root, operation_id: str, step: dict, tree: str) -> str:
    """The conflict window's commit of a parked replay: the original commit again with the resolved ``tree``. It is
    noted in the step before the branch moves: nobody could make it a second time."""
    made = replay.recommit(root, step["commit"], tree, step["parents"], step.get("message"))
    step = {**step, "resolved": made}
    _mark(root, operation_id, step)
    _finish_resolution(root, step)
    return made


def apply(flow_id: str, run_id: str, operation_id: str, plan: dict, *, record: Callable[..., None],
          resume: bool = False, session: Optional[dict] = None) -> dict:
    """Outside every Flow guard and DB transaction. ``record``: one journal entry (``status, **extra``). ``session``:
    the Git session the checks before the start were made in; it is closed here. See ``git_revert.apply`` for the answer."""
    if session is None:
        opened = git.open_cancel_session(flow_id, [], owned_dirt=git_revert._admit)
        if not opened.get("ok"):
            return {"status": DEFERRED if resume else BLOCKED, "reason": opened.get("blocked_reason"),
                    "sub": opened.get("block_sub"), "compensated": False, "reverts": []}
        session = opened["session"]
    work = None
    try:
        work = _Work(session, flow_id, run_id, operation_id, plan, record, resume)
        try:
            return work.go()
        except (GitReadError, Unexpected, replay.Unverified, git_revert._Refused) as exc:
            log.warning("Graph Time Machine cannot go on operation=%s: %s", operation_id, exc, exc_info=True)
            return work.give_up(str(exc)[:200] or type(exc).__name__)
    except Exception as exc:  # noqa: BLE001 -- the state is unknown: a partial failure, taken up again at the start
        log.exception("Graph Time Machine branch move failed flow=%s operation=%s", flow_id, operation_id)
        return _failed("git_error", [], cause=f"{type(exc).__name__}: {exc}"[:500])
    finally:
        git.close_cancel_session(session)
