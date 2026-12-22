"""Conflict-session lifecycle and merge-conflict resolution.

Extracted from git_service.py (Appendix A).
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import difflib
import hashlib
import importlib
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

from flowgate.delivery.gate import run_folders
from flowgate.delivery.gate.merge import conflict_companions
from flowgate.delivery.gate.publish import approval_intent
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC
from flowgate.delivery.gate.merge.commit import _acquire_group_lock, _release_group_lock
from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg

_log = logging.getLogger(__name__)

# Code that moved to the modules below is imported back, so every name keeps being
# importable from this module. They import nothing that imports this module.
from flowgate.delivery.gate.merge.conflict_chunks import (  # noqa: F401 (re-exported)
    _CONFLICT_SEP_RE, _CONFLICT_BASE_RE, _CONFLICT_CHUNK_GROUP_MAX_COMMON_LINES, _SUPERSEDE_SIDES,
    _SUPERSEDE_CHANGED_LINE_MIN_RATIO, _SUPERSEDE_HINT, _marker_labels, _split_content_segments,
    _split_conflict_chunks_with_base, _chunk_added_lines, _find_subsequence, _find_subsequence_window,
    _select_conflict_chunk, _all_subsequence_positions, _anchor_chunk_selections, _chunk_original_ranges,
    _content_from_chunk_resolutions, _conflict_side_violations, _conflict_side_dropped, _supersede_evidence,
    _classify_conflict_chunks,
)
from flowgate.delivery.gate.merge.conflict_files import (  # noqa: F401 (re-exported)
    _majority_eol, _encode_eol, _MERGE_FILE_MAX_CONFLICT_EXIT, CONFLICT_KINDS_KEY, DELETED_PATHS_KEY,
    KIND_BOTH, KIND_DELETED_OURS, KIND_DELETED_THEIRS, DELETE_RESOLVABLE_KINDS, _UNMERGED_XY, _SIDE_OF_XY,
    _real_path, _unmerged_kinds, _conflict_kinds, session_conflict_kind, _git_text,
)
from flowgate.delivery.gate.merge.conflict_state import (  # noqa: F401 (re-exported)
    TR_CONFLICT_REVIEW_OPEN, TR_CONFLICT_REVIEW_RESOLVED, GRAPH_ATTEMPT_ABORT_TRIGGER, GRAPH_TIME_MACHINE_KEY,
    _revert_in_flight, _set_tr_review_state, tr_conflict_session, _graph_merge_owned, _freeze_tr_candidate,
    _live_tr_candidate_matches, _tr_review_context, tr_conflict_review_file_diff, _line_session_root,
    resolve_conflict_src_root, _group_update_refs, _COMMITS_PER_SIDE, _SUBJECT_CHARS, _COMMITS_OMITTED_RESERVE,
    _CommitsUnreadable, AUTO_COMMIT_FAILURE_KEY, UPDATE_RECORD_FAILURE_KEY, update_record_failure,
    _RESOLVER_ATTEMPT_MAX_LINES, _RESOLVER_ATTEMPT_LINE_CHARS, _rejection_summary, _resolver_run_provider,
    MERGE_NOT_IN_PROGRESS, _MERGE_HEAD_SESSION_KINDS, FORCE_CLEANUP_CODE, _merge_head_observed,
    _abort_failed_error, _raise_if_merge_gone, _changed_paths, _force_cleanup_plan,
)


# One side rewrote the function the other side added lines to. The kept
# side then carries those lines somewhere else in the file, or in a reworded form, and the
# in-place evidence above can never see them. A dropped line is "carried" only by a line of the
# SUBMITTED file at least this similar (an exact copy included) - stricter than the in-place
# ratio because the whole file is searched, not the line's own place.
_SUPERSEDE_CARRIED_LINE_MIN_RATIO = 0.7


# ── line endings of conflict files ────────────────────────────────────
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


def _write_resolved_file(root: Path, path: str, target: Path, content: str) -> None:
    """Write a resolution in bytes, in the file's own line ending — never text mode."""
    target.parent.mkdir(parents=True, exist_ok=True)
    document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(_encode_eol(content, _path_eol(root, path))))


def _merge_folder(session: Optional[dict]):
    """A folder for one merge's input files, removed after the block: the Flow's (``run_folders``), or the host's
    temp folder for a session of no Flow (a branch merge of the project)."""
    group_id = (session or {}).get("group_id")
    if group_id:
        return run_folders.temporary(_session_project_id(session), group_id, "merge")
    return tempfile.TemporaryDirectory(prefix="fg-merge-")


def _eol_normalized_merge(root: Path, path: str, session: Optional[dict]) -> Optional[tuple[int, bytes]]:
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
    with _merge_folder(session) as tmp:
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


def _conflict_text(root: Path, path: str, session: Optional[dict]) -> str:
    """The text a conflict window works on for ``path``: the worktree file — or, for a path the Graph Time Machine
    parked and still unmerged, its three stages merged in memory (ours = the current content, base = the reflection's
    after, theirs = its before; zdiff3 markers). The worktree file itself is not written."""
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
    with _merge_folder(session) as tmp:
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


