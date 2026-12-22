"""Archive record, Git helpers and the preserve body of the reversible Git group archive.

Split out of ``routes_git_archive.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import json
import logging
import pathlib
import re
from typing import Any, Optional

from fastapi.responses import JSONResponse

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.account.settings.repository import system_settings as db_settings
from flowgate.infra.db.connection import now_iso
from flowgate.account.identity.rbac.decorators import _has_permission
from flowgate.delivery.gate.merge import review as git_service


_GIT_ARCHIVE_KEY_PREFIX = "git.archive."
_GIT_ARCHIVE_STATUSES = {"archiving", "archived"}


def _git_archive_key(group_id: str) -> str:
    return f"{_GIT_ARCHIVE_KEY_PREFIX}{group_id}"


def _git_archive_ref_segment(group_id: str) -> str:
    # Refs live in the project-wide base checkout, so the terminal number alone
    # is not unique (default.0001 and fileforge.0001 would overwrite each other).
    # Drop only the project prefix and retain module + group number.
    parts = (group_id or "").split(".")
    group_segment = "_".join(parts[1:] if len(parts) > 1 else parts)
    segment = re.sub(r"[^A-Za-z0-9._-]+", "_", group_segment).strip(".")
    while ".." in segment:
        segment = segment.replace("..", "._.")
    return segment.replace("@{", "_")


def _git_archive_record(group_id: str) -> Optional[dict]:
    raw = db_settings.get_value(_git_archive_key(group_id))
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("group_id") != group_id:
        return None
    return record


def _save_git_archive_record(record: dict, actor_user_id: Optional[str]) -> None:
    db_settings.set_value(
        _git_archive_key(record["group_id"]),
        json.dumps(record, ensure_ascii=False, separators=(",", ":")),
        value_type="json",
        description="FlowGate reversible Git group archive",
        updated_by=actor_user_id,
    )


def _project_git_archives(project_id: str) -> list[dict]:
    items: list[dict] = []
    for row in db_settings.list_settings():
        if not str(row.get("setting_key") or "").startswith(_GIT_ARCHIVE_KEY_PREFIX):
            continue
        try:
            record = json.loads(row.get("setting_value") or "")
        except (TypeError, ValueError):
            continue
        if (
            not isinstance(record, dict)
            or record.get("project_id") != project_id
            or record.get("status") not in _GIT_ARCHIVE_STATUSES
        ):
            continue
        group = db_groups.get_by_id(record.get("group_id") or "")
        enriched = dict(record)
        enriched["title"] = (group or {}).get("title") or record.get("group_id")
        enriched.setdefault("kind", "group_archive")
        enriched.setdefault("consumable", True)
        items.append(enriched)
    # the gate checkpoints - one per confirm round, never consumed - are
    # listed beside the group archives and told apart by ``kind`` (``gate_checkpoint``).
    try:
        from flowgate.delivery.gate.decisions.publish import checkpoints as gate_checkpoints
        items.extend(gate_checkpoints.list_for_project(project_id))
    except Exception:  # noqa: BLE001 — the v0.1 list never fails for the gate rows
        _GATE_ARCHIVE_LOG.warning("gate checkpoints could not be listed for %s", project_id, exc_info=True)
    items.sort(key=lambda item: item.get("archived_at") or "", reverse=True)
    return items


# The logger keeps the name it had in routes.py.
_GATE_ARCHIVE_LOG = logging.getLogger("flowgate.workspace.document.inbox.routes.gate_checkpoints")


def _git_archive_error(
    status: int, code: str, message: str, details: Optional[dict] = None
):
    from flowgate.delivery.gate.merge.review import GitServiceError

    raise GitServiceError(status, code, message, details=details)


def _require_git_archive_group_permission(
    user: dict, group_id: str, permission: str
) -> Optional[JSONResponse]:
    project_id = (group_id or "").split(".", 1)[0]
    if _has_permission(user, permission, project_id):
        return None
    return JSONResponse(
        status_code=403,
        content={"ok": False, "error": {"code": "forbidden", "message": "Forbidden"}},
    )


def _git_archive_run(
    args: list[str], *, cwd: pathlib.Path, code: str, message: str
):
    from flowgate.delivery.gate.merge import review as git_service

    proc = git_service._run_git(args, cwd=cwd)
    if proc.returncode != 0:
        _git_archive_error(
            500, code, f"{message}: {git_service._last_line(proc.stderr)}"
        )
    return proc


def _git_archive_existing_ref(base_root: pathlib.Path, ref_name: str) -> Optional[str]:
    """Return an existing partial-archive ref without treating it as foreign data."""
    from flowgate.delivery.gate.merge import review as git_service

    proc = git_service._run_git(
        ["show-ref", "--verify", "--quiet", ref_name], cwd=base_root
    )
    if proc.returncode == 1:
        return None
    if proc.returncode != 0:
        _git_archive_error(
            500,
            "archive_ref_failed",
            f"could not validate archive ref '{ref_name}': "
            f"{git_service._last_line(proc.stderr)}",
        )
    resolved = _git_archive_run(
        ["rev-parse", "--verify", ref_name],
        cwd=base_root,
        code="archive_ref_failed",
        message=f"could not resolve partial archive ref '{ref_name}'",
    )
    return (resolved.stdout or "").strip() or None


def _emit_git_archive_refresh(project_id: str, group_id: str, operation: str) -> None:
    """Best-effort convergence for group tree, Git slot list, and open tabs."""
    try:
        from flowgate.infra.events.event_types import EventType
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )

        broadcast_event_threadsafe(FlowEvent(
            event_type=EventType.GROUP_VIEW_REFRESH,
            payload={
                "group_id": group_id,
                "reason": f"group_git_archive_{operation}",
            },
            audience="*",
            project=project_id,
            group_id=group_id,
            doc_id=None,
        ))
    except Exception:
        pass
    try:
        from flowgate.delivery.gate.merge import review as git_service

        git_service._emit_pending_changed(project_id, group_id, "none")
    except Exception:
        pass



def _git_archive_line_plan(
    base_root: pathlib.Path, project_name: Optional[str], branch: str, head_sha: str,
    ref_segment: str,
) -> list[dict]:
    """Under M, before anything moves: what the archive must keep of each line branch of
    the Flow branch. The slot release deletes the Flow's line branches and force-removes
    their worktrees with the slot (``_cleanup_line_slots``), so the archive keeps

    * the tip (``refs/flowgate/archive/<segment>/lines/<NN>``) of a line the archived head
      does not hold, and of every line whose work below is kept (restore needs its branch);
    * the uncommitted and untracked files of a live line worktree (``line/<NN>``), stashed
      to ``refs/flowgate/archive/<segment>/line-stash/<NN>`` by ``_git_archive_line_refs``.

    Read only. Refuses (409, nothing moved) a line worktree git cannot be asked about, and
    one with newer changes beside the partial stash of an interrupted archive (as the Flow
    worktree is). Returns the lines to keep, for ``_git_archive_line_refs``."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.git.worktree import service as worktree_names

    listed = _git_archive_run(
        ["for-each-ref", "--format=%(refname:short) %(objectname)",
         worktree_names.line_branch_pattern(branch)],
        cwd=base_root, code="archive_ref_failed", message="could not list the line branches",
    )
    plan: list[dict] = []
    for text in (listed.stdout or "").splitlines():
        name, _sep, tip = text.strip().partition(" ")
        number = worktree_names.line_branch_no(branch, name)
        if number is None or not tip:
            continue
        root = git_service.src_root(project_name, name) if project_name else None
        changed = False
        if root is not None and root.is_dir() and not root.is_symlink():
            kind = git_service._classify_worktree_dir(base_root, root)
            if kind == "unknown":
                _git_archive_error(
                    409, "archive_line_unverifiable",
                    f"the worktree of line branch '{name}' cannot be checked, so its "
                    "uncommitted work cannot be preserved; nothing was archived",
                )
            if kind == "live":
                status_proc = _git_archive_run(
                    ["status", "--porcelain=v1", "-z"], cwd=root,
                    code="archive_status_failed",
                    message=f"could not inspect the line worktree of '{name}'",
                )
                changed = any(item for item in (status_proc.stdout or "").split("\0"))
        stash_ref = f"refs/flowgate/archive/{ref_segment}/line-stash/{number:02d}"
        partial_stash_sha = _git_archive_existing_ref(base_root, stash_ref)
        if partial_stash_sha and changed:
            _git_archive_error(
                409,
                "archive_retry_conflict",
                f"a partial archive stash and newer changes of line branch '{name}' both "
                "exist; commit or otherwise clear the newer changes before retrying",
            )
        held = git_service._is_ancestor(base_root, tip, head_sha) is True
        if held and not changed and not partial_stash_sha:
            continue
        plan.append({
            "branch": name, "tip": tip, "root": root, "changed": changed,
            "ref": f"refs/flowgate/archive/{ref_segment}/lines/{number:02d}",
            "stash_ref": stash_ref, "partial_stash_sha": partial_stash_sha,
        })
    return plan


