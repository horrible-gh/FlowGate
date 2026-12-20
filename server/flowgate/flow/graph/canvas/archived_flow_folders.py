"""Archived Flows whose folders were left behind, and their explicit cleanup.

Before the Flow archive cleaned up the Flow's source (``flow_archive``), archiving changed only the mark: an archived
Flow can still hold, under ``src/<project>/flows/<module>/<number>/``, its ``flow`` worktree, ``line/<NN>`` folders and
``work``. Per project:

- ``scan`` (``GET /projects/{project_id}/archived-flow-folders``): read only -- nothing is settled, pinned, moved or
  deleted. Every archived Flow with something left of its folder, what would go (``folders``) and how (``mode``):

  * ``preserve`` -- the Flow still has a live worktree, or an interrupted archive preserve (archive record
    ``archiving``): the Git archive preserve pins its work to ``refs/flowgate/archive/...`` (uncommitted files of the
    Flow and line worktrees to the stash refs), releases the slot (the ``flow`` and line worktrees, the branches) and
    removes the rest of the folder, as the Flow archive does (``_archive_group_git(..., flow_folders=True)``);
  * ``sweep`` -- nothing is left to pin (the archive record is complete, or there is no live worktree): only
    ``flow_folders.remove`` under M (a live line worktree with uncommitted work stays, and so does anything unknown).

  A ``sweep`` never touches the ``flow`` worktree: what is there is listed in ``kept`` (its files are in no archive
  ref -- the archive record is complete, or there is no live worktree, so no preserve would pin them). A Flow
  with work in progress (``archive_eligibility``), an archive or restore under way (``archive_in_progress``), --
  ``preserve`` -- no Git integration (``git_disabled``), or -- ``sweep`` -- nothing left but that ``flow`` worktree
  (``flow_worktree_left``) is listed ``skipped`` with its ``reason`` and never touched.

- ``clean`` (``POST .../archived-flow-folders/cleanup`` with ``confirm: true``): only on that explicit request, for
  the Flows named in ``flow_ids`` (or every listed one). Each Flow is judged again in its Flow guard. ``preserve`` runs
  in an archive transition marked ``cleanup`` (a restore is refused meanwhile; the Flow stays archived whatever the
  outcome); a preserve that fails deletes nothing -- the slot is released and the folders removed only after every
  byte is pinned -- and is answered ``failed`` with its code; one waiting for a lock is answered ``queued`` and ends in
  the Runner. ``sweep`` judges the mark again under M, so a Flow restored meanwhile is left alone. A Flow that
  cannot be judged or cleaned (any error) is answered ``failed`` and the next Flow goes on.

An archived Flow is one archived on its own or one of an archived Group (``group_archive``), including a Group archived
before the Group archive cleaned up its Flows: only the Group's mark changed, the Flow's own did not
(``group_mark_only``). Its cleanup first makes it a member of the Group archive (``group_archive.adopt``: its own mark
and the Group's member list), so the Group restore brings back what the cleanup pins.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

from flowgate.flow.graph.canvas import canvas as canvas_service, flow_archive, group_archive
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.workspace.project.repository import groups

_log = logging.getLogger(__name__)

PRESERVE = "preserve"
SWEEP = "sweep"
FLOW_LEFT = "flow_worktree_left"
_FIELDS = ("flow_id", "title", "branch", "mode", "folders", "kept", "group_mark_only")


def _folders():
    from flowgate.delivery.gate.merge import flow_folders
    return flow_folders


def _git_on(project_id: str) -> bool:
    cfg = flow_archive._git().db_git.get_config(project_id or "")
    return bool(cfg and cfg.get("enabled"))


def _archived(project_id: str) -> list[dict]:
    """The Flows archived on their own or with their Group."""
    shelved = group_archive.archived_groups(project_id)
    return [group for group in groups.list_groups(project_id)
            if group.get("archived_at") is not None or group.get("module") in shelved]


def _plan(group: dict) -> Optional[dict]:
    """The cleanup plan of one archived Flow; None when nothing of its folder is left. Read only."""
    flow_id = group["group_id"]
    project_id = group.get("project_id") or ""
    git_service = flow_archive._git()
    archive = flow_archive._git_archive()
    record = archive._git_archive_record(flow_id)
    status = (record or {}).get("status")
    if status not in archive._GIT_ARCHIVE_STATUSES:
        record, status = None, None
    state = git_service.db_git.get_state(flow_id) or {}
    branch = ((record or {}).get("branch") or state.get("branch") or "").strip()
    project_name = git_service._project_name(project_id)
    if not branch or not project_name:
        return None                            # no Flow branch: no folder of its own to find
    marker = flow_archive._transition(flow_id)
    live = bool(state.get("worktree_registered")) and flow_archive._source_branch(group) is not None
    preserve = flow_archive._is_cleanup(marker) or status == "archiving" or (status is None and live)
    folders = _folders().leftovers(project_name, branch, git_service._base_root_of(project_id),
                                   force=preserve, include_flow=preserve)
    flow = None if preserve else _folders().flow_worktree(project_name, branch)
    kept = [str(flow)] if flow is not None else []   # a sweep leaves it: its files are in no archive ref
    if not folders and not kept:
        return None
    reason = None
    if marker is not None and not flow_archive._is_cleanup(marker):
        reason = "archive_in_progress"
    elif preserve and not _git_on(project_id):
        reason = "git_disabled"
    else:
        eligibility = flow_archive.archive_eligibility(flow_id)
        if not eligibility["eligible"]:
            reason = eligibility["reason"]
    if reason is None and not folders:
        reason = FLOW_LEFT                     # only the flow worktree is left, and nothing may remove it
    return {"flow_id": flow_id, "title": group.get("title"), "branch": branch,
            "mode": PRESERVE if preserve else SWEEP, "folders": [str(path) for path in folders], "kept": kept,
            "group_mark_only": group.get("archived_at") is None, "skipped": reason is not None, "reason": reason}


def _unreadable(group: dict) -> dict:
    return {"flow_id": group["group_id"], "title": group.get("title"), "branch": None, "mode": None,
            "folders": [], "kept": [], "group_mark_only": group.get("archived_at") is None, "skipped": True,
            "reason": "unreadable"}


def scan(project_id: str) -> dict:
    """Every archived Flow of the project with something left of its folder. Changes nothing."""
    flows = []
    for group in _archived(project_id):
        try:
            plan = _plan(group)
        except Exception:  # noqa: BLE001 -- one unreadable Flow does not hide the others
            _log.warning("archived flow folders of %s could not be listed", group["group_id"], exc_info=True)
            plan = _unreadable(group)
        if plan is not None:
            flows.append(plan)
    return {"project_id": project_id, "flows": flows}


# ── the explicit cleanup ─────────────────────────────────────────────────────

def parse_cleanup(body: Any) -> tuple[Optional[list[str]], list[dict]]:
    """``{"confirm": true, "flow_ids": [...]?}`` -> (flow_ids, or None for every listed Flow when the field is left
    out, errors). An explicit ``"flow_ids": null`` is an error like any other non-list."""
    if not isinstance(body, dict):
        return None, [{"field": "body", "reason": "not_object"}]
    errors = [{"field": key, "reason": "unknown_field"} for key in sorted(set(body) - {"confirm", "flow_ids"})]
    if body.get("confirm") is not True:
        errors.append({"field": "confirm", "reason": "must_be_true"})
    if "flow_ids" not in body:
        return None, errors                    # left out: every listed Flow
    flow_ids = body["flow_ids"]                # present: a non-empty list of ids, never null (null is not "every")
    if (not isinstance(flow_ids, list) or not flow_ids
            or not all(isinstance(item, str) and item for item in flow_ids)):
        errors.append({"field": "flow_ids", "reason": "not_nonempty_string_list"})
        return None, errors
    return list(dict.fromkeys(flow_ids)), errors


def _decide(flow_id: str, actor: str) -> dict:
    """In the Flow guard: the plan judged again; a Flow archived only with its Group becomes a member of the Group
    archive (``group_archive.adopt``); a ``preserve`` begins its cleanup transition here (a restore is refused from
    now on)."""
    group = canvas_service.load_flow(flow_id)
    if group.get("archived_at") is None and group.get("module") not in group_archive.archived_groups(
            group.get("project_id") or ""):
        return {"flow_id": flow_id, "title": group.get("title"), "outcome": "skipped", "reason": "not_archived"}
    plan = _plan(group)
    if plan is None:
        return {"flow_id": flow_id, "title": group.get("title"), "outcome": "nothing_left"}
    if plan["skipped"]:
        return {**plan, "outcome": "skipped"}
    if group.get("archived_at") is None:
        reason = group_archive.adopt(group, actor)
        if reason is not None:
            return {**plan, "skipped": True, "reason": reason, "outcome": "skipped"}
    if plan["mode"] == PRESERVE and flow_archive._transition(flow_id) is None:
        flow_archive._begin(flow_id, flow_archive.ARCHIVE, actor, cleanup=True)
    return {**plan, "outcome": "run"}


def _sweep(flow_id: str, project_id: str, branch: str) -> Optional[str]:
    """Under M: the mark and the transition judged again, then ``flow_folders.remove`` (never forced). Returns the
    reason it was left alone, else None."""
    from flowgate.infra.git.locks import manager as locks
    git_service = flow_archive._git()
    ctx = locks.new_context("req")
    held = locks.acquire("M", project_id, holder_kind="worktree_cleanup", ctx=ctx)
    if not held.ok:
        raise GraphApiError(409, "git_busy", {"flow_id": flow_id, **locks.outcome_details(held)})
    try:
        if not groups.is_archived(flow_id):
            return "not_archived"
        if flow_archive._transition(flow_id) is not None:
            return "archive_in_progress"
        _folders().remove(git_service._project_name(project_id), branch, git_service._base_root_of(project_id))
        return None
    finally:
        locks.release(ctx, held.lock_key)


def _left(project_id: str, branch: str) -> list[str]:
    """Everything still left of the Flow's folder (the ``flow`` worktree and kept line worktrees included)."""
    git_service = flow_archive._git()
    return [str(path) for path in _folders().leftovers(
        git_service._project_name(project_id), branch, git_service._base_root_of(project_id),
        force=True, include_flow=True)]


