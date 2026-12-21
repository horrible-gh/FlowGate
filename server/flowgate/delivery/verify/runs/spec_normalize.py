"""Result normalisation of the specification TS model: explicit result payloads, JUnit XML and result actors."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any, Optional

from flowgate.delivery.verify.runs.spec_terms import (
    CASE_RESULTS, EVIDENCE_KINDS, EXECUTION_MODES, MAX_EVIDENCE_PER_RESULT, MAX_FIELD_CHARS, MAX_JUNIT_BYTES,
    MAX_RESULTS, RESULT_ACTOR_KINDS, STATUSES, SpecResultError, _JUNIT_ID_RE, _err, mode_of_check,
    normalize_case_id, status_of_case_result,
)


# ── Result normalisation ──────────────────────────────────────────────────────────


def _clip(value: Any, limit: int = MAX_FIELD_CHARS) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def normalize_status(raw: Any) -> Optional[str]:
    word = str(raw or "").strip().upper().replace("-", "_").replace(" ", "_")
    aliases = {
        "PASS": "PASS", "PASSED": "PASS", "OK": "PASS", "SUCCESS": "PASS",
        "FAIL": "FAIL", "FAILED": "FAIL", "FAILURE": "FAIL", "ERROR": "FAIL",
        "BLOCKED": "BLOCKED", "BLOCK": "BLOCKED",
        "NOT_RUN": "NOT_RUN", "NOTRUN": "NOT_RUN", "SKIPPED": "NOT_RUN", "SKIP": "NOT_RUN",
        "NOT_EXECUTED": "NOT_RUN",
    }
    return aliases.get(word)


def _normalize_source_identity(raw: Any) -> dict:
    if not isinstance(raw, dict):
        return {}
    keys = (
        "bundle_id", "bundle_hash", "git_revision", "tree", "worktree", "branch",
        "runner", "runner_version", "tool", "tool_version", "executed_at", "ci_url",
        # Basis identity; bundle_sha256 is read only from v2 rows recorded before
        # removed Source Bundle (stored results stay as written).
        "kind", "basis_id", "content_fingerprint", "bundle_sha256", "exclusion_policy_version",
    )
    return {key: _clip(raw.get(key), 500) for key in keys if raw.get(key) not in (None, "")}


def normalize_source_identity(raw: Any) -> dict:
    """Public form of the submission-level source identity filter."""
    return _normalize_source_identity(raw)


def _normalize_evidence(raw: Any, case_ref: str, errors: list[dict]) -> list[dict]:
    if raw in (None, ""):
        return []
    items = raw if isinstance(raw, list) else [raw]
    out: list[dict] = []
    for item in items[:MAX_EVIDENCE_PER_RESULT]:
        if isinstance(item, str):
            item = {"kind": "text", "value": item}
        if not isinstance(item, dict):
            errors.append(_err("invalid_evidence", f"{case_ref}: evidence items must be objects.",
                               case_id=case_ref, field="evidence"))
            continue
        kind = str(item.get("kind") or "text").strip().lower()
        if kind not in EVIDENCE_KINDS:
            errors.append(_err(
                "invalid_evidence",
                f"{case_ref}: evidence kind must be one of {', '.join(EVIDENCE_KINDS)}.",
                case_id=case_ref, field="evidence",
            ))
            continue
        value = item.get("value") if item.get("value") is not None else item.get("ref")
        if value in (None, ""):
            errors.append(_err("invalid_evidence", f"{case_ref}: evidence value is empty.",
                               case_id=case_ref, field="evidence"))
            continue
        entry = {"kind": kind, "value": _clip(value)}
        if item.get("label"):
            entry["label"] = _clip(item.get("label"), 200)
        out.append(entry)
    return out


def normalize_results(raw_results: Any, *, submitted_by: str, now: str,
                      default_source_identity: Optional[dict] = None,
                      default_origin: str = "payload",
                      actor_kind: Optional[str] = None) -> list[dict]:
    """Validate an explicit result payload. Raises SpecResultError listing every problem."""
    if raw_results in (None, ""):
        return []
    if not isinstance(raw_results, list):
        raise SpecResultError("invalid_results", "results must be a list.")
    if len(raw_results) > MAX_RESULTS:
        raise SpecResultError("invalid_results", f"At most {MAX_RESULTS} results per submission.")
    base_identity = _normalize_source_identity(default_source_identity)
    errors: list[dict] = []
    out: list[dict] = []
    for index, item in enumerate(raw_results, start=1):
        ref = f"results[{index}]"
        if not isinstance(item, dict):
            errors.append(_err("invalid_result", f"{ref}: each result must be an object."))
            continue
        raw_id = item.get("case_id")
        case_id = normalize_case_id(str(raw_id)) if raw_id not in (None, "") else ""
        # ``result`` (not_run / pass / fail / skip) is the case result as the case
        # window records it; it wins over ``status`` and a skip must say why.
        raw_result = item.get("result")
        skip_reason = _clip(item.get("skip_reason"), 500).strip()
        if raw_result not in (None, ""):
            status = status_of_case_result(raw_result)
            if status is None:
                errors.append(_err(
                    "invalid_status",
                    f"{ref}: result must be one of {', '.join(CASE_RESULTS)} (got {raw_result!r}).",
                    case_id=case_id or None, field="result",
                ))
                continue
            if status == "BLOCKED" and not skip_reason:
                errors.append(_err(
                    "skip_reason_required", f"{ref}: a skipped case needs a one-line skip_reason.",
                    case_id=case_id or None, field="skip_reason",
                ))
                continue
        else:
            status = normalize_status(item.get("status"))
            if status is None:
                errors.append(_err(
                    "invalid_status",
                    f"{ref}: status must be one of {', '.join(STATUSES)} (got {item.get('status')!r}).",
                    case_id=case_id or None, field="status",
                ))
                continue
        mode = item.get("execution_mode")
        mode = str(mode).strip().lower() if mode not in (None, "") else None
        if mode is None and item.get("check") not in (None, ""):
            mode = mode_of_check(item.get("check"), item.get("checker"))
        if mode is not None and mode not in EXECUTION_MODES:
            errors.append(_err("invalid_execution_mode",
                               f"{ref}: execution_mode must be one of {', '.join(EXECUTION_MODES)}.",
                               case_id=case_id or None, field="execution_mode"))
            continue
        evidence = _normalize_evidence(item.get("evidence"), case_id or ref, errors)
        identity = {**base_identity, **_normalize_source_identity(item.get("source_identity"))}
        out.append({
            "case_id": case_id or None,
            "status": status,
            "actual": _clip(item.get("actual")),
            "evidence": evidence,
            "defect_ref": _clip(item.get("defect_ref") or item.get("reference"), 500),
            "execution_mode": mode,
            "checked_by": _clip(item.get("checked_by") or submitted_by, 200),
            "checked_at": _clip(item.get("checked_at") or now, 64),
            "note": _clip(item.get("note")),
            "skip_reason": skip_reason if status == "BLOCKED" else "",
            "result_by": normalize_result_by(
                item.get("result_by"), default_kind=actor_kind,
                default_name=item.get("checked_by") or submitted_by),
            "source_name": _clip(item.get("source_name") or item.get("test_name"), 500),
            "source_identity": identity,
            "origin": default_origin,
        })
    if errors:
        raise SpecResultError(
            "invalid_results", "; ".join(e["message"] for e in errors[:10]), errors
        )
    return out


def normalize_result_by(raw: Any, *, default_kind: Optional[str] = None,
                        default_name: Any = None) -> Optional[dict]:
    """Who recorded a case result: ``{"kind": "ai" | "human", "name": <shown name>}``.

    ``None`` when neither the item nor the caller says who (an imported report).
    """
    row = raw if isinstance(raw, dict) else {}
    kind = str(row.get("kind") or default_kind or "").strip().lower()
    if kind not in RESULT_ACTOR_KINDS:
        return None
    name = _clip(row.get("name") or default_name or "", 200).strip() or None
    result = {"kind": kind, "name": name,
              **{key: row[key] for key in ("id", "at") if key in row}}
    if kind == "human":
        from uuid import UUID
        try:
            UUID(name or "")
            legacy_id = name
        except (ValueError, TypeError):
            legacy_id = None
        if legacy_id or (not name and row.get("id")):
            result["id"] = row.get("id") or legacy_id
            result["name"] = human_result_by(result["id"]).get("name")
    return result


def human_result_by(user_id: str, *, at: Optional[str] = None) -> dict:
    """Resolve a recorder from the authenticated user, never from a claimed label."""
    from flowgate.account.identity.repository import users
    user = users.get_by_id(user_id) or {}
    name = str(user.get("display_name") or user.get("username") or "").strip() or None
    from uuid import UUID
    try:
        UUID(name or "")
        name = None
    except (ValueError, TypeError):
        pass
    result = {"kind": "human", "id": user_id, "name": name}
    if at is not None:
        result["at"] = at
    return result


def chat_caller(run: Optional[dict]) -> Optional[dict]:
    """A run or result record made through a chat names the person who called that chat.

    ``{"via": "chat", "id": <runner_id>, "name": <shown name>}`` for ``triggered_via == "chat"`` (the runner of such a
    record is the chat's caller); None for every other path (the screen, a card AI, a server chain). The name comes
    from the user record like a person's ``result_by``; without one the ID is shown instead.
    """
    if not run or run.get("triggered_via") != "chat":
        return None
    runner_id = str(run.get("runner_id") or "").strip()
    name = human_result_by(runner_id).get("name") if runner_id else None
    return {"via": "chat", "id": runner_id or None, "name": name or runner_id or None}


def chat_caller_line(run: Optional[dict], template: str) -> list[str]:
    """The report line naming the chat caller of ``run`` (``template`` holds ``{name}``); no line otherwise."""
    caller = chat_caller(run)
    return [template.format(name=caller["name"] or "-")] if caller else []


def parse_junit_xml(xml_text: str, *, submitted_by: str, now: str,
                    default_source_identity: Optional[dict] = None) -> list[dict]:
    """JUnit XML adapter (pytest ``--junitxml``, Vitest/Jest junit reporters, Maven …).

    Case ID linkage, first match wins: a ``flowgate.case_id`` (or ``case_id``) property on
    the testcase, then a ``TC-<n>`` / ``TC_<n>`` token in the test name, then in the class
    name. A testcase with no Case ID is kept with ``case_id=None`` so the mapping step can
    report it as an unmapped result instead of dropping it.
    """
    if not isinstance(xml_text, str) or not xml_text.strip():
        raise SpecResultError("invalid_junit_xml", "junit_xml is empty.")
    if len(xml_text.encode("utf-8")) > MAX_JUNIT_BYTES:
        raise SpecResultError("invalid_junit_xml", f"junit_xml exceeds {MAX_JUNIT_BYTES} bytes.")
    if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        # Entity declarations are how XML bombs and external-entity reads are built; a
        # test report never needs them.
        raise SpecResultError("invalid_junit_xml", "DOCTYPE/ENTITY declarations are not allowed.")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise SpecResultError("invalid_junit_xml", f"junit_xml is not well-formed XML: {exc}") from exc

    base_identity = _normalize_source_identity(default_source_identity)
    results: list[dict] = []
    for testcase in root.iter("testcase"):
        if len(results) >= MAX_RESULTS:
            break
        name = testcase.get("name") or ""
        classname = testcase.get("classname") or ""
        props = {
            (prop.get("name") or "").strip(): (prop.get("value") or "").strip()
            for prop in testcase.iter("property")
        }
        case_id = props.get("flowgate.case_id") or props.get("case_id") or ""
        if not case_id:
            for source in (name, classname):
                match = _JUNIT_ID_RE.search(source)
                if match:
                    case_id = f"TC-{match.group(1)}"
                    break
        failure = testcase.find("failure")
        error = testcase.find("error")
        skipped = testcase.find("skipped")
        if failure is not None or error is not None:
            node = failure if failure is not None else error
            status = "FAIL"
            actual = " ".join(
                part for part in (node.get("message") or "", (node.text or "").strip()) if part
            )
        elif skipped is not None:
            status = "NOT_RUN"
            actual = skipped.get("message") or "skipped"
        else:
            status = "PASS"
            actual = "passed"
        source_name = f"{classname}::{name}" if classname else name
        evidence = [{
            "kind": "structured",
            "value": _clip(f"junit {source_name} status={status} time={testcase.get('time') or '-'}s"),
        }]
        system_out = testcase.find("system-out")
        if system_out is not None and (system_out.text or "").strip():
            evidence.append({"kind": "log", "value": _clip(system_out.text.strip()[-2000:])})
        results.append({
            "case_id": normalize_case_id(case_id) or None,
            "status": status,
            "actual": _clip(actual),
            "evidence": evidence,
            "defect_ref": "",
            "execution_mode": "automated",
            "checked_by": _clip(submitted_by, 200),
            "checked_at": now,
            "note": "",
            "source_name": _clip(source_name, 500),
            "source_identity": dict(base_identity),
            "origin": "junit_xml",
        })
    if not results:
        raise SpecResultError("invalid_junit_xml", "junit_xml contains no <testcase> element.")
    return results
