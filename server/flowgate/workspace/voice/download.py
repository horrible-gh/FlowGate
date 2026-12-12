"""Verified, resumable downloads and bounded archive extraction for voice installs."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import urllib.request
import zipfile

from flowgate.workspace.voice.errors import VoiceError

CHUNK = 1024 * 1024


def verify(path: Path, spec: dict) -> bool:
    if (path.is_symlink() or any(p.is_symlink() for p in path.parents)
            or not path.is_file() or path.stat().st_size != spec["size_bytes"]):
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest() == spec["sha256"]


def check_cancel(cancel):
    if cancel.is_set():
        raise VoiceError("voice_install_cancelled", "Installation cancelled", 409)


def fetch(spec, directory: Path, cancel, progress, from_dir: Path | None = None):
    """Keep .part on interruption; a hash mismatch is never promoted or reused."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / spec["filename"]
    if verify(target, spec):
        progress(spec["size_bytes"], spec["size_bytes"])
        return target
    partial = target.with_name(target.name + ".part")
    check_cancel(cancel)
    if from_dir is not None:
        # Offline mode never silently downloads; originals are opened read-only.
        candidates = list(from_dir.rglob(spec["filename"]))
        source = next((p for p in candidates if verify(p, spec)), None)
        if source is None and spec.get("expanded"):
            # The manifest pins the extracted executable/DLL hashes too, so an
            # unpacked offline bundle has the same integrity checks as downloads.
            expanded = directory / (spec["filename"] + ".expanded")
            for member in spec["expanded"]:
                check_cancel(cancel)
                local = next((p for p in from_dir.rglob(member["filename"]) if verify(p, member)), None)
                if local is None:
                    raise VoiceError("voice_offline_file_invalid", "Missing or unverified offline file: " + member["filename"], 422)
                dest = expanded / member["relative_path"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(local, dest)
                if not verify(dest, member):
                    raise VoiceError("voice_sha256_mismatch", "Offline file changed while copying", 422)
                if member.get("executable"):
                    mark_executable(dest, 0o755)
            progress(spec["size_bytes"], spec["size_bytes"])
            return expanded
        if source is None:
            raise VoiceError("voice_offline_file_invalid", "Missing or unverified offline file: " + spec["filename"], 422)
        with source.open("rb") as src, partial.open("wb") as dst:
            done = 0
            for chunk in iter(lambda: src.read(CHUNK), b""):
                check_cancel(cancel)
                dst.write(chunk)
                done += len(chunk)
                progress(done, spec["size_bytes"])
    else:
        offset = partial.stat().st_size if partial.exists() else 0
        if offset >= spec["size_bytes"]:
            if verify(partial, spec):
                os.replace(partial, target)
                return target
            partial.unlink()
            offset = 0
        headers = {"User-Agent": "FlowGate-Voice/1", "Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        request = urllib.request.Request(spec["url"], headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status == 206:
                content_range = response.headers.get("Content-Range", "")
                if not content_range.startswith(f"bytes {offset}-") or not content_range.endswith(f"/{spec['size_bytes']}"):
                    raise VoiceError("voice_download_range_invalid", "Invalid download range", 502)
            elif response.status == 200:
                offset = 0  # Server ignored Range: replace, never append.
            else:
                raise VoiceError("voice_download_failed", "Unexpected download response", 502)
            with partial.open("ab" if offset else "wb") as dst:
                for chunk in iter(lambda: response.read(CHUNK), b""):
                    check_cancel(cancel)
                    offset += len(chunk)
                    if offset > spec["size_bytes"]:
                        raise VoiceError("voice_download_size_mismatch", "Download exceeds catalog size", 502)
                    dst.write(chunk)
                    progress(offset, spec["size_bytes"])
    check_cancel(cancel)
    if not verify(partial, spec):
        partial.unlink(missing_ok=True)
        raise VoiceError("voice_sha256_mismatch", "Downloaded file failed SHA-256 verification", 422)
    os.replace(partial, target)
    return target


TAR_SUFFIXES = (".tar", ".tar.bz2", ".tar.gz", ".tgz", ".tar.xz")
ARCHIVE_SUFFIXES = (".zip",) + TAR_SUFFIXES


def is_archive(path: Path) -> bool:
    return path.name.endswith(ARCHIVE_SUFFIXES)


def mark_executable(path: Path, mode: int):
    """Keep the archive's execute bits on POSIX; Windows has no execute bit."""
    if os.name != "nt" and mode & 0o111:
        path.chmod(path.stat().st_mode | 0o755)


def _unsafe(raw: str, name: PurePosixPath) -> bool:
    return name.is_absolute() or ".." in name.parts or ":" in raw


def _link_target(link: str):
    """The normalized archive path a link names, or None when it leaves the archive."""
    raw = link.replace(chr(92), "/")
    if not raw or raw.startswith("/") or ":" in raw:
        return None
    parts = []
    for part in PurePosixPath(raw).parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part != ".":
            parts.append(part)
    return PurePosixPath(*parts) if parts else None


TAR_LIMIT = 2 * 1024 ** 3
ZIP_LIMIT = 1024 ** 3


def _materialize_links(destination: Path, links, extracted, cancel, total, limit):
    """Links become copies of members inside the same archive (e.g. Linux .so version links).

    No link is written to disk, so promotion and verification only ever see regular files.
    Each copy is real extracted data: its size joins ``total`` (bytes already counted for
    the archive) and the archive's expansion ``limit`` applies before it is written.
    """
    pending = dict(links)
    while pending:
        progressed = False
        for name, target in list(pending.items()):
            check_cancel(cancel)
            if target in pending:
                continue  # Resolve the link it points to first.
            if target not in extracted:
                raise VoiceError("voice_archive_invalid", "Archive link points outside the archive", 422)
            source, path = destination.joinpath(*target.parts), destination.joinpath(*name.parts)
            total += source.stat().st_size
            if total > limit:
                raise VoiceError("voice_archive_invalid", "Archive expands beyond limit", 422)
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, path)
            mark_executable(path, source.stat().st_mode)
            extracted.add(name)
            del pending[name]
            progressed = True
        if not progressed:
            raise VoiceError("voice_archive_invalid", "Circular archive link", 422)


def extract(archive: Path, destination: Path, cancel, excluded_parts=()):
    """Regular files/directories, plus links whose target is a file in the same archive.

    Reject absolute paths, parent references, links leaving the archive and zip bombs.
    """
    links, extracted = {}, set()
    if archive.name.endswith(TAR_SUFFIXES):
        import tarfile
        with tarfile.open(archive, "r:*") as source:
            total = 0
            for item in source:
                check_cancel(cancel)
                name = PurePosixPath(item.name.replace(chr(92), "/"))
                total += item.size
                if _unsafe(item.name, name) or not (item.isfile() or item.isdir() or item.issym() or item.islnk()) or total > TAR_LIMIT:
                    raise VoiceError("voice_archive_invalid", "Unsafe archive member", 422)
                if any(part in name.parts for part in excluded_parts):
                    continue
                if item.issym() or item.islnk():
                    # Symbolic links are relative to their directory, hard links to the archive root.
                    target = _link_target(str(name.parent / item.linkname) if item.issym() else item.linkname)
                    if target is None:
                        raise VoiceError("voice_archive_invalid", "Archive link points outside the archive", 422)
                    links[name] = target
                    continue
                target = destination.joinpath(*name.parts)
                if item.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with source.extractfile(item) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst, CHUNK)
                    mark_executable(target, item.mode)
                    extracted.add(name)
        _materialize_links(destination, links, extracted, cancel, total, TAR_LIMIT)
        return
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        total = sum(item.file_size for item in entries)
        if total > ZIP_LIMIT:
            raise VoiceError("voice_archive_invalid", "Archive expands beyond limit", 422)
        for item in entries:
            check_cancel(cancel)
            name = PurePosixPath(item.filename.replace("\\", "/"))
            mode = item.external_attr >> 16
            if _unsafe(item.filename, name):
                raise VoiceError("voice_archive_invalid", "Unsafe archive member", 422)
            if any(part in name.parts for part in excluded_parts):
                continue
            if stat.S_ISLNK(mode):
                if item.file_size > 4096:
                    raise VoiceError("voice_archive_invalid", "Unsafe archive member", 422)
                target = _link_target(str(name.parent / source.read(item).decode("utf-8")))
                if target is None:
                    raise VoiceError("voice_archive_invalid", "Archive link points outside the archive", 422)
                links[name] = target
                continue
            target = destination.joinpath(*name.parts)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open(item) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, CHUNK)
            mark_executable(target, mode)
            extracted.add(name)
    _materialize_links(destination, links, extracted, cancel, total, ZIP_LIMIT)
