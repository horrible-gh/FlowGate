"""Remote tool step 5, read side: byte/EOL helpers, read and stat.

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

import codecs
from datetime import datetime
from pathlib import Path
from typing import Optional

from flowgate.ai.source.tools import write_guard as remote_write_guard
from flowgate.infra.storage.safe_path import resolve_in_root
from flowgate.ai.source.tools.remote_tool_common import (
    _JST,
    _MAX_READ_BYTES,
    _OpError,
    _STAT_SAMPLE_BYTES,
)


# ── Byte/EOL helpers shared by read · patch · stat ───────────

def _detect_dominant_eol(sample: bytes) -> str:
    """'lf' / 'crlf' / 'mixed' / 'none' for a byte sample.

    patch (the CRLF retry decision, the plan) and stat (its `eol` field) must
    share ONE definition — two private variants produce the contradiction "patch
    retried because the file is crlf, but stat reports mixed".
    """
    crlf = sample.count(b"\r\n")
    lone_lf = sample.count(b"\n") - crlf
    if crlf and lone_lf:
        return "mixed"
    if crlf:
        return "crlf"
    if lone_lf:
        return "lf"
    return "none"


def _contains_only_lf_newline(text: str) -> bool:
    return "\n" in text and "\r\n" not in text


def _is_utf8_encoding(encoding: str) -> bool:
    """True for the UTF-8 family, where the continuation-byte rule below holds.

    Other multi-byte encodings (UTF-16 …) are left unadjusted — the earlier implementation DEFERRED.
    """
    try:
        return codecs.lookup(encoding).name in ("utf-8", "utf-8-sig")
    except LookupError:
        return False


def _utf8_sequence_len(byte: int) -> int:
    """Bytes in the UTF-8 sequence this lead byte starts, or 0 if not a lead byte."""
    if byte < 0x80:
        return 1
    if 0xC0 <= byte < 0xE0:
        return 2
    if 0xE0 <= byte < 0xF0:
        return 3
    if 0xF0 <= byte < 0xF8:
        return 4
    return 0  # continuation byte (0x80–0xBF) or invalid lead


def _leading_continuation_len(raw: bytes) -> int:
    i = 0
    while i < len(raw) and 0x80 <= raw[i] < 0xC0:
        i += 1
    return i


def _trim_incomplete_trailing_sequence(raw: bytes) -> bytes:
    """Drop a multi-byte sequence the window cut in half, so the caller can
    re-read it whole from `offset + returned_bytes`."""
    for k in (1, 2, 3):
        if len(raw) < k:
            break
        seq_len = _utf8_sequence_len(raw[len(raw) - k])
        if seq_len > k:
            return raw[: len(raw) - k]
    return raw


def _slice_by_lines(text: str, start_line: int, end_line: int) -> tuple[str, int, int, int, bool]:
    """1-based inclusive line window over already-decoded text.

    Slicing AFTER decoding (rather than the byte-window's slice-then-decode) means
    a line selector never has to fix up a UTF-8 sequence the window cut in half —
    the decode already happened on the whole file.

    Returns (content, returned_start_line, returned_end_line, total_lines, eof).
    An empty result (start_line past EOF, or an empty file) reports an empty
    range (returned_end_line == returned_start_line - 1) with eof=True, the same
    "past EOF is empty, not an error" rule the byte window uses.
    """
    lines = text.splitlines(keepends=True)
    total_lines = len(lines)
    if total_lines == 0 or start_line > total_lines:
        return "", start_line, start_line - 1, total_lines, True
    returned_end = min(end_line, total_lines)
    content = "".join(lines[start_line - 1:returned_end])
    return content, start_line, returned_end, total_lines, returned_end >= total_lines


def _exec_read(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """byte window (`offset`/`length`) on top of the original read.

    `offset`/`length` absent → byte-identical to the previous behaviour, plus the
    three new report-only fields (`offset`/`returned_bytes`/`eof`).

    `start_line`/`end_line` is a second, mutually-exclusive selector
    (enforced by `_validate_line_selector`) — a request carrying it never falls
    through to the byte-window/legacy branches below, which is what used to hand
    the AI worker a whole 196KB file for a 50-line request.
    """
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)  # symlink/realpath escape (③ category)
    if not target.is_file():
        raise _OpError(404)
    size = target.stat().st_size
    encoding = body.get("encoding") or "utf-8"
    start_line = body.get("start_line")
    if start_line is not None:
        end_line = body["end_line"]
        if size > _MAX_READ_BYTES:
            raise _OpError(413)
        raw_all = target.read_bytes()
        text = raw_all.decode(encoding, errors="replace")
        content, returned_start, returned_end, total_lines, eof = _slice_by_lines(text, start_line, end_line)
        returned_bytes = len(content.encode(encoding))
        return (
            {
                "path": body["path"],
                "content": content,
                "encoding": encoding,
                "size": size,
                "start_line": start_line,
                "end_line": end_line,
                "returned_start_line": returned_start,
                "returned_end_line": returned_end,
                "total_lines": total_lines,
                "returned_bytes": returned_bytes,
                "eof": eof,
                "truncated": not eof,
                # v02gui 0015 T5 (NR a/e): what the disk holds, and whether
                # decoding replaced bytes with U+FFFD anywhere in the file.
                "source_sha256": (
                    remote_write_guard.sha256_hex(raw_all)
                    if size <= remote_write_guard.HASH_LIMIT_BYTES else None
                ),
                "transformed": remote_write_guard.is_transformed(raw_all, encoding),
            },
            returned_bytes,
        )
    max_bytes = body.get("max_bytes")
    length = body.get("length")
    offset = body.get("offset") or 0

    window_start = min(offset, size)   # past EOF → empty window, not an error (§8)
    if offset == 0 and length is None and max_bytes is None:
        # Legacy call: the 413 guard still judges the WHOLE file, exactly as before.
        if size > _MAX_READ_BYTES:
            raise _OpError(413)
        window_size = size
    else:
        bounds = [v for v in (length, max_bytes) if v is not None]
        window_size = min(bounds) if bounds else size - window_start
        # the guard now measures the effective WINDOW, so a 200MB file
        # can be walked in slices. Intended behaviour change — a max_bytes above
        # 100MB used to skip the guard entirely and now raises 413.
        if window_size > _MAX_READ_BYTES:
            raise _OpError(413)

    to_read = max(min(window_start + window_size, size) - window_start, 0)
    with open(target, "rb") as fh:
        if window_start:
            fh.seek(window_start)
        raw = fh.read(to_read)

    # Report the offset as requested (echoes an out-of-range offset back);
    # only the character-boundary correction moves it.
    adj_start = offset
    if _is_utf8_encoding(encoding):
        if window_start > 0:
            skipped = _leading_continuation_len(raw)
            adj_start += skipped
            raw = raw[skipped:]
        # Only trim when more of the file follows. At EOF the trailing bytes are
        # all there is, and dropping them would leave eof=False forever — the
        # caller's walk would never terminate.
        if adj_start + len(raw) < size:
            raw = _trim_incomplete_trailing_sequence(raw)

    content = raw.decode(encoding, errors="replace")
    returned_bytes = len(raw)
    consumed = adj_start + returned_bytes
    return (
        {
            "path": body["path"],
            "content": content,
            "encoding": encoding,
            "size": size,
            "offset": adj_start,
            "returned_bytes": returned_bytes,
            "eof": consumed >= size,
            "truncated": consumed < size,
            # v02gui 0015 T5: whole-file sha256 (None above HASH_LIMIT_BYTES) and whether
            # THIS window's decode replaced bytes with U+FFFD.
            "source_sha256": remote_write_guard.file_sha256(target, size),
            "transformed": remote_write_guard.is_transformed(raw, encoding),
        },
        returned_bytes,
    )


def _exec_stat(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """existence/kind/size/mtime/EOL without the content.

    Absence answers 200 with exists=false, the one deliberate exception to the
    pipeline's "target missing → 404": the whole point of stat is to report "not
    there", and 404 would force every caller into exception handling and blur the
    line against a permission or path error. An *unsafe* path is still 422 —
    "unsafe path" is not "path that does not exist" (§9.2).
    """
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)

    absent = {
        "path": body["path"], "exists": False, "type": None,
        "size": None, "mtime": None, "eol": None, "binary": None,
    }
    if not target.exists():
        return absent, None

    try:
        st = target.stat()
    except OSError:
        return absent, None
    mtime_iso = datetime.fromtimestamp(st.st_mtime, _JST).isoformat(timespec="seconds")

    if target.is_dir():
        return (
            {
                "path": body["path"], "exists": True, "type": "dir",
                "size": None, "mtime": mtime_iso, "eol": None, "binary": None,
            },
            None,
        )
    if not target.is_file():
        return (
            {
                "path": body["path"], "exists": True, "type": "other",
                "size": None, "mtime": mtime_iso, "eol": None, "binary": None,
            },
            None,
        )

    with open(target, "rb") as fh:
        sample = fh.read(_STAT_SAMPLE_BYTES)
    binary = b"\x00" in sample
    return (
        {
            "path": body["path"],
            "exists": True,
            "type": "file",
            "size": st.st_size,
            "mtime": mtime_iso,
            "eol": None if binary else _detect_dominant_eol(sample),
            "binary": binary,
        },
        None,   # bytes_processed always NULL — stat does not return content
    )
