"""Run API request checks — pure, no I/O.

Each returns ``(value, errors)``; ``errors`` uses the the plan ``{"field", "reason"}`` shape.
A missing or empty body is allowed where every field is optional. a gate decision's
request key and expected round / settings version (``parse_gate_intent``).
"""
from __future__ import annotations

import re
from typing import Any, Optional

from flowgate.flow.graph.model.graph_model import NODE_KEY_MAX_LEN

RUN_REASON_MAX_LEN = 500
RUN_LIST_LIMIT_MIN = 1
RUN_LIST_LIMIT_MAX = 100
GATE_DECISIONS = ("confirm", "reject")
RUN_MODES = ("step", "full")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _body(body: Any) -> tuple[Optional[dict], list[dict]]:
    if body is None:
        return {}, []
    if not isinstance(body, dict):
        return None, [{"field": "body", "reason": "not_an_object"}]
    return body, []


def parse_start(body: Any) -> tuple[Optional[int], list[dict]]:
    """``{"revision_no": n | null}``; absent means the latest revision."""
    raw, errors = _body(body)
    if raw is None:
        return None, errors
    value = raw.get("revision_no")
    if value is not None and (not _is_int(value) or value < 1):
        return None, [{"field": "revision_no", "reason": "not_positive_integer_or_null"}]
    return value, []


def parse_mode(body: Any) -> tuple[Optional[str], list[dict]]:
    """``{"mode": "step" | "full" | null}`` of a run command (start / resume); absent
    means the run's own command (a new run: ``full``)."""
    raw, errors = _body(body)
    if raw is None:
        return None, errors
    value = raw.get("mode")
    if value is not None and value not in RUN_MODES:
        return None, [{"field": "mode", "reason": "not_one_of:" + ",".join(RUN_MODES)}]
    return value, []


def parse_subflow(body: Any) -> tuple[Optional[str], list[dict]]:
    """``{"subflow": "<node key of a subflow card>" | null}`` of a run command (start / resume): the command is for the
    cards inside that subflow only; absent: for the whole Flow."""
    raw, errors = _body(body)
    if raw is None:
        return None, errors
    value = raw.get("subflow")
    if value is None:
        return None, []
    if not isinstance(value, str) or not value.strip() or len(value) > NODE_KEY_MAX_LEN:
        return None, [{"field": "subflow", "reason": "not_a_node_key"}]
    return value, []


def parse_command_request_id(body: Any) -> tuple[Optional[str], list[dict]]:
    """Optional UUID v4. Normalize case, never infer an identity from other fields."""
    raw, errors = _body(body)
    if raw is None:
        return None, errors
    value = raw.get("command_request_id")
    if value is None:
        return None, []
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-4[0-9a-fA-F]{3}-[89aAbB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}", value):
        return None, [{"field": "command_request_id", "reason": "not_uuid_v4"}]
    return value.lower(), []


def parse_reason(body: Any) -> tuple[Optional[str], list[dict]]:
    """``{"reason": "…"}`` optional, at most ``RUN_REASON_MAX_LEN`` characters."""
    raw, errors = _body(body)
    if raw is None:
        return None, errors
    value = raw.get("reason")
    if value is None:
        return None, []
    if not isinstance(value, str):
        return None, [{"field": "reason", "reason": "not_a_string"}]
    if len(value) > RUN_REASON_MAX_LEN:
        return None, [{"field": "reason", "reason": "too_long"}]
    return value, []


def parse_gate_decision(body: Any) -> tuple[tuple[Optional[str], Optional[str]], list[dict]]:
    """``{"decision": "confirm" | "reject", "comment": "…"}``. ``comment`` is optional
    and has the stop / resume ``reason`` limit (``RUN_REASON_MAX_LEN``)."""
    raw, errors = _body(body)
    if raw is None:
        return (None, None), errors
    decision = raw.get("decision")
    if decision is None:
        errors.append({"field": "decision", "reason": "required"})
    elif decision not in GATE_DECISIONS:
        errors.append({"field": "decision", "reason": "not_one_of:" + ",".join(GATE_DECISIONS)})
    comment = raw.get("comment")
    if comment is not None and not isinstance(comment, str):
        errors.append({"field": "comment", "reason": "not_a_string"})
    elif comment is not None and len(comment) > RUN_REASON_MAX_LEN:
        errors.append({"field": "comment", "reason": "too_long"})
    if errors:
        return (None, None), errors
    return (decision, comment), []


GATE_REQUEST_ID_MAX_LEN = 128
GATE_ATTEMPT_ID_MAX_LEN = 64


def _text_field(raw: dict, name: str, limit: int, errors: list[dict]) -> Optional[str]:
    value = raw.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        errors.append({"field": name, "reason": "not_a_string"})
    elif not value.strip() or value != value.strip() or any(ord(c) < 32 for c in value):
        errors.append({"field": name, "reason": "invalid_format"})
    elif len(value) > limit:
        errors.append({"field": name, "reason": "too_long"})
    else:
        return value
    return None


def parse_gate_intent(body: Any) -> tuple[dict, list[dict]]:
    """the optional fields a new client adds to a gate decision —
    ``request_id`` (the idempotency key of the request), ``expected_attempt_id`` and ``expected_settings_version``
    (the gate round and the settings version the screen was drawn from). An old client sends none of them. A body
    that is no object is ``parse_gate_decision``'s error, not repeated here."""
    if not isinstance(body, dict):
        return {}, []
    errors: list[dict] = []
    request_id = _text_field(body, "request_id", GATE_REQUEST_ID_MAX_LEN, errors)
    attempt_id = _text_field(body, "expected_attempt_id", GATE_ATTEMPT_ID_MAX_LEN, errors)
    version = body.get("expected_settings_version")
    if version is not None and (not _is_int(version) or version < 0):
        errors.append({"field": "expected_settings_version", "reason": "not_a_version"})
        version = None
    if errors:
        return {}, errors
    return {"request_id": request_id, "expected_attempt_id": attempt_id, "expected_settings_version": version}, []


def parse_command_seq(raw: Optional[str]) -> tuple[Optional[int], list[dict]]:
    """the command result's ``command_seq`` — a positive integer (the event sequence of the
    command's start), or absent (the run's latest command)."""
    if raw is None:
        return None, []
    text = str(raw).strip()
    if not (text.isascii() and text.isdigit()) or int(text) < 1:
        return None, [{"field": "command_seq", "reason": "not_positive_integer"}]
    return int(text), []


def parse_page(limit: Optional[str], offset: Optional[str]) -> tuple[tuple[int, int], list[dict]]:
    """``limit`` 1~100 (default 20), ``offset`` ≥ 0 (default 0)."""
    errors: list[dict] = []
    values = []
    for name, raw, default, low, high in (("limit", limit, 20, RUN_LIST_LIMIT_MIN, RUN_LIST_LIMIT_MAX),
                                          ("offset", offset, 0, 0, None)):
        if raw is None:
            values.append(default)
            continue
        text = str(raw).strip()
        if not (text.isascii() and text.isdigit()) or int(text) < low or (high is not None and int(text) > high):
            errors.append({"field": name, "reason": f"out_of_range:{low}-{high}" if high else "negative_or_not_integer"})
            values.append(default)
            continue
        values.append(int(text))
    return (values[0], values[1]), errors
