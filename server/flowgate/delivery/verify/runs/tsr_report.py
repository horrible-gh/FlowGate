"""TSR test report: title, body, the execution report and its card slot."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Optional

from flowgate.delivery.verify.runs.run_state import (
    TSR_CASE_EXCERPT_CHARS, _broadcast, _read_doc_content_or_empty, db_docs, db_test_runs, logger, now_iso,
    storage_paths, test_spec_service,
)


_TSR_TITLE_TEMPLATES = {
    "ko": "테스트 레포트 — {name}",
    "en": "Test Report — {name}",
    "ja": "テストレポート — {name}",
}


def assemble_tsr(
    doc: dict, run: dict, cases: list[dict], locale: str = "ko", *, run_chain: bool = True
) -> str:
    """Assemble this run's TSR into the TS's single active report slot.

    Two distinct re-entry paths land here, and they need different answers:

    * the *same* run re-finishing (worker retry) — return the report it already produced,
      keyed on run_id. Narrow by construction: finish_run records tsr_doc_id only after
      this returns, so this guard is False on a first assembly and True only afterwards.
    * a *new* run for the same TS (the the regression rerun) — revise the report already holding
      the workflow slot instead of reserving a second number. Reserving one per attempt is
      what produced two TSR documents, the second of which the slot never adopted.

    Per-attempt history stays in test_runs/test_run_cases; the workflow keeps one document.
    ``locale`` (task 4): no request context reaches this background assembly step
    today, so callers all pass the "ko" default — the parameter exists so the report body
    is localizable once one does, and so it can be unit-tested directly.
    """
    if run.get("tsr_doc_id") and run.get("contract_version") != test_spec_service.CONTRACT_SPEC:
        return str(run["tsr_doc_id"])

    if not doc.get("group_id") or not doc.get("project_id"):
        raise RuntimeError("TS document has no group/project")

    return _write_tsr(doc, run=run, locale=locale, run_chain=run_chain)


_TSR_BASIS_VALIDITY = {
    "ko": {"valid": "현재 소스와 같음", "stale": "실행 후 소스가 바뀌어 이 결과는 현재 소스에 유효하지 않음 — 다시 실행 필요",
           "unverifiable": "현재 소스를 측정할 수 없어 유효 여부를 확인하지 못함 — 사람 판단 필요"},
    "en": {"valid": "matches the current source",
           "stale": "the source changed after execution; this result is not valid for the current source — run again",
           "unverifiable": "the current source could not be measured; validity unknown — needs a human"},
    "ja": {"valid": "現在のソースと一致",
           "stale": "実行後にソースが変わったため、この結果は現在のソースに対して有効ではありません — 再実行が必要",
           "unverifiable": "現在のソースを測定できず有効性を確認できません — 人の判断が必要"},
}


_TSR_NO_SOURCE = {
    "ko": "비교할 소스 없음 — 소스 저장소 없이 기록된 결과",
    "en": "no source to compare — recorded without a source worktree",
    "ja": "比較するソースなし — ソースリポジトリなしで記録された結果",
}


def _tsr_basis_section(meta: dict, locale: str) -> str:
    """What the result was made on: the execution Basis summary, no Bundle id."""
    from flowgate.delivery.verify.runs import basis as test_basis_service
    basis = meta.get("test_basis") or {}
    summary = test_basis_service.source_summary(basis)
    lines = ["", "## Test Basis", ""]
    if basis:
        lines.append("- basis_id: `" + str(basis.get("basis_id")) + "`")
        lines.append("- source_fingerprint: `" + str(summary.get("fingerprint_prefix")) + "`")
        lines.append("- git_revision: `" + str(summary.get("git_revision")) + "`"
                     + (" (dirty)" if summary.get("source_dirty") else ""))
        if summary.get("measured_at"):
            lines.append("- measured_at: " + str(summary["measured_at"]))
        lines.append("- test_assets.manifest_hash: `"
                     + str((basis.get("test_assets") or {}).get("manifest_hash")) + "`")
        execution_run = meta.get("execution_run_id") or summary.get("run_id")
        if execution_run:
            lines.append("- execution_run: `" + str(execution_run) + "`")
    judged = meta.get("live_verdict") or {}
    if judged.get("state"):
        texts = _TSR_BASIS_VALIDITY.get(locale) or _TSR_BASIS_VALIDITY["ko"]
        text = texts.get(judged["state"], judged["state"])
        if not basis and judged["state"] == "valid":
            # F134: no Basis and nothing to measure (a project without a source worktree) is "valid" only as "the
            # record stands"; the report must not claim it matches a source that does not exist.
            text = (_TSR_NO_SOURCE.get(locale) or _TSR_NO_SOURCE["ko"])
        reasons = judged.get("reasons") or []
        lines.append("- current_source: " + text + (" (" + ", ".join(reasons) + ")" if reasons else ""))
    return "\n".join(lines) + "\n"


# F172-3: a one-stage test card (no ``scenario_pre_approval``) takes the scenario it finds at the start of its write-and-run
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
    """F172-3: at a one-stage test card's opening, the scenario as the write-and-run stage finds it -- its revision and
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
    row = get_store()._fetch_one("SELECT created_at, ended_at FROM graph_node_attempts WHERE attempt_id = ?",
                                 [attempt_id])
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
    rows = get_store()._fetch_all("SELECT note FROM events WHERE doc_id = ? AND event_type = ? ORDER BY event_id DESC",
                                  [doc["doc_id"], SCENARIO_STAGE_EVENT])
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
    row = get_store()._fetch_one("SELECT ended_at FROM graph_node_attempts WHERE attempt_id = ?", [attempt_id])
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
    """F172-3: the report's Scenario Changes section, or "" -- the run belongs to no attempt that recorded a one-stage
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


def _tsr_title(doc: dict, locale: str = "ko") -> str:
    title_template = _TSR_TITLE_TEMPLATES.get(locale) or _TSR_TITLE_TEMPLATES["ko"]
    return title_template.format(name=doc.get("title") or doc["doc_id"])


def _write_tsr(doc: dict, *, run: dict, kind="result", state=None, reason=None, cases=None,
               locale="ko", run_chain=True) -> str:
    from flowgate.flow.graph.ports.card_document_ports import dedicated_write
    return dedicated_write("tsr", doc, run=run, kind=kind, state=state, reason=reason, cases=cases,
                           locale=locale, run_chain=run_chain)


def _kept_verdicts(doc: dict, revision_no: int, selected_case_ids) -> dict:
    """Verdicts an earlier record of this TS revision holds for Cases this run does not run."""
    selected = {test_spec_service.case_id_key(case_id) for case_id in selected_case_ids or []}
    latest = db_test_runs.latest_spec_run(doc["doc_id"], revision_no)
    if latest is None or test_spec_service.load_result_meta(latest.get("result_meta")).get("stale"):
        return {}
    kept = {}
    for stored in db_test_runs.list_cases(latest["run_id"]):
        if stored.get("case_status") is None:
            continue
        row = test_spec_service.stored_case_to_row(stored)
        key = test_spec_service.case_id_key(row["case_id"] or "")
        if row.get("result_origin") != "missing" and key not in selected:
            kept[key] = row["status"]
    return kept


def _pending_report(doc: dict, run: dict, cases: list[dict], *, state: str,
                    reason: Optional[str] = None, locale: str = "ko") -> tuple[str, str]:
    meta = test_spec_service.load_result_meta(run.get("result_meta"))
    title = _tsr_title(doc, locale)
    selected = meta.get("selected_case_ids") or []
    reported = {
        test_spec_service.case_id_key(stored["case_no"]): stored["case_status"]
        for stored in db_test_runs.list_cases(run["run_id"])
        if (stored.get("kind") or "case") == "case" and stored.get("case_status") is not None
    }
    if state == "queued" and reported:
        state = "running"
    from flowgate.delivery.verify.runs.card_changes import scenario_name as card_changes_scenario_name  # noqa: PLC0415
    content = test_spec_service.render_pending_report_markdown(
        doc=doc, run=run, cases=cases, selected_case_ids=selected, title=title, state=state,
        reason=reason, kept=_kept_verdicts(doc, run.get("revision_no") or 0, selected),
        reported=reported, locale=locale, ts_name=card_changes_scenario_name(doc, locale),
    )
    return content, title


def open_execution_tsr(doc: dict, cases: list[dict], run: dict, *, locale: str = "ko") -> str:
    from flowgate.flow.graph.ports.card_document_ports import dedicated_write
    return dedicated_write("tsr_open", doc, cases, run, locale=locale)


def _open_execution_tsr_in_guard(doc: dict, cases: list[dict], run: dict, *, locale: str = "ko") -> str:
    """Open (or reuse) the TS's report for a just-admitted spec run.

    The report says "test queued/running" with every selected Case PENDING -- a display
    state, no verdict -- and the run is linked to it so the report view follows the run.
    Results replace this body when they are recorded (finalize_spec_results); a run that
    ends without results settles it (_settle_execution_tsr). Inside the approval
    transaction a failure must leave no report behind, so a revised file is restored and a
    new one removed before the exception reaches the caller's rollback.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    tsr_doc_id = _write_tsr(doc, run=run, kind="pending", state="queued", cases=cases,
                            locale=locale, run_chain=False)
    db_test_runs.set_run_tsr_doc(run["run_id"], tsr_doc_id)
    paired = db_docs.get_by_id(tsr_doc_id)
    if not paired or paired.get("target_id") != doc["doc_id"]:
        raise RuntimeError("tsr_pair_missing")
    slot = _tsr_slot_item(doc, db_wfseq)
    if slot is not None and not db_wfseq.get_item_by_result_doc_id(tsr_doc_id):
        raise RuntimeError("tsr_workflow_pair_missing")
    from flowgate.ai.invoke import spec_execution as spec_execution_service
    spec_execution_service.merge_run_meta(run["run_id"], tsr_doc_id=tsr_doc_id)
    return tsr_doc_id


