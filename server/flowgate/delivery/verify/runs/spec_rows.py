"""Case mapping, the overall verdict, stored case rows, and the shapes of remarks and evidence tags."""
from __future__ import annotations

import json
from typing import Any, Iterable, Optional

from flowgate.delivery.verify.runs.spec_normalize import _clip, normalize_result_by
from flowgate.delivery.verify.runs.spec_terms import (
    CASE_RESULTS, CASE_REVIEW_KEYS, EVIDENCE_TAG_KINDS, MAX_EVIDENCE_PER_RESULT, MAX_REMARK_CHARS,
    MAX_REMARK_REPLY_CHARS, REMARK_AUTHOR_KINDS, REMARK_PHASES, REMARK_STATES, SpecResultError, case_check,
    case_execution_of, case_id_key, case_result_of, case_review_result_of, check_of_mode, merged_content,
    normalize_case_id,
)


# ── Mapping and overall ──────────────────────────────────────────────────────────

_SEVERITY = {"FAIL": 3, "BLOCKED": 2, "NOT_RUN": 1, "PASS": 0}


def map_results(spec_cases: list[dict], results: list[dict], *,
                previous: Optional[dict] = None, previous_run_id: Optional[str] = None,
                basis_id: Optional[str] = None) -> dict:
    """Map results onto TS cases by explicit Case ID.

    * a TS case with no result → NOT_RUN (or the previous submission's verdict, carried
      forward with its original evidence, when ``previous`` is given);
    * each case result keeps the Basis it was made on (``basis_id``): a result of this
      submission gets ``basis_id``, a carried one keeps its own;
    * a result whose Case ID is absent from the TS (or missing) → ``unmapped``;
    * more than one result for one case in the same submission → ``conflicts``; the case
      becomes FAIL if any of them failed, otherwise BLOCKED — a gate never passes on an
      ambiguous mapping.
    """
    by_key: dict[str, list[dict]] = {}
    unmapped: list[dict] = []
    spec_keys = {case_id_key(case["case_id"]): case for case in spec_cases}
    for result in results:
        key = case_id_key(result.get("case_id") or "") if result.get("case_id") else ""
        if not key or key not in spec_keys:
            unmapped.append({
                "case_id": result.get("case_id"),
                "status": result.get("status"),
                "source_name": result.get("source_name"),
                "actual": result.get("actual"),
                "origin": result.get("origin"),
                "reason": "missing_case_id" if not key else "unknown_case_id",
            })
            continue
        by_key.setdefault(key, []).append(result)

    previous = previous or {}
    rows: list[dict] = []
    conflicts: list[dict] = []
    for case in spec_cases:
        key = case_id_key(case["case_id"])
        mapped = by_key.get(key, [])
        base = {
            "case_id": case["case_id"],
            "title": case.get("title") or "",
            "category": case.get("category"),
            "requirement": case.get("requirement") or "",
            "required": bool(case.get("required")),
            "precondition": case.get("precondition") or "",
            "input": case.get("input") or "",
            "procedure": case.get("procedure") or "",
            "expected": case.get("expected") or "",
            "check_points": case.get("check_points") or "",
            "automation_ref": case.get("automation_ref") or "",
            "run_command": case.get("run_command") or "",
            "spec_execution_mode": case.get("execution_mode"),
            "content": merged_content(case),
            "check": case_check(case)[0] or None,
            "checker": case_check(case)[1],
            "skip_reason": "",
            "result_by": None,
            # a case recorded (again) here is not judged yet: its review result starts over
            "review_result": "not_run",
            "review_note": "",
            "reviewed_by": None,
            "reviewed_at": None,
        }
        if len(mapped) == 1:
            result = mapped[0]
            rows.append({
                **base,
                "status": result["status"],
                "skip_reason": result.get("skip_reason") or "",
                "result_by": result.get("result_by"),
                "actual": result.get("actual") or "",
                "evidence": result.get("evidence") or [],
                "defect_ref": result.get("defect_ref") or "",
                "execution_mode": result.get("execution_mode") or case.get("execution_mode"),
                "checked_by": result.get("checked_by") or "",
                "checked_at": result.get("checked_at") or "",
                "note": result.get("note") or "",
                "source_name": result.get("source_name") or "",
                "source_identity": result.get("source_identity") or {},
                "result_origin": result.get("origin") or "payload",
                "mapping_conflict": False,
                "result_count": 1,
                "carried_from_run_id": None,
                "basis_id": basis_id,
            })
            continue
        if len(mapped) > 1:
            worst = max(mapped, key=lambda r: _SEVERITY.get(r["status"], 0))
            status = "FAIL" if worst["status"] == "FAIL" else "BLOCKED"
            conflicts.append({
                "case_id": case["case_id"],
                "result_count": len(mapped),
                "statuses": [r["status"] for r in mapped],
                "source_names": [r.get("source_name") for r in mapped],
            })
            evidence: list[dict] = []
            for r in mapped:
                evidence.extend(r.get("evidence") or [])
            rows.append({
                **base,
                "status": status,
                "actual": "; ".join(
                    f"[{r['status']}] {r.get('source_name') or '-'}: {r.get('actual') or ''}".strip()
                    for r in mapped
                ),
                "evidence": evidence[:MAX_EVIDENCE_PER_RESULT],
                "defect_ref": next((r.get("defect_ref") for r in mapped if r.get("defect_ref")), ""),
                "execution_mode": worst.get("execution_mode") or case.get("execution_mode"),
                "checked_by": worst.get("checked_by") or "",
                "checked_at": worst.get("checked_at") or "",
                "note": "mapping_conflict",
                "source_name": ", ".join(r.get("source_name") or "-" for r in mapped),
                "source_identity": worst.get("source_identity") or {},
                "result_origin": "conflict",
                "mapping_conflict": True,
                "result_count": len(mapped),
                "carried_from_run_id": None,
                "basis_id": basis_id,
            })
            continue
        carried = previous.get(key)
        if carried is not None:
            rows.append({
                **base,
                **{k: carried.get(k) for k in (
                    "status", "actual", "evidence", "defect_ref", "execution_mode",
                    "checked_by", "checked_at", "note", "source_name", "source_identity",
                    "mapping_conflict", "result_count", "skip_reason", "result_by", "basis_id",
                    *CASE_REVIEW_KEYS,
                )},
                "result_origin": "carried",
                "carried_from_run_id": carried.get("carried_from_run_id") or previous_run_id,
            })
            continue
        rows.append({
            **base,
            "status": "NOT_RUN",
            "actual": "",
            "evidence": [],
            "defect_ref": "",
            "execution_mode": case.get("execution_mode"),
            "checked_by": "",
            "checked_at": "",
            "note": "",
            "source_name": "",
            "source_identity": {},
            "result_origin": "missing",
            "mapping_conflict": False,
            "result_count": 0,
            "carried_from_run_id": None,
            "basis_id": None,
        })
    return {"cases": rows, "unmapped": unmapped, "conflicts": conflicts}


