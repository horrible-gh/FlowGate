"""Submission header normalization: repairs a collapsed next-document-header sequence.

Split out of ``header_lint``, which re-exports every name here.
"""
from __future__ import annotations

import re

from flowgate.workspace.document.core.header_fields import (
    GROUP_SEQ_DIGITS,
    TARGET_ID_DOC_ID_PATTERN,
    VALID_TYPES,
    parse_group_id,
)


# ── Submission header normalization ──────────────────────
# Pure function: repairs a *complete, high-confidence* collapsed
# "next_type -> next_type_detail -> project -> module -> group/group_id ->
# title -> target_id" sequence back into 7 separate lines — in the block's own
# line ending, so a CRLF document stays CRLF — at the very start of a submitted
# document body, on the first line of a leading ``---`` frontmatter, or in the
# section *immediately* below an "Instruction to include next document header"
# heading. This is a targeted
# display/storage repair for a known-good pattern, not a generic YAML/text
# parser — ambiguous, partial, reordered, or duplicated-key input is left
# byte-for-byte untouched (the review finding: global `breaks`/`key:` splitting
# is explicitly out of scope; it would touch unrelated prose).

_NEXT_HEADER_SECTION_MARKER = "Instruction to include next document header"
_HEADER_CANDIDATE_WINDOW = 800
_SHORT_TARGET_ID_RE = re.compile(r"^[A-Za-z]{1,3}[0-9]{3,4}$")
# A project/module token is an ASCII slug (see doc-id grammar above); a title,
# a URL or a Korean phrase is not.
_HEADER_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_HEADER_DOC_NUMBER_RE = re.compile(r"^[A-Za-z]{1,3}[0-9]{3,4}$")

# A duplicated/misplaced key label must abort the match rather than being
# silently absorbed into a neighboring lazy value (backtracking regexes will
# happily do that otherwise — e.g. "next_type_detail: X project: A project: B
# module: ..." would let next_type_detail's value stretch across the first
# "project:" to reach the second one, treating a real duplicate as one
# valid field). Each value capture is barred from crossing any key label —
# including `next_type:` itself, so a second next_type cannot hide inside
# next_type_detail's value either.
_ALL_HEADER_KEY_LABELS = (
    "next_type_detail:", "next_type:", "project:", "module:", "group_id:",
    "group:", "title:", "target_id:",
)
_NO_KEY_LOOKAHEAD = "".join(f"(?!{re.escape(_lbl)})" for _lbl in _ALL_HEADER_KEY_LABELS)

_HEADER_PREFIX_RE = re.compile(
    r"next_type:[ \t]*(?P<next_type>\S+)\s+"
    rf"next_type_detail:[ \t]*(?P<next_type_detail>(?:{_NO_KEY_LOOKAHEAD}.)+?)\s+"
    r"project:[ \t]*(?P<project>\S+)\s+"
    r"module:[ \t]*(?P<module>\S+)\s+"
    r"(?P<group_label>group_id|group):[ \t]*(?P<group>\S+)\s+"
    r"title:[ \t]*",
    re.DOTALL,
)
_HEADER_TARGET_ID_FIELD_RE = re.compile(r"target_id:[ \t]*(?P<target_id>\S+)")
_HEADER_TARGET_ID_LABEL_RE = re.compile(r"target_id:")
_TRAILING_TARGET_ID_LINE_RE = re.compile(
    r"\r?\n[ \t]*target_id:[ \t]*\S+[ \t]*(?=\r?\n|\Z)"
)


def _header_group_is_valid(group: str) -> bool:
    if group.isdigit() and len(group) == GROUP_SEQ_DIGITS:
        return True
    return parse_group_id(group) is not None


def _header_target_id_is_valid(target_id: str) -> bool:
    if _SHORT_TARGET_ID_RE.match(target_id):
        return True
    return bool(TARGET_ID_DOC_ID_PATTERN.match(target_id))


