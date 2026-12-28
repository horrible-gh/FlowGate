"""Write a commit's reflection: every changed file's before / after content, at commit time.

Public entry points (they never raise and never block the commit they describe):

``record_commit(group_id=, commit_sha=, commit_kind=, node_key=, root=, project_id=, doc_id=, attempt_id=)``
    One commit of one card. ``commit_kind``: ``work`` / ``merge`` / ``conflict_resolution`` / ``revert``.
    The files are the commit against its first parent (a merge commit: what it brought into the branch;
    a root commit: against the empty tree). Calling it again for the same (card, commit) returns the
    stored row. A commit is never left without a trace: any failure stores an ``unrecorded`` row with its
    ``error_code``; when even that row cannot be written (no table, the DB write failing, no project) the
    commit goes to the unrecorded journal (``store.journal_unrecorded``), which the reads list as
    ``unrecorded`` too (a revert must stop on either).
``record_revert_commit(...)``
    ``record_commit`` with ``commit_kind='revert'`` — for the Time Machine revert card.
``record_merge_commit(group_id=, node_key=, merge_sha=, result_sha=, ...)``
    The merge of a card's result into the group branch (``merge``); skipped when the commit is not that merge.
    A failure to read the merge's parents is recorded as ``unrecorded`` (``git_failed`` / ``git_timeout``).
    A join records each line it merged this way, with the line's number and last card.
``record_direct_commit(group_id=, node_key=, commit_sha=, ...)``
    A commit made straight on the Flow branch (``work``), for the card named.
``record_pull_commit(group_id=, node_key=, commit_sha=, before_sha=, resolved=, ...)``
    The upstream branch pulled in, for the card named: its merge commit, or with ``before_sha`` a pull that only moved
    the branch forward from there.
``node_of_document(group_id, doc_id)``
    The card (node key) a document belongs to, or None.

Every changed file is kept, whatever its size: blob contents are streamed from ``git cat-file --batch`` into
the content store in fixed-size chunks (``store.put_blob_stream``), never held whole in memory. Paths are
kept as Git's exact bytes (``path_b64``) next to their display form (``path``).
"""
from __future__ import annotations

import base64
import logging
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from flowgate.delivery.report.reflection import store
from flowgate.infra.db import tables

_log = logging.getLogger(__name__)

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
GIT_TIMEOUT_SEC = 60
# Streaming every blob of one commit: a watchdog, not a size limit (no file is skipped for its size).
BLOB_STREAM_TIMEOUT_SEC = 3600
_SHA_RE = re.compile(r"[0-9a-f]{40,64}")
_GITLINK = "160000"

_nd = tables.graph_node_documents.c


class ReflectionError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _env() -> dict:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.pop("GIT_ASKPASS", None)
    env.pop("SSH_ASKPASS", None)
    return env


def _git(args: list[str], cwd: Path, data: Optional[bytes] = None) -> bytes:
    try:
        proc = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=str(cwd), input=data,
                              capture_output=True, timeout=GIT_TIMEOUT_SEC, env=_env())
    except subprocess.TimeoutExpired as exc:
        raise ReflectionError("git_timeout") from exc
    except FileNotFoundError as exc:
        raise ReflectionError("git_unavailable") from exc
    if proc.returncode != 0:
        raise ReflectionError("git_failed")
    return proc.stdout


def commit_parents(root: Path, sha: str) -> list[str]:
    """The commit's parents (raises ``ReflectionError``; ``commit_not_found`` for an unknown commit)."""
    line = _git(["rev-list", "--parents", "-n", "1", sha], root).decode().split()
    if not line or line[0] != sha:
        raise ReflectionError("commit_not_found")
    return line[1:]


