"""Record the scenario at a card's stage opening and compare it with the run's revision."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Optional

import sqlalchemy as sa

from flowgate.delivery.verify.runs.run_state import (
    _read_doc_content_or_empty, db_docs, logger, now_iso, storage_paths, test_spec_service,
)
from flowgate.infra.db import tables

_a = tables.graph_node_attempts.c
_e = tables.events.c


# a one-stage test card (no ``scenario_pre_approval``) takes the scenario it finds at the start of its write-and-run
# stage. The stage start is recorded on the scenario (a document event, ``record_scenario_stage_start``); the server report
# compares the scenario of that moment with the revision the run used and lists the changed / added / removed cases with
# the reasons the work AI left as case remarks (``<kind>: <reason>``). No section when the stage started without cases.
SCENARIO_STAGE_EVENT = "scenario_stage_started"
SCENARIO_CHANGE_KINDS = ("scenario_fix", "expected_change")
_SCENARIO_CHANGE_RE = re.compile(r"^\s*\[?\s*(scenario_fix|expected_change)\s*\]?\s*[:：\-—]?\s*(.*)$",
                                 re.IGNORECASE | re.DOTALL)
# The display order of a case's fields. Every field ``parse_spec`` gives a case is compared (``_scenario_case_fields``):
# ``execution_mode`` decides how an earlier case (written without ``check``) runs and is checked; a field not listed
# here (a later addition to the case grammar) is compared too, after these.
_SCENARIO_CASE_FIELDS = ("title", "category", "requirement", "precondition", "content", "input", "procedure",
                         "expected", "check", "checker", "execution_mode", "check_points", "required", "run_command",
                         "run_cwd", "automation_ref", "timeout_sec", "test_assets")
_SCENARIO_VALUE_CHARS = 300

_SCENARIO_CHANGE_STRINGS = {
    "ko": {
        "heading": "## 시나리오 변경",
        "basis": "> 단계 시작 리비전 {start} → 실행 리비전 {run}. 단계를 시작할 때 있던 케이스와 실행에 쓰인 케이스를 비교했다.",
        "header": "| Case | 변경 | 바뀐 항목 | 사유 |",
        "changed": "바뀜", "added": "추가", "removed": "삭제",
        "scenario_fix": "시나리오 오류를 바로잡음", "expected_change": "기대값을 바꿈", "untagged": "구분 없음",
        "no_reason": "사유 없음",
        "details_heading": "케이스별 변경 내용 (바뀜: 시작 값 → 실행 값, 추가: 실행 값, 삭제: 시작 값):",
        "none": "- 바뀐 케이스 없음",
        "unreadable": "- 단계 시작 리비전 {start}의 본문을 읽지 못해 비교하지 못했다",
    },
    "en": {
        "heading": "## Scenario Changes",
        "basis": "> Stage start revision {start} → run revision {run}. The cases present when the stage started are compared "
                 "with the cases the run used.",
        "header": "| Case | Change | Changed fields | Reason |",
        "changed": "changed", "added": "added", "removed": "removed",
        "scenario_fix": "corrected a scenario error", "expected_change": "changed the expected result",
        "untagged": "kind not given",
        "no_reason": "no reason given",
        "details_heading": "Changes per case (changed: start value → run value, added: run value, removed: start value):",
        "none": "- no case changed",
        "unreadable": "- the body of stage start revision {start} could not be read; not compared",
    },
    "ja": {
        "heading": "## シナリオ変更",
        "basis": "> 段階開始リビジョン {start} → 実行リビジョン {run}。段階開始時にあったケースと実行に使われたケースを比較した。",
        "header": "| Case | 変更 | 変更項目 | 理由 |",
        "changed": "変更", "added": "追加", "removed": "削除",
        "scenario_fix": "シナリオの誤りを修正", "expected_change": "期待値を変更", "untagged": "区分なし",
        "no_reason": "理由なし",
        "details_heading": "ケースごとの変更内容 (変更: 開始時の値 → 実行時の値、追加: 実行時の値、削除: 開始時の値):",
        "none": "- 変更されたケースなし",
        "unreadable": "- 段階開始リビジョン {start} の本文を読めず比較できなかった",
    },
}


def record_scenario_stage_start(scenario_doc_id: Optional[str], *, run_id: str, node_key: str,
                                attempt_id: Optional[str]) -> None:
    """at a one-stage test card's opening, the scenario as the write-and-run stage finds it -- its revision and
    whether it holds cases -- as a document event on the scenario. Raises on a failed write (the caller decides)."""
    if not scenario_doc_id:
        return
    doc = db_docs.get_by_id(scenario_doc_id)
    if doc is None:
        return
    text = _read_doc_content_or_empty(doc)
    from flowgate.flow.workflow.repository import events as db_events  # noqa: PLC0415
    db_events.insert_event(scenario_doc_id, SCENARIO_STAGE_EVENT, note=json.dumps({
        "run_id": run_id, "node_key": node_key, "attempt_id": attempt_id,
        "revision_no": int(doc.get("revision_no") or 0),
        "had_cases": bool(test_spec_service.is_spec_content(text) and test_spec_service.has_cases(text)),
        "started_at": now_iso()}, ensure_ascii=False))


def _at(value) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else None


def _moment(value) -> Optional[datetime]:
    """A stored time: epoch milliseconds (``graph_node_attempts.created_at``, ``end_attempt``) or an ISO time with a
    zone (the run's ``created_at``, a Stop's ``ended_at``). None when it cannot be read."""
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        try:
            return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return _at(value)


def _run_token_attempt(run: dict) -> tuple[bool, Optional[str]]:
    """``(made with a token, its attempt)``: the run a worker's token admitted (``execution_token_id`` in its meta) and
    the Graph attempt that token was mapped to (None: not a card token)."""
    token_id = test_spec_service.load_result_meta(run.get("result_meta")).get("execution_token_id")
    if not token_id:
        return False, None
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415
    mapped = run_store.token_attempt(str(token_id))
    return True, (mapped or {}).get("attempt_id")


def _attempt_holds(attempt_id: Optional[str], at: Optional[datetime]) -> bool:
    """The Graph attempt ``attempt_id`` was open at ``at``: opened before it and not ended before it."""
    if not attempt_id or at is None:
        return False
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    row = get_store()._fetch_one(sa.select(_a.created_at, _a.ended_at).where(_a.attempt_id == attempt_id))
    if not row:
        return False
    opened, ended = _moment(row.get("created_at")), _moment(row.get("ended_at"))
    if opened is None or opened > at:
        return False
    return row.get("ended_at") in (None, "") or (ended is not None and at <= ended)


def _scenario_stage_start(doc: dict, run: dict) -> Optional[dict]:
    """The recorded stage start of the one-stage attempt the run belongs to, or None.

    A run belongs to an attempt when one of the attempt's tokens admitted it (``execution_token_id``); a run admitted
    without a token (results recorded with the worker's token, a person's run) belongs to the attempt that was open
    when the run was made. Only an attempt opened in one stage records a start, so a run of any other attempt -- a
    later two-stage attempt on the same scenario, a run after the stage ended -- takes none and its report has no
    section: the start and the reasons of an earlier attempt never reach it."""
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    rows = get_store()._fetch_all(
        sa.select(_e.note).where(_e.doc_id == doc["doc_id"], _e.event_type == SCENARIO_STAGE_EVENT)
        .order_by(_e.event_id.desc()))
    notes = []
    for row in rows or []:
        try:
            note = json.loads(row.get("note") or "{}")
        except ValueError:
            continue
        if isinstance(note, dict) and note.get("attempt_id"):
            notes.append(note)
    if not notes:
        return None
    by_token, attempt = _run_token_attempt(run)
    if by_token:
        return next((note for note in notes if attempt and note["attempt_id"] == attempt), None)
    created = _at(run.get("created_at"))
    return next((note for note in notes if _attempt_holds(note["attempt_id"], created)), None)


def _scenario_revision_text(doc: dict, revision_no: int) -> Optional[str]:
    """The scenario body at ``revision_no``: the live body for the current revision, else its revision backup."""
    if int(revision_no) == int(doc.get("revision_no") or 0):
        return _read_doc_content_or_empty(doc) or None
    from flowgate.workspace.document.repository import document_revisions  # noqa: PLC0415
    row = document_revisions.get_single_by_doc_revision(doc["doc_id"], int(revision_no))
    path = storage_paths.resolve_storage_path((row or {}).get("backup_path") or "", doc.get("project_id"),
                                              branch=doc.get("branch") or "main") if row else None
    if path is None or not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def _attempt_end(attempt_id: Optional[str]) -> Optional[datetime]:
    """When the Graph attempt ended (None: still open, or unknown)."""
    if not attempt_id:
        return None
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    row = get_store()._fetch_one(sa.select(_a.ended_at).where(_a.attempt_id == attempt_id))
    return _moment((row or {}).get("ended_at"))


def _scenario_reasons(doc: dict, started_at: Optional[str], until: Optional[datetime] = None) -> dict:
    """``{case key: [(kind, text)]}``: the work AI's case remarks left during the stage (from its start, up to the end
    of its attempt when it ended). A remark headed ``scenario_fix:`` / ``expected_change:`` (any phase) gives its kind;
    an untagged case-writing remark has none."""
    from flowgate.delivery.verify.repository import ts_case_remarks  # noqa: PLC0415
    since = _at(started_at)
    out: dict = {}
    for remark in ts_case_remarks.list_by_doc(doc["doc_id"]):
        created = _at(remark.get("created_at"))
        if remark.get("author_kind") != "ai" or (since is not None and created is not None and created < since):
            continue
        if until is not None and created is not None and created > until:
            continue
        body = str(remark.get("body") or "").strip()
        found = _SCENARIO_CHANGE_RE.match(body)
        if found:
            kind, text = found.group(1).lower(), found.group(2).strip()
        elif remark.get("phase") == "case_write":
            kind, text = None, body
        else:
            continue
        out.setdefault(test_spec_service.case_id_key(remark.get("case_id") or ""), []).append((kind, text))
    return out


def _scenario_case_fields(prior: dict, case: dict) -> list[str]:
    """Every field of the two cases (``case_id`` aside), in display order: the listed ones, then any other."""
    present = (set(prior) | set(case)) - {"case_id"}
    return [f for f in _SCENARIO_CASE_FIELDS if f in present] + sorted(present - set(_SCENARIO_CASE_FIELDS))


def _scenario_case_changes(before: list[dict], after: list[dict]) -> list[tuple[str, str, list[str], dict, dict]]:
    """``(case_id, change, fields, before case, after case)``: changed and added cases in run order, then the removed.
    A changed case lists every field whose value differs (``execution_mode`` included)."""
    key = test_spec_service.case_id_key
    old = {key(case["case_id"]): case for case in before}
    new_keys = {key(case["case_id"]) for case in after}
    changes = []
    for case in after:
        prior = old.get(key(case["case_id"]))
        if prior is None:
            changes.append((case["case_id"], "added", [], {}, case))
            continue
        fields = [f for f in _scenario_case_fields(prior, case) if prior.get(f) != case.get(f)]
        if fields:
            changes.append((case["case_id"], "changed", fields, prior, case))
    changes.extend((case["case_id"], "removed", [], case, {}) for case in before if key(case["case_id"]) not in new_keys)
    return changes


def _scenario_value(value) -> str:
    """One field value as a report cell: clipped, ``|`` and line breaks escaped, "-" when empty."""
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif value is None:
        text = ""
    elif isinstance(value, (list, dict)):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    if len(text) > _SCENARIO_VALUE_CHARS:
        text = text[:_SCENARIO_VALUE_CHARS] + "…"
    return test_spec_service._cell(text)


def _scenario_case_details(change: str, fields: list[str], prior: dict, case: dict) -> list[str]:
    """The nested lines of one case under the details heading: a changed field's start and run values, an added
    case's fields as run, a removed case's fields as they were at the start (empty fields left out)."""
    if change == "changed":
        return [f"  - {field}: {_scenario_value(prior.get(field))} → {_scenario_value(case.get(field))}"
                for field in fields]
    shown = case if change == "added" else prior
    return [f"  - {field}: {_scenario_value(shown.get(field))}" for field in _scenario_case_fields(shown, {})
            if shown.get(field) not in (None, "")]


def scenario_changes_section(doc: dict, run: dict, locale: str = "ko") -> str:
    """the report's Scenario Changes section, or "" -- the run belongs to no attempt that recorded a one-stage
    start, or its stage started without cases (the work AI wrote the scenario from the beginning). Never raises: a
    section that cannot be built is left out."""
    try:
        start = _scenario_stage_start(doc, run)
        if not start or not start.get("had_cases"):
            return ""
        s = _SCENARIO_CHANGE_STRINGS.get(locale) or _SCENARIO_CHANGE_STRINGS["ko"]
        first, used = int(start.get("revision_no") or 0), int(run.get("revision_no") or 0)
        lines = ["", s["heading"], "", s["basis"].format(start=first, run=used), ""]
        before_text = _scenario_revision_text(doc, first)
        after_text = _scenario_revision_text(doc, used)
        if before_text is None or after_text is None:
            lines.append(s["unreadable"].format(start=first))
            return "\n".join(lines) + "\n"
        changes = _scenario_case_changes(test_spec_service.parse_spec(before_text)["cases"],
                                         test_spec_service.parse_spec(after_text)["cases"])
        if not changes:
            lines.append(s["none"])
            return "\n".join(lines) + "\n"
        reasons = _scenario_reasons(doc, start.get("started_at"), _attempt_end(start.get("attempt_id")))
        lines.extend([s["header"], "|---|---|---|---|"])
        details = []
        for case_id, change, fields, prior, case in changes:
            given = reasons.get(test_spec_service.case_id_key(case_id)) or []
            reason = "<br>".join(test_spec_service._cell(s[kind] + ": " + text if kind else s["untagged"] + ": " + text)
                                 for kind, text in given) or s["no_reason"]
            lines.append(f"| {test_spec_service._cell(case_id)} | {s[change]} | {', '.join(fields) or '-'} | {reason} |")
            details.append(f"- {test_spec_service._cell(case_id)} ({s[change]})")
            details.extend(_scenario_case_details(change, fields, prior, case))
        lines.extend(["", s["details_heading"], *details])
        return "\n".join(lines) + "\n"
    except Exception:  # noqa: BLE001 -- the report is still written, without the section
        logger.warning("scenario changes not built doc=%s run=%s", doc.get("doc_id"), run.get("run_id"), exc_info=True)
        return ""