def case_basis_stale(row: dict, basis_id: Optional[str]) -> bool:
    """A recorded case result made on another Basis than ``basis_id`` (the source now).

    A case with no result (``missing``) is not stale, and with no Basis to compare
    (``basis_id`` None: no worktree or not measured) nothing is stale.
    """
    if not basis_id or row.get("result_origin") == "missing":
        return False
    return (row.get("basis_id") or None) != basis_id


def fill_case_basis(rows: list[dict], record_basis_id: Optional[str]) -> list[dict]:
    """A recorded row stored before per-case Bases was made on its record's Basis."""
    for row in rows:
        if not row.get("basis_id") and row.get("result_origin") != "missing":
            row["basis_id"] = record_basis_id
    return rows


def current_source_rows(rows: list[dict], basis_id: Optional[str]) -> list[dict]:
    """The rows as a verdict on the source ``basis_id``: a stale case result counts as NOT_RUN.

    The stored rows keep their own verdict (shown as the previous result); only the
    overall and the gate read this view, so an old source's PASS never opens the gate.
    """
    return [{**row, "status": "NOT_RUN"} if case_basis_stale(row, basis_id) else row
            for row in rows]


def record_rows_on_source(stored_cases: Iterable[dict], record_basis_id: Optional[str]) -> list[dict]:
    """A stored record's case rows as a verdict on the source the record was made on.

    What the record's completion and its follow-up result entry read, never the stored
    status alone: a result carried from another source (its own ``basis_id``) counts as
    NOT_RUN here, as it does in the record's overall. A row stored before per-case Bases
    was made on the record's Basis.
    """
    rows = fill_case_basis([stored_case_to_row(stored) for stored in stored_cases], record_basis_id)
    return current_source_rows(rows, record_basis_id)


