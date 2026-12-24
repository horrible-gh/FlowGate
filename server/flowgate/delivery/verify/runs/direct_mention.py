"""The mention sections of a test card's own cycle (``flow.card.settings.test_cycle``).

The execution AI writes the scenario and runs its cases itself; the review AI writes each case's result; a
rejection goes to the execution AI's rework. No report (TSR) is made.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.shared import ai_run_ports

_log = logging.getLogger(__name__)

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
                "  - ai · human 케이스: 직접 확인하고 증빙과 함께 결과 입력으로 기록한다. 확인할 수 없으면 사유를 적고 안함으로 둔다. "
                "external 케이스는 사람이 기록한다.\n"
                "  - 실시하지 않을 케이스는 BLOCKED와 skip_reason(안함 사유)으로 기록한다.\n"
                "- 끝까지 돌았지만 실패한 케이스도 실시다. 합격·불합격(결과)은 검수 AI가 케이스마다 쓴다.\n"
                "- 실시한 뒤 TS를 다시 저장하면 바뀐 케이스는 미실시로 돌아간다. 바뀌지 않은 케이스의 실시는 이어진다.\n"
                "- 끝내면 셀프 체크가 모든 케이스가 지금 소스에서 실시 또는 안함인지 본다. 아니면 그 케이스를 들고 이 요청이 "
                "다시 온다(검수 횟수를 쓰지 않음). 남은 케이스가 없으면 시나리오가 검수로 간다.\n"
                "- 전체 제한 시간은 카드의 time_limit_sec({time_limit_sec}초)다. 레포트(TSR)는 만들지 않는다.\n"),
        "self_check": ("- 셀프 체크로 돌아온 요청이다. 다음 케이스가 지금 소스에서 실시되지 않았다: {cases}. "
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
                "  - An ai or human case: check it yourself and record it with its evidence through the result entry; one "
                "you cannot check is left skipped with its reason. A person records external cases.\n"
                "  - A case you do not run: record BLOCKED with a skip_reason.\n"
                "- A case that ran to the end but failed is run all the same. The review AI writes each case's pass / "
                "fail.\n"
                "- Saving the TS after a run makes a changed case not run again; an unchanged case keeps its run.\n"
                "- When you end, the self-check looks at whether every case is run or skipped on the current source. If not, "
                "this request comes back with those cases (no review count used). If so, the scenario goes to review.\n"
                "- The whole request runs within the card's time_limit_sec ({time_limit_sec} seconds). No report (TSR) is "
                "made.\n"),
        "self_check": ("- This request was returned by the self-check. These cases are not run on the current "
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
                "  - ai・humanケース: 自分で確認し、証跡とともに結果入力で記録する。確認できなければ理由を書いて実施しないにする。"
                "external ケースは人が記録する。\n"
                "  - 実施しないケースは BLOCKED と skip_reason(実施しない理由)で記録する。\n"
                "- 最後まで動いたが失敗したケースも実施である。合格・不合格(結果)はレビューAIがケースごとに書く。\n"
                "- 実施後にTSを保存し直すと、変わったケースは未実施に戻る。変わらないケースの実施は引き継がれる。\n"
                "- 終えるとセルフチェックが、すべてのケースが今のソースで実施または実施しないになっているかを見る。そうでなければ"
                "そのケースを持ってこの依頼が戻る(レビュー回数は使わない)。残りがなければシナリオがレビューへ進む。\n"
                "- 全体の制限時間はカードの time_limit_sec({time_limit_sec}秒)。レポート(TSR)は作らない。\n"),
        "self_check": ("- セルフチェックで戻った依頼である。次のケースが今のソースで実施されていない: {cases}。"
                       "これらを実施して終える。\n"),
    },
}


_STEPS = {
    "ko": ("- 시나리오와 케이스별 현재 상태: GET {api}/test-scenarios/{sid}\n"
           "- 케이스 등록: POST {api}/test-scenarios/{sid}/cases {{\"cases\": [{{\"case_label\": \"TC-001\", \"title\", "
           "\"check_method\": \"code\"|\"manual\", \"checker\": \"ai\"|\"human\"|\"external\", \"content\", "
           "\"procedure\", \"expected\", \"run_command\", \"run_cwd\", \"automation_ref\", \"timeout_sec\"}}]}} "
           "(Idempotency-Key 헤더). 수정: PATCH {api}/test-cases/<case_id> (정의 칸을 바꾸면 "
           "expected_definition_version). 케이스는 지우지 않는다(지우기는 사람·채팅만): 필요 없는 manual 케이스는 "
           "이유를 적고 안함(결과 {{\"state\": \"skipped\", \"skip_reason\"}})으로 두고, code 케이스는 PATCH로 고친다.\n"
           "- 실행: POST {api}/test-cases/<case_id>/runs, 여러 개는 POST {api}/test-scenarios/{sid}/runs "
           "{{\"case_ids\"}} 또는 {{\"open_cases\": true}}. code 케이스는 서버가 실행하고 결과와 output 증빙을 기록한다. "
           "한 시나리오의 code 실행은 한 번에 하나다. {{\"open_cases\": true}}는 남은 케이스만 실행한다. 정의가 바뀐 불합격 "
           "케이스(rerun_reason이 definition_changed)와 소스가 바뀐 불합격·불량 케이스(source_changed)는 실시·안함으로 "
           "보여도 남은 케이스다: 검수 지적이 없거나 "
           "바뀐 파일과 관련이 없어 보여도 반드시 다시 실행한다. 그 밖에 이미 실시했거나 안함인 케이스는 검수 지적을 "
           "처리할 때, 또는 합격한 뒤에 바뀐 소스와 관련 있을 때만 {{\"case_ids\"}}로 다시 실행한다. 실행한 뒤로 소스가 "
           "그대로면 합격·불합격이 있는 케이스의 재실행은 거절된다(409 case_already_judged).\n"
           "- manual 케이스(ai · human): 실행을 연 뒤 직접 확인하고 증빙 POST {api}/test-case-runs/<exec_id>/evidence "
           "(multipart file, kind), 결과 POST {api}/test-case-runs/<exec_id>/result {{\"state\": \"done\", \"outcome\": "
           "\"pass\"|\"fail\", \"actual\"}} 또는 {{\"state\": \"skipped\", \"skip_reason\"}}. 확인할 수 없으면 "
           "사유를 적고 안함으로 둔다. external 케이스는 사람이 기록한다.\n"
           "- 케이스 정의를 고치면 그 케이스만 다시 실행이 필요하다. 합격·불합격은 검수 AI가 케이스마다 쓴다.\n"
           "- 끝내기 전 확인: GET {api}/test-scenarios/{sid}/open-cases. 끝내면 셀프 체크가 같은 판정으로 모든 케이스를 "
           "본다. 실시도 안함도 아닌 케이스나, 정의·소스가 바뀐 뒤 다시 실행하지 않은 불합격·불량 케이스가 남으면 그 케이스를 "
           "들고 이 요청이 다시 온다(검수 횟수를 쓰지 않음). "
           "사람이 아직 기록하지 않은 external 케이스도 남은 케이스다: 이유를 적고 안함으로 둔다.\n"
           "- 케이스 하나의 제한 시간은 timeout_sec, 없으면 카드의 verify_run_sec({verify_run_sec}초). 전체 제한 시간은 "
           "time_limit_sec({time_limit_sec}초).\n"),
    "en": ("- The scenario and each case's current state: GET {api}/test-scenarios/{sid}\n"
           "- Register cases: POST {api}/test-scenarios/{sid}/cases {{\"cases\": [{{\"case_label\": \"TC-001\", \"title\", "
           "\"check_method\": \"code\"|\"manual\", \"checker\": \"ai\"|\"human\"|\"external\", \"content\", "
           "\"procedure\", \"expected\", \"run_command\", \"run_cwd\", \"automation_ref\", \"timeout_sec\"}}]}} "
           "(Idempotency-Key header). Change: PATCH {api}/test-cases/<case_id> (expected_definition_version when a "
           "definition field changes). Never remove a case (only a person or a chat removes one): leave an unneeded "
           "manual case skipped with its reason (result {{\"state\": \"skipped\", \"skip_reason\"}}); fix a code case "
           "with PATCH.\n"
           "- Run: POST {api}/test-cases/<case_id>/runs, several with POST {api}/test-scenarios/{sid}/runs "
           "{{\"case_ids\"}} or {{\"open_cases\": true}}. The server runs a code case and records its result and output "
           "evidence. One code run per scenario at a time. {{\"open_cases\": true}} runs only the cases left. A failed "
           "case whose definition changed (rerun_reason definition_changed) and a failed or broken case whose source "
           "changed (source_changed) are among them, also while they show as "
           "done or skipped: always run it again, with no review remark and whether or not the change seems to concern "
           "it. Run any other case already done or skipped again (with {{\"case_ids\"}}) only to handle a review "
           "remark, or when the source changed since its pass and the change concerns it. While the source is the same "
           "as in its run, a new run of a case with a pass or fail verdict is refused (409 case_already_judged).\n"
           "- A manual case (ai or human): open its run, check it yourself, add evidence POST {api}/test-case-runs/<exec_id>/evidence "
           "(multipart file, kind) and the result POST {api}/test-case-runs/<exec_id>/result {{\"state\": \"done\", "
           "\"outcome\": \"pass\"|\"fail\", \"actual\"}} or {{\"state\": \"skipped\", \"skip_reason\"}}. Leave a "
           "case you cannot check skipped with its reason. A person records external cases.\n"
           "- Changing a case's definition needs a new run of that case only. The review AI writes each case's verdict.\n"
           "- Before you end: GET {api}/test-scenarios/{sid}/open-cases. When you end, the self-check judges every case "
           "the same way; a case neither done nor skipped, or a failed or broken one not run again since its definition "
           "or source changed, brings this request back (no review count used). An external case no one has recorded yet is left "
           "too: leave it skipped with its reason.\n"
           "- One case runs within its timeout_sec, else the card's verify_run_sec ({verify_run_sec} seconds); the whole "
           "request within time_limit_sec ({time_limit_sec} seconds).\n"),
}
_API_TEXT = {
    "ko": {"heading": "## 시나리오 · 케이스 실시 (시나리오 API)\n---\n",
           "intro": ("이 카드의 시나리오는 시나리오 API로만 쓴다. 기준 문서 {doc_id}의 본문은 쓰지 않는다"
                     "(409 scenario_is_api_only). 레포트(TSR)는 만들지 않는다.\n"),
           "self_check": ("- 셀프 체크로 돌아온 요청이다. 다음 케이스가 지금 정의·지금 소스에서 끝나지 않았다: "
                          "{cases}. 이 케이스를 실시하고 끝낸다.\n"),
           "no_cases": ("- 셀프 체크로 돌아온 요청이다. 시나리오에 케이스가 하나도 없다. 케이스를 등록하고 실행한 뒤 "
                        "끝낸다.\n"),
           "rejected": ("- 위 반려 사유를 읽고 그에 따라 케이스를 고친다(PATCH {api}/test-cases/<case_id>, 고친 이유는 "
                        "change_note). 고친 케이스는 다시 실행한다. 이 사유가 아래 내용보다 먼저다.\n"),
           "rework": ("- 남은 케이스를 실행하라(GET {api}/test-scenarios/{sid}/open-cases). 아직 실행하지 않은 케이스, 정의나 "
                      "소스가 바뀌어 다시 실행할 케이스, 불량 케이스다. 검수가 등록한 케이스도 빠짐없이 실행한다: 지우거나 "
                      "안함(skip_reason)으로 넘기지 않는다. 불량 케이스는 불량이 된 이유를 없앤 뒤(케이스가 틀렸으면 PATCH "
                      "{api}/test-cases/<case_id>, 고친 이유는 change_note) 다시 실행한다. 케이스는 지우지 않는다(지우기는 "
                      "사람·채팅만). 검수 의견(GET {api}/document/{doc_id}/reviews)과 케이스별 지적(GET "
                      "{api}/test-cases/<case_id>/remarks)을 읽는다. GET {api}/document/{doc_id} 의 rejection_reason은 "
                      "사람이 반려했을 때만 있다. 처리한 지적은 해결로 "
                      "바꾼다(PATCH {api}/test-case-remarks/<remark_id> {{\"state\": \"resolved\"}}). 소스(코드)는 고치지 "
                      "않는다: 불합격은 후속 카드나 채팅에서 고친다. 불합격 판정이 있는 케이스의 지적은 불합격 사유다: 그 "
                      "케이스는 고치지 않고 그 지적도 해결로 바꾸지 않는다. 다만 정의나 소스가 바뀐(rerun_reason이 있는) "
                      "불합격 케이스는 고치지 않은 채로 다시 실행한다. 문서 수정(edit)은 제출하지 않는다: 시나리오가 "
                      "바뀌면(change_seq) 다시 검수로 간다.\n")},
    "en": {"heading": "## Scenario and case runs (scenario API)\n---\n",
           "intro": ("This card's scenario is written through the scenario API only. The body of the anchor document "
                     "{doc_id} is never written (409 scenario_is_api_only). No report (TSR) is made.\n"),
           "self_check": ("- This request was returned by the self-check. These cases are not done on their "
                          "current definition and the current source: {cases}. Run them, then end.\n"),
           "no_cases": ("- This request was returned by the self-check. The scenario has no case. Register the cases "
                        "and run them, then end.\n"),
           "rejected": ("- Read the rejection above and fix the cases it is about (PATCH {api}/test-cases/<case_id>, the "
                        "reason in change_note). Run a fixed case again. That reason comes before what follows.\n"),
           "rework": ("- Run the cases left (GET {api}/test-scenarios/{sid}/open-cases): the ones not run yet, the ones "
                      "to run again because their definition or the source changed, and the broken ones. Run every case "
                      "the review registered too: never remove one and never pass it over as skipped (skip_reason). "
                      "Remove what broke a broken case (when the case is wrong: PATCH {api}/test-cases/<case_id>, the "
                      "reason in change_note), then run it again. Never remove a case (only a person or a chat removes "
                      "one). Read the review's comment and findings (GET {api}/document/{doc_id}/reviews) and each case's "
                      "remarks (GET {api}/test-cases/<case_id>/remarks). rejection_reason of GET "
                      "{api}/document/{doc_id} is set only when a person rejected it. Resolve each remark "
                      "you handled (PATCH {api}/test-case-remarks/<remark_id> {{\"state\": \"resolved\"}}). Do not "
                      "change the source (code): a fail is fixed in a later card or a chat. A remark on a case with a "
                      "fail verdict is the fail's reason: leave that case unchanged and that remark unresolved. A failed "
                      "case whose definition or source changed (it has a rerun_reason) is run again unchanged. "
                      "Submit no document edit: a scenario change (change_seq) goes back to review.\n")},
}


# What a changed source means for the cases already run (``_source_changes``): the ones that have to run again, and the
# ones whose pass is kept with the files changed since their runs.
_CHANGED_TEXT = {
    "ko": {"due": ("- 소스가 바뀌어 반드시 다시 실행할 케이스: {cases}. 불합격·불량이거나 판정이 없는 케이스다. 실시·안함으로 "
                   "보여도, 검수 지적이 없어도, 바뀐 파일과 관련이 없어 보여도 모두 다시 실행한다(POST "
                   "{api}/test-scenarios/{sid}/runs {{\"open_cases\": true}} 또는 {{\"case_ids\": [...]}}).\n"),
           "intro": ("- 합격한 뒤 소스가 바뀐 케이스가 있다. 합격은 그대로이고 남은 케이스에도 들어가지 않는다. 아래는 케이스를 "
                     "실행한 뒤로 바뀐 파일이다(지금 작업 트리의 미커밋 변경과 Git이 무시하는 파일 포함). 이 합격 케이스 중 "
                     "바뀐 파일과 관련된 것만 골라 POST {api}/test-scenarios/{sid}/runs {{\"case_ids\": [...]}}로 다시 "
                     "실행하고, 관련 없는 합격 케이스는 실행하지 않는다. 다시 실행하면 합격이 지워지고 검수를 새로 받아야 하므로 "
                     "확인 삼아 함께 실행하지도 않는다.\n"),
           "group": "  - {cases} · 실행 당시 커밋 {commit}\n",
           "unknown": "    - 바뀐 파일 목록을 만들 수 없다. 소스를 보고 관련된 케이스를 고른다.\n",
           "partial": ("    - 실행 당시 소스에 이 커밋에 없는 내용(커밋하지 않은 변경이나 Git이 무시하는 파일)이 있어 목록에서 "
                       "빠진 파일이 있을 수 있다. 소스도 보고 관련된 케이스를 고른다.\n"),
           "more": "    - 이 밖에 {n}개가 더 있다. 소스도 보고 관련된 케이스를 고른다.\n",
           "unread": ("- 합격한 케이스를 실행한 뒤로 소스가 바뀌었는지 확인하지 못했다. 소스를 보고, 바뀐 부분과 관련된 합격 "
                      "케이스가 있으면 그 케이스만 POST {api}/test-scenarios/{sid}/runs {{\"case_ids\": [...]}}로 다시 "
                      "실행한다.\n")},
    "en": {"due": ("- The source changed, so these cases have to run again: {cases}. They failed, are broken or have no "
                   "verdict. Run every one of them, also one shown as done or skipped, one with no review remark and one "
                   "the change does not seem to concern (POST {api}/test-scenarios/{sid}/runs {{\"open_cases\": true}} "
                   "or {{\"case_ids\": [...]}}).\n"),
           "intro": ("- The source changed after some cases passed. Their pass stands and they are not among the cases "
                     "left. These are the files changed since those cases ran (uncommitted changes of the tree now and "
                     "files Git ignores included). Of these passed cases, pick only the ones the files concern and run "
                     "them again with POST {api}/test-scenarios/{sid}/runs {{\"case_ids\": [...]}}; do not run the other "
                     "passed cases, not even as an extra check: a new run drops the pass and needs a new review.\n"),
           "group": "  - {cases} · run on commit {commit}\n",
           "unknown": "    - The changed files cannot be listed. Read the source and pick the cases it concerns.\n",
           "partial": ("    - The run was made on content this commit does not hold (uncommitted changes or files Git "
                       "ignores), so a changed file may be missing here. Read the source too when you pick the cases.\n"),
           "more": "    - {n} more files changed. Read the source too when you pick the cases.\n",
           "unread": ("- Whether the source changed after the passed cases ran could not be checked. Read the source, and "
                      "if a change concerns a passed case, run only that case again with POST "
                      "{api}/test-scenarios/{sid}/runs {{\"case_ids\": [...]}}.\n")},
}
_PATHS_SHOWN = 200    # the changed files listed for the cases of one commit


_NO_CASES = "scenario_no_cases"    # the self-check's entry for a scenario with no case (``test_cycle.NO_CASES``)


def _scenario_cases(scenario: dict) -> list[str]:
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    lines = []
    for case in scenario_store.list_cases(scenario["scenario_id"]):
        who = "code" if case["check_method"] == "code" else f"manual/{case.get('checker') or 'ai'}"
        lines.append(f"- {case['case_label']} [{case['case_id']}] ({who}): {case.get('title') or ''}")
    return lines


def _case_names(cases: list[dict]) -> str:
    return ", ".join(f"{case['case_label']} [{case['case_id']}]" for case in cases)


def _source_changes(scenario: dict, lang: str, api_base_url: str) -> str:
    """The cases the execution AI has to run again because their source changed, then the files changed since the runs
    of the cases whose pass is kept, for it to pick the ones to run again; "" when no source changed. A list that
    cannot be made, or may lack a file, says so."""
    words, where = _CHANGED_TEXT[lang], {"api": api_base_url, "sid": scenario["scenario_id"]}
    try:
        changes = ai_run_ports.source_changes(scenario)
    except Exception:  # noqa: BLE001 -- the request goes out and says that it could not be checked
        _log.warning("changes since the passed runs not read for %s", scenario["scenario_id"], exc_info=True)
        return words["unread"].format(**where)
    lines = [words["due"].format(cases=_case_names(changes["due"]), **where)] if changes["due"] else []
    lines += [words["intro"].format(**where)] if changes["kept"] else []
    for group in changes["kept"]:
        paths = group["paths"]
        lines.append(words["group"].format(cases=_case_names(group["cases"]),
                                           commit=(group["source_commit"] or "-")[:12]))
        if paths is None:
            lines.append(words["unknown"])
            continue
        lines += [f"    - {path if path.isprintable() else ascii(path)}\n" for path in paths[:_PATHS_SHOWN]]
        if len(paths) > _PATHS_SHOWN:
            lines.append(words["more"].format(n=len(paths) - _PATHS_SHOWN))
        if group["partial"]:
            lines.append(words["partial"])
    return "".join(lines)


def build_scenario_mention(*, doc: dict, scenario: dict, api_base_url: str, raw_token: str,
                           locale: Optional[str] = None, ref_doc_ids: Optional[list] = None,
                           start_doc_id: Optional[str] = None, self_check_case_ids: Optional[list] = None,
                           reject_reason: Optional[str] = None) -> str:
    """The execution AI's mention for a scenario kept by the scenario API: its first request, a self-check
    return, or the rework (``reject_reason``) of the cases a review left to run, which the server returned, or of a
    scenario a person rejected."""
    from flowgate.delivery.verify.runs import service as runner  # noqa: PLC0415
    from flowgate.delivery.verify.runs.run_state import terminal_prompt  # noqa: PLC0415
    lang = locale if locale in _API_TEXT else "en" if locale == "ja" else "ko"
    words = _API_TEXT[lang]
    try:
        times = runner.execution_time_settings(doc, cases=[])
    except Exception:  # noqa: BLE001 — the times are shown only
        times = {}
    returned = "" if not self_check_case_ids else (
        words["no_cases"] if list(self_check_case_ids) == [_NO_CASES] else words["self_check"])
    left = str(reject_reason or "").startswith(ai_run_ports.CASES_LEFT_HEADING)       # the server's own return
    body = (returned + (words["rejected"] if reject_reason and not left else "")
            + (words["rework"] if reject_reason else "") + _STEPS[lang])
    block = words["heading"] + (words["intro"] + body).format(
        api=api_base_url, sid=scenario["scenario_id"], doc_id=doc["doc_id"],
        cases=", ".join(self_check_case_ids or ()), verify_run_sec=times.get("verify_run_sec", "-"),
        time_limit_sec=times.get("time_limit_sec", "-")) + _source_changes(scenario, lang, api_base_url) + "\n"
    start = (f"Requirement document (the start card's requirement or bug): GET {api_base_url}/document/{start_doc_id}\n\n"
             if start_doc_id and start_doc_id != doc["doc_id"] else "")
    heading, reason = ((ai_run_ports.CASES_LEFT_HEADING, reject_reason[len(ai_run_ports.CASES_LEFT_HEADING):].strip())
                       if left else ("## Rejection", reject_reason))
    rejection = f"{heading}\n---\n{reason}\n\n" if reject_reason else ""
    return terminal_prompt.prepare(
        "## Document information\n"
        "---\n"
        f"project: {doc.get('project_id')}\n"
        f"module: {doc.get('module') or 'none'}\n"
        f"group: {doc.get('group_id')}\n"
        "type: TS (a test card's scenario anchor; its cases live in the scenario API)\n"
        f"title: {doc.get('title') or ''}\n"
        f"scenario_id: {scenario['scenario_id']}\n\n"
        f"{rejection}{start}{block}"
        "## Records\n"
        "---\n"
        "Record pass / fail only for what you actually ran or checked, skipped with a skip_reason for a case you do "
        "not run. Never weaken an expected result. Write no TS or TSR markdown.\n\n"
        "Cases of the scenario as this request found them:\n"
        f"{chr(10).join(_scenario_cases(scenario)) or '- (none)'}\n\n"
        f"{runner._reference_section(api_base_url, doc['doc_id'], ref_doc_ids)}"
        "## Authorization\n"
        "---\n"
        f"Authorization: Bearer {raw_token}\n", kind="test_scenario_run", locale=locale)


def scenario_rework_mention(doc: dict, api_base_url: str, raw_token: str, reject_reason: Optional[str],
                            locale: Optional[str]) -> Optional[str]:
    """The rework of a rejected scenario anchor (no document edit), or None for a TS of the document era."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    scenario = scenario_store.scenario_of_anchor(doc)
    if scenario is None:
        return None
    return build_scenario_mention(doc=doc, scenario=scenario, api_base_url=api_base_url, raw_token=raw_token,
                                  locale=locale, reject_reason=reject_reason or _stored_rejection(doc) or "-")