def record_execution_progress(doc: dict, run_id: str, items: list[dict]) -> None:
    """Keep the Case results a live spec run just reported and refresh its report.

    a finished Case shows its result in the report and in /test-document
    while the remaining Cases still run. The result is kept on the run's own Case row --
    the run's result record (finalize_spec_results) still decides the overall verdict --
    and the report the run opened is rewritten with it unless it is no longer this run's.
    """
    if any(item.get("status") == "FAIL" for item in items):
        from flowgate.delivery.verify.runs.card_changes import reopen
        reopen(doc)
    stored = {test_spec_service.case_id_key(row["case_no"]): row
              for row in db_test_runs.list_cases(run_id) if (row.get("kind") or "case") == "case"}
    for item in items:
        row = stored.get(test_spec_service.case_id_key(item.get("case_id") or ""))
        if row is None:
            continue
        db_test_runs.set_execution_case_result(
            case_row_id=row["id"], status=item.get("status") or "NOT_RUN",
            actual=item.get("actual") or None,
            case_meta=test_spec_service.case_row_to_meta(
                {**item, "result_origin": item.get("result_origin") or "automated"}),
        )
    try:
        run = db_test_runs.get_run(run_id) or {}
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        tsr_doc_id = run.get("tsr_doc_id") or meta.get("tsr_doc_id")
        if not tsr_doc_id or run.get("status") != "running":
            return
        latest = db_test_runs.latest_by_tsr_doc(tsr_doc_id)
        if latest is None or latest.get("run_id") != run_id:
            return
        tsr = db_docs.get_by_id(tsr_doc_id)
        if tsr is None:
            return
        ts_doc = db_docs.get_by_id(doc["doc_id"]) or doc
        _write_tsr(ts_doc, run=run, kind="pending", state="running",
                   locale=run.get("locale") or "ko", run_chain=False)
        _broadcast("group_view_refresh", ts_doc,
                   {"group_id": ts_doc.get("group_id"), "reason": "test_case_recorded"})
    except Exception:
        logger.warning("refreshing the report of %s failed", run_id, exc_info=True)


