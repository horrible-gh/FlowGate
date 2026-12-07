"""AI attachment upload requests waiting for a person's decision.

A request is taken in through the intake service the HTTP transport uses after it has resolved
the run token (``create_from_stream``). The requester is the card worker of a run that already
ended: a request is bound to its run only through audit columns, so no live run is needed.
Needs ``store`` (which brings ``storage_root``); the Flow must hold at least one document.

    create_request(flow)                                   # aimed at the Flow's own attachments
    create_request(flow, node_key=key, target={"node_key": key})   # a legacy card target
    tamper_staged_file(row, data); drop_staged_file(row); link_staged_dir(row, elsewhere)
    close_flow(flow, "archived" | "deleted")
"""
from __future__ import annotations

import io
import itertools
from pathlib import Path

_runs = itertools.count(1)


def create_request(flow: dict, *, data: bytes = b"hello report\n", filename: str = "report.md",
                   note: str | None = None, requested_by: dict | None = None,
                   node_key: str | None = None, target: dict | None = None, run_id: str | None = None) -> dict:
    """Stage one file and return the stored request row (raises the service's ``RequestError`` on a refusal).

    ``node_key`` is the requesting card worker's own card; ``target`` is sent as the request's target;
    ``run_id`` reuses one run for several requests."""
    from flowgate.workspace.document.attachments.requests import service

    run_id = run_id or f"aiv_seed_{next(_runs):06d}"
    requester = service.Requester(
        origin="card", project_id=flow["project_id"], flow_id=flow["group_id"], token_id=f"tok_{run_id}",
        ai_run_id=run_id, issued_to=(requested_by or {}).get("user_id"), provider_name="seed-provider",
        source_doc_id=None, node_key=node_key,
    )
    meta: dict = {"note": note} if note else {}
    if target is not None:
        meta["target"] = target
    return service.create_from_stream(requester, meta, filename, io.BytesIO(data).read)


def drop_staged_file(row: dict) -> None:
    """Remove the staged copy of a pending request, as a disk clean-up outside the server would."""
    from flowgate.workspace.document.attachments.requests import service

    service.staged_file(row).unlink()


def tamper_staged_file(row: dict, data: bytes) -> None:
    """Overwrite the staged copy of a pending request with other bytes, as a writer outside the server would."""
    from flowgate.workspace.document.attachments.requests import service

    service.staged_file(row).write_bytes(data)


def link_staged_dir(row: dict, elsewhere: Path) -> None:
    """Move the request's staging folder to ``elsewhere`` and leave a symbolic link in its place."""
    from flowgate.workspace.document.attachments.requests import service

    folder = service.staging_root(row["project_id"]) / row["request_id"]
    folder.rename(elsewhere)
    folder.symlink_to(elsewhere, target_is_directory=True)


def close_flow(flow: dict, how: str = "archived") -> None:
    """Archive (display archive) or soft-delete the Flow row."""
    from flowgate.infra.db.connection import now_iso
    from flowgate.workspace.project.repository import groups

    if how == "archived":
        groups.set_archive(flow["group_id"], True, "seed")
    else:
        groups.update(flow["group_id"], {"deleted_at": now_iso()})