def _counts(rows: list[dict]) -> dict:
    counts = {"total": len(rows), "pass": 0, "fail": 0, "blocked": 0, "not_run": 0}
    for row in rows:
        counts[str(row.get("status") or "NOT_RUN").lower()] = (
            counts.get(str(row.get("status") or "NOT_RUN").lower(), 0) + 1
        )
    return counts


def compute_overall(rows: list[dict]) -> dict:
    """Server-authoritative verdict, computed from REQUIRED cases only.

    required FAIL → FAIL; else required BLOCKED → BLOCKED; else required NOT_RUN → NOT_RUN
    (gate blocked); else PASS. Optional cases are counted and shown but never move the gate.
    An all-optional specification has no blocking cases; an
    empty row list is never PASS.
    """
    required = [row for row in rows if row.get("required")]
    statuses = {row.get("status") for row in required}
    if not required:
        overall = "PASS" if rows else "NOT_RUN"
    elif "FAIL" in statuses:
        overall = "FAIL"
    elif "BLOCKED" in statuses:
        overall = "BLOCKED"
    elif "NOT_RUN" in statuses:
        overall = "NOT_RUN"
    else:
        overall = "PASS"
    optional = [row for row in rows if not row.get("required")]
    return {
        "overall": overall,
        "gate_passed": overall == "PASS",
        "counts": _counts(rows),
        "required_counts": _counts(required),
        "optional_counts": _counts(optional),
    }


def gate_error_code(overall: str) -> Optional[str]:
    return {
        "PASS": None,
        "FAIL": None,  # failure-origin owns the error column for a FAIL
        "BLOCKED": "spec_blocked",
        "NOT_RUN": "spec_required_not_run",
    }.get(overall)


# ── Stored row <-> case dict ─────────────────────────────────────────────────────

_CASE_META_KEYS = (
    "category", "requirement", "required", "precondition", "input", "procedure",
    "check_points", "automation_ref", "run_command", "spec_execution_mode", "evidence",
    "defect_ref", "execution_mode", "checked_by", "checked_at", "note", "source_name", "source_identity",
    "result_origin", "mapping_conflict", "result_count", "carried_from_run_id",
    "content", "check", "checker", "skip_reason", "result_by", "basis_id",
    *CASE_REVIEW_KEYS,
)


def case_row_to_meta(row: dict) -> str:
    return json.dumps({key: row.get(key) for key in _CASE_META_KEYS}, ensure_ascii=False)


def stored_case_to_row(stored: dict) -> dict:
    try:
        meta = json.loads(stored.get("case_meta") or "{}")
    except (TypeError, ValueError):
        meta = {}
    row = {
        "case_id": stored.get("case_no"),
        "title": stored.get("case_title") or "",
        "expected": stored.get("expect") or "",
        "status": stored.get("case_status") or "NOT_RUN",
        "actual": stored.get("actual") or "",
        **{key: meta.get(key) for key in _CASE_META_KEYS},
    }
    # A row stored before the F81 fields reads them from what it has.
    if not row.get("check"):
        row["check"], who = check_of_mode(row.get("spec_execution_mode") or row.get("execution_mode"))
        row["checker"] = row.get("checker") or who
    if row.get("content") is None:
        row["content"] = merged_content(row)
    row["skip_reason"] = row.get("skip_reason") or ""
    row["result"] = case_result_of(row["status"])
    row["result_by"] = normalize_result_by(row.get("result_by"))
    row["execution"] = case_execution_of(row["status"], row["skip_reason"])
    row["review_result"] = case_review_result_of(row.get("review_result"))
    row["review_note"] = row.get("review_note") or ""
    return row


def case_result_counts(rows: Iterable[dict]) -> dict:
    """The scenario list's tally in the case-result words (the report's own numbers)."""
    counts = {"total": 0, **{word: 0 for word in CASE_RESULTS}}
    for row in rows:
        counts["total"] += 1
        counts[case_result_of(row.get("status"))] += 1
    return counts


# ── Remarks and evidence tags: shapes only ───────────────────────────────────────