def _settle_execution_tsr(doc: dict, run: dict) -> None:
    """Rewrite the report of a spec run that ended without recording results.

    Prepare refusal, cancel, abort or a superseded run leave the report the run opened
    saying "queued/running"; it now says why nothing was recorded. A run whose results
    were recorded is not touched: the result record owns the report from then on.
    """
    try:
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        if (run.get("contract_version") != test_spec_service.CONTRACT_SPEC
                or meta.get("run_kind") != "spec_execution"):
            return
        tsr_doc_id = run.get("tsr_doc_id") or meta.get("tsr_doc_id")
        if not tsr_doc_id or run.get("status") in ("running", "cancelling"):
            return
        latest = db_test_runs.latest_by_tsr_doc(tsr_doc_id)
        if latest is None or latest.get("run_id") != run.get("run_id"):
            return
        tsr = db_docs.get_by_id(tsr_doc_id)
        if tsr is None:
            return
        refused = meta.get("prepare_refused") or {}
        if refused:
            state = "prepare_refused"
            reason = ": ".join(part for part in (refused.get("error"), refused.get("reasons")) if part)
        elif run.get("status") == "cancelled":
            state, reason = "cancelled", None
        else:
            state, reason = "failed", run.get("error") or "no_results"
        ts_doc = db_docs.get_by_id(doc["doc_id"]) or doc
        _write_tsr(ts_doc, run=run, kind="pending", state=state, reason=reason,
                   locale=run.get("locale") or "ko", run_chain=False)
    except Exception:
        logger.warning("settling the report of %s failed", run.get("run_id"), exc_info=True)


