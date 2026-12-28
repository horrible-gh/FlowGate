"""Read models of a card's reflections. Read-only: there is no write here.

A card's commit list is not only the stored rows: a commit the Graph made for the card (its attempts'
``result_commit`` / ``integrated_commit``) or a journaled commit (``store.journal_entries``) with no stored row
is listed too, as ``unrecorded`` (``source``: ``attempt`` / ``journal``). So a commit whose reflection could not
be written — the table missing, the DB write failing — is still seen, and a revert stops on it. When the list
cannot be checked at all, ``ReflectionUnavailable`` is raised (never an empty list). A join's attempt has no work of
its own: only the merges it made are its commits, not the tip its line ended on.

Every commit tells whether it is in the source now (``in_source``: true, false, or null when that cannot be told) and
which rewind took it out. A commit laid on a moved branch again is listed once, as its new commit.

Also the reads the Time Machine revert card uses: ``card_commits`` / ``revert_blockers`` (``recorded`` false =
stop), ``file_row`` + ``file_content`` / ``file_stream`` (the stored before / after bytes; the file identity is
``path_b64``, Git's exact path bytes).
"""
from __future__ import annotations

import base64
import json
import logging
import zipfile
from pathlib import Path
from typing import Iterator, Optional

from flowgate.delivery.gate import run_folders
from flowgate.delivery.report.reflection import history, record, store

_log = logging.getLogger(__name__)

INLINE_MAX_BYTES = 2 * 1024 * 1024
_ZIP_SPOOL_BYTES = 16 * 1024 * 1024


class ReflectionUnavailable(Exception):
    """The card's commits cannot be checked (the reflection store and the Graph's attempts unreadable)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _side(row: dict, name: str) -> dict:
    sha = row.get(name + "_sha256")
    return {"exists": sha is not None, "sha256": sha, "size": row.get(name + "_size")}


def _path_bytes(row: dict) -> bytes:
    return base64.b64decode(row["path_b64"]) if row.get("path_b64") else str(row["path"]).encode("utf-8")


def _is_utf8(raw: bytes) -> bool:
    try:
        raw.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _file_view(row: dict) -> dict:
    raw = _path_bytes(row)
    return {"file_id": int(row["id"]), "path": row["path"], "path_b64": base64.b64encode(raw).decode("ascii"),
            "path_utf8": _is_utf8(raw), "change_type": row["change_type"],
            "is_binary": bool(row.get("is_binary")), "before": _side(row, "before"), "after": _side(row, "after")}


def _commit_view(r: dict, items: list[dict]) -> dict:
    counts = {k: sum(1 for f in items if f["change_type"] == k) for k in store.CHANGE_TYPES}
    sha = r["commit_sha"]
    return {"reflection_id": int(r["id"]), "commit_sha": sha, "commit": sha[:7],
            "parent_sha": r.get("parent_sha"), "commit_kind": r["commit_kind"],
            "recorded": r["status"] == "recorded", "status": r["status"],
            "error_code": r.get("error_code"), "subject": r.get("subject"),
            "doc_id": r.get("doc_id"), "attempt_id": r.get("attempt_id"),
            "line_no": r.get("line_no"), "source_node_key": r.get("source_node_key"),
            "removed_operation_id": r.get("removed_operation_id"), "removed_at": r.get("removed_at"),
            "created_at": r.get("created_at"), "source": "stored", "file_count": len(items), "counts": counts,
            "files": items}


def _missing_view(sha: str, kind: str, error_code: str, source: str, *, doc_id=None, attempt_id=None,
                  created_at=None, line_no=None, source_node_key=None) -> dict:
    """A commit with no stored reflection row: listed as ``unrecorded``, never dropped."""
    return {"reflection_id": None, "commit_sha": sha, "commit": str(sha)[:7], "parent_sha": None,
            "commit_kind": kind, "recorded": False, "status": "unrecorded", "error_code": error_code,
            "subject": None, "doc_id": doc_id, "attempt_id": attempt_id, "created_at": created_at,
            "line_no": line_no, "source_node_key": source_node_key, "removed_operation_id": None, "removed_at": None,
            "source": source, "file_count": 0, "counts": {k: 0 for k in store.CHANGE_TYPES}, "files": []}


def _is_card_merge(root: Optional[Path], merge_sha: str, result_sha: Optional[str]) -> bool:
    """Whether ``merge_sha`` merged ``result_sha`` (a result already on the branch made no merge). Unknown
    (no worktree, git failing) counts as a merge: an unverifiable commit is listed, never hidden."""
    if not result_sha:
        return True
    if root is None or not Path(root).is_dir():
        return True
    try:
        return result_sha in record.commit_parents(Path(root), merge_sha)
    except record.ReflectionError:
        return True


def _join_merges(root: Optional[Path], attempt: dict, recorded: bool) -> list[dict]:
    """The merges a join's finished attempt left. The tip it ended on is not one of them by itself: when every line was
    merged already it is another card's commit. Unreadable: that tip stands for them unless some are recorded."""
    tip = attempt.get("integrated_commit")
    if not tip:
        return []
    try:
        if root is not None:
            return history.attempt_merges(root, tip, attempt["attempt_id"])
    except record.ReflectionError:
        _log.warning("reflection: merges of attempt %s unreadable", attempt["attempt_id"], exc_info=True)
    return [] if recorded else [{"commit_sha": tip}]