def display_path(raw: bytes) -> str:
    """The path for display: the UTF-8 text, or (not valid UTF-8) its bytes escaped as ``\\xNN``.
    The identity of a path is always its bytes (``path_b64``), never this text."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("utf-8", "backslashreplace")


def _changes(root: Path, parent: Optional[str], sha: str) -> list[dict]:
    """``diff-tree --raw -z`` of the commit against ``parent`` (renames split into D + A); paths as bytes."""
    raw = _git(["diff-tree", "-r", "-z", "--no-renames", "--no-commit-id", "--raw", "--no-ext-diff",
                parent or EMPTY_TREE, sha], root)
    parts = raw.split(b"\0")
    out, i = [], 0
    while i + 1 < len(parts):
        head, path = parts[i].decode("ascii"), parts[i + 1]
        i += 2
        if not head.startswith(":"):
            raise ReflectionError("diff_parse_failed")
        old_mode, new_mode, old_oid, new_oid, status = head[1:].split(" ")
        letter = status[:1]
        change = "A" if letter == "A" else "D" if letter == "D" else "M"
        out.append({"path_bytes": path, "change_type": change,
                    "old": None if change == "A" else (old_mode, old_oid),
                    "new": None if change == "D" else (new_mode, new_oid)})
    return out


def _stream_blobs(project_id: str, root: Path, oids: set[str]) -> dict[str, tuple[str, int, bool]]:
    """Every blob through one ``cat-file --batch`` process, each streamed into the content store.

    Returns ``{oid: (sha256, size, is_binary)}``. Memory stays bounded by the store's chunk size whatever
    the size of a file."""
    if not oids:
        return {}
    order = sorted(oids)
    try:
        proc = subprocess.Popen(["git", "-c", "core.quotepath=false", "cat-file", "--batch"], cwd=str(root),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=_env())
    except FileNotFoundError as exc:
        raise ReflectionError("git_unavailable") from exc
    timed_out = threading.Event()

    def kill() -> None:
        timed_out.set()
        proc.kill()

    def feed() -> None:                       # its own thread: git's output is read while the oids go in
        try:
            proc.stdin.write(("\n".join(order) + "\n").encode())
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    timer = threading.Timer(BLOB_STREAM_TIMEOUT_SEC, kill)
    writer = threading.Thread(target=feed, daemon=True)
    timer.start()
    writer.start()
    found: dict[str, tuple[str, int, bool]] = {}
    try:
        for oid in order:
            header = proc.stdout.readline().decode("ascii", "replace").split()
            if len(header) != 3 or header[0] != oid or header[1] != "blob":
                raise ReflectionError("git_timeout" if timed_out.is_set() else "blob_missing")
            size = int(header[2])
            try:
                digest, head = store.put_blob_stream(project_id, proc.stdout, size)
            except EOFError as exc:
                raise ReflectionError("git_timeout" if timed_out.is_set() else "git_failed") from exc
            proc.stdout.read(1)                                     # the newline after the content
            found[oid] = (digest, size, b"\0" in head[:8000])
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        writer.join(timeout=5)
        if proc.stdout:
            proc.stdout.close()
    return found


def _side(side: Optional[tuple], blobs: dict[str, tuple[str, int, bool]], project_id: str
          ) -> Optional[tuple[str, int, bool]]:
    if side is None:
        return None
    mode, oid = side
    if mode == _GITLINK:                                    # a submodule entry is a commit, not a blob
        data = f"Subproject commit {oid}\n".encode()
        return store.put_blob(project_id, data), len(data), False
    return blobs[oid]


def _require_forward(root: Path, before: str, sha: str) -> None:
    try:
        _git(["merge-base", "--is-ancestor", before, sha], root)
    except ReflectionError as exc:
        raise ReflectionError("not_fast_forward" if exc.code == "git_failed" else exc.code) from exc


def _snapshot(project_id: str, root: Path, sha: str, before: Optional[str] = None) -> tuple[Optional[str], list[dict]]:
    """The commit against its first parent, or everything from ``before`` (an ancestor) up to it."""
    parents = commit_parents(root, sha)
    parent = parents[0] if parents else None
    if before:
        _require_forward(root, before, sha)
        parent = before
    changes = _changes(root, parent, sha)
    oids = {side[1] for c in changes for side in (c["old"], c["new"]) if side and side[0] != _GITLINK}
    blobs = _stream_blobs(project_id, root, oids)
    files = []
    for change in changes:
        raw = change["path_bytes"]
        item = {"path": display_path(raw), "path_b64": base64.b64encode(raw).decode("ascii"),
                "change_type": change["change_type"], "is_binary": False}
        for name, key in (("before", "old"), ("after", "new")):
            stored = _side(change[key], blobs, project_id)
            item[name + "_sha256"] = stored[0] if stored else None
            item[name + "_size"] = stored[1] if stored else None
            if stored and stored[2]:
                item["is_binary"] = True
        files.append(item)
    return parent, files


def snapshot(project_id: str, root: Optional[Path], sha: str, before: Optional[str] = None
             ) -> tuple[Optional[str], list[dict], Optional[str], Optional[str]]:
    """``(parent, files, subject, error code)`` of a commit, its file contents stored. Never raises: with an error code
    there are no files."""
    subject = None
    try:
        if root is None or not Path(root).is_dir():
            raise ReflectionError("no_worktree")
        subject = _subject(Path(root), sha)
        parent, files = _snapshot(project_id, Path(root), sha, before)
        return parent, files, subject, None
    except ReflectionError as exc:
        return None, [], subject, exc.code
    except Exception:
        _log.warning("reflection: snapshot failed for %s", sha, exc_info=True)
        return None, [], subject, "snapshot_failed"


def _group_root(group_id: str) -> tuple[Optional[str], Optional[Path]]:
    from flowgate.delivery.gate.merge import review as gs
    project_id = gs._project_of_group(group_id)
    if not project_id:
        return None, None
    state = gs.db_git.get_state(group_id) or {}
    name = gs._project_name(project_id)
    if not state.get("worktree_registered") or not state.get("branch") or not name:
        return project_id, None
    return project_id, gs.src_root(name, state["branch"])


def group_root(group_id: str) -> tuple[Optional[str], Optional[Path]]:
    """``(project_id, group worktree)`` of a Flow; ``(None, None)`` when unreadable. Never raises."""
    try:
        return _group_root(group_id)
    except Exception:
        _log.warning("reflection: group root unreadable for %s", group_id, exc_info=True)
        return None, None


def flow_source(group_id: str) -> tuple[Optional[str], Optional[Path], Optional[str]]:
    """``(project_id, a checkout of the repository, Flow branch)`` to read the Flow's commits in: the group worktree, or
    the project's own checkout when the Flow has none now (they share the repository). Never raises."""
    project_id, root = group_root(group_id)
    try:
        from flowgate.delivery.gate.merge import review as gs
        branch = str((gs.db_git.get_state(group_id) or {}).get("branch") or "").strip() or None
        if (root is None or not Path(root).is_dir()) and project_id and branch:
            root = gs._base_root_of(project_id)
        return project_id, Path(root) if root is not None and Path(root).is_dir() else None, branch
    except Exception:
        _log.warning("reflection: source unreadable for %s", group_id, exc_info=True)
        return project_id, None, None