def _card_tsr_for_ts(doc: dict) -> Optional[dict]:
    """Prefer the scenario's own card report, including an untouched revision-zero slot."""
    from flowgate.flow.card.documents import repository
    rows = repository.rows(doc.get("group_id"))
    keys = {r["node_key"] for r in rows if r["slot"] == "scenario"
            and r["doc_type"] == "TS" and r["doc_id"] == doc["doc_id"]}
    reports = [r for r in rows if r["node_key"] in keys and r["slot"] == "report" and r["doc_type"] == "TSR"]
    if not reports:
        return None
    if len(reports) != 1:
        raise RuntimeError("tsr_card_slot_ambiguous")
    report = db_docs.get_by_id(reports[0]["doc_id"])
    if (not report or report.get("group_id") != doc.get("group_id")
            or report.get("project_id") != doc.get("project_id") or report.get("type_code") != "TSR"
            or report.get("target_id") not in (None, doc["doc_id"])
            or report.get("superseded_by") or report.get("status") in {"cancelled", "archived"}):
        raise RuntimeError("tsr_card_slot_invalid")
    return report


def _active_tsr_for_ts(doc: dict) -> Optional[dict]:
    """The TSR document already holding this TS's report slot, if any.

    A TSR is assembled for exactly one TS and records it as target_id, so the TS doc_id is
    the slot key. Superseded reports are ignored. When a group already carries the the regression
    duplicate, the slot-bound report wins over the orphan so a rerun converges back onto
    the document the workflow actually tracks (cleaning up the existing orphan is the review
    admin work, deliberately not automated here).
    """
    bound = _card_tsr_for_ts(doc)
    if bound is not None:
        return bound
    existing = [
        candidate
        for candidate in db_docs.get_documents_by_target_id(doc["doc_id"], types=("TSR",))
        if not candidate.get("superseded_by")
    ]
    if not existing:
        return None
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

    for candidate in existing:
        if db_wfseq.get_item_by_result_doc_id(candidate["doc_id"]) is not None:
            return candidate
    return existing[-1]