def _place(commits: list[dict], root: Optional[Path], branch: Optional[str], floor: Optional[str],
           renamed: dict[str, str]) -> None:
    """``in_source`` of each commit, and the rewind that took it out where only its commit in Git tells it (a rewind
    made before the rows kept it). ``undoes``: the commit is a rewind's own."""
    found: dict[str, history.Standing] = {}
    if commits and root is not None and branch:
        try:
            found = history.standing(root, branch, {c["commit_sha"] for c in commits}, floor=floor, renamed=renamed)
        except Exception:
            _log.warning("reflection: %s commits not found on %s", len(commits), branch, exc_info=True)
    for c in commits:
        stands = found.get(c["commit_sha"]) or history.Standing()
        c["undoes"] = stands.undoes or c["commit_kind"] == _REVERT_KIND
        c["in_source"] = False if c["undoes"] or c["removed_at"] else stands.in_source
        if not c["removed_at"]:
            c["removed_operation_id"], c["removed_at"] = stands.removed_operation_id, stands.removed_at


def _card_state(group_id: str, node_key: str) -> dict:
    try:
        available = store.available()
    except Exception:
        _log.warning("reflection: store check failed for %s/%s", group_id, node_key, exc_info=True)
        available = False
    commits: list[dict] = []
    replaced: set[str] = set()
    renamed: dict[str, str] = {}
    floor = None
    if available:
        try:
            stored = store.card_rows(group_id, node_key)
            floor = stored[-1].get("parent_sha") if stored else None
            replaced = {r["commit_sha"] for r in stored if r.get("replaced_by_sha")}
            renamed = store.replaced_commits(group_id)      # of every card: a rewind may name a join's merge
            rows = [r for r in stored if not r.get("replaced_by_sha")]
            files: dict[int, list[dict]] = {}
            for f in store.files_of([int(r["id"]) for r in rows]):
                files.setdefault(int(f["reflection_id"]), []).append(_file_view(f))
            commits = [_commit_view(r, files.get(int(r["id"]), [])) for r in rows]
        except Exception:
            _log.warning("reflection: rows unreadable for %s/%s", group_id, node_key, exc_info=True)
            available = False
            commits = []
    known = {c["commit_sha"] for c in commits} | replaced
    missing_code = "not_recorded" if available else "store_unavailable"
    project_id, root, branch = record.flow_source(group_id)
    try:
        journal = store.journal_entries(project_id, group_id, node_key)
    except Exception:
        _log.warning("reflection: journal unreadable for %s/%s", group_id, node_key, exc_info=True)
        journal = []
    for entry in journal:
        sha = str(entry.get("commit_sha") or "")
        if sha and sha not in known:
            known.add(sha)
            commits.append(_missing_view(sha, entry.get("commit_kind") or "work",
                                         entry.get("error_code") or missing_code, "journal",
                                         doc_id=entry.get("doc_id"), attempt_id=entry.get("attempt_id"),
                                         created_at=entry.get("created_at"), line_no=entry.get("line_no"),
                                         source_node_key=entry.get("source_node_key")))
    try:
        attempts = store.card_attempt_commits(group_id, node_key)
    except Exception as exc:
        _log.warning("reflection: attempts unreadable for %s/%s", group_id, node_key, exc_info=True)
        raise ReflectionUnavailable("reflection_check_failed") from exc
    for a in attempts:
        if a.get("node_type") in store.MERGING_NODE_TYPES:
            for m in _join_merges(root, a, any(c["attempt_id"] == a["attempt_id"] for c in commits)):
                if m["commit_sha"] not in known:
                    known.add(m["commit_sha"])
                    commits.append(_missing_view(
                        m["commit_sha"], "merge", missing_code, "attempt", attempt_id=a["attempt_id"],
                        created_at=a.get("ended_at") or a.get("created_at"), line_no=m.get("line_no"),
                        source_node_key=m.get("source_node_key")))
            continue
        result, merged = a.get("result_commit"), a.get("integrated_commit")
        if result and result != a.get("input_commit") and result not in known:
            known.add(result)
            commits.append(_missing_view(result, "work", missing_code, "attempt", attempt_id=a.get("attempt_id"),
                                         created_at=a.get("created_at")))
        if merged and merged != result and merged not in known and _is_card_merge(root, merged, result):
            known.add(merged)
            commits.append(_missing_view(merged, "merge", missing_code, "attempt", attempt_id=a.get("attempt_id"),
                                         created_at=a.get("ended_at") or a.get("created_at")))
    # newest first; a stable sort keeps the stored rows' id order among equal times
    commits.sort(key=lambda c: c.get("created_at") or "", reverse=True)
    _place(commits, root, branch, floor, renamed)
    _mark_repeats(commits)
    return {"available": available, "commits": commits}


