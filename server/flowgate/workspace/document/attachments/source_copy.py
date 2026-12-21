"""Copy of an attachment into the project source: the target path checks, the copy root and the copy itself.

Split out of ``service.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Optional

from flowgate.workspace.document.attachments.constants import (
    ATTACH_COPY_CHUNK_BYTES,
    ATTACH_MAX_PATH_SEGMENT_BYTES,
    ATTACH_MAX_TARGET_PATH_CHARS,
    WINDOWS_RESERVED_NAMES,
)

from flowgate.workspace.document.attachments.errors import AttachmentError, unexpected
from flowgate.workspace.document.attachments.locator import (
    project_branch,
    resolve_registered_attachment,
)
from flowgate.workspace.document.attachments.preamble import (
    _O_BINARY, _now_rfc3339, assert_mutable, load_document,
)


# ── copy ──────────────────────────────────────────────────────────────────

def _validate_target_path(target_path: Optional[str]) -> list[str]:
    """Pure string checks. No disk, no DB; the cheapest rung runs first."""
    if target_path is None or not str(target_path).strip():
        raise AttachmentError(
            422, "INVALID_REQUEST", "target_path is required.", field="target_path"
        )
    raw = str(target_path)
    bad = lambda reason: AttachmentError(  # noqa: E731
        400, "INVALID_PATH", "Target path must be a source-root-relative POSIX path.",
        field="target_path", value=raw, reason=reason,
    )
    if len(raw) > ATTACH_MAX_TARGET_PATH_CHARS:
        raise bad("too_long")
    t = raw.replace("\\", "/")
    if t.startswith("//"):
        raise bad("unc")
    if t.startswith("/"):
        raise bad("absolute")
    if len(t) >= 2 and t[1] == ":":
        raise bad("drive")
    if any(ch in t for ch in ("\x00",)) or any(ord(ch) < 0x20 for ch in t):
        raise bad("control_chars")
    if t.endswith("/"):
        raise bad("no_filename")

    segments = t.split("/")
    for seg in segments:
        if seg in ("", ".", ".."):
            raise bad("empty_or_dot_segment")
        if len(seg.encode("utf-8")) > ATTACH_MAX_PATH_SEGMENT_BYTES:
            raise bad("segment_too_long")
        if seg != seg.rstrip(" ."):
            raise bad("trailing_dot_or_space")   # Windows renames it behind our back
        if Path(seg).stem.upper() in WINDOWS_RESERVED_NAMES:
            raise bad("windows_reserved_name")
    return segments


def resolve_copy_root(project_id: str, group_id: Optional[str]) -> Path:
    """Refuse, never substitute.

    ``storage_paths.resolve_project_src_root`` is deliberately NOT used: it drops to the base
    checkout whenever a worktree cannot be resolved (``paths.py:192-225``). A copy the caller
    aimed at a group would then dirty the base checkout and jam every other group's finalize
    — which is exactly why ``file_transfer_routes.py:37-43`` went fail-closed. Same judgement
    here.
    """
    from flowgate.workspace.project.repository import groups as _groups
    from flowgate.delivery.gate.merge import review as git_service

    if group_id:
        group = _groups.get_by_id(group_id)
        if group is None or group.get("project_id") != project_id:
            raise AttachmentError(
                404, "TARGET_GROUP_NOT_FOUND", "Group not found in this project.",
                group_id=group_id,
            )
        root, reason = git_service.effective_src_root_ex(project_id, group_id)
        if root is None:
            raise AttachmentError(
                409,
                "WORKTREE_UNAVAILABLE",
                "Group worktree is unavailable; the base checkout was not used.",
                group_id=group_id,
                reason=reason,
            )
        return root.resolve()

    from flowgate.workspace.project.repository import projects as _projects

    project = _projects.get_by_id(project_id)
    project_name = ((project or {}).get("project_name") or "").strip()
    branch = project_branch(project_id)
    root = None
    if project_name:
        try:
            root = git_service.base_src_root(project_id, project_name, branch)
        except Exception:
            root = None
    if root is None or not Path(root).exists():
        raise AttachmentError(
            409,
            "WORKTREE_UNAVAILABLE",
            "Group worktree is unavailable; the base checkout was not used.",
            reason="base_checkout_unresolved",
        )
    return Path(root).resolve()


def _seal_under_root(root: Path, segments: list[str]) -> Path:
    """Three passes, because each one misses something the next catches.

    ① string containment. ``..`` was already refused by the string validation, but a link leaves no trace in
       the string, so this alone is not enough.
    ② per-component symlink check (the ``tree_routes._seal_under_root`` pattern).
    ③ ``realpath`` of the deepest existing ancestor. Windows directory junctions do not
       always report ``is_symlink()``; this is what catches those.

    A link answers 403 SOURCE_PATH_OUTSIDE_ROOT rather than the 400
    ``tree_routes.py:163`` uses, because this code means "after normalization
    and symlink checks the target is outside the root" — and a link can point outside
    without our being able to prove cheaply that it does not.
    """
    outside = AttachmentError(
        403, "SOURCE_PATH_OUTSIDE_ROOT", "Target resolves outside the selected source root.",
        target_path="/".join(segments), path_base="source",
    )
    root_abs = root.resolve(strict=False)
    dest = root_abs.joinpath(*segments)
    try:
        dest.relative_to(root_abs)                                   # ①
    except ValueError:
        raise outside
    current = root_abs
    for seg in segments:                                            # ②
        current = current / seg
        if current.exists() and current.is_symlink():
            raise outside
    ancestor = dest.parent
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    try:
        Path(os.path.realpath(ancestor)).relative_to(root_abs)      # ③
    except ValueError:
        raise outside
    return dest


def copy_to_source(
    doc_id: str,
    name: str,
    target_path: Optional[str],
    group_id: Optional[str],
    actor: Optional[dict],
) -> dict:
    """Copy one attachment into source; group worktree writes obey TR2 ownership."""
    from flowgate.flow.graph.ports import graph_source_hooks
    try:
        graph_source_hooks.reject_group_source(actor, "attachment_copy")
    except graph_source_hooks.GraphSourceError as exc:
        raise AttachmentError(409, exc.code, exc.message) from exc
    doc = load_document(doc_id)
    segments = _validate_target_path(target_path)
    assert_mutable(doc, actor, "attachment copy")
    row, src_path = resolve_registered_attachment(doc, name)
    project_id = doc.get("project_id")
    rel = "/".join(segments)

    def perform_copy(dest: Path) -> dict:
        created_dirs: list[Path] = []
        parent = dest.parent
        if parent.exists() and not parent.is_dir():
            raise AttachmentError(
                409, "TARGET_EXISTS", "Copy target already exists.",
                target_path=rel, path_base="source", group_id=group_id,
                reason="parent_is_file",
            )
        if not parent.exists():
            missing = []
            probe = parent
            while not probe.exists() and probe != probe.parent:
                missing.append(probe)
                probe = probe.parent
            try:
                parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise unexpected(
                    exc, operation="copy:mkdir", code="ATTACHMENT_COPY_FAILED",
                    message="Could not create the target folder.", reason=None,
                    target_path=rel, path_base="source",
                )
            created_dirs = missing

        _assert_target_absent(parent, segments[-1], segments, group_id)
        digest = hashlib.sha256()
        try:
            fd = os.open(str(dest), os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY)
        except FileExistsError:
            _cleanup_dirs(created_dirs)
            raise AttachmentError(
                409, "TARGET_EXISTS", "Copy target already exists.",
                target_path=rel, path_base="source", group_id=group_id, reason="race",
            )
        except OSError as exc:
            _cleanup_dirs(created_dirs)
            raise unexpected(
                exc, operation="copy:create", code="ATTACHMENT_COPY_FAILED",
                message="Could not create the copy target.", reason=None,
                target_path=rel, path_base="source",
            )

        copied = 0
        try:
            with open(src_path, "rb") as src:
                while True:
                    chunk = src.read(ATTACH_COPY_CHUNK_BYTES)
                    if not chunk:
                        break
                    digest.update(chunk)
                    copied += len(chunk)
                    os.write(fd, chunk)
            os.fsync(fd)
        except OSError as exc:
            os.close(fd)
            _unlink_quiet(dest)
            _cleanup_dirs(created_dirs)
            raise unexpected(
                exc, operation="copy:write", code="ATTACHMENT_COPY_FAILED",
                message="Could not copy the attachment.", reason=None,
                target_path=rel, path_base="source",
            )
        else:
            os.close(fd)

        expected = row.get("content_sha256")
        if expected and digest.hexdigest() != expected:
            _unlink_quiet(dest)
            _cleanup_dirs(created_dirs)
            raise unexpected(
                None, operation="copy:verify", code="ATTACHMENT_COPY_FAILED",
                message="The attachment changed while it was copied.",
                reason="source_changed", target_path=rel, path_base="source",
            )
        return {
            "doc_id": doc_id,
            "filename": row.get("filename"),
            "source": {"path": row.get("file_path"), "path_base": "storage"},
            "destination": {
                "project_id": project_id,
                "group_id": group_id,
                "target_path": rel,
                "path_base": "source",
            },
            "size": copied,
            "content_sha256": digest.hexdigest(),
            "copied_at": _now_rfc3339(),
        }

    if group_id:
        from flowgate.delivery.report.tr2 import file_policy as tr2_policy
        try:
            with tr2_policy.general_source_mutation(
                project_id,
                group_id,
                exact_paths=[rel],
                allow_missing_leaf=True,
            ) as mutation:
                return perform_copy(mutation.exact_targets[0][1])
        except tr2_policy.Tr2FilePolicyError as exc:
            status = 409 if exc.code in {
                tr2_policy.TR2_MANAGED_FILE,
                tr2_policy.SOURCE_MUTATION_BUSY,
                tr2_policy.SOURCE_WORKTREE_UNAVAILABLE,
            } else 400
            raise AttachmentError(
                status,
                exc.code,
                "TR2-managed source paths can only be changed through TR2."
                if exc.code == tr2_policy.TR2_MANAGED_FILE
                else "Source mutation path is not allowed.",
                target_path=rel,
                path_base="source",
                group_id=group_id,
                reason=exc.code,
            )

    root = resolve_copy_root(project_id, None)
    dest = _seal_under_root(root, segments)
    return perform_copy(dest)



def _assert_target_absent(
    parent: Path, filename: str, segments: list[str], group_id: Optional[str]
) -> None:
    """Refuse. Never overwrite, never auto-rename.

    Upload renames because the name came from a file and the result is visible in the list
    the user is looking at. A copy path came from the caller, and later edits, tests and
    commits key off it — quietly changing that key hands the caller a file they did not ask
    for. And the case-insensitive sweep runs on every platform, so the same request cannot
    overwrite on Windows and coexist on Linux.
    """
    target = parent / filename
    conflict = lambda reason, **extra: AttachmentError(  # noqa: E731
        409, "TARGET_EXISTS", "Copy target already exists.",
        target_path="/".join(segments), path_base="source", group_id=group_id,
        reason=reason, **extra,
    )
    # The directory listing comes FIRST. On a case-insensitive filesystem `lstat` succeeds
    # for `Notes.txt` when only `notes.txt` exists, so leading with it would report a plain
    # `exists` on Windows and `case_insensitive_match` on Linux for the very same request —
    # the platform difference this check addresses. Reading the real entry name settles it the same
    # way everywhere.
    folded = filename.casefold()
    existing = None
    try:
        for entry in parent.iterdir():
            if entry.name.casefold() == folded:
                existing = entry.name
                break
    except OSError:
        existing = None
    if existing is not None:
        if existing != filename:
            raise conflict("case_insensitive_match", existing_name=existing)
        raise conflict("exists")

    # Belt and braces for anything the listing could not show.
    try:
        target.lstat()                       # lstat → a broken symlink also counts as present
    except FileNotFoundError:
        return
    except OSError:
        pass
    raise conflict("exists")


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _cleanup_dirs(created: list[Path]) -> None:
    """Remove the directories this call created, deepest first, only while empty."""
    for directory in created:
        try:
            directory.rmdir()
        except OSError:
            break