def _git_archive_line_refs(base_root: pathlib.Path, plan: list[dict], group_id: str) -> list[dict]:
    """Under M, beside the head pin: ``_git_archive_line_plan``'s lines pinned -- the tip,
    and the uncommitted work of a line worktree stashed and pinned (``stash push`` /
    ``update-ref`` / ``stash drop``, the shared stash stack, as for the Flow worktree; a
    partial stash of an interrupted archive is carried forward). ``[{branch, ref, sha}]``,
    plus ``stash_ref`` / ``stash_sha`` for a line with kept work, for the archive record
    (restore makes the branches, and those lines' worktrees, again)."""
    pinned: list[dict] = []
    for line in plan:
        name = line["branch"]
        _git_archive_run(
            ["update-ref", line["ref"], line["tip"]], cwd=base_root,
            code="archive_ref_failed", message=f"could not preserve the line branch '{name}'",
        )
        item = {"branch": name, "ref": line["ref"], "sha": line["tip"]}
        stash_sha = line["partial_stash_sha"]
        if line["changed"]:
            _git_archive_run(
                ["stash", "push", "--include-untracked",
                 "--message", f"flowgate archive {group_id} {name}"],
                cwd=line["root"], code="archive_snapshot_failed",
                message=f"could not preserve the uncommitted changes of line branch '{name}'",
            )
            stash_proc = _git_archive_run(
                ["rev-parse", "--verify", "refs/stash"], cwd=base_root,
                code="archive_snapshot_failed",
                message="could not resolve the preserved line changes",
            )
            stash_sha = (stash_proc.stdout or "").strip()
            _git_archive_run(
                ["update-ref", line["stash_ref"], stash_sha], cwd=base_root,
                code="archive_ref_failed", message="could not pin the preserved line changes",
            )
            _git_archive_run(
                ["stash", "drop", "stash@{0}"], cwd=base_root,
                code="archive_snapshot_failed",
                message="could not release the temporary stash entry",
            )
        if stash_sha:
            item.update(stash_ref=line["stash_ref"], stash_sha=stash_sha)
        pinned.append(item)
    return pinned


