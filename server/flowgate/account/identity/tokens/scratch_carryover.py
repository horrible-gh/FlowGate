"""Token scratch carryover: the limits, the source tree walk and the checked copy of one draft file.

``scratch.carry_over`` copies a previous token's unsubmitted drafts into the next token's scratch with
these helpers. Split out of ``scratch``; ``scratch`` re-exports every name defined here.
"""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path


def _unsafe_link(path: Path) -> bool:
    try:
        return path.is_symlink() or bool(
            getattr(path.lstat(), "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        )
    except OSError:
        return True


CARRYOVER_DIR = "carryover"
CARRYOVER_MANIFEST = "CARRYOVER.json"
CARRYOVER_SCHEMA = 1
CARRYOVER_MAX_FILE_BYTES = 10 * 1024 * 1024
CARRYOVER_MAX_TOTAL_BYTES = 50 * 1024 * 1024
CARRYOVER_MAX_FILES = 200
CARRYOVER_MAX_DEPTH = 8
_CARRYOVER_LABEL = re.compile(r"[^A-Za-z0-9_\-]")
_CARRYOVER_SECRET_NAMES = re.compile(r"(?i)\A(\.env(\..*)?|.*\.(pem|key|pfx|p12)|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?)\Z")
_COPY_CHUNK = 1024 * 1024
# a file is refused on its CONTENT, not only on the raw tokens
# this run handed out. A follow-up run's sources were written under an EARLIER run's token,
# which the new run never saw. Two layers, no raw token stored anywhere new:
#   * credential shapes — an Authorization/Bearer header value, a FLOWGATE_TOKEN=... line;
#   * token-shaped strings (43 url-safe chars, secrets.token_urlsafe(32)) that the token
#     table recognizes (hash lookup through the caller's `token_probe`), whatever their
#     state — a spent token is still a credential in a file someone may share.
_CREDENTIAL_PATTERNS = (
    re.compile(rb"(?i)authorization[\"'\s]*[:=][\"'\s]*bearer\s+[A-Za-z0-9._~+/=\-]{8,}"),
    re.compile(rb"(?i)\bbearer\s+[A-Za-z0-9_\-]{24,}"),
    re.compile(rb"(?i)flowgate_token[\"'\s]*[:=][\"'\s]*[A-Za-z0-9_\-]{16,}"),
)
_TOKEN_SHAPE = re.compile(rb"(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{43}(?![A-Za-z0-9_\-])")
_TOKEN_PROBES_PER_FILE = 256
_SCAN_OVERLAP = 512


def _carryover_part_ok(part: str) -> bool:
    return bool(part) and part not in (".", "..") and ":" not in part and "\\" not in part \
        and "/" not in part and not part.endswith((" ", "."))


def _carryover_candidates(source: dict, skipped: list[dict], top: Path | None = None,
                          shown_prefix: str = ""):
    """Yield `(relative_posix, path, size, mtime)` for one validated tree, depth-first, sorted.

    Symlinks / reparse points (files and directories) are refused, as are names that
    could re-resolve (`..`, ADS `:`, trailing dot/space) and anything deeper than
    CARRYOVER_MAX_DEPTH. Top-level names in `exclude_top` and every FlowGate manifest are
    infrastructure, not drafts.
    """
    top = Path(source["path"]) if top is None else top
    exclude_top = set() if shown_prefix else {name.lower() for name in source.get("exclude_top") or ()}
    for current, dirs, files in os.walk(top, topdown=True, followlinks=False):
        here = Path(current)
        rel_dir = here.relative_to(top)
        depth = len(rel_dir.parts)
        kept = []
        for name in sorted(dirs):
            rel = (rel_dir / name).as_posix()
            if depth == 0 and name.lower() in exclude_top:
                continue
            if not _carryover_part_ok(name) or _unsafe_link(here / name):
                skipped.append({"path": shown_prefix + rel, "reason": "unsafe_directory"})
                continue
            if depth + 1 >= CARRYOVER_MAX_DEPTH:
                skipped.append({"path": shown_prefix + rel, "reason": "too_deep"})
                continue
            kept.append(name)
        dirs[:] = kept
        for name in sorted(files):
            rel = (rel_dir / name).as_posix()
            lowered = name.lower()
            if depth == 0 and lowered in exclude_top:
                continue
            if lowered.startswith(".flowgate-") or lowered == CARRYOVER_MANIFEST.lower() \
                    or lowered.endswith(".carry-tmp"):
                continue
            if _CARRYOVER_SECRET_NAMES.fullmatch(name):
                skipped.append({"path": shown_prefix + rel, "reason": "secret_like_name"})
                continue
            path = here / name
            if not _carryover_part_ok(name) or _unsafe_link(path):
                skipped.append({"path": shown_prefix + rel, "reason": "unsafe_file"})
                continue
            try:
                info = path.lstat()
            except OSError:
                skipped.append({"path": shown_prefix + rel, "reason": "unreadable"})
                continue
            if not stat.S_ISREG(info.st_mode):
                skipped.append({"path": shown_prefix + rel, "reason": "not_regular_file"})
                continue
            yield rel, path, int(info.st_size), float(info.st_mtime)


def _relayed_carryovers(source: dict, skipped: list[dict]):
    """what an earlier carry-over left in a SOURCE token scratch, flattened.

    A worker edits a carried draft where it was put (`carryover/<label>/<origin>/...`). The
    next token must receive that newest content, but never `carryover/<l1>/<origin>/
    carryover/<l2>/...` growth. So only folders the server itself wrote for THIS source
    token (their CARRYOVER.json names it as target) are read, and each file is re-keyed to
    `<origin>/<rest>` — the origin prefix it was first carried under. A file a worker put
    straight into the label folder becomes `carried_<label>/<name>`. Yields
    `(dest_relative, path, size, mtime, via)`.
    """
    root = Path(source["path"]) / CARRYOVER_DIR
    if not root.exists():
        return
    if _unsafe_link(root) or not root.is_dir():
        skipped.append({"path": CARRYOVER_DIR, "reason": "carryover_root_unsafe"})
        return
    for label_dir in sorted(root.iterdir(), key=lambda p: p.name):
        name = label_dir.name
        shown = f"{CARRYOVER_DIR}/{name}"
        if not _carryover_part_ok(name) or _unsafe_link(label_dir) or not label_dir.is_dir():
            skipped.append({"path": shown, "reason": "carryover_unverified"})
            continue
        manifest = label_dir / CARRYOVER_MANIFEST
        try:
            record = json.loads(manifest.read_text(encoding="utf-8")) \
                if manifest.is_file() and not _unsafe_link(manifest) else None
        except (OSError, ValueError):
            record = None
        if not isinstance(record, dict) or record.get("target_token_id") != source.get("id") \
                or record.get("schema") != CARRYOVER_SCHEMA:
            skipped.append({"path": shown, "reason": "carryover_unverified"})
            continue
        for rel, path, size, mtime in _carryover_candidates(source, skipped, top=label_dir,
                                                           shown_prefix=shown + "/"):
            parts = rel.split("/")
            if len(parts) >= 2:
                dest = "/".join(parts)
            else:
                dest = f"carried_{_CARRYOVER_LABEL.sub('_', name)[:120]}/{parts[0]}"
            yield dest, path, size, mtime, shown


def _scan_refusal(window: bytes, secrets: tuple[bytes, ...], token_probe, probed: set) -> str | None:
    if any(secret in window for secret in secrets):
        return "contains_token"
    if any(pattern.search(window) for pattern in _CREDENTIAL_PATTERNS):
        return "contains_credential"
    if token_probe is not None:
        for match in _TOKEN_SHAPE.finditer(window):
            candidate = match.group(0)
            if candidate in probed:
                continue
            if len(probed) >= _TOKEN_PROBES_PER_FILE:
                return "secret_check_incomplete"
            probed.add(candidate)
            try:
                if token_probe(candidate.decode("ascii")):
                    return "contains_token"
            except Exception:
                return "secret_check_failed"
    return None


def _copy_one(src: Path, dst: Path, size_limit: int, secrets: tuple[bytes, ...],
              token_probe=None) -> tuple[str, int, str | None]:
    """Copy with a running sha256; `(sha256, bytes, refusal)` — refusal leaves no file."""
    import hashlib

    digest = hashlib.sha256()
    total = 0
    tail = b""
    keep = max([len(s) for s in secrets] + [_SCAN_OVERLAP])
    probed: set = set()
    tmp = dst.with_name(dst.name + ".carry-tmp")
    dst.parent.mkdir(parents=True, exist_ok=True)
    refusal = None
    try:
        with src.open("rb") as reader, tmp.open("xb") as writer:
            while True:
                chunk = reader.read(_COPY_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > size_limit:
                    refusal = "file_too_large"
                    break
                window = tail + chunk
                refusal = _scan_refusal(window, secrets, token_probe, probed)
                if refusal is not None:
                    break
                tail = window[-keep:]
                digest.update(chunk)
                writer.write(chunk)
        if refusal is None:
            os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return digest.hexdigest(), total, refusal