_TSR_STRINGS = {
    "ko": {
        "target_ts": "> 대상 TS: {doc_id} (revision {revision})",
        "run_seq": "> 실행 회차: {run_id}",
        "run_time": "> 실행 시각: {started} ~ {now}",
        "result_summary": "> 결과: 통과 {passed}/{total}",
        "env_heading": "## 실행 환경",
        "project_line": "- 프로젝트: {project} / 문서 브랜치: {branch}",
        "src_root_line": "- 실행 위치: {src_root}",
        "port_line": "- 할당 포트: {port} / 스크래치: 회차 전용 (종료 시 삭제됨)",
        "actor_line": "- 실행 주체: FlowGate 서버 (워커 로컬 환경 불개입)",
        "prep_heading": "## 준비 / 정리",
        "prep_table_header": "| 단계 | 종류 | 명령 | 결과 | 소요 |",
        "case_heading": "## 케이스별 결과",
        "case_table_header": "| 케이스 | 이름 | 결과 | exit | 소요 |",
        "excerpt_heading": "## 케이스별 출력 발췌",
        "footer": "*이 레포트는 실행 회차 {run_id} 의 기록으로부터 FlowGate가 자동 조립했다.*",
    },
    "en": {
        "target_ts": "> Target TS: {doc_id} (revision {revision})",
        "run_seq": "> Run: {run_id}",
        "run_time": "> Run time: {started} ~ {now}",
        "result_summary": "> Result: {passed}/{total} passed",
        "env_heading": "## Execution Environment",
        "project_line": "- Project: {project} / Document branch: {branch}",
        "src_root_line": "- Executed at: {src_root}",
        "port_line": "- Allocated port: {port} / Scratch: run-scoped (deleted on completion)",
        "actor_line": "- Executed by: FlowGate server (no worker-local environment involved)",
        "prep_heading": "## Setup / Teardown",
        "prep_table_header": "| Step | Kind | Command | Result | Duration |",
        "case_heading": "## Case Results",
        "case_table_header": "| Case | Name | Result | exit | Duration |",
        "excerpt_heading": "## Case Output Excerpts",
        "footer": "*This report was auto-assembled by FlowGate from run {run_id}'s record.*",
    },
    "ja": {
        "target_ts": "> 対象TS: {doc_id} (revision {revision})",
        "run_seq": "> 実行回次: {run_id}",
        "run_time": "> 実行時刻: {started} ~ {now}",
        "result_summary": "> 結果: 合格 {passed}/{total}",
        "env_heading": "## 実行環境",
        "project_line": "- プロジェクト: {project} / 文書ブランチ: {branch}",
        "src_root_line": "- 実行場所: {src_root}",
        "port_line": "- 割り当てポート: {port} / スクラッチ: 回次専用（終了時に削除）",
        "actor_line": "- 実行主体: FlowGateサーバー（ワーカーのローカル環境は関与しません）",
        "prep_heading": "## 準備 / 後片付け",
        "prep_table_header": "| 段階 | 種類 | コマンド | 結果 | 所要 |",
        "case_heading": "## ケース別結果",
        "case_table_header": "| ケース | 名前 | 結果 | exit | 所要 |",
        "excerpt_heading": "## ケース別出力抜粋",
        "footer": "*このレポートは実行回次 {run_id} の記録からFlowGateが自動組み立てしました。*",
    },
}


