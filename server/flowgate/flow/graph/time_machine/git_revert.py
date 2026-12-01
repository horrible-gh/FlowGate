"""The Git step of a Graph Time Machine operation (Git first, the DB after it).

F99-4: the step restores from the cards' reflections (반영결과), not with ``git revert``. The group branch HEAD never
moves back. Each integration commit of the targets (the attempt's ``--no-ff`` merge into the group branch) is
undone on its own, newest first along the branch's first-parent line (so the newest card first):

1. check — every file the commit's reflection lists is, right now, its "after": the HEAD entry is the after blob with
   the commit's mode, the index entry is HEAD's (no staged change) and the worktree bytes (and exec bit) are the
   after's;
2. restore — every file that matches gets its "before" content written (index and worktree, only that path; a file
   the commit added is removed), then one revert commit of those paths only (built in a private index: staged
   changes of other paths are never committed) is made and recorded as the card's ``revert`` reflection;
3. a file that does not match is never written: before anything is written the files that differ go to the
   existing TR conflict session (``open_tr_conflict_session``, the conflict window) as unmerged index entries only
   (base = the reflection's after, ours = the current content, theirs = the reflection's before; the worktree file
   stays as it is, the window shows the stages) with ``REVERT_HEAD`` naming the commit. Its resolution is committed
   by ``commit_resolution`` (the conflict window's commit; recorded as the card's ``conflict_resolution``) and the
   operation goes on (``operation.continue_after_conflict``): the rest of the files are restored and the revert
   commit is made. Giving up (``abort_conflict``) puts those files back as the step found them and compensates the
   operation; the paths of conflicts resolved earlier in it get their starting content back too (``kept``).

A commit whose reflection is missing or ``unrecorded`` (or a card whose reflections cannot be read) stops the
operation before anything is written (``reflection_unrecorded`` / ``reflection_unavailable``). No ``git stash``, no
``git revert``, no ``git commit``, no ``reset --hard`` on this path: only the target paths are written, other files
and uncommitted (also staged) changes stay as they are (an unmerged path or an operation in flight refuses).

The whole step runs in the existing cancel session (``open_cancel_session``: the group's G and its gates), with the
worktree's uncommitted changes admitted (``_admit``) since they are never touched. A step that cannot be finished is
put back (``_restore_pre``) and every commit this operation made is undone in turn (compensation, newest first: the
paths of each commit back to its parent's entries, again only those paths) until the tree is the starting tree:
``blocked``. ``blocked`` is said only with that proof; otherwise ``failed`` (the operation's partial failure: the Flow
stays refused and the server start resumes it).

Durable evidence, for a resume after a crash:

- each commit names its operation in a trailer (``FlowGate-Time-Machine`` with ``FlowGate-Reverts`` /
  ``FlowGate-Resolves`` (+ ``FlowGate-Resolved-Path``) / ``FlowGate-Compensates``), searched on the whole
  first-parent line of HEAD;
- before a step writes anything a marker is written (fsync'd) in the worktree's own Git directory: the operation, the
  step, the HEAD it starts from and each path's state before it (``pre``: its index entries and its worktree content
  as a blob). HEAD still at the marker's commit means the step did not commit: its paths are put back from ``pre``
  (a parked conflict found closed this way was given up: the operation compensates). HEAD moved means its commit was
  made.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import base64
import hashlib
import json
import logging
import os
import stat
import subprocess
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge import review as git
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC

log = logging.getLogger(__name__)

OK, BLOCKED, FAILED, DEFERRED, CONFLICT = "ok", "blocked", "failed", "deferred", "conflict"
REVERTED, EMPTY = "reverted", "empty"
TRAILER_OPERATION = "FlowGate-Time-Machine"
TRAILER_REVERTS = "FlowGate-Reverts"
TRAILER_COMPENSATES = "FlowGate-Compensates"
TRAILER_RESOLVES = "FlowGate-Resolves"
TRAILER_RESOLVED_PATH = "FlowGate-Resolved-Path"
STEP_REVERT, STEP_COMPENSATE, STEP_CONFLICT = "revert", "compensate", "conflict"
MARKER_NAME = "flowgate-time-machine-{}.json"
# the key of a parked conflict session's context naming its operation (conflict.py, operation.py)
CONTEXT_KEY = "graph_time_machine"
REFLECTION_REASONS = ("reflection_unrecorded", "reflection_unavailable")
_GITLINK, _SYMLINK = "160000", "120000"
_RAW_TIMEOUT_SEC = 120


class GitReadError(RuntimeError):
    """A Git read the step depends on failed: the branch state is unknown."""


class _Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _read(wt, args: list[str]) -> str:
    proc = git._run_git(args, cwd=wt, timeout=git.GIT_READ_TIMEOUT_SEC)
    if proc.returncode != 0:
        raise GitReadError(f"git {' '.join(args[:2])} failed: {(proc.stderr or '').strip()[:200]}")
    return proc.stdout or ""


def _lines(wt, args: list[str]) -> list[str]:
    return [line.strip() for line in _read(wt, args).splitlines() if line.strip()]


def _head(wt) -> str:
    sha = _read(wt, ["rev-parse", "HEAD"]).strip()
    if len(sha) not in (40, 64):
        raise GitReadError("HEAD unreadable")
    return sha


def _parents(wt, sha: str) -> list[str]:
    shas = (_lines(wt, ["rev-list", "--parents", "-n", "1", sha]) or [""])[0].split()
    if not shas or shas[0] != sha:
        raise GitReadError(f"parents of {sha} unreadable")
    return shas[1:]


# ── byte-exact plumbing (paths are Git's bytes; pathspecs literal) ────────────

def _env() -> dict:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LITERAL_PATHSPECS"] = "1"
    env.pop("GIT_ASKPASS", None)
    env.pop("SSH_ASKPASS", None)
    return env


def _run_raw(wt, args: list[str], data: Optional[bytes] = None, extra: Optional[dict] = None
             ) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=str(wt), input=data,
                              capture_output=True, timeout=_RAW_TIMEOUT_SEC, env={**_env(), **(extra or {})})
    except subprocess.TimeoutExpired as exc:
        raise GitReadError(f"git {args[0]} timed out") from exc


def _raw(wt, args: list[str], data: Optional[bytes] = None, extra: Optional[dict] = None) -> bytes:
    proc = _run_raw(wt, args, data, extra)
    if proc.returncode != 0:
        raise GitReadError(f"git {args[0]} failed: {proc.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return proc.stdout


def _arg(raw: bytes) -> str:
    return os.fsdecode(raw)


def _zero(wt) -> str:
    return "0" * len(_head(wt))


def _tree_entry(wt, rev: str, raw: bytes) -> Optional[tuple[str, str]]:
    """``(mode, oid)`` of a path in a commit's tree, or None."""
    for record in _raw(wt, ["ls-tree", "-z", "--full-tree", rev, "--", _arg(raw)]).split(b"\0"):
        meta, _tab, name = record.partition(b"\t")
        if record and name == raw:
            mode, _kind, oid = meta.decode("ascii").split()
            return mode, oid
    return None


