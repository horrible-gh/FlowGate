"""TSR report rendering of the specification TS model: the result report and the pending report."""
from __future__ import annotations

from typing import Any, Iterable, Optional

from flowgate.delivery.verify.runs.spec_normalize import chat_caller_line
from flowgate.delivery.verify.runs.spec_terms import case_id_key


# ── TSR report rendering ────────────────────────────────────────────────────────

_REPORT_STRINGS = {
    "ko": {
        "kind": "> 문서 성격: 시험성적서 ({ts} revision {revision}의 Case ID별 결과)",
        "run": "> 결과 기록: {run_id} · 기록 시각 {at}",
        "overall": "> 종합 판정(서버 계산, 필수 Case 기준): **{overall}** — {gate}",
        "gate_pass": "시험 gate 통과",
        "gate_block": "시험 gate 미통과 · 다음 단계 진행 차단",
        "summary_heading": "## 요약",
        "summary_header": "| 구분 | 전체 | PASS | FAIL | BLOCKED | NOT_RUN |",
        "all": "전체", "required": "필수", "optional": "선택",
        "cases_heading": "## Case별 결과",
        "cases_header": "| Case | 제목 | 필수 | 방식 | 기대 결과 | 실제 결과 | 판정 | 결함/참조 |",
        "evidence_heading": "## Evidence 및 source identity",
        "unmapped_heading": "## TS에 없는 결과 (unmapped)",
        "conflicts_heading": "## 중복 매핑 (mapping conflict)",
        "none": "없음",
        "source": "source",
        "carried": "이전 기록에서 유지: {run_id}",
        "evidence_open": "> 증거 파일(`fg-attachment:<key>`)은 {ts}의 시험 증거로 보관된다. 목록은 `GET <API 기본 주소>/documents/{doc_id}/test-spec/evidence`, 파일 내용은 그 뒤에 `/<key>/download` 를 붙여 읽는다. `<API 기본 주소>` 는 호출 안내에 적힌 `.../api/v1` 로 끝나는 주소이며(help 주소에서 `/help` 를 뺀 것), 이를 빼고 부르면 404 가 난다. 이 리포트의 검수 토큰으로 읽을 수 있다. 파일은 플로우 첨부에 TS 태그로 보관되므로 문서 첨부 목록에는 나오지 않는다. 아래에는 케이스마다 이 결과 기록에 해당하는 파일(최신 시도에서 가장 나중에 올린 묶음)만 적는다. 검수할 때는 아래에 적힌 키만 이 레포트와 대조한다. 목록 조회에서 `in_report` 가 false 이거나 `earlier_attachments` 에 들어 있는 파일은 같은 시나리오의 지난 실행 이력이며, 이 레포트의 증거가 아니다.",
        "footer": "*이 시험성적서는 결과 기록 {run_id} 로부터 FlowGate가 조립했다. 종합 판정은 문서 본문이 아니라 서버 기록으로 결정된다.*",
        "yes": "필수", "no": "선택",
        "duration": "걸린 시간",
        "chat": "> 경로: 채팅에서 ({name})",
        "comment_by_chat": "— 채팅에서 ({name}) 저장",
    },
    "en": {
        "kind": "> Document: test report (per-Case-ID results of {ts} revision {revision})",
        "run": "> Result record: {run_id} · recorded at {at}",
        "overall": "> Overall (server-computed from required cases): **{overall}** — {gate}",
        "gate_pass": "test gate passed",
        "gate_block": "test gate NOT passed · next step blocked",
        "summary_heading": "## Summary",
        "summary_header": "| Scope | Total | PASS | FAIL | BLOCKED | NOT_RUN |",
        "all": "All", "required": "Required", "optional": "Optional",
        "cases_heading": "## Results by Case",
        "cases_header": "| Case | Title | Required | Mode | Expected | Actual | Verdict | Defect/ref |",
        "evidence_heading": "## Evidence and source identity",
        "unmapped_heading": "## Results not in the TS (unmapped)",
        "conflicts_heading": "## Duplicate mappings (mapping conflict)",
        "none": "none",
        "source": "source",
        "carried": "carried over from {run_id}",
        "evidence_open": "> Evidence files (`fg-attachment:<key>`) are kept as the test evidence of {ts}. List them with `GET <API base URL>/documents/{doc_id}/test-spec/evidence`; read a file by appending `/<key>/download`. `<API base URL>` is the address ending in `.../api/v1` given in your call instructions (the help address without `/help`); without it the call answers 404. The review token of this report may read them. The files are kept as Flow attachments tagged with the TS, so the document's own attachment list does not show them. Each case below lists only the files of this result record (the set uploaded last in its latest attempt). A review compares only the keys written below with this report. A file the listing marks `in_report: false`, or holds under `earlier_attachments`, is history of an earlier run of the same scenario and is not evidence of this report.",
        "footer": "*FlowGate assembled this test report from result record {run_id}. The overall verdict is decided by the server record, not by this text.*",
        "yes": "required", "no": "optional",
        "duration": "Duration",
        "chat": "> Through: chat ({name})",
        "comment_by_chat": "— saved from chat ({name})",
    },
    "ja": {
        "kind": "> 文書種別: 試験成績書 ({ts} revision {revision} のCase ID別結果)",
        "run": "> 結果記録: {run_id} · 記録時刻 {at}",
        "overall": "> 総合判定(サーバー計算・必須Case基準): **{overall}** — {gate}",
        "gate_pass": "試験ゲート通過",
        "gate_block": "試験ゲート未通過 · 次の段階へ進めない",
        "summary_heading": "## 概要",
        "summary_header": "| 区分 | 全体 | PASS | FAIL | BLOCKED | NOT_RUN |",
        "all": "全体", "required": "必須", "optional": "任意",
        "cases_heading": "## Case別結果",
        "cases_header": "| Case | タイトル | 必須 | 方式 | 期待結果 | 実際の結果 | 判定 | 欠陥/参照 |",
        "evidence_heading": "## エビデンスとsource identity",
        "unmapped_heading": "## TSにない結果 (unmapped)",
        "conflicts_heading": "## 重複マッピング (mapping conflict)",
        "none": "なし",
        "source": "source",
        "carried": "以前の記録から維持: {run_id}",
        "evidence_open": "> エビデンスファイル(`fg-attachment:<key>`)は {ts}の試験エビデンスとして保管される。一覧は `GET <API ベースアドレス>/documents/{doc_id}/test-spec/evidence`、ファイル内容はその後ろに `/<key>/download` を付けて読む。`<API ベースアドレス>` は呼び出し案内にある `.../api/v1` で終わるアドレス(help のアドレスから `/help` を除いたもの)で、これを付けずに呼ぶと 404 になる。このレポートのレビュートークンで読める。ファイルはフロー添付に TS タグ付きで保管されるため、文書の添付一覧には出ない。以下にはケースごとに、この結果記録に該当するファイル(最新の試行で最後にアップロードされた一式)だけを記す。レビューでは以下に記したキーだけをこのレポートと照合する。一覧で `in_report` が false のファイル、または `earlier_attachments` に入っているファイルは同じシナリオの過去の実行の履歴であり、このレポートのエビデンスではない。",
        "footer": "*この試験成績書は結果記録 {run_id} からFlowGateが組み立てた。総合判定は本文ではなくサーバー記録で決まる。*",
        "yes": "必須", "no": "任意",
        "duration": "所要時間",
        "chat": "> 経路: チャットから ({name})",
        "comment_by_chat": "— チャットから ({name}) 保存",
    },
}