def normalize_remark(raw: Any, *, author_kind: str, author_name: str,
                     default_phase: str = "case_write") -> dict:
    """Validate a new remark. Raises SpecResultError (``invalid_remark``)."""
    row = raw if isinstance(raw, dict) else {}
    text = str(row.get("text") or "").strip()
    if not text:
        raise SpecResultError("invalid_remark", "A remark needs its text.")
    if len(text) > MAX_REMARK_CHARS:
        raise SpecResultError("invalid_remark", f"A remark is at most {MAX_REMARK_CHARS} characters.")
    phase = str(row.get("phase") or default_phase).strip().lower()
    if phase not in REMARK_PHASES:
        raise SpecResultError(
            "invalid_remark", f"phase must be one of {', '.join(REMARK_PHASES)} (got '{phase}').")
    kind = str(author_kind or "").strip().lower()
    if kind not in REMARK_AUTHOR_KINDS:
        raise SpecResultError(
            "invalid_remark", f"author kind must be one of {', '.join(REMARK_AUTHOR_KINDS)}.")
    return {"text": text, "phase": phase, "author_kind": kind,
            "author_name": _clip(author_name or "", 200)}


def normalize_remark_state(raw: Any) -> str:
    state = str(raw or "").strip().lower()
    if state not in REMARK_STATES:
        raise SpecResultError(
            "invalid_remark", f"state must be one of {', '.join(REMARK_STATES)} (got '{state}').")
    return state


def normalize_remark_reply(raw: Any) -> str:
    """The AI's one-line answer to a remark (newlines folded)."""
    return _clip(" ".join(str(raw or "").split()), MAX_REMARK_REPLY_CHARS)


def shape_remark(row: dict) -> dict:
    """A stored remark as the API answers it."""
    return {
        "remark_id": row.get("remark_id"),
        "case_id": row.get("case_id"),
        "text": row.get("body") or "",
        "phase": row.get("phase"),
        "state": row.get("state") or "open",
        "author": {"kind": row.get("author_kind"), "name": row.get("author_name") or ""},
        "ai_reply": row.get("ai_reply") or None,
        "resolved_by": (row.get("ai_reply") or None) if row.get("state") == "resolved" else None,
        "created_at": row.get("created_at"),
        "resolved_at": row.get("resolved_at"),
        "updated_at": row.get("updated_at"),
    }


def remark_counts(remarks: Iterable[dict]) -> dict:
    """``{case key: {"open": n, "resolved": m}}`` of shaped or stored remarks."""
    out: dict[str, dict] = {}
    for remark in remarks:
        entry = out.setdefault(case_id_key(remark.get("case_id") or ""), {"open": 0, "resolved": 0})
        entry["resolved" if remark.get("state") == "resolved" else "open"] += 1
    return out


def normalize_evidence_tag(raw: Any) -> dict:
    """The ``test_evidence`` meta of a flow attachment: case, kind and which attempt.

    ``{"case_id": "TC-001", "kind": "input" | "log" | "output", "attempt": 1}``. Raises
    SpecResultError (``invalid_evidence_tag``).
    """
    row = raw if isinstance(raw, dict) else {}
    case_id = normalize_case_id(str(row.get("case_id") or ""))
    kind = str(row.get("kind") or "").strip().lower()
    attempt = row.get("attempt", 1)
    if not case_id:
        raise SpecResultError("invalid_evidence_tag", "An evidence tag needs its case_id.")
    if kind not in EVIDENCE_TAG_KINDS:
        raise SpecResultError(
            "invalid_evidence_tag",
            f"kind must be one of {', '.join(EVIDENCE_TAG_KINDS)} (got '{kind}').")
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
        raise SpecResultError("invalid_evidence_tag", "attempt must be an integer from 1.")
    return {"case_id": case_id, "kind": kind, "attempt": attempt}


def evidence_counts(tags: Iterable[dict]) -> dict:
    """``{case key: {"input": n, "log": n, "output": n, "total": n}}`` of each case's latest attempt."""
    latest: dict[str, int] = {}
    kept: list[dict] = []
    for tag in tags:
        try:
            item = normalize_evidence_tag(tag)
        except SpecResultError:
            continue
        key = case_id_key(item["case_id"])
        latest[key] = max(latest.get(key, 0), item["attempt"])
        kept.append(item)
    out: dict[str, dict] = {}
    for item in kept:
        key = case_id_key(item["case_id"])
        if item["attempt"] != latest[key]:
            continue
        entry = out.setdefault(key, {**{kind: 0 for kind in EVIDENCE_TAG_KINDS}, "total": 0})
        entry[item["kind"]] += 1
        entry["total"] += 1
    return out


def load_result_meta(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}
