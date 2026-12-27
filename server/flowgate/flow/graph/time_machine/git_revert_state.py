"""The durable evidence and plain reads of the Time Machine's Git step: no process is started here.

Split out of ``git_revert.py`` (see its docstring for the whole step): the outcome and trailer constants, the Git
reads through the merge review service (``_read``, ``_head``, ``_parents``), a path's worktree state, the step's
marker and kept files in the worktree's own Git directory, the trailers and journal of an operation's commits, the
commit message bodies, the reflection reads and the cancel session of a step. The Git commands that write
(``_run_raw`` and everything built on it) stay in ``git_revert``, which re-exports every name here.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import stat
from pathlib import Path
from typing import Optional

from flowgate.flow.graph.ports import card_document_ports as document_write_ports
from flowgate.delivery.gate.merge import review as git

# The logger of ``git_revert.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.flow.graph.time_machine.git_revert")


OK, BLOCKED, FAILED, DEFERRED, CONFLICT = "ok", "blocked", "failed", "deferred", "conflict"
REVERTED, EMPTY = "reverted", "empty"
TRAILER_OPERATION = "FlowGate-Time-Machine"
TRAILER_REVERTS = "FlowGate-Reverts"
TRAILER_COMPENSATES = "FlowGate-Compensates"
TRAILER_RESOLVES = "FlowGate-Resolves"
TRAILER_RESOLVED_PATH = "FlowGate-Resolved-Path"
STEP_REVERT, STEP_COMPENSATE, STEP_CONFLICT = "revert", "compensate", "conflict"
STEP_MOVE = "move"              # a conflict of the commits laid on a moved branch again (``branch_moves``)
MARKER_NAME = "flowgate-time-machine-{}.json"
# the key of a parked conflict session's context naming its operation (conflict.py, operation.py)
CONTEXT_KEY = "graph_time_machine"
REFLECTION_REASONS = ("reflection_unrecorded", "reflection_unavailable")
_GITLINK, _SYMLINK = "160000", "120000"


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


def _arg(raw: bytes) -> str:
    return os.fsdecode(raw)


def _zero(wt) -> str:
    return "0" * len(_head(wt))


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


def _settled(wt, head: str) -> bool:
    """HEAD is ``head``, nothing is unmerged and no revert / merge / sequencer state is left. Staged and unstaged
    changes and untracked files are the person's and are allowed (a step checks its own paths itself)."""
    try:
        if _head(wt) != head:
            return False
    except GitReadError:
        return False
    return not git._unmerged_paths(Path(wt)) and git.check_git_operation_in_progress(Path(wt)) is None


def _admit(_wt_path) -> bool:
    """``open_cancel_session``'s ``owned_dirt``: uncommitted changes (also staged ones) are never touched by this step
    (it writes only the target paths, checks them first and commits only them), so a worktree holding them is
    admitted. An unmerged path or an operation in flight is refused by the step itself (``_apply``)."""
    return True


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


def _record(flow_id: str, wt, commit_sha: str, kind: str, node_key: str, attempt_id: Optional[str]) -> None:
    """The commit's reflection (never raises, never blocks; a failure is the reflection's own ``unrecorded``)."""
    try:
        from flowgate.delivery.report.reflection import record as reflection
        reflection.record_commit(group_id=flow_id, commit_sha=commit_sha, commit_kind=kind, node_key=node_key,
                                 root=Path(wt), attempt_id=attempt_id)
    except Exception:  # noqa: BLE001
        log.warning("Graph Time Machine: reflection of %s not recorded", commit_sha, exc_info=True)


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


def _line(target: dict, revert: Optional[str], outcome: str) -> dict:
    return {"attempt_id": target["attempt_id"], "node_key": target["node_key"], "commit_sha": target["commit_sha"],
            "revert_commit": revert, "outcome": outcome,
            **({"kind": target["kind"]} if target.get("kind") == "direct_commit" else {}),
            **({'ledger_row_id': target['ledger_row_id']} if target.get('ledger_row_id') else {})}


def _failed(reason: str, made: list[str], **extra) -> dict:
    return {"status": FAILED, "reason": reason, **extra, "reverts": [{"revert_commit": r} for r in made]}


def resolution_committed(wt_path, operation_id: str, commit_sha: str) -> bool:
    """Server restart: the parked conflict of ``commit_sha`` was already resolved — its resolution commit is on HEAD's
    first-parent line and HEAD is past the step's parked HEAD — so its session may be closed and the operation go on."""
    wt = Path(wt_path)
    step = _marker(wt, operation_id)
    if step and step.get("kind") == STEP_MOVE:
        return bool(step.get("resolved"))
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
