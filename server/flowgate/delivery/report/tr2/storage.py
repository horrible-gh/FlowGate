"""Where a TR2 body is stored: the canonical file and its atomic write, the revision
snapshot files, and the source root the proposal's targets are read from.

Split out of ``service.py``, which imports every name here back, so
``flowgate.delivery.report.tr2.service`` still exports them. ``service`` is on an import-time
cycle: this module must not import it, and its module-level imports must not lead back
into that cycle either.
"""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

from flowgate.flow.graph.ports import card_document_ports as document_write_ports
from flowgate.infra.storage import paths as storage_paths
from flowgate.delivery.report.tr2.spec import Tr2ValidationError, dumps, parse

# The logger of ``service.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.delivery.report.tr2.service")

DOCUMENT_FILENAME = "document.json"
REVISIONS_DIRNAME = "revisions"


def canonical_path_for_doc(doc: dict) -> Path:
    group_id = doc["group_id"]
    doc_id = doc["doc_id"]
    code = doc_id[len(group_id)+1:] if doc_id.startswith(group_id+".") else doc_id
    return storage_paths.document_path(doc["project_id"], group_id, code, DOCUMENT_FILENAME,
                                       module=doc.get("module") or "none",
                                       branch=doc.get("branch") or "main")


def load_body(path) -> dict:
    return parse(Path(path).read_text(encoding="utf-8"))


def canonical_relative_path(doc: dict) -> str:
    return storage_paths.to_storage_relative(canonical_path_for_doc(doc), doc["project_id"])


def _same_storage_path(stored, expected: str) -> bool:
    return str(stored or "").replace("\\", "/").strip() == expected.replace("\\", "/")


def _registered_at_canonical(doc: dict, expected: str) -> bool:
    stored = doc.get("file_path")
    if _same_storage_path(stored, expected):
        return True
    # Older rows may hold an absolute or /storage/-prefixed spelling of the same file.
    resolved = storage_paths.resolve_storage_path(stored or "", doc["project_id"]) if stored else None
    return resolved is not None and resolved.resolve() == canonical_path_for_doc(doc).resolve()


def _write_bytes_atomically(path, content: bytes) -> None:
    with document_write_ports.write_paths([path]):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".tr2-", suffix=".json", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)


def write_body_atomically(path, body: dict) -> None:
    _write_bytes_atomically(path, dumps(body).encode("utf-8"))


# every way the source root can be missing, by who can fix it. Git on: the
# group worktree is not usable YET (still provisioning, or provisioning lost a lock race) -
# a retry or a synchronous ensure can fix it. Git off: src/<project_name>/branches/<branch> is not
# there and nothing in FlowGate creates it - only an operator can, so it is not retryable.
SOURCE_ROOT_ERROR_CODES = frozenset({
    "tr2_git_unavailable", "tr2_source_root_missing", "tr2_worktree_provision_failed",
})


def resolve_source_root(project_id: str, group_id: str) -> Path:
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.workspace.project.repository import projects as db_projects
    root, reason = git_service.effective_src_root_ex(project_id, group_id)
    if root is not None:
        return Path(root)
    if reason != git_service.SRC_ROOT_INTEGRATION_OFF:
        # The internal SRC_ROOT_* name says which git-state check failed; operators read it
        # in the log. The response carries only the public enum.
        log.info("TR2 source root unavailable for %s: %s", group_id, reason)
        raise Tr2ValidationError("tr2_git_unavailable", "source_root",
                                 {"reason": "worktree_provisioning"})
    project = db_projects.get_by_id(project_id)
    name = (project or {}).get("project_name")
    if not name:
        raise Tr2ValidationError("tr2_source_root_missing", "source_root",
                                 {"reason": "project_name_missing"})
    settings = db_projects.get_settings(project_id) or {}
    root = storage_paths.src_root(name, settings.get("branch") or "main").resolve()
    if not root.is_dir():
        raise Tr2ValidationError("tr2_source_root_missing", "source_root",
                                 {"reason": "project_source_missing"})
    return root


