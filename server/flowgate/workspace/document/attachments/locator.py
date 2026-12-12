"""The single gate every attachment path goes through.

Path assembly is centralized in ``resolve_attach_dir`` and
``resolve_registered_attachment`` so routes cannot bypass a guard or expose an absolute path.

The ``tree_routes`` download guard cannot be reused wholesale: its
resolver is built on the project source root and git worktrees and has no concept of a
storage room, a registry row, or per-document ownership. Nothing in this module imports
``tree_routes``. What IS shared is the per-component symlink check idea from
``_seal_under_root``, rewritten here against the storage jail.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from flowgate.infra.storage import paths as storage_paths

from flowgate.workspace.document.attachments.errors import AttachmentError
from flowgate.workspace.document.attachments.naming import has_forbidden_name_chars, sanitize_path_component
from flowgate.workspace.document.attachments.registry import registry_get

_DRIVE_RE = storage_paths._DRIVE_RE  # same drive-letter test the storage layer already uses


def within_storage_jail(path: Path, project_id: Optional[str]) -> bool:
    """The storage-jail test, bound at call time instead of at import time.

    directive 5 told this package to reuse the storage jail through a
    PUBLIC name, so 0060 added the wrapper ``within_allowed_roots()`` to ``storage/paths.py``
    and called it from here. That is still the binding we want — it names the reuse boundary
    instead of reaching into ``_within_allowed_roots``.

    What it cost: the wrapper is a NEW symbol in a shared file this group does not own, while
    this whole package is new. A deployment that carries this package next to an OLDER
    ``paths.py`` — which is exactly what the dev preview was running — has no such attribute,
    and ``storage_paths.within_allowed_roots(...)`` raised ``AttributeError`` on the very
    first upload::

        2026-08-15 19:43:00 [ERROR][attachments] upload failed: AttributeError
          File ".../attachments/locator.py", line 90, in resolve_attach_dir
            if not storage_paths.within_allowed_roots(room, project_id):
        AttributeError: module 'flowgate.infra.storage.paths' has no attribute
                        'within_allowed_roots'

    That is the bare ``500`` this document was rejected for. Resolution order below: public
    wrapper first, then the long-standing private function, and if NEITHER exists deny — this
    is a jail, so an unresolvable check has to fail closed rather than wave the path through.
    """
    checker = getattr(storage_paths, "within_allowed_roots", None)
    if checker is None:
        checker = getattr(storage_paths, "_within_allowed_roots", None)
    if checker is None:
        return False
    return bool(checker(path, project_id))


def doc_code_of(doc_id: str) -> str:
    """Return the final component of a dotted document ID."""
    return (doc_id or "").rsplit(".", 1)[-1]


def project_branch(project_id: Optional[str]) -> str:
    """project_settings.branch, defaulting to 'main' — mirrors documents._get_project_branch."""
    try:
        from flowgate.workspace.project.repository import projects as _proj

        settings = _proj.get_settings(project_id) if project_id else None
        if settings:
            return (settings.get("branch") or "main").strip() or "main"
    except Exception:
        pass
    return "main"


def resolve_attach_dir(doc: dict) -> Path:
    """Resolve the attachment room for one document, as a sibling of its body file.

    ① the body's REAL location wins. Where the body actually sits is the truth; trusting the
       calculation alone puts the room somewhere else than the body for any document whose
       stored path carries the branch-segment drift ``_apply_branch_segment`` absorbs.
    ② no body row, or it does not resolve → fall back to the calculated group/subgroup path.

    Read paths never create the room. Only upload and the legacy migration mkdir it, so a
    document with no attachments answers "none" (empty list / 404) instead of leaving an
    empty directory behind for the numbering scan to trip over.
    """
    doc_id = doc.get("doc_id") or ""
    project_id = doc.get("project_id")
    room_name = sanitize_path_component(doc_code_of(doc_id))
    if not room_name or room_name == "upload":
        raise AttachmentError(
            500, "ATTACHMENT_STORE_FAILED", "Document code is unusable.", doc_id=doc_id
        )

    branch = project_branch(project_id)
    body_abs = None
    stored = doc.get("file_path")
    if stored:
        body_abs = storage_paths.resolve_storage_path(stored, project_id, branch)

    if body_abs is not None:
        room = body_abs.parent / room_name
    else:
        module = doc.get("module") or "none"
        group_code = doc.get("group_id") or ""
        subgroup_code = doc.get("sub_group_id") or ""
        if subgroup_code:
            base = storage_paths.subgroup_path(
                project_id, group_code, subgroup_code, module=module, branch=branch
            )
        else:
            base = storage_paths.group_path(
                project_id, group_code, module=module, branch=branch
            )
        room = base / room_name

    if not within_storage_jail(room, project_id):
        raise AttachmentError(
            403,
            "STORAGE_PATH_OUTSIDE_ROOT",
            "The attachment location resolves outside the storage root.",
            doc_id=doc_id,
        )
    return room


def resolve_registered_attachment(
    doc: dict, name_from_url: str, *, require_file: bool = True
) -> tuple[dict, Path]:
    """Resolve a registered attachment; shared by download, delete, read and copy.

    The name in the request is a registry lookup key and NEVER a path fragment. Whatever
    becomes a path came from the registry. That is the first line of defence; the storage and ownership checks are the
    second, for the case where the registry row itself is wrong.

    ``require_file=False`` skips only the existence check — every jail check still runs. Delete is the one
    caller that needs it: a missing file is already the target state, so repeating
    a delete clears a ghost registry row rather than leaving it permanently.
    """
    doc_id = doc.get("doc_id") or ""
    project_id = doc.get("project_id")

    # The URL segment must be a bare filename. FastAPI has already percent-decoded it.
    if has_forbidden_name_chars(name_from_url):
        raise AttachmentError(
            400, "INVALID_FILENAME", "Attachment name is not a valid file name.",
            doc_id=doc_id, filename=name_from_url,
        )

    # Lookup the bare name in the registry.
    row = registry_get(doc_id, name_from_url)
    if row is None:
        raise AttachmentError(
            404, "ATTACHMENT_NOT_FOUND", "Attachment was not found.",
            doc_id=doc_id, filename=name_from_url,
        )

    # A poisoned row: absolute, drive-prefixed, UNC, or carrying '..'.
    stored = (row.get("file_path") or "").replace("\\", "/")
    outside = AttachmentError(
        403,
        "STORAGE_PATH_OUTSIDE_ROOT",
        "The registered attachment path resolves outside the storage root.",
        doc_id=doc_id,
        filename=name_from_url,
    )
    if (
        not stored
        or stored.startswith("/")
        or stored.startswith("//")
        or _DRIVE_RE.match(stored)
        or ".." in stored.split("/")
    ):
        raise outside

    # Inside the storage jail?
    #      We do NOT call resolve_storage_path(): it collapses "outside the jail" and
    #      "file missing" into a single None, and the error contract needs 403 for the first and 404 for
    #      the second. Same ingredients, two branches.
    root = storage_paths.get_storage_root(project_id).resolve()
    candidate = (root / stored).resolve(strict=False)
    if not within_storage_jail(candidate, project_id):
        raise outside

    # Enforce per-document ownership. Being inside the storage root is not enough; the row must point
    #      into THIS document's room.
    room = resolve_attach_dir(doc).resolve(strict=False)
    if candidate.parent != room:
        raise outside

    # Check each component, because checking only the leaf lets an intermediate directory
    #      link escape (the tree_routes._seal_under_root pattern).
    current = room
    try:
        relative_parts = candidate.relative_to(room).parts
    except ValueError:
        raise outside
    for part in relative_parts:
        current = current / part
        if current.is_symlink():
            raise outside

    # The row exists but the file does not. Externally a 404; a ghost_row
    #      internally, which the next delete self-heals.
    if require_file and not candidate.is_file():
        raise AttachmentError(
            404, "ATTACHMENT_NOT_FOUND", "Attachment was not found.",
            doc_id=doc_id, filename=name_from_url,
        )

    return row, candidate


def storage_relative(path: Path, project_id: Optional[str]) -> str:
    """The only form of a path that leaves this module."""
    return storage_paths.to_storage_relative(path, project_id)