def _subject(root: Path, sha: str) -> Optional[str]:
    try:
        return _git(["show", "-s", "--format=%s", sha], root).decode("utf-8", "replace").strip() or None
    except ReflectionError:
        return None


def node_of_document(group_id: str, doc_id: Optional[str]) -> Optional[str]:
    if not group_id or not doc_id:
        return None
    try:
        from flowgate.infra.db.connection import get_store
        row = get_store()._fetch_one(
            sa.select(_nd.node_key).where(_nd.group_id == group_id, _nd.doc_id == doc_id).order_by(_nd.node_key))
        return (row or {}).get("node_key") or None
    except Exception:
        _log.warning("reflection: card lookup failed for %s/%s", group_id, doc_id, exc_info=True)
        return None


def _view(row: Optional[dict]) -> dict:
    if not row:
        return {"recorded": False, "status": None, "reflection_id": None, "file_count": 0, "error_code": None,
                "journaled": False}
    return {"recorded": row.get("status") == "recorded", "status": row.get("status"),
            "reflection_id": row.get("id"), "file_count": int(row.get("file_count") or 0),
            "error_code": row.get("error_code"), "journaled": False}


def _journal(common: dict, error_code: str) -> dict:
    """The last resort when no row can be stored: the commit goes to the unrecorded journal (files under the
    storage root, no DB), so the reads still list it as ``unrecorded`` and a revert stops on it."""
    view = {"recorded": False, "status": "unrecorded", "reflection_id": None, "file_count": 0,
            "error_code": error_code, "journaled": False}
    try:
        store.journal_unrecorded(**common, error_code=error_code)
        view["journaled"] = True
        _log.error("reflection: commit %s of %s/%s journaled as unrecorded (%s)", common.get("commit_sha"),
                   common.get("group_id"), common.get("node_key"), error_code)
    except Exception:
        _log.critical("reflection: commit %s of %s/%s left without any record (%s)", common.get("commit_sha"),
                      common.get("group_id"), common.get("node_key"), error_code, exc_info=True)
    return view


