"""Agent program files a signed-in person may download.

The builds ship with the server in ``program_files``: ``manifest.json`` names the offered
targets, and ``<target>.gz.b64`` holds each program, gzip-compressed and base64-encoded.
A path is built only from the manifest, never from a request value.
"""
from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path

FOLDER = Path(__file__).with_name("program_files")
PROGRAMS = {entry["target"]: entry
            for entry in json.loads((FOLDER / "manifest.json").read_text(encoding="utf-8"))["programs"]}


def list_programs() -> list[dict]:
    """The offered targets with the file name and the size of the program as downloaded."""
    return [{key: entry[key] for key in ("target", "filename", "size")} for entry in PROGRAMS.values()]


def read_program(target: str) -> tuple[str, bytes] | None:
    """The file name and the unpacked program of ``target``, or None for an unknown target."""
    entry = PROGRAMS.get(target)
    if entry is None:
        return None
    packed = base64.b64decode((FOLDER / f"{entry['target']}.gz.b64").read_bytes())
    return entry["filename"], gzip.decompress(packed)
