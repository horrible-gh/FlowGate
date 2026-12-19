"""The mention sections of a test card's own cycle (``flow.card.settings.test_cycle``).

The execution AI writes the scenario and runs its cases itself; the review AI writes each case's result; a
rejection goes to the execution AI's rework. No report (TSR) is made.
"""
from __future__ import annotations

from typing import Optional

_SCENARIO_TEXT = {
    "ko": {
        "heading": "## 시나리오 작성 · 케이스 실시\n---\n",
        "intro": ("이 카드의 실행 AI가 시나리오를 쓰고 케이스를 직접 실시한다. 서버는 실시와 증빙만 기록하고, "
                  "케이스를 스스로 실행하거나 다시 실행하지 않는다.\n"),
        "start_doc": "- 요구사항 문서(시작 카드의 요구사항 또는 버그): GET {api}/document/{start_doc_id}\n",
        "without_cases": "- 이 TS에는 케이스가 없다. 요구사항으로 케이스를 써서 저장한다.\n",
        "with_cases": ("- 이 TS에는 미리 쓴 케이스가 있다. 요구사항과 실제 동작에 비추어 읽고 틀린 케이스만 고쳐 저장한다. "
                       "실행 결과에 맞추려고 기대값을 바꾸지 않는다.\n"),
        "save": ("- TS 저장: POST {api}/documents/{doc_id}/test-spec/scenario (같은 Bearer) "
                 "{{\"expected_revision\", \"content\", \"body_chars\", \"body_sha256\"}}. 저장해도 토큰은 소비되지 않는다. "
                 "형식: GET {api}/help/items/authoring_guide/TS\n"),
        "run": ("- 저장한 뒤 케이스를 고른 순서대로 실시한다.\n"
                "  - code 케이스: POST {api}/documents/{doc_id}/test-spec/cases/<case_id>/run (같은 Bearer, 빈 본문). "
                "한 번에 하나씩, 앞 실행이 끝난 뒤 다음을 시작한다. 케이스 하나의 제한 시간은 케이스의 timeout_sec, "
                "없으면 카드의 verify_run_sec({verify_run_sec}초)다.\n"
                "  - ai 케이스: 직접 확인하고 증빙과 함께 결과 입력으로 기록한다. human · external 케이스는 사람이 기록한다.\n"
                "  - 실시하지 않을 케이스는 BLOCKED와 skip_reason(안함 사유)으로 기록한다.\n"
                "- 끝까지 돌았지만 실패한 케이스도 실시다. 합격·불합격(결과)은 검수 AI가 케이스마다 쓴다.\n"
                "- 실시한 뒤 TS를 다시 저장하면 바뀐 케이스는 미실시로 돌아간다. 바뀌지 않은 케이스의 실시는 이어진다.\n"
                "- 끝내면 셀프 체크가 필수 케이스가 지금 소스에서 모두 실시인지 본다. 아니면 그 케이스를 들고 이 요청이 "
                "다시 온다(검수 횟수를 쓰지 않음). 모두 실시면 시나리오가 검수로 간다.\n"
                "- 전체 제한 시간은 카드의 time_limit_sec({time_limit_sec}초)다. 레포트(TSR)는 만들지 않는다.\n"),
        "self_check": ("- 셀프 체크로 돌아온 요청이다. 다음 필수 케이스가 지금 소스에서 실시되지 않았다: {cases}. "
                       "이 케이스를 실시하고 끝낸다.\n"),
    },
    "en": {
        "heading": "## Scenario writing and case runs\n---\n",
        "intro": ("This card's execution AI writes the scenario and runs its cases itself. The server records the runs and "
                  "their evidence only; it never runs or reruns a case by itself.\n"),
        "start_doc": "- The requirement document (the start card's requirement or bug): GET {api}/document/{start_doc_id}\n",
        "without_cases": "- This TS has no cases. Write the cases from the requirement and save them.\n",
        "with_cases": ("- This TS has cases written beforehand. Read them against the requirement and the actual behaviour "
                       "and correct only the wrong ones. Never change an expected result to match a run result.\n"),
        "save": ("- Saving the TS: POST {api}/documents/{doc_id}/test-spec/scenario (same Bearer) "
                 "{{\"expected_revision\", \"content\", \"body_chars\", \"body_sha256\"}}. Saving does not consume the "
                 "token. Format: GET {api}/help/items/authoring_guide/TS\n"),
        "run": ("- After saving, run the cases in the order you choose.\n"
                "  - A code case: POST {api}/documents/{doc_id}/test-spec/cases/<case_id>/run (same Bearer, empty body), "
                "one at a time, the next after the previous run ended. One case runs within its own timeout_sec, else the "
                "card's verify_run_sec ({verify_run_sec} seconds).\n"
                "  - An ai case: check it yourself and record it with its evidence through the result entry. A person "
                "records human and external cases.\n"
                "  - A case you do not run: record BLOCKED with a skip_reason.\n"
                "- A case that ran to the end but failed is run all the same. The review AI writes each case's pass / "
                "fail.\n"
                "- Saving the TS after a run makes a changed case not run again; an unchanged case keeps its run.\n"
                "- When you end, the self-check looks at whether every required case is run on the current source. If not, "
                "this request comes back with those cases (no review count used). If so, the scenario goes to review.\n"
                "- The whole request runs within the card's time_limit_sec ({time_limit_sec} seconds). No report (TSR) is "
                "made.\n"),
        "self_check": ("- This request was returned by the self-check. These required cases are not run on the current "
                       "source: {cases}. Run them, then end.\n"),
    },
    "ja": {
        "heading": "## シナリオ作成・ケース実施\n---\n",
        "intro": ("このカードの実行AIがシナリオを書き、ケースを自分で実施する。サーバーは実施と証跡だけを記録し、"
                  "ケースを自分で実行・再実行しない。\n"),
        "start_doc": "- 要件文書(開始カードの要件またはバグ): GET {api}/document/{start_doc_id}\n",
        "without_cases": "- このTSにはケースがない。要件からケースを書いて保存する。\n",
        "with_cases": ("- このTSには事前に書かれたケースがある。要件と実際の動作に照らして読み、誤ったケースだけを修正して保存する。"
                       "実行結果に合わせて期待値を変えない。\n"),
        "save": ("- TSの保存: POST {api}/documents/{doc_id}/test-spec/scenario (同じBearer) "
                 "{{\"expected_revision\", \"content\", \"body_chars\", \"body_sha256\"}}。保存してもトークンは消費されない。"
                 "形式: GET {api}/help/items/authoring_guide/TS\n"),
        "run": ("- 保存した後、ケースを選んだ順に実施する。\n"
                "  - codeケース: POST {api}/documents/{doc_id}/test-spec/cases/<case_id>/run (同じBearer、空の本文)。"
                "一度に一つずつ、前の実行が終わってから次を始める。ケース1つの制限時間はケースの timeout_sec、"
                "なければカードの verify_run_sec({verify_run_sec}秒)。\n"
                "  - aiケース: 自分で確認し、証跡とともに結果入力で記録する。human・external ケースは人が記録する。\n"
                "  - 実施しないケースは BLOCKED と skip_reason(実施しない理由)で記録する。\n"
                "- 最後まで動いたが失敗したケースも実施である。合格・不合格(結果)はレビューAIがケースごとに書く。\n"
                "- 実施後にTSを保存し直すと、変わったケースは未実施に戻る。変わらないケースの実施は引き継がれる。\n"
                "- 終えるとセルフチェックが、必須ケースが今のソースですべて実施かを見る。そうでなければそのケースを持って"
                "この依頼が戻る(レビュー回数は使わない)。すべて実施ならシナリオがレビューへ進む。\n"
                "- 全体の制限時間はカードの time_limit_sec({time_limit_sec}秒)。レポート(TSR)は作らない。\n"),
        "self_check": ("- セルフチェックで戻った依頼である。次の必須ケースが今のソースで実施されていない: {cases}。"
                       "これらを実施して終える。\n"),
    },
}