def _header_value_is_plausible(key: str, token: str) -> bool:
    """Could `token` really be the value of header field `key`?

    This is what separates "a title that happens to name a field" from "a
    second, real field collapsed into the line". the earlier implementation 2.1/2.3 forbid judging a
    colon on the key name alone: a title reading "project: <a Korean phrase>"
    names `project`, but that phrase is not a project token, so it stays
    authored prose — while "module: default group: 0460" carries a real group
    value and is a genuine collapse.
    """
    if not token:
        return False
    if key in {"next_type", "type"}:
        return token in VALID_TYPES
    if key in {"project", "module"}:
        return bool(_HEADER_SLUG_RE.match(token))
    if key in {"group", "group_id"}:
        return _header_group_is_valid(token)
    if key == "target_id":
        return _header_target_id_is_valid(token)
    if key == "doc_number":
        return bool(_HEADER_DOC_NUMBER_RE.match(token))
    # next_type_detail / type_detail / title take free text: any token fits.
    return True


# Longest label of each family first so `group_id` is not shadowed by `group`
# and `next_type_detail` is not shadowed by `next_type`.
_TITLE_FOREIGN_KEYS = (
    "next_type_detail", "next_type", "project", "module", "group_id", "group",
    "title",
)
_TITLE_FOREIGN_FIELD_RE = re.compile(
    r"(?<![\w-])(?P<key>" + "|".join(_TITLE_FOREIGN_KEYS) + r")[ \t]*:[ \t]*(?P<value>\S+)"
)


def _title_repeats_a_header_key(title: str) -> bool:
    """True when the title slice carries a *second* real occurrence of a header
    key (2.1: repair only when every key appears exactly once).

    `target_id` is deliberately absent from the scan: a repeated target id is
    resolved by the end-boundary rule (last valid id wins), not by aborting.
    """
    for m in _TITLE_FOREIGN_FIELD_RE.finditer(title):
        if _header_value_is_plausible(m.group("key"), m.group("value")):
            return True
    return False


# Both Markdown fence forms are fenced code (CommonMark 4.5): a ``` example and
# a ~~~ example must be equally untouchable.
# Every "end of line" here is `\r?$`, not `$`: in MULTILINE mode `$` matches
# *before* the "\n" of a CRLF pair, leaving the "\r" unmatched — so a plain `$`
# quietly stops recognizing fences, headings and delimiters the moment the
# document uses CRLF.
_FENCE_LINE_RE = re.compile(
    r"(?m)^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[ \t]*(?P<info>[^\r\n]*?)[ \t]*\r?$"
)


def _header_is_inside_fence(text: str, index: int) -> bool:
    """True when `index` falls inside a fenced code block opened earlier.

    A fence is closed only by a fence of the *same* character, at least as
    long, and carrying no info string — so "```text" opens and "```" closes,
    while a "~~~" line inside a ``` block is content, not a delimiter.
    """
    open_fence: str | None = None
    for m in _FENCE_LINE_RE.finditer(text[:index]):
        fence = m.group("fence")
        if open_fence is None:
            open_fence = fence
            continue
        if (
            fence[0] == open_fence[0]
            and len(fence) >= len(open_fence)
            and not m.group("info")
        ):
            open_fence = None
    return open_fence is not None


_LEADING_FRONTMATTER_OPEN_RE = re.compile(r"\A\ufeff?[ \t]*---[ \t]*\r?\n")
# The marker only designates a candidate when it is the *section heading*
# itself. The same phrase quoted in a sentence ("see the 'Instruction to
# include next document header' section above") is prose and must not turn the
# next next_type line — possibly paragraphs away — into a repair target.
_NEXT_HEADER_SECTION_HEADING_RE = re.compile(
    r"(?m)^[ \t]{0,3}#{1,6}[ \t]+"
    + re.escape(_NEXT_HEADER_SECTION_MARKER)
    + r"[ \t]*:?[ \t]*\r?$"
)
# Between that heading and the block: blank lines and at most one "---" rule
# line (the shape mention_service emits). Nothing else — no prose, no second
# heading, no fence.
_NEXT_HEADER_SECTION_GAP_RE = re.compile(
    r"\r?\n(?:[ \t]*\r?\n)*(?:[ \t]*---[ \t]*\r?\n(?:[ \t]*\r?\n)*)?"
)


