"""How an AI reads a pasted text: search and range reads, each answer small enough that no transport cuts it.

One answer is at most ``RESPONSE_MAX_BYTES`` as JSON: command output of the CLI providers is cut near 30,000 bytes
and an API tool result at 16,000 characters. An answer that is not the whole text says so and where to go on, and
following ``next_offset`` from the first read returns every character once.
"""
from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_right
from typing import Optional

from flowgate.workspace.conversation.media.text import MessageTextError, line_starts, load

RESPONSE_MAX_BYTES = 15_000
SEARCH_MAX_MATCHES = 20
SEARCH_CONTEXT_CHARS = 100
QUERY_MAX_CHARS = 200


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _refuse(message: str) -> MessageTextError:
    return MessageTextError(422, "message_text_invalid_range", message)


def _range(text: str, starts: list[int], start_line, end_line, offset, limit) -> tuple[int, int]:
    """``(begin, stop)`` of what was asked for."""
    if offset is not None or limit is not None:
        if start_line is not None or end_line is not None:
            raise _refuse("use start_line/end_line or offset/limit, not both")
        begin = offset or 0
        if not 0 <= begin < len(text):
            raise _refuse(f"offset must be from 0 to {len(text) - 1}")
        if limit is not None and limit < 1:
            raise _refuse("limit must be at least 1")
        return begin, len(text) if limit is None else min(len(text), begin + limit)
    first = 1 if start_line is None else start_line
    last = len(starts) if end_line is None else min(end_line, len(starts))
    if not 1 <= first <= len(starts):
        raise _refuse(f"start_line must be from 1 to {len(starts)}")
    if last < first:
        raise _refuse("end_line must not be before start_line")
    return starts[first - 1], starts[last] if last < len(starts) else len(text)


def read(row: dict, *, start_line: Optional[int] = None, end_line: Optional[int] = None,
         offset: Optional[int] = None, limit: Optional[int] = None) -> dict:
    """The asked lines (1-based, inclusive) or characters (0-based), or as much of them as one answer holds."""
    text = load(row)
    starts = line_starts(text)
    begin, stop = _range(text, starts, start_line, end_line, offset, limit)

    def answer(end: int) -> dict:
        more = end < len(text)
        next_line = bisect_right(starts, end)
        return {
            "ok": True, "text_id": row["text_id"], "name": row["name"],
            "start_line": bisect_right(starts, begin), "end_line": bisect_right(starts, end - 1),
            "offset": begin, "end_offset": end, "total_lines": len(starts), "total_chars": len(text),
            "partial": begin > 0 or more, "truncated": end < stop,
            "next_offset": end if more else None,
            "next_line": next_line if more and starts[next_line - 1] == end else None,
            "content": text[begin:end],
        }

    end = min(stop, begin + RESPONSE_MAX_BYTES)   # a character takes at least one byte
    if _size(answer(end)) > RESPONSE_MAX_BYTES:
        low, high = begin + 1, end
        while low < high:
            middle = (low + high + 1) // 2
            if _size(answer(middle)) <= RESPONSE_MAX_BYTES:
                low = middle
            else:
                high = middle - 1
        end = low
    if end < stop:
        # Stop at the end of a line when a whole line fits; a longer line goes on by offset.
        line_end = starts[bisect_right(starts, end) - 1]
        end = line_end if line_end > begin else end
    return answer(end)


def search(row: dict, query: str, cursor: Optional[int] = None) -> dict:
    """The places that hold ``query`` (as written, any letter case), from ``cursor`` on, with the text around them."""
    if not (query or "").strip():
        raise MessageTextError(422, "message_text_invalid_query", "q must not be empty")
    if len(query) > QUERY_MAX_CHARS:
        raise MessageTextError(422, "message_text_invalid_query", f"q must be at most {QUERY_MAX_CHARS} characters")
    since = cursor or 0
    if since < 0:
        raise _refuse("cursor must not be negative")
    text = load(row)
    starts = line_starts(text)
    # The text is stored as pasted, so a composed query must also meet decomposed letters and the other way round.
    forms = {query, unicodedata.normalize("NFC", query), unicodedata.normalize("NFD", query)}
    pattern = re.compile("|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True)), re.IGNORECASE)
    result = {"ok": True, "text_id": row["text_id"], "name": row["name"], "query": query,
              "total_matches": len(text), "total_lines": len(starts), "total_chars": len(text),
              "partial": False, "next_cursor": len(text), "matches": []}
    room = RESPONSE_MAX_BYTES - _size(result)
    total, next_cursor = 0, None
    for match in pattern.finditer(text):
        total += 1
        if match.start() < since or next_cursor is not None:
            continue
        found = {"line": bisect_right(starts, match.start()), "offset": match.start(),
                 "text": text[max(0, match.start() - SEARCH_CONTEXT_CHARS):match.end() + SEARCH_CONTEXT_CHARS]}
        room -= _size(found) + 2
        if room < 0 or len(result["matches"]) == SEARCH_MAX_MATCHES:
            next_cursor = match.start()
            continue
        result["matches"].append(found)
    result.update(total_matches=total, partial=len(result["matches"]) < total, next_cursor=next_cursor)
    return result