def _store_unrecorded(common: dict, parent: Optional[str], subject: Optional[str], error_code: str) -> dict:
    """An ``unrecorded`` row for the commit; the journal when the row cannot be written."""
    try:
        raced = store.get(common["group_id"], common["node_key"], common["commit_sha"])
        if raced:                                                    # a concurrent call stored it first
            return _view(raced)
        if not common.get("project_id"):
            raise ValueError("no project for group")
        row = store.insert(**common, parent_sha=parent, status="unrecorded", error_code=error_code,
                           subject=subject, files=[])
        return _view(row)
    except Exception:
        _log.warning("reflection: unrecorded row failed for %s in %s", common["commit_sha"], common["group_id"],
                     exc_info=True)
        return _journal(common, error_code)


def record_commit(*, group_id: str, commit_sha: str, commit_kind: str, node_key: Optional[str] = None,
                  root: Optional[Path] = None, project_id: Optional[str] = None,
                  doc_id: Optional[str] = None, attempt_id: Optional[str] = None, before_sha: Optional[str] = None,
                  line_no: Optional[int] = None, source_node_key: Optional[str] = None) -> dict:
    """Record one commit of one card. Never raises; see the module docstring."""
    node_key = node_key or ""
    if not _SHA_RE.fullmatch(commit_sha or ""):
        _log.error("reflection: not a commit sha %r (%s of %s/%s)", commit_sha, commit_kind, group_id, node_key)
        return _view(None)
    common = dict(project_id=project_id, group_id=group_id, node_key=node_key, commit_sha=commit_sha,
                  commit_kind=commit_kind if commit_kind in store.COMMIT_KINDS else "work",
                  doc_id=doc_id, attempt_id=attempt_id, line_no=line_no, source_node_key=source_node_key)
    if commit_kind not in store.COMMIT_KINDS:
        _log.error("reflection: unknown commit kind %r for %s", commit_kind, commit_sha)
        return _journal(common, "invalid_commit_kind")
    try:
        if not store.available():
            return _journal(common, "store_unavailable")
        existing = store.get(group_id, node_key, commit_sha)
    except Exception:
        _log.warning("reflection: store unreadable for %s in %s", commit_sha, group_id, exc_info=True)
        return _journal(common, "store_failed")
    if existing:
        return _view(existing)
    if root is None or project_id is None:
        group_project, group_worktree = group_root(group_id)
        project_id = project_id or group_project
        root = root or group_worktree
        common["project_id"] = project_id
    if not project_id:
        return _journal(common, "no_project")
    parent, files, subject, error = snapshot(project_id, root, commit_sha, before_sha)
    if error:
        _log.warning("reflection: commit %s of %s/%s unrecorded (%s)", commit_sha, group_id, node_key, error)
        return _store_unrecorded(common, parent, subject, error)
    try:
        row = store.insert(**common, parent_sha=parent, status="recorded", error_code=None, subject=subject,
                           files=files)
    except Exception:
        _log.warning("reflection: store failed for %s in %s", commit_sha, group_id, exc_info=True)
        return _store_unrecorded(common, parent, subject, "store_failed")
    return _view(row)


