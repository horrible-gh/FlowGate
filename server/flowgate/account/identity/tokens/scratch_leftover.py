"""Token scratch the ordinary retention rules leave: a moved storage, an owner that cannot be confirmed, a project the
database no longer has.

A folder is judged under its journal lock, right before the delete:

* a lease or a run of this process uses it, its token is still usable, or a check fails: it stays
* an ended token of the folder's project that the manifest agrees with: counted from the end of the token, also when
  ``scratch_path`` names an earlier place of the storage
* otherwise the owner cannot be confirmed: counted from the newest change anywhere in the folder

Only a real directory named like a token id, directly in a token root and reached through no link, is deleted.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import scratch as token_scratch
from flowgate.account.settings.system import scratch_retention
from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage import paths as storage_paths

_log = logging.getLogger(__name__)


def _manifest_agrees(token_id: str, row: dict, folder: Path, name: str, ended: datetime) -> bool:
    """The manifest names the row's token and project, and the folder lies in that project's place. Where the
    storage was when the manifest was written is not compared."""
    path = folder / token_scratch.MANIFEST_NAME
    try:
        if token_scratch._unsafe_link(path) or not path.is_file():
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    created = token_scratch._timestamp(data.get("created_at"))
    return (data.get("schema") == token_scratch.MANIFEST_SCHEMA and data.get("owner") == "flowgate.token"
            and data.get("token_id") == token_id and data.get("project_id") == row.get("project")
            and created is not None and created <= ended
            and token_scratch._folder_name(row["project"]) == name)


def _verdict(token_id: str, folder: Path, name: str, now: datetime) -> str:
    if token_scratch._referenced(None, token_id, folder.resolve(strict=True)):
        return "in_use"
    ended = None
    row = db_tokens.get_by_id(token_id)
    if row is not None:
        terminal = token_scratch._row_ended_at(row, now)
        if terminal is None:
            return "token_usable"
        if _manifest_agrees(token_id, row, folder, name, terminal):
            ended = terminal
    if ended is None:
        ended = datetime.fromtimestamp(storage_fs.newest_mtime(folder), timezone.utc)
    if now - ended < scratch_retention.effective_retention():
        return "retention_active"
    return "eligible"


def delete_leftover(lock_project: str, name: str, folder: Path, chain: tuple[Path, ...]) -> bool:
    """Delete ``folder`` of the project folder ``name`` when it may go. ``chain`` runs from the storage root to the
    token root; ``lock_project`` keys the journal lock and any delete record of the token."""
    token_id = folder.name
    owner = token_scratch.JOURNAL_OWNER
    try:
        if token_scratch._checked_child(lock_project, token_id, folder, chain) is None:
            return False
        with storage_fs.journal_lock(owner, lock_project, token_id, interprocess=False):
            with storage_fs.journal_file_lock(owner, lock_project, token_id):
                if _verdict(token_id, folder, name, datetime.now(timezone.utc)) != "eligible":
                    return False
                storage_fs.remove_managed_tree(folder, chain[-1])
                # A record of an earlier delete that could not be finished has nothing left to resume.
                storage_fs.remove_journal(owner, lock_project, token_id)
    except Exception as exc:
        token_scratch._log_failure("leftover_delete", token_id, exc)
        return False
    _log.info("token scratch deleted: id=%s reason=leftover", token_id)
    return True


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def sweep_unlisted(project_ids: list[str]) -> None:
    """Judge the token scratch no project's own sweep visits: folders of deleted or renamed projects, in the global
    storage root and in every root a listed project has of its own. The ``work/_*`` folders hold kept records and
    are not entered."""
    visited: set[str] = set()
    storage = storage_paths.get_storage_root()
    storages = {_path_key(storage): storage}
    for project_id in project_ids:
        try:
            own = storage_paths.get_storage_root(project_id)
            storages.setdefault(_path_key(own), own)
            visited.update(_path_key(chain[-1]) for chain in token_scratch._chains(project_id))
        except Exception:  # its folders are judged here by the same rules
            _log.warning("token scratch sweep failed for unlisted folders", exc_info=True)
    for storage in storages.values():
        _sweep_storage(storage, visited)


def _sweep_storage(storage: Path, visited: set[str]) -> None:
    for layout in token_scratch._LAYOUTS:
        earlier = layout == token_scratch._LAYOUTS[1]
        parents = [storage]
        for part in layout:
            parents.append(parents[-1] / part)
        if any(token_scratch._unsafe_link(part) for part in parents):
            continue  # absent, or a link: nothing below it is touched
        try:
            roots = [path for path in parents[-1].iterdir()
                     if _path_key(path) not in visited and not (earlier and path.name.startswith("_"))]
        except OSError:
            _log.warning("token scratch sweep failed for unlisted folders", exc_info=True)
            continue
        for root in roots:
            try:
                if token_scratch._unsafe_link(root) or not root.is_dir():
                    continue
                for child in list(root.iterdir()):
                    delete_leftover(root.name, root.name, child, (*parents, root))
                if earlier:
                    storage_fs.remove_if_empty(root)  # nothing is made there any more
            except Exception:
                _log.warning("token scratch sweep failed for unlisted folders", exc_info=True)
