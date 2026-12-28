"""The line a chat AI leaves at the end of an answer it stopped at because of a rule: ``<!--fg-edge-allow: work-->``.

Only a whole line outside a code block counts. The screen never draws it and an AI that reads the conversation never
gets it; what is allowed goes to the screen as ``edge_context`` (``turn_view``).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterator, Optional

TEXT_MAX = 120
_LINE = re.compile(r"[ \t]*<!--[ \t]*fg-edge-allow[ \t]*:(?P<text>.*?)-->[ \t]*")
_FENCE = re.compile(r"[ \t]{0,3}(?P<mark>`{3,}|~{3,})(?P<rest>.*)")


def allow_text(body: Optional[str]) -> Optional[str]:
    """What the AI asks to be allowed (its last marker), as one plain line; None without a marker or with an empty one."""
    found = None
    for line, text in _lines(body):
        if text is not None:
            found = text
    return _plain(found) if found is not None else None


def without_marker(body: Optional[str]) -> str:
    """``body`` as an AI reads it: every marker line is left out. A body without one comes back as it is."""
    lines = list(_lines(body))
    if all(text is None for _line, text in lines):
        return body or ""
    return "\n".join(line for line, text in lines if text is None).rstrip("\n")


def _lines(body: Optional[str]) -> Iterator[tuple[str, Optional[str]]]:
    """Each line with the text of its marker (None: not a marker line)."""
    fence = None
    for line in (body or "").split("\n"):
        mark = _FENCE.fullmatch(line.rstrip("\r"))
        if fence is not None:
            if mark and mark["mark"].startswith(fence) and not mark["rest"].strip():
                fence = None
        elif mark and not (mark["mark"][0] == "`" and "`" in mark["rest"]):
            fence = mark["mark"]
        else:
            marker = _LINE.fullmatch(line.rstrip("\r"))
            if marker:
                yield line, marker["text"]
                continue
        yield line, None


def _plain(text: str) -> Optional[str]:
    """One line without control, direction and other invisible format characters, at most ``TEXT_MAX`` long."""
    kept = "".join(" " if character == "\t" else character for character in text
                   if character == "\t" or unicodedata.category(character) not in ("Cc", "Cf", "Cs", "Zl", "Zp"))
    return kept.strip()[:TEXT_MAX].rstrip() or None