def _words(locale: Optional[str]) -> dict:
    return _SCENARIO_TEXT.get(locale or "ko") or _SCENARIO_TEXT["ko"]


def scenario_block(api_base_url: str, doc: dict, *, has_cases: bool, locale: Optional[str],
                   start_doc_id: Optional[str] = None, self_check_case_ids: Optional[list] = None,
                   times: Optional[dict] = None) -> str:
    """The execution AI's section, in its locale (Korean by default)."""
    words = _words(locale)
    times = times or {}
    start = words["start_doc"] if start_doc_id and start_doc_id != doc["doc_id"] else ""
    returned = words["self_check"] if self_check_case_ids else ""
    body = start + returned + (words["with_cases"] if has_cases else words["without_cases"]) + words["save"] + words["run"]
    return words["heading"] + words["intro"] + body.format(
        api=api_base_url, doc_id=doc["doc_id"], start_doc_id=start_doc_id,
        cases=", ".join(self_check_case_ids or ()), verify_run_sec=times.get("verify_run_sec", "-"),
        time_limit_sec=times.get("time_limit_sec", "-")) + "\n"


def build_direct_run_mention(*, doc: dict, api_base_url: str, raw_token: str, locale: Optional[str] = None,
                             ref_doc_ids: Optional[list] = None, start_doc_id: Optional[str] = None,
                             self_check_case_ids: Optional[list] = None) -> str:
    """The execution AI's mention: write the scenario, run its cases, end."""
    from flowgate.delivery.verify.runs import service as runner  # noqa: PLC0415 — the TS reader and helpers
    from flowgate.delivery.verify.runs import spec as test_spec  # noqa: PLC0415
    from flowgate.delivery.verify.runs.run_state import terminal_prompt  # noqa: PLC0415
    text = runner._read_doc_content_or_empty(doc)
    cases = test_spec.parse_spec(text)["cases"]
    try:
        times = runner.execution_time_settings(doc, cases=[])
    except Exception:  # noqa: BLE001 — the times are shown only
        times = {}
    lines = []
    for case in cases:
        check, checker = test_spec.case_check(case)
        who = check if check == "code" else f"{check}/{checker or 'ai'}"
        required = "required" if case.get("required") else "optional"
        lines.append(f"- {case['case_id']} ({who}, {required}): {case.get('title') or ''}")
    block = scenario_block(api_base_url, doc, has_cases=test_spec.is_spec_content(text) and test_spec.has_cases(text),
                           locale=locale, start_doc_id=start_doc_id, self_check_case_ids=self_check_case_ids,
                           times=times)
    return terminal_prompt.prepare(
        "## Document information\n"
        "---\n"
        f"project: {doc.get('project_id')}\n"
        f"module: {doc.get('module') or 'none'}\n"
        f"group: {doc.get('group_id')}\n"
        "type: TS (test specification, test_contract_version: 2)\n"
        f"title: {doc.get('title') or ''}\n\n"
        f"{block}"
        "## Test card values\n"
        "---\n"
        f"TS: {doc['doc_id']}\n"
        f"How to run cases, record results and evidence, and handle remarks: GET {api_base_url}/help/items/cards/test\n"
        "Use the Bearer below. Only this TS is authorized.\n\n"
        "## Records\n"
        "---\n"
        "Do NOT write or upload TSR markdown: no report is made. Record PASS / FAIL only for what you actually ran or "
        "checked, BLOCKED with a skip_reason for a case you do not run. Never weaken an expected result.\n\n"
        "Cases of the scenario as this request found them (after a save, the saved cases count):\n"
        f"{chr(10).join(lines) or '- (none)'}\n\n"
        f"{runner._reference_section(api_base_url, doc['doc_id'], ref_doc_ids)}"
        "## Authorization\n"
        "---\n"
        f"Authorization: Bearer {raw_token}\n", kind="test_direct_run", locale=locale)