def _stored_rejection(doc: dict) -> Optional[str]:
    """The reason the rejected scenario was sent back with, for a rework asked without one."""
    return doc.get("rejection_reason") if doc.get("doc_review_status") == "rejected" else None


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
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    scenario = scenario_store.scenario_of_anchor(doc)
    if scenario is not None:
        return build_scenario_mention(doc=doc, scenario=scenario, api_base_url=api_base_url, raw_token=raw_token,
                                      locale=locale, ref_doc_ids=ref_doc_ids, start_doc_id=start_doc_id,
                                      self_check_case_ids=self_check_case_ids)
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
        lines.append(f"- {case['case_id']} ({who}): {case.get('title') or ''}")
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
        "(per case: execution, review_result, evidence), and each case's remarks: GET "
        f"{api_base_url}/documents/{doc_id}/test-spec/remarks.\n"
        "- Fix what the remarks point at (the source, or a wrong case), then run each failed case again with this "
        f"Bearer: POST {api_base_url}/documents/{doc_id}/test-spec/cases/<case_id>/run for a code case, the result "
        "entry for an ai or human case. The server never runs a case by itself.\n"
        "- Run the cases before you submit the edit below: the edit ends this token. A case you change in the edit is not "
        "run on the new revision; an unchanged case keeps its run.\n"
        "- Then submit the TS with the edit below (its revision must move) and answer each rejection finding.\n"
    )


