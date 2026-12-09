"""Validation of the files a merge review changed: syntax checks and conflict markers (moved from ``review``)."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GitServiceError, _cat_file_blob_head, _cat_file_size, _ls_tree_entry, _run_node_syntax_check,
)
from flowgate.delivery.gate.merge.review_candidate import (
    _CONFLICT_CLOSE_RE, _CONFLICT_OPEN_RE, has_conflict_markers,
)
from flowgate.delivery.gate.merge.review_diff_side import (
    BLOB_BINARY_SNIFF_BYTES, BLOB_MAX_RETURN_BYTES,
)


_JS_LIKE_EXTENSIONS = {"js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx"}
_CSS_LIKE_EXTENSIONS = {"css", "scss"}
_VOID_HTML_ELEMENTS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


def _check_html_syntax(text: str) -> Optional[str]:
    """Dependency-free balanced-tag check for `*.html`/`*.htm`/`*.vue` (the design
    / the earlier implementation) — a tag stack over a lightweight regex tokenizer, not a
    real HTML5 parser. `<script>`/`<style>` bodies are skipped verbatim so angle
    brackets inside JS/CSS content never desync the stack."""
    tag_re = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9:_-]*)([^>]*)>")
    stack: list[str] = []
    pos, n = 0, len(text)
    while pos < n:
        m = tag_re.search(text, pos)
        if not m:
            break
        closing, name, attrs = m.group(1), m.group(2).lower(), m.group(3)
        pos = m.end()
        if closing:
            if not stack:
                return f"closing tag </{name}> with nothing open"
            if name not in stack:
                return f"closing tag </{name}> does not match any open tag"
            while stack and stack[-1] != name:
                stack.pop()
            stack.pop()
            continue
        if name in _VOID_HTML_ELEMENTS or attrs.rstrip().endswith("/"):
            continue
        if name in ("script", "style"):
            close_m = re.search(r"</" + name + r"\s*>", text[pos:], re.IGNORECASE)
            if not close_m:
                return f"<{name}> is never closed"
            pos += close_m.end()
            continue
        stack.append(name)
    if stack:
        return f"<{stack[-1]}> is never closed"
    return None


def _marker_orphans(lines: list[str]) -> tuple[int, int]:
    """Count unmatched opening/closing lines using the existing marker grammar."""
    opened = closed = 0
    for line in lines:
        if _CONFLICT_OPEN_RE.match(line):
            opened += 1
        elif _CONFLICT_CLOSE_RE.match(line):
            if opened:
                opened -= 1
            else:
                closed += 1
    return opened, closed


def _review_markers_are_inherited(
    base_root: Path, context: dict, change: dict, text: str,
) -> bool:
    """exempt only unchanged marker lines from the frozen parents.

    Assign each candidate line to its first aligned parent (base first). Compare
    orphan counts per parent, so inherited asymmetric fixtures remain legal but
    removing one half of a balanced block cannot create a new orphan.
    Missing, unreadable, truncated or non-text parents provide no exemption.
    """
    from difflib import SequenceMatcher

    candidate = text.splitlines()
    markers = {i for i, line in enumerate(candidate) if has_conflict_markers(line)}
    remaining = set(markers)
    path = change.get("path") or ""
    parent_paths = (
        (context.get("base_head"), change.get("old_path") or path),
        (context.get("merge_head"), path),
    )
    total_parent_markers = 0
    for ref, parent_path in parent_paths:
        if not ref:
            continue
        try:
            entry = _ls_tree_entry(base_root, ref, parent_path)
            if not entry or entry[0] != "blob":
                continue
            size = _cat_file_size(base_root, entry[1])
            if size > BLOB_MAX_RETURN_BYTES:
                continue
            blob = _cat_file_blob_head(base_root, entry[1], size)
            if len(blob) != size or b"\x00" in blob:
                continue
            parent = blob.decode("utf-8").splitlines()
        except (GitServiceError, OSError, UnicodeError, subprocess.SubprocessError):
            continue
        parent_markers = [line for line in parent if has_conflict_markers(line)]
        total_parent_markers += len(parent_markers)
        # A long relocated fixture can itself become the diff's longest equal
        # block. Require its ordering relative to shared unique context lines
        # too; inserting/removing unrelated lines still preserves that ordering.
        from collections import Counter

        parent_counts, candidate_counts = Counter(parent), Counter(candidate)
        positions = {line: i for i, line in enumerate(candidate) if candidate_counts[line] == 1}
        anchors = [
            positions.get(line) if parent_counts[line] == 1 else None
            for line in parent
        ]
        before = [-1]
        for anchor in anchors:
            before.append(max(before[-1], anchor if anchor is not None else -1))
        after = [len(candidate)] * (len(parent) + 1)
        for i in range(len(parent) - 1, -1, -1):
            after[i] = min(after[i + 1], anchors[i] if anchors[i] is not None else len(candidate))
        inherited = set()
        for block in SequenceMatcher(None, parent, candidate, autojunk=False).get_matching_blocks():
            for i in remaining:
                if block.b <= i < block.b + block.size:
                    parent_i = block.a + i - block.b
                    if before[parent_i] < i < after[parent_i + 1]:
                        inherited.add(i)
        assigned = [candidate[i] for i in sorted(inherited)]
        if len(assigned) > len(parent_markers):
            return False
        if any(c > p for c, p in zip(_marker_orphans(assigned), _marker_orphans(parent_markers))):
            return False
        remaining.difference_update(inherited)
    return not remaining and len(markers) <= total_parent_markers


def _validate_review_changed_paths(
    base_root: Path, context: dict, *, unregistered_extension: str = "reject",
) -> list[dict]:
    """Pre-commit content sanity over every changed/created path in the frozen
    candidate. Every text path must decode as UTF-8 and
    carry no leftover conflict marker. Extension selects the validator per
    's table:

    `*.py` parses bytes AND compiles in memory; `*.json` and `*.yaml`/`*.yml` get a real
    strict parser (the stdlib's / PyYAML, already a dependency); `*.html`/`*.htm`
    get `_check_html_syntax`; the JS/TS family, `*.vue`, and `*.css`/`*.scss` get
    a real compiler/parser via `_run_node_syntax_check` (see its docstring).
    Deletes are skipped (nothing to validate); oversized/binary blobs are skipped
    (nothing this check can read).

    ``unregistered_extension`` decides what an extension outside that table means,
    and the two callers genuinely need different answers.

    ``"reject"`` (the default, and what `_apply_write_plan_locked` passes) is
    as written: the scope of that rule is the WRITE PLAN's own target
    files (`syntax_validation_scope` = "all changed or newly created **plan** target files"),
    so a plan that asks to write a file type we cannot syntax-check is rejected
    whole. There is no fallback that lets an unvalidated AI-written file reach
    approval.

    ``"skip"`` is what `approve_merge_review` passes, and the earlier implementation is why.
    Approval validates the WHOLE merge candidate, not a plan — every file the two
    branches happen to touch. Reusing "reject" there made the rule mean something
    it never said: any merge carrying a `.md`, `.txt`, `.lock`, `.png` or (the
    reviewer's actual case) a `.tsbuildinfo` was permanently unapprovable, and
    [승인] could only ever answer `pre_commit_validation_failed`. That is the
    "the merge does not even happen" rejection of 2026-09-08 10:33, reproduced on a copy of
    the reviewer's own base checkout. Nothing is lost by skipping here: a
    plan-written path with an unregistered extension can never be in the
    candidate in the first place, because the apply gate above already refused
    it. UTF-8 and conflict-marker checks still run on EVERY path either way —
    only the "I have no validator for this" verdict is dropped.
    """
    if unregistered_extension not in ("reject", "skip"):
        raise ValueError(f"unregistered_extension must be 'reject' or 'skip', got {unregistered_extension!r}")
    import ast
    import json as _json

    import yaml as _yaml

    manifest_by_path = {entry["path"]: entry for entry in (context.get("snapshot_manifest") or [])}
    errors: list[dict] = []
    for change in context.get("changes") or []:
        if change.get("status") == "D":
            continue
        path = change.get("path") or ""
        entry = manifest_by_path.get(path)
        if entry is None or entry.get("kind") != "blob":
            continue
        size = _cat_file_size(base_root, entry["oid"])
        if size > BLOB_MAX_RETURN_BYTES:
            continue
        blob = _cat_file_blob_head(base_root, entry["oid"], size)
        if b"\x00" in blob[:BLOB_BINARY_SNIFF_BYTES]:
            continue
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError as exc:
            errors.append({"path": path, "validator": "utf8", "line": None, "message": str(exc)})
            continue
        if has_conflict_markers(text) and not (
            unregistered_extension == "skip"
            and _review_markers_are_inherited(base_root, context, change, text)
        ):
            errors.append({
                "path": path, "validator": "conflict_marker", "line": None,
                "message": "conflict markers remain in the frozen candidate",
            })
            continue
        ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
        if ext == "py":
            try:
                parsed = ast.parse(blob, filename=path)
                compile(parsed, path, "exec", dont_inherit=True)
            except SyntaxError as exc:
                errors.append({
                    "path": path, "validator": "python",
                    "line": getattr(exc, "lineno", None), "message": str(exc),
                })
        elif ext == "json":
            try:
                _json.loads(text)
            except ValueError as exc:
                errors.append({"path": path, "validator": "json", "line": None, "message": str(exc)})
        elif ext in ("yaml", "yml"):
            try:
                _yaml.safe_load(text)
            except _yaml.YAMLError as exc:
                mark = getattr(exc, "problem_mark", None)
                errors.append({
                    "path": path, "validator": "yaml",
                    "line": (mark.line + 1) if mark else None, "message": str(exc),
                })
        elif ext in ("html", "htm"):
            msg = _check_html_syntax(text)
            if msg:
                errors.append({"path": path, "validator": "html", "line": None, "message": msg})
        elif ext in _CSS_LIKE_EXTENSIONS:
            result = _run_node_syntax_check(ext, text)
            if result:
                errors.append({"path": path, "validator": "css", "line": result["line"], "message": result["message"]})
        elif ext in _JS_LIKE_EXTENSIONS:
            result = _run_node_syntax_check(ext, text)
            if result:
                errors.append({"path": path, "validator": "ecmascript", "line": result["line"], "message": result["message"]})
        elif ext == "vue":
            result = _run_node_syntax_check(ext, text)
            if result:
                errors.append({"path": path, "validator": "vue", "line": result["line"], "message": result["message"]})
        elif unregistered_extension == "reject":
            # an extension outside the registered table is not
            # generically accepted — reject the whole plan instead.
            label = f"'.{ext}'" if ext else "files without an extension"
            errors.append({
                "path": path, "validator": "unsupported", "line": None,
                "message": f"no syntax validator registered for {label}",
            })
    return errors