def _header_candidate_positions(text: str) -> list[int]:
    """Line-start offsets worth trying: document start, the first line inside a
    leading ``---`` frontmatter, and the line immediately below an 'Instruction
    to include next document header' *heading*."""
    positions: list[int] = []
    bom = 1 if text.startswith("\ufeff") else 0
    if text.startswith("next_type:", bom):
        positions.append(bom)
    # 2.3: the very same collapsed sequence routinely arrives *inside* a
    # real ``---`` frontmatter. It has to be repaired here, before
    # frontmatter_parse_is_ambiguous() ever sees it — otherwise a recoverable,
    # high-confidence body is blanket-rejected as malformed (422) and the
    # identity comparison it is owed (match -> continue, conflict -> 409) never
    # runs at all.
    _fm_open = _LEADING_FRONTMATTER_OPEN_RE.match(text)
    if _fm_open is not None and text.startswith("next_type:", _fm_open.end()):
        positions.append(_fm_open.end())
    for heading in _NEXT_HEADER_SECTION_HEADING_RE.finditer(text):
        gap = _NEXT_HEADER_SECTION_GAP_RE.match(text, heading.end())
        if gap is None:
            continue
        if text.startswith("next_type:", gap.end()):
            positions.append(gap.end())
    return positions


def _match_header_sequence(window: str) -> dict | None:
    """Match one collapsed/partial header sequence at the start of `window`.

    The end boundary must be *confirmed*, not merely "the first thing that
    looks like a target id" (the earlier implementation 2.1: repair only when every key appears once
    and the end boundary is settled). The block ends with the line carrying the
    first `target_id:` label, so that line is the entire search region:

    * a title may legitimately contain the literal text "target_id: <id>", so
      the boundary is the *last* validating candidate on that line (the earlier implementation 2.1
      states this rule explicitly) and everything before it stays title text;
    * nothing but whitespace may follow the chosen value on that line, so a
      trailing stray key or sentence aborts the repair;
    * the title slice may not carry a second occurrence of any other header
      key, and the six leading keys are each barred from repeating by the
      prefix pattern itself.
    """
    prefix_match = _HEADER_PREFIX_RE.match(window)
    if not prefix_match:
        return None
    next_type = prefix_match.group("next_type").strip()
    # The *submitted* token has to be a registered document type. Accepting
    # next_type.upper() while writing the original spelling back out would
    # bless an unregistered "next_type: tr" by rewriting it into a
    # seven-line header, which is the opposite of strict validation.
    if next_type not in VALID_TYPES:
        return None
    group = prefix_match.group("group").strip()
    if not _header_group_is_valid(group):
        return None

    title_start = prefix_match.end()
    first_label = _HEADER_TARGET_ID_LABEL_RE.search(window, title_start)
    if first_label is None:
        return None
    line_break = window.find("\n", first_label.end())
    if line_break == -1:
        region_end = len(window)
    else:
        # Idempotency: once "title: X target_id: the requirement target_id: the requirement" has been
        # repaired, the *title* line carries the first target_id label and the
        # real boundary has moved onto the next line. Whole target_id-only lines
        # following it therefore belong to the same region, or a second pass
        # would re-split the block at a different boundary.
        region_end = line_break
        while True:
            trailing = _TRAILING_TARGET_ID_LINE_RE.match(window, region_end)
            if trailing is None:
                break
            region_end = trailing.end()
    region = window[:region_end]
    candidates = [
        tm
        for tm in _HEADER_TARGET_ID_FIELD_RE.finditer(region, title_start)
        if _header_target_id_is_valid(tm.group("target_id").strip())
    ]
    if not candidates:
        # No validating target id on that line: the end boundary is not settled.
        return None
    tm = candidates[-1]
    if region[tm.end():].strip():
        # Something else still sits on the header's last line: the boundary is
        # not settled, so this is not the high-confidence pattern.
        return None
    title = window[title_start:tm.start()].strip()
    if not title or "\n" in title:
        # A title spanning a line break is not one field: the block is not the
        # high-confidence single-title pattern, so leave it alone rather than
        # fold several lines into one.
        return None
    if _title_repeats_a_header_key(title):
        # A second title/project/module/group/next_type field is hiding in what
        # would become the title. Folding a duplicate label into a value is
        # exactly what the earlier implementation 2.1 forbids: leave the text alone.
        return None
    return {
        "next_type": next_type,
        "next_type_detail": prefix_match.group("next_type_detail").strip(),
        "project": prefix_match.group("project").strip(),
        "module": prefix_match.group("module").strip(),
        "group_label": prefix_match.group("group_label"),
        "group": group,
        "title": title,
        "target_id": tm.group("target_id").strip(),
        "end": tm.end(),
    }