_MERGE_KINDS = ("merge", "conflict_resolution")
_REVERT_KIND = "revert"


def _final_after(commits: list[dict]) -> dict[str, Optional[str]]:
    """Each path's last after content (sha256; None = deleted) over ``commits`` (oldest first)."""
    final: dict[str, Optional[str]] = {}
    for c in commits:
        for f in c["files"]:
            final[f["path_b64"]] = f["after"]["sha256"]
    return final


def _mark_repeats(commits: list[dict]) -> None:
    """A merge's file is ``repeats_work`` (the window lists it once, under the work) when its after content is
    the final content of that path in the work this merge brought in; only what the merge changed stays shown.

    The work a merge brought in: the card's work / revert commits of the merge's attempt (``attempt_id``); a merge
    with no attempt: the work / revert commits since the card's previous merge. An older work's content does not
    count (a path that was A in an earlier work, B in this one and A after the merge stays shown).
    Each commit gets ``repeated_file_count``."""
    oldest_first = list(reversed(commits))
    since_merge: list[dict] = []
    for c in oldest_first:
        if c["commit_kind"] not in _MERGE_KINDS:
            since_merge.append(c)
            for f in c["files"]:
                f["repeats_work"] = False
        else:
            attempt = c.get("attempt_id")
            brought = ([w for w in oldest_first if w["commit_kind"] not in _MERGE_KINDS
                        and w.get("attempt_id") == attempt] if attempt else since_merge)
            work = _final_after(brought)
            for f in c["files"]:
                f["repeats_work"] = f["path_b64"] in work and work[f["path_b64"]] == f["after"]["sha256"]
            since_merge = []
        c["repeated_file_count"] = sum(1 for f in c["files"] if f["repeats_work"])


def card_commits(group_id: str, node_key: str) -> list[dict]:
    """The card's commits, newest first, each with its files (an ``unrecorded`` commit has none).
    Raises ``ReflectionUnavailable`` when the list cannot be checked."""
    return _card_state(group_id, node_key)["commits"]


def revert_blockers(group_id: str, node_key: str) -> list[dict]:
    """The card's commits a revert must stop on (``recorded`` false: unrecorded, journaled or missing).
    Raises ``ReflectionUnavailable`` — which must stop a revert too."""
    return [c for c in card_commits(group_id, node_key) if not c["recorded"]]