def scenario_words(doc: dict, ts_name: Optional[str]) -> str:
    """How a report names its scenario in a sentence. By the card holding it (``ts_name``, e.g.
    ``F3-2(Checkout)'s scenario``) -- its reader knows cards, not document numbers, and a reviewer sent a report back
    for naming its scenario ``TS <doc_id>``. Without a numbered card: ``TS <doc_id>``, as before. The doc_id inside an
    API address is not a name and stays."""
    return ts_name or f"TS {doc.get('doc_id')}"


def _cell(value: Any) -> str:
    text = str(value if value is not None else "").replace("\r\n", "\n").strip()
    text = text.replace("|", "\\|").replace("\n", "<br>")
    return text or "-"


def render_report_markdown(*, doc: dict, run: dict, rows: list[dict], summary: dict,
                           unmapped: list[dict], conflicts: list[dict], title: str,
                           locale: str = "ko", overall_comment: Optional[str] = None,
                           ts_name: Optional[str] = None,
                           overall_comment_by: Optional[dict] = None) -> str:
    s = _REPORT_STRINGS.get(locale) or _REPORT_STRINGS["ko"]
    overall = summary.get("overall") or "NOT_RUN"
    ts = scenario_words(doc, ts_name)
    lines = [
        f"# {title}",
        "",
        s["kind"].format(ts=ts, revision=run.get("revision_no")),
        s["run"].format(run_id=run.get("run_id"), at=run.get("finished_at") or run.get("created_at")),
        # A record made through a chat says so, with the person who called the chat.
        *chat_caller_line(run, s["chat"]),
        s["overall"].format(
            overall=overall, gate=s["gate_pass"] if overall == "PASS" else s["gate_block"]
        ),
        "",
        s["summary_heading"],
        "",
        s["summary_header"],
        "|---|---|---|---|---|---|",
    ]
    for label_key, counts_key in (("all", "counts"), ("required", "required_counts"),
                                  ("optional", "optional_counts")):
        c = summary.get(counts_key) or {}
        lines.append(
            f"| {s[label_key]} | {c.get('total', 0)} | {c.get('pass', 0)} | {c.get('fail', 0)} | "
            f"{c.get('blocked', 0)} | {c.get('not_run', 0)} |"
        )
    lines.extend(["", s["cases_heading"], "", s["cases_header"], "|---|---|---|---|---|---|---|---|"])
    for row in rows:
        lines.append(
            f"| {_cell(row.get('case_id'))} | {_cell(row.get('title'))} | "
            f"{s['yes'] if row.get('required') else s['no']} | {_cell(row.get('execution_mode'))} | "
            f"{_cell(row.get('expected'))} | {_cell(row.get('actual'))} | "
            f"**{_cell(row.get('status'))}** | {_cell(row.get('defect_ref'))} |"
        )
    lines.extend(["", s["evidence_heading"], ""])
    if any(str(item.get("value") or "").startswith("fg-attachment:")
           for row in rows for item in (row.get("evidence") or [])):
        # the files are listed by key only; the report says where they open (its reviewer rejected a report
        # whose evidence it could not open from the report)
        lines.extend([s["evidence_open"].format(ts=ts, doc_id=doc.get("doc_id")), ""])
    for row in rows:
        evidence = row.get("evidence") or []
        identity = row.get("source_identity") or {}
        detail: list[str] = []
        for item in evidence:
            label = f"{item.get('label')}: " if item.get("label") else ""
            detail.append(f"  - [{item.get('kind')}] {label}{_cell(item.get('value'))}")
        duration = row.get("duration_ms")
        if isinstance(duration, int) and not isinstance(duration, bool):
            # a Case the server ran, with its execution time -- the value and the words of its evidence
            # summary (``…-exit.txt``, ``evidence.record_execution``). Written as an evidence line: the case table
            # keeps the columns the report window reads.
            detail.append(f"  - [structured] {s['duration']}: {duration} ms")
        if identity:
            detail.append("  - " + s["source"] + ": " + ", ".join(
                f"{key}={value}" for key, value in identity.items()
            ))
        if row.get("carried_from_run_id"):
            detail.append("  - " + s["carried"].format(run_id=row.get("carried_from_run_id")))
        checked = " / ".join(x for x in (row.get("checked_by"), row.get("checked_at")) if x)
        lines.append(f"- {row.get('case_id')} ({row.get('status')}){' · ' + checked if checked else ''}")
        lines.extend(detail or [f"  - {s['none']}"])
    lines.extend(["", s["unmapped_heading"], ""])
    if unmapped:
        for item in unmapped:
            lines.append(
                f"- {item.get('case_id') or '-'} · {item.get('status')} · "
                f"{_cell(item.get('source_name'))} ({item.get('reason')})"
            )
    else:
        lines.append(f"- {s['none']}")
    lines.extend(["", s["conflicts_heading"], ""])
    if conflicts:
        for item in conflicts:
            lines.append(
                f"- {item.get('case_id')}: {item.get('result_count')} → "
                f"{', '.join(item.get('statuses') or [])}"
            )
    else:
        lines.append(f"- {s['none']}")
    if overall_comment:
        heading = {"ko": "총평", "ja": "総評", "en": "Overall comment"}.get(locale, "총평")
        lines.extend(["", "## " + heading, "", str(overall_comment).strip()])
        by = overall_comment_by if isinstance(overall_comment_by, dict) else {}
        if by.get("via") == "chat":
            # A comment saved from a chat names the person who called it, whatever record holds it.
            lines.extend(["", s["comment_by_chat"].format(name=by.get("name") or by.get("id") or "-")])
    lines.extend(["", s["footer"].format(run_id=run.get("run_id")), ""])
    return "\n".join(lines)


