"""Remote tool step 5, delete side: move and remove (plus the read-only retry helpers).

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path
from typing import Optional

# proposal 5-c: uses the same rule as the screens and the check so that only debris cleanup may delete recursively.
from flowgate.ai.source import path_exclusion_rules
from flowgate.infra.storage.readonly_dirs import allow_owner_in_tree
from flowgate.infra.storage.safe_path import resolve_in_root
from flowgate.ai.source.tools.remote_tool_common import (
    _OpError,
    document_write_ports,
)


def _clear_readonly_and_retry(func, path, _exc_info) -> None:
    """Retry hook for ``shutil.rmtree`` and single deletes — clear the read-only bit and try again.

    : object files git has just created are read-only, so ``os.remove`` raises
    PermissionError. Python's standard idiom is to grant permission and call again, and that
    alone removed the 21 files that "would never delete" in this incident.
    Windows only: elsewhere the folder decides, and a lone write bit would lock *path*.
    """
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _delete_file(target: Path) -> None:
    """Delete even when read-only; if still blocked, answer with 'retrying will not help'."""
    with document_write_ports.write_paths([target]):
        try:
            os.remove(target)
        except PermissionError:
            try:
                if os.name != "nt":
                    raise
                _clear_readonly_and_retry(os.remove, str(target), None)
            except OSError:
                raise _OpError(409, details={"reason": "path_locked"})


def _delete_tree(target: Path) -> int:
    """Delete a whole directory and return how many files were removed."""
    with document_write_ports.write_paths([], trees=[target]):
        count = sum(1 for path in target.rglob("*") if path.is_file())
        failures: list[str] = []

        def _on_error(func, path, exc_info):
            if os.name != "nt":
                failures.append(str(path))
                return
            try:
                _clear_readonly_and_retry(func, path, exc_info)
            except OSError:
                failures.append(str(path))

        def _delete() -> None:
            # Python 3.12+ deprecates onerror in favour of onexc. The handler ignores the third argument.
            if sys.version_info >= (3, 12):
                shutil.rmtree(str(target), onexc=_on_error)
            else:
                shutil.rmtree(str(target), onerror=_on_error)

        _delete()
        if failures and allow_owner_in_tree(target):
            failures.clear()
            _delete()
        if failures:
            raise _OpError(409, details={"reason": "path_locked"})
        return count


def _exec_move(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    from flowgate.infra.storage.safe_file_move import canonical_move_path, move_file
    from flowgate.infra.storage.safe_path import MutationPathUnsafeError
    import errno

    try:
        source = canonical_move_path(root, body["source_path"])
        target = canonical_move_path(root, body["target_path"])
        if os.path.normcase(source) == os.path.normcase(target):
            raise _OpError(422, details={"reason": "same_path"})
        with document_write_ports.write_paths([root / source, root / target]):
            size = move_file(root, source, target)
    except MutationPathUnsafeError as exc:
        raise _OpError(422, details={"reason": "unsafe_move_path"}) from exc
    except FileNotFoundError as exc:
        raise _OpError(404, details={"reason": "source_not_found"}) from exc
    except FileExistsError as exc:
        raise _OpError(409, details={"reason": "target_exists"}) from exc
    except PermissionError as exc:
        raise _OpError(403, details={"reason": "move_access_denied"}) from exc
    except OSError as exc:
        reason = "move_failed"
        status = 409
        if exc.errno in {errno.ENOTDIR, errno.ELOOP, errno.EXDEV, errno.EINVAL}:
            status, reason = 422, "invalid_move_path"
        elif exc.errno in {errno.ENOSYS, errno.ENOTSUP}:
            status, reason = 503, "atomic_move_unavailable"
        raise _OpError(status, details={"reason": reason}) from exc
    return {"source_path": source, "target_path": target, "moved": True, "size": size}, size


def _exec_remove(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)
    # _validate_required guards HTTP input types, but the executing function itself also refuses
    # to promote the string "false" to true. A delete must be safe from tests and internal calls too.
    recursive = body.get("recursive", False) is True
    if target.is_dir():
        # Empty source directories need no recursive-delete privilege. rmdir is
        # atomic with respect to emptiness: a concurrent new file is never deleted.
        from flowgate.infra.storage.safe_path import resolve_mutation_target_no_alias, MutationPathUnsafeError
        normalized = path_exclusion_rules.normalize_repo_path(body["path"])
        if not normalized or ".git" in normalized.lower().split("/"):
            raise _OpError(422, details={"reason": "not_tool_artifact", "path": body["path"]})
        try:
            target = resolve_mutation_target_no_alias(root, body["path"], allow_missing_leaf=False)
        except MutationPathUnsafeError as exc:
            raise _OpError(422, details={"reason": "not_tool_artifact", "path": body["path"]}) from exc
        if not any(target.iterdir()):
            with document_write_ports.write_paths([], trees=[target]):
                try:
                    target.rmdir()
                except OSError as exc:
                    raise _OpError(409, details={"reason": "path_locked"}) from exc
            return ({"path": body["path"], "removed": True, "recursive": recursive,
                     "removed_file_count": 0}, None)
        # proposal 5-c (debris cleanup). With no way to delete a folder wholesale,
        # removing 261 files meant calling remove 261 times. Recursive delete is opened, but
        # **only for paths judged to be tool debris** — the same rule the screens and the
        # submission check use, so the mis-deletion risk narrows to one question: what counts as debris.
        if not recursive:
            raise _OpError(404)  # existing contract kept: a directory without recursive is a 404
        normalized = path_exclusion_rules.normalize_repo_path(body["path"])
        # An empty normalised result is the source root itself, and the root .git is recovery
        # data. Neither may ever be deleted recursively, whatever the debris rule says.
        if not normalized or normalized == ".git" or normalized.startswith(".git/"):
            raise _OpError(422, details={"reason": "not_tool_artifact", "path": body["path"]})
        if not path_exclusion_rules.is_excluded_path(normalized):
            raise _OpError(422, details={"reason": "not_tool_artifact", "path": body["path"]})
        removed = _delete_tree(target)
        return (
            {"path": body["path"], "removed": True, "recursive": True,
             "removed_file_count": removed},
            None,
        )
    if not target.is_file():
        raise _OpError(404)  # missing, or not a regular file (single-file removal, the plan)
    _delete_file(target)
    return ({"path": body["path"], "removed": True}, None)