def _net_change(entries: list[dict]) -> Optional[str]:
    """One path's change over the card (``entries`` oldest first): the first before against the last after,
    by content. None when there is no net change (added then deleted, or back to its first content)."""
    first, last = entries[0]["before"], entries[-1]["after"]
    if first["exists"] and last["exists"]:
        return None if first["sha256"] == last["sha256"] else "M"
    if last["exists"]:
        return "A"
    if first["exists"]:
        return "D"
    return None


def _in_source(own: list[dict]) -> Optional[bool]:
    """Whether any of the card's own commits is in the source; None when none is known to be and one cannot be told,
    or when the card made none."""
    told = {c["in_source"] for c in own}
    return True if True in told else None if None in told or not told else False


def _rewinds(commits: list[dict]) -> list[dict]:
    """What was taken out of the source by which rewind, newest first."""
    found: dict[str, dict] = {}
    for c in commits:
        if c["removed_at"] and not c["undoes"]:
            entry = found.setdefault(c["removed_operation_id"] or c["removed_at"], {
                "operation_id": c["removed_operation_id"], "removed_at": c["removed_at"], "commits": []})
            entry["removed_at"] = max(entry["removed_at"], c["removed_at"])
            entry["commits"].append({k: c[k] for k in ("commit_sha", "commit_kind", "subject")})
    return sorted(found.values(), key=lambda entry: entry["removed_at"], reverse=True)


def _summary(commits: list[dict], available: bool) -> dict:
    """What of the card is in the source now, and what was taken out of it. A commit that cannot be told
    (``in_source`` null) is counted as before a rewind: it is never said to be gone.
    ``work_count``: the commits but the merges (``merge_count``, and ``conflict_count`` for a merge whose conflict was
    resolved; a merge only brings the work into the branch) and what rewinds committed. ``file_count`` / ``counts``:
    each path once, by its net change over the counted commits; a path with none (added then deleted, or restored to
    its first content) is not counted. ``rewinds``: what was taken out, by which rewind and when.
    ``commit_count`` (every listed commit), ``revert_count`` (the ``revert`` commits), ``unrecorded_count``,
    ``missing_count`` and ``revertible`` are over the whole card, whatever is in the source."""
    counted = [c for c in commits if c["in_source"] is not False]
    kinds = [c["commit_kind"] for c in counted]
    by_path: dict[str, list[dict]] = {}
    for c in reversed(counted):                           # oldest first
        for f in c["files"]:
            by_path.setdefault(f["path_b64"], []).append(f)
    counts = {k: 0 for k in store.CHANGE_TYPES}
    for entries in by_path.values():
        change = _net_change(entries)
        if change is not None:
            counts[change] += 1
    unrecorded = [c for c in commits if not c["recorded"]]
    return {"in_source": _in_source([c for c in commits if not c["undoes"]]), "commit_count": len(commits),
            "work_count": sum(1 for kind in kinds if kind not in _MERGE_KINDS),
            "merge_count": kinds.count("merge"), "conflict_count": kinds.count("conflict_resolution"),
            "revert_count": sum(1 for c in commits if c["commit_kind"] == _REVERT_KIND),
            "file_count": sum(counts.values()), "counts": counts, "unrecorded_count": len(unrecorded),
            "missing_count": sum(1 for c in unrecorded if c["source"] != "stored"),
            "store_available": available, "revertible": not unrecorded, "rewinds": _rewinds(commits)}


def summary(group_id: str, node_key: str) -> dict:
    state = _card_state(group_id, node_key)
    return {"flow_id": group_id, "node_key": node_key, **_summary(state["commits"], state["available"])}


def listing(group_id: str, node_key: str) -> dict:
    state = _card_state(group_id, node_key)
    return {"flow_id": group_id, "node_key": node_key, "summary": _summary(state["commits"], state["available"]),
            "commits": state["commits"]}


def file_row(group_id: str, node_key: str, file_id: int) -> Optional[dict]:
    if not store.available():
        return None
    return store.card_file(group_id, node_key, file_id)


def file_content(row: dict, side: str) -> Optional[bytes]:
    """``side``: before / after. None when that side has no content (a new file's before, a deleted file's after).
    The whole bytes in memory: for small contents; ``file_stream`` reads in chunks."""
    if side not in ("before", "after"):
        raise ValueError("side must be before or after")
    return store.read_blob(row["project_id"], row.get(side + "_sha256"))


