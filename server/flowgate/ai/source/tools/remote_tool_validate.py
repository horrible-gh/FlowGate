"""Remote tool steps 3 and 4: path safety and request validity.

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

import re

# v02gui 0015 T5: base_sha256 / masked-substitution / U+FFFD guards and post_write_check.
from flowgate.ai.source.tools import write_guard as remote_write_guard
from flowgate.infra.storage.safe_path import is_safe_relative
from flowgate.ai.source.tools.remote_tool_common import (
    _PATH_VALIDATE_SINGLE_FIELD_OPS,
    _OpError,
)


# ── ③ Path safety / ④ request validity ───────────────────────────────────────

def _present_path_fields(op: str, body: dict) -> list[str]:
    """Path-bearing input values that are *present* — for ③.

    Missing required fields are ④'s concern, so only values that exist (the key
    is present and not None) are returned here.
    """
    out: list[str] = []
    if op in _PATH_VALIDATE_SINGLE_FIELD_OPS:
        if body.get("path") is not None:
            out.append(body["path"])
    elif op == "move":
        out.extend(body[key] for key in ("source_path", "target_path") if body.get(key) is not None)
    elif op == "grep":
        if body.get("path") is not None:
            out.append(body["path"])
        if body.get("glob") is not None:
            out.append(body["glob"])
    elif op == "glob":
        if body.get("path") is not None:
            out.append(body["path"])
        if body.get("pattern") is not None:
            out.append(body["pattern"])
    return out


def _validate_paths(op: str, body: dict) -> None:
    """③ — every present path-bearing value must be root-relative & escape-free."""
    for value in _present_path_fields(op, body):
        if not is_safe_relative(value):
            raise _OpError(422)


def _require_str(body: dict, key: str, *, allow_empty: bool = False) -> str:
    val = body.get(key)
    if not isinstance(val, str):
        raise _OpError(422)
    if not allow_empty and val == "":
        raise _OpError(422)
    return val


def _validate_required(op: str, body: dict) -> None:
    """④ — required fields present & well-typed (per-operation field table)."""
    if op in {"read", "grep", "glob", "stat"}:
        _validate_ref(body)
    if op == "read":
        _require_str(body, "path")
        _validate_line_selector(body)
        _validate_max_int(body, "max_bytes")
        # same rule as max_bytes: int, not bool, not negative.
        _validate_max_int(body, "offset")
        _validate_max_int(body, "length")
        _validate_encoding(body)
    elif op == "write":
        _require_str(body, "path")
        # content is required but an empty body (empty file) is legal.
        if not isinstance(body.get("content"), str):
            raise _OpError(422)
        mode = body.get("mode")
        if mode is not None and mode not in ("create", "overwrite", "append"):
            raise _OpError(422)
        _validate_encoding(body)
        _validate_guard_fields(body)
        if mode == "create" and body.get("base_sha256") is not None:
            # create means "no file yet": there is no base to compare against.
            raise _OpError(422, details={"reason": remote_write_guard.REASON_BASE_NOT_APPLICABLE})
    elif op == "move":
        _require_str(body, "source_path")
        _require_str(body, "target_path")
    elif op == "remove":
        _require_str(body, "path")
        if body.get("recursive") is not None and not isinstance(body["recursive"], bool):
            raise _OpError(422)
    elif op == "grep":
        _require_str(body, "pattern")
        _validate_max_int(body, "max_results")
        if body.get("ignore_case") is not None and not isinstance(body["ignore_case"], bool):
            raise _OpError(422)
        # invalid regex → request form error (422)
        try:
            re.compile(body["pattern"])
        except re.error:
            raise _OpError(422)
    elif op == "glob":
        _require_str(body, "pattern")
    elif op == "patch":
        _require_str(body, "path")
        # An empty old_string would match everywhere (and at every character
        # boundary) — the one input that makes exact-match patching meaningless.
        old_string = _require_str(body, "old_string")
        if not isinstance(body.get("new_string"), str):
            raise _OpError(422)
        if body.get("replace_all") is not None and not isinstance(body["replace_all"], bool):
            raise _OpError(422)
        if old_string == body["new_string"]:
            raise _OpError(
                422,
                details={"reason": "no_op_edit"},
            )
        _validate_encoding(body)
        _validate_guard_fields(body)
    elif op == "resolve_base_dirty":
        decisions = body.get("decisions")
        if not isinstance(decisions, list) or not isinstance(body.get("complete"), bool):
            raise _OpError(422)
        if body.get("commit_message") is not None and not isinstance(body.get("commit_message"), str):
            raise _OpError(422)
        seen = set()
        for decision in decisions:
            if not isinstance(decision, dict) or not is_safe_relative(decision.get("path")):
                raise _OpError(422)
            if decision.get("action") not in {"commit", "discard"} or decision["path"] in seen:
                raise _OpError(422)
            seen.add(decision["path"])
    elif op == "stat":
        _require_str(body, "path")
    elif op == "show":
        sha = body.get("sha")
        if not _valid_commit_sha(sha):
            raise _OpError(422, details={"reason": "invalid_sha"})
    elif op in {"diff", "log", "merge_preview"}:
        path = body.get("path")
        if path is not None:
            _require_str(body, "path")
        target_ref = body.get("target_ref", "origin/main")
        if not isinstance(target_ref, str) or not _safe_target_ref(target_ref):
            raise _OpError(422)
        if op == "log":
            max_count = body.get("max_count")
            if max_count is not None and (
                not isinstance(max_count, int) or isinstance(max_count, bool) or max_count <= 0
            ):
                raise _OpError(422)
            side = body.get("side")
            if side is not None and side not in ("head", "target"):
                raise _OpError(422, details={"reason": "invalid_side"})


def _validate_max_int(body: dict, key: str) -> None:
    val = body.get(key)
    if val is None:
        return
    if not isinstance(val, int) or isinstance(val, bool) or val < 0:
        raise _OpError(422)


def _validate_guard_fields(body: dict) -> None:
    """v02gui 0015 T5 -- shape of base_sha256 / allow_* / reason (write, patch)."""
    details = remote_write_guard.validate_fields(body)
    if details is not None:
        raise _OpError(422, details=details)


# an unknown field used to be silently dropped, so a worker
# that sent start_line/end_line got the WHOLE file back (≈163KB into the tool
# result, prompt tokens 15K→72K). The per-op contract below is now explicit:
# any field outside it is a caller bug and answers 422, never a full-file read.
_ALLOWED_FIELDS: dict = {
    "read": frozenset({"path", "max_bytes", "offset", "length", "encoding", "ref",
                       "start_line", "end_line"}),
    "grep": frozenset({"pattern", "path", "glob", "ignore_case", "max_results", "ref"}),
    "glob": frozenset({"pattern", "path", "ref"}),
    "stat": frozenset({"path", "ref"}),
    "diff": frozenset({"path", "target_ref"}),
    "log": frozenset({"path", "target_ref", "max_count", "side"}),
    "show": frozenset({"sha"}),
    "merge_preview": frozenset({"target_ref"}),
    # v02gui 0015 T5: base_sha256 + the two override flags and their reason.
    "write": frozenset({"path", "content", "mode", "encoding"}) | remote_write_guard.GUARD_FIELDS,
    "patch": frozenset({"path", "old_string", "new_string", "replace_all", "encoding"})
    | remote_write_guard.GUARD_FIELDS,
    "remove": frozenset({"path", "recursive"}),
    "move": frozenset({"source_path", "target_path"}),
    # the base-dirty decision batch. Listed here so main's
    # unknown-field gate covers this op too instead of
    # falling through the `allowed is None` escape hatch.
    "resolve_base_dirty": frozenset({"decisions", "complete", "commit_message"}),
}


def _validate_allowed_fields(op: str, body: dict) -> None:
    """④ — reject unknown request fields instead of silently ignoring them."""
    allowed = _ALLOWED_FIELDS.get(op)
    if allowed is None:
        return
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise _OpError(422, details={"reason": "unknown_field", "fields": unknown})


def _validate_line_selector(body: dict) -> None:
    """the read line selector — 1-based start_line/end_line.

    Both must be positive ints with start <= end, and mixing them with the
    byte window (offset/length/max_bytes) is 422: two selectors in one request
    have no defined precedence, and ambiguity is what produced the silent
    whole-file fallback this work item removes.
    """
    start = body.get("start_line")
    end = body.get("end_line")
    if start is None and end is None:
        return
    for key, val in (("start_line", start), ("end_line", end)):
        if val is None or not isinstance(val, int) or isinstance(val, bool) or val < 1:
            raise _OpError(422, details={"reason": "invalid_line_range", "field": key})
    if start > end:
        raise _OpError(422, details={"reason": "invalid_line_range"})
    for key in ("offset", "length", "max_bytes"):
        if body.get(key) is not None:
            raise _OpError(
                422,
                details={"reason": "line_and_byte_selector", "field": key},
            )


def _validate_encoding(body: dict) -> None:
    enc = body.get("encoding")
    if enc is None:
        return
    if not isinstance(enc, str):
        raise _OpError(422)
    try:
        "".encode(enc)
    except LookupError:
        raise _OpError(422)


def _safe_target_ref(value: str) -> bool:
    """Accept a plain ref name, never an option or a rev-expression."""
    return bool(
        value
        and not value.startswith("-")
        and ".." not in value
        and "@{" not in value
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", value)
    )


def _valid_commit_sha(value: object) -> bool:
    """Pure hex commit-id shape — stricter than `_safe_target_ref`,
    since a `show` sha is spliced straight into a `{sha}^{commit}` / `{sha}` argv
    element and must never be mistakable for a git option or revspec."""
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-fA-F]{4,64}", value))


def _validate_ref(body: dict) -> None:
    """Validate the optional committed-tree selector for read-only tools."""
    ref = body.get("ref")
    if ref is not None and (not isinstance(ref, str) or not _safe_target_ref(ref)):
        raise _OpError(422)

