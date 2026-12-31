"""Run scratch the ordinary retention rules leave: a moved storage, an owner that cannot be confirmed, a project the
database no longer has.

A folder is judged under its journal lock, right before the delete:

* in use (a run this process tracks, a lease, an unfinished AI evaluation), or a check that fails: it stays
* a finished run record that agrees with the manifest and the folder's project: counted from the end of that run,
  also when ``scratch_path`` names an earlier place of the storage
* otherwise the owner cannot be confirmed: counted from the newest change anywhere in the folder

Only a real directory named like a run id, directly in a scratch root and reached through no link, is deleted.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from flowgate.ai.evaluation.repository import ai_evaluations as db_ai_evaluations
from flowgate.ai.invoke.engine import run_scratch
from flowgate.ai.invoke.engine.runtime_seam import _svc, logger
from flowgate.ai.invoke.repository import ai_invoke_runs as db_ai_invoke_runs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.ai.invoke.repository import project_ai_leases as db_project_ai_leases
from flowgate.account.settings.system import scratch_retention
from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage import paths as storage_paths
from flowgate.workspace.project.repository import projects as db_projects


def _in_use(run_id: str, folder: Path) -> bool:
    """Raises when one of the checks cannot be made."""
    service = _svc()
    if service.is_run_live(run_id):
        return True
    if (db_group_ai_leases.get_by_run_id(run_id) is not None
            or db_project_ai_leases.get_by_run_id(run_id) is not None
            or db_ai_evaluations.active_by_scratch_ref(run_id) is not None):
        return True
    with service._runs_lock:
        runs = list(service._runs.values())
    target = folder.resolve(strict=True)
    for run in runs:
        if run.get("status") == "finished":
            continue
        for stored in (run.get("scratch_dir"), run.get("token_scratch_dir")):
            if stored:
                used = Path(stored).resolve(strict=False)
                if used == target or target in used.parents:
                    return True
    return False


def _folder_name(project_id: str) -> str:
    project = db_projects.get_by_id(project_id)
    return run_scratch._sanitize_project_name(project["project_name"] if project else project_id)


def _manifest_of(folder: Path) -> Optional[dict]:
    path = folder / run_scratch.SCRATCH_MANIFEST_NAME
    if _svc()._is_reparse_or_symlink(path) or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _confirmed_end(run_id: str, row: Optional[dict], folder: Path, name: str) -> Optional[datetime]:
    """When the run ended, if its record, the manifest and the folder's project agree; else None."""
    manifest = _manifest_of(folder)
    if row is None or manifest is None:
        return None
    if (manifest.get("schema") != run_scratch.SCRATCH_MANIFEST_SCHEMA
            or manifest.get("owner") != "flowgate.ai-invoke"
            or manifest.get("run_id") != run_id
            or manifest.get("project_id") != row.get("project_id")
            or manifest.get("execution_nonce") != row.get("execution_nonce")
            or _folder_name(row["project_id"]) != name):
        return None
    finished = run_scratch._aware_time(row.get("finished_at"))
    completed = run_scratch._aware_time(manifest.get("completed_at"))
    return max(finished, completed) if finished and completed else finished


def _verdict(run_id: str, folder: Path, name: str, now: datetime) -> str:
    if _in_use(run_id, folder):
        return "in_use"
    row = db_ai_invoke_runs.get(run_id)
    if row is not None and row.get("status") != "finished":
        return "run_not_finished"
    ended = _confirmed_end(run_id, row, folder, name)
    if ended is None:
        ended = datetime.fromtimestamp(storage_fs.newest_mtime(folder), timezone.utc)
    if now - ended < scratch_retention.effective_retention():
        return "retention_active"
    return "eligible"


def delete_leftover(lock_project: str, name: str, folder: Path, chain: tuple[Path, ...],
                    now: datetime) -> tuple[bool, str]:
    """Delete ``folder`` of the project folder ``name`` when it may go. ``chain`` runs from the storage root to the
    scratch root; ``lock_project`` keys the journal lock and any delete record of the run."""
    run_id = folder.name
    if not run_scratch._RUN_ID_RE.fullmatch(run_id):
        return False, "invalid_run_id"
    try:
        root = chain[-1]
        if (any(_svc()._is_reparse_or_symlink(part) for part in (*chain[1:], folder)) or not folder.is_dir()
                or folder.resolve(strict=True).parent != root.resolve(strict=True)):
            return False, "not_managed_directory"
        with storage_fs.journal_lock("ai-run", lock_project, run_id):
            reason = _verdict(run_id, folder, name, now)
            if reason != "eligible":
                return False, reason
            storage_fs.remove_managed_tree(folder, root)
            # A record of an earlier delete that could not be finished has nothing left to resume.
            storage_fs.remove_journal("ai-run", lock_project, run_id)
    except Exception as exc:
        run_scratch._scratch_delete_failure(run_id, "leftover_delete", exc)
        return False, "delete_failed"
    logger.info("ai-invoke scratch %s", json.dumps(
        {"run_id": run_id, "action": "deleted", "reason": "leftover"}, ensure_ascii=True))
    return True, "deleted"


def sweep_unlisted(owners: list[str]) -> None:
    """Judge the run scratch of project folders no per-owner sweep visits: those of deleted or renamed projects, and
    those left in another storage root than the project uses now. ``owners`` are the ids that are swept by owner."""
    visited: set[str] = set()
    storages = {storage_paths.get_storage_root()}
    for owner in owners:
        try:
            chains = run_scratch._scratch_chains(owner)
        except Exception as exc:  # its folders are judged here by the same rules
            run_scratch._scratch_delete_failure("", "unlisted_sweep", exc)
            continue
        for chain in chains:
            storages.add(chain[0])
            visited.add(run_scratch._scratch_path_key(chain[-1]))
    now = datetime.now(timezone.utc)
    for storage in storages:
        for layout in run_scratch._SCRATCH_LAYOUTS:
            parents = [storage]
            for part in layout:
                parents.append(parents[-1] / part)
            if any(_svc()._is_reparse_or_symlink(part) for part in parents[1:]):
                continue  # absent, or a link: nothing below it is touched
            try:
                roots = [path for path in parents[-1].iterdir()
                         if run_scratch._scratch_path_key(path) not in visited]
            except OSError as exc:
                run_scratch._scratch_delete_failure("", "unlisted_sweep", exc)
                continue
            for root in roots:
                try:
                    if _svc()._is_reparse_or_symlink(root) or not root.is_dir():
                        continue
                    for child in list(root.iterdir()):
                        delete_leftover(root.name, root.name, child, (*parents, root), now)
                    if layout == ("scratch",):
                        storage_fs.remove_if_empty(root)  # nothing is made there any more
                except Exception as exc:
                    run_scratch._scratch_delete_failure("", "unlisted_sweep", exc)
