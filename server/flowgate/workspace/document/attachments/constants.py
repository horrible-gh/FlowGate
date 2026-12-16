"""Shared attachment limits and serving policy.

The per-file upload and AI read ceiling is the system setting
``attach_upload_max_mb`` (whole MB, 1..100, default 20), read by upload_limit.
The request, count, naming and streaming limits below are fixed.
"""
from __future__ import annotations

# ── size / count limits ────────────────────────────────────────────────────
# One uploaded file: NOT a constant — system setting attach_upload_max_mb (upload_limit.py,
# default 20 MB). The AI read() ceiling follows the same setting.
ATTACH_MAX_REQUEST_BYTES = 104857600        # 100 MiB — one upload request body
ATTACH_MAX_FILES_PER_REQUEST = 20           # `file` parts accepted per request
ATTACH_MAX_COUNT_PER_DOC = 200              # registered attachments per document
ATTACH_PREVIEW_MAX_BYTES = 1048576          # 1 MiB — upload-request preview text cut (fixed, not a setting)
ATTACH_MAX_FILENAME_BYTES = 200             # UTF-8 bytes of the sanitized filename
ATTACH_MAX_TARGET_PATH_CHARS = 1024         # copy target_path total length
ATTACH_MAX_PATH_SEGMENT_BYTES = 255         # UTF-8 bytes of one path segment

# ── processing parameters ──────────────────────────────────────────────────
ATTACH_STREAM_CHUNK_BYTES = 1048576         # upload receive / hash chunk
ATTACH_COPY_CHUNK_BYTES = 65536             # copy chunk (same as tree_routes ZIP streaming)
ATTACH_DEDUPE_MAX_ATTEMPTS = 100            # same-name avoidance candidates
ATTACH_DELETE_RETRY = 1                     # registry-row removal retries on delete
ATTACH_TEXT_SNIFF_BYTES = 8192              # bytes inspected for BOM / NUL in read(auto)
ATTACH_DEFAULT_CONTENT_TYPE = "application/octet-stream"

# Media types a browser would execute if it rendered them inline. Downloads force these
# back to octet-stream.
ATTACH_DOWNLOAD_FORCED_OCTET_TYPES = frozenset({
    "text/html",
    "application/xhtml+xml",
    "image/svg+xml",
    "text/xml",
})

# ── extension policy — accepted at the door, neutralized on the way out ────
# Executable extensions are accepted as work material, but must never be served
# in a form the receiving browser would execute.
#
# Enforce the serving policy both on upload and download, including files that
# predate the policy or arrived through the legacy migration:
#   * upload records `application/octet-stream` for these kinds instead of the guessed
#     media type (`naming.resolve_content_type`), so the registry never carries a runnable
#     media type in the first place;
#   * download serves them as octet-stream with `Content-Disposition: attachment` and
#     `X-Content-Type-Options: nosniff` (`service.resolve_download`).
# So the table still decides something — how a file is *served*, not whether it is
# *accepted*. Note it does not apply to a copy target path either.
ATTACH_EXECUTABLE_EXTENSIONS = frozenset({
    "exe", "com", "scr", "pif", "bat", "cmd", "msi", "msp", "cpl", "dll", "sys", "drv",
    "vbs", "vbe", "js", "jse", "wsf", "wsh", "ps1", "psm1", "ps1xml", "reg", "hta",
    "lnk", "url", "scf", "inf", "jar", "apk", "app", "gadget",
})

# Windows device names. A file called `CON.txt` is not openable on Windows, so the
# sanitizer prefixes it and a copy target segment carrying one is refused.
WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
