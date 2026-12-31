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
from flowgate.infra.storage import temp_root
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
from flowgate.delivery.gate.merge.conflict_supersede import (  # noqa: F401 (re-exported)
    _SUPERSEDE_CARRIED_LINE_MIN_RATIO, _carried_evidence, _supersede_findings,
)
from flowgate.delivery.gate.merge.conflict_tr_commit import (  # noqa: F401 (re-exported)
    commit_tr_conflict,
)
from flowgate.delivery.gate.merge.conflict_record import (  # noqa: F401 (re-exported)
    commit_group_update, _record_group_update_resolution, RESOLVER_ATTEMPT_KEY, note_resolver_rejection,
    _clear_resolver_attempt, resolver_attempt, resolver_continuing,
)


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
    """A folder for one merge's input files, removed after the block: the Flow's (``run_folders``), or one in the
    storage's temp folders (``temp_root``) for a session of no Flow (a branch merge of the project)."""
    group_id = (session or {}).get("group_id")
    if group_id:
        return run_folders.temporary(_session_project_id(session), group_id, "merge")
    return temp_root.temporary("merge")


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
    after, theirs = its before; of later work laid on a moved branch again: what it was made on, and that work; zdiff3
    markers). The worktree file itself is not written."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        current = (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        current = ""
    operation = _gs.db_git.session_context(session).get(GRAPH_TIME_MACHINE_KEY) if session else None
    if not isinstance(operation, dict):
        return current
    sides = ["-L", "original", "-L", "later work"] if operation.get("move") else ["-L", "after", "-L", "before"]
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
                ["git", "merge-file", "-p", "--zdiff3", "-L", "current", *sides, *names],
                capture_output=True, timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
        except (OSError, subprocess.TimeoutExpired):
            return current
    if not 0 <= proc.returncode <= _MERGE_FILE_MAX_CONFLICT_EXIT:
        return current
    return proc.stdout.decode("utf-8", errors="replace")


# ── names that moved to modules importing this one ───────────────────────────────────
#
# These modules import ``conflict`` at load time, so importing them here would add an import
# cycle. ``conflict.<name>`` and ``from ...conflict import <name>`` load them on first use
# instead (module ``__getattr__``, PEP 562).
_LAZY_EXPORTS = {
    "conflict_tr_session": (
        "separate_eol_conflicts", "apply_eol_separation", "open_tr_conflict_session",
        "settle_time_machine_conflict", "abort_tr_conflict", "_abort_time_machine_conflict",
        "_abort_graph_attempt_merge", "tr_conflict_review", "settle_committed_graph_merge",
    ),
    "conflict_update": (
        "_session_context", "update_conflict_commits", "settle_new_update_session", "note_resolver_finished",
    ),
    "conflict_abort": (
        "_force_cleanup_scope", "force_cleanup_preview", "force_cleanup_merge", "list_abort_failures",
        "abort_merge", "_abort_merge_locked",
    ),
    "conflict_resolve": (
        "_auto_merged_lines_lost", "list_conflicts", "_delete_session_file", "_apply_conflict_resolution_locked",
        "resolve_conflicts", "_resolve_conflicts_checked",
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