def rework_section(api_base_url: str, doc: dict) -> str:
    """The rework of a rejected scenario: the review AI's failed cases run again, then the scenario is resubmitted."""
    doc_id = doc["doc_id"]
    return (
        "## Test case rework\n"
        "---\n"
        f"The review AI wrote each case's result: GET {api_base_url}/documents/{doc_id}/test-spec/case-reviews "
        "(per case: execution, review_result, review_note, evidence).\n"
        "- Fix what the notes point at (the source, or a wrong case), then run each failed case again with this Bearer: "
        f"POST {api_base_url}/documents/{doc_id}/test-spec/cases/<case_id>/run for a code case, the result entry for "
        "an ai case. The server never runs a case by itself.\n"
        "- Run the cases before you submit the edit below: the edit ends this token. A case you change in the edit is not "
        "run on the new revision; an unchanged case keeps its run.\n"
        "- Then submit the TS with the edit below (its revision must move) and answer each rejection finding.\n"
    )


def case_review_body(api_base_url: str, doc_id: str) -> str:
    """The review AI's per-case result, written before its verdict."""
    return (
        f"Read each case's run and evidence: GET {api_base_url}/documents/{doc_id}/test-spec/case-reviews "
        "(per case: execution = not_run / done / broken / skipped; evidence).\n"
        f"Before the verdict, write a result for every case: POST {api_base_url}/documents/{doc_id}/test-spec/case-reviews "
        "(same Bearer) {\"results\": [{\"case_id\": \"TC-001\", \"result\": \"pass\" | \"fail\", \"note\": \"...\"}]}.\n"
        "- pass: the case ran (done) or was skipped with a valid reason, and its evidence meets the expected result.\n"
        "- fail: a note is required. A case that ran to the end but failed is done, and its result is fail.\n"
        "- A required case with a fail result is an issue of your verdict: the execution AI reworks it.\n"
        "- The server refuses a pass or issues verdict while any case has no result (409 case_reviews_missing, not run "
        "cases included: write fail with a note), and a pass verdict over a required case whose result is fail "
        "(409 case_review_failed).\n"
    )
