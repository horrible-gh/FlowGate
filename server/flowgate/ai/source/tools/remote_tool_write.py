"""Remote tool step 5, write side: patch, write and the content guard helpers.

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from flowgate.ai.source.tools import write_guard as remote_write_guard
from flowgate.infra.storage.safe_path import resolve_in_root
from flowgate.ai.source.tools.remote_tool_common import (
    _MAX_WRITE_BYTES,
    _OpError,
    document_write_ports,
)
from flowgate.ai.source.tools.remote_tool_read import (
    _contains_only_lf_newline,
    _detect_dominant_eol,
)

# Same logger name the pipeline module has always logged under (the content guard override audit line).
_logger = logging.getLogger("flowgate.ai.source.tools.remote_tool")


def _atomic_write_bytes(target: Path, data: bytes, mode: Optional[int] = None) -> None:
    """Write via a sibling temp file + os.replace, so a crash mid-write can never
    leave the original half-written.

    The replacement is a brand-new file, so the original's permission bits are
    carried over explicitly — otherwise patching an executable script would
    silently drop its +x.
    """
    with document_write_ports.write_paths([target, target.with_name(target.name + ".flowgate-patch.tmp")]):
        tmp = target.with_name(target.name + ".flowgate-patch.tmp")
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            if mode is not None:
                try:
                    os.chmod(tmp, mode)
                except OSError:
                    pass   # best-effort (no-op on Windows) — never fail the patch for this
            os.replace(tmp, target)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise


def _exec_patch(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """exact-match partial edit.

    Line-numbered patching silently edits the wrong place once an earlier change
    shifts the file, and still answers 200. So: exact match only, 0 hits → 404,
    2+ hits without replace_all → 409, and nothing is written in either case.
    Untouched bytes are never rewritten, which is what keeps a CRLF file from
    turning into a whole-file diff the way full-overwrite `write` did.
    """
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)
    if not target.exists():
        raise _OpError(404, details={"reason": "file_not_found", "path": body["path"]})
    if target.is_dir():
        raise _OpError(404, details={"reason": "not_a_file", "path": body["path"]})
    if not target.is_file():
        raise _OpError(404, details={"reason": "file_not_found", "path": body["path"]})

    encoding = body.get("encoding") or "utf-8"
    replace_all = bool(body.get("replace_all"))
    old_string = body["old_string"]
    new_string = body["new_string"]   # ④ already guaranteed old != new

    original_mode = target.stat().st_mode
    with open(target, "rb") as fh:
        raw_bytes = fh.read()
    try:
        # strict, never errors="replace": a lenient decode would write U+FFFD back
        # over the untouched part of the file and corrupt the original.
        text = raw_bytes.decode(encoding)
    except (UnicodeDecodeError, ValueError):
        raise _OpError(422, details={"reason": "not_text", "path": body["path"]})

    # v02gui 0015 T5 (a): the caller's base must still be what is on disk.
    if body.get("base_sha256") is not None:
        _raise_on_base_mismatch(body, remote_write_guard.sha256_hex(raw_bytes))

    eol = _detect_dominant_eol(raw_bytes)
    match_count = text.count(old_string)
    eol_normalized = False

    # 2nd pass: a CRLF file with an old_string copied as LF. Skipped
    # for 'mixed' files, where guessing which newline was meant is not safe.
    if match_count == 0 and eol == "crlf" and _contains_only_lf_newline(old_string):
        alt_old = old_string.replace("\n", "\r\n")
        alt_count = text.count(alt_old)
        if alt_count > 0:
            old_string = alt_old
            new_string = new_string.replace("\n", "\r\n")
            match_count = alt_count
            eol_normalized = True

    if match_count == 0:
        raise _OpError(
            404,
            details={"reason": "no_match", "match_count": 0, "path": body["path"]},
        )
    if match_count >= 2 and not replace_all:
        raise _OpError(
            409,
            details={
                "reason": "multiple_matches",
                "match_count": match_count,
                "path": body["path"],
            },
        )

    if replace_all:
        new_text = text.replace(old_string, new_string)
        replacements = match_count
    else:
        new_text = text.replace(old_string, new_string, 1)
        replacements = 1

    try:
        new_bytes = new_text.encode(encoding, errors="strict")
    except UnicodeError:
        # new_string cannot be represented in the file's encoding — same 422 the
        # write op returns for the identical situation.
        raise _OpError(422)
    if len(new_bytes) > _MAX_WRITE_BYTES:
        raise _OpError(413)

    # v02gui 0015 T5 (c)(e): judge the whole-line change, not just new_string, so a
    # masked value spliced into the middle of a line is seen with its line head.
    override = _judge_content(body, "patch", text, new_text)

    # All-or-nothing: match, replace and encode all succeeded, so this is the one
    # and only touch of the disk.
    _atomic_write_bytes(target, new_bytes, original_mode)

    extra = {
        "path": body["path"],
        "replacements": replacements,
        "size_before": len(raw_bytes),
        "size_after": len(new_bytes),
        "bytes_written": len(new_bytes),
        "encoding": encoding,
        "eol": eol,
        "eol_normalized": eol_normalized,
    }
    _add_write_report(extra, body["path"], new_bytes, encoding, override)
    return extra, len(new_bytes)


def _exec_write(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)
    mode = body.get("mode") or "overwrite"
    encoding = body.get("encoding") or "utf-8"
    try:
        data = body["content"].encode(encoding, errors="strict")
    except UnicodeError:
        # content cannot be represented in the requested narrow encoding (e.g. ascii) → request validity error (④).
        # Surface as 422 to preserve the the plan envelope + ⑥ history contract (prevents a bare 500 leak).
        raise _OpError(422)
    if len(data) > _MAX_WRITE_BYTES:
        raise _OpError(413)

    existed = target.exists()
    if mode == "create" and existed:
        raise _OpError(409)

    with document_write_ports.write_paths([target]):
        # v02gui 0015 T5: read the original under the same lock the write takes, so
        # the base check and the content judgement see exactly what gets replaced.
        original = target.read_bytes() if existed and target.is_file() else None
        if body.get("base_sha256") is not None:
            _raise_on_base_mismatch(
                body, remote_write_guard.sha256_hex(original) if original is not None else None
            )
        if mode == "append":
            # Appended text has no removed line to pair with: only (e) applies.
            override = _judge_content(body, "write", None, body["content"])
        else:
            old_text = (
                remote_write_guard.decode_for_compare(original, encoding)
                if original is not None else None
            )
            override = _judge_content(body, "write", old_text, body["content"])

        target.parent.mkdir(parents=True, exist_ok=True)
        file_mode = "ab" if mode == "append" else "wb"
        with open(target, file_mode) as fh:
            fh.write(data)

        created = not existed
        stored = (original or b"") + data if mode == "append" else data
        extra = {
            "path": body["path"],
            "bytes_written": len(data),
            "created": created,
        }
        _add_write_report(extra, body["path"], stored, encoding, override)
        return extra, len(data)


def _write_changes_nothing(body: dict, root: Path) -> bool:
    """A ``write`` that leaves the file as it is: the bytes it already holds, or nothing appended to it."""
    target = resolve_in_root(root, body["path"])
    try:
        if target is None or not target.is_file():
            return False
        data = body["content"].encode(body.get("encoding") or "utf-8")
        if body.get("mode") == "append":
            return not data
        return target.stat().st_size == len(data) and target.read_bytes() == data
    except (OSError, UnicodeError):
        return False


def _raise_on_base_mismatch(body: dict, current_sha256: Optional[str]) -> None:
    details = remote_write_guard.base_mismatch(body, current_sha256)
    if details is not None:
        raise _OpError(409, details={**details, "path": body["path"]})


def _judge_content(body: dict, op: str, old_text: Optional[str], new_text: str) -> Optional[dict]:
    """(c)+(e): refuse with 422, or return the override report (audit-logged here)."""
    refusal, override = remote_write_guard.judge(body, old_text, new_text)
    if refusal is not None:
        raise _OpError(422, details={**refusal, "path": body["path"]})
    if override is not None:
        # Audit trail of an accepted override. Line numbers only: the removed line
        # may be the very secret a masking layer hid.
        _logger.warning(
            "remote %s content guard overridden: path=%s findings=%s reason=%r",
            op, body["path"], override["overridden"], override["reason"],
        )
    return override


def _add_write_report(extra: dict, path: str, stored: bytes, encoding: str,
                      override: Optional[dict]) -> None:
    """sha256 of the stored file (chain it as the next base_sha256), the (f) syntax
    check and any accepted override -- all report-only."""
    extra["sha256"] = (
        remote_write_guard.sha256_hex(stored)
        if len(stored) <= remote_write_guard.HASH_LIMIT_BYTES else None
    )
    check = remote_write_guard.post_write_check(path, stored, encoding)
    if check is not None:
        extra["post_write_check"] = check
    if override is not None:
        extra["content_guard"] = override
