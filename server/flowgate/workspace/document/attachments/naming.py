"""Filename sanitizing, extension policy, same-name dedupe, Content-Disposition.

What this replaces: ``documents.py`` used to sanitize with a single ``Path(name).name``.
On Linux that lets ``..\\..\\etc\\passwd`` through as ONE filename component — which is avoided by normalizing backslashes to ``/`` first.
Normalization must precede drive-prefix handling or a ``C:`` prefix turns
into ``C_`` and the reasoning gets muddy.
"""
from __future__ import annotations

import mimetypes
import os
import time
import unicodedata
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from flowgate.workspace.document.attachments.constants import (
    ATTACH_DEDUPE_MAX_ATTEMPTS,
    ATTACH_DEFAULT_CONTENT_TYPE,
    ATTACH_EXECUTABLE_EXTENSIONS,
    ATTACH_MAX_FILENAME_BYTES,
    ATTACH_MAX_REQUEST_BYTES,
    WINDOWS_RESERVED_NAMES,
)
from flowgate.workspace.document.attachments.errors import AttachmentError

_CONTROL_CHARS = {chr(c) for c in range(0x00, 0x20)} | {chr(0x7F)}
# Bidi overrides: a right-to-left mark can make `photo_gnp.exe` render as `photo_exe.png`.
_BIDI_CONTROLS = {chr(c) for c in range(0x202A, 0x202F)} | {chr(c) for c in range(0x2066, 0x206A)}
_WINDOWS_ILLEGAL = ('<', '>', ':', '"', '|', '?', '*')


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Cut *text* to at most *max_bytes* UTF-8 bytes, on a character boundary.

    note 4: cutting on a raw byte index splits a Hangul syllable in half and the
    name on disk stops matching the name in the registry.
    """
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _strip_controls(name: str) -> str:
    return "".join(ch for ch in name if ch not in _CONTROL_CHARS and ch not in _BIDI_CONTROLS)


def _apply_s3_to_s7(name: str) -> str:
    """The part shared by ``sanitize_attachment_name`` and ``sanitize_path_component``."""
    # Normalize backslash first, then keep only the last path component.
    name = name.replace("\\", "/")
    name = name.rsplit("/", 1)[-1]
    # Strip control / bidi characters out, Windows-illegal characters to '_'.
    name = _strip_controls(name)
    for ch in _WINDOWS_ILLEGAL:
        name = name.replace(ch, "_")
    # Windows silently drops trailing dots and spaces, so drop them ourselves.
    #      Must run before the device-name check or `CON.` never matches the reserved-name list.
    name = name.rstrip(" .").lstrip(" ")
    # Device names.
    if Path(name).stem.upper() in WINDOWS_RESERVED_NAMES:
        name = "_" + name
    # Nothing usable survived.
    if not name or name in (".", ".."):
        name = "upload"
    return name


def sanitize_path_component(raw: str) -> str:
    """Used for the attachment room name (the document code)."""
    return _apply_s3_to_s7(raw or "")


def sanitize_attachment_name(raw: Optional[str]) -> str:
    """Sanitize the name a part is actually stored under."""
    # Default empty names.
    name = raw or ""
    if not name.strip():
        name = "upload"
    # macOS sends NFD Hangul; fold to NFC so the registry and the disk agree.
    name = unicodedata.normalize("NFC", name)
    # Sanitize the path component.
    name = _apply_s3_to_s7(name)
    # Truncate LAST, on a character boundary, because earlier steps shorten the name.
    if len(name.encode("utf-8")) > ATTACH_MAX_FILENAME_BYTES:
        ext = Path(name).suffix
        if len(ext.encode("utf-8")) > 32:
            ext = _truncate_utf8(ext, 32)
        budget = ATTACH_MAX_FILENAME_BYTES - len(ext.encode("utf-8"))
        stem = _truncate_utf8(Path(name).stem, budget)
        name = stem + ext
        if not Path(name).stem.strip():
            name = "upload" + ext
    # Return the sanitized name.
    return name


def original_display_name(raw: Optional[str]) -> str:
    """Normalize the original display filename.

    The user's own name is shown back to them verbatim; only characters that would corrupt
    a log line or spoof an extension are removed.
    """
    name = raw or "upload"
    return _strip_controls(unicodedata.normalize("NFC", name)) or "upload"


# ── size and extension checks ──────────────────────────────────────────────

def check_request_size(content_length: Optional[str]) -> None:
    """The cheap pre-check on the declared body size.

    A missing or lying header is expected; Streaming validation counts the real bytes as they arrive.
    """
    if not content_length:
        return
    try:
        declared = int(content_length)
    except (TypeError, ValueError):
        return
    if declared > ATTACH_MAX_REQUEST_BYTES:
        raise AttachmentError(
            413,
            "ATTACHMENT_TOO_LARGE",
            "Attachment request exceeds the total size limit.",
            limit_bytes=ATTACH_MAX_REQUEST_BYTES,
        )


def resolve_content_type(safe_name: str) -> str:
    """Determine the media type this attachment is stored under. Refuses nothing.

    The extension determines only how a file is served, not whether it is accepted.

    The part's own ``Content-Type`` header is deliberately ignored either way: keeping it
    would let the uploader pick the media type the download response later serves.
    """
    ext = Path(safe_name).suffix.lstrip(".").lower()
    if not ext:
        return ATTACH_DEFAULT_CONTENT_TYPE
    if ext in ATTACH_EXECUTABLE_EXTENSIONS:
        # ``.js`` guesses as ``text/javascript``, ``.jar`` as ``application/java-archive``.
        # Writing that into the registry would mean every later reader of the row has to
        # remember to undo it; one row that nobody undid is one inline-rendered script.
        return ATTACH_DEFAULT_CONTENT_TYPE
    guessed, _ = mimetypes.guess_type(safe_name)
    return guessed or ATTACH_DEFAULT_CONTENT_TYPE


def is_executable_extension(filename: str) -> bool:
    """Check whether the extension identifies an executable kind.

    Answers a serving question, not an admission one: download forces these back to
    octet-stream even when the stored row says otherwise (a legacy-migrated row can, since
    it never went through :func:`resolve_content_type`).
    """
    return Path(filename).suffix.lstrip(".").lower() in ATTACH_EXECUTABLE_EXTENSIONS


# ── same-name dedupe ───────────────────────────────────────────────────────

_O_BINARY = getattr(os, "O_BINARY", 0)


def _exists_case_insensitive(room: Path, candidate: str) -> bool:
    """Compare case-folded names.

    ``A.txt`` and ``a.txt`` are the same file on Windows and two files on Linux. Without
    this the identical request produces different results per host.
    """
    folded = candidate.casefold()
    try:
        return any(entry.name.casefold() == folded for entry in room.iterdir())
    except OSError:
        return False


def resolve_unique_name(
    room: Path,
    doc_id: str,
    safe_name: str,
    reserved_in_request: set,
    registry_has,
) -> tuple[str, int]:
    """Pick a free name and atomically reserve it. Returns (name, open fd).

    The old rule appended ``_{epoch}`` exactly once, so two parts with the same name in one
    request both computed the same candidate in the same second and the second silently
    overwrote the first. In-request reservation and ``O_CREAT|O_EXCL`` close that.
    The exclusive create is the only one that also closes the race between two concurrent requests, because an
    ``exists()`` followed by a ``write()`` always has a gap.
    """
    stem = Path(safe_name).stem
    suffix = Path(safe_name).suffix
    epoch = int(time.time())

    for attempt in range(ATTACH_DEDUPE_MAX_ATTEMPTS + 1):
        if attempt == 0:
            candidate = safe_name
        elif attempt == 1:
            candidate = f"{stem}_{epoch}{suffix}"
        else:
            candidate = f"{stem}_{epoch}_{attempt}{suffix}"

        if candidate in reserved_in_request:          # reserved by this upload
            continue
        if _exists_case_insensitive(room, candidate):  # case-insensitive disk collision
            continue
        if registry_has(doc_id, candidate):            # registry collision
            continue
        try:                                           # atomic reservation
            fd = os.open(
                str(room / candidate),
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY,
            )
        except FileExistsError:
            continue
        except OSError as exc:
            raise AttachmentError(
                500,
                "ATTACHMENT_STORE_FAILED",
                "Could not create the attachment file.",
                filename=safe_name,
            ) from exc
        reserved_in_request.add(candidate)
        return candidate, fd

    # Stop inventing names.
    raise AttachmentError(
        409,
        "ATTACHMENT_EXISTS",
        "An attachment with this name already exists.",
        doc_id=doc_id,
        filename=safe_name,
    )


# ── Content-Disposition ────────────────────────────────────────────────────

def rfc5987_encode(name: str) -> str:
    """RFC 5987 UTF-8 percent-encoding — same rule as ``tree_routes._rfc5987_encode``."""
    return "UTF-8''" + quote(name, safe="")


def rfc5987_disposition(name: str) -> str:
    """``filename*`` always, plus the ASCII ``filename`` fallback when the name is ASCII.

    The review measured that ``tree_routes`` has the encoder as a standalone function but
    leaves the fallback inline in ``download_file:400-407``. This is that pair lifted into
    one shared helper, per the review settled directives 4 and 5 — nothing imports the route.
    """
    encoded = rfc5987_encode(name)
    try:
        ascii_name = name.encode("ascii").decode("ascii")
    except UnicodeEncodeError:
        return f"attachment; filename*={encoded}"
    # A quote or backslash inside the ASCII fallback would end the quoted-string early.
    ascii_name = ascii_name.replace("\\", "_").replace('"', "_")
    return f'attachment; filename="{ascii_name}"; filename*={encoded}'


def has_forbidden_name_chars(name: str) -> bool:
    """The URL segment must be a bare filename, never a path."""
    if not name or name in (".", ".."):
        return True
    if "/" in name or "\\" in name:
        return True
    return any(ch in _CONTROL_CHARS for ch in name)