def _tsr_content(doc: dict, run: dict, cases: list[dict], title: str, locale: str = "ko") -> str:
    strings = _TSR_STRINGS.get(locale) or _TSR_STRINGS["ko"]
    setup = [case for case in cases if (case.get("kind") or "case") in {"setup", "service", "wait"}]
    case_rows = [case for case in cases if (case.get("kind") or "case") == "case"]
    teardown = [case for case in cases if (case.get("kind") or "case") == "teardown"]
    prep_rows = []
    for step in [*setup, *teardown]:
        duration = step.get("duration_ms")
        duration_text = "-" if duration is None else f"{round(duration / 1000, 1)}s"
        result = step.get("result") or (
            _kind_label("service", locale) if (step.get("kind") or "") == "service" else ""
        )
        prep_rows.append(
            f"| {step.get('case_no')} | {_kind_label(step.get('kind'), locale)} | "
            f"{step.get('cmd')} | {result} | {duration_text} |"
        )
    result_rows = []
    for case in case_rows:
        exit_text = "" if case.get("exit_code") is None else str(case.get("exit_code"))
        duration = case.get("duration_ms") or 0
        result_rows.append(
            f"| {case.get('case_no')} | {case.get('case_title')} | {case.get('result')} | "
            f"{exit_text} | {round(duration / 1000, 1)}s |"
        )
    excerpts: list[str] = []
    for case in case_rows:
        duration = case.get("duration_ms") or 0
        output = (case.get("output_tail") or "")[-TSR_CASE_EXCERPT_CHARS:]
        excerpts.extend(
            [
                f"### {case.get('case_no')}: {case.get('case_title')} "
                f"({case.get('result')}, {round(duration / 1000, 1)}s)",
                "",
                "```",
                output,
                "```",
                "",
            ]
        )
    return "\n".join(
        [
            f"# {title}",
            "",
            strings["target_ts"].format(doc_id=doc["doc_id"], revision=run.get("revision_no")),
            strings["run_seq"].format(run_id=run["run_id"]),
            strings["run_time"].format(started=run.get("started_at"), now=now_iso()),
            strings["result_summary"].format(passed=len(case_rows), total=len(case_rows)),
            "",
            strings["env_heading"],
            "",
            strings["project_line"].format(
                project=doc.get("project_id"), branch=doc.get("branch") or "main"
            ),
            strings["src_root_line"].format(src_root=_src_root_label(run, locale)),
            strings["port_line"].format(port=run.get("port")),
            strings["actor_line"],
            "",
            strings["prep_heading"],
            "",
            strings["prep_table_header"],
            "|---|---|---|---|---|",
            *prep_rows,
            "",
            strings["case_heading"],
            "",
            strings["case_table_header"],
            "|---|---|---|---|---|",
            *result_rows,
            "",
            strings["excerpt_heading"],
            "",
            *excerpts,
            strings["footer"].format(run_id=run["run_id"]),
            "",
        ]
    )


# A: the execution-environment block used to print doc['branch'] (always "main",
# it is the *document's* branch, not the worktree's) next to the hardcoded string
# the project source root (src_root). A run that executed correctly in the group worktree
# was therefore reported as having run in main — the direct source of the repeated
# "tests run in main" reports. These labels render what the run actually recorded.
_SRC_ROOT_REASON_LABELS = {
    "ko": {
        "git_integration_off": "이 프로젝트는 git 통합이 꺼져 있다",
        "no_group_git_state": "git 통합은 켜져 있으나 그룹의 git 상태 기록이 없다",
        "worktree_unregistered": "그룹 워크트리가 등록돼 있지 않다 (머지/푸시 후 해제된 경우 포함)",
        "state_branch_empty": "그룹 git 상태에 브랜치 값이 없다",
        "project_name_missing": "프로젝트명을 확인할 수 없다",
        "worktree_dir_missing": "등록된 워크트리 디렉터리가 실제로 존재하지 않는다",
        "no_group_context": "그룹 정보 없이 실행됐다",
        "resolution_error": "워크트리 해석 중 오류가 발생했다",
    },
    "en": {
        "git_integration_off": "this project has git integration turned off",
        "no_group_git_state": "git integration is on but the group has no recorded git state",
        "worktree_unregistered": "the group worktree is not registered (including after a merge/push release)",
        "state_branch_empty": "the group's git state has no branch value",
        "project_name_missing": "the project name could not be resolved",
        "worktree_dir_missing": "the registered worktree directory does not actually exist",
        "no_group_context": "run without group context",
        "resolution_error": "an error occurred while resolving the worktree",
    },
    "ja": {
        "git_integration_off": "このプロジェクトはgit連携がオフになっている",
        "no_group_git_state": "git連携はオンだが、グループのgit状態が記録されていない",
        "worktree_unregistered": "グループワークツリーが登録されていない（マージ/プッシュ後に解除された場合を含む）",
        "state_branch_empty": "グループのgit状態にブランチ値がない",
        "project_name_missing": "プロジェクト名を確認できない",
        "worktree_dir_missing": "登録済みのワークツリーディレクトリが実際には存在しない",
        "no_group_context": "グループ情報なしで実行された",
        "resolution_error": "ワークツリー解決中にエラーが発生した",
    },
}