def record_revert_commit(*, group_id: str, commit_sha: str, node_key: Optional[str] = None,
                         root: Optional[Path] = None, project_id: Optional[str] = None,
                         doc_id: Optional[str] = None, attempt_id: Optional[str] = None) -> dict:
    return record_commit(group_id=group_id, commit_sha=commit_sha, commit_kind="revert", node_key=node_key,
                         root=root, project_id=project_id, doc_id=doc_id, attempt_id=attempt_id)


def record_direct_commit(*, group_id: str, node_key: str, commit_sha: str, root: Optional[Path] = None,
                         project_id: Optional[str] = None, attempt_id: Optional[str] = None) -> dict:
    """A commit made straight on the Flow branch, as work of the card ``node_key``. Never raises."""
    return record_commit(group_id=group_id, commit_sha=commit_sha, commit_kind="work", node_key=node_key, root=root,
                         project_id=project_id, attempt_id=attempt_id)


def record_pull_commit(*, group_id: str, node_key: str, commit_sha: str, before_sha: Optional[str] = None,
                       resolved: bool = False, root: Optional[Path] = None, project_id: Optional[str] = None,
                       attempt_id: Optional[str] = None) -> dict:
    """The upstream branch pulled into the Flow, for the card ``node_key``: ``merge``, or ``conflict_resolution`` when
    its conflict was ``resolved``. ``before_sha``: only for a pull that made no merge commit; ``commit_sha`` is then the
    new tip and the files are all that changed from ``before_sha`` on (its ``parent_sha``). Never raises."""
    return record_commit(group_id=group_id, commit_sha=commit_sha, node_key=node_key, root=root, project_id=project_id,
                         commit_kind="conflict_resolution" if resolved else "merge", before_sha=before_sha,
                         attempt_id=attempt_id)


def record_merge_commit(*, group_id: str, node_key: str, merge_sha: Optional[str], result_sha: Optional[str],
                        doc_id: Optional[str] = None, attempt_id: Optional[str] = None, resolved: bool = False,
                        line_no: Optional[int] = None, source_node_key: Optional[str] = None) -> dict:
    """The commit that merged a card's result into the group branch, recorded as ``merge`` (``conflict_resolution`` when
    ``resolved``: its conflict was committed outside the conflict window, which records its own commit).

    Only a commit that has ``result_sha`` as a parent is the card's merge (a result already on the branch
    made none). A conflict resolution already recorded for the same commit stays ``conflict_resolution``.
    When the parents cannot be read the commit is recorded ``unrecorded`` (never only logged). Never raises.
    """
    node_key = node_key or ""
    kind = "conflict_resolution" if resolved else "merge"
    if not merge_sha or not result_sha or merge_sha == result_sha:
        return _view(None)
    try:
        if store.available():
            existing = store.get(group_id, node_key, merge_sha)
            if existing:
                return _view(existing)
    except Exception:
        _log.warning("reflection: store unreadable for merge %s of %s", merge_sha, group_id, exc_info=True)
    project_id, root = group_root(group_id)
    if root is not None and Path(root).is_dir():
        try:
            parents = commit_parents(Path(root), merge_sha)
        except ReflectionError as exc:
            _log.warning("reflection: parents of merge %s in %s unreadable (%s)", merge_sha, group_id, exc.code)
            common = dict(project_id=project_id, group_id=group_id, node_key=node_key, commit_sha=merge_sha,
                          commit_kind=kind, doc_id=doc_id, attempt_id=attempt_id, line_no=line_no,
                          source_node_key=source_node_key)
            try:
                if not store.available():
                    return _journal(common, "store_unavailable")
            except Exception:
                return _journal(common, "store_failed")
            return _store_unrecorded(common, None, None, exc.code)
        if result_sha not in parents:
            return _view(None)
    return record_commit(group_id=group_id, commit_sha=merge_sha, commit_kind=kind, node_key=node_key,
                         root=Path(root) if root is not None else None, project_id=project_id,
                         doc_id=doc_id, attempt_id=attempt_id, line_no=line_no, source_node_key=source_node_key)
