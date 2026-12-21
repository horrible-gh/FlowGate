"""Evaluation sets: the fixed task instruction, constraints, starting files, checks and criteria.

``service`` re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
import uuid

from flowgate.ai.evaluation.limits import (
    CRITERION_KEYS, MAX_TASK_FILE_CHARS, MAX_TASK_FILES, SET_CONSTRAINT_MAX, SET_CONSTRAINTS_MAX,
    SET_CRITERION_MAX, SET_INSTRUCTION_MAX, SET_NAME_MAX, TASK_INSTRUCTION_MAX, EvaluationError, _StageFailed,
)
from flowgate.ai.evaluation.parsing import _check_command, _safe_path
from flowgate.ai.evaluation.repository import ai_evaluations as repo


# ── Evaluation sets ──────────────────────────────────────────────────────────────

def _set_constraints(row: dict) -> list[str]:
    try:
        value = json.loads(row.get("constraints") or "[]")
    except (TypeError, ValueError):
        return []
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _set_files(row: dict) -> list[dict] | None:
    try:
        value = json.loads(row["sample_files"]) if row.get("sample_files") is not None else None
    except (TypeError, ValueError):
        return None
    if not isinstance(value, list) or not all(
            isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("content"), str)
            for item in value):
        return None
    return [{"path": item["path"], "content": item["content"]} for item in value]


def _set_criteria(row: dict) -> dict | None:
    try:
        value = json.loads(row["criteria"]) if row.get("criteria") is not None else None
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict) or not all(isinstance(value.get(key), str) for key in CRITERION_KEYS):
        return None
    return {key: value[key] for key in CRITERION_KEYS}


def _checks_of(value) -> dict | None:
    """Stored checks ({files, command}) in their public shape, None when absent or unreadable."""
    if not isinstance(value, dict) or not isinstance(value.get("command"), str):
        return None
    files = _set_files({"sample_files": json.dumps(value.get("files"))})
    return {"files": files, "command": value["command"]} if files else None


def _set_checks(row: dict) -> dict | None:
    try:
        return _checks_of(json.loads(row["checks"]) if row.get("checks") is not None else None)
    except (TypeError, ValueError):
        return None


def _set_package(row: dict) -> tuple[list[dict], dict] | None:
    """(files, criteria) when the set is fixed, otherwise None. A fixed set's checks are optional
    (a set fixed before checks existed runs without them)."""
    files, criteria = _set_files(row), _set_criteria(row)
    return (files, criteria) if files is not None and criteria is not None else None


def _set_public(row: dict) -> dict:
    files, criteria = _set_files(row), _set_criteria(row)
    return {"set_id": row["set_id"], "name": row["name"], "instruction": row["instruction"],
            "constraints": _set_constraints(row), "sample_files": files, "criteria": criteria,
            "checks": _set_checks(row),
            "revision": row.get("revision") or 1, "fixed": files is not None and criteria is not None,
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def list_sets() -> dict:
    return {"items": [_set_public(row) for row in repo.list_sets()]}


def _text_error(field: str, value, limit: int) -> dict | None:
    if not isinstance(value, str):
        return {"field": field, "reason": "invalid_type"}
    if not value.strip():
        return {"field": field, "reason": "required"}
    if len(value.strip()) > limit:
        return {"field": field, "reason": "too_long", "max": limit}
    return None


def _file_list(value, errors: list[dict], field: str = "sample_files") -> list[dict] | None:
    if not isinstance(value, list):
        errors.append({"field": field, "reason": "invalid_type"})
        return None
    if len(value) > MAX_TASK_FILES:
        errors.append({"field": field, "reason": "too_many", "max": MAX_TASK_FILES})
        return None
    seen, kept = set(), []
    for index, item in enumerate(value):
        if not isinstance(item, dict) or not isinstance(item.get("content"), str):
            errors.append({"field": field, "index": index, "reason": "invalid_type"})
            continue
        try:
            path = _safe_path(item.get("path"))
        except _StageFailed:
            errors.append({"field": field, "index": index, "reason": "invalid_path"})
            continue
        if path in seen:
            errors.append({"field": field, "index": index, "reason": "duplicate"})
        elif len(item["content"]) > MAX_TASK_FILE_CHARS:
            errors.append({"field": field, "index": index, "reason": "too_long",
                           "max": MAX_TASK_FILE_CHARS})
        seen.add(path)
        kept.append({"path": path, "content": item["content"]})
    return kept


def _files_value(value, errors: list[dict]) -> str | None:
    kept = _file_list(value, errors)
    return None if kept is None else json.dumps(kept, ensure_ascii=False)


def _checks_value(value, errors: list[dict]) -> str | None:
    """Same rules as the judge's checks (_parse_checks)."""
    if not isinstance(value, dict):
        errors.append({"field": "checks", "reason": "invalid_type"})
        return None
    files = _file_list(value.get("files"), errors, "checks")
    if files is not None and not files:
        errors.append({"field": "checks", "key": "files", "reason": "required"})
    try:
        command = _check_command(value.get("command"))
    except _StageFailed:
        errors.append({"field": "checks", "key": "command", "reason": "invalid"})
        return None
    return json.dumps({"files": files or [], "command": command}, ensure_ascii=False)