def ensure_source_root(project_id: str, group_id: str, module: str | None = None) -> Path:
    """The source root a new TR2 needs, provisioning the group worktree if it is not ready.

    (RC1-a): the worktree a decide starts asynchronously may not exist yet,
    or its provisioning may have lost the project git lock (``provision_error=git_busy``)
    and never been retried. Creation used to trust that async result and fail. It now runs
    the same idempotent ``ensure_worktree`` the remote-write and AI-invoke gates use, once,
    synchronously, and only then decides. Called BEFORE anything is reserved or written,
    so a refusal leaves no document, slot, file or revision behind.

    Git off (RC1-b) is never provisioned here: FlowGate does not create a project's source
    directory, so a missing one is reported as ``tr2_source_root_missing`` (not retryable).
    """
    from flowgate.delivery.gate.merge import review as git_service
    try:
        return resolve_source_root(project_id, group_id)
    except Tr2ValidationError as exc:
        if exc.code != "tr2_git_unavailable":
            raise
    outcome = git_service.ensure_worktree(
        project_id, module or git_service._module_of(group_id), group_id,
        trigger="tr2_create",
    )
    if outcome == "ok":
        try:
            return resolve_source_root(project_id, group_id)
        except Tr2ValidationError:
            pass
    try:
        state = git_service.db_git.get_state(group_id) or {}
    except Exception:  # noqa: BLE001 - the state only refines the reason
        state = {}
    provision_error = str(state.get("provision_error") or "")
    try:
        merge_claim = git_service.get_branch_merge_group_claim(group_id)
    except Exception:  # noqa: BLE001 - the claim only refines the reason
        merge_claim = None
    if merge_claim is not None:
        raise Tr2ValidationError("tr2_git_unavailable", "source_root",
                                 {"reason": "branch_merge_active"})
    if provision_error == "git_busy":
        raise Tr2ValidationError("tr2_git_unavailable", "source_root", {"reason": "git_busy"})
    if outcome == "ok" or not provision_error:
        raise Tr2ValidationError("tr2_git_unavailable", "source_root",
                                 {"reason": "worktree_provisioning"})
    # The provisioning error can be Git stderr with host paths: the log keeps it, the
    # response carries only the public reason.
    log.warning("TR2 create: worktree provisioning failed for %s: %s", group_id,
                 provision_error[:500])
    raise Tr2ValidationError("tr2_worktree_provision_failed", "source_root",
                             {"reason": "worktree_provision_failed"})


def revisions_dir(doc: dict) -> Path:
    return canonical_path_for_doc(doc).parent / REVISIONS_DIRNAME


def snapshot_path(doc: dict, revision_no: int) -> Path:
    return revisions_dir(doc) / f"{doc['doc_id']}.r{int(revision_no)}.json"


def _snapshot_rows(doc: dict) -> list[dict]:
    from flowgate.workspace.document.repository import document_revisions as db_revisions
    rows = []
    for row in db_revisions.list_by_doc(doc["doc_id"]):
        backup = str(row.get("backup_path") or "").replace("\\", "/")
        if backup.endswith(f"/{REVISIONS_DIRNAME}/{doc['doc_id']}.r{row.get('revision_no')}.json"):
            rows.append(row)
    return rows


def _snapshot_row(doc: dict, revision_no: int) -> dict | None:
    return next((row for row in _snapshot_rows(doc)
                 if int(row.get("revision_no") or -1) == int(revision_no)), None)


def _raw_current(doc: dict) -> tuple[bytes | None, str | None]:
    """Whatever bytes are still stored for the current body, canonical file first."""
    candidates = [canonical_path_for_doc(doc)]
    registered = storage_paths.resolve_storage_path(doc.get("file_path") or "", doc["project_id"]) \
        if doc.get("file_path") else None
    if registered is not None and registered not in candidates:
        candidates.append(registered)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.read_bytes(), candidate.name
        except OSError:
            continue
    return None, None