# the report a run opens before it has results. PENDING is a display
# state only -- never a stored verdict -- so this body carries no overall and no gate line.
PENDING = "PENDING"

_PENDING_STRINGS = {
    "ko": {
        "kind": "> 문서 성격: 시험성적서 ({ts} revision {revision}의 Case ID별 결과)",
        "run": "> 시험 run: {run_id} · 접수 시각 {at}",
        "state_queued": "> 상태: **시험 대기/실행 중** — 결과가 기록되면 이 레포트가 갱신된다. 아직 판정이 없다.",
        "state_running": "> 상태: **시험 실행 중** — Case 결과 {done}/{total}건 반영. 남은 Case가 끝나면 결과가 기록되고 종합 판정이 정해진다.",
        "state_prepare_refused": "> 상태: **준비 실패** ({reason}) — 시험을 실행하지 않았다. 원인을 해결한 뒤 다시 실행한다.",
        "state_cancelled": "> 상태: **취소됨** — 시험 run이 결과 없이 취소됐다. 다시 실행한다.",
        "state_failed": "> 상태: **실행 중단** ({reason}) — 기록된 결과가 없다. 다시 실행한다.",
        "cases_heading": "## Case별 상태",
        "cases_header": "| Case | 제목 | 필수 | 방식 | 기대 결과 | 상태 |",
        "pending": "대기 (PENDING)", "not_selected": "이번 run 대상 아님", "no_result": "결과 없음",
        "kept": "{status} (이전 기록 유지)",
        "reported": "{status} (이번 run 결과)",
        "footer": "*이 레포트는 시험 run {run_id} 접수 시 FlowGate가 만들었다. 종합 판정은 결과가 기록된 뒤 서버 기록으로 결정된다.*",
        "yes": "필수", "no": "선택",
        "chat": "> 경로: 채팅에서 ({name})",
    },
    "en": {
        "kind": "> Document: test report (per-Case-ID results of {ts} revision {revision})",
        "run": "> Test run: {run_id} · admitted at {at}",
        "state_queued": "> State: **test queued/running** — this report is updated when results are recorded. No verdict yet.",
        "state_running": "> State: **test running** — {done}/{total} Case results in. The result is recorded and the overall verdict decided when the remaining Cases finish.",
        "state_prepare_refused": "> State: **preparation failed** ({reason}) — the test was not run. Fix the cause and run again.",
        "state_cancelled": "> State: **cancelled** — the test run was cancelled without results. Run again.",
        "state_failed": "> State: **run aborted** ({reason}) — no results were recorded. Run again.",
        "cases_heading": "## Case Status",
        "cases_header": "| Case | Title | Required | Mode | Expected | Status |",
        "pending": "pending (PENDING)", "not_selected": "not in this run", "no_result": "no result",
        "kept": "{status} (earlier record kept)",
        "reported": "{status} (this run)",
        "footer": "*FlowGate opened this report when test run {run_id} was admitted. The overall verdict is decided by the server record once results are recorded.*",
        "yes": "required", "no": "optional",
        "chat": "> Through: chat ({name})",
    },
    "ja": {
        "kind": "> 文書種別: 試験成績書 ({ts} revision {revision} のCase ID別結果)",
        "run": "> 試験run: {run_id} · 受付時刻 {at}",
        "state_queued": "> 状態: **試験待機/実行中** — 結果が記録されるとこのレポートが更新される。まだ判定はない。",
        "state_running": "> 状態: **試験実行中** — Case結果 {done}/{total}件反映。残りのCaseが終わると結果が記録され総合判定が決まる。",
        "state_prepare_refused": "> 状態: **準備失敗** ({reason}) — 試験は実行されていない。原因を解消してから再実行する。",
        "state_cancelled": "> 状態: **キャンセル** — 試験runは結果なしでキャンセルされた。再実行する。",
        "state_failed": "> 状態: **実行中断** ({reason}) — 記録された結果はない。再実行する。",
        "cases_heading": "## Case別状態",
        "cases_header": "| Case | タイトル | 必須 | 方式 | 期待結果 | 状態 |",
        "pending": "待機 (PENDING)", "not_selected": "今回のrun対象外", "no_result": "結果なし",
        "kept": "{status} (以前の記録を維持)",
        "reported": "{status} (今回のrun結果)",
        "footer": "*このレポートは試験run {run_id} の受付時にFlowGateが作成した。総合判定は結果記録後にサーバー記録で決まる。*",
        "yes": "必須", "no": "任意",
        "chat": "> 経路: チャットから ({name})",
    },
}