def _git_archive_record_lines(record: dict) -> list[dict]:
    """The archive record's pinned line branches (an older record has none)."""
    return [
        item for item in (record.get("line_refs") or [])
        if isinstance(item, dict) and item.get("branch") and item.get("ref") and item.get("sha")
    ]


def _archive_preserve_locked(
    group_id: str, payload: dict, step: Any, *, borrowed: bool = False,
) -> tuple:
    """The archive_preserve body, under the Group's G (job) or inside the approval job
    (``borrowed``). Returns (result, done_writes) -- done_writes runs in the job's
    terminal transaction."""
    from flowgate.delivery.gate.merge import review as git_service

    reason = payload.get("reason")
    actor_user_id = payload.get("actor_user_id")
    group = db_groups.get_by_id(group_id)
    if group is None:
        _git_archive_error(404, "not_found", f"group '{group_id}' not found")
    project_id = group.get("project_id") or group_id.split(".", 1)[0]
    cfg = git_service.db_git.get_config(project_id) or {}
    record = _git_archive_record(group_id)
    state = git_service.db_git.get_state(group_id)
    if record and record.get("status") == "archived":
        if state is not None and state.get("worktree_registered") and not borrowed:
            _git_archive_error(
                409,
                "archive_already_exists",
                f"group '{group_id}' already has a completed archive; "
                "restore or permanently delete it before archiving new work",
            )
        return {**record, "idempotent": True}, None
    if record and record.get("status") != "archiving":
        _git_archive_error(
            409,
            "invalid_state",
            f"archive for '{group_id}' has unsupported status "
            f"'{record.get('status') or 'none'}'",
        )
    if record is None:
        if state is None or not state.get("worktree_registered"):
            _git_archive_error(
                409, "invalid_state",
                f"Git integration is not active for group '{group_id}'",
            )
        base_root, branch, head_sha = git_service.resolve_group_ref(project_id, group_id)
        worktree_root, root_reason = git_service.effective_src_root_ex(project_id, group_id)
        if worktree_root is None:
            _git_archive_error(
                409, "invalid_state",
                f"group worktree is unavailable ({root_reason})",
            )

        ref_segment = _git_archive_ref_segment(group_id)
        head_ref = f"refs/flowgate/archive/{ref_segment}/head"
        stash_ref = f"refs/flowgate/archive/{ref_segment}/stash"
        step.phase("start", plan={
            "branch": branch, "head_sha": head_sha, "head_ref": head_ref,
            "stash_ref": stash_ref, "base_root": str(base_root),
        })
        # refs/stash is one stack for every worktree of the shared gitdir: the whole
        # stash push / pin / drop sequence runs under M (0669 unit 8b).
        with step.m():
            # A module-qualified ref with no archive record can only be this
            # group's interrupted transaction.  Re-pin head to the current
            # branch and carry a completed partial stash forward instead of
            # permanently blocking the group or deleting preserved bytes.
            # Everything that can refuse is read first (the group worktree, then
            # every line worktree), so a refusal leaves every worktree as it was.
            partial_stash_sha = _git_archive_existing_ref(base_root, stash_ref)
            status_proc = _git_archive_run(
                ["status", "--porcelain=v1", "-z"], cwd=worktree_root,
                code="archive_status_failed", message="could not inspect the group worktree",
            )
            changed_entries = [
                item for item in (status_proc.stdout or "").split("\0") if item
            ]
            stash_sha: Optional[str] = partial_stash_sha
            if partial_stash_sha and changed_entries:
                _git_archive_error(
                    409,
                    "archive_retry_conflict",
                    "a partial archive stash and newer worktree changes both exist; "
                    "commit or otherwise clear the newer changes before retrying",
                )
            line_plan = _git_archive_line_plan(
                base_root, git_service._project_name(project_id), branch, head_sha, ref_segment,
            )

            _git_archive_run(
                ["update-ref", head_ref, head_sha], cwd=base_root,
                code="archive_ref_failed", message="could not preserve the group branch",
            )
            line_refs = _git_archive_line_refs(base_root, line_plan, group_id)
            if changed_entries:
                _git_archive_run(
                    [
                        "stash", "push", "--include-untracked",
                        "--message", f"flowgate archive {group_id}",
                    ],
                    cwd=worktree_root,
                    code="archive_snapshot_failed",
                    message="could not preserve uncommitted changes",
                )
                stash_proc = _git_archive_run(
                    ["rev-parse", "--verify", "refs/stash"], cwd=base_root,
                    code="archive_snapshot_failed",
                    message="could not resolve the preserved changes",
                )
                stash_sha = (stash_proc.stdout or "").strip()
                _git_archive_run(
                    ["update-ref", stash_ref, stash_sha], cwd=base_root,
                    code="archive_ref_failed", message="could not pin the preserved changes",
                )
                _git_archive_run(
                    ["stash", "drop", "stash@{0}"], cwd=base_root,
                    code="archive_snapshot_failed",
                    message="could not release the temporary stash entry",
                )

        # ``base_branch`` stays the project base: restore/purge use it to locate
        # the shared base checkout.  The metadata base is the group's recorded
        # scope floor -- measuring against the project base
        # counted a non-base work branch's whole history as this group's commits.
        base_branch = (cfg.get("base_branch") or "main").strip() or "main"
        work_base_ref = None
        work_base_error = None
        base_sha = None
        commit_count = None
        try:
            floor = git_service.resolve_scope_floor(
                project_id, group_id, base_root, state=state, config=cfg,
                head=f"refs/heads/{branch}",
            )
            base_sha = floor["floor_sha"]
            work_base_ref = floor["work_base_ref"]
        except git_service.GitServiceError as exc:
            work_base_ref = git_service.resolve_group_work_base_ref(project_id, group_id)
            work_base_error = exc.code
        if base_sha:
            commits_proc = git_service._run_git(
                ["rev-list", "--count", f"{base_sha}..refs/heads/{branch}"], cwd=base_root
            )
            try:
                commit_count = int((commits_proc.stdout or "0").strip())
            except ValueError:
                commit_count = None

        record = {
            "status": "archiving",
            "project_id": project_id,
            "group_id": group_id,
            "branch": branch,
            "git_status": state.get("status") or "awaiting_choice",
            "base_branch": base_branch,
            "work_base_ref": work_base_ref,
            "work_base_error": work_base_error,
            "reason": re.sub(r"\s+", " ", reason or "").strip()[:500] or None,
            "actor_user_id": actor_user_id,
            "archived_at": now_iso(),
            "base_sha": base_sha,
            "head_sha": head_sha,
            "stash_sha": stash_sha,
            "head_ref": head_ref,
            "stash_ref": stash_ref if stash_sha else None,
            "commit_count": commit_count,
            "changed_file_count": len(changed_entries),
            "line_refs": line_refs,
        }
        _save_git_archive_record(record, actor_user_id)
        step.phase("refs_written", refs={
            head_ref: head_sha, stash_ref: stash_sha,
            **{item["ref"]: item["sha"] for item in line_refs},
            **{item["stash_ref"]: item["stash_sha"] for item in line_refs if item.get("stash_ref")},
        })

    # Existing cleanup handles live, missing, and half-removed worktrees.  It
    # is safe to force-discard because the named refs now own every byte.
    # Approval-coupled archive keeps its slot until the AC/root commit.
    if not borrowed:
        state = git_service.db_git.get_state(group_id)
        if state is not None and state.get("worktree_registered"):
            # worktree remove + branch delete: shared gitdir metadata, under M.
            with step.m():
                released = git_service._cleanup_group_slot(
                    project_id, group_id, force_discard=True
                )
            if not released:
                _git_archive_error(
                    500, "archive_cleanup_failed",
                    "the archive refs are safe, but the worktree could not be released; retry",
                )
        if payload.get("flow_folders"):
            # The Flow archive: what the slot release left of the Flow's folder (a stray
            # ``line/<NN>``, ``work``, the emptied number folder) goes in this job too, under
            # its M -- a busy M parks the job like any other step, nothing is skipped. A
            # live line worktree with work in it is never forced (its work was stashed above).
            from flowgate.delivery.gate.merge import flow_folders as flow_folder_cleanup

            project_name = git_service._project_name(project_id)
            if project_name and record.get("branch"):
                with step.m():
                    flow_folder_cleanup.remove(
                        project_name, record["branch"], git_service._base_root_of(project_id),
                    )
        step.phase("workspace_done")

    # Do not soft-delete the group row. The document tree fetches project
    # documents independently of active groups, so deleting only the group
    # turned every retained document into a visible "Uncategorized" orphan.
    # Final-approved groups already use the explorer's normal hidden toggle;
    # the archive record and inactive Git slot are the archive source of truth.
    record = {**record, "status": "archived"}

    def done_writes() -> None:
        # Manual archive preserves the existing immediate teardown and neutral status.
        if not borrowed and git_service.db_git.get_state(group_id) is not None:
            git_service.db_git.set_status(group_id, "none")
        _save_git_archive_record(record, actor_user_id)

    return record, done_writes
