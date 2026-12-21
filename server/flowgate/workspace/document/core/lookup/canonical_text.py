"""Canonical text and coordinates of document lookup.

Split out of ``outline``, which imports and re-exports every name here. The conventions in the
``outline`` docstring apply: coordinates are relative to the stored file text, and frontmatter
detection uses the very regex search uses.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Optional

# the frontmatter boundary must match search character for character (see outline).
from flowgate.workspace.document.core.lookup.content_search import _FRONTMATTER


# ── 2-1. Canonical text and coordinates ─────────────────────────────────────────

def canonical_text(raw: str) -> str:
    """Canonical text: BOM stripped and every newline normalised to a single ``\\n``.

    Line numbers must not depend on which OS saved the document. If the original was
    CRLF the normalised character count is lower than the original byte count — correct.
    """
    text = raw or ""
    if text.startswith("﻿"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_canonical(path: Any) -> Optional[str]:
    """Read one file as canonical text, or None if it cannot be read.

    Bytes that are not valid UTF-8 are replaced and reading continues, so one file with
    broken encoding cannot kill the whole lookup.
    """
    try:
        raw = Path(path).read_bytes()
    except (OSError, TypeError, ValueError):
        return None
    return canonical_text(raw.decode("utf-8", errors="replace"))


def split_lines(text: str) -> list[str]:
    """Split canonical text into lines.

    **A trailing newline does NOT add one more line.** Leaving this undefined makes the
    same file flip between 1217 and 1218 lines.
    """
    parts = (text or "").split("\n")
    if parts and parts[-1] == "":
        parts = parts[:-1]
    return parts


def line_offsets(lines: list[str]) -> list[int]:
    """``offsets[i]`` = 0-based char offset of the first character on line ``i+1``."""
    offsets: list[int] = []
    cursor = 0
    for line in lines:
        offsets.append(cursor)
        cursor += len(line) + 1  # +1 for the newline
    return offsets


def frontmatter_span(text: str) -> tuple[int, int]:
    """``(body_line_start, frontmatter_chars)``.

    ``(1, 0)`` when there is no frontmatter. If the closing line never appears the file is
    treated as having none — better than hiding the whole document as frontmatter.
    """
    m = _FRONTMATTER.match(text or "")
    if m is None:
        return 1, 0
    consumed = text[: m.end()]
    newlines = consumed.count("\n")
    # The closing line's newline belongs to the frontmatter, so body_line_start is the line
    # *after* the closing line. Even when the file ends without a newline and `\n?` matched
    # nothing, the body still starts on the next line, so it is pushed one further.
    if consumed.endswith("\n"):
        return newlines + 1, m.end()
    return newlines + 2, m.end()


def content_sha256(text: str) -> str:
    """Fingerprint of the **entire** canonical text, frontmatter included.

    ``documents._normalise_markdown_for_fingerprint`` is deliberately NOT used: it exists
    to detect duplicate submissions and strips some frontmatter keys and trailing space.
    What is needed here is "is the file I am reading now the same file as before?", so one
    differing trailing space must produce a different fingerprint.
    """
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()