def _criteria_value(value, errors: list[dict]) -> str | None:
    if not isinstance(value, dict):
        errors.append({"field": "criteria", "reason": "invalid_type"})
        return None
    for key in value:
        if key not in CRITERION_KEYS:
            errors.append({"field": "criteria", "key": key, "reason": "unknown"})
    kept = {}
    for key in CRITERION_KEYS:
        error = _text_error("criteria", value.get(key), SET_CRITERION_MAX)
        if error:
            errors.append({**error, "key": key})
        else:
            kept[key] = value[key].strip()
    return json.dumps(kept, ensure_ascii=False)


def _package_fields(data: dict, current: dict | None, errors: list[dict]) -> dict:
    """sample_files / criteria / checks to write: absent keys keep the current value, reset_package
    clears all three. A set ends up with files and criteria both fixed or neither; checks come
    only with them."""
    reset = data.get("reset_package")
    if reset is not None and not isinstance(reset, bool):
        errors.append({"field": "reset_package", "reason": "invalid_type"})
        return {}
    given = {name: data[name] for name in ("sample_files", "criteria", "checks") if data.get(name) is not None}
    if reset:
        for name in given:
            errors.append({"field": name, "reason": "conflict"})
        return {"sample_files": None, "criteria": None, "checks": None}
    out = {}
    if "sample_files" in given:
        out["sample_files"] = _files_value(given["sample_files"], errors)
    if "criteria" in given:
        out["criteria"] = _criteria_value(given["criteria"], errors)
    if "checks" in given:
        out["checks"] = _checks_value(given["checks"], errors)
    if given:
        for other in ("sample_files", "criteria"):
            if other not in given and (current or {}).get(other) is None:
                errors.append({"field": other, "reason": "required"})
    return out


def _set_fields(data: dict, own_id: str | None = None, current: dict | None = None,
                instruction_max: int = SET_INSTRUCTION_MAX) -> dict:
    """Validate and normalize one evaluation set. Every rejected field is reported (no early stop)
    so the dialog can show which field failed and why. Blank constraints are dropped before the
    count/length rules apply, the same way the dialog drops empty rows."""
    name, instruction, constraints = data.get("name"), data.get("instruction"), data.get("constraints")
    errors = [error for error in (_text_error("name", name, SET_NAME_MAX),
                                  _text_error("instruction", instruction, instruction_max)) if error]
    package = _package_fields(data, current, errors)
    kept: list[str] = []
    if constraints is None:
        constraints = []
    if not isinstance(constraints, list):
        errors.append({"field": "constraints", "reason": "invalid_type"})
    else:
        for index, item in enumerate(constraints):
            if not isinstance(item, str):
                errors.append({"field": "constraints", "index": index, "reason": "invalid_type"})
            elif len(item.strip()) > SET_CONSTRAINT_MAX:
                errors.append({"field": "constraints", "index": index, "reason": "too_long",
                               "max": SET_CONSTRAINT_MAX})
            elif item.strip():
                kept.append(item.strip())
        if len(kept) > SET_CONSTRAINTS_MAX:
            errors.append({"field": "constraints", "reason": "too_many", "max": SET_CONSTRAINTS_MAX})
    if errors:
        raise EvaluationError("evaluation_set_invalid", 422, errors=errors)
    name = name.strip()
    key = unicodedata.normalize("NFKC", name).casefold()
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    same = repo.get_set_by_name_hash(digest)
    if same is not None and same["set_id"] != own_id:
        raise EvaluationError("evaluation_set_name_conflict", 409)
    return {"name": name, "name_key": key, "name_key_hash": digest, "instruction": instruction.strip(),
            "constraints": json.dumps(kept, ensure_ascii=False), **package}


def create_set(data: dict, created_by: str | None) -> dict:
    row = _set_fields(data)
    row.update(set_id="aies_" + uuid.uuid4().hex, created_by=created_by)
    repo.create_set(row)
    return _set_public(repo.get_set(row["set_id"]))


def update_set(set_id: str, data: dict) -> dict:
    current = repo.get_set(set_id)
    if current is None:
        raise EvaluationError("evaluation_set_not_found", 404)
    instruction = data.get("instruction")
    # A set saved from an evaluation may hold a longer judge instruction; keeping it unchanged is allowed.
    kept = isinstance(instruction, str) and instruction.strip() == current["instruction"]
    row = _set_fields(data, set_id, current, TASK_INSTRUCTION_MAX if kept else SET_INSTRUCTION_MAX)
    after = {**current, **row}
    changed = (bool(data.get("reset_package"))
               or row["instruction"] != current["instruction"]
               or json.loads(row["constraints"]) != _set_constraints(current)
               or _set_files(after) != _set_files(current)
               or _set_criteria(after) != _set_criteria(current)
               or _set_checks(after) != _set_checks(current))
    repo.update_set(set_id, row, bump=changed)
    return _set_public(repo.get_set(set_id))


def delete_set(set_id: str) -> dict:
    if repo.get_set(set_id) is None:
        raise EvaluationError("evaluation_set_not_found", 404)
    repo.delete_set(set_id)
    return {"ok": True}
