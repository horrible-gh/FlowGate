"""Parse the judge's JSON replies into a task package and per-criterion scores.

``service`` re-exports every name defined here.
"""
from __future__ import annotations

import json
import logging
import re
import shlex
from pathlib import PurePosixPath

from flowgate.ai.evaluation.limits import (
    CHECK_COMMAND_MAX, CRITERION_KEYS, MAX_CONSTRAINTS, MAX_TASK_FILE_CHARS, MAX_TASK_FILES, TASK_INSTRUCTION_MAX,
    _PATH_PART, _StageFailed,
)

logger = logging.getLogger("flowgate.ai.evaluation.service")


def _json_object(text: str, required: str) -> dict:
    """First JSON object in a model reply that carries `required` (fences/prose tolerated)."""
    stripped = text.strip()
    candidates = [stripped]
    candidates += re.findall(r"```(?:json)?\s*(.*?)```", stripped, flags=re.S)
    for candidate in candidates:
        try:
            value = json.loads(candidate)
            if isinstance(value, dict) and required in value:
                return value
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", stripped):
        try:
            value, _ = decoder.raw_decode(stripped, match.start())
        except ValueError:
            continue
        if isinstance(value, dict) and required in value:
            return value
    # Shape only, never the reply itself: enough to tell empty / prose / cut-off apart.
    logger.warning("AI evaluation judge reply has no JSON object with %r: %d chars, starts %r, ends %r",
                   required, len(stripped), stripped[:1], stripped[-1:])
    raise _StageFailed("judge_output_invalid", "The judge reply did not contain the expected JSON object.")


def _text(value, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str) or (required and not value.strip()):
        raise _StageFailed("judge_output_invalid", "A required text field was missing.")
    return value.strip()[:limit]


def _safe_path(raw) -> str:
    if not isinstance(raw, str):
        raise _StageFailed("judge_output_invalid", "A task file path was not a string.")
    path = PurePosixPath(raw.strip().replace("\\", "/"))
    parts = path.parts
    if not parts or path.is_absolute() or len(parts) > 6 or not all(_PATH_PART.fullmatch(p) for p in parts):
        raise _StageFailed("judge_output_invalid", "A task file path was not a safe relative path.")
    return path.as_posix()


def _task_files(files) -> list[dict]:
    if not isinstance(files, list) or len(files) > MAX_TASK_FILES:
        raise _StageFailed("judge_output_invalid", "The task file list was invalid or too long.")
    seen, clean_files = set(), []
    for item in files:
        if not isinstance(item, dict):
            raise _StageFailed("judge_output_invalid", "A task file entry was not an object.")
        path = _safe_path(item.get("path"))
        content = item.get("content")
        if path in seen or not isinstance(content, str) or len(content) > MAX_TASK_FILE_CHARS:
            raise _StageFailed("judge_output_invalid", "A task file was duplicated, missing content or too large.")
        seen.add(path)
        clean_files.append({"path": path, "content": content})
    return clean_files


def _check_command(raw) -> str:
    """Only `python -m unittest ...` (or python3); the server runs it without a shell."""
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > CHECK_COMMAND_MAX:
        raise _StageFailed("judge_output_invalid", "The check command was missing or too long.")
    try:
        parts = shlex.split(raw.strip())
    except ValueError as exc:
        raise _StageFailed("judge_output_invalid", "The check command could not be parsed.") from exc
    if len(parts) < 3 or parts[0] not in ("python", "python3") or parts[1:3] != ["-m", "unittest"]:
        raise _StageFailed("judge_output_invalid", "The check command was not `python -m unittest ...`.")
    return raw.strip()


def _parse_checks(value) -> dict:
    if not isinstance(value, dict):
        raise _StageFailed("judge_output_invalid", "The judge did not write the checks.")
    files = _task_files(value.get("files"))
    if not files:
        raise _StageFailed("judge_output_invalid", "The judge wrote no check files.")
    return {"files": files, "command": _check_command(value.get("command"))}


def _parse_task(text: str, fixed: bool = False) -> dict:
    data = _json_object(text, "instruction")
    criteria = data.get("criteria")
    if not isinstance(criteria, dict):
        raise _StageFailed("judge_output_invalid", "The judge did not write the evaluation criteria.")
    clean_files = _task_files(data.get("files") or [])
    checks = _parse_checks(data.get("checks"))
    # A set's constraints replace the judge's list, so whatever the judge echoed is not checked.
    constraints = [] if fixed else (data.get("constraints") or [])
    if not isinstance(constraints, list) or len(constraints) > MAX_CONSTRAINTS:
        raise _StageFailed("judge_output_invalid", "The constraint list was invalid or too long.")
    return {
        "title": _text(data.get("title"), 200),
        "summary": _text(data.get("summary"), 1000),
        "instruction": _text(data.get("instruction"), TASK_INSTRUCTION_MAX),
        "files": clean_files,
        "constraints": [_text(item, 500) for item in constraints],
        "criteria": {key: _text(criteria.get(key), 1000) for key in CRITERION_KEYS},
        "checks": checks,
    }


def _parse_review(text: str) -> dict:
    data = _json_object(text, "scores")
    raw = data.get("scores")
    if not isinstance(raw, dict):
        raise _StageFailed("judge_output_invalid", "The judge did not return per-criterion scores.")
    scores = []
    for key in CRITERION_KEYS:
        item = raw.get(key)
        score = item.get("score") if isinstance(item, dict) else item
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 100:
            raise _StageFailed("judge_output_invalid", f"The score for {key} was missing or out of range.")
        rationale = item.get("rationale") if isinstance(item, dict) else None
        scores.append({"key": key, "score": int(round(score)),
                       "rationale": rationale.strip()[:4000] if isinstance(rationale, str) else None})
    return {"scores": scores, "review": _text(data.get("review"), 8000)}
