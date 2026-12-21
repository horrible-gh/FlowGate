"""TR2 proposal primitives that need no database: the validation error, the structural
checks, target paths, canonical JSON, fingerprints and edit-spec items.

Split out of ``service.py``, which imports every name here back, so
``flowgate.delivery.report.tr2.service`` still exports them. ``service`` is on an import-time
cycle: this module must not import it, and its module-level imports must not lead back
into that cycle either.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from flowgate.delivery.report.tr2.errors import TR2_ERRORS
from flowgate.infra.storage.safe_path import is_safe_relative, resolve_in_root

_SPEC_HEX = re.compile(r"^[0-9a-f]{64}$")
_SOURCE_HEX = re.compile(r"^sha256:[0-9a-f]{64}$")


class Tr2ValidationError(Exception):
    def __init__(self, code: str, loc: str = "", details: dict | None = None):
        if code not in TR2_ERRORS:
            raise ValueError(f"Unknown TR2 error: {code}")
        self.code = code
        self.loc = loc
        self.details = {"loc": loc, **(details or {})}
        super().__init__(f"{code}: {loc}")


def _invalid(loc: str, reason: str) -> None:
    raise Tr2ValidationError("tr2_spec_invalid", loc, {"reason": reason})


def _object(value, loc: str, allowed: set[str], required: set[str] = frozenset()) -> dict:
    if not isinstance(value, dict):
        _invalid(loc, "object required")
    unknown = set(value) - allowed
    if unknown:
        _invalid(loc, f"unknown keys: {sorted(unknown)}")
    missing = required - set(value)
    if missing:
        _invalid(loc, f"missing keys: {sorted(missing)}")
    return value


def _text(value, loc: str, *, nonempty: bool = True) -> str:
    if not isinstance(value, str) or (nonempty and not value.strip()):
        _invalid(loc, "non-empty string required")
    return value


def parse(raw: str) -> dict:
    try:
        body = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise Tr2ValidationError("tr2_spec_invalid", "body", {"reason": str(exc)}) from exc
    if not isinstance(body, dict):
        _invalid("body", "object required")
    return body


def normalized_target_path(edit: dict) -> str:
    p = edit.get("file")
    if not isinstance(p, str) or not p or "\x00" in p or not is_safe_relative(p):
        raise Tr2ValidationError("tr2_path_unsafe", "file")
    p = p.replace("\\", "/")
    parts = [part for part in p.split("/") if part not in ("", ".")]
    if not parts or any(part in ("..", ".git") or ":" in part for part in parts):
        raise Tr2ValidationError("tr2_path_unsafe", "file")
    return "/".join(parts)


def target_set(edit_spec: dict) -> list[str]:
    return sorted({normalized_target_path(e) for e in edit_spec["edits"]},
                  key=lambda path: path.encode("utf-8"))


def target_kind(edit_spec: dict, path: str) -> str:
    return ("create_file" if any(normalized_target_path(e) == path and
            e.get("kind", "edit") == "create_file" for e in edit_spec["edits"]) else "edit")


def _target_path(source_root, path: str, kind: str) -> Path:
    root = Path(source_root).resolve()
    target = root.joinpath(*path.split("/"))
    checked = resolve_in_root(root, path)
    if checked is None or target.is_symlink():
        raise Tr2ValidationError("tr2_path_unsafe", path)
    parent = resolve_in_root(root, str(Path(path).parent))
    if parent is None or (kind == "create_file" and not parent.is_dir()):
        raise Tr2ValidationError("tr2_path_unsafe", path)
    if target.exists() and not target.is_file():
        raise Tr2ValidationError("tr2_path_unsafe", path)
    return target


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def dumps(body: dict) -> str:
    return _json(body) + "\n"


def spec_fingerprint(edit_spec: dict) -> str:
    result = hashlib.sha256(_json(edit_spec).encode("utf-8")).hexdigest()
    if not _SPEC_HEX.fullmatch(result):
        raise Tr2ValidationError("tr2_history_invariant_error", "spec_fingerprint")
    return result


def target_fingerprint(edit_spec: dict, source_root) -> str:
    material = bytearray()
    for path in target_set(edit_spec):
        kind = target_kind(edit_spec, path)
        target = _target_path(source_root, path, kind)
        digest = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else "ABSENT"
        material.extend(path.encode("utf-8") + b"\x00" + kind.encode("utf-8") +
                        b"\x00" + digest.encode("ascii") + b"\n")
    result = "sha256:" + hashlib.sha256(material).hexdigest()
    if not _SOURCE_HEX.fullmatch(result):
        raise Tr2ValidationError("tr2_history_invariant_error", "target_fingerprint")
    return result


def derived_files(edit_spec: dict, source_root) -> list[dict]:
    files = []
    for path in target_set(edit_spec):
        kind = target_kind(edit_spec, path)
        target = _target_path(source_root, path, kind)
        exists = target.is_file()
        files.append({"path": path, "kind": kind, "exists": exists,
                      "is_regular_file": exists,
                      "size": target.stat().st_size if exists else None,
                      "current_sha256": hashlib.sha256(target.read_bytes()).hexdigest() if exists else None,
                      "edit_ids": [e["id"] for e in edit_spec["edits"]
                                   if normalized_target_path(e) == path]})
    return files


def unavailable_files(edit_spec: dict) -> list[dict]:
    """``derived_files`` when the source cannot be read: the declared targets, facts unknown."""
    return [{"path": path, "kind": target_kind(edit_spec, path), "exists": None,
             "is_regular_file": None, "size": None, "current_sha256": None,
             "edit_ids": [e["id"] for e in edit_spec["edits"]
                          if normalized_target_path(e) == path]}
            for path in target_set(edit_spec)]


ITEM_COLLECTIONS = ("edits", "deferred")


def empty_edit_spec() -> dict:
    """The smallest valid proposal: nothing to apply yet."""
    return {"termination": "needs_more_work", "edits": [], "deferred": [],
            "gate": {"commands": [], "apply": False}}


def find_item(edit_spec: dict, item_id: str) -> tuple[str, int, dict] | None:
    for collection in ITEM_COLLECTIONS:
        for index, item in enumerate(edit_spec.get(collection) or []):
            if isinstance(item, dict) and item.get("id") == item_id:
                return collection, index, item
    return None


def _collection(value, loc: str) -> str:
    if value not in ITEM_COLLECTIONS:
        _invalid(loc, f"collection must be one of {list(ITEM_COLLECTIONS)}")
    return value