def commit_tr_conflict(
    group_id: str, merge_id: int, *, review_fingerprint: Optional[str] = None,
) -> dict:
    """Commit a resolved TR conflict — the second press, and the reason there is one.

    A merge conflict may finish itself: both sides were written by people, "keep both" is
    close to the whole question, and a person still presses [Merge] at the end. A revert is
    not symmetric. One side says "remove what this TR did" and the other is every change
    that landed on top of it, so a resolver in a hurry — or an AI that is confidently
    wrong — can hand back a file with no conflict markers in it that undid half the TR.
    Marker-free is not the same claim as correct. If ``resolve_conflicts`` committed on the
    AI's say-so, the strip would draw "cancelled" over a tree that is neither the old state
    nor the new one, and that is worse than the dead end this whole block replaces.

    So: the session parks at ``review_state='resolved'``, the person reads the diff, and
    this is what they press. Returns the new commit and the session context; the ledger
    writes are the caller's (tr_commit_service owns the ledger, this module owns git).

    The common review screen's [Approve] arrives here with the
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
    # a conflict the Graph Time Machine parked (its context names the operation). Its resolution is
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
            # only the parked paths are committed (a person's staged changes elsewhere stay staged), by the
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
                # a card's conflict resolution commit gets its reflection before the session closes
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


def _carried_evidence(kept: list[str], dropped: list[str], base: list[str], submitted_lines: list[str]) -> dict:
    """Does the SUBMITTED FILE still carry ``dropped``'s changes?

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
    """Lines of the DROPPED side that git merged cleanly outside the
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
            # both | deleted_ours | deleted_theirs; None for a session opened before.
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
        # session files resolved by deleting them.
        "deleted_paths": list(context.get(DELETED_PATHS_KEY) or []),
        # (additive): the last failed abort/cleanup of this
        # session — {trigger, reason (git's last stderr line), returncode, at} — or None.
        "abort_failure": context.get("abort_failure"),
        # The last AI resolver attempt that was refused or
        # ended with conflicts left - {run_id, state, code, path, lines, provider, at} - or None.
        "resolver_attempt": context.get(RESOLVER_ATTEMPT_KEY),
        # The two commits a finalize merge joined, for reading either side's whole file
        # (`/remote/read` with `ref`). None for a TR session, which has no MERGE_HEAD.
        # An update conflict (base merged INTO the group worktree) has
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


def _delete_session_file(root: Path, path: str, target: Optional[Path]) -> None:
    """``git rm`` exactly one session file (resolve by deleting it).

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
        # ``deleted_paths`` follows the files: a file written again is no longer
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
        # an update (pull of the base) commits as soon as nothing is left, `complete` or not.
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
        # The resolution was accepted and committed, and is undone here.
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


# ── What became of the last AI resolver run, kept on the session ──────────
#
# A refused submission used to be known only to the run that made it: the run retried until its
# turns were spent and ended, the session stayed open, and neither the conflict card nor the Git
# execution waiting on the session could say that the AI had failed, let alone why. The session
# context now keeps ``resolver_attempt``: {run_id, state: "rejected" | "failed", code, path,
# lines, at}. ``rejected`` = the run is (or was) still trying; ``failed`` = the run ended and
# conflicts are left. A later accepted submission removes it.
RESOLVER_ATTEMPT_KEY = "resolver_attempt"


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


def resolver_attempt(session: Optional[dict]) -> Optional[dict]:
    """The session's last AI attempt record, or None."""
    from flowgate.delivery.gate.merge import review as _gs
    value = _gs.db_git.session_context(session).get(RESOLVER_ATTEMPT_KEY) if session else None
    return value if isinstance(value, dict) else None


def resolver_continuing(session: Optional[dict]) -> Optional[dict]:
    from flowgate.delivery.gate.merge import resolver_continue
    return resolver_continue.continuing(session)


def resolve_conflicts(
    group_id: Optional[str], merge_id: int, files: list[dict], complete: bool,
    *, resolver_run_id: Optional[str] = None, project_id: Optional[str] = None,
) -> dict:
    """Validate and apply a conflict resolution. An AI run's refused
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
    # "resolve by deleting" - only for a conflict one side deleted, never with content.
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
                # A correct one-side resolution was refused here with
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
            # An AI run that submits one side's OLD whole file may match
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


# ── names that moved to modules importing this one ───────────────────────────────────
#
# These modules import ``conflict`` at load time, so importing them here would add an import
# cycle. ``conflict.<name>`` and ``from ...conflict import <name>`` load them on first use
# instead (module ``__getattr__``, PEP 562).
_LAZY_EXPORTS = {
    "conflict_tr_session": (
        "separate_eol_conflicts", "apply_eol_separation", "open_tr_conflict_session",
        "settle_time_machine_conflict", "abort_tr_conflict", "_abort_time_machine_conflict",
        "_abort_graph_attempt_merge", "tr_conflict_review",
    ),
    "conflict_update": (
        "_session_context", "update_conflict_commits", "settle_new_update_session", "note_resolver_finished",
    ),
    "conflict_abort": (
        "_force_cleanup_scope", "force_cleanup_preview", "force_cleanup_merge", "list_abort_failures",
        "abort_merge", "_abort_merge_locked",
    ),
}
_LAZY_OWNER = {name: module for module, names in _LAZY_EXPORTS.items() for name in names}


def __getattr__(name: str):
    module = _LAZY_OWNER.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__package__}.{module}"), name)
    globals()[name] = value
    return value