def _header_span_eol(span: str, text: str) -> str:
    """The line ending a header block must be rebuilt with.

    An already-correct submission has to come back byte-for-byte, and that
    includes its EOL: rebuilding a valid CRLF block with LF would rewrite bytes
    the caller never asked to change and report a phantom normalization, which
    2.1 ("leave already-correct multi-line input byte-for-byte alone")
    forbids. A genuinely collapsed block inherits the document's dominant EOL
    so the repair does not introduce a second line-ending style either.
    """
    if "\r\n" in span:
        return "\r\n"
    if "\n" in span:
        return "\n"
    crlf = text.count("\r\n")
    return "\r\n" if crlf > text.count("\n") - crlf else "\n"


def normalize_submission_header(text: str) -> tuple[str, list[dict]]:
    """Repair collapsed next-document-header sequences in a submission body.

    Pure function. Returns (normalized_text, normalizations) where each
    normalization record is
    {"kind": "collapsed_next_header", "line_start": <1-based>, "inserted_breaks": <int>}.
    Applying this function twice to its own output is a no-op (idempotent):
    an already-correct 7-line block reconstructs to the same bytes — including
    its own line ending, LF or CRLF — so no normalization is recorded and the
    text is returned unchanged.
    """
    if not text:
        return text, []

    normalizations: list[dict] = []
    out = text
    # Right-to-left so an earlier splice never invalidates a later offset.
    for pos in sorted(set(_header_candidate_positions(out)), reverse=True):
        if _header_is_inside_fence(out, pos):
            continue
        window = out[pos:pos + _HEADER_CANDIDATE_WINDOW]
        fields = _match_header_sequence(window)
        if fields is None:
            continue

        original_span = window[:fields["end"]]
        eol = _header_span_eol(original_span, out)
        replacement = eol.join([
            f"next_type: {fields['next_type']}",
            f"next_type_detail: {fields['next_type_detail']}",
            f"project: {fields['project']}",
            f"module: {fields['module']}",
            f"{fields['group_label']}: {fields['group']}",
            f"title: {fields['title']}",
            f"target_id: {fields['target_id']}",
        ])
        if replacement == original_span:
            continue

        span_end = pos + fields["end"]
        line_start = out.count("\n", 0, pos) + 1
        inserted_breaks = 6 - original_span.count("\n")
        out = out[:pos] + replacement + out[span_end:]
        normalizations.append({
            "kind": "collapsed_next_header",
            "line_start": line_start,
            "inserted_breaks": inserted_breaks,
        })

    normalizations.sort(key=lambda n: n["line_start"])
    return out, normalizations