def render_pending_report_markdown(*, doc: dict, run: dict, cases: list[dict],
                                   selected_case_ids: Iterable[str], title: str,
                                   state: str = "queued", reason: Optional[str] = None,
                                   kept: Optional[dict] = None, reported: Optional[dict] = None,
                                   locale: str = "ko", ts_name: Optional[str] = None) -> str:
    """The TSR body of a run that has no result record yet.

    ``state`` is ``queued`` (admitted, nothing reported), ``running`` (some Cases reported),
    ``prepare_refused``, ``cancelled`` or ``failed``. Selected Cases show PENDING while the
    run is live; ``reported`` maps a Case ID key to the verdict the live run already reported
    for it; ``kept`` maps a Case ID key to the verdict an earlier record of the same TS
    revision still holds.
    """
    s = _PENDING_STRINGS.get(locale) or _PENDING_STRINGS["ko"]
    selected = {case_id_key(case_id) for case_id in selected_case_ids}
    kept = kept or {}
    live = state in ("queued", "running")
    reported = {key: status for key, status in (reported or {}).items() if key in selected} if live else {}
    state_line = s.get("state_" + state) or s["state_failed"]
    lines = [
        f"# {title}",
        "",
        s["kind"].format(ts=scenario_words(doc, ts_name), revision=run.get("revision_no")),
        s["run"].format(run_id=run.get("run_id"), at=run.get("created_at") or run.get("started_at")),
        *chat_caller_line(run, s["chat"]),
        state_line.format(reason=reason or "-", done=len(reported), total=len(selected)),
        "",
        s["cases_heading"],
        "",
        s["cases_header"],
        "|---|---|---|---|---|---|",
    ]
    for case in cases:
        key = case_id_key(case.get("case_id") or "")
        if key in reported:
            status = s["reported"].format(status=reported[key])
        elif key in selected:
            status = s["pending"] if live else s["no_result"]
        elif key in kept:
            status = s["kept"].format(status=kept[key])
        else:
            status = s["not_selected"] if case.get("execution_mode") == "automated" else s["no_result"]
        lines.append(
            f"| {_cell(case.get('case_id'))} | {_cell(case.get('title'))} | "
            f"{s['yes'] if case.get('required') else s['no']} | {_cell(case.get('execution_mode'))} | "
            f"{_cell(case.get('expected'))} | {status} |"
        )
    lines.extend(["", s["footer"].format(run_id=run.get("run_id")), ""])
    return "\n".join(lines)
