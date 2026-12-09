"""Conflict-chunk analysis of a submitted resolution: conflict markers, chunk anchoring and
the evidence behind a one-side (``supersede``) resolution.

Split out of ``conflict.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.conflict`` still exports them. This module must not import
``conflict`` (that would add an import cycle).
"""
from __future__ import annotations

import difflib
import hashlib
import re
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError


# ── One-side-dropped detection ───────────────────────────────
# Same marker grammar and state machine as client/src/main/composables/useConflictChunks.ts
# (MARKER_OPEN_RE/MARKER_CLOSE_RE/MARKER_SEP_RE/MARKER_BASE_RE, parseConflictFile), reimplemented
# server-side so `resolve_conflicts` can catch a resolver that dropped an entire side even though
# no markers remain.
_CONFLICT_SEP_RE = re.compile(r"^={7}$")
_CONFLICT_BASE_RE = re.compile(r"^\|{7}( |$)")
_CONFLICT_CHUNK_GROUP_MAX_COMMON_LINES = 3
_SUPERSEDE_SIDES = ("ours", "theirs")
# A dropped line counts as "changed in place" only when the kept side's replacement
# run holds an edited version of it (difflib ratio). This pairs lines; it never admits
# a chunk by an overall inclusion rate.
_SUPERSEDE_CHANGED_LINE_MIN_RATIO = 0.6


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
