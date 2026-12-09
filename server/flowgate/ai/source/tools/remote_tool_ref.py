"""Remote tool step 5, committed-tree reads: the ``ref`` variants of read, grep, glob and stat.

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from flowgate.ai.source.tools.remote_tool_common import (
    _MAX_READ_BYTES,
    _OpError,
)
from flowgate.ai.source.tools.remote_tool_read import _slice_by_lines


def _git_ref_output(root: Path, args: list[str]):
    from flowgate.delivery.gate.merge import review as git_service
    return git_service._run_git(args, cwd=root)


def _exec_ref_read(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    proc = _git_ref_output(root, ["show", f"{body['ref']}:{body['path']}"])
    if proc.returncode != 0:
        raise _OpError(404)
    encoding = body.get("encoding") or "utf-8"
    raw = (proc.stdout or "").encode(encoding, errors="replace")
    start_line = body.get("start_line")
    if start_line is not None:
        # same line selector as the working-tree read, so a ref
        # read cannot reopen the start_line/end_line → whole-blob hole the review found.
        end_line = body["end_line"]
        if len(raw) > _MAX_READ_BYTES:
            raise _OpError(413)
        text = raw.decode(encoding, errors="replace")
        content, returned_start, returned_end, total_lines, eof = _slice_by_lines(text, start_line, end_line)
        returned_bytes = len(content.encode(encoding))
        return {
            "path": body["path"], "content": content, "encoding": encoding, "size": len(raw),
            "start_line": start_line, "end_line": end_line,
            "returned_start_line": returned_start, "returned_end_line": returned_end,
            "total_lines": total_lines, "returned_bytes": returned_bytes,
            "eof": eof, "truncated": not eof,
            "ref": body["ref"], "mode": "committed_tree",
        }, returned_bytes
    offset = body.get("offset") or 0
    limit = min(v for v in (body.get("length"), body.get("max_bytes"), len(raw) - offset) if v is not None)
    if limit > _MAX_READ_BYTES:
        raise _OpError(413)
    chunk = raw[offset:offset + max(limit, 0)]
    return {"path": body["path"], "content": chunk.decode(encoding, errors="replace"), "encoding": encoding, "size": len(raw), "offset": offset, "returned_bytes": len(chunk), "eof": offset + len(chunk) >= len(raw), "truncated": offset + len(chunk) < len(raw), "ref": body["ref"], "mode": "committed_tree"}, len(chunk)


def _exec_ref_grep(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    args = ["grep", "-n", "-E"] + (["-i"] if body.get("ignore_case") else []) + ["-e", body["pattern"], body["ref"], "--"]
    if body.get("path"):
        args.append(body["path"])
    proc = _git_ref_output(root, args)
    if proc.returncode not in (0, 1):
        raise _OpError(503)
    matches = []
    for row in (proc.stdout or "").splitlines():
        # With an explicit tree-ish git prefixes matches as ``<ref>:<path>``.
        # Remove only that known prefix before parsing the normal path:line:text form.
        prefix = f"{body['ref']}:"
        if row.startswith(prefix):
            row = row[len(prefix):]
        file, line, text = row.split(":", 2)
        matches.append({"file": file, "line": int(line), "text": text})
    if body.get("glob"):
        import fnmatch
        matches = [m for m in matches if fnmatch.fnmatch(m["file"], body["glob"])]
    limit = body.get("max_results")
    return {"matches": matches if limit is None else matches[:limit], "total": len(matches), "truncated": limit is not None and len(matches) > limit, "ref": body["ref"], "mode": "committed_tree"}, None


def _exec_ref_glob(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    proc = _git_ref_output(root, ["ls-tree", "-r", "--name-only", body["ref"], "--"] + ([body["path"]] if body.get("path") else []))
    if proc.returncode != 0:
        raise _OpError(503)
    import fnmatch
    paths = [p for p in (proc.stdout or "").splitlines() if fnmatch.fnmatch(p, body["pattern"])]
    return {"paths": paths, "total": len(paths), "ref": body["ref"], "mode": "committed_tree"}, None


def _exec_ref_stat(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    proc = _git_ref_output(root, ["ls-tree", "-l", body["ref"], "--", body["path"]])
    if proc.returncode != 0:
        raise _OpError(503)
    row = (proc.stdout or "").strip()
    if not row:
        return {"path": body["path"], "exists": False, "type": None, "size": None, "mtime": None, "eol": None, "binary": None, "ref": body["ref"], "mode": "committed_tree"}, None
    meta, path = row.split("\t", 1)
    bits = meta.split()
    kind = "file" if bits[1] == "blob" else "dir" if bits[1] == "tree" else "other"
    return {"path": path, "exists": True, "type": kind, "size": int(bits[3]) if kind == "file" and bits[3] != "-" else None, "mtime": None, "eol": None, "binary": None, "ref": body["ref"], "mode": "committed_tree"}, None