_SRC_ROOT_TEMPLATES = {
    "ko": {
        "no_record": "기록 없음 (이 회차는 실행 루트를 기록하지 않았다)",
        "worktree": "그룹 워크트리 `{stored}` — 작업 브랜치에서 실행됨",
        "unknown": "`{stored}` (워크트리 여부 미상)",
        "base_tree": "프로젝트 base 트리 `{stored}` — 워크트리 미사용: {reason}",
    },
    "en": {
        "no_record": "no record (this run did not record its execution root)",
        "worktree": "group worktree `{stored}` — executed on the working branch",
        "unknown": "`{stored}` (worktree status unknown)",
        "base_tree": "project base tree `{stored}` — worktree not used: {reason}",
    },
    "ja": {
        "no_record": "記録なし（この回次は実行ルートを記録しなかった）",
        "worktree": "グループワークツリー `{stored}` — 作業ブランチで実行された",
        "unknown": "`{stored}` （ワークツリーかどうか不明）",
        "base_tree": "プロジェクトbaseツリー `{stored}` — ワークツリー未使用: {reason}",
    },
}


def _src_root_label(run: dict, locale: str = "ko") -> str:
    """Render the run's recorded execution root for the TSR execution-environment block."""
    templates = _SRC_ROOT_TEMPLATES.get(locale) or _SRC_ROOT_TEMPLATES["ko"]
    reason_labels = _SRC_ROOT_REASON_LABELS.get(locale) or _SRC_ROOT_REASON_LABELS["ko"]
    stored = run.get("source_root")
    kind = run.get("source_root_kind")
    if not stored:
        # Runs predating the earlier implementation, and runs whose bookkeeping failed. Say so
        # rather than repeating the old guess.
        return templates["no_record"]
    if kind == "worktree":
        return templates["worktree"].format(stored=stored)
    if kind == "unknown":
        return templates["unknown"].format(stored=stored)
    reason = reason_labels.get(kind, kind)
    return templates["base_tree"].format(stored=stored, reason=reason)


_KIND_LABELS = {
    "ko": {"setup": "cmd", "service": "기동", "wait": "대기", "teardown": "cmd"},
    "en": {"setup": "cmd", "service": "start", "wait": "wait", "teardown": "cmd"},
    "ja": {"setup": "cmd", "service": "起動", "wait": "待機", "teardown": "cmd"},
}


def _kind_label(kind: Optional[str], locale: str = "ko") -> str:
    labels = _KIND_LABELS.get(locale) or _KIND_LABELS["ko"]
    return labels.get(kind or "", kind or "")


def _tsr_slot_item(doc: dict, db_wfseq) -> Optional[dict]:
    """The sequence slot that holds this TS's report.

    Resolved from the TS's own sequence, not the pending head: the head only names a TSR
    while the first report is outstanding, so a rerun's report used to find no slot and was
    left unbound — the orphan document of the regression. The workflow builder attaches TSR directly
    after its TS (AUTO_REPORT_MAP), so the slot is the first TSR item past the TS's own.
    Falls back to the pending head when the TS is not a registered slot result.
    """
    seq = db_wfseq.get_sequence_for_member_doc(doc["doc_id"])
    if seq is not None:
        items = sorted(
            db_wfseq.get_sequence_items(seq["id"]), key=lambda it: it.get("sort_order") or 0
        )
        ts_at = next(
            (i for i, it in enumerate(items) if it.get("result_doc_id") == doc["doc_id"]), None
        )
        if ts_at is not None:
            for item in items[ts_at + 1:]:
                if (item.get("type") or "").upper() == "TSR":
                    return item
    head = db_wfseq.get_pending_head_by_group(doc.get("group_id"), doc.get("project_id"))
    if head is not None and (head.get("type") or "").upper() == "TSR":
        return head
    return None
