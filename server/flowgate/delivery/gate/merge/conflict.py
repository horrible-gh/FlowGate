"""Conflict-session lifecycle and merge-conflict resolution.

Extracted from git_service.py (Appendix A).
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import difflib
import hashlib
import logging
import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.repository.git_integration import (
    MERGE_REVIEW_SESSION_KINDS as _MERGE_REVIEW_KINDS,
    is_branch_merge_session as _is_branch_merge_session,
    session_owner_type as _session_owner_type,
    session_project_id as _session_project_id,
)

from flowgate.delivery.gate.merge import conflict_companions
from flowgate.delivery.gate.publish import approval_intent
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC
from flowgate.delivery.gate.merge.commit import _acquire_group_lock, _release_group_lock
from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg

_log = logging.getLogger(__name__)

TR_CONFLICT_REVIEW_OPEN = "open"
TR_CONFLICT_REVIEW_RESOLVED = "resolved"
# ``context.abort_failure.trigger`` of a failed Graph
# attempt merge give-up (person, sweep or Stop).
GRAPH_ATTEMPT_ABORT_TRIGGER = "graph_attempt_abort"

_CONFLICT_SEP_RE = re.compile(r"^={7}$")
_CONFLICT_BASE_RE = re.compile(r"^\|{7}( |$)")
_CONFLICT_CHUNK_GROUP_MAX_COMMON_LINES = 3
_SUPERSEDE_SIDES = ("ours", "theirs")
# A dropped line counts as "changed in place" only when the kept side's replacement
# run holds an edited version of it (difflib ratio). This pairs lines; it never admits
# a chunk by an overall inclusion rate.
_SUPERSEDE_CHANGED_LINE_MIN_RATIO = 0.6
# flowgate.v02test.0068: one side rewrote the function the other side added lines to. The kept
# side then carries those lines somewhere else in the file, or in a reworded form, and the
# in-place evidence above can never see them. A dropped line is "carried" only by a line of the
# SUBMITTED file at least this similar (an exact copy included) - stricter than the in-place
# ratio because the whole file is searched, not the line's own place.
_SUPERSEDE_CARRIED_LINE_MIN_RATIO = 0.7
_SUPERSEDE_HINT = (
    "Use a per-file `supersede` declaration ({\"side\": \"ours|theirs\", \"reason\": \"...\"}) "
    "ONLY when the side you kept already contains the other side's changes; otherwise merge "
    "both sides' changes into the chunk. When the kept side restructured the code (the other "
    "side's lines no longer fit in place), every line the other side added must still be in "
    "the file you submit - moved to its new place or reworded there - and the declaration is "
    "accepted; a line with no counterpart anywhere in the file is listed in removed_lines and "
    "must be added back. For verified target-side moves, submit per-file "
    "companion_files: [{path, content}] using companion_candidates from the conflict query; "
    "preserve the incoming chunk in that file and declare supersede side=ours."
)


# ── the earlier implementation: line endings of conflict files ────────────────────────────────────
#
# merge 98 wrote its six resolved files through `Path.write_text`, which on the
# Windows server turns every "\n" into "\r\n": the LF i18n files and two LF server files
# came out CRLF and the CRLF WorkPlanEditor.vue came out "\r\r\n" (6132cf58). From then on
# every group touching those files met a whole-file EOL conflict — 0594's ten conflict
# files were 83% EOL noise. Two things below stop that: a resolution is written in the
# file's own line ending (`_write_resolved_file`), and a conflict that is only a line-ending
# difference is merged on LF-normalised text and taken out of the resolver's hands
# (`separate_eol_conflicts`).

_EOL_ATTR_RE = re.compile(r": eol: (lf|crlf)\s*$")


def _git_bytes(args: list[str], cwd: Path) -> Optional[bytes]:
    """Raw stdout of a read-only git command (``_run_git`` decodes text, which would fold
    the very line endings this has to see). None on any failure."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, env=env,
            timeout=GIT_LOCAL_TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def _majority_eol(data: bytes) -> str:
    return "crlf" if data.count(b"\r\n") * 2 > data.count(b"\n") else "lf"


def _path_eol(root: Path, path: str, fallback: Optional[bytes] = None) -> str:
    """The line ending a resolved ``path`` is written in: the repo's ``eol`` attribute when
    it names one, otherwise whatever the checked-out HEAD version uses (so the resolution
    adds no line-ending churn to the branch it lands on), otherwise ``fallback``'s, else LF.
    """
    from flowgate.delivery.gate.merge import review as _gs

    attr = _gs._run_git(["check-attr", "eol", "--", path], cwd=root)
    match = _EOL_ATTR_RE.search((attr.stdout or "").strip()) if attr.returncode == 0 else None
    if match:
        return match.group(1)
    head = _git_bytes(["cat-file", "blob", f"HEAD:{path}"], root)
    if head is not None:
        return _majority_eol(head)
    if fallback is not None:
        return _majority_eol(fallback)
    return "lf"


def _encode_eol(content: str, eol: str) -> bytes:
    text = content.replace("\r\n", "\n")
    if eol == "crlf":
        text = text.replace("\n", "\r\n")
    return text.encode("utf-8", errors="surrogateescape")


def _write_resolved_file(root: Path, path: str, target: Path, content: str) -> None:
    """Write a resolution in bytes, in the file's own line ending — never text mode."""
    target.parent.mkdir(parents=True, exist_ok=True)
    document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(_encode_eol(content, _path_eol(root, path))))


def _marker_labels(text: str) -> tuple[str, str, str]:
    """``(ours, base, theirs)`` labels of the first conflict chunk git wrote, so a
    re-merged file carries the same marker lines the original merge produced."""
    ours = base = theirs = None
    for line in text.splitlines():
        if ours is None and line.startswith("<<<<<<< "):
            ours = line[8:].strip()
        elif base is None and _CONFLICT_BASE_RE.match(line):
            base = line[8:].strip()
        elif theirs is None and line.startswith(">>>>>>> "):
            theirs = line[8:].strip()
        if ours is not None and base is not None and theirs is not None:
            break
    return ours or "HEAD", base or "merged common ancestors", theirs or "theirs"


# `git merge-file` reports the number of conflicts as its exit status, capped at 127.
_MERGE_FILE_MAX_CONFLICT_EXIT = 127


def _eol_normalized_merge(root: Path, path: str) -> Optional[tuple[int, bytes]]:
    """Re-run the 3-way merge of an unmerged ``path`` with every stage's CRLF folded to LF.

    Returns ``(conflict_count, merged_bytes)`` — ``merged_bytes`` already in the path's
    own line ending — or None when this does not apply: a stage is missing (add/add,
    modify/delete), a stage is binary, or no stage has a CR (so the git conflict is
    already free of line-ending noise).
    """
    stages = [_git_bytes(["cat-file", "blob", f":{n}:{path}"], root) for n in (2, 1, 3)]
    if any(stage is None for stage in stages):
        return None
    if any(b"\x00" in stage for stage in stages) or not any(b"\r" in stage for stage in stages):
        return None
    try:
        current = (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        current = ""
    ours_label, base_label, theirs_label = _marker_labels(current)
    with tempfile.TemporaryDirectory(prefix="fg-eol-merge-") as tmp:
        names = []
        for name, stage in zip(("ours", "base", "theirs"), stages):
            p = Path(tmp) / name
            document_write_ports.write_gate("paths", [p], lambda: p.write_bytes(stage.replace(b"\r\n", b"\n")))
            names.append(str(p))
        try:
            proc = subprocess.run(
                ["git", "merge-file", "-p", "--zdiff3",
                 "-L", ours_label, "-L", base_label, "-L", theirs_label, *names],
                capture_output=True, timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
    # git merge-file exits with the conflict count (0..127); anything else — a negative
    # error, 129 for a usage error, 128 for a fatal — is a failure whose stdout is not a
    # merge. Treating it as a count would overwrite the conflicted file with that stdout.
    if not 0 <= proc.returncode <= _MERGE_FILE_MAX_CONFLICT_EXIT:
        return None
    if proc.returncode > 0 and b"<<<<<<<" not in proc.stdout:
        return None
    merged = proc.stdout.decode("utf-8", errors="surrogateescape")
    return proc.returncode, _encode_eol(merged, _path_eol(root, path, fallback=stages[0]))


def separate_eol_conflicts(root: Path, paths: list[str]) -> dict:
    """Take line-ending noise out of an in-flight merge's conflicts.

    For each unmerged path whose stages differ in CRLF/LF, merge again on LF-normalised
    text. A path that then merges cleanly is an **EOL-only** conflict: it is written in its
    own line ending, staged, and reported under ``eol_only`` — nothing is left for a
    resolver to decide there, and handing it over would mean re-typing the whole file.
    A path that still conflicts gets the normalised merge's (smaller, real) conflict
    markers written in place of the whole-file one git produced, under ``renormalized``;
    it stays unmerged, so the ordinary resolve contract and its validation apply as-is.
    """
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.storage.safe_path import resolve_in_root

    with document_write_ports.write_paths([root / path for path in paths]):
        eol_only: list[str] = []
        renormalized: list[str] = []
        for path in paths:
            target = resolve_in_root(root, path)
            if target is None:
                continue
            result = _eol_normalized_merge(root, path)
            if result is None:
                continue
            conflicts, merged = result
            try:
                before = target.read_bytes()
            except OSError:
                before = b""
            if conflicts == 0:
                document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(merged))
                proc = _gs._run_git(["add", "--", path], cwd=root)
                if proc.returncode != 0:
                    _log.warning("eol-only conflict %s could not be staged: %s",
                                 path, _gs._last_line(proc.stderr))
                    document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(before))
                    continue
                eol_only.append(path)
            elif merged != before:
                document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(merged))
                renormalized.append(path)
        return {"eol_only": eol_only, "renormalized": renormalized}


# F161-2: how each session file conflicts, kept on the session. ``ours`` is the worktree's HEAD.
CONFLICT_KINDS_KEY = "conflict_kinds"
DELETED_PATHS_KEY = "deleted_paths"
KIND_BOTH, KIND_DELETED_OURS, KIND_DELETED_THEIRS = "both", "deleted_ours", "deleted_theirs"
DELETE_RESOLVABLE_KINDS = (KIND_DELETED_OURS, KIND_DELETED_THEIRS)


_UNMERGED_XY = frozenset(("DD", "AU", "UD", "UA", "DU", "AA", "UU"))
_SIDE_OF_XY = {"DU": KIND_DELETED_OURS, "UD": KIND_DELETED_THEIRS}


def _real_path(path: str) -> str:
    """The real worktree path behind a session row. A group-update session keeps Git's
    ``diff --name-only`` line, which is C-quoted for a non-ASCII or special-character
    name (``core.quotePath``); every other row is already the real path."""
    from flowgate.delivery.gate.merge.branches.manual import _git_unquote
    return _git_unquote(path) or path