def _run(decided: dict, project_id: str, actor: str) -> dict:
    """Outside every guard: the plan's cleanup, answered per Flow."""
    flow_id = decided["flow_id"]
    out = {key: decided.get(key) for key in _FIELDS}
    try:
        if decided["mode"] == PRESERVE:
            flow_archive._drive(flow_id, flow_archive.ARCHIVE, actor)
        else:
            reason = _sweep(flow_id, project_id, decided["branch"])
            if reason is not None:
                return {**out, "outcome": "skipped", "reason": reason}
    except GraphApiError as exc:
        if exc.params.get("queued"):
            return {**out, "outcome": "queued", "reason": exc.code, "job_id": exc.params.get("job_id")}
        return {**out, "outcome": "failed", "reason": exc.code}
    except Exception:  # noqa: BLE001 -- the next Flow goes on; this one is answered failed
        _log.warning("archived flow folders of %s could not be cleaned", flow_id, exc_info=True)
        return {**out, "outcome": "failed", "reason": "internal_error"}
    left = _left(project_id, decided["branch"])
    return {**out, "outcome": "cleaned" if not left else "partial", "left": left}


def _clean_one(flow_id: str, project_id: str, actor: str) -> dict:
    """One Flow: judged again in its guard, then cleaned outside it. A refusal of the guard (``GraphApiError``) is
    answered ``skipped``; any other error is raised to ``clean``, which answers that Flow ``failed``."""
    try:
        decided = with_flow_guard(flow_id, lambda: _decide(flow_id, actor))
    except GraphApiError as exc:
        return {"flow_id": flow_id, "outcome": "skipped", "reason": exc.code}
    if decided["outcome"] != "run":
        return decided
    return _run(decided, project_id, actor)


def clean(project_id: str, actor: str, flow_ids: Optional[Iterable[str]] = None) -> dict:
    """The explicit cleanup of the listed archived Flows (``flow_ids``) or of every one with something left."""
    targets = [group["group_id"] for group in _archived(project_id)] if flow_ids is None else list(flow_ids)
    known = {group["group_id"] for group in groups.list_groups(project_id)}
    results = []
    for flow_id in targets:
        if flow_id not in known:
            results.append({"flow_id": flow_id, "outcome": "skipped", "reason": "not_found"})
            continue
        try:
            result = _clean_one(flow_id, project_id, actor)
        except Exception:  # noqa: BLE001 -- one Flow that cannot be judged or cleaned never stops the next
            _log.warning("archived flow folders of %s could not be cleaned", flow_id, exc_info=True)
            result = {"flow_id": flow_id, "outcome": "failed", "reason": "internal_error"}
        if result["outcome"] != "nothing_left" or flow_ids is not None:
            results.append(result)
    return {"project_id": project_id, "flows": results}
