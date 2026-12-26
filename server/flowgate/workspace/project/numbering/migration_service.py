"""Digit-width change reformat service.

Enqueue jobs into the numbering_jobs queue, and process them serially with a single worker.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import json
import shutil
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.project.repository import numbering_jobs as db_jobs
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.workspace.project.numbering.id_formatter import reformat_code
from flowgate.workspace.project.numbering.verify import verify_id_widths

_JST = timezone(timedelta(hours=9))
_worker_lock = threading.Lock()

_g = tables.groups.c
_sg = tables.sub_groups.c
_d = tables.documents.c


def _equals(column, value: Any):
    """``column = value`` of a nullable column (SQLite: a TEXT PRIMARY KEY too). A missing value matches no row
    (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


# ── Enqueue ───────────────────────────────────────────────────────────────────

def enqueue_reformat(
    project_id: str,
    requested_by: str,
    target: str,
    from_width: int,
    to_width: int,
) -> dict:
    """Add a digit-width change job to the numbering_jobs queue.

    Parameters
    ----------
    project_id : str
    requested_by : str
        Requesting user_id.
    target : str
        'group' | 'subgroup' | 'document'
    from_width : int
        Current digit width.
    to_width : int
        Digit width after the change.
    """
    if target not in ("group", "subgroup", "document"):
        raise ValueError(f"target must be one of 'group'/'subgroup'/'document': {target!r}")
    if from_width == to_width:
        raise ValueError("from_width and to_width are the same.")
    return db_jobs.create({
        "project_id": project_id,
        "requested_by": requested_by,
        "target": target,
        "from_width": from_width,
        "to_width": to_width,
        "status": "queued",
    })


# ── Execute reformat ──────────────────────────────────────────────────────────

def _backup_db_snapshot(project_id: str, backup_dir: Path) -> Path:
    """Save a snapshot of id_counter, groups, sub_groups, and documents as JSON."""
    store = get_store()
    snapshot = {
        "groups": store._fetch_all(
            sa.select(tables.groups).where(_g.project_id == project_id)
        ),
        "sub_groups": store._fetch_all(
            sa.select(tables.sub_groups)
            .join(tables.groups, _sg.group_id == _g.group_id)
            .where(_g.project_id == project_id)
        ),
        "documents": store._fetch_all(
            sa.select(tables.documents).where(_d.project_id == project_id)
        ),
        "id_counter": store._fetch_all(
            sa.select(tables.id_counter).where(tables.id_counter.c.project_id == project_id)
        ),
    }
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(_JST).strftime("%Y%m%d_%H%M%S")
    snap_path = backup_dir / f"snapshot_{project_id}_{ts}.json"
    document_write_ports.write_gate("paths", [snap_path], lambda: snap_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"))
    return snap_path


def _new_renames() -> dict:
    return {"group": {}, "subgroup": {}, "document": {}, "moves": []}


def _restore_moves(project_id: str, renames: dict) -> None:
    from flowgate.infra.storage import filesystem as fs

    def move_back():
        for src, dst in reversed(renames["moves"]):
            if dst.exists() and not src.exists():
                fs.safe_rename(dst, src)

    document_write_ports.write_gate("project", project_id, move_back)


def _restore_from_snapshot(snapshot_path: Path, renames: Optional[dict] = None) -> None:
    """Restore group, subgroup, and document codes from the backup JSON."""
    store = get_store()
    data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    renames = renames or _new_renames()

    with document_write_ports.write_gate("inventory", "scope", "restore_numbering", snapshot=data,
                                          renames=renames["document"]):
        for grp in data.get("groups", []):
            current = renames["group"].get(grp["group_id"], grp["group_id"])
            store._execute(
                sa.update(tables.groups).where(_equals(_g.group_id, current))
                .values(group_id=grp["group_id"], updated_at=now_iso())
            )
        for sg in data.get("sub_groups", []):
            current = renames["subgroup"].get(sg["sub_group_id"], sg["sub_group_id"])
            store._execute(
                sa.update(tables.sub_groups).where(_equals(_sg.sub_group_id, current))
                .values(sub_group_id=sg["sub_group_id"], updated_at=now_iso())
            )
        for doc in data.get("documents", []):
            current = renames["document"].get(doc["doc_id"], doc["doc_id"])
            store._execute(
                sa.update(tables.documents).where(_d.doc_id == current)
                .values(doc_id=doc["doc_id"], file_path=doc.get("file_path"), updated_at=now_iso())
            )


def _apply_reformat(
    project_id: str,
    target: str,
    from_width: int,
    to_width: int,
    renames: Optional[dict] = None,
) -> int:
    """Reformat DB codes and filesystem paths to the new digit width.

    Returns
    -------
    int
        Number of changed entities.
    """
    return document_write_ports.write_gate("project", project_id,
        lambda: _apply_non_card_reformat(project_id, target, from_width, to_width, renames))


def _apply_non_card_reformat(project_id, target, from_width, to_width, renames=None):
    from flowgate.infra.storage import filesystem as fs

    store = get_store()
    affected = 0
    if renames is None:
        renames = _new_renames()

    if target == "group":
        rows = store._fetch_all(
            sa.select(_g.group_id).where(_g.project_id == project_id)
        )
        for row in rows:
            old_id = row["group_id"]
            if not old_id.isdigit():
                continue
            new_id = reformat_code(old_id, to_width, "group")
            if old_id == new_id:
                continue
            store._execute(
                sa.update(tables.groups).where(_equals(_g.group_id, old_id))
                .values(group_id=new_id, updated_at=now_iso())
            )
            renames["group"][old_id] = new_id
            # Rename in the filesystem
            from flowgate.infra.storage.paths import project_root as get_proj_root
            src = get_proj_root(project_id) / old_id
            dst = get_proj_root(project_id) / new_id
            if src.exists():
                fs.safe_rename(src, dst)
                renames["moves"].append((src, dst))
            affected += 1

    elif target == "subgroup":
        rows = store._fetch_all(
            sa.select(_sg.sub_group_id, _sg.group_id)
            .join(tables.groups, _sg.group_id == _g.group_id)
            .where(_g.project_id == project_id)
        )
        for row in rows:
            old_id = row["sub_group_id"]
            numeric = old_id.split("-")[-1] if "-" in old_id else old_id
            if not numeric.isdigit():
                continue
            new_numeric = reformat_code(numeric, to_width, "subgroup")
            prefix = old_id[: -len(numeric)] if old_id.endswith(numeric) else ""
            new_id = prefix + new_numeric
            if old_id == new_id:
                continue
            store._execute(
                sa.update(tables.sub_groups).where(_equals(_sg.sub_group_id, old_id))
                .values(sub_group_id=new_id, updated_at=now_iso())
            )
            renames["subgroup"][old_id] = new_id
            affected += 1

    elif target == "document":
        import re
        rows = store._fetch_all(
            sa.select(_d.doc_id, _d.file_path).where(_d.project_id == project_id)
        )
        for row in rows:
            old_id = row["doc_id"]
            from flowgate.workspace.document.core.type_code import DOC_ID_TAIL_RE
            m = DOC_ID_TAIL_RE.search(old_id.upper())
            if not m:
                continue
            prefix, numeric, type_code = old_id[:m.start()+1], m['seq'], m['type']
            if len(numeric) == to_width:
                continue
            new_numeric = str(int(numeric)).zfill(to_width)
            new_id = f"{prefix}{new_numeric}-{type_code}"

            old_path = row.get("file_path")
            new_path: Optional[str] = None
            if old_path:
                # file_path is persisted relative: resolve to an
                # absolute Path for the rename, then re-store the new value relative.
                from flowgate.infra.storage.paths import resolve_storage_path, to_storage_relative
                resolved_old = resolve_storage_path(old_path, project_id)
                src = resolved_old if resolved_old is not None else Path(old_path)
                new_fname = re.sub(r'\d+', lambda mo: str(int(mo.group(0))).zfill(to_width), src.name, count=1)
                dst = src.parent / new_fname
                new_path = to_storage_relative(dst, project_id)
                if src.exists():
                    fs.safe_rename(src, dst)
                    renames["moves"].append((src, dst))

            store._execute(
                sa.update(tables.documents).where(_d.doc_id == old_id)
                .values(doc_id=new_id, file_path=new_path, updated_at=now_iso())
            )
            renames["document"][old_id] = new_id
            affected += 1

    return affected


# ── Worker ────────────────────────────────────────────────────────────────────

def process_job(job_id: int, backup_dir: Optional[Path] = None) -> dict:
    """Process a single numbering job.

    1. Backup (DB snapshot + file tree)
    2. DB UPDATE (reformat)
    3. Validation
    4. Recovery on failure

    Returns
    -------
    dict
        Completed numbering_job row.
    """
    job = db_jobs.get_by_id(job_id)
    if job is None:
        raise ValueError(f"job_id={job_id} not found")
    if job["status"] != "queued":
        raise RuntimeError(f"job_id={job_id} status={job['status']!r}: not queued")

    project_id = job["project_id"]

    # Ensure a single worker per project
    with _worker_lock:
        db_jobs.update(job_id, {"status": "running", "started_at": now_iso()})

        # 1. Backup (a folder that cannot be resolved ends the job as failed, like a failed snapshot)
        try:
            if backup_dir is None:
                from flowgate.infra.storage import paths as storage_paths

                backup_dir = Path(storage_paths.get_storage_root()) / "_backup" / "numbering"
            snap_path = _backup_db_snapshot(project_id, backup_dir)
        except Exception as exc:
            return db_jobs.update(job_id, {
                "status": "failed",
                "error_message": f"Backup failed: {exc}"[:500],
                "finished_at": now_iso(),
            })

        # 2. Reformat
        renames = _new_renames()
        try:
            affected = _apply_reformat(
                project_id,
                job["target"],
                job["from_width"],
                job["to_width"],
                renames,
            )

            # 3. Validation
            report = verify_id_widths(project_id)
            if not report.ok:
                raise RuntimeError(
                    f"Validation failed: width_mismatches={report.width_mismatches}"
                )

            return db_jobs.update(job_id, {
                "status": "succeeded",
                "affected_count": affected,
                "finished_at": now_iso(),
            })

        except Exception as exc:
            # 4. Recovery
            try:
                _restore_moves(project_id, renames)
            except Exception:
                pass
            try:
                _restore_from_snapshot(snap_path, renames)
            except Exception:
                pass

            return db_jobs.update(job_id, {
                "status": "failed",
                "error_message": str(exc)[:500],
                "finished_at": now_iso(),
            })


def run_pending_jobs(project_id: str, backup_dir: Optional[Path] = None) -> list[dict]:
    """Process all queued jobs for the project."""
    jobs = db_jobs.list_by_project(project_id, status="queued")
    results = []
    for job in reversed(jobs):  # Process oldest first
        results.append(process_job(job["id"], backup_dir=backup_dir))
    return results
