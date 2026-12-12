"""Files that an evaluation target wrote into a text answer.

A target that cannot work in the evaluation Scratch (an API, a remote API, a remote CLI) is told to
give every file as a fenced code block preceded by its path. ``files_in_answer`` reads those blocks
back, so the server can lay them out where a CLI on this server would have written them itself.
"""
from __future__ import annotations

import re

MAX_FILES = 20
MAX_FILE_CHARS = 64_000
MAX_PATH_PARTS = 7
_FENCE = re.compile(r"[ \t]{0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r"(?:#{1,6}\s+)?(?:(?:[-+*]|\d{1,3}[.)])\s+)?")
# "File: <path>", "<path>:", "<path> (new)": the line is the path and little else.
_LABEL = re.compile(r"(?:[^/\\:：]{1,40}[:：]\s*)?(?P<path>[A-Za-z0-9_.\-/\\]+)\s*(?:\([^()]{0,40}\))?\s*[:：]?")
_PART = re.compile(r"[A-Za-z0-9_\-][A-Za-z0-9_.\-]{0,99}\Z")


def _relative_path(label: str, root: str, directories: tuple[str, ...]) -> str | None:
    """The path a label line names, relative to the evaluation directory; None when the line is not
    a path under one of `directories` (prose, an absolute path, '..', a hidden or over-deep name)."""
    line = label.strip()
    line = line[_HEADING.match(line).end():].replace("*", "").replace("`", "").strip()
    match = _LABEL.fullmatch(line)
    if not match:
        return None
    parts = match.group("path").replace("\\", "/").split("/")
    while parts and parts[0] == ".":
        parts = parts[1:]
    if parts and parts[0] == root:
        parts = parts[1:]
    if not 2 <= len(parts) <= MAX_PATH_PARTS or parts[0] not in directories:
        return None
    if not all(_PART.fullmatch(part) for part in parts):
        return None
    return "/".join(parts)


def files_in_answer(text: str, root: str, directories: tuple[str, ...]) -> dict[str, str]:
    """``{relative path: content}`` of every closed fenced code block whose nearest line above it
    (one blank line may sit between) names a path under ``<root>/<one of directories>/``.

    A later block for the same path replaces the earlier one. A block that is never closed (an
    answer cut off mid-file) is not a file. At most MAX_FILES files of MAX_FILE_CHARS each."""
    lines = text.splitlines()
    files: dict[str, str] = {}
    index, floor = 0, 0  # floor: first line that does not belong to an earlier block
    while index < len(lines):
        opened = _FENCE.match(lines[index])
        if not opened:
            index += 1
            continue
        marker = opened.group(1)
        close = next((at for at in range(index + 1, len(lines))
                      if lines[at].strip().startswith(marker) and set(lines[at].strip()) == {marker[0]}), None)
        if close is None:
            break
        above = [line for line in lines[max(floor, index - 2):index] if line.strip()]
        path = _relative_path(above[-1], root, directories) if above else None
        content = "".join(line + "\n" for line in lines[index + 1:close])
        if path and len(content) <= MAX_FILE_CHARS and (path in files or len(files) < MAX_FILES):
            files[path] = content
        index = floor = close + 1
    return files