def _unmerged_kinds(root: Path) -> dict[str, str]:
    """``{real path: KIND_*}`` of the merge in progress in ``root``; {} when unreadable.
    NUL-separated status, so a quoted name never becomes the key."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        proc = _gs._run_git(["status", "--porcelain=v1", "-z", "--untracked-files=no"],
                            cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    except Exception:  # noqa: BLE001 — a label only
        return {}
    if proc.returncode != 0:
        return {}
    out = proc.stdout.decode("utf-8", "surrogateescape") if isinstance(proc.stdout, bytes) else (proc.stdout or "")
    fields, kinds, i = out.split("\0"), {}, 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        if xy[0] in "RC":
            i += 1  # a rename / copy is followed by its origin path
        if xy in _UNMERGED_XY:
            kinds[path] = _SIDE_OF_XY.get(xy, KIND_BOTH)
    return kinds


def _conflict_kinds(root: Path, paths) -> dict[str, str]:
    """``{session path: KIND_*}`` of the unmerged ``paths`` in ``root``, keyed by the session's
    own spelling and matched on the real Git path (a quoted row and its file are one key)."""
    live = _unmerged_kinds(root)
    kinds = {}
    for path in paths:
        kind = live.get(_real_path(path))
        if kind:
            kinds[path] = kind
    return kinds


def session_conflict_kind(session: Optional[dict], root: Path, path: str) -> Optional[str]:
    """The kind recorded on the session, else read from the worktree (an older session)."""
    from flowgate.delivery.gate.merge import review as _gs
    recorded = _gs.db_git.session_context(session).get(CONFLICT_KINDS_KEY) or {}
    return recorded.get(path) or _conflict_kinds(root, [path]).get(path)


def apply_eol_separation(merge_id: int, root: Path) -> dict:
    """``separate_eol_conflicts`` over a session's files, recorded on the session: an
    EOL-only file is marked resolved and listed in ``context["eol_only_paths"]`` so the
    screen, the AI mention and the reviewer can all say why it needs no resolution.
    Best-effort — a failure here leaves the ordinary git conflict exactly as it was."""
    from flowgate.delivery.gate.merge import review as _gs

    try:
        paths = [row["path"] for row in _gs.db_git.session_files(merge_id)]
        # F161-2: read before separation stages the EOL-only files.
        kinds = _conflict_kinds(root, paths)
        outcome = separate_eol_conflicts(root, paths)
        for path in outcome["eol_only"]:
            _gs.db_git.mark_file_resolved(merge_id, path)
        session = _gs.db_git.get_session(merge_id)
        context = _gs.db_git.session_context(session)
        context[CONFLICT_KINDS_KEY] = kinds
        context["eol_only_paths"] = outcome["eol_only"]
        context["eol_renormalized_paths"] = outcome["renormalized"]
        _gs.db_git.set_session_context(merge_id, context)
        return outcome
    except Exception:
        _log.warning("eol separation failed for merge %s", merge_id, exc_info=True)
        return {"eol_only": [], "renormalized": []}


# F99-4: the context key of a conflict session the Graph Time Machine parked (= ``git_revert.CONTEXT_KEY``)
GRAPH_TIME_MACHINE_KEY = "graph_time_machine"


def _revert_in_flight(wt_path: Path) -> bool:
    """Is a `revert --no-commit` still open in this worktree?

    ``REVERT_HEAD`` is asked for through ``rev-parse --git-path`` rather than by joining
    ``.git``: a group slot is a real ``git worktree``, so its ``.git`` is a FILE pointing at
    the shared gitdir and every ``wt / ".git" / "X"`` test would answer False forever.
    """
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(
        ["rev-parse", "--git-path", "REVERT_HEAD"],
        cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        return False
    raw = (proc.stdout or "").strip()
    if not raw:
        return False
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = wt_path / candidate
    return candidate.exists()


def _set_tr_review_state(merge_id: int, review_state: str) -> None:
    """Move a TR conflict session between `open` and `resolved` (read-modify-write)."""
    from flowgate.delivery.gate.merge import review as _gs
    session = _gs.db_git.get_session(merge_id)
    context = _gs.db_git.session_context(session)
    context["review_state"] = review_state
    _gs.db_git.set_session_context(merge_id, context)


def open_tr_conflict_session(
    cancel_session: dict,
    *,
    kind: str,
    group_id: str,
    ledger_row_id: int,
    doc_id: str,
    doc_code: str,
    target_sha: str,
    original_sha: Optional[str],
    subject: str,
    body: str,
    extra_context: Optional[dict] = None,
) -> Optional[dict]:
    """Keep a conflicted revert alive as a conflict session instead of destroying it.

    a Graph attempt's conflicted merge is kept the same way (``kind``
    ``graph_attempt_merge``); ``extra_context`` adds what names it (the attempt, its node and result).

    Returns ``{"merge_id": int, "files": [...]}``, or **None** when the conflict cannot be
    kept — git reports no unmerged path (so the revert failed for some other reason and
    there is nothing for anyone to edit), or the session row could not be written (a merge
    session is already open for this group; one open session per group is a DB0007 I3
    invariant and not one to bend). None means the caller falls back to the old destroy,
    which is the only safe default: an in-flight revert nobody can see, finish or abort is
    worse than no revert at all.

    The group goes to ``status='conflict'`` with this ``merge_id``, exactly as a finalize
    merge does, because that is what makes the existing screen open on it. The status it
    came from is stored so the abort can put it back — the group was mid-rewind, not
    mid-merge, and 'waiting' would be a lie about which button to press next.
    """
    from flowgate.delivery.gate.merge import review as _gs
    wt_path: Path = cancel_session["wt_path"]
    paths = _gs._unmerged_paths(wt_path)
    if not paths:
        return None
    state = _gs.db_git.get_state(group_id) or {}
    try:
        merge_id = _gs.db_git.create_session(
            group_id, paths, kind=kind,
            context={
                "review_state": TR_CONFLICT_REVIEW_OPEN,
                "ledger_row_id": int(ledger_row_id),
                "doc_id": doc_id,
                "doc_code": doc_code,
                "target_sha": target_sha,
                "original_sha": original_sha,
                "subject": subject,
                "body": body,
                "prev_status": state.get("status") or "none",
                "branch": state.get("branch"),
                **(extra_context or {}),
            },
        )
    except Exception:
        _log.warning(
            "tr conflict session could not be opened for %s; falling back to restore",
            group_id, exc_info=True,
        )
        return None
    if not (extra_context or {}).get(GRAPH_TIME_MACHINE_KEY):
        # F99-4: a Time Machine conflict's worktree files are never written before the person resolves them
        # (the window shows their stages: _conflict_text), so no EOL re-merge is written into them either.
        apply_eol_separation(merge_id, wt_path)
    _gs._set_status(group_id, "conflict", merge_id=merge_id)
    return {"merge_id": int(merge_id), "files": paths}


def _conflict_text(root: Path, path: str, session: Optional[dict]) -> str:
    """The text a conflict window works on for ``path``: the worktree file — or, for a path the Graph Time Machine
    parked and still unmerged, its three stages merged in memory (ours = the current content, base = the reflection's
    after, theirs = its before; zdiff3 markers). The worktree file itself is not written (F99-4)."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        current = (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        current = ""
    if not session or not isinstance(_gs.db_git.session_context(session).get(GRAPH_TIME_MACHINE_KEY), dict):
        return current
    stages = [_git_bytes(["cat-file", "blob", f":{n}:{path}"], root) for n in (2, 1, 3)]
    if any(stage is None or b"\x00" in stage for stage in stages):
        return current                      # added / deleted / binary: the file as it is, decided as a whole
    with tempfile.TemporaryDirectory(prefix="fg-tm-view-") as tmp:
        names = []
        for name, stage in zip(("ours", "base", "theirs"), stages):
            p = Path(tmp) / name
            document_write_ports.write_gate("paths", [p], lambda p=p, stage=stage: p.write_bytes(stage))
            names.append(str(p))
        try:
            proc = subprocess.run(
                ["git", "merge-file", "-p", "--zdiff3", "-L", "current", "-L", "after", "-L", "before", *names],
                capture_output=True, timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
        except (OSError, subprocess.TimeoutExpired):
            return current
    if not 0 <= proc.returncode <= _MERGE_FILE_MAX_CONFLICT_EXIT:
        return current
    return proc.stdout.decode("utf-8", errors="replace")


def settle_time_machine_conflict(group_id: str, operation_id: str) -> Optional[dict]:
    """F99-4, server start: a Time Machine conflict whose resolution was committed but whose session stayed open (the
    server stopped between the commit and the close) is closed now — the group status put back first, as
    ``commit_tr_conflict`` does. Returns the session's ``graph_time_machine`` context when it closed one, else None."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.flow.graph.time_machine import git_revert
    session = _gs.db_git.get_open_session_by_group(group_id)
    if not session or _gs.db_git.session_kind(session) not in _gs.db_git.TR_SESSION_KINDS:
        return None
    context = _gs.db_git.session_context(session)
    tm = context.get(GRAPH_TIME_MACHINE_KEY)
    if not isinstance(tm, dict) or tm.get("operation_id") != operation_id:
        return None
    merge_id = int(session["merge_id"])
    _session, _cfg, project_id, root = _gs._session_context(group_id, merge_id)
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict", no_wait=True)
    if lock is None:
        return None
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            return None
        if not git_revert.resolution_committed(root, operation_id, str(tm.get("commit_sha") or "")):
            return None
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)
    _gs.db_git.close_session(merge_id, "done")
    return tm


def tr_conflict_session(group_id: str) -> Optional[dict]:
    """This group's open TR conflict session as a screen needs it, or None.

    Best-effort by construction: it feeds a panel block, and a group whose session table
    cannot be read should render without that block rather than fail the whole panel.
    """
    from flowgate.delivery.gate.merge import review as _gs
    try:
        session = _gs.db_git.get_open_session_by_group(group_id)
    except Exception:
        _log.warning("tr conflict session lookup failed for %s", group_id, exc_info=True)
        return None
    kind = _gs.db_git.session_kind(session) if session else None
    if not session or kind not in _gs.db_git.TR_SESSION_KINDS:
        return None
    merge_id = int(session["merge_id"])
    context = _gs.db_git.session_context(session)
    try:
        files = [row["path"] for row in _gs.db_git.session_files(merge_id)]
        remaining = _gs.db_git.remaining_conflicts(merge_id)
    except Exception:
        files, remaining = [], []
    return {
        "merge_id": merge_id,
        "kind": kind,
        "doc_id": context.get("doc_id"),
        "doc_code": context.get("doc_code"),
        "subject": context.get("subject"),
        "files": files,
        "remaining": remaining,
        "review_state": context.get("review_state") or TR_CONFLICT_REVIEW_OPEN,
    }


def commit_tr_conflict(
    group_id: str, merge_id: int, *, review_fingerprint: Optional[str] = None,
) -> dict:
    """Commit a resolved TR conflict — the second press, and the reason there is one.

    A merge conflict may finish itself: both sides were written by people, "keep both" is
    close to the whole question, and a person still presses [병합] at the end. A revert is
    not symmetric. One side says "remove what this TR did" and the other is every change
    that landed on top of it, so a resolver in a hurry — or an AI that is confidently
    wrong — can hand back a file with no conflict markers in it that undid half the TR.
    Marker-free is not the same claim as correct. If ``resolve_conflicts`` committed on the
    AI's say-so, the strip would draw "cancelled" over a tree that is neither the old state
    nor the new one, and that is worse than the dead end this whole block replaces.

    So: the session parks at ``review_state='resolved'``, the person reads the diff, and
    this is what they press. Returns the new commit and the session context; the ledger
    writes are the caller's (tr_commit_service owns the ledger, this module owns git).

    0668 T0004: the common review screen's [승인] arrives here with the
    ``review_fingerprint`` it showed. Under the lock the fingerprint must still be the
    session's and the live tree must still be the frozen one; otherwise nothing is
    committed, the candidate is re-frozen and ``stale_review`` asks for a fresh look —
    the same contract ``approve_merge_review`` gives a merge. The legacy ``tr-commit``
    route passes no fingerprint and keeps its old behaviour.
    """
    from flowgate.delivery.gate.merge import review as _gs
    session, cfg, project_id, root = _gs._session_context(group_id, merge_id)
    kind = _gs.db_git.session_kind(session)
    if kind not in _gs.db_git.TR_SESSION_KINDS:
        raise GitServiceError(409, "invalid_state", "not a TR conflict session")
    context = _gs.db_git.session_context(session)
    if context.get("review_state") != TR_CONFLICT_REVIEW_RESOLVED:
        raise GitServiceError(
            409, "conflict_markers_remain", "resolve every file in this session first"
        )
    remaining = _gs.db_git.remaining_conflicts(merge_id)
    if remaining:
        raise GitServiceError(
            409, "conflict_markers_remain",
            f"{len(remaining)} file(s) still unresolved in this session",
        )
    # Asked of git, not just of our own bookkeeping: the resolve endpoint marks a row
    # resolved, and between then and now somebody could have touched the worktree.
    unmerged = _gs._unmerged_paths(root)
    if unmerged:
        raise GitServiceError(
            409, "conflict_markers_remain",
            f"git still reports {len(unmerged)} unmerged path(s)",
        )

    # D 3.10: the Group's G — another Group's work no longer blocks this commit.
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict")
    if lock is None:
        raise GitServiceError(
            409, "git_busy", f"another git operation is in progress for '{project_id}'"
        )
    graph_merge = kind == _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE
    # F99-4: a conflict the Graph Time Machine parked (its context names the operation). Its resolution is
    # committed even when it keeps the tree (the commit is what tells the operation the files are settled), recorded
    # as the card's conflict resolution, and the operation goes on from the session's close notice.
    time_machine = context.get(GRAPH_TIME_MACHINE_KEY) if not graph_merge else None
    try:
        if graph_merge:
            # under G the session must still be open and its merge the one in flight — an abort (a
            # person's, the sweep's, a Stop's) that won the lock leaves nothing to commit on.
            _graph_merge_owned(group_id, merge_id, root)
            from flowgate.flow.card.merge import auto_resolve
            auto_resolve.before_commit(merge_id, root)
        if review_fingerprint is not None:
            fresh = _gs.db_git.session_context(_gs.db_git.get_session(merge_id))
            if not fresh.get("review_fingerprint"):
                fresh.update(_freeze_tr_candidate(root, fresh))
                _gs.db_git.set_session_context(merge_id, fresh)
            stale = review_fingerprint != fresh.get("review_fingerprint")
            if not stale and not _live_tr_candidate_matches(root, fresh):
                fresh.update(_freeze_tr_candidate(root, fresh))
                fresh["last_error"] = {"code": "identity_mismatch"}
                _gs.db_git.set_session_context(merge_id, fresh)
                stale = True
            if stale:
                raise GitServiceError(
                    409, "stale_review",
                    "the reviewed tree has changed since this fingerprint was shown",
                    {"review_fingerprint": fresh.get("review_fingerprint")},
                )
        # A resolution that keeps the tree exactly as HEAD has it — "take ours" on every
        # chunk, which is a perfectly reasonable answer and one an AI will sometimes give.
        # There is nothing to commit then, and an empty commit is noise in the history
        #. It is not a failure either: the outcome the person asked for is
        # already true of the tree, and the ledger records it the same way the cancel loop
        # records its own empty reverts.
        staged = _gs._run_git(
            ["diff", "--cached", "--quiet"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC,
        )
        # a merge is committed even when its tree is HEAD's — its commit is what records the attempt's
        # result as a parent on the group branch, and it ends the in-flight merge.
        empty = (staged.returncode == 0 and kind != _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE
                 and not time_machine)
        commit = None
        if time_machine:
            # F99-4: only the parked paths are committed (a person's staged changes elsewhere stay staged), by the
            # Time Machine's own plumbing: no `git commit`, no `git revert --quit` (REVERT_HEAD is dropped there).
            from flowgate.flow.graph.time_machine import git_revert
            try:
                commit = git_revert.commit_resolution(
                    root, str(time_machine.get("operation_id") or ""), context.get("subject") or "",
                    context.get("body") or "", _author_env_from_cfg(cfg))
            except git_revert.GitReadError as exc:
                raise GitServiceError(409, "invalid_state", "the parked Time Machine conflict cannot be committed",
                                      diagnostic=str(exc)[:200])
            try:            # never blocks: the operation's next step records it again (the first record stays)
                from flowgate.delivery.report.reflection import record as reflection
                reflection.record_commit(
                    group_id=group_id, node_key=time_machine.get("node_key") or "", commit_sha=commit,
                    commit_kind="conflict_resolution", root=root, project_id=project_id,
                    attempt_id=time_machine.get("attempt_id"))
            except Exception:  # noqa: BLE001
                _log.warning("reflection of the resolution %s not recorded yet", commit, exc_info=True)
        elif not empty:
            proc = _gs._run_git(
                [*_gs._GIT_IDENT, "commit", "-m", context.get("subject") or "", "-m", context.get("body") or ""],
                cwd=root, author_env=_author_env_from_cfg(cfg), timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
            if proc.returncode != 0:
                raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
            head = _gs._run_git(["rev-parse", "HEAD"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
            commit = (head.stdout or "").strip() or None
            if graph_merge and commit:
                # F99-2: a card's conflict resolution commit gets its reflection before the session closes
                # (the close notice records the same commit as the card's merge; the first record stays).
                from flowgate.delivery.report.reflection import record as reflection
                reflection.record_commit(
                    group_id=group_id, node_key=context.get("node_key") or "", commit_sha=commit,
                    commit_kind="conflict_resolution", root=root, project_id=project_id,
                    doc_id=context.get("doc_id") or None, attempt_id=context.get("attempt_id"))
        if not time_machine:
            # Either way the revert is over; the sequencer state is what is left of it.
            _gs._run_git(["revert", "--quit"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
        if graph_merge:
            # closed under the same G as the commit, so no abort can come between them.
            _gs.db_git.close_session(merge_id, "done")
            _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)

    if time_machine:
        # the status first: the close notice goes on with the operation, whose Git session needs the group free.
        # A server stop between the commit and the close is settled at the start (settle_time_machine_conflict).
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
        _gs.db_git.close_session(merge_id, "done")
    elif not graph_merge:
        _gs.db_git.close_session(merge_id, "done")
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    return {
        "ok": True,
        "result": {
            "status": "empty" if empty else "committed", "kind": kind, "commit": commit,
            GRAPH_TIME_MACHINE_KEY: time_machine,
            # the common review vocabulary, next to the TR-specific status.
            "review_state": "completed",
            "doc_id": context.get("doc_id"), "doc_code": context.get("doc_code"),
            "ledger_row_id": context.get("ledger_row_id"),
            "target_sha": context.get("target_sha"),
            "original_sha": context.get("original_sha"),
            "commit_subject": context.get("subject"),
        },
    }


def abort_tr_conflict(group_id: str, merge_id: int, *, no_wait: bool = False) -> dict:
    """Give up on a TR conflict: restore the worktree, close the session, keep the row.

    The body is the old :func:`restore_after_failed_revert` — ``revert --quit`` then
    ``reset --hard HEAD``, and still never ``git clean`` (0382). The ledger row is left
    exactly as it was, because nothing about it changed: the commit it names is still live
    (a cancel that gave up) or still cancelled (a reapply that gave up).

    a ``graph_attempt_merge`` session is aborted under the group's G
    (:func:`_abort_graph_attempt_merge`; ``no_wait`` for the sweep).
    """
    from flowgate.delivery.gate.merge import review as _gs
    session, _cfg, project_id, root = _gs._session_context(group_id, merge_id)
    kind = _gs.db_git.session_kind(session)
    if kind not in _gs.db_git.TR_SESSION_KINDS:
        raise GitServiceError(409, "invalid_state", "not a TR conflict session")
    if kind == _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
        return _abort_graph_attempt_merge(group_id, merge_id, project_id, root, no_wait=no_wait)
    context = _gs.db_git.session_context(session)
    if isinstance(context.get(GRAPH_TIME_MACHINE_KEY), dict):
        return _abort_time_machine_conflict(group_id, merge_id, project_id, root, context, no_wait=no_wait)
    _gs._run_git(["revert", "--quit"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    _gs._run_git(["reset", "--hard", "HEAD"], cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    _gs.db_git.close_session(merge_id, "aborted")
    _gs._set_status(group_id, context.get("prev_status") or "waiting")
    return {
        "ok": True,
        "result": {
            "status": "aborted", "kind": kind,
            "doc_id": context.get("doc_id"), "doc_code": context.get("doc_code"),
            "ledger_row_id": context.get("ledger_row_id"),
        },
    }


def _abort_time_machine_conflict(
    group_id: str, merge_id: int, project_id: str, root: Path, context: dict, *, no_wait: bool = False,
) -> dict:
    """F99-4: give up on a conflict the Graph Time Machine parked. Under the group's G its files go back exactly as
    the step found them — index and worktree of those paths only (``git_revert.abort_conflict``); never
    ``reset --hard``, never ``git clean``, uncommitted changes elsewhere untouched. The status is put back before the
    close, whose notice lets the operation compensate what it made and end ``blocked``."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.flow.graph.time_machine import git_revert
    time_machine = context.get(GRAPH_TIME_MACHINE_KEY) or {}
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict", no_wait=no_wait)
    if lock is None:
        raise GitServiceError(
            409, "git_busy", f"another git operation is in progress for '{project_id}'"
        )
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            raise GitServiceError(409, "invalid_state", f"merge session {merge_id} is no longer open")
        if not git_revert.abort_conflict(root, str(time_machine.get("operation_id") or "")):
            raise GitServiceError(500, "git_error", "the conflict state remains after the abort",
                                  details={"merge_id": merge_id})
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)
    _gs.db_git.close_session(merge_id, "aborted")
    return {
        "ok": True,
        "result": {
            "status": "aborted", "kind": _gs.db_git.session_kind(fresh),
            "doc_id": context.get("doc_id"), "doc_code": context.get("doc_code"),
            "ledger_row_id": context.get("ledger_row_id"),
            GRAPH_TIME_MACHINE_KEY: time_machine,
        },
    }


def _graph_merge_owned(group_id: str, merge_id: int, root: Path) -> dict:
    """under G: the ``graph_attempt_merge`` session is still open and the merge in flight
    in the group worktree, if any, is its own (``MERGE_HEAD`` = its result). Returns its fresh context."""
    from flowgate.delivery.gate.merge import review as _gs
    fresh = _gs.db_git.get_session(merge_id)
    if fresh is None or fresh.get("status") != "open" or fresh.get("group_id") != group_id:
        raise GitServiceError(409, "invalid_state", f"merge session {merge_id} is no longer open")
    context = _gs.db_git.session_context(fresh)
    merge_head = _gs._rev_parse(root, "MERGE_HEAD")
    if merge_head is not None and merge_head != context.get("target_sha"):
        raise GitServiceError(409, "invalid_state", "the merge in flight is not this session's")
    return context


