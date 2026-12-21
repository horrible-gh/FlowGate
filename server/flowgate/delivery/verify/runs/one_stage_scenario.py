"""The scenario section of a one-stage test card's mention: its words per locale and the block built from them."""
from __future__ import annotations

from typing import Optional


# what the work AI of a one-stage test card (no ``scenario_pre_approval``) does with the scenario it finds.
# ``with_cases``: cases were written beforehand (a chat AI or a person); ``without_cases``: it writes them. The kinds of a
# change reason (``scenario_fix`` / ``expected_change``) are the ones the report reads (``tsr_report.SCENARIO_CHANGE_KINDS``).
_ONE_STAGE_SCENARIO_TEXT = {
    "ko": {
        "heading": "## 시나리오 작성 · 실행 (한 단계)\n---\n",
        "intro": "이 카드는 시나리오 작성과 실행을 한 단계로 한다. 이 TS는 검수·승인 전의 초안이다.\n",
        "start_doc": "- 요구사항 문서(시작 카드의 요구사항 또는 버그)는 여기서 읽는다: GET {api}/document/{start_doc_id}\n",
        "rejected": (
            "- 지난 레포트({report_id})가 검수에서 반려되어 이 시도가 열렸다. 실행 전에 검수 지적을 읽는다: "
            "GET {api}/document/{report_id} 의 ai_review·ai_review_history(검수 AI 지적)와 "
            "rejection_reason·rejection_history(반려 사유).\n"
            "- 지적이 시나리오를 가리키면 케이스를 고쳐 저장한다. 고친 케이스마다 이 절의 비고 규칙"
            "(`scenario_fix:` / `expected_change:`)을 그대로 따른다. 레포트(TSR)는 서버가 실행 결과로 다시 만든다. "
            "레포트를 직접 고치지 않는다.\n"),
        "without_cases": "- 이 TS에는 케이스가 없다. 요구사항으로 케이스를 직접 써서 저장한다.\n",
        "with_cases": (
            "- 이 TS에는 미리 쓴 케이스가 있다. 케이스마다 요구사항과 실제 동작에 비추어 읽어 보고, 맞으면 그대로 둔다.\n"
            "- 틀린 케이스는 고쳐서 저장한다. 고친 케이스마다(추가·삭제 포함) 무엇을 왜 고쳤는지 비고 한 건으로 남기고, "
            "첫머리에 구분을 적는다.\n"
            "  - `scenario_fix:` 시나리오 오류를 바로잡음 — 절차·조건·명령·케이스 구성이 틀렸다.\n"
            "  - `expected_change:` 기대값을 바꿈 — 요구사항에 비추어 기대 결과 자체가 틀렸다. 근거가 된 요구사항을 적는다.\n"
            "- 실행 결과에 맞추려고 기대값을 바꾸지 않는다. 결과가 기대값과 달라도 기대값은 그대로 둔다. 그 FAIL은 결과를 "
            "기록하는 단계에서 남는다: code 케이스는 FlowGate의 실행이, 그 밖의 케이스는 이 요청 뒤의 결과 입력 요청이 "
            "기록한다. 이 요청에서는 FAIL을 포함해 어떤 결과도 기록하지 않는다.\n"
            "- 비고: POST {api}/documents/{doc_id}/test-spec/cases/<case_id>/remarks "
            "{{\"text\": \"scenario_fix: <무엇을 왜 고쳤는지>\", \"phase\": \"case_write\"}} (같은 Bearer). "
            "삭제할 케이스의 비고는 삭제를 저장하기 전에, 추가한 케이스의 비고는 저장한 뒤에 남긴다.\n"
            "- 레포트의 「시나리오 변경」 절에 단계 시작 때와 실행 때의 케이스 차이와 이 비고가 실린다. "
            "비고가 없는 변경은 「사유 없음」으로 표시된다.\n"),
        "save": ("- TS 저장: POST {api}/documents/{doc_id}/test-spec/scenario (같은 Bearer)\n"
                 "  {{\"expected_revision\": <GET {api}/document/{doc_id} 의 revision_no>, \"content\": \"<TS 전체>\", "
                 "\"body_chars\": <content 글자 수>, \"body_sha256\": \"<content의 UTF-8 sha256>\"}}\n"
                 "  - content는 명세 형식으로 쓰고 기존 머리말(문서 식별 항목)을 그대로 둔다. 머리말에 test_contract_version: 2, "
                 "케이스는 '### TC-001: <제목>' 형식이다 (작성 규칙: GET {api}/help/items/authoring_guide/TS).\n"
                 "  - 저장해도 이 토큰은 소비되지 않는다. 응답의 revision_no를 다음 저장의 expected_revision으로 쓴다.\n"
                 "  - inbox의 action edit는 이 토큰으로 쓸 수 없다. 실행 중에는 저장할 수 없다(409 run_in_progress). "
                 "code 케이스는 FlowGate가 마지막 저장 뒤에 실행한다.\n"
                 "- 아래 케이스 목록은 이 요청 시점의 것이다. TS를 저장한 뒤에는 저장한 케이스가 기준이다.\n"),
    },
    "en": {
        "heading": "## Scenario writing and run (one stage)\n---\n",
        "intro": "This card writes and runs its scenario in one stage. This TS is a draft, not reviewed or approved.\n",
        "start_doc": "- The requirement document (the start card's requirement or bug) is read here: GET {api}/document/{start_doc_id}\n",
        "rejected": (
            "- This attempt was opened because the previous report ({report_id}) was rejected in its review. Read the "
            "review findings before running: ai_review / ai_review_history (the review AI's findings) and "
            "rejection_reason / rejection_history (the rejection) of GET {api}/document/{report_id}.\n"
            "- Where a finding points at the scenario, correct the cases and save them. Each case you change "
            "follows this section's remark rule (`scenario_fix:` / `expected_change:`) as it is. The server builds the "
            "report (TSR) again from the run's results; never edit the report yourself.\n"),
        "without_cases": "- This TS has no cases. Write the cases from the requirement yourself and save them "
                         "(FlowGate runs the code Cases).\n",
        "with_cases": (
            "- This TS has cases written beforehand. Read each case against the requirement and the actual behaviour; "
            "keep it as it is when it is right.\n"
            "- Correct a wrong case and save it. For each case you change (added and removed ones too) leave one remark "
            "saying what you changed and why, headed by its kind:\n"
            "  - `scenario_fix:` corrected a scenario error -- the procedure, a condition, a command or the case set was "
            "wrong.\n"
            "  - `expected_change:` changed the expected result -- the expected result itself was wrong against the "
            "requirement. Name the requirement it rests on.\n"
            "- Never change an expected result to match the run result. When the result differs from the expected one, "
            "keep the expected result. That FAIL is recorded at the result step: FlowGate's run records it for a code "
            "Case, the result-entry request after this one for any other Case. Record no result in this request, FAIL "
            "included.\n"
            "- Remark: POST {api}/documents/{doc_id}/test-spec/cases/<case_id>/remarks "
            "{{\"text\": \"scenario_fix: <what you changed and why>\", \"phase\": \"case_write\"}} (same Bearer). "
            "Leave the remark of a case you remove before saving the removal, of a case you add after saving it.\n"
            "- The report's \"Scenario Changes\" section lists the case differences between the stage start and the run "
            "with these remarks. A change without a remark shows \"no reason given\".\n"),
        "save": ("- Saving the TS: POST {api}/documents/{doc_id}/test-spec/scenario (same Bearer)\n"
                 "  {{\"expected_revision\": <revision_no of GET {api}/document/{doc_id}>, \"content\": \"<the whole TS>\", "
                 "\"body_chars\": <characters of content>, \"body_sha256\": \"<UTF-8 sha256 of content>\"}}\n"
                 "  - Write content as a specification and keep the existing frontmatter (the document identity) as it is: "
                 "test_contract_version: 2 in the frontmatter, cases as '### TC-001: <title>' (authoring rules: "
                 "GET {api}/help/items/authoring_guide/TS).\n"
                 "  - Saving does not consume this token. Use the revision_no of the response as the expected_revision of "
                 "your next save.\n"
                 "  - The inbox action edit does not accept this token. It cannot be saved while a run is in progress "
                 "(409 run_in_progress). FlowGate runs the code Cases after your last save.\n"
                 "- The case lists below are those of this request. After you save the TS, the cases you saved are "
                 "the ones that count.\n"),
    },
    "ja": {
        "heading": "## シナリオ作成・実行 (一段階)\n---\n",
        "intro": "このカードはシナリオの作成と実行を一段階で行う。このTSはレビュー・承認前の草案である。\n",
        "start_doc": "- 要件文書(開始カードの要件またはバグ)はここで読む: GET {api}/document/{start_doc_id}\n",
        "rejected": (
            "- 前回のレポート({report_id})がレビューで差し戻されたため、この試行が開かれた。実行前にレビュー指摘を読む: "
            "GET {api}/document/{report_id} の ai_review・ai_review_history(レビューAIの指摘)と"
            "rejection_reason・rejection_history(差し戻し理由)。\n"
            "- 指摘がシナリオを指していればケースを修正して保存する。修正したケースごとにこの節の備考規則"
            "(`scenario_fix:` / `expected_change:`)をそのまま守る。レポート(TSR)は実行結果からサーバーが作り直す。"
            "レポートを自分で修正しない。\n"),
        "without_cases": "- このTSにはケースがない。要件からケースを自分で書いて保存する。\n",
        "with_cases": (
            "- このTSには事前に書かれたケースがある。ケースごとに要件と実際の動作に照らして読み、正しければそのままにする。\n"
            "- 誤ったケースは修正して保存する。修正したケースごと(追加・削除を含む)に何をなぜ修正したかを備考1件で残し、"
            "先頭に区分を書く。\n"
            "  - `scenario_fix:` シナリオの誤りを修正 — 手順・条件・コマンド・ケース構成が誤っていた。\n"
            "  - `expected_change:` 期待値を変更 — 要件に照らして期待結果そのものが誤っていた。根拠の要件を書く。\n"
            "- 実行結果に合わせるために期待値を変えない。結果が期待値と異なっても期待値はそのままにする。そのFAILは結果を"
            "登録する段階で記録される: codeケースはFlowGateの実行が、それ以外のケースはこの依頼の後の結果入力の依頼が"
            "記録する。この依頼ではFAILを含めどの結果も登録しない。\n"
            "- 備考: POST {api}/documents/{doc_id}/test-spec/cases/<case_id>/remarks "
            "{{\"text\": \"scenario_fix: <何をなぜ修正したか>\", \"phase\": \"case_write\"}} (同じBearer)。"
            "削除するケースの備考は削除を保存する前に、追加したケースの備考は保存した後に残す。\n"
            "- レポートの「シナリオ変更」節に段階開始時と実行時のケースの差分とこの備考が載る。"
            "備考のない変更は「理由なし」と表示される。\n"),
        "save": ("- TSの保存: POST {api}/documents/{doc_id}/test-spec/scenario (同じBearer)\n"
                 "  {{\"expected_revision\": <GET {api}/document/{doc_id} のrevision_no>, \"content\": \"<TS全体>\", "
                 "\"body_chars\": <contentの文字数>, \"body_sha256\": \"<contentのUTF-8 sha256>\"}}\n"
                 "  - contentは仕様形式で書き、既存のフロントマター(文書の識別項目)はそのまま残す。フロントマターに"
                 "test_contract_version: 2、ケースは '### TC-001: <タイトル>' 形式 (作成規則: GET {api}/help/items/authoring_guide/TS)。\n"
                 "  - 保存してもこのトークンは消費されない。応答のrevision_noを次の保存のexpected_revisionに使う。\n"
                 "  - inboxのaction editはこのトークンでは使えない。実行中は保存できない(409 run_in_progress)。"
                 "codeケースは最後の保存の後にFlowGateが実行する。\n"
                 "- 以下のケース一覧はこの依頼時点のものである。TSを保存した後は保存したケースが基準である。\n"),
    },
}


def _one_stage_scenario_block(api_base_url: str, doc_id: str, has_cases: bool, locale: Optional[str],
                              rejected_report_id: Optional[str] = None, start_doc_id: Optional[str] = None) -> str:
    """the scenario section of a one-stage test card's mention, in its locale (Korean by default).
    ``rejected_report_id`` (the card's report rejected in its review: this attempt runs the test again) tells
    the work AI that the report was rejected and where it reads the review findings; None keeps the section as it was.
    ``start_doc_id`` (the Flow's start card document, requirement R or bug B) tells where the requirement the
    cases are written from is read, with or without cases; None (not found) keeps the section as it was."""
    words = _ONE_STAGE_SCENARIO_TEXT.get(locale or "ko") or _ONE_STAGE_SCENARIO_TEXT["ko"]
    body = words["with_cases"] if has_cases else words["without_cases"]
    rejected = words["rejected"] if rejected_report_id else ""
    start = words["start_doc"] if start_doc_id and start_doc_id != doc_id else ""
    return (words["heading"] + words["intro"]
            + (start + rejected + body + words["save"]).format(
                api=api_base_url, doc_id=doc_id, report_id=rejected_report_id, start_doc_id=start_doc_id)
            + "\n")