def file_stream(row: dict, side: str) -> Optional[tuple[Iterator[bytes], int]]:
    """``(chunks, size)`` of one side after its hash is checked; None when that side has no content."""
    if side not in ("before", "after"):
        raise ValueError("side must be before or after")
    path = store.verified_blob(row["project_id"], row.get(side + "_sha256"))
    if path is None:
        return None
    return store.iter_file(path), path.stat().st_size


def _text(path: Optional[Path], binary: bool) -> dict:
    if path is None:
        return {"exists": False, "text": None, "truncated": False}
    if binary:
        return {"exists": True, "text": None, "truncated": False}
    chunk = store.read_head(path, INLINE_MAX_BYTES + 1)
    return {"exists": True, "text": chunk[:INLINE_MAX_BYTES].decode("utf-8", "replace"),
            "truncated": len(chunk) > INLINE_MAX_BYTES}


def file_detail(row: dict) -> dict:
    """The compare window: both sides inline as text (a binary file: no text, download only)."""
    binary = bool(row.get("is_binary"))
    view = _file_view(row)
    for side in ("before", "after"):
        view[side].update(_text(store.verified_blob(row["project_id"], row.get(side + "_sha256")), binary))
    view.update({"commit_sha": row["commit_sha"], "commit_kind": row["commit_kind"]})
    return view


def _zip_name(raw: bytes) -> str:
    """A ZIP-safe relative name of a path (non UTF-8 bytes escaped as ``\\xNN``, no empty / dot segments)."""
    text = record.display_path(raw)
    return "/".join(p for p in text.split("/") if p not in ("", ".", "..")) or "_"


def card_zip(group_id: str, node_key: str):
    """Every recorded file of the card: ``<n>_<commit>_<kind>/before|after/<path>`` + ``manifest.json``.

    Returns a rewound binary file (spooled to a run folder of the Flow past 16 MiB, removed when it is closed;
    contents copied in chunks). Each file's ZIP
    entries are unique: a name already taken (two paths with the same display form) gets ``~<file_id>``; the
    manifest maps every ``file_id`` / ``path_b64`` to its entries."""
    from flowgate.delivery.gate.merge import review as git_service
    state = _card_state(group_id, node_key)
    root = run_folders.tmp_root(git_service._project_of_group(group_id), group_id)
    spool = run_folders.Spool(root, "zip", _ZIP_SPOOL_BYTES)
    try:
        _write_zip(spool, group_id, node_key, state)
        spool.seek(0)
        return spool
    except BaseException:
        spool.close()
        raise


def _write_zip(spool, group_id: str, node_key: str, state: dict) -> None:
    commits = state["commits"]
    manifest_commits = []
    used: set[str] = set()
    with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        total = len(commits)
        for index, commit in enumerate(commits):
            folder = f"{total - index:03d}_{commit['commit']}_{commit['commit_kind']}"
            listed = []
            for item in commit["files"]:
                row = store.card_file(group_id, node_key, item["file_id"])
                raw = base64.b64decode(item["path_b64"])
                base = _zip_name(raw)
                entries = {"before": None, "after": None}
                for side in ("before", "after"):
                    stream = file_stream(row, side) if row else None
                    if stream is None:
                        continue
                    chunks, _size = stream
                    name = f"{folder}/{side}/{base}"
                    if name in used or not item["path_utf8"]:
                        name = f"{folder}/{side}/{base}~{item['file_id']}"
                    used.add(name)
                    with archive.open(name, "w", force_zip64=True) as out:
                        for chunk in chunks:
                            out.write(chunk)
                    entries[side] = name
                listed.append({**item, "zip_entries": entries})
            manifest_commits.append({**commit, "files": listed})
        archive.writestr("manifest.json", json.dumps(
            {"flow_id": group_id, "node_key": node_key, "summary": _summary(commits, state["available"]),
             "commits": manifest_commits}, ensure_ascii=False, indent=2))


def file_detail_name(row: dict) -> str:
    """The download name of a file: the last segment of its path (non UTF-8 bytes escaped as ``\\xNN``)."""
    raw = _path_bytes(row).rsplit(b"/", 1)[-1]
    return record.display_path(raw) or "file"