def _index_entries(wt, raw: bytes) -> list[list[str]]:
    """The path's index entries ``[mode, oid, stage]`` (several when unmerged)."""
    out = []
    for record in _raw(wt, ["ls-files", "-s", "-z", "--", _arg(raw)]).split(b"\0"):
        meta, _tab, name = record.partition(b"\t")
        if record and name == raw:
            mode, oid, stage = meta.decode("ascii").split()
            out.append([mode, oid, stage])
    return out


def _abs(wt, raw: bytes) -> bytes:
    return os.path.join(os.fsencode(str(wt)), raw)


def _wt_state(wt, raw: bytes) -> Optional[tuple[str, str]]:
    """``(mode, sha256 of the bytes)`` of the worktree path, or None when absent (a directory never matches)."""
    full = _abs(wt, raw)
    try:
        info = os.lstat(full)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        return _SYMLINK, hashlib.sha256(os.readlink(full)).hexdigest()
    if not stat.S_ISREG(info.st_mode):
        return "dir", "<not a file>"
    digest = hashlib.sha256()
    with open(full, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return ("100755" if info.st_mode & stat.S_IXUSR else "100644"), digest.hexdigest()


def _hash_store(wt, path: Path, write: bool) -> str:
    """The blob id of a reflection's stored content (its bytes as they are: no filter)."""
    args = ["hash-object", *(["-w"] if write else []), "--no-filters", "--", str(path)]
    return _raw(wt, args).decode("ascii").strip()


def _hash_worktree(wt, raw: bytes, mode: str) -> str:
    """The worktree content of a path as a blob in the object store (as ``git add`` would)."""
    if mode == _SYMLINK:
        return _raw(wt, ["hash-object", "-w", "--stdin"], os.readlink(_abs(wt, raw))).decode("ascii").strip()
    return _raw(wt, ["hash-object", "-w", "--", _arg(raw)]).decode("ascii").strip()


def _set_index(wt, raw: bytes, entries) -> None:
    """Replace every index entry of the path by ``entries`` (``[mode, oid, stage]``; [] removes it)."""
    data = f"0 {_zero(wt)}\t".encode() + raw + b"\0"
    for mode, oid, stage in entries:
        data += f"{mode} {oid} {stage}\t".encode() + raw + b"\0"
    _raw(wt, ["update-index", "-z", "--index-info"], data)


def _put(wt, raw: bytes, mode: str, oid: str) -> None:
    """The path's index entry and worktree file become the blob (mode kept, symlinks as links)."""
    _set_index(wt, raw, [[mode, oid, "0"]])
    _raw(wt, ["checkout-index", "-f", "-q", "--", _arg(raw)])


def _delete(wt, raw: bytes) -> None:
    """The path leaves the index and the worktree (only that path)."""
    state = _wt_state(wt, raw)
    if state is not None and state[0] != "dir":
        _set_index(wt, raw, [[state[0], _hash_worktree(wt, raw, state[0]), "0"]])
        _raw(wt, ["rm", "-q", "-f", "--", _arg(raw)])
    else:
        _set_index(wt, raw, [])


def _pre_of(wt, raw: bytes) -> dict:
    """A path's state before a step writes it: its index entries and its worktree content (kept as a blob)."""
    state = _wt_state(wt, raw)
    if state is not None and state[0] == "dir":
        raise _Refused("path_not_a_file")
    return {"path": base64.b64encode(raw).decode("ascii"), "index": _index_entries(wt, raw),
            "wt": [state[0], _hash_worktree(wt, raw, state[0])] if state else None}


def _restore_pre(wt, pre: list[dict]) -> None:
    """Put each path back as ``_pre_of`` found it (worktree content, then index entries); ``REVERT_HEAD`` goes."""
    for item in pre:
        raw = base64.b64decode(item["path"])
        if item.get("wt"):
            _put(wt, raw, item["wt"][0], item["wt"][1])
        else:
            _delete(wt, raw)
        _set_index(wt, raw, item.get("index") or [])
    _run_raw(wt, ["update-ref", "-d", "REVERT_HEAD"])


def _settled(wt, head: str) -> bool:
    """HEAD is ``head``, nothing is unmerged and no revert / merge / sequencer state is left. Staged and unstaged
    changes and untracked files are the person's and are allowed (a step checks its own paths itself)."""
    try:
        if _head(wt) != head:
            return False
    except GitReadError:
        return False
    return not git._unmerged_paths(Path(wt)) and git.check_git_operation_in_progress(Path(wt)) is None


def _filemode(wt) -> bool:
    """``core.fileMode`` (default true): whether the worktree's exec bit is meaningful."""
    proc = _run_raw(wt, ["config", "--bool", "core.fileMode"])
    return (proc.stdout or b"").strip() != b"false"


def _admit(_wt_path) -> bool:
    """``open_cancel_session``'s ``owned_dirt``: uncommitted changes (also staged ones) are never touched by this step
    (it writes only the target paths, checks them first and commits only them), so a worktree holding them is
    admitted. An unmerged path or an operation in flight is refused by the step itself (``_apply``)."""
    return True


def _write_commit(wt, operation_id: str, head: str, entries, subject: str, body: str, author_env,
                  allow_empty: bool = False) -> Optional[str]:
    """A commit on ``head`` whose tree is HEAD's with only ``entries`` (``(raw, (mode, oid) | None)``) changed, built
    in a private index file, then HEAD moved to it (compare-and-swap). The worktree's index — a person's staged
    changes of other paths — is never committed. None when the tree is HEAD's (and not ``allow_empty``)."""
    index = _git_path(wt, MARKER_NAME.format(operation_id) + ".index")
    extra = {"GIT_INDEX_FILE": str(index)}
    try:
        _raw(wt, ["read-tree", head], extra=extra)
        data = b"".join((f"{e[0]} {e[1]} 0\t" if e else f"0 {_zero(wt)}\t").encode() + raw + b"\0"
                        for raw, e in entries)
        if data:
            _raw(wt, ["update-index", "-z", "--index-info"], data, extra=extra)
        tree = _raw(wt, ["write-tree"], extra=extra).decode("ascii").strip()
    finally:
        document_write_ports.write_gate("paths", [index], lambda: index.unlink(missing_ok=True))
    if not allow_empty and tree == _read(wt, ["rev-parse", head + "^{tree}"]).strip():
        return None
    proc = git._run_git([*git._GIT_IDENT, "commit-tree", tree, "-p", head, "-m", subject, "-m", body], cwd=wt,
                        author_env=author_env, timeout=GIT_LOCAL_TIMEOUT_SEC)
    commit = (proc.stdout or "").strip()
    if proc.returncode != 0 or len(commit) not in (40, 64):
        raise GitReadError(f"commit-tree failed: {(proc.stderr or '').strip()[:200]}")
    _raw(wt, ["update-ref", "-m", "flowgate: graph time machine", "HEAD", commit, head])
    return commit


def _trailers(body: str) -> dict:
    out: dict = {}
    paths = []
    for line in body.splitlines():
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep:
            continue
        if key in (TRAILER_OPERATION, TRAILER_REVERTS, TRAILER_COMPENSATES, TRAILER_RESOLVES):
            out[key] = value.strip()
        elif key == TRAILER_RESOLVED_PATH and value.strip():
            paths.append(value.strip())
    if paths:
        out[TRAILER_RESOLVED_PATH] = paths
    return out


def _journal(wt, operation_id: str) -> list[tuple[str, dict]]:
    """This operation's commits on the whole first-parent line of HEAD, oldest first. A failed read raises."""
    out = _read(wt, ["log", "--first-parent", "--fixed-strings", f"--grep={TRAILER_OPERATION}: {operation_id}",
                     "--format=%H%x1f%B%x1e", "HEAD"])
    found = []
    for record in out.split("\x1e"):
        sha, _sep, body = record.strip("\r\n").partition("\x1f")
        trailers = _trailers(body)
        if sha.strip() and trailers.get(TRAILER_OPERATION) == operation_id:
            found.append((sha.strip(), trailers))
    found.reverse()
    return found


# ── the step marker (the evidence of an interrupted step) ─────────────────────

def _git_path(wt, name: str) -> Path:
    found = _read(wt, ["rev-parse", "--git-path", name]).strip()
    if not found:
        raise GitReadError("git path unreadable")
    path = Path(found)
    return path if path.is_absolute() else Path(wt) / path


def _marker_path(wt, operation_id: str) -> Path:
    return _git_path(wt, MARKER_NAME.format(operation_id))


def _kept_path(wt, operation_id: str) -> Path:
    return _git_path(wt, MARKER_NAME.format(operation_id) + ".kept")


def _load(path: Path, operation_id: str) -> Optional[dict]:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GitReadError(f"step marker unreadable: {exc}") from exc
    if not isinstance(data, dict) or data.get("operation_id") != operation_id:
        raise GitReadError("step marker of another operation")
    return data


def _store(path: Path, operation_id: str, data: dict) -> None:
    temp = path.with_name(path.name + ".tmp")
    with document_write_ports.write_paths([path, temp]):
        path.parent.mkdir(parents=True, exist_ok=True)
        with document_write_ports.write_paths([temp]), open(temp, "w", encoding="utf-8") as handle:
            json.dump({"operation_id": operation_id, **data}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        document_write_ports.write_gate("paths", [temp, path], lambda: os.replace(temp, path))


def _marker(wt, operation_id: str) -> Optional[dict]:
    return _load(_marker_path(wt, operation_id), operation_id)


def _mark(wt, operation_id: str, step: dict) -> None:
    _store(_marker_path(wt, operation_id), operation_id, step)


def _unmark(wt, operation_id: str) -> None:
    path = _marker_path(wt, operation_id)
    document_write_ports.write_gate("paths", [path], lambda: path.unlink(missing_ok=True))


# ``kept``: the starting state of the paths whose conflict was resolved (committed) in this operation. A compensation
# undoes the resolution commit to HEAD's content; these put back what the paths held before (uncommitted changes).

def _kept(wt, operation_id: str) -> list[dict]:
    return list((_load(_kept_path(wt, operation_id), operation_id) or {}).get("pre") or [])


def _keep(wt, operation_id: str, pre: list[dict]) -> None:
    """Add a resolved conflict's ``pre``; a path already kept keeps its first (= starting) state. Idempotent."""
    kept = _kept(wt, operation_id)
    known = {item["path"] for item in kept}
    added = [item for item in pre if item["path"] not in known]
    if added:
        _store(_kept_path(wt, operation_id), operation_id, {"pre": kept + added})


def _unkeep(wt, operation_id: str) -> None:
    path = _kept_path(wt, operation_id)
    document_write_ports.write_gate("paths", [path], lambda: path.unlink(missing_ok=True))


# ── reflections ───────────────────────────────────────────────────────────────

def _reflection(flow_id: str, target: dict, cache: dict) -> tuple[Optional[dict], Optional[str]]:
    """The recorded reflection of a target's commit, or the reason it cannot be used."""
    from flowgate.delivery.report.reflection import service as reflections
    node = target["node_key"]
    if node not in cache:
        try:
            cache[node] = reflections.card_commits(flow_id, node)
        except Exception:  # noqa: BLE001 — ReflectionUnavailable or worse: unknown, so no revert
            log.warning("Graph Time Machine: reflections unreadable flow=%s node=%s", flow_id, node, exc_info=True)
            cache[node] = None
    if cache[node] is None:
        return None, "reflection_unavailable"
    for commit in cache[node]:
        if commit.get("commit_sha") == target["commit_sha"]:
            return (commit, None) if commit.get("recorded") else (None, "reflection_unrecorded")
    return None, "reflection_unrecorded"


def _stored(row: dict, side: str) -> Optional[Path]:
    from flowgate.delivery.report.reflection import store
    sha = row.get(side + "_sha256")
    if not sha:
        return None
    path = store.verified_blob(row["project_id"], sha)
    if path is None:
        raise _Refused("reflection_content_missing")
    return path


def _safe(raw: bytes) -> bool:
    return bool(raw) and not raw.startswith(b"/") and b"\0" not in raw and all(
        seg not in (b"", b".", b"..", b".git") for seg in raw.split(b"/"))


def _files(wt, flow_id: str, target: dict, commit: dict, skip: set) -> list[dict]:
    """Each file of the reflection (but ``skip``, the paths a conflict resolution already settled) with its check."""
    from flowgate.delivery.report.reflection import service as reflections
    items = []
    filemode = _filemode(wt)
    for f in commit.get("files") or ():
        raw = base64.b64decode(f["path_b64"])
        if raw in skip:
            continue
        if not _safe(raw):
            raise _Refused("reflection_path_unsafe")
        row = reflections.file_row(flow_id, target["node_key"], int(f["file_id"]))
        if not row:
            raise _Refused("reflection_file_missing")
        before, after = _stored(row, "before"), _stored(row, "after")
        head_entry = _tree_entry(wt, "HEAD", raw)
        parent_entry = _tree_entry(wt, commit["parent_sha"], raw) if before and commit.get("parent_sha") else None
        # the reflection keeps no mode: the "after" mode is the reflected commit's own tree entry
        after_entry = _tree_entry(wt, target["commit_sha"], raw) if after else None
        if any(e and e[0] == _GITLINK for e in (head_entry, parent_entry, after_entry)):
            raise _Refused("reflection_submodule")
        after_oid = _hash_store(wt, after, write=False) if after else None
        state = _wt_state(wt, raw)
        same_mode = (head_entry is None or state is None or (head_entry[0] == state[0] if filemode or _SYMLINK in (
            head_entry[0], state[0]) else True))
        matches = ((head_entry[1] if head_entry else None) == after_oid
                   and (head_entry[0] if head_entry else None) == (after_entry[0] if after_entry else None)
                   and _index_entries(wt, raw) == ([[head_entry[0], head_entry[1], "0"]] if head_entry else [])
                   and (state[1] if state else None) == row.get("after_sha256") and same_mode)
        mode = (parent_entry or head_entry or ("100644", None))[0]
        items.append({"raw": raw, "matches": matches, "before": before, "after_oid": after_oid, "mode": mode,
                      "after_mode": (after_entry or head_entry or (mode,))[0]})
    return items


def _record(flow_id: str, wt, commit_sha: str, kind: str, node_key: str, attempt_id: Optional[str]) -> None:
    """The commit's reflection (never raises, never blocks; a failure is the reflection's own ``unrecorded``)."""
    try:
        from flowgate.delivery.report.reflection import record as reflection
        reflection.record_commit(group_id=flow_id, commit_sha=commit_sha, commit_kind=kind, node_key=node_key,
                                 root=Path(wt), attempt_id=attempt_id)
    except Exception:  # noqa: BLE001
        log.warning("Graph Time Machine: reflection of %s not recorded", commit_sha, exc_info=True)


# ── one step ──────────────────────────────────────────────────────────────────

def _commit(session: dict, operation_id: str, head: str, pre: list[dict], entries, subject: str, body: str) -> dict:
    """Commit the step's paths only (``entries``, already written to the index and worktree). ``ok`` / ``empty``
    with the marker gone, ``blocked`` with the paths put back, or ``unsettled`` (the marker stays for the next run)."""
    wt = session["wt_path"]
    try:
        commit = _write_commit(wt, operation_id, head, entries, subject, body, session.get("author_env"))
    except GitReadError:
        log.warning("Graph Time Machine commit failed operation=%s", operation_id, exc_info=True)
        return _undo_step(session, operation_id, head, pre, "commit_failed")
    if commit is None:
        _unmark(wt, operation_id)
        return {"kind": "empty", "commit": None, "sub": "empty_revert"}
    if not _settled(wt, commit) or any(_index_entries(wt, raw) != ([[e[0], e[1], "0"]] if e else [])
                                       for raw, e in entries):
        return {"kind": "unsettled", "commit": commit, "sub": "commit_unsettled"}
    _unmark(wt, operation_id)
    return {"kind": "ok", "commit": commit, "sub": None}


def _undo_step(session: dict, operation_id: str, head: str, pre: list[dict], sub: str) -> dict:
    wt = session["wt_path"]
    try:
        _restore_pre(wt, pre)
    except GitReadError:
        log.warning("Graph Time Machine could not put a step back operation=%s", operation_id, exc_info=True)
    if not _settled(wt, head):
        return {"kind": "unsettled", "commit": None, "sub": "restore_failed"}
    _unmark(wt, operation_id)
    return {"kind": "blocked", "commit": None, "sub": sub}


def _revert_step(session: dict, flow_id: str, operation_id: str, target: dict, commit: dict, first_parent: str,
                 skip: set, context: dict) -> dict:
    """Check, then restore the commit's files from its reflection (one revert commit), or park the files that differ
    in the conflict window. ``ok`` / ``empty`` / ``conflict`` / ``blocked`` / ``unsettled``."""
    wt = session["wt_path"]
    head = _head(wt)
    sha = target["commit_sha"]
    try:
        items = _files(wt, flow_id, target, commit, skip)
    except _Refused as refused:
        return {"kind": "blocked", "commit": None, "sub": refused.code}
    if not items:
        return {"kind": "empty", "commit": None, "sub": "nothing_left"}
    differ = [i for i in items if not i["matches"]]
    if differ:                                   # caught before anything is written: nothing is overwritten
        return _park(session, flow_id, operation_id, target, differ, head, context)
    try:
        pre = [_pre_of(wt, i["raw"]) for i in items]
    except _Refused as refused:
        return {"kind": "blocked", "commit": None, "sub": refused.code}
    _mark(wt, operation_id, {"kind": STEP_REVERT, "commit": sha, "head": head, "pre": pre})
    entries = []
    try:
        for item in items:                       # newest commit first: this commit's before is the older one's after
            if item["before"] is not None:
                entry = (item["mode"], _hash_store(wt, item["before"], write=True))
                _put(wt, item["raw"], *entry)
            else:
                entry = None
                _delete(wt, item["raw"])
            entries.append((item["raw"], entry))
    except GitReadError:
        log.warning("Graph Time Machine restore failed operation=%s commit=%s", operation_id, sha, exc_info=True)
        return _undo_step(session, operation_id, head, pre, "restore_failed")
    outcome = _commit(session, operation_id, head, pre, entries, git.cancel_subject(_subject(wt, sha)),
                      _revert_body(flow_id, operation_id, target, first_parent))
    if outcome["kind"] == "ok":
        _record(flow_id, wt, outcome["commit"], "revert", target["node_key"], target.get("attempt_id"))
    return outcome


def _park(session: dict, flow_id: str, operation_id: str, target: dict, items: list[dict], head: str,
          context: dict) -> dict:
    """The files that differ from their "after" become a TR conflict session (the existing conflict window): only
    their index entries change (three stages); the worktree files are not written — the window shows the stages."""
    from flowgate.delivery.gate.merge.conflict import open_tr_conflict_session
    wt = session["wt_path"]
    sha = target["commit_sha"]
    try:
        pre = [_pre_of(wt, i["raw"]) for i in items]
    except _Refused as refused:
        return {"kind": "blocked", "commit": None, "sub": refused.code}
    _mark(wt, operation_id, {"kind": STEP_CONFLICT, "commit": sha, "head": head, "pre": pre})
    parked = None
    try:
        for item, before in zip(items, pre):
            stages = []
            if item["after_oid"]:
                stages.append([item["after_mode"], item["after_oid"], "1"])
            if before["wt"]:
                stages.append([before["wt"][0], before["wt"][1], "2"])
            if item["before"] is not None:
                stages.append([item["mode"], _hash_store(wt, item["before"], write=True), "3"])
            _set_index(wt, item["raw"], stages)
        _raw(wt, ["update-ref", "REVERT_HEAD", sha])       # the conflict reads as a revert in flight (sweeps, gates)
        parked = open_tr_conflict_session(
            session, kind=git.db_git.SESSION_KIND_TR_REVERT, group_id=flow_id, ledger_row_id=0,
            doc_id=str(target.get("doc_id") or ""), doc_code=str(target.get("node_key") or ""), target_sha=sha,
            original_sha=sha, subject=git.cancel_subject(_subject(wt, sha)),
            body=_resolution_body(flow_id, operation_id, target, [p["path"] for p in pre]),
            extra_context={CONTEXT_KEY: {"operation_id": operation_id, "flow_id": flow_id,
                                         "run_id": context.get("run_id"), "node_key": target["node_key"],
                                         "attempt_id": target.get("attempt_id"), "commit_sha": sha}})
    except Exception:  # noqa: BLE001 — not parked: put back below
        log.warning("Graph Time Machine could not park its conflict operation=%s commit=%s", operation_id, sha,
                    exc_info=True)
        parked = None
    if not parked:
        return _undo_step(session, operation_id, head, pre, "conflict_not_parked")
    return {"kind": "conflict", "commit": None, "sub": "conflict",
            "conflict_session": {"merge_id": parked["merge_id"], "files": parked["files"], "commit_sha": sha,
                                 "node_key": target["node_key"]}}


def _changes(wt, parent: str, sha: str) -> list[tuple[bytes, Optional[tuple[str, str]], Optional[tuple[str, str]]]]:
    parts = _raw(wt, ["diff-tree", "-r", "-z", "--no-renames", "--no-commit-id", "--raw", parent, sha]).split(b"\0")
    out, i = [], 0
    while i + 1 < len(parts):
        head, raw = parts[i].decode("ascii"), parts[i + 1]
        i += 2
        old_mode, new_mode, old_oid, new_oid, status = head[1:].split(" ")
        out.append((raw, None if status.startswith("A") else (old_mode, old_oid),
                    None if status.startswith("D") else (new_mode, new_oid)))
    return out


def _undo_commit(session: dict, flow_id: str, operation_id: str, made: str, node_key: str) -> dict:
    """Compensation of one commit of this operation: its paths back to its parent's entries (only those paths;
    a path changed since — by a person, uncommitted — refuses, nothing is overwritten)."""
    wt = session["wt_path"]
    head = _head(wt)
    changes = _changes(wt, _parents(wt, made)[0], made)
    for raw, _old, _new in changes:
        entry = _tree_entry(wt, "HEAD", raw)
        index = _index_entries(wt, raw)
        if index != ([[entry[0], entry[1], "0"]] if entry else []):
            return {"kind": "blocked", "commit": None, "sub": "compensation_changed"}
        state = _wt_state(wt, raw)
        if entry is None:
            unchanged = state is None
        else:
            unchanged = state is not None and state[0] != "dir" and _run_raw(
                wt, ["diff", "--quiet", "--", _arg(raw)]).returncode == 0
        if not unchanged:
            return {"kind": "blocked", "commit": None, "sub": "compensation_changed"}
    try:
        pre = [_pre_of(wt, raw) for raw, _o, _n in changes]
    except _Refused as refused:
        return {"kind": "blocked", "commit": None, "sub": refused.code}
    _mark(wt, operation_id, {"kind": STEP_COMPENSATE, "commit": made, "head": head, "pre": pre})
    try:
        for raw, old, _new in changes:
            if old is not None:
                _put(wt, raw, old[0], old[1])
            else:
                _delete(wt, raw)
    except GitReadError:
        return _undo_step(session, operation_id, head, pre, "restore_failed")
    outcome = _commit(session, operation_id, head, pre, [(raw, old) for raw, old, _new in changes],
                      git.cancel_subject(_subject(wt, made)), _compensation_body(flow_id, operation_id, made))
    if outcome["kind"] == "ok":
        _record(flow_id, wt, outcome["commit"], "revert", node_key, None)
    return outcome


def _revert_body(flow_id: str, operation_id: str, target: dict, first_parent: str) -> str:
    return (f"This reverts commit {target['commit_sha']}, reversing\nchanges made to {first_parent}.\n\n"
            f"FlowGate: Graph Time Machine revert of node {target['node_key']} (flow {flow_id}): the files of its "
            f"reflection restored to their \"before\" content.\n\n"
            f"{TRAILER_OPERATION}: {operation_id}\nFlowGate-Attempt: {target['attempt_id']}\n"
            f"{TRAILER_REVERTS}: {target['commit_sha']}")


def _resolution_body(flow_id: str, operation_id: str, target: dict, paths_b64: list[str]) -> str:
    return (f"Resolves the Graph Time Machine conflict of commit {target['commit_sha']}.\n\n"
            f"FlowGate: Graph Time Machine conflict resolution of node {target['node_key']} (flow {flow_id}).\n\n"
            f"{TRAILER_OPERATION}: {operation_id}\nFlowGate-Attempt: {target['attempt_id']}\n"
            f"{TRAILER_RESOLVES}: {target['commit_sha']}"
            + "".join(f"\n{TRAILER_RESOLVED_PATH}: {p}" for p in paths_b64))


def _compensation_body(flow_id: str, operation_id: str, revert: str) -> str:
    return (f"This reverts commit {revert}.\n\n"
            f"FlowGate: Graph Time Machine compensation (flow {flow_id}).\n\n"
            f"{TRAILER_OPERATION}: {operation_id}\n{TRAILER_COMPENSATES}: {revert}")


def _subject(wt, sha: str) -> str:
    try:
        return (_lines(wt, ["log", "-1", "--format=%s", sha]) or [sha[:12]])[0]
    except GitReadError:
        return sha[:12]                                      # only the message's subject; nothing is decided on it


def _compensate(session: dict, flow_id: str, operation_id: str, made: list[str], compensated: dict[str, str],
                base: Optional[str], nodes: dict[str, str]) -> bool:
    """Undo this operation's commits (``made``, in the order they were made) newest first, skipping the ones a
    resumed compensation already undid; True once the tree is the operation's starting tree ``base`` again, the
    paths of its resolved conflicts hold their starting content again (``kept``) and the worktree is settled."""
    wt = session["wt_path"]
    for commit in reversed(made):
        if commit in compensated:
            continue
        outcome = _undo_commit(session, flow_id, operation_id, commit, nodes.get(commit, ""))
        if outcome.get("kind") not in ("ok", "empty"):
            return False
    if not (bool(base) and tr_commit_service._tree_matches(session, base) and _settled(wt, _head(wt))):
        return False
    kept = _kept(wt, operation_id)
    if kept:
        try:
            _restore_pre(wt, kept)                           # idempotent: a resumed run writes the same again
        except GitReadError:
            log.warning("Graph Time Machine could not put resolved paths back operation=%s", operation_id,
                        exc_info=True)
            return False
        _unkeep(wt, operation_id)
    return _settled(wt, _head(wt))


def _line(target: dict, revert: Optional[str], outcome: str) -> dict:
    return {"attempt_id": target["attempt_id"], "node_key": target["node_key"], "commit_sha": target["commit_sha"],
            "revert_commit": revert, "outcome": outcome,
            **({'ledger_row_id': target['ledger_row_id']} if target.get('ledger_row_id') else {})}


def _failed(reason: str, made: list[str], **extra) -> dict:
    return {"status": FAILED, "reason": reason, **extra, "reverts": [{"revert_commit": r} for r in made]}


def _apply(session: dict, flow_id: str, operation_id: str, targets: list[dict], recorded: list[dict],
           resume: bool, integration_head_inputs: list[dict] = (), context: Optional[dict] = None) -> dict:
    wt = session["wt_path"]
    context = context or {}
    aborted = None
    step = _marker(wt, operation_id)
    if step is not None:
        if _head(wt) == step.get("head"):
            # the step did not commit: interrupted (a crash), or a parked conflict given up (its session closed)
            if "pre" in step:
                _restore_pre(wt, step.get("pre") or [])
            else:                                            # a marker of the earlier ``git revert`` step
                git.restore_after_failed_revert(session)
            if not _settled(wt, _head(wt)):
                return _failed("restore_failed", [], cause="interrupted_step", step=step.get("kind"),
                               commit_sha=step.get("commit"))
            if step.get("kind") == STEP_CONFLICT:
                aborted = step.get("commit")
        elif step.get("kind") == STEP_CONFLICT:              # HEAD moved: the conflict's resolution was committed
            _run_raw(wt, ["update-ref", "-d", "REVERT_HEAD"])
            _keep(wt, operation_id, step.get("pre") or [])   # a later give-up puts these paths back as they were
        _unmark(wt, operation_id)                            # HEAD moved: the step's commit was made

    found = _journal(wt, operation_id)
    done: dict[str, str] = {}
    compensated: dict[str, str] = {}
    resolved: dict[str, set] = {}
    resolutions: dict[str, str] = {}
    made: list[str] = []                                        # every commit of this operation, oldest first
    nodes = {t["commit_sha"]: t["node_key"] for t in targets}
    made_nodes: dict[str, str] = {}
    for sha, trailers in found:
        if trailers.get(TRAILER_REVERTS):
            done.setdefault(trailers[TRAILER_REVERTS], sha)
            made.append(sha)
            made_nodes[sha] = nodes.get(trailers[TRAILER_REVERTS], "")
        if trailers.get(TRAILER_RESOLVES):
            target_sha = trailers[TRAILER_RESOLVES]
            resolved.setdefault(target_sha, set()).update(
                base64.b64decode(p) for p in trailers.get(TRAILER_RESOLVED_PATH) or ())
            resolutions[target_sha] = sha
            made.append(sha)
            made_nodes[sha] = nodes.get(target_sha, "")
        if trailers.get(TRAILER_COMPENSATES):
            compensated.setdefault(trailers[TRAILER_COMPENSATES], sha)
    for r in recorded:                                          # the DB journal's reverts (``git_applied``)
        sha = r.get("commit_sha")
        if r.get("revert_commit") and (done.get(sha) or resolutions.get(sha)) != r["revert_commit"]:
            return _failed("journal_mismatch", made, commit_sha=sha)
    head = _head(wt)
    base = _parents(wt, made[0])[0] if made else head

    def refuse(reason: str, sha: Optional[str] = None, **extra) -> dict:
        return {"status": BLOCKED, "reason": reason, "commit_sha": sha, "compensated": False, "reverts": [], **extra}

    if not made and aborted is None and step is None:
        # nothing of the operation yet: no operation in flight. Staged changes are allowed: a staged target file
        # differs from its "after" (the conflict window), others are never committed (``_write_commit``).
        if git.check_git_operation_in_progress(Path(wt)) is not None or git._unmerged_paths(Path(wt)):
            return refuse("git_operation_in_progress")
    line = {sha: i for i, sha in enumerate(_lines(wt, ["rev-list", "--first-parent", "HEAD"]))}

    refused = None
    plan = []
    for target in targets:
        sha = target["commit_sha"]
        if sha not in line:
            refused = refused or ("integration_commit_off_branch", sha)
            continue
        parents = _parents(wt, sha)
        verified = (len(parents) == 1 and parents[0] == target.get('parent_commit')) if target.get('kind') == 'tr2' else (
            len(parents) >= 2 and target.get('result_commit') in parents[1:])
        if not verified:
            refused = refused or ("integration_commit_unverified", sha)
        else:
            plan.append((line[sha], target, parents[0]))
    plan.sort(key=lambda item: item[0])                         # newest first on the first-parent line

    def stop(reason: str, sha: Optional[str], **extra) -> dict:
        if not made:
            if _settled(wt, base):
                return refuse(reason, sha, **extra)
            return _failed("restore_failed", made, cause=reason, commit_sha=sha)
        if _compensate(session, flow_id, operation_id, made, compensated, base, made_nodes):
            return {"status": BLOCKED, "reason": reason, "commit_sha": sha, "compensated": True, "reverts": [],
                    **extra}
        return _failed("compensation_failed", made, cause=reason, commit_sha=sha)

    if compensated:
        return stop("compensation_resumed", None)               # a compensation had begun: finish it
    if aborted is not None:
        return stop("conflict_aborted", aborted)                # the conflict window was given up
    if refused:
        return stop(*refused)
    # Conflict joins can have consumed work without a graph edge. Verify the
    # immutable input HEADs under the cancel session's Git lock, before the first
    # revert (also on recovery). Never invalidate only half of that dependency.
    for consumer in integration_head_inputs:
        consumed = consumer.get("input_commit")
        if not consumed:
            return stop("integration_head_input_missing", None)
        resolved_input = _read(wt, ["rev-parse", "--verify", consumed + "^{commit}"]).strip()
        if resolved_input != consumed:
            return stop("integration_head_input_unverified", consumed)
        if consumer.get("selected"):
            continue
        for _i, target, _parent in plan:
            ancestry = git._run_git(["merge-base", "--is-ancestor", target["commit_sha"], consumed],
                                    cwd=wt, timeout=git.GIT_READ_TIMEOUT_SEC)
            if ancestry.returncode == 0:
                return stop("integration_head_dependency", target["commit_sha"])
            if ancestry.returncode != 1:
                raise GitReadError("integration HEAD ancestry unreadable")
    # every commit to undo must have its reflection recorded, before anything is written
    cache: dict = {}
    reflections: dict[str, dict] = {}
    for _i, target, _parent in plan:
        sha = target["commit_sha"]
        if sha in done:
            continue
        commit, reason = _reflection(flow_id, target, cache)
        if reason:
            return stop(reason, sha, node_key=target["node_key"])
        reflections[sha] = commit
    for sha, node_key in made_nodes.items():                    # a crash between a commit and its record
        if sha not in compensated:
            _record(flow_id, wt, sha, "conflict_resolution" if sha in resolutions.values() else "revert",
                    node_key, None)
    reverts = []
    for index, (_i, target, first_parent) in enumerate(plan):
        sha = target["commit_sha"]
        if sha in done:
            reverts.append(_line(target, done[sha], REVERTED))
            continue
        outcome = _revert_step(session, flow_id, operation_id, target, reflections[sha], first_parent,
                               resolved.get(sha, set()), context)
        kind = outcome.get("kind")
        if kind == "ok":
            made.append(outcome["commit"])
            made_nodes[outcome["commit"]] = target["node_key"]
            reverts.append(_line(target, outcome["commit"], REVERTED))
        elif kind == "empty":
            if sha in resolutions:                              # every file went through the conflict window
                reverts.append(_line(target, resolutions[sha], REVERTED))
            else:
                reverts.append(_line(target, None, EMPTY))      # nothing of it left on the branch
        elif kind == "conflict":
            # the screen's steps: the cards done, the one in the conflict window, the ones still waiting
            return {"status": CONFLICT, "reason": "conflict", "commit_sha": sha,
                    "conflict_session": outcome.get("conflict_session"), "reverts": reverts,
                    "pending": [{"node_key": t["node_key"], "commit_sha": t["commit_sha"]}
                                for _j, t, _p in plan[index + 1:]]}
        elif kind == "unsettled":
            return _failed("restore_failed", made + ([outcome["commit"]] if outcome.get("commit") else []),
                           cause=outcome.get("sub"), commit_sha=sha)
        else:
            return stop(outcome.get("sub") or "restore_blocked", sha)
    _unkeep(wt, operation_id)                                   # done: nothing is given up any more
    return {"status": OK, "reverts": reverts, "pre_head": base}


def abort_conflict(wt_path, operation_id: str) -> bool:
    """A parked conflict given up (the conflict window's abort, its TTL sweep): its files back as the step found
    them (index and worktree, only those paths), ``REVERT_HEAD`` gone. The marker stays: the operation's next run
    reads it as given up and compensates. True once nothing unmerged or in flight is left."""
    wt = Path(wt_path)
    step = _marker(wt, operation_id)
    if step and step.get("kind") == STEP_CONFLICT and _head(wt) == step.get("head"):
        _restore_pre(wt, step.get("pre") or [])
    else:
        _run_raw(wt, ["update-ref", "-d", "REVERT_HEAD"])
    return not git._unmerged_paths(wt) and git.check_git_operation_in_progress(wt) is None


def commit_resolution(wt_path, operation_id: str, subject: str, body: str, author_env=None) -> str:
    """The conflict window's commit of a parked conflict (``conflict.commit_tr_conflict``, under the group's G): one
    commit of the parked paths only — their resolved index entries — on the HEAD the step parked at, made even when it
    keeps the tree (the commit tells the operation the paths are settled). Staged changes of other paths stay staged;
    ``REVERT_HEAD`` goes. No ``git commit`` / ``git revert``. Raises ``GitReadError`` when the parked step is not
    there or a path is still unmerged."""
    wt = Path(wt_path)
    step = _marker(wt, operation_id)
    head = _head(wt)
    if not step or step.get("kind") != STEP_CONFLICT or step.get("head") != head:
        raise GitReadError("no parked Graph Time Machine conflict at HEAD")
    entries = []
    for item in step.get("pre") or ():
        raw = base64.b64decode(item["path"])
        index = _index_entries(wt, raw)
        if any(e[2] != "0" for e in index):
            raise GitReadError("a parked path is still unmerged")
        entries.append((raw, (index[0][0], index[0][1]) if index else None))
    commit = _write_commit(wt, operation_id, head, entries, subject, body, author_env, allow_empty=True)
    _run_raw(wt, ["update-ref", "-d", "REVERT_HEAD"])
    return commit


def resolution_committed(wt_path, operation_id: str, commit_sha: str) -> bool:
    """Server restart: the parked conflict of ``commit_sha`` was already resolved — its resolution commit is on HEAD's
    first-parent line and HEAD is past the step's parked HEAD — so its session may be closed and the operation go on."""
    wt = Path(wt_path)
    step = _marker(wt, operation_id)
    if step and step.get("kind") == STEP_CONFLICT and step.get("head") == _head(wt):
        return False
    return any(t.get(TRAILER_RESOLVES) == commit_sha for _sha, t in _journal(wt, operation_id))


def _open_session(flow_id: str, targets: list[dict], owned_dirt) -> dict:
    """Recreate only a slot released by gate cleanup, at its journaled end HEAD, then apply the normal gates.

    Provisioning takes its own G/M outside the Flow guard; open_cancel_session subsequently takes G and rechecks
    cleanliness, membership and the commits. No older checkpoint is substituted for the actual end HEAD.
    """
    shas = [t["commit_sha"] for t in targets]
    opened = git.open_cancel_session(flow_id, shas, owned_dirt=owned_dirt)
    if opened.get("ok") or opened.get("blocked_reason") != "no_worktree":
        return opened
    from flowgate.delivery.gate.decisions.publish import cleanup
    from flowgate.workspace.project.repository import groups
    try:
        if not cleanup.slot_released(flow_id):
            return opened
        project_id = (groups.get_by_id(flow_id) or {}).get("project_id")
        start, refused = cleanup.restore_point(project_id, flow_id)
        if not refused and not start:
            return opened                         # existing slot: preserve the original refusal
        if not refused and git.ensure_worktree(project_id, git._module_of(flow_id), flow_id,
                                               trigger="graph_time_machine", start_point=start) != "ok":
            refused = "gate_restore_worktree_failed"
        if refused:
            return {"ok": False, "blocked_reason": "git_busy" if refused == "git_busy" else "no_worktree",
                    "block_sub": refused}
    except Exception:  # noqa: BLE001 — no revert started; leave the normal gate closed
        log.exception("Graph Time Machine slot restore failed flow=%s", flow_id)
        return {"ok": False, "blocked_reason": "no_worktree", "block_sub": "gate_restore_failed"}
    return git.open_cancel_session(flow_id, shas, owned_dirt=owned_dirt)


def apply(flow_id: str, operation_id: str, targets: list[dict], *, resume: bool = False,
          recorded: Optional[list[dict]] = None,
          integration_head_inputs: Optional[list[dict]] = None, context: Optional[dict] = None) -> dict:
    """Outside every Flow guard and DB transaction. ``{"status": ok, "reverts", "pre_head"}``, ``conflict`` (files
    parked in the conflict window: ``conflict_session``; the operation goes on once it is resolved or given up),
    ``blocked`` (proven: nothing of the operation on the branch, the worktree settled — refused, or compensated),
    ``failed`` (unknown or not restorable: the operation's partial failure) or, on a resume, ``deferred`` (the
    session cannot be opened now — e.g. its conflict still open; tried again later). ``recorded``: the reverts the DB
    journal's ``git_applied`` holds, checked against the branch. ``context``: ``run_id`` for a parked conflict."""
    if not targets:
        return {"status": OK, "reverts": [], "pre_head": None}
    opened = _open_session(flow_id, targets, _admit)
    if not opened.get("ok"):
        # A first run has made nothing yet; a resumed one may have reverts on the branch it cannot see now.
        return {"status": DEFERRED if resume else BLOCKED, "reason": opened.get("blocked_reason"),
                "sub": opened.get("block_sub"), "compensated": False, "reverts": []}
    session = opened["session"]
    try:
        return _apply(session, flow_id, operation_id, targets, list(recorded or ()), resume,
                      list(integration_head_inputs or ()), context)
    except GitReadError as exc:
        log.error("Graph Time Machine Git read failed flow=%s operation=%s: %s", flow_id, operation_id, exc)
        return _failed("git_read_failed", [], cause=str(exc)[:500])
    except Exception as exc:  # noqa: BLE001 — the branch state is unknown: a partial failure, resumed at the start
        log.exception("Graph Time Machine Git step failed flow=%s operation=%s", flow_id, operation_id)
        return _failed("git_error", [], cause=f"{type(exc).__name__}: {exc}"[:500])
    finally:
        git.close_cancel_session(session)