def _abort_graph_attempt_merge(
    group_id: str, merge_id: int, project_id: str, root: Path, *, no_wait: bool = False,
) -> dict:
    """give up on a Graph attempt's conflicted merge — a person's abort, the sweep's (TTL,
    orphan) and a Stop's alike. Under the group's G (the lock its resolution and commit take): the session must still
    be open and the merge in flight its own; ``merge --abort`` must succeed and leave no ``MERGE_HEAD`` and no
    unmerged path before the session closes. A refused lock or a failed abort raises and keeps the session open (the
    caller retries); a commit that won the lock closed the session first (409 ``invalid_state``) and its close
    finishes the integration. Never ``reset --hard`` and never ``git clean``."""
    from flowgate.delivery.gate.merge import review as _gs
    lock = _acquire_group_lock(project_id, group_id, "tr_conflict", no_wait=no_wait)
    if lock is None:
        raise GitServiceError(
            409, "git_busy", f"another git operation is in progress for '{project_id}'"
        )
    try:
        context = _graph_merge_owned(group_id, merge_id, root)
        if _gs._rev_parse(root, "MERGE_HEAD") is not None:
            # task 3(b): audited on the session
            # (``ref_operations[].stderr_tail``) and, on failure, marked "정리 실패"
            # (``context.abort_failure``, trigger ``graph_attempt_abort``) — a person's
            # abort, the sweep's and a Stop's all come through here.
            proc = _gs._abort_merge(
                root, merge_id=merge_id, context=context, reason="graph_attempt_abort",
                timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
            if proc.returncode != 0:
                _gs._record_abort_failure(merge_id, GRAPH_ATTEMPT_ABORT_TRIGGER, proc)
                # The admin force cleanup covers finalize merge sessions only.
                raise _abort_failed_error(proc, merge_id, recovery=None)
        if _gs._rev_parse(root, "MERGE_HEAD") is not None or _gs._unmerged_paths(root):
            remains = subprocess.CompletedProcess(
                ["git", "merge", "--abort"], 0, "",
                "error: the merge state remains after the abort",
            )
            _gs._record_abort_failure(merge_id, GRAPH_ATTEMPT_ABORT_TRIGGER, remains)
            raise GitServiceError(500, "git_error", "the merge state remains after the abort",
                                  details={"reason": "the merge state remains after the abort",
                                           "merge_id": merge_id},
                                  params={"reason": "the merge state remains after the abort"})
        _gs.db_git.close_session(merge_id, "aborted")
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
    finally:
        _release_group_lock(lock)
    return {
        "ok": True,
        "result": {
            "status": "aborted", "kind": _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE,
            "doc_id": context.get("doc_id"), "doc_code": context.get("doc_code"),
            "ledger_row_id": context.get("ledger_row_id"),
        },
    }


def _freeze_tr_candidate(root: Path, context: dict) -> dict:
    """the TR conflict's review candidate, frozen like a merge's.

    A TR conflict used to end at ``review_state='resolved'`` with no record of WHAT was
    resolved, so the commit press could not tell the tree it was shown from the tree it
    commits. This records the same fields the merge review gate reads (``base_head``,
    ``snapshot_tree``, ``changes``, ``review_fingerprint``) so the common review screen can
    show the diff and ``approve`` can demand the fingerprint the person actually saw.
    There is no MERGE_HEAD in a revert; the reverted commit stands in for it in the
    fingerprint so two TRs resolving to the same tree still fingerprint differently.
    """
    from flowgate.delivery.gate.merge import review as _gs
    unmerged = _gs._unmerged_paths(root)
    if unmerged:
        raise GitServiceError(
            409, "conflict_markers_remain",
            f"git still reports {len(unmerged)} unmerged path(s)",
        )
    base_head = _gs._rev_parse(root, "HEAD")
    write_tree = _gs._run_git(["write-tree"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if write_tree.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(write_tree.stderr))
    snapshot_tree = (write_tree.stdout or "").strip()
    ls = _gs._run_git(["ls-tree", "-r", "-z", snapshot_tree], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if ls.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(ls.stderr))
    manifest = _gs._parse_ls_tree_z(ls.stdout or "")
    diff_proc = _gs._run_git(
        ["diff", "--name-status", "-M", "-z", base_head or "", snapshot_tree, "--"],
        cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    if diff_proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(diff_proc.stderr))
    return {
        "base_head": base_head,
        "snapshot_tree": snapshot_tree,
        "changes": _gs._parse_name_status_manifest(diff_proc.stdout or ""),
        "review_fingerprint": _gs._compute_review_fingerprint(
            base_head, context.get("target_sha"), None, manifest,
        ),
    }


def _live_tr_candidate_matches(root: Path, context: dict) -> bool:
    """Is the tree the TR commit would record RIGHT NOW the one that was reviewed?"""
    from flowgate.delivery.gate.merge import review as _gs
    if _gs._unmerged_paths(root):
        return False
    if _gs._rev_parse(root, "HEAD") != context.get("base_head"):
        return False
    write_tree = _gs._run_git(["write-tree"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if write_tree.returncode != 0:
        return False
    return (write_tree.stdout or "").strip() == context.get("snapshot_tree")


def _tr_review_context(group_id: str, merge_id: int) -> tuple[dict, dict, Path]:
    """``(session, context, root)`` of a resolved TR conflict, freezing a candidate for a
    session parked before 0668 (resolved, but never fingerprinted)."""
    from flowgate.delivery.gate.merge import review as _gs
    session, _cfg, _project_id, root = _gs._session_context(group_id, merge_id)
    if _gs.db_git.session_kind(session) not in _gs.db_git.TR_SESSION_KINDS:
        raise GitServiceError(409, "review_not_ready", "not a TR conflict session")
    context = _gs.db_git.session_context(session)
    if context.get("review_state") != TR_CONFLICT_REVIEW_RESOLVED:
        raise GitServiceError(409, "review_not_ready", "this conflict has not been resolved yet")
    if not context.get("review_fingerprint"):
        context.update(_freeze_tr_candidate(root, context))
        _gs.db_git.set_session_context(merge_id, context)
    return session, context, root


def tr_conflict_review(group_id: str, merge_id: int) -> dict:
    """GET …/review for a TR conflict: the common review screen's payload.

    Same shape as ``get_merge_review`` so one screen serves both. What a TR review does
    not have is said with the capability flags rather than with a different screen: no
    review conversation and no reject (there is no resolver baseline to re-run a revert
    from — the resolver itself is where a TR resolution is redone), only approve.

    task 4(c): opening (reading) the review is NOT activity;
    it never calls ``touch_session`` and leaves ``touched_at`` (the sweep TTL basis) as it is.
    """
    from flowgate.delivery.gate.merge import review as _gs
    session, context, _root = _tr_review_context(group_id, merge_id)
    return {
        "ok": True,
        "result": {
            "group_id": group_id,
            "merge_id": merge_id,
            "kind": _gs.db_git.session_kind(session),
            "review_state": _gs.REVIEW_STATE_PENDING,
            "review_fingerprint": context.get("review_fingerprint"),
            "instruction_generation": 0,
            "base_head": context.get("base_head"),
            "merge_head": None,
            "snapshot_tree": context.get("snapshot_tree"),
            "changes": context.get("changes") or [],
            "conflict_origins": [],
            "conflict_supersedes": [],
            "conversation": [],
            "held_test_operations": [],
            "pending_conversation": None,
            "resolver_provider": context.get("resolver_provider"),
            "auto_authority": False,
            "reconciliation_kind": None,
            "last_error": context.get("last_error"),
            "can_approve": True,
            "can_reject": False,
            "can_send": False,
            "owner_type": _session_owner_type(session),
            "tr_conflict": {
                "doc_id": context.get("doc_id"),
                "doc_code": context.get("doc_code"),
                "target_sha": (context.get("target_sha") or "")[:7] or None,
                "subject": context.get("subject"),
            },
        },
    }


def tr_conflict_review_file_diff(group_id: str, merge_id: int, path: str) -> dict:
    """Old(``base_head``)/new(``snapshot_tree``) of one path in a TR review candidate."""
    from flowgate.delivery.gate.merge import review as _gs
    normalized = path.replace("\\", "/")
    _session, context, root = _tr_review_context(group_id, merge_id)
    old = _gs._diff_side_from_commit(root, context.get("base_head"), normalized)
    new = _gs._diff_side_from_commit(root, context.get("snapshot_tree"), normalized)
    return {"ok": True, "data": {
        "group_id": group_id, "merge_id": merge_id, "path": path,
        "status": _gs._diff_status(old, new, path), "old": old, "new": new,
    }}


def _split_content_segments(content: str) -> Optional[list[dict]]:
    """Parse ``content`` into ordered segments alternating common text and marker
    chunks: ``{"type": "common", "lines": [...]}`` or ``{"type": "chunk", "ours": [...],
    "base": [...] | None, "theirs": [...]}`` — ``base`` is ``None`` when the chunk has no
    ``|||||||`` section (pre-zdiff3 sessions, or a merge that could not produce a common
    ancestor). Returns ``None`` if malformed (unbalanced or nested markers).

    Segments always alternate common/chunk/common/chunk/.../common — a leading or
    trailing common segment may be empty, but it is always there, so a chunk segment
    always has a common segment immediately before and after it in this list. That is
    what lets a chunk's resolution be found by ANCHOR instead of by scanning the whole
    file: the text immediately around a chunk is unedited context, so locating where
    THAT landed in the submitted file brackets exactly where this chunk's own resolution
    must sit (review finding — see:func:`_anchor_chunk_selections`).
    """
    from flowgate.delivery.gate.merge import review as _gs
    segments: list[dict] = []
    common: list[str] = []
    state = "COMMON"
    chunk: Optional[dict] = None
    for line in (content or "").splitlines():
        if state == "COMMON":
            if _gs._CONFLICT_OPEN_RE.match(line):
                segments.append({"type": "common", "lines": common})
                common = []
                chunk = {"ours": [], "base": None, "theirs": []}
                state = "OURS"
            else:
                common.append(line)
        elif state == "OURS":
            if _CONFLICT_BASE_RE.match(line):
                chunk["base"] = []
                state = "BASE"
            elif _CONFLICT_SEP_RE.match(line):
                state = "THEIRS"
            elif _gs._CONFLICT_OPEN_RE.match(line) or _gs._CONFLICT_CLOSE_RE.match(line):
                return None
            else:
                chunk["ours"].append(line)
        elif state == "BASE":
            if _CONFLICT_SEP_RE.match(line):
                state = "THEIRS"
            elif _gs._CONFLICT_OPEN_RE.match(line) or _gs._CONFLICT_CLOSE_RE.match(line):
                return None
            else:
                chunk["base"].append(line)
        elif state == "THEIRS":
            if _gs._CONFLICT_CLOSE_RE.match(line):
                segments.append({"type": "chunk", **chunk})
                chunk = None
                state = "COMMON"
            elif (
                _gs._CONFLICT_OPEN_RE.match(line)
                or _CONFLICT_SEP_RE.match(line)
                or _CONFLICT_BASE_RE.match(line)
            ):
                return None
            else:
                chunk["theirs"].append(line)
    if state != "COMMON":
        return None
    segments.append({"type": "common", "lines": common})
    return segments


def _split_conflict_chunks_with_base(content: str) -> Optional[list[dict]]:
    """The chunk segments from :func:`_split_content_segments`, common text dropped —
    ``{"ours": [...], "base": [...] | None, "theirs": [...]}`` per chunk, or ``None`` if
    malformed. Kept as its own name for callers that only need chunk identity, not the
    surrounding-context anchors.
    """
    segments = _split_content_segments(content)
    if segments is None:
        return None
    return [{"ours": s["ours"], "base": s["base"], "theirs": s["theirs"]}
            for s in segments if s["type"] == "chunk"]


def _chunk_added_lines(side: list[str], base: list[str]) -> list[str]:
    """Lines in ``side`` that are not in ``base`` (trimmed comparison — E12 note in the earlier implementation)."""
    base_set = {line.strip() for line in base}
    return [line for line in side if line.strip() not in base_set]


def _find_subsequence(haystack: list[str], needle: list[str], start: int) -> Optional[int]:
    """First index ``i >= start`` where ``haystack[i:i+len(needle)] == needle``, else None."""
    if not needle:
        return None
    n = len(needle)
    for i in range(start, len(haystack) - n + 1):
        if haystack[i:i + n] == needle:
            return i
    return None


def _find_subsequence_window(haystack: list[str], needle: list[str], start: int, end: int) -> Optional[int]:
    """Like :func:`_find_subsequence`, but the match must fit entirely inside
    ``[start, end)`` — a chunk's anchored window — so a candidate cannot spill past the
    common context that brackets it."""
    if not needle:
        return None
    n = len(needle)
    limit = min(end, len(haystack)) - n
    if limit < start:
        return None
    for i in range(start, limit + 1):
        if haystack[i:i + n] == needle:
            return i
    return None


def _select_conflict_chunk(
    submitted_lines: list[str], start: int, end: int, ours: list[str], theirs: list[str],
) -> tuple[str, Optional[int], Optional[int]]:
    """Classify one chunk's resolution against ``submitted_lines[start:end]`` — its own
    ANCHORED window, bracketed by the common context that :func:`_split_content_segments`
    found immediately before and after it in the original (see
    :func:`_anchor_chunk_selections`) — as an exact ``ours``/``theirs``/``both``
    selection, or ``manual`` if nothing inside the window matches. Returns
    ``(selection, start_line, end_line)``, a 1-based inclusive line range, or
    ``("manual", None, None)``.

    Chunk-local by construction: a candidate can only match inside ``[start, end)``, so a
    piece of common text elsewhere in the file that happens to equal ``ours`` or
    ``theirs`` verbatim — before this chunk, after it, or belonging to a neighboring
    chunk's own window — can never stand in for this chunk's actual resolution (0602
    review finding: an unbounded, cursor-forward search over the WHOLE
    remaining file let a coincidental match sitting in ordinary, unedited context
    outrank — or hide — the chunk's real resolved text).

    Classification compares the ENTIRE anchored window with each candidate.  A side's
    original text merely appearing as a subsequence is not a one-side selection: any
    additional resolved text makes the window ``manual`` so synthesized resolutions can
    proceed to review.  ``both`` is checked first only to handle an identical/empty-side
    overlap consistently; hard rejection remains limited to a whole-window exact
    ``ours`` or ``theirs`` selection.
    """
    window = submitted_lines[start:end]
    ranked = [(ours + theirs, "both"), (theirs + ours, "both"), (ours, "ours"), (theirs, "theirs")]
    for candidate_lines, label in ranked:
        if candidate_lines and window == candidate_lines:
            return label, start + 1, end
    return "manual", None, None


def _all_subsequence_positions(haystack: list[str], needle: list[str]) -> list[int]:
    """Every start position where ``needle`` occurs in ``haystack``."""
    if not needle:
        return []
    n = len(needle)
    return [i for i in range(len(haystack) - n + 1) if haystack[i:i + n] == needle]


def _anchor_chunk_selections(segments: list[dict], submitted_lines: list[str]) -> list[dict]:
    """Align all common segments and conflict resolutions as one ordered sequence.

    A greedy "first next-common match" is not a stable boundary: the same text can occur
    inside the resolution.  Instead, dynamic programming considers every order-preserving
    placement of the surviving common segments.  Paths first maximize preserved common
    context and then the amount of exact conflict-side text explained inside the resulting
    windows.  The latter tie-break selects the real second ``tail`` as common in
    ``ours=tail; common=tail; submitted=tail,tail``: it leaves the first ``tail`` available
    to classify as ``ours`` rather than creating an empty, falsely-manual window.

    If a non-empty common segment has no usable verbatim occurrence, it contributes no
    context score and falls back to the end of the remaining submitted text, preserving
    the previous best-effort wide window for submissions that also edited common context.
    """
    chunks = [segments[i] for i in range(1, len(segments), 2)]
    commons = [segments[i]["lines"] for i in range(0, len(segments), 2)]
    if not chunks:
        return []

    # Each state is end_cursor -> (score, anchor placements).  score is lexicographic:
    # matched common lines, exact side lines explained, then earlier total anchor starts.
    first = commons[0]
    first_positions = _all_subsequence_positions(submitted_lines, first)
    if not first:
        states = {0: ((0, 0, 0), [(0, 0)])}
    elif first_positions:
        states = {
            pos + len(first): ((len(first), 0, -pos), [(pos, pos + len(first))])
            for pos in first_positions
        }
    else:
        states = {0: ((0, 0, 0), [(0, 0)])}

    for chunk_index, chunk in enumerate(chunks):
        following = commons[chunk_index + 1]
        positions = _all_subsequence_positions(submitted_lines, following)
        next_states: dict[int, tuple[tuple[int, int, int], list[tuple[int, int]]]] = {}
        for cursor, (score, anchors) in states.items():
            candidates = [p for p in positions if p >= cursor]
            if not following:
                candidates = [len(submitted_lines)]
            elif not candidates:
                candidates = [len(submitted_lines)]
            for start in candidates:
                selection, start_line, end_line = _select_conflict_chunk(
                    submitted_lines, cursor, start, chunk["ours"], chunk["theirs"],
                )
                exact_lines = 0 if start_line is None else end_line - start_line + 1
                matched_common = len(following) if start in positions else 0
                end = start + matched_common
                candidate_score = (
                    score[0] + matched_common,
                    score[1] + exact_lines,
                    score[2] - start,
                )
                previous = next_states.get(end)
                placement = anchors + [(start, end)]
                if previous is None or candidate_score > previous[0]:
                    next_states[end] = (candidate_score, placement)
        states = next_states

    _score, anchors = max(states.values(), key=lambda item: item[0])
    results: list[dict] = []
    for idx, chunk in enumerate(chunks):
        window_start = anchors[idx][1]
        window_end = anchors[idx + 1][0]
        selection, start_line, end_line = _select_conflict_chunk(
            submitted_lines, window_start, window_end, chunk["ours"], chunk["theirs"],
        )
        results.append({
            "chunk": chunk, "selection": selection,
            "start_line": start_line, "end_line": end_line,
        })
    return results

def _chunk_original_ranges(segments: list[dict]) -> list[tuple[int, int]]:
    """1-based inclusive line range each chunk's marker block occupies in the original."""
    ranges: list[tuple[int, int]] = []
    line = 1
    for segment in segments:
        if segment["type"] == "common":
            line += len(segment["lines"])
            continue
        size = 3 + len(segment["ours"]) + len(segment["theirs"])
        if segment["base"] is not None:
            size += 1 + len(segment["base"])
        ranges.append((line, line + size - 1))
        line += size
    return ranges


def _content_from_chunk_resolutions(path: str, original: str, chunks) -> str:
    """the whole-file submission a per-chunk resolution stands for.

    An API model's single reply is capped: 0594's finalize.py is 111,807
    chars as a file but its 10 chunks are at most ~22k chars even when both sides are
    kept. So a file may be sent as ``chunks: [{"chunk": n, "content": "<lines that
    replace the whole marker block n>"}]`` instead of ``content``. The chunks are
    numbered 1.. in file order, exactly as the conflict mention lists them.

    This only ASSEMBLES the file: every chunk not listed keeps its marker block
    verbatim, so the caller's existing ``conflict_markers_remain`` check rejects it, and
    the assembled text then goes through the same side-drop / supersede validation as a
    whole-file submission. Nothing is written or staged here.
    """
    segments = _split_content_segments(original) if original else None
    ranges = _chunk_original_ranges(segments) if segments else []
    if not ranges:
        raise GitServiceError(
            422, "invalid_request",
            f"'{path}' has no conflict chunks left to resolve by number; send content instead",
        )
    if not isinstance(chunks, list) or not chunks:
        raise GitServiceError(422, "invalid_request", f"'{path}': chunks must be a non-empty list")
    resolutions: dict[int, str] = {}
    for item in chunks:
        number = item.get("chunk") if isinstance(item, dict) else None
        text = item.get("content") if isinstance(item, dict) else None
        if isinstance(number, bool) or not isinstance(number, int) or not isinstance(text, str):
            raise GitServiceError(
                422, "invalid_request",
                f"'{path}': each chunk needs an integer chunk number and a content string",
            )
        if not 1 <= number <= len(ranges):
            raise GitServiceError(
                422, "invalid_request",
                f"'{path}': chunk {number} does not exist (this file has chunks 1..{len(ranges)})",
            )
        if number in resolutions:
            raise GitServiceError(422, "invalid_request", f"'{path}': chunk {number} was sent twice")
        resolutions[number] = text
    lines = original.splitlines()
    assembled: list[str] = []
    cursor = 1
    for number, (start, end) in enumerate(ranges, start=1):
        assembled.extend(lines[cursor - 1:start - 1])
        if number in resolutions:
            assembled.extend(resolutions[number].splitlines())
        else:
            assembled.extend(lines[start - 1:end])
        cursor = end + 1
    assembled.extend(lines[cursor - 1:])
    trailing = "\n" if original.endswith(("\n", "\r")) else ""
    return "\n".join(assembled) + trailing


def _conflict_side_violations(original: str, submitted: str) -> list[dict]:
    """Every chunk :func:`_conflict_side_dropped` would reject, in file order.

    Each item is ``{"chunk": <0-based chunk index>, "start_line", "end_line"`` (the
    marker block's range in the original), ``"side"`` (the side selected verbatim),
    ``"dropped_side"``, ``"entry"`` (the anchored selection)}.

    Per-chunk selections remain owned by :func:`_anchor_chunk_selections` and are shared
    unchanged with :func:`_classify_conflict_chunks`.  Base-having conflict chunks are
    grouped when each intervening common segment has at most
    ``_CONFLICT_CHUNK_GROUP_MAX_COMMON_LINES`` lines.  A group is considered synthesized
    only when at least one chunk where both sides changed over base resolves as ``manual``
    or ``both``; exact-side selections elsewhere in that same nearby group are then part
    of the synthesis instead of independent side drops.

    A base-less chunk still participates in anchoring, but belongs to no group and breaks
    grouping on both sides.  A chunk where only one side changed cannot make a group
    synthesized.  Consequently all-ours, all-theirs, and alternating exact-side choices
    remain rejected when no genuinely synthesized both-changed chunk exists.
    """
    segments = _split_content_segments(original)
    if segments is None:
        return []
    chunks = [s for s in segments if s["type"] == "chunk"]
    if not chunks:
        return []

    submitted_lines = (submitted or "").splitlines()
    anchored = _anchor_chunk_selections(segments, submitted_lines)
    ranges = _chunk_original_ranges(segments)
    groups: list[list[tuple[int, dict]]] = []
    group: list[tuple[int, dict]] = []
    for segment_index in range(1, len(segments), 2):
        chunk_index = (segment_index - 1) // 2
        entry = anchored[chunk_index]
        if entry["chunk"].get("base") is None:
            if group:
                groups.append(group)
                group = []
            continue
        if group and len(segments[segment_index - 1]["lines"]) > _CONFLICT_CHUNK_GROUP_MAX_COMMON_LINES:
            groups.append(group)
            group = []
        group.append((chunk_index, entry))
    if group:
        groups.append(group)

    violations: list[dict] = []
    for entries in groups:
        both_changed_entries = []
        for chunk_index, entry in entries:
            chunk = entry["chunk"]
            base = chunk["base"]
            if bool(_chunk_added_lines(chunk["ours"], base)) and bool(
                _chunk_added_lines(chunk["theirs"], base)
            ):
                both_changed_entries.append((chunk_index, entry))
        if any(entry["selection"] in ("manual", "both") for _i, entry in both_changed_entries):
            continue
        for chunk_index, entry in both_changed_entries:
            if entry["selection"] not in _SUPERSEDE_SIDES:
                continue
            start_line, end_line = ranges[chunk_index]
            violations.append({
                "chunk": chunk_index, "start_line": start_line, "end_line": end_line,
                "side": entry["selection"],
                "dropped_side": "theirs" if entry["selection"] == "ours" else "ours",
                "entry": entry,
            })
    return violations


def _conflict_side_dropped(original: str, submitted: str) -> bool:
    """True if an unmerged nearby chunk group selects exactly one changed side.

    The boolean view of:func:`_conflict_side_violations` (the earlier implementation split it out so
    the resolve path can report every violating chunk and check `supersede` against
    each one); the verdict itself is unchanged.
    """
    return bool(_conflict_side_violations(original, submitted))


def _supersede_evidence(kept: list[str], dropped: list[str], base: list[str]) -> dict:
    """condition 3·4 — does ``kept`` really carry ``dropped``'s changes?

    Only the dropped side's own meaningful additions over ``base`` are evidence
    subjects. They are aligned against the kept side of THE SAME chunk, in order
    (``difflib`` opcodes, stripped comparison), so a copy elsewhere in the file never
    counts. Each such line is ``preserved`` (inside an ``equal`` run), ``changed`` (inside
    the ``replace`` run that took its place, paired in order with a kept line at least
    ``_SUPERSEDE_CHANGED_LINE_MIN_RATIO`` similar — an edited version of THAT line), or
    ``removed`` (a ``delete`` run, or no such counterpart: its place is gone). Pairing by
    similarity rather than by offset keeps a block of brand-new kept lines from
    absorbing dropped lines as "changed".
    """
    added = {line.strip() for line in _chunk_added_lines(dropped, base) if line.strip()}
    matcher = difflib.SequenceMatcher(
        None, [line.strip() for line in dropped], [line.strip() for line in kept], autojunk=False,
    )
    preserved: list[str] = []
    changed: list[dict] = []
    removed: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert":
            continue
        cursor = j1
        for line in dropped[i1:i2]:
            if line.strip() not in added:
                continue
            if tag == "equal":
                preserved.append(line)
                continue
            counterpart = None
            if tag == "replace":
                counterpart = next((
                    k for k in range(cursor, j2)
                    if difflib.SequenceMatcher(
                        None, line.strip(), kept[k].strip(), autojunk=False,
                    ).ratio() >= _SUPERSEDE_CHANGED_LINE_MIN_RATIO
                ), None)
            if counterpart is None:
                removed.append(line)
            else:
                changed.append({"line": line, "replacement": kept[counterpart]})
                cursor = counterpart + 1
    return {"preserved": preserved, "changed": changed, "removed": removed}


def _carried_evidence(kept: list[str], dropped: list[str], base: list[str], submitted_lines: list[str]) -> dict:
    """flowgate.v02test.0068 - does the SUBMITTED FILE still carry ``dropped``'s changes?

    The second way a declaration can hold, tried only after the in-place evidence failed: one
    side rewrote the code the other side added lines to (a function split in two, say), so
    those lines cannot sit in the chunk any more. Every meaningful line the dropped side added
    over ``base`` must then have a counterpart somewhere in the submitted file: an exact copy
    (``preserved`` - the line was moved) or a line at least
    ``_SUPERSEDE_CARRIED_LINE_MIN_RATIO`` similar (``changed`` - reworded for its new place;
    several dropped lines may share one counterpart, e.g. three literal log lines folded into
    one parameterised line). A line with neither is ``removed`` and rejects the declaration,
    so a side is still never dropped silently - the answer names the lines to add back.
    """
    del kept  # the kept side is part of the submitted file; the whole file is the evidence
    pool = [line.strip() for line in submitted_lines if line.strip()]
    exact = set(pool)
    preserved: list[str] = []
    changed: list[dict] = []
    removed: list[str] = []
    best_for: dict[str, Optional[str]] = {}
    for line in _chunk_added_lines(dropped, base):
        text = line.strip()
        if not text:
            continue
        if text in exact:
            preserved.append(line)
            continue
        if text not in best_for:
            best, best_ratio = None, _SUPERSEDE_CARRIED_LINE_MIN_RATIO
            for candidate in exact:
                matcher = difflib.SequenceMatcher(None, text, candidate, autojunk=False)
                if matcher.real_quick_ratio() < best_ratio or matcher.quick_ratio() < best_ratio:
                    continue
                ratio = matcher.ratio()
                if ratio >= best_ratio:
                    best, best_ratio = candidate, ratio
            best_for[text] = best
        if best_for[text] is None:
            removed.append(line)
        else:
            changed.append({"line": line, "replacement": best_for[text]})
    return {"preserved": preserved, "changed": changed, "removed": removed}


def _supersede_findings(path: str, supersede, violations: list[dict], companions: Optional[list[dict]] = None,
                        submitted: Optional[str] = None) -> tuple[list[dict], list[dict]]:
    """Check one file's ``supersede`` declaration against its violating chunks.

    Returns ``(problems, records)``: ``problems`` is empty only when the declaration is
    valid for EVERY violating chunk; ``records`` is then the per-chunk evidence to keep.
    A declaration is never a bypass: it can only excuse chunks the checker already
    rejects, only the side actually kept, and only with in-place evidence,
    verbatim relocation into a verified target-side companion, or (``submitted`` given)
    every dropped line still carried somewhere in the submitted file
    (:func:`_carried_evidence`).
    """
    if not isinstance(supersede, dict):
        return [{"path": path, "chunk": None, "side": None, "condition": "malformed"}], []
    side = supersede.get("side")
    reason = supersede.get("reason")
    problems: list[dict] = []
    if side not in _SUPERSEDE_SIDES:
        problems.append({"path": path, "chunk": None, "side": side, "condition": "side_invalid"})
    if not isinstance(reason, str) or not reason.strip():
        problems.append({"path": path, "chunk": None, "side": side, "condition": "reason_empty"})
    if not violations:
        problems.append({"path": path, "chunk": None, "side": side, "condition": "no_violation"})
    if problems:
        return problems, []
    records: list[dict] = []
    for violation in violations:
        where = {
            "path": path, "chunk": violation["chunk"], "side": side,
            "start_line": violation["start_line"], "end_line": violation["end_line"],
        }
        if violation["side"] != side:
            problems.append({**where, "condition": "side_mismatch", "selected_side": violation["side"]})
            continue
        chunk = violation["entry"]["chunk"]
        evidence = _supersede_evidence(chunk[side], chunk[violation["dropped_side"]], chunk["base"])
        relocated = conflict_companions.relocated_evidence(chunk, side, companions or [])
        if relocated is not None:
            relocated["preserved"] = _chunk_added_lines(chunk[violation["dropped_side"]], chunk["base"])
            evidence = relocated
        in_place_ok = (
            not evidence["removed"] and bool(evidence["preserved"])
            and len(evidence["preserved"]) > len(evidence["changed"])
        )
        carried = False
        if not in_place_ok and relocated is None and submitted is not None:
            # The kept side restructured this code: look for the dropped side's lines in the
            # whole submitted file instead of in their old place.
            evidence = _carried_evidence(
                chunk[side], chunk[violation["dropped_side"]], chunk["base"], submitted.splitlines(),
            )
            carried = not evidence["removed"] and bool(evidence["preserved"] or evidence["changed"])
        counts = {
            "preserved": len(evidence["preserved"]), "changed": len(evidence["changed"]),
            "removed": len(evidence["removed"]),
        }
        if carried:
            records.append({
                "chunk": violation["chunk"],
                "start_line": violation["start_line"], "end_line": violation["end_line"],
                "kept_side": side, "dropped_side": violation["dropped_side"],
                "preserved_lines": evidence["preserved"],
                "changed_lines": evidence["changed"],
                "carried_elsewhere": True,
            })
        elif evidence["removed"]:
            problems.append({**where, "condition": "dropped_lines_removed", **counts,
                             "removed_lines": evidence["removed"]})
        elif not evidence["preserved"] or len(evidence["preserved"]) <= len(evidence["changed"]):
            problems.append({**where, "condition": "insufficient_preserved", **counts})
        else:
            records.append({
                "chunk": violation["chunk"],
                "start_line": violation["start_line"], "end_line": violation["end_line"],
                "kept_side": side, "dropped_side": violation["dropped_side"],
                "preserved_lines": evidence["preserved"],
                "changed_lines": evidence["changed"],
                **({"companion_path": evidence["companion_path"]} if "companion_path" in evidence else {}),
            })
    return problems, records

def _auto_merged_lines_lost(root: Path, path: str, original: str, submitted: str, side: str) -> list[str]:
    """flowgate.v02test.0068 - lines of the DROPPED side that git merged cleanly outside the
    conflict chunks and that the submitted file no longer has.

    A ``supersede`` declaration is checked chunk by chunk, so a submission that is simply the
    kept side's whole pre-merge file passed it while silently undoing every change of the
    other side that had merged without a conflict. A line of the conflicted file's common text
    that exists in the dropped side's version of the file but not in the kept side's came from
    the dropped side; it must still be in the submission as an exact copy (trimmed). No
    "similar line" counts here, unlike inside a chunk: git put these lines in place itself, so
    nothing needs rewording, and on F80's real conflict the base's two log lines were 0.7-similar
    to the Flow's own log line and would have been waved through. Returns the lines that are
    missing, in file order; empty when either version cannot be read (nothing to compare against).
    """
    kept_ref, dropped_ref = ("HEAD", "MERGE_HEAD") if side == "ours" else ("MERGE_HEAD", "HEAD")
    kept_raw = _git_bytes(["show", f"{kept_ref}:{path}"], root)
    dropped_raw = _git_bytes(["show", f"{dropped_ref}:{path}"], root)
    if kept_raw is None or dropped_raw is None:
        return []
    segments = _split_content_segments(original)
    if segments is None:
        return []
    kept_set = {line.strip() for line in kept_raw.decode("utf-8", errors="replace").splitlines()}
    dropped_set = {line.strip() for line in dropped_raw.decode("utf-8", errors="replace").splitlines()}
    incoming: list[str] = []
    for segment in segments:
        if segment["type"] != "common":
            continue
        for line in segment["lines"]:
            text = line.strip()
            if text and text in dropped_set and text not in kept_set:
                incoming.append(line)
    submitted_set = {line.strip() for line in (submitted or "").splitlines()}
    return [line for line in incoming if line.strip() not in submitted_set]


def _classify_conflict_chunks(path: str, original: str, submitted: str) -> list[dict]:
    """per-chunk selection the review screen overlays on
    the real diff: which conflict chunk resolved to ``ours``/``theirs``/``both``/
    ``manual``, and (best-effort) where that ended up in the submitted text.

    Shares its chunk-local, context-anchored match with :func:`_conflict_side_dropped`
    via :func:`_anchor_chunk_selections` — the priority order in
    :func:`_select_conflict_chunk` mirrors the earlier implementation, with the same pragmatic narrowing
    noted there: a left-to-right search within the anchored window rather than the earlier implementation's
    stricter "unique match only" rule, so an ambiguous/no-match chunk still gets a
    selection label, just no line range.
    """
    segments = _split_content_segments(original)
    if segments is None:
        return []
    if not any(s["type"] == "chunk" for s in segments):
        return []
    submitted_lines = (submitted or "").splitlines()
    results: list[dict] = []
    for idx, entry in enumerate(_anchor_chunk_selections(segments, submitted_lines)):
        chunk = entry["chunk"]
        ours_text, theirs_text = "\n".join(chunk["ours"]), "\n".join(chunk["theirs"])
        chunk_id = hashlib.sha256(
            "\x00".join((path, str(idx), ours_text, theirs_text)).encode("utf-8", errors="surrogateescape")
        ).hexdigest()
        results.append({
            "path": path, "chunk_id": chunk_id, "selection": entry["selection"],
            "start_line": entry["start_line"], "end_line": entry["end_line"],
            "range_ambiguous": entry["start_line"] is None,
        })
    return results


def _line_session_root(session: dict, state: Optional[dict], project_id: str) -> Optional[Path]:
    """F116-3: the worktree of the Flow line a ``graph_attempt_merge`` session merges into, or None (line 1, a session
    opened before lines: the group worktree). The context's ``line_branch`` must be a line branch of the group branch
    (``line_branch_name``: ``_02`` or ``fg/line/.../02``...); anything else is refused, never resolved in some other
    tree."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.worktree.service import line_branch_no
    branch = (_gs.db_git.session_context(session) or {}).get("line_branch")
    if not branch:
        return None
    group_branch = str((state or {}).get("branch") or "")
    if line_branch_no(group_branch, branch) is None:
        raise GitServiceError(409, "invalid_state", "the merge session names a branch that is not a line of its group")
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(409, "invalid_state", "line worktree is not available")
    return _gs.src_root(project_name, branch)


def _session_context(
    group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None,
) -> tuple[dict, dict, str, Path]:
    """``(session, cfg, project_id, root)`` — ``root`` is the repo the conflict lives in.

    A finalize merge conflicts in the base checkout; a TR revert or reapply conflicts in the
    group's own worktree (088). That one value is the entire difference for everything
    downstream — the file list, the resolved writes, the abort — which is why the two kinds
    can share a table, a screen, a set of endpoints and an AI run at all.

    for a finalize merge the root comes from the attempt's pinned target
    (``merge_target.resolve_session_target``) — the shared base checkout for a base
    (or legacy) target, the managed target workspace otherwise. This is the ONLY
    place a conflict file read/write root is decided.

    a ``branch_merge`` session has no group. It is addressed by
    ``project_id`` (and ``group_id=None``) and its root is its managed target
    workspace. A group-addressed call can never reach it and a project-addressed call
    can never reach a group's session — the owner is part of the identity check.
    """
    from flowgate.delivery.gate.merge import review as _gs
    session = _gs.db_git.get_session(merge_id)
    if session is None or session.get("status") != "open":
        raise GitServiceError(404, "not_found", f"merge session {merge_id} not found")
    if _is_branch_merge_session(session):
        if group_id is not None or not project_id or _session_project_id(session) != project_id:
            raise GitServiceError(404, "not_found", f"merge session {merge_id} not found")
        cfg = _gs.db_git.get_config(project_id) or {}
        target = merge_target.resolve_session_target(session)
        if target.root is None:
            raise GitServiceError(409, "invalid_state", "target checkout is not available")
        return session, cfg, project_id, target.root
    if project_id is not None or session.get("group_id") != group_id:
        raise GitServiceError(404, "not_found", f"merge session {merge_id} not found")
    cfg, _state, project_id, _base_root, wt_path = _gs._finalize_context(group_id)
    if _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
        line_root = _line_session_root(session, _state, project_id)
        if line_root is not None:
            return session, cfg, project_id, line_root
    if _gs.db_git.session_kind(session) in _gs.db_git.WORKTREE_SESSION_KINDS:
        return session, cfg, project_id, wt_path
    target = merge_target.resolve_session_target(session)
    if target.root is None:
        raise GitServiceError(409, "invalid_state", "target checkout is not available")
    return session, cfg, project_id, target.root


def resolve_conflict_src_root(
    group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None,
) -> Path:
    """Return the checked-out root that owns the validated open conflict session."""
    from flowgate.delivery.gate.merge import review as _gs
    _session, _cfg, _project_id, root = _gs._session_context(group_id, merge_id, **({"project_id": project_id} if project_id else {}))
    return root


def _group_update_refs(kind: str, context: dict, root: Path) -> Optional[dict]:
    """``{"ours", "theirs"}`` of an update conflict: the group worktree's HEAD and the base
    commit being merged into it. None for any other kind, a rebuild session, or when HEAD
    cannot be read."""
    from flowgate.delivery.gate.merge import review as _gs
    if kind != _gs.db_git.SESSION_KIND_GROUP_UPDATE or context.get("reconstruct_head"):
        return None
    theirs = context.get("source_sha")
    if not theirs:
        return None
    try:
        proc = _gs._run_git(["rev-parse", "HEAD"], cwd=root)
    except Exception:
        return None
    ours = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    return {"ours": ours, "theirs": theirs} if ours else None


_COMMITS_PER_SIDE, _SUBJECT_CHARS = 5, 100
# room kept inside ``max_chars`` for the closing "N files left out" line.
_COMMITS_OMITTED_RESERVE = 80


class _CommitsUnreadable(Exception):
    """A git read the commit list depends on failed (as opposed to an empty, valid answer)."""


def update_conflict_commits(group_id: str, merge_id: int, *, max_chars: Optional[int] = None) -> str:
    """F161-7: for every remaining file of an open update (받아오기) session, the commits that
    changed it on each side since the merge base (path-limited, one line each, bounded per side).

    "" for any other session kind or when no conflicted file remains. When any read the list
    depends on fails -- MERGE_HEAD, the merge base, or one file's ``git log`` exiting non-zero --
    a warning is logged and "" is returned: the whole list is left out rather than sent with a
    side wrongly shown as "없음". An empty ``git log`` that exits 0 is the valid "no commit" case.

    ``max_chars`` bounds the whole returned text: files are listed while they fit, the rest are
    counted in one closing line, and "" is returned when not even the first file fits."""
    from flowgate.delivery.gate.merge import review as _gs
    if max_chars is not None and max_chars <= 0:
        return ""
    try:
        if _gs.db_git.session_kind(_gs.db_git.get_session(merge_id)) != _gs.db_git.SESSION_KIND_GROUP_UPDATE:
            return ""
        _session, _cfg, _project_id, root = _session_context(group_id, merge_id)
        paths = list(_gs.db_git.remaining_conflicts(merge_id))
        if not paths:
            return ""

        def git(what, args):
            proc = _gs._run_git(args, cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
            if proc.returncode != 0:
                raise _CommitsUnreadable(
                    f"{what}: git exit {proc.returncode}: {_git_text(proc.stderr).strip()[:200]}")
            return _git_text(proc.stdout)
        theirs = git("MERGE_HEAD", ["rev-parse", "--verify", "--quiet", "MERGE_HEAD^{commit}"]).strip()
        if not theirs:
            raise _CommitsUnreadable("MERGE_HEAD: empty")
        base = git("merge-base", ["merge-base", "HEAD", theirs]).strip()
        if not base:
            raise _CommitsUnreadable("merge-base: empty")
        text = f"양쪽에서 파일을 바꾼 커밋 (병합 기준점 {base[:10]} 이후, 쪽마다 최근 {_COMMITS_PER_SIDE}개까지)"
        limit = None if max_chars is None else max_chars - _COMMITS_OMITTED_RESERVE
        for index, path in enumerate(paths):
            block = [f"- `{path}`"]
            for label, tip in (("우리 쪽(HEAD)", "HEAD"), ("상대 쪽(MERGE_HEAD)", theirs)):
                rows = git(f"log {label} {path}", [
                    "--literal-pathspecs", "log", f"-n{_COMMITS_PER_SIDE + 1}", "--format=%h %s",
                    f"{base}..{tip}", "--", _real_path(path)]).splitlines()
                shown = "; ".join(row[:_SUBJECT_CHARS] for row in rows[:_COMMITS_PER_SIDE])
                block.append(f"  - {label}: {shown or '없음'}{' …' if len(rows) > _COMMITS_PER_SIDE else ''}")
            piece = "\n" + "\n".join(block)
            if limit is not None and len(text) + len(piece) > limit:
                if index == 0:
                    _log.info("update conflict commits left out (length budget %s): group=%s merge=%s",
                              max_chars, group_id, merge_id)
                    return ""
                text += f"\n- 나머지 충돌 파일 {len(paths) - index}개는 지시 길이 한도로 목록에서 뺐습니다."
                break
            text += piece
        return text
    except Exception:  # noqa: BLE001 - guidance only; _CommitsUnreadable and anything else
        _log.warning("update conflict commits unreadable, list left out: group=%s merge=%s",
                     group_id, merge_id, exc_info=True)
        return ""


def list_conflicts(group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    session, cfg, _project_id, root = _gs._session_context(group_id, merge_id, **({"project_id": project_id} if project_id else {}))
    # reading the list is NOT activity. Only a real operation
    # (a resolution submission, an abort) bumps the sweep TTL; opening the screen used to
    # restart the 24 h clock every time, so a stuck session could never age out.
    state = (_gs.db_git.get_state(group_id) if group_id else None) or {}
    context = _gs.db_git.session_context(session)
    kinds = context.get(CONFLICT_KINDS_KEY) or {}
    files = []
    for row in _gs.db_git.session_files(merge_id):
        path = row["path"]
        content = _conflict_text(root, path, session)
        files.append({
            "path": path,
            "content": content,
            "conflict_count": sum(
                1 for l in content.splitlines() if _gs._CONFLICT_OPEN_RE.match(l)
            ),
            # F161-2: both | deleted_ours | deleted_theirs; None for a session opened before.
            "kind": kinds.get(path),
        })
    kind = _gs.db_git.session_kind(session)
    baseline = context.get("resolver_baseline") or {}
    target_branch = (
        merge_target.resolve_session_target(session).target_branch
        if kind in _MERGE_REVIEW_KINDS else None
    )
    branch_merge_info = context.get("branch_merge") or {}
    return {
        "ok": True,
        "merge_id": merge_id,
        # for an ordinary branch merge "the incoming branch" is its source.
        "branch": state.get("branch") or branch_merge_info.get("source_branch"),
        "owner_type": _session_owner_type(session),
        "project_id": _session_project_id(session),
        "source_branch": branch_merge_info.get("source_branch"),
        "base_branch": (cfg.get("base_branch") or "main"),
        # (additive): the branch this merge lands on ("ours").
        "target_branch": target_branch,
        "files": files,
        "resolved_paths": [row["path"] for row in _gs.db_git.session_files(merge_id) if row["resolved"]],
        "companion_candidates": conflict_companions.candidates(root, {f["path"] for f in files}),
        "companion_files": context.get("conflict_companions") or [],
        "checkpoint_recovery": context.get("checkpoint_recovery"),
        # session files that differed only in line endings and were already
        # merged on normalised text (apply_eol_separation) — nothing to resolve there.
        "eol_only_paths": list(context.get("eol_only_paths") or []),
        # F161-2: session files resolved by deleting them.
        "deleted_paths": list(context.get(DELETED_PATHS_KEY) or []),
        # (additive): the last failed abort/cleanup of this
        # session — {trigger, reason (git's last stderr line), returncode, at} — or None.
        "abort_failure": context.get("abort_failure"),
        # flowgate.v02test.0068 (additive): the last AI resolver attempt that was refused or
        # ended with conflicts left - {run_id, state, code, path, lines, provider, at} - or None.
        "resolver_attempt": context.get(RESOLVER_ATTEMPT_KEY),
        # The two commits a finalize merge joined, for reading either side's whole file
        # (`/remote/read` with `ref`). None for a TR session, which has no MERGE_HEAD.
        # flowgate.v02test.0068: an update conflict (base merged INTO the group worktree) has
        # them too - ours is the group's HEAD, theirs the pinned base commit.
        "refs": (
            {"ours": baseline.get("base_head"), "theirs": baseline.get("merge_head")}
            if baseline.get("base_head") and baseline.get("merge_head")
            else _group_update_refs(kind, context, root)
        ),
        # 088 — the same payload for both kinds, plus what a reader needs to know WHICH
        # question is being asked. "Combine two branches" and "undo this TR's commit" want
        # very different resolutions out of the same conflict markers, and the editor, the
        # toast and the AI mention all read this to say so.
        "kind": kind,
        "tr_conflict": (
            None if kind not in _gs.db_git.TR_SESSION_KINDS else {
                "doc_id": context.get("doc_id"),
                "doc_code": context.get("doc_code"),
                "target_sha": (context.get("target_sha") or "")[:7] or None,
                "subject": context.get("subject"),
                "review_state": context.get("review_state") or TR_CONFLICT_REVIEW_OPEN,
            }
        ),
    }


def _git_text(value) -> str:
    return value.decode("utf-8", "surrogateescape") if isinstance(value, bytes) else (value or "")


def _delete_session_file(root: Path, path: str, target: Optional[Path]) -> None:
    """F161-2: ``git rm`` exactly one session file (resolve by deleting it).

    The session row is turned into the real Git path and handed to Git as a LITERAL
    pathspec (``--literal-pathspecs``, no ``-r``), so ``*``, ``?``, ``[`` or ``:(...)`` in a
    file name can never select another file. The index must hold that one path before
    the removal, and ``git rm`` must report exactly that one path after it."""
    from flowgate.delivery.gate.merge import review as _gs
    real = _real_path(path)
    if target is None:
        raise GitServiceError(422, "invalid_request", f"unsafe path: '{path}'")
    listed = _gs._run_git(["--literal-pathspecs", "ls-files", "-z", "--stage", "--", real],
                          cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if listed.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed",
                              diagnostic=_gs._last_line(listed.stderr))
    indexed = {entry.split("\t", 1)[1] for entry in _git_text(listed.stdout).split("\0") if "\t" in entry}
    if indexed != {real}:
        raise GitServiceError(
            409, "conflict_session_changed",
            f"'{path}' is not the one indexed file to delete; reload the session",
            {"files": [{"path": path, "matched": len(indexed)}]},
        )
    proc = document_write_ports.write_gate("paths", [target], lambda: _gs._run_git(
        ["--literal-pathspecs", "rm", "-f", "--", real], cwd=root,
    ))
    if proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed",
                              diagnostic=_gs._last_line(proc.stderr))
    removed = [line for line in _git_text(proc.stdout).splitlines() if line.startswith("rm '")]
    if removed != [f"rm '{real}'"]:
        _log.warning("git rm removed an unexpected set: path=%r removed=%d", path, len(removed))
        raise GitServiceError(500, "git_error", "git rm did not remove exactly the one session file",
                              diagnostic=f"removed {len(removed)} paths")


def _apply_conflict_resolution_locked(
    group_id: Optional[str],
    merge_id: int,
    staged: list[tuple[str, Path, str, str]],
    complete: bool,
    supersedes: list[dict],
    evaluated_paths: set[str],
    resolver_run_id: Optional[str],
    *,
    expected_project_id: str,
    companion_sources: Optional[dict[str, str]] = None,
    deletions: Optional[list[str]] = None,
) -> dict:
    """Apply a validated conflict submission inside the session's workspace lock.

    The pre-lock pass in resolve_conflicts performs expensive semantic validation.
    This boundary then re-reads the authoritative session/root and verifies both the
    registered path set and the exact pre-write file content before the first write.
    Thus no Git mutation of the same workspace (TR2 approval, review action, merge)
    can interleave between the final ownership check and write/git-add/session update.
    unit 8b: that lock is the session's G / W / B, no longer the project mutex.
    """
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.storage.safe_path import resolve_in_root

    # unit 8b: the session's workspace domain (TR / group update: the Group's G;
    # finalize / branch merge: the target's G / W / B) instead of the project mutex. The
    # domain comes from a pre-lock read; everything below re-reads under it as before.
    from flowgate.delivery.gate.publish import branch_merge as _bmp
    session_kwargs = (
        {"project_id": expected_project_id} if group_id is None else {}
    )
    prelock_session = _gs._session_context(group_id, merge_id, **session_kwargs)[0]
    lock_ctx, held = _bmp.session_lock(
        prelock_session, expected_project_id,
        holder_kind=(
            "tr_conflict"
            if _gs.db_git.session_kind(prelock_session) in _gs.db_git.TR_SESSION_KINDS
            else "merge_resolve"
        ),
    )

    automatic = False
    snapshot: Optional[dict] = None
    result: Optional[dict] = None
    try:
        # Owner identity and source root are authoritative only after the session's
        # domain is ours. Branch-merge sessions are project-addressed; all other sessions
        # stay group-addressed exactly as before.
        session, cfg, project_id, root = _gs._session_context(
            group_id, merge_id, **session_kwargs
        )
        if project_id != expected_project_id:
            raise GitServiceError(
                409, "invalid_state", "conflict session project changed"
            )
        is_branch_merge = _is_branch_merge_session(session)
        if _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
            from flowgate.flow.card.merge import auto_resolve
            auto_resolve.before_resolve(merge_id, resolver_run_id)
        _gs.db_git.touch_session(merge_id)

        # Re-check the review-conversation exclusion under the same mutex that guards
        # the following source write.
        if resolver_run_id and (
            _gs.db_git.session_context(session).get("pending_conversation_run_id")
            == resolver_run_id
        ):
            raise GitServiceError(
                409, "review_conversation_cannot_resolve",
                "this run is a review conversation turn: answer in your final message, "
                "do not submit a resolution",
            )

        # a merge session whose workspace is no
        # longer merging (MERGE_HEAD gone) is refused BEFORE any file is written. It used
        # to write + `git add` + mark "resolved" and only then fail at the freeze, so every
        # retry just grew the "resolved" count while the session stayed stuck.
        _raise_if_merge_gone(session, root, merge_id)

        session_paths = {row["path"] for row in _gs.db_git.session_files(merge_id)}
        companion_sources = companion_sources or {}
        allowed = conflict_companions.candidates(root, session_paths) if companion_sources else {}
        locked_staged: list[tuple[str, Path, str, str]] = []
        for path, _prelock_target, content, original in staged:
            if path not in session_paths and path not in allowed.get(companion_sources.get(path), []):
                raise GitServiceError(
                    409, "conflict_session_changed",
                    f"'{path}' is no longer registered in merge session {merge_id}",
                )
            target = resolve_in_root(root, path)
            if target is None:
                raise GitServiceError(422, "invalid_request", f"unsafe path: '{path}'")
            current = _conflict_text(root, path, session)
            if current != original:
                raise GitServiceError(
                    409, "conflict_source_changed",
                    f"'{path}' changed after conflict validation; reload the session",
                )
            locked_staged.append((path, target, content, original))
        deletions = list(deletions or [])
        for path in deletions:
            if path not in session_paths or session_conflict_kind(session, root, path) not in DELETE_RESOLVABLE_KINDS:
                raise GitServiceError(
                    409, "conflict_session_changed",
                    f"'{path}' can no longer be resolved by deleting it; reload the session",
                )
            if resolve_in_root(root, _real_path(path)) is None:
                raise GitServiceError(422, "invalid_request", f"unsafe path: '{path}'")

        for path, target, content, _original in locked_staged:
            _write_resolved_file(root, path, target, content)
            if _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_MERGE:
                from flowgate.infra.git import rerere_checkpoint
                rerere_checkpoint.record_resolution(merge_id, root, path)
            proc = _gs._run_git(["add", "--", path], cwd=root)
            if proc.returncode != 0:
                raise GitServiceError(
                    500, "git_error", "Git command failed",
                    diagnostic=_gs._last_line(proc.stderr),
                )
            if path in session_paths:
                _gs.db_git.mark_file_resolved(merge_id, path)

        for path in deletions:
            _delete_session_file(root, path, resolve_in_root(root, _real_path(path)))
            _gs.db_git.mark_file_resolved(merge_id, path)
        # F161-2: ``deleted_paths`` follows the files: a file written again is no longer
        # resolved by deleting it (paths are unique per request, so the two never overlap).
        written = {p for p, *_ in locked_staged}
        if deletions or written:
            context = _gs.db_git.session_context(session)
            previous_deleted = list(context.get(DELETED_PATHS_KEY) or [])
            deleted_now = [p for p in previous_deleted if p not in written] + [
                p for p in deletions if p not in previous_deleted
            ]
            if deleted_now != previous_deleted:
                context[DELETED_PATHS_KEY] = deleted_now
                _gs.db_git.set_session_context(merge_id, context)
                session = _gs.db_git.get_session(merge_id)

        if companion_sources:
            context = _gs.db_git.session_context(session)
            previous_companions = context.get("conflict_companions") or []
            context["conflict_companions"] = [r for r in previous_companions if r["path"] not in companion_sources] + [
                {"path": p, "source_path": source} for p, source in companion_sources.items()
            ]
            _gs.db_git.set_session_context(merge_id, context)
            session = _gs.db_git.get_session(merge_id)

        if locked_staged:
            context = _gs.db_git.session_context(session)
            previous = context.get("conflict_supersedes") or []
            if supersedes or any(
                row.get("path") in evaluated_paths for row in previous
            ):
                context["conflict_supersedes"] = [
                    row for row in previous
                    if row.get("path") not in evaluated_paths
                ] + supersedes
                _gs.db_git.set_session_context(merge_id, context)
                session = _gs.db_git.get_session(merge_id)

        if (locked_staged or deletions) and is_branch_merge:
            from flowgate.delivery.gate.merge.branches import merge as _branch_merge
            _branch_merge.note_resolution_submitted(session, resolver_run_id)
            session = _gs.db_git.get_session(merge_id)

        if locked_staged and _gs.db_git.session_kind(session) in _MERGE_REVIEW_KINDS:
            context = _gs.db_git.session_context(session)
            touched = {p for p, *_ in locked_staged}
            origins = [
                o for o in (context.get("conflict_origins") or [])
                if o.get("path") not in touched
            ]
            for path, _target, content, original in locked_staged:
                origins.extend(_classify_conflict_chunks(path, original, content))
            context["conflict_origins"] = origins
            _gs.db_git.set_session_context(merge_id, context)
            session = _gs.db_git.get_session(merge_id)

        remaining = _gs.db_git.remaining_conflicts(merge_id)
        # F161-2: an update (받아오기) commits as soon as nothing is left, `complete` or not.
        is_update = _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_GROUP_UPDATE
        if remaining or (not complete and not is_update):
            result = {
                "ok": True,
                "result": {
                    "status": "conflict",
                    "merge_commit": None,
                    "pushed": False,
                    "remaining_conflicts": remaining,
                },
            }
        elif is_update:
            committed = commit_group_update(group_id, merge_id, root, cfg)
            result = {
                "ok": True,
                "result": {
                    "status": "updated",
                    "merge_commit": committed["merge_commit"],
                    "pushed": False,
                    "remaining_conflicts": [],
                    "source_ref": committed.get("source_ref"),
                    "source_sha": committed.get("source_sha"),
                },
            }
        elif _gs.db_git.session_kind(session) in _gs.db_git.TR_SESSION_KINDS:
            # freeze the candidate under the same mutex as the writes, so the
            # common review screen shows exactly what the commit press will record.
            context = _gs.db_git.session_context(session)
            context.update(_freeze_tr_candidate(root, context))
            context["review_state"] = TR_CONFLICT_REVIEW_RESOLVED
            provider_id, provider_name = _resolver_run_provider(resolver_run_id)
            context["resolver_provider"] = provider_name or provider_id
            context["last_error"] = None
            _gs.db_git.set_session_context(merge_id, context)
            result = {
                "ok": True,
                "result": {
                    "status": "resolved_pending_review",
                    "merge_commit": None,
                    "pushed": False,
                    "remaining_conflicts": [],
                    "review_fingerprint": context["review_fingerprint"],
                },
            }
        else:
            # Finalize merge and ordinary branch-merge conflicts freeze their complete
            # candidate while the SAME mutex that protected resolution writes is held.
            base_branch = merge_target.resolve_session_target(session).target_branch
            snapshot = _gs._freeze_commit_candidate(root, base_branch)
            context = _gs.db_git.session_context(session)
            context.update(snapshot)
            context["review_state"] = _gs.REVIEW_STATE_PENDING
            context["instruction_generation"] = int(
                context.get("instruction_generation") or 0
            )
            context["resolver_run_id"] = resolver_run_id
            provider_id, provider_name = _resolver_run_provider(resolver_run_id)
            context["resolver_provider"] = provider_name or provider_id
            context.setdefault("conversation", [])
            _gs.db_git.set_session_context(merge_id, context)
            automatic = (
                bool(context.get("auto_authority"))
                and not context.get("conflict_supersedes")
                and not is_branch_merge
            )

            if is_branch_merge:
                from flowgate.delivery.gate.merge.branches import merge as _branch_merge
                _branch_merge.note_review_pending(session)

            result = {
                "ok": True,
                "result": {
                    "status": "resolved_pending_review",
                    "merge_commit": None,
                    "pushed": False,
                    "remaining_conflicts": [],
                    "review_fingerprint": snapshot["review_fingerprint"],
                },
            }
    finally:
        _bmp.session_unlock(lock_ctx, held)

    # approve_merge_review takes its own locks (the same target domain plus R). Taking R
    # while this hold is still open would be legal now, but the review keeps its own
    # boundary as before.
    if automatic:
        assert snapshot is not None
        return _gs.approve_merge_review(
            group_id,
            merge_id,
            attempt_id=str(uuid.uuid4()),
            review_fingerprint=snapshot["review_fingerprint"],
            authority="automatic",
        )
    assert result is not None
    return result


def commit_group_update(group_id: Optional[str], merge_id: int, root: Path, cfg: dict) -> dict:
    """Commit an update session with no conflict left, record it and close the session.
    The caller holds the Group's G. Returns ``{merge_commit, source_ref, source_sha, result_head}``."""
    from flowgate.delivery.gate.merge import review as _gs
    update_context = _gs.db_git.session_context(_gs.db_git.get_session(merge_id))
    proc = _gs._run_git(
        [*_gs._GIT_IDENT, "commit", "-m", "Merge updated base into group"],
        cwd=root,
        author_env=_author_env_from_cfg(cfg),
    )
    if proc.returncode != 0:
        raise GitServiceError(
            500, "git_error", "Git command failed",
            diagnostic=_gs._last_line(proc.stderr),
        )
    head = _gs._run_git(["rev-parse", "--short", "HEAD"], cwd=root)
    merge_commit = (head.stdout or "").strip() or None
    recorded = _record_group_update_resolution(
        group_id, merge_id, root, update_context, cfg,
    )
    if not update_context.get("reconstruct_head"):
        _gs.db_git.close_session(merge_id, "done")
    return {
        "merge_commit": merge_commit,
        "source_ref": recorded.get("source_ref"),
        "source_sha": recorded.get("source_sha"),
        "result_head": recorded.get("result_head"),
    }


AUTO_COMMIT_FAILURE_KEY = "auto_commit_failure"


def settle_new_update_session(group_id: Optional[str], merge_id: int, root: Path, cfg: dict) -> tuple[dict, Optional[dict]]:
    """F161-2: what every newly opened update session (받아오기 and its reconstruction) goes
    through. Records each file's conflict kind and separates line-ending-only files
    (``apply_eol_separation``); when no conflict is left, commits at once
    (``commit_group_update``) so the run does not wait on an empty session.

    Returns ``(eol outcome, committed or None)``. A failed commit never leaves an open
    session with nothing to resolve: a failed record has already undone the merge and
    closed the session; a failed ``git commit`` undoes the merge here (``merge --abort``,
    and the reconstruction's original tip), keeps why on the session, closes it as
    aborted, and the error goes up to the caller - and from there to the Git run."""
    from flowgate.delivery.gate.merge import review as _gs
    eol = _gs.apply_eol_separation(merge_id, root) or {}
    # "nothing left" needs a session that holds files, every one of them resolved.
    if not _gs.db_git.session_files(merge_id) or _gs.db_git.remaining_conflicts(merge_id):
        return eol, None
    try:
        return eol, commit_group_update(group_id, merge_id, root, cfg)
    except Exception as exc:
        session = _gs.db_git.get_session(merge_id)
        if (session or {}).get("status") != "open":
            raise
        context = _gs.db_git.session_context(session)
        _log.warning("update auto-commit failed merge=%s group=%s code=%s",
                     merge_id, group_id, getattr(exc, "code", None), exc_info=True)
        try:
            if _gs._rev_parse(root, "MERGE_HEAD"):
                _gs._abort_merge(root, reason="update_auto_commit_failed")
            if context.get("reconstruct_head"):
                from flowgate.delivery.gate.merge.finalize.reconstruct import restore
                restore(root, context)
        finally:
            from flowgate.infra.db.connection import now_iso
            context[AUTO_COMMIT_FAILURE_KEY] = {
                "code": str(getattr(exc, "code", None) or "git_error"),
                "reason": getattr(exc, "diagnostic", None), "at": now_iso(),
            }
            _gs.db_git.set_session_context(merge_id, context)
            _gs.db_git.close_session(merge_id, "aborted")
        raise


UPDATE_RECORD_FAILURE_KEY = "update_record_failure"


def update_record_failure(session: Optional[dict]) -> Optional[dict]:
    """``{code, reason, at}`` when this update-conflict session was closed because its
    accepted resolution could not be recorded (the merge commit was undone), else None."""
    from flowgate.delivery.gate.merge import review as _gs
    value = _gs.db_git.session_context(session).get(UPDATE_RECORD_FAILURE_KEY) if session else None
    return value if isinstance(value, dict) else None


def _record_group_update_resolution(
    group_id: Optional[str], merge_id: int, root: Path, context: dict, cfg: dict,
) -> dict:
    """the resolved update advances the scope floor to the
    source SHA the session pinned when it opened.  A session opened before that pin
    existed records nothing (the floor stays at the older, over-inclusive value).  A
    failed record undoes the merge commit and closes the session as aborted, so an
    update is never reported successful with a mismatched floor."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.base import scope as scope_base
    source_sha = context.get("source_sha")
    if not group_id or not source_sha:
        return {}
    project_id = _gs._project_of_group(group_id)
    try:
        from flowgate.infra.db.connection import get_store
        with get_store().transaction():
            recorded = scope_base.record_update(
                project_id, group_id, root, source_ref=context.get("source_ref") or source_sha,
                source_sha=source_sha, floor_before=context.get("floor_before") or "",
                path="conflict", merge_id=merge_id, config=cfg,
            )
            if context.get("reconstruct_head"):
                _gs.db_git.close_session(merge_id, "done")
        return recorded
    except Exception as exc:
        if context.get("reconstruct_head"):
            from flowgate.delivery.gate.merge.finalize.reconstruct import restore
            restore(root, context)
        else:
            _gs._run_git(["reset", "--hard", "HEAD^1"], cwd=root)
        # flowgate.v02test.0068: the resolution was accepted and committed, and is undone here.
        # That used to leave an aborted session and nothing else - the Git run waiting on it
        # could only say "conflict session aborted". Keep why on the session before closing it.
        code = getattr(exc, "code", None) or "group_work_base_record_failed"
        details = getattr(exc, "details", None)
        reason = details.get("reason") if isinstance(details, dict) else None
        _log.warning(
            "update conflict resolution undone merge=%s group=%s code=%s reason=%s exception_type=%s",
            merge_id, group_id, code, reason, type(exc).__name__,
        )
        try:
            from flowgate.infra.db.connection import now_iso
            failed_session = _gs.db_git.get_session(merge_id)
            failed_context = _gs.db_git.session_context(failed_session) if failed_session else {}
            failed_context[UPDATE_RECORD_FAILURE_KEY] = {
                "code": str(code), "reason": reason, "at": now_iso(),
            }
            ledger_commit = details.get("ledger_commit") if isinstance(details, dict) else None
            if ledger_commit:
                failed_context[UPDATE_RECORD_FAILURE_KEY]["ledger_commit"] = str(ledger_commit)
            _gs.db_git.set_session_context(merge_id, failed_context)
        except Exception as note_exc:   # diagnostics only: the abort below still happens
            _log.warning(
                "update record failure not kept merge=%s exception_type=%s",
                merge_id, type(note_exc).__name__,
            )
        _gs.db_git.close_session(merge_id, "aborted")
        raise


# ── flowgate.v02test.0068: what became of the last AI resolver run, kept on the session ──────────
#
# A refused submission used to be known only to the run that made it: the run retried until its
# turns were spent and ended, the session stayed open, and neither the conflict card nor the Git
# execution waiting on the session could say that the AI had failed, let alone why. The session
# context now keeps ``resolver_attempt``: {run_id, state: "rejected" | "failed", code, path,
# lines, at}. ``rejected`` = the run is (or was) still trying; ``failed`` = the run ended and
# conflicts are left. A later accepted submission removes it.
RESOLVER_ATTEMPT_KEY = "resolver_attempt"
_RESOLVER_ATTEMPT_MAX_LINES = 3
_RESOLVER_ATTEMPT_LINE_CHARS = 160


def _rejection_summary(code: str, details: Optional[dict]) -> dict:
    """``{path, lines}`` of a refused submission: the first file and the lines it lost."""
    rows = []
    if isinstance(details, dict):
        rows = list(details.get("supersede_invalid") or []) + list(details.get("files") or [])
    path = next((row.get("path") for row in rows if isinstance(row, dict) and row.get("path")), None)
    lines: list[str] = []
    for row in rows:
        for line in (row.get("removed_lines") or []) if isinstance(row, dict) else []:
            text = str(line).strip()[:_RESOLVER_ATTEMPT_LINE_CHARS]
            if text and text not in lines:
                lines.append(text)
    return {"path": path, "lines": lines[:_RESOLVER_ATTEMPT_MAX_LINES], "line_count": len(lines)}


def note_resolver_rejection(merge_id: int, run_id: Optional[str], code: str, details: Optional[dict]) -> None:
    """Record a refused AI submission on its session. Never fails the refusal itself."""
    if not run_id:
        return
    try:
        from flowgate.delivery.gate.merge import review as _gs
        from flowgate.infra.db.connection import now_iso
        session = _gs.db_git.get_session(merge_id)
        if not session or session.get("status") != "open":
            return
        context = _gs.db_git.session_context(session)
        provider_id, provider_name = _resolver_run_provider(run_id)
        context[RESOLVER_ATTEMPT_KEY] = {
            "run_id": run_id, "state": "rejected", "code": code,
            "provider": provider_name or provider_id, "at": now_iso(),
            **_rejection_summary(code, details),
        }
        _gs.db_git.set_session_context(merge_id, context)
    except Exception as exc:   # diagnostics only: the 422 still goes out
        _log.warning("resolver rejection not recorded merge=%s exception_type=%s", merge_id, type(exc).__name__)


def _clear_resolver_attempt(merge_id: int) -> None:
    try:
        from flowgate.delivery.gate.merge import review as _gs
        session = _gs.db_git.get_session(merge_id)
        if not session or session.get("status") != "open":
            return
        context = _gs.db_git.session_context(session)
        if context.pop(RESOLVER_ATTEMPT_KEY, None) is not None:
            _gs.db_git.set_session_context(merge_id, context)
    except Exception as exc:
        _log.warning("resolver attempt not cleared merge=%s exception_type=%s", merge_id, type(exc).__name__)


def note_resolver_finished(merge_id: int, run: dict) -> bool:
    """An AI resolver run ended. If its session still has conflicts, the attempt FAILED: keep
    why (the last refusal of this run, else how the run ended) so the screens can say so.
    Returns whether a failure was recorded."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.db.connection import now_iso
    session = _gs.db_git.get_session(int(merge_id))
    if not session or session.get("status") != "open":
        return False
    if not _gs.db_git.remaining_conflicts(int(merge_id)):
        return False
    context = _gs.db_git.session_context(session)
    run_id = run.get("run_id")
    previous = context.get(RESOLVER_ATTEMPT_KEY) or {}
    attempt = dict(previous) if previous.get("run_id") == run_id else {
        "run_id": run_id, "path": None, "lines": [], "line_count": 0,
        "code": str(run.get("stop_code") or run.get("end_reason") or "no_resolution"),
        "provider": run.get("provider_name") or run.get("provider_id"),
    }
    from flowgate.flow.card.merge.auto_resolve import ai_failure
    failure = ai_failure(run)
    if failure:
        attempt.update(code="ai_error", reason_summary=" ".join(failure.split())[:1000])
    attempt.update(state="failed", at=now_iso(), remaining=len(_gs.db_git.remaining_conflicts(int(merge_id))))
    context[RESOLVER_ATTEMPT_KEY] = attempt
    _gs.db_git.set_session_context(int(merge_id), context)
    project_id = _session_project_id(session)
    if project_id and session.get("group_id"):
        # The conflict card and the run box read again now, also in a tab that was not polling.
        _gs._emit("git_status_changed", project_id, session.get("group_id"), {
            "project": project_id, "group_id": session.get("group_id"),
            "merge_id": int(merge_id), "reason": "resolver_failed",
        })
    return True


def resolver_attempt(session: Optional[dict]) -> Optional[dict]:
    """The session's last AI attempt record, or None."""
    from flowgate.delivery.gate.merge import review as _gs
    value = _gs.db_git.session_context(session).get(RESOLVER_ATTEMPT_KEY) if session else None
    return value if isinstance(value, dict) else None


def resolve_conflicts(
    group_id: Optional[str], merge_id: int, files: list[dict], complete: bool,
    *, resolver_run_id: Optional[str] = None, project_id: Optional[str] = None,
) -> dict:
    """Validate and apply a conflict resolution. flowgate.v02test.0068: an AI run's refused
    submission is recorded on the session (:func:`note_resolver_rejection`), an accepted one
    removes that record."""
    try:
        result = _resolve_conflicts_checked(
            group_id, merge_id, files, complete,
            resolver_run_id=resolver_run_id, project_id=project_id,
        )
    except GitServiceError as exc:
        if exc.status == 422:
            note_resolver_rejection(merge_id, resolver_run_id, exc.code, getattr(exc, "details", None))
        raise
    _clear_resolver_attempt(merge_id)
    return result


def _resolve_conflicts_checked(
    group_id: Optional[str], merge_id: int, files: list[dict], complete: bool,
    *, resolver_run_id: Optional[str] = None, project_id: Optional[str] = None,
) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.storage.safe_path import resolve_in_root

    session, cfg, project_id, root = _gs._session_context(group_id, merge_id, **({"project_id": project_id} if project_id else {}))
    is_branch_merge = _is_branch_merge_session(session)
    _gs.db_git.touch_session(merge_id)   # activity → resets the sweep TTL (0205 L §1)
    # (rejection 3): a review-conversation turn's run must never submit a
    # resolution. Until rev5 it was launched with the ordinary resolver mention -- resolve
    # every conflict, call the bound endpoint -- so it did, and a submission re-freezes the
    # candidate further down. That new fingerprint then fails
    # `_materialize_pending_conversation_run`'s identity check and the run's OWN answer is
    # discarded as `stale_run`. Both thrown-away answers in the rejected transcript were
    # self-inflicted exactly this way: the human asked a question, the run answered it AND
    # submitted, and its submission deleted the answer. The mention no longer asks for one;
    # this refuses it even if a model tries anyway, and it refuses BEFORE any file is
    # written, so the reviewer's frozen candidate never moves mid-question.
    if resolver_run_id and (
        _gs.db_git.session_context(session).get("pending_conversation_run_id") == resolver_run_id
    ):
        raise GitServiceError(
            409, "review_conversation_cannot_resolve",
            "this run is a review conversation turn: answer in your final message, "
            "do not submit a resolution",
        )
    session_paths = {row["path"] for row in _gs.db_git.session_files(merge_id)}
    merge_head_kind = _gs.db_git.session_kind(session) in _MERGE_HEAD_SESSION_KINDS

    # Validate EVERYTHING before writing anything (E12 — all-or-nothing).
    # side-drop and supersede failures are collected across ALL files and
    # reported in one 422, instead of stopping at the first failing file.
    staged: list[tuple[str, Path, str, str]] = []
    side_dropped: list[dict] = []
    supersede_invalid: list[dict] = []
    supersedes: list[dict] = []
    evaluated_paths: set[str] = set()
    companion_sources: dict[str, str] = {}
    verified_companions: dict[str, list[dict]] = {}
    if any(not isinstance(f, dict) or not isinstance(f.get("path"), str) for f in files or []):
        raise GitServiceError(422, "invalid_request", "each file needs a string path")
    allowed = conflict_companions.candidates(root, session_paths) if any(f.get("companion_files") for f in files or []) else {}
    submitted_paths = [f.get("path") for f in files or []]
    if len(set(submitted_paths)) != len(submitted_paths):
        raise GitServiceError(422, "invalid_request", "duplicate resolution path")
    # F161-2: "resolve by deleting" - only for a conflict one side deleted, never with content.
    deletions: list[str] = []
    for f in files or []:
        if not f.get("delete"):
            continue
        path = f["path"]
        if any(f.get(key) is not None for key in ("content", "chunks", "supersede", "companion_files")):
            raise GitServiceError(
                422, "invalid_request",
                f"'{path}': send delete alone, without content, chunks, supersede or companion_files",
            )
        if path not in session_paths:
            raise GitServiceError(
                422, "invalid_request", f"'{path}' is not part of merge session {merge_id}"
            )
        kind = session_conflict_kind(session, root, path)
        if kind not in DELETE_RESOLVABLE_KINDS:
            raise GitServiceError(
                422, "delete_not_allowed",
                f"'{path}' was not deleted by one side (kind: {kind or 'unknown'}); resolve it with content",
                {"files": [{"path": path, "kind": kind}]},
            )
        deletions.append(path)
    files = [f for f in files or [] if not f.get("delete")]
    for f in files or []:
        companions = f.get("companion_files") or []
        if not isinstance(companions, list):
            raise GitServiceError(422, "invalid_request", "companion_files must be a list")
        for companion in companions:
            if not isinstance(companion, dict):
                raise GitServiceError(422, "invalid_request", "invalid companion file")
            path, content = companion.get("path"), companion.get("content")
            if not isinstance(path, str) or not isinstance(content, str) or path not in allowed.get(f.get("path"), []):
                raise GitServiceError(422, "invalid_request", "companion is not a verified target-side move")
            if path in companion_sources or path in submitted_paths:
                raise GitServiceError(422, "invalid_request", "duplicate companion path")
            target = resolve_in_root(root, path)
            if target is None:
                raise GitServiceError(422, "invalid_request", "unsafe companion path")
            if _gs.has_conflict_markers(content):
                raise GitServiceError(422, "conflict_markers_remain", f"Conflict markers remain in '{path}'")
            original = target.read_text(encoding="utf-8", errors="replace")
            companion_sources[path] = f["path"]
            verified_companions.setdefault(f["path"], []).append(companion)
            staged.append((path, target, content, original))
    for f in files or []:
        path = f.get("path")
        content = f.get("content")
        chunks = f.get("chunks")
        if not isinstance(path, str) or (chunks is None and not isinstance(content, str)):
            raise GitServiceError(422, "invalid_request", "each file needs path and content (or chunks)")
        if chunks is not None and content is not None:
            raise GitServiceError(
                422, "invalid_request", f"'{path}': send either content or chunks, not both",
            )
        if path not in session_paths:
            raise GitServiceError(
                422, "invalid_request", f"'{path}' is not part of merge session {merge_id}"
            )
        if chunks is not None:
            # per-chunk resolutions become the whole-file submission right
            # here, so everything below validates them exactly like `content`.
            current = _conflict_text(root, path, session)
            content = _content_from_chunk_resolutions(path, current, chunks)
        if _gs.has_conflict_markers(content):
            line_no = next(
                (i for i, l in enumerate(content.splitlines(), start=1)
                 if _gs._CONFLICT_OPEN_RE.match(l) or _gs._CONFLICT_CLOSE_RE.match(l)),
                1,
            )
            raise GitServiceError(
                422, "conflict_markers_remain",
                f"Conflict markers remain in '{path}' (line {line_no})",
            )
        else:
            # Markers are gone — but "gone" also happens when an entire side of a real
            # base-having chunk got dropped instead of merged. Compare against the
            # pre-write working-tree original; if THAT never had markers either (e.g. a
            # retry after an earlier file in this same request already failed), this file
            # is out of scope for the check and passes silently.
            original = _conflict_text(root, path, session)
            violations = []
            if _gs.has_conflict_markers(original):
                evaluated_paths.add(path)
                violations = _conflict_side_violations(original, content)
            # an explicit, evidence-checked declaration is the only
            # thing that can excuse a violating chunk; it never touches a clean one.
            supersede = f.get("supersede")
            if supersede is not None:
                problems, records = _supersede_findings(
                    path, supersede, violations, verified_companions.get(path), submitted=content,
                )
                if not problems and merge_head_kind and not verified_companions.get(path):
                    lost = _auto_merged_lines_lost(root, path, original, content, supersede["side"])
                    if lost:
                        problems = [{
                            "path": path, "chunk": None, "side": supersede["side"],
                            "condition": "auto_merged_lines_removed",
                            "removed": len(lost), "removed_lines": lost,
                        }]
                if problems:
                    supersede_invalid.extend(problems)
                else:
                    supersedes.append({
                        "path": path, "side": supersede["side"],
                        "reason": supersede["reason"].strip(), "chunks": records,
                    })
            elif violations:
                row = {
                    "path": path,
                    "chunks": [
                        {key: v[key] for key in ("chunk", "start_line", "end_line", "side", "dropped_side")}
                        for v in violations
                    ],
                }
                # flowgate.v02test.0068: a correct one-side resolution was refused here with
                # nothing but the general hint, and the resolver had to work out by itself that
                # the same content plus a declaration would pass. Say so when it would.
                ready_side = violations[0]["side"]
                probe_problems, _probe = _supersede_findings(
                    path, {"side": ready_side, "reason": "probe"}, violations,
                    verified_companions.get(path), submitted=content,
                )
                if not probe_problems and not (
                    merge_head_kind and not verified_companions.get(path)
                    and _auto_merged_lines_lost(root, path, original, content, ready_side)
                ):
                    row["supersede_ready"] = {"side": ready_side}
                side_dropped.append(row)
            # flowgate.v02test.0068: an AI run that submits one side's OLD whole file may match
            # no chunk at all (the text around the chunk differs too), so it was taken for a
            # hand-merged file and accepted - undoing everything git had merged cleanly from the
            # other side. Whatever the chunks resolved to, an AI submission must still carry the
            # lines both sides brought into the file outside the chunks.
            if (
                merge_head_kind and resolver_run_id and path in evaluated_paths
                and not verified_companions.get(path)
                and not any(
                    p.get("path") == path and p.get("condition") == "auto_merged_lines_removed"
                    for p in supersede_invalid
                )
            ):
                lost = [
                    line for lost_side in _SUPERSEDE_SIDES
                    for line in _auto_merged_lines_lost(root, path, original, content, lost_side)
                ]
                if lost:
                    supersede_invalid.append({
                        "path": path, "chunk": None, "side": None,
                        "condition": "auto_merged_lines_removed",
                        "removed": len(lost), "removed_lines": lost,
                    })
        target = resolve_in_root(root, path)
        if target is None:
            raise GitServiceError(422, "invalid_request", f"unsafe path: '{path}'")
        staged.append((path, target, content, original))

    if side_dropped:
        details = {"files": side_dropped, "hint": _SUPERSEDE_HINT}
        if supersede_invalid:
            details["supersede_invalid"] = supersede_invalid
        names = ", ".join(f"'{row['path']}'" for row in side_dropped)
        ready = [row for row in side_dropped if row.get("supersede_ready")]
        ready_note = ""
        if ready and len(ready) == len(side_dropped):
            ready_note = (
                " The submitted content already carries every line of the other side: resend the "
                "SAME content with the `supersede` declaration named in each file's "
                "`supersede_ready` (add your reason) and it is accepted."
            )
        elif ready:
            ready_note = (
                " Files with `supersede_ready` already carry every line of the other side and "
                "only need that declaration added; the others still need both sides merged."
            )
        raise GitServiceError(
            422, "conflict_side_dropped",
            f"{names} dropped one whole side of a resolved conflict chunk.{ready_note} {_SUPERSEDE_HINT}",
            details,
        )
    if supersede_invalid:
        names = ", ".join(sorted({f"'{row['path']}'" for row in supersede_invalid}))
        if all(row.get("condition") == "auto_merged_lines_removed" for row in supersede_invalid):
            message = (
                f"{names} no longer has lines that git had merged cleanly outside the conflict "
                "chunks (details.files[].removed_lines). Start from the conflicted file as it is "
                "now, replace only the marker blocks, and submit again."
            )
        else:
            message = (
                f"supersede declaration rejected for {names}; see details.files for the failed "
                "condition of each chunk"
            )
        raise GitServiceError(
            422, "conflict_supersede_invalid", message, {"files": supersede_invalid},
        )

    return _apply_conflict_resolution_locked(
        group_id,
        merge_id,
        staged,
        complete,
        supersedes,
        evaluated_paths,
        resolver_run_id,
        expected_project_id=project_id,
        companion_sources=companion_sources,
        deletions=deletions,
    )


def _resolver_run_provider(run_id: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """``(provider_id, provider_name)`` of the AI run that produced this
    resolution, or ``(None, None)`` for a human-typed resolution or an unknown
    run — best-effort, a lookup failure must never break the resolve response."""
    if not run_id:
        return None, None
    try:
        from flowgate.ai.invoke.engine import diagnostics as ai_diagnostics

        payload = ai_diagnostics.get_run_detail(run_id)
        return payload.get("provider_id"), payload.get("provider_name")
    except Exception:
        return None, None


# ── the earlier change the earlier implementation: abort unblocking ─────────────────────────────────────

# The resolve refusal for a session whose workspace is no longer merging.
MERGE_NOT_IN_PROGRESS = "merge_not_in_progress"
# Session kinds whose conflict lives in an in-flight `git merge` (MERGE_HEAD on disk).
_MERGE_HEAD_SESSION_KINDS = ("merge", "branch_merge", "group_update")
FORCE_CLEANUP_CODE = "admin_force_cleanup"


def _merge_head_observed(root: Path) -> Optional[bool]:
    """MERGE_HEAD present (True), absent (False) or not observable (None) in ``root`` —
    the sweep's tri-state reader, so a failed read is never taken for "absent"."""
    from flowgate.delivery.gate.merge.cleanup import _observe_merge_head
    return _observe_merge_head(root)


def _abort_failed_error(
    proc, merge_id: Optional[int], *, recovery: Optional[str] = "force_cleanup",
) -> GitServiceError:
    """The abort failure as the client sees it: code stays ``git_error`` (existing
    screens), git's own one-line reason rides in ``error.details.reason`` and
    ``error.params.reason``; ``details.recovery = "force_cleanup"`` names the way out
    (``None`` for a session the admin force cleanup does not cover, e.g. a Graph
    attempt merge)."""
    from flowgate.delivery.gate.merge import review as _gs
    reason = getattr(proc, "reason", None) or _gs._git_reason_line(getattr(proc, "stderr", ""))
    return GitServiceError(
        500, "git_error", "Merge abort failed",
        details={
            "reason": reason,
            "returncode": getattr(proc, "returncode", None),
            "merge_id": merge_id,
            "recovery": recovery,
        },
        params={"reason": reason},
        diagnostic=reason,
    )


def _raise_if_merge_gone(session: dict, root: Path, merge_id: int) -> None:
    """Refuse a resolution for a merge-kind session whose workspace observably has no
    MERGE_HEAD. 409 ``merge_not_in_progress`` with a one-line reason and
    ``next_action="abort"`` — the abort now closes such a session as already cleaned."""
    from flowgate.delivery.gate.merge import review as _gs
    if _gs.db_git.session_kind(session) not in _MERGE_HEAD_SESSION_KINDS:
        return
    if _merge_head_observed(root) is not False:
        return
    reason = "MERGE_HEAD missing: the workspace is no longer merging"
    raise GitServiceError(
        409, MERGE_NOT_IN_PROGRESS,
        "the merge is no longer in progress; close the session with abort",
        details={"reason": reason, "merge_id": merge_id, "next_action": "abort",
                 "recovery": "force_cleanup"},
        params={"reason": reason},
        diagnostic=reason,
    )


def _changed_paths(root: Path) -> list[str]:
    """Tracked paths a reset would discard (staged or unstaged), read-only."""
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(["status", "--porcelain", "--untracked-files=no", "-z"], cwd=root)
    if proc.returncode != 0:
        return []
    paths: list[str] = []
    entries = (proc.stdout or "").split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in ("R", "C"):
            i += 1  # the rename/copy source follows as its own NUL field
    return sorted(set(paths))


def _force_cleanup_scope(group_id: str, merge_id: int) -> tuple[dict, Path, object]:
    """``(session, root, target)`` of a session the administrator force cleanup may touch,
    or a 4xx. Only an open finalize ``merge`` session whose target is its OWN managed
    target workspace (the per-target reflection checkout) qualifies: the shared base
    checkout may hold other groups' work (the 0203 accident) and a group worktree IS the
    group branch, so neither is ever reset here."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.finalize import recovery
    session = _gs._review_session_of_owner(group_id, merge_id, None)
    if session.get("status") != "open":
        raise GitServiceError(409, "invalid_state", f"merge session {merge_id} is not open")
    if _gs.db_git.session_kind(session) != _gs.db_git.SESSION_KIND_MERGE or _is_branch_merge_session(session):
        raise GitServiceError(409, "force_cleanup_unsupported_session",
                              "force cleanup applies to a finalize merge session only")
    context = _gs.db_git.session_context(session)
    if recovery.supported(session) and (recovery.needed(context) or recovery.has_preservation(context)):
        raise GitServiceError(409, "recovery_required", "use the versioned preservation abort",
                              details={"recovery": recovery.projection(session)})
    target = merge_target.resolve_session_target(session)
    if (target.is_project_base or not target.managed_workspace
            or target.target_kind != "branch" or target.root is None):
        raise GitServiceError(
            409, "force_cleanup_unsupported_target",
            "force cleanup only resets a managed target workspace, never the shared base checkout",
            details={"target_branch": target.target_branch, "is_project_base": bool(target.is_project_base)},
        )
    merge_target.raise_if_not_workspace_owner(target)
    return session, target.root, target


def _force_cleanup_plan(session: dict, root: Path, target) -> dict:
    """What a force cleanup would do, read-only — the confirmation screen's content."""
    from flowgate.delivery.gate.merge import review as _gs
    context = _gs.db_git.session_context(session)
    exists = root.exists()
    head = _gs._rev_parse(root, "HEAD") if exists else None
    branch_proc = _gs._run_git(["symbolic-ref", "-q", "--short", "HEAD"], cwd=root) if exists else None
    branch = (branch_proc.stdout or "").strip() if branch_proc is not None and branch_proc.returncode == 0 else None
    baseline_head = (context.get("resolver_baseline") or {}).get("base_head")
    unmerged = _gs._unmerged_paths(root) if exists else []
    return {
        "merge_id": int(session["merge_id"]),
        "group_id": session.get("group_id"),
        "workspace": str(root),
        "workspace_exists": exists,
        "target_branch": target.target_branch,
        "checked_out_branch": branch,
        "head": head,
        "baseline_head": baseline_head,
        "head_matches_baseline": (not baseline_head) or baseline_head == head,
        "merge_head": _gs._rev_parse(root, "MERGE_HEAD") if exists else None,
        "unmerged_paths": sorted(unmerged),
        "discarded_paths": _changed_paths(root) if exists else [],
        "abort_failure": context.get("abort_failure"),
        "group_branch_untouched": True,
    }


def force_cleanup_preview(group_id: str, merge_id: int) -> dict:
    """``GET …/force-cleanup``: what the administrator force cleanup would reset."""
    session, root, target = _force_cleanup_scope(group_id, merge_id)
    return {"ok": True, "result": _force_cleanup_plan(session, root, target)}


def force_cleanup_merge(group_id: str, merge_id: int, *, actor: Optional[str] = None) -> dict:
    """Administrator-only way out of a merge session whose ``merge --abort`` fails
    (B section 1 3, the earlier implementation task 5). Under the same session lock as [abort]:

    1. the ordinary abort (index refresh + ``merge --abort``) is tried first;
    2. only if it fails: the session's own managed target workspace is reset to the
       target branch HEAD (``reset --hard <HEAD>``, ``merge --quit`` if MERGE_HEAD is
       still there) and verified (HEAD unchanged, no MERGE_HEAD, no unmerged path);
    3. the session closes ``aborted`` exactly like an [abort]: parked approval intent
       discarded, checkpoint invalidated, workspace released, group back to ``waiting``.

    Never touches the group branch, the group's result commits, the approval record or
    the pinned commit. Refuses when HEAD moved from the recorded merge baseline or the
    workspace has another branch checked out (nothing is guessed)."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.publish import branch_merge as bmp
    row = _gs._review_session_of_owner(group_id, merge_id, None)
    lock, held = bmp.session_lock(row, _gs._session_project(row), holder_kind="review_action", publish=True)
    try:
        session, root, target = _force_cleanup_scope(group_id, merge_id)
        plan = _force_cleanup_plan(session, root, target)
        if plan["workspace_exists"]:
            if not plan["head_matches_baseline"]:
                raise GitServiceError(
                    409, "force_cleanup_head_moved",
                    "the target workspace HEAD is not the merge's recorded base; left as it is",
                    details={"head": plan["head"], "baseline_head": plan["baseline_head"]},
                )
            if plan["checked_out_branch"] and plan["checked_out_branch"] != target.target_branch:
                raise GitServiceError(
                    409, "force_cleanup_branch_mismatch",
                    "the target workspace has another branch checked out; left as it is",
                    details={"checked_out_branch": plan["checked_out_branch"],
                             "target_branch": target.target_branch},
                )
        last_failure = plan.get("abort_failure")
        abort_reason = last_failure.get("reason") if isinstance(last_failure, dict) else None
        forced = False
        if plan["workspace_exists"] and (plan["merge_head"] or plan["unmerged_paths"]):
            proc = _gs._abort_merge(root, merge_id=merge_id, reason="admin_force_cleanup_abort")
            if proc.returncode:
                abort_reason = proc.reason
                head = plan["head"]
                reset = _gs._run_session_git(merge_id, None, "reset", FORCE_CLEANUP_CODE,
                                             ["reset", "--hard", head], cwd=root)
                if reset.returncode == 0 and _gs._rev_parse(root, "MERGE_HEAD") is not None:
                    _gs._run_session_git(merge_id, None, "merge", "admin_force_cleanup_quit",
                                         ["merge", "--quit"], cwd=root)
                if (reset.returncode != 0 or _gs._rev_parse(root, "MERGE_HEAD") is not None
                        or _gs._unmerged_paths(root) or _gs._rev_parse(root, "HEAD") != head):
                    failure = reset if reset.returncode else proc
                    _gs._record_abort_failure(merge_id, FORCE_CLEANUP_CODE, failure)
                    reason = _gs._git_reason_line(getattr(failure, "stderr", ""))
                    raise GitServiceError(
                        500, "force_cleanup_failed", "the target workspace could not be reset",
                        details={"reason": reason, "workspace": str(root), "merge_id": merge_id},
                        params={"reason": reason}, diagnostic=reason,
                    )
                forced = True
        _log.warning(
            "merge %s force cleanup by %s: workspace %s reset=%s head=%s abort_reason=%s discarded=%s",
            merge_id, actor, root, forced, plan["head"], abort_reason, plan["discarded_paths"],
        )
        _gs.db_git.invalidate_resolution_checkpoint_for_merge(merge_id)
        discarded = approval_intent.discard_intent(merge_id)
        closed = merge_target.close_session_attempt(
            session, merge_target.ATTEMPT_ABORTED,
            error={"code": FORCE_CLEANUP_CODE, "actor": actor, "forced": forced,
                   "abort_reason": abort_reason},
        )
        if not closed:
            raise GitServiceError(409, "merge_target_not_owner",
                                  "the target workspace is not this merge's; session left open")
        _gs._set_status(group_id, "waiting")
    finally:
        bmp.session_unlock(lock, held)
    return {"ok": True, "result": {
        "status": "aborted",
        "group_status": "waiting",
        "forced": forced,
        "already_cleaned": not forced and not (plan["merge_head"] or plan["unmerged_paths"]),
        "workspace": plan["workspace"],
        "target_branch": plan["target_branch"],
        "reset_head": plan["head"],
        "discarded_paths": sorted(set(plan["discarded_paths"]) | set(plan["unmerged_paths"])),
        "abort_reason": abort_reason,
        "workspace_released": not root.exists(),
        "branch_preserved": True,
        "final_approval_intent_discarded": discarded is not None,
    }}


def list_abort_failures(project_id: str) -> dict:
    """Open sessions of ``project_id`` marked "정리 실패" (``context.abort_failure``) — the
    administrator's view of what the sweep or a person could not abort."""
    from flowgate.delivery.gate.merge import review as _gs
    items = []
    for session in _gs.db_git.list_open_sessions():
        try:
            if _gs._session_project(session) != project_id:
                continue
        except Exception:
            continue
        context = _gs.db_git.session_context(session)
        failure = context.get("abort_failure")
        if not isinstance(failure, dict):
            continue
        target_branch = None
        try:
            if _gs.db_git.session_kind(session) in _MERGE_REVIEW_KINDS:
                target_branch = merge_target.resolve_session_target(session).target_branch
        except Exception:
            target_branch = None
        items.append({
            "merge_id": int(session["merge_id"]),
            "group_id": session.get("group_id"),
            "kind": _gs.db_git.session_kind(session),
            "target_branch": target_branch,
            "abort_failure": failure,
            "created_at": session.get("created_at"),
            "touched_at": session.get("touched_at"),
        })
    items.sort(key=lambda item: item["merge_id"])
    return {"ok": True, "result": {"project_id": project_id, "sessions": items}}


def abort_merge(group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.publish import branch_merge as bmp
    row = _gs._review_session_of_owner(group_id, merge_id, project_id)
    if _gs.db_git.session_kind(row) != _gs.db_git.SESSION_KIND_MERGE or _is_branch_merge_session(row):
        return _abort_merge_locked(group_id, merge_id, project_id=project_id)
    lock, held = bmp.session_lock(row, _gs._session_project(row), holder_kind="review_action", publish=True)
    try:
        # The implementation re-reads owner, phase and recovery evidence under this lock.
        return _abort_merge_locked(group_id, merge_id, project_id=project_id)
    finally:
        bmp.session_unlock(lock, held)


def _abort_merge_locked(group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None) -> dict:
    """Manual [abort] — discard this merge attempt and preserve the work branch
    (0205 P scenario 9). Shares its end state with the auto-recovery sweep; only
    the trigger differs. The merge:{id} release is now best-effort legacy cleanup
    (0205 §2.1 stopped holding that lock). _set_status already broadcasts
    git_pending_changed so the badge clears immediately (0184 lesson).

    088: a TR conflict session arrives here from the same button on the same panel row,
    and `merge --abort` has nothing to abort in a group worktree — it is delegated whole
    to :func:`abort_tr_conflict` rather than given a second endpoint to learn."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.finalize import recovery
    row = _gs._review_session_of_owner(group_id, merge_id, project_id)
    if recovery.supported(row) and (recovery.needed(_gs.db_git.session_context(row))
                                    or recovery.has_preservation(_gs.db_git.session_context(row))):
        raise GitServiceError(409, "recovery_required", "use the versioned preservation abort",
                              details={"recovery": recovery.projection(row)})
    session, _cfg, project_id, root = _gs._session_context(group_id, merge_id, **({"project_id": project_id} if project_id else {}))
    kind = _gs.db_git.session_kind(session)
    if _is_branch_merge_session(session):
        # no group status to return to — the attempt itself records
        # `aborted`, its tokens/run are stopped and only its own workspace is released.
        from flowgate.delivery.gate.merge.branches import merge as _branch_merge
        return _branch_merge.abort(project_id, merge_id)
    if kind in _gs.db_git.TR_SESSION_KINDS:
        return abort_tr_conflict(group_id, merge_id)
    if kind == _gs.db_git.SESSION_KIND_MERGE:
        # ownership is proven BEFORE git touches the target
        # root. A workspace whose marker names another owner keeps its MERGE_HEAD,
        # index and conflict files, and this session stays open (fail-closed 409).
        merge_target.raise_if_not_workspace_owner(merge_target.resolve_session_target(session))
    already_cleaned = False
    if root.exists():
        # a workspace that is observably no
        # longer merging — MERGE_HEAD absent and no unmerged path — has nothing to abort.
        # It is "already cleaned": the session closes exactly like a successful abort.
        # An unobservable MERGE_HEAD (a failed read) is never taken as absent.
        merging = _merge_head_observed(root)
        if merging is False:
            already_cleaned = True
            if _gs._unmerged_paths(root):
                # MERGE_HEAD is gone but conflict stages remain in the index: undo them
                # the way `merge --abort` itself does (`reset --merge`, which keeps any
                # unrelated local change and refuses rather than lose one).
                _gs._run_git(["update-index", "-q", "--refresh"], cwd=root)
                proc = _gs._run_session_git(merge_id, None, "merge", "user_abort_reset_merge",
                                            ["reset", "--merge"], cwd=root)
                if proc.returncode or _gs._unmerged_paths(root):
                    proc.reason = _gs._git_reason_line(proc.stderr)
                    _gs._record_abort_failure(merge_id, "user_abort", proc)
                    raise _abort_failed_error(proc, merge_id)
            _log.info("merge %s: MERGE_HEAD already gone in %s — closing as already cleaned",
                      merge_id, root)
        else:
            proc = _gs._abort_merge(root, merge_id=merge_id, reason="user_abort")
            if proc.returncode:
                _gs._record_abort_failure(merge_id, "user_abort", proc)
                raise _abort_failed_error(proc, merge_id)
    if kind == _gs.db_git.SESSION_KIND_GROUP_UPDATE:
        from flowgate.delivery.gate.merge.finalize.reconstruct import restore
        restore(root, _gs.db_git.session_context(session))
        _gs.db_git.close_session(merge_id, "aborted")
        return {"ok": True, "result": {
            "status": "aborted", "branch_preserved": True,
            "already_cleaned": already_cleaned,
        }}
    # abort ends the Git attempt this final approval
    # was riding on, so its parked intent is discarded — never carried over to a
    # later session. The AC stays pending_review and the root stays in progress, so
    # pressing 최종승인 again simply starts over with a fresh intent id. Note this is
    # the ONLY discard path besides the §3.3 validity mismatch: a review rejection or
    # a re-review does NOT get here and must leave the intent alone.
    if kind == _gs.db_git.SESSION_KIND_MERGE:
        _gs.db_git.invalidate_resolution_checkpoint_for_merge(merge_id)
    discarded = approval_intent.discard_intent(merge_id)
    # an attempt records `aborted` and releases only its own
    # workspace (owner marker match); a legacy row is closed exactly as before.
    merge_target.close_session_attempt(
        session, merge_target.ATTEMPT_ABORTED, error={"code": "user_abort"},
    )
    _gs._set_status(group_id, "waiting")
    return {"ok": True, "result": {
        "status": "waiting", "branch_preserved": True,
        "final_approval_intent_discarded": discarded is not None,
        "already_cleaned": already_cleaned,
    }}