_REGISTRATION_OPEN = (
    "1. A case the requirement needs but the scenario lacks: register all of them now (POST "
    "{api}/test-scenarios/{sid}/cases, same Bearer, {{\"cases\": [{{\"case_label\", \"title\", "
    "\"check_method\": \"code\"|\"manual\", \"checker\", \"procedure\", \"expected\", \"run_command\"}}]}}). Give a case "
    "you registered no verdict: the execution AI runs it and the next review judges it. Never remove a case (only a "
    "person or a chat removes one).{last}\n")
_REGISTRATION_LAST = " This is the last review in which cases can be registered."
_REGISTRATION_CLOSED = (
    "1. No case can be registered in this review: it is the last one of the card's review count (409 "
    "case_registration_closed). Judge the cases the scenario has. Never remove a case (only a person or a chat "
    "removes one).\n")


def _registration(review_round: Optional[dict]) -> str:
    """Whether the review AI can register cases in this round (``review.review_round``; None: outside a loop)."""
    at = review_round or {}
    if at.get("last"):
        return _REGISTRATION_CLOSED
    return _REGISTRATION_OPEN.replace("{last}", _REGISTRATION_LAST if at.get("next_last") else "")


def case_review_body(api_base_url: str, doc_id: str, review_round: Optional[dict] = None) -> str:
    """The review AI's per-case verdicts, written before it tells the end of its review."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    scenario = scenario_store.get_scenario_by_anchor(doc_id)
    if scenario is not None:
        return (
            "Read the scenario and each case's current state: GET {api}/test-scenarios/{sid} "
            "(cases[].current: run_state, rerun_reason, outcome, exec_id, review_result). A case's runs and evidence: "
            "GET {api}/test-cases/<case_id>/runs, GET {api}/test-case-runs/<exec_id>/evidence.\n"
            "Your job is each case's verdict. Never change a case or the code yourself. Work in this order:\n"
            + _registration(review_round) +
            "2. Skip a case that already has a valid verdict (its current review_result is pass, or fail with no "
            "rerun_reason): do not judge it again. A pass stands when the source changed after its run (basis_state "
            "stale, basis_reasons source_changed): the execution AI already picked the cases the change concerns. "
            "Never ask for a new run of such a case, by a remark or a finding.\n"
            "3. Judge every other case that ran or was skipped (run_state done or skipped, no rerun_reason): POST "
            "{api}/test-scenarios/{sid}/reviews (same Bearer) "
            "{{\"results\": [{{\"case_id\": \"<case_id>\", \"exec_id\": \"<current exec_id>\", "
            "\"verdict\": \"pass\" | \"fail\"}}]}}. Leave a case that has to run (not_run, rerun_needed, broken, or any "
            "rerun_reason) without a verdict: the execution AI runs it.\n"
            "4. Tell the end of the review (see below).\n"
            "How to judge a case:\n"
            "- The case ran as written and its evidence meets the expected result: verdict pass on its latest run "
            "(exec_id).\n"
            "- The code is wrong (the case ran as written and the result misses its expected result): verdict fail "
            "on its latest run (exec_id), and leave the reason as a remark on that case: POST "
            "{api}/test-cases/<case_id>/remarks {{\"text\": \"why it fails\"}}. A verdict carries no note.\n"
            "- The case itself is wrong (its procedure or expected result is mistaken, or it cannot be run as "
            "written): verdict fail too, and leave a remark that says what is wrong with the case.\n"
            "- A fail is fixed in a later card or a chat, never by this card: it does not hold the scenario back.\n"
            "- A case left without a verdict (it has to run) or with a remark open on it: submit issues, and for no "
            "other reason. The body of the target document is one line the server wrote: never report what it "
            "lacks. The scenario goes back to the execution AI; when it returns, read the remarks (GET "
            "{api}/test-cases/<case_id>/remarks), resolve the ones answered (PATCH "
            "{api}/test-case-remarks/<remark_id> {{\"state\": \"resolved\"}}) and judge the cases left.\n"
        ).format(api=api_base_url, sid=scenario["scenario_id"])
    return (
        f"Read each case's run and evidence: GET {api_base_url}/documents/{doc_id}/test-spec/case-reviews "
        "(per case: execution = not_run / done / broken / skipped; evidence).\n"
        "Before the verdict, write a result for every case that ran or was skipped: POST "
        f"{api_base_url}/documents/{doc_id}/test-spec/case-reviews "
        "(same Bearer) {\"results\": [{\"case_id\": \"TC-001\", \"result\": \"pass\" | \"fail\"}]}.\n"
        "- pass: the case ran (done) or was skipped with a valid reason, and its evidence meets the expected result.\n"
        "- fail: a case that ran to the end but failed is done, and its result is fail. A result carries no note: "
        f"leave the reason as a remark on that case: POST {api_base_url}/documents/{doc_id}/test-spec/cases/<case_id>/"
        "remarks {\"text\": \"why it fails\"}.\n"
        "- Then submit. The server decides by the cases, whether pass or issues is sent: every case has a result, fails "
        "included (fixed in a later card or a chat), and the card is done; a case left to run goes back to the "
        "execution AI.\n"
        "- The server refuses the verdict while a case that ran or was skipped has no result (409 "
        "case_reviews_missing).\n"
    )


def scenario_review_text(doc_id: str, review_round: Optional[dict] = None) -> Optional[dict]:
    """The sections of a review request that speak of a verdict on the document, for a scenario kept by the scenario
    API: its review AI judges the cases and tells the end, and the server decides. ``{"instructions", "submission",
    "end"}``; None for any other document (its request stays as it is)."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    if scenario_store.get_scenario_by_anchor(doc_id) is None:
        return None
    last = bool((review_round or {}).get("last"))
    return {
        "instructions": (
            f"Review the target document ({doc_id}): a test card's scenario. Judge its cases one by one (see Case "
            "results),\nthen tell the end of the review (see End of the review). You neither pass nor reject the "
            "scenario: the server\ndecides by the cases.\n"
            "Do NOT modify the document or the source."),
        "submission": (
            "Send action, project and doc_id, and a comment if you have one. verdict and findings may be left out.\n"
            "The same JSON may also be a file: write it inside this token's scratch directory and send its absolute "
            "path as doc_path."),
        "end": (
            "Submitting says that the review is over. A pass or an issues you send makes no difference: the server "
            "decides by the cases.\n"
            "- Every case ran (or was skipped) and has a verdict, fails included: the card is done.\n"
            "- A case is left to run (not run, to run again, or broken), or there is no case: the execution AI runs "
            "it. " + ("This is the last review: the card then follows its setting for spent reviews.\n" if last
                      else "The next review judges it.\n")
            + "- A case that ran or was skipped has no verdict: refused (409 case_reviews_missing) with the cases "
            "named. Judge them and submit again.\n"
            + ("" if last else
               "- Once per review the server may first ask whether a case is missing (409 case_review_confirm): "
               "register every missing case, or submit again when none is.\n")
            + "- hold: send verdict hold only when a person has to decide (missing context, blocked).\n"
            "\n"
            "When a case is left only because of a question you asked, name the question in findings: {\"locus\": "
            "\"Q<seq>\", \"note\", \"cause\": \"question\"}. Never put \"cause\" on anything else.")}
