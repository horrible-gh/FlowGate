"""Remote TS test execution service."""
from __future__ import annotations
# The parts of this service live in the modules imported below; every name stays importable from here.
import contextlib
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from fastapi import HTTPException

from flowgate.delivery.verify.runs.run_state import (  # noqa: F401
    CANCEL_TEARDOWN_BUDGET_SEC, CANCEL_TEARDOWN_STEP_TIMEOUT_SEC, CASE_EXIT_PASS, CASE_TIMEOUT_SEC,
    MAX_CASES_PER_TS, MAX_CODE_REWORK_CYCLES, MAX_SERVICES, MAX_SETUP_STEPS, MAX_TEARDOWN_STEPS, OUTPUT_TAIL_CHARS,
    RESULT_ENTRY_MODES, RUNNER_POLL_SEC, RUN_TIMEOUT_SEC, SETUP_STEP_TIMEOUT_SEC, TEARDOWN_STEP_TIMEOUT_SEC,
    TSR_CASE_EXCERPT_CHARS, UnresolvedVariableError, WAIT_POLL_SEC, WAIT_TIMEOUT_SEC, _ActiveRun, _active_runs,
    _active_runs_meta_lock, _add_service_proc, _admission_lock, _automated_case_keys, _broadcast,
    _clear_current_control, _clear_current_proc, _get_active_run, _get_run_lock, _http_error, _kill_process_tree,
    _read_doc_content, _read_doc_content_or_empty, _remove_service_proc, _run_locks, _run_locks_meta_lock,
    _safe_decode, _set_current_control, _set_current_proc, _unregister_active_run, db_docs, db_groups, db_test_runs,
    document_write_ports, engine_recipe_service, has_permission, id_formatter, is_cancel_requested, logger, no_mask,
    now_iso, numbering_service, output_mask, process_runner, process_service, refuse_server_run_results,
    resolve_for_run, result_entry_case_ids, storage_fs, storage_paths, terminal_prompt, test_command_service,
    test_spec_service, token_can_run_tests, token_service, ts_contract_version, user_can_run_tests,
)
from flowgate.delivery.verify.runs.ts_parser import (  # noqa: F401
    SETUP_SECTION_NAMES, TEARDOWN_SECTION_NAMES, TEST_CASES_SECTION_NAMES, TestCaseParseError, _ASSERT_MODES,
    _DISPLAY_FIELD, _FIELD_ALIASES, _evaluate_case_assertion, _extract_h2_section, _is_json_subset,
    _normalize_field, _parse_step_section, _resolve_dotted_path, _serialize_actual, _strip_wrapping_backticks,
    _truncate_actual, _validate_assert_field, parse_test_cases, parse_test_plan,
)
from flowgate.delivery.verify.runs.tsr_report import (  # noqa: F401
    _KIND_LABELS, _SRC_ROOT_REASON_LABELS, _SRC_ROOT_TEMPLATES, _TSR_BASIS_VALIDITY, _TSR_NO_SOURCE, _TSR_STRINGS,
    _TSR_TITLE_TEMPLATES, _active_tsr_for_ts, _card_tsr_for_ts, _kept_verdicts, _kind_label,
    _open_execution_tsr_in_guard, _pending_report, _settle_execution_tsr, _src_root_label, _tsr_basis_section,
    _tsr_content, _tsr_slot_item, _tsr_title, _write_tsr, assemble_tsr, open_execution_tsr,
    record_execution_progress,
)
from flowgate.delivery.verify.runs.run_events import (  # noqa: F401
    _continuation_token_for_doc, _emit_auto_reopen_refresh, _emit_case_finished, _emit_finished, _emit_phase,
    _emit_stage_finished, _emit_started, _maybe_notify_chain_failure,
)
from flowgate.delivery.verify.runs.test_gate import (  # noqa: F401
    _awaits_result_entry, _chain_api_base, _chain_stop_codes, _maybe_chain_auto_approve_tsr, _register_tsr_result,
    _register_tsr_workflow_result, _resume_parked_chain, continue_attached_chain, continue_chain_after_test_gate,
    hand_chain_to_server_run, resume_test_gate_chain_for_hop, tsr_gate_state,
)
from flowgate.delivery.verify.runs.spec_results import (  # noqa: F401
    _handle_spec_failure, case_review_view, current_case_rows, finalize_spec_results, load_spec_ts,
    record_case_reviews, record_spec_results, save_overall_comment,
)
from flowgate.delivery.verify.runs.run_view import (  # noqa: F401
    _shape_case_item, automatic_case_timeout, count_code_rework_cycles, describe_test_document,
    execution_time_settings, load_group_test_run, load_test_run_embed, scenario_report, shape_run,
    spec_result_response,
)
from flowgate.delivery.verify.runs.run_admission import (  # noqa: F401
    _admit_legacy_run, _reject_non_legacy_contract, _require_ts_admissible, _run_response, validate_and_create_run,
)
from flowgate.delivery.verify.runs.run_steps import (  # noqa: F401
    SERVICE_CONCURRENCY_TEXT, _allocate_port, _bail_if_cancelled, _execute_case, _execute_setup,
    _execute_step_command, _execute_teardown, _execute_wait_step, _execution_env, _finalize_cancelled,
    _finalize_services, _mark_step_timeout, _mark_unknown_variable, _popen_kwargs, _read_tail, _record_source_root,
    _remove_scratch, _replace_placeholders, _resolve_test_command, _run_case_command, _run_shell_command,
    _flowless_scratch_dir, _scratch_dir, _start_service_step, _test_request,
)
from flowgate.delivery.verify.runs.failure_origin import (  # noqa: F401
    _auto_reopen_failed_scenario, _handle_setup_stage_failure, _handle_terminal_case_failure,
    _resume_failure_origin_after_restart, resume_failure_origin_branch,
)


def _register_active_run(run_id: str) -> _ActiveRun:
    """Get-or-create so a cancel arriving before the worker registers (and vice
    versa) both land on the same entry instead of one clobbering the other."""
    with _active_runs_meta_lock:
        entry = _active_runs.get(run_id)
        if entry is None:
            entry = _ActiveRun(run_id)
            _active_runs[run_id] = entry
        return entry


def request_cancel(run_id: str) -> dict:
    """Accept a user cancel for run_id.

    Returns {"run_id", "status"} where status is one of:
      - 'cancelled'  — either a not-yet-picked-up run terminated immediately, or the
        run had already reached a terminal state (idempotent replay).
      - 'cancelling' — a worker-owned run's kill was dispatched; final DB row lands
        once the executing worker reaches its own cancellation checkpoint.

    Never raises for an already-finished run (idempotent, matches the AI-invoke
    cancel_run contract at ai_invoke_service.py:2045). Raises 404 only when the
    run_id itself is unknown.
    """
    run = db_test_runs.get_run(run_id)
    if run is None:
        raise _http_error(404, "run_not_found", run_id=run_id)

    lock = _get_run_lock(run_id)
    with lock:
        run = db_test_runs.get_run(run_id) or run
        status = run.get("status")
        if status in {"passed", "failed", "cancelled"}:
            return {"run_id": run_id, "status": status}
        if status == "cancelling":
            return {"run_id": run_id, "status": "cancelling"}

        # status == "running": accept the cancel. CAS first so a racing worker that
        # is mid-pickup sees the row leave 'running' before it can act on it.
        db_test_runs.cas_running_to_cancelling(run_id)
        entry = _register_active_run(run_id)
        entry.cancel_event.set()
        with entry.lock:
            proc = entry.proc
            service_procs = list(entry.service_procs)
            control = entry.control
        for target in [proc, *service_procs]:
            if target is not None:
                _kill_process_tree(target)
        if control is not None:
            control.cancel()

        if run.get("picked_at") is None:
            # No worker owns this row — there is no process to wait on, so finalize
            # now instead of leaving it in 'cancelling' for a pickup that, since the
            # worker's SELECT only matches status='running', will never come.
            db_test_runs.cas_cancelling_to_cancelled(run_id, error="cancelled_by_user")
            finished = db_test_runs.get_run(run_id) or run
            doc = db_docs.get_by_id(finished.get("doc_id"))
            if doc is not None:
                _emit_finished(doc, finished, None)
            _unregister_active_run(run_id)
            return {"run_id": run_id, "status": "cancelled"}

        return {"run_id": run_id, "status": "cancelling"}


def issue_test_run_request(
    *,
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    continuation_target_seq: Optional[int] = None,
    continuation_review_mode: bool = False,
    continuation_instruction_mode: Optional[str] = None,
    locale: Optional[str] = None,
    continuous: bool = False,
    # the AI run this token belongs to, so the group lease that run holds
    # recognises the worker as its own owner.
    ai_run_id: Optional[str] = None,
    # TS is never a member of the auto-approve item_seq set (it is excluded
    # from INSTRUCTION_AUTO_TYPES entirely), so this has no bearing on THIS TSR hand-off's own
    # behavior — it is threaded through purely so the chain's selection keeps riding every
    # continuation token, including this one, without a silent drop at the TSR hop.
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> dict:
    """Issue a test_run-scoped token + execution mention for an approved TS.

    Two callers ('s two entrances): the manned delegation route
    (POST /documents/test-run-request — ordinary token, continuation fields NULL) and
    the unmanned chain (advance_workflow's TSR-head wiring, the token
    inherits the chain's continuation fields, and those persisted fields are how
    _maybe_chain_auto_approve_tsr later recognizes a chain run).
    """
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")
    group_id = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")
    issue = token_service.issue(
        project=doc.get("project_id") or "",
        group_id=group_id,
        action_scope="test_run",
        doc_ref=doc_id,
        issued_to=issued_to,
        continuation_target_seq=continuation_target_seq if continuous else None,
        continuation_review_mode=bool(continuous and continuation_review_mode),
        continuation_instruction_mode=continuation_instruction_mode if continuous else None,
        continuation_locale=locale if continuous else None,
        ai_run_id=ai_run_id,
        continuation_auto_approve_item_seqs=(
            continuation_auto_approve_item_seqs if continuous else None
        ),
    )
    mention = _build_test_run_mention(
        doc=doc,
        api_base_url=api_base_url,
        raw_token=issue["raw_token"],
        continuous=continuous,
        locale=locale,
        specification=ts_contract_version(doc) == test_spec_service.CONTRACT_SPEC,
    )
    return {
        "doc_ref": doc_id,
        "action_scope": "test_run",
        "group_id": group_id,
        "token": issue["raw_token"],
        "token_id": issue["token_id"],
        "expires_at": issue["expires_at"],
        "scratch_dir": issue["scratch_dir"],
        "mention": terminal_prompt.finalize(mention),
    }


def _build_test_run_mention(
    *,
    doc: dict,
    api_base_url: str,
    raw_token: str,
    continuous: bool = False,
    locale: Optional[str] = None,
    specification: bool = False,
    ref_doc_ids: Optional[list] = None,
    one_stage: bool = False,
    rejected_report_id: Optional[str] = None,
    start_doc_id: Optional[str] = None,
    code_ran: bool = False,
    recorded_case_ids: Optional[set] = None,
    direct: bool = False,
    self_check_case_ids: Optional[list] = None,
) -> str:
    """``direct``: a test card's own cycle (``test_cycle``) -- its execution AI writes the scenario and runs the cases
    itself (``direct_mention``); ``self_check_case_ids`` names the cases a self-check return hands back.
    ``ref_doc_ids`` (a Graph card right after a join card: the result documents of the lines it joined) are
    listed after the TS in the reference section; none keeps the mention byte for byte. ``one_stage`` (a test
    card run without ``scenario_pre_approval``) hands a specification TS to be written or corrected, then run.
    ``start_doc_id`` (the Flow's start card document) is read for the requirement in a one-stage mention."""
    if specification and direct:
        from flowgate.delivery.verify.runs import direct_mention  # noqa: PLC0415
        return direct_mention.build_direct_run_mention(
            doc=doc, api_base_url=api_base_url, raw_token=raw_token, locale=locale, ref_doc_ids=ref_doc_ids,
            start_doc_id=start_doc_id, self_check_case_ids=self_check_case_ids)
    if specification:
        return _build_spec_result_mention(
            doc=doc, api_base_url=api_base_url, raw_token=raw_token,
            continuous=continuous, locale=locale, ref_doc_ids=ref_doc_ids, one_stage=one_stage,
            rejected_report_id=rejected_report_id, start_doc_id=start_doc_id,
            code_ran=code_ran, recorded_case_ids=recorded_case_ids,
        )
    continuous_block = ""
    hand_off_note = ""
    if continuous:
        # Reuse the exact unmanned-chain directive every other chain mention carries so
        # the worker reads an identical framing on the test-run hop.
        from flowgate.ai.prompt.mention.service import _CONTINUOUS_TEXT

        chain_text = _CONTINUOUS_TEXT.get(locale or "ko", _CONTINUOUS_TEXT["ko"])
        continuous_block = f"## Continuous work\n---\n{chain_text}\n\n"
        hand_off_note = (
            "\nThis POST is your LAST step on this chain: FlowGate executes the TS "
            "server-side, and on all-green it auto-assembles AND auto-approves the TSR. "
            "Do NOT write the TSR yourself. If the run fails, a human resumes the chain.\n"
        )
    return (
        terminal_prompt.prepare("## Document information\n"
        "---\n"
        f"project: {doc.get('project_id')}\n"
        f"module: {doc.get('module') or 'none'}\n"
        f"group: {doc.get('group_id')}\n"
        "type: TS\n"
        f"title: {doc.get('title') or ''}\n\n"
        f"{continuous_block}"
        "## Test execution request\n"
        "---\n"
        "Run the approved TS document through FlowGate. Do not edit the document in this step.\n"
        f"{hand_off_note}\n"
        f"{_reference_section(api_base_url, doc['doc_id'], ref_doc_ids)}"
        "## Artifact registration\n"
        "---\n"
        f"POST {api_base_url}/inbox\n"
        f"Authorization: Bearer {raw_token}\n\n"
        "{\n"
        '  "action": "test_run",\n'
        f'  "project": "{doc.get("project_id")}",\n'
        f'  "doc_id": "{doc["doc_id"]}"\n'
        "}\n", kind='test_run', locale=locale)
    )


def _reference_section(api_base_url: str, doc_id: str, ref_doc_ids: Optional[list] = None) -> str:
    """The test-run mention's reference section: the TS, then ``ref_doc_ids``  each once."""
    refs = [d for d in dict.fromkeys(ref_doc_ids or []) if d and d != doc_id]
    if not refs:
        return f"## Reference document\n---\nGET {api_base_url}/document/{doc_id}\n\n"
    listed = "".join(f"GET {api_base_url}/document/{d}\n" for d in (doc_id, *refs))
    return f"## Reference documents\n---\n{listed}\n"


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


def _build_spec_result_mention(
    *,
    doc: dict,
    api_base_url: str,
    raw_token: str,
    continuous: bool = False,
    locale: Optional[str] = None,
    ref_doc_ids: Optional[list] = None,
    one_stage: bool = False,
    rejected_report_id: Optional[str] = None,
    start_doc_id: Optional[str] = None,
    code_ran: bool = False,
    recorded_case_ids: Optional[set] = None,
) -> str:
    """Hand-off for a specification TS: ai/manual/external result entry only.

    The code (automated) Cases are never the AI's: FlowGate runs them all in one server run, in order
    (``flow.card.settings.ts_code_first``). ``code_ran``: that run is done for this attempt -- the TS is final for
    this step and only the Cases left are handed over (``recorded_case_ids``, keys of the Cases this attempt has a
    result for, are left out). Otherwise a one-stage writer only writes or corrects the scenario, saves it and ends
    without recording any Case result; the code run follows its end and the Cases it leaves come back in a later
    request. A scenario with no code Case runs nothing: its Cases come back in that later request all the same
    (``ts_code_first.hand_off_due``, whose request is ``code_ran`` too).

    had the worker run the automated Cases in its own environment and submit
    them. Since 0632/0684 the server runs them: their official result comes from
    a server run only and the inbox refuses them. This token therefore carries only the
    Cases whose results are entered -- ai, manual and external ones. An ``ai`` Case (AI check)
    is the worker's own check: it verifies the Case and records the verdict with its evidence,
    which is how an AI-checked Case gets its result. An automated Case no server
    runner exists for is not entered either; it stays NOT_RUN. POSTing without results hands
    the step to the server run instead.
    """
    text = _read_doc_content_or_empty(doc)
    cases = test_spec_service.parse_spec(text)["cases"]
    entry_ids = {case["case_id"] for case in cases if test_spec_service.case_check(case)[0] != "code"}
    recorded = {test_spec_service.case_id_key(case_id) for case_id in recorded_case_ids or ()}
    entry_cases = [case for case in cases if case["case_id"] in entry_ids
                   and test_spec_service.case_id_key(case["case_id"]) not in recorded]
    if code_ran:
        one_stage = False                       # the scenario was written and its code Cases run: entry only
    server_cases = [case for case in cases if case["case_id"] not in entry_ids]
    continuous_block = ""
    chain_note = ""
    if continuous:
        from flowgate.ai.prompt.mention.service import _CONTINUOUS_TEXT

        chain_text = _CONTINUOUS_TEXT.get(locale or "ko", _CONTINUOUS_TEXT["ko"])
        continuous_block = f"## Continuous work\n---\n{chain_text}\n\n"
        chain_note = (
            "Your last result entry is your LAST step on this chain hop. On overall PASS the TSR is "
            "assembled and approved by the server and the chain resumes with a fresh worker "
            "if the target lies beyond the TSR; on FAIL/BLOCKED/NOT_RUN the chain stops for "
            "failure-origin review or a human. Do NOT write the TSR yourself.\n"
        )

    def _attempt(case: dict) -> str:
        # The attempt an evidence upload of this case carries (the evidence listing's ``attempt``)
        try:
            from flowgate.delivery.verify.runs import evidence
            return f", attempt {evidence.attempt_for(doc['doc_id'], case['case_id'])}"
        except Exception:  # noqa: BLE001 -- the evidence listing (cards/test) still gives it
            logger.warning("spec mention: attempt lookup failed for %s %s", doc.get("doc_id"), case.get("case_id"),
                           exc_info=True)
            return ""

    def _case_line(case: dict, attempt: str = "") -> str:
        required = "required" if case.get("required") else "optional"
        return (f"- {case['case_id']} ({case.get('execution_mode')}, {required}{attempt}): "
                f"{case.get('title') or ''}")

    entry_block = "\n".join(_case_line(case, _attempt(case)) for case in entry_cases) or "- (none)"
    server_block = "\n".join(_case_line(case) for case in server_cases) or "- (none)"
    project = doc.get("project_id")
    # a one-stage test card writes or corrects its scenario and runs it; "the approved TS" is two-stage wording
    scenario_block = (_one_stage_scenario_block(api_base_url, doc["doc_id"], test_spec_service.is_spec_content(text)
                                                and test_spec_service.has_cases(text), locale, rejected_report_id,
                                                start_doc_id)
                      if one_stage else "")
    read_line = "Read the TS as the scenario section above says. " if one_stage else "Read the approved TS. "
    no_edit = "" if one_stage else " Do not edit the TS in this step."
    hand_off = ("- The automated (code) Cases were run by FlowGate on the server, in order, before this request; "
                "their results are recorded. Do not run them and do not wait for any server run.\n"
                if server_cases else "")
    if one_stage:
        # the first request of a one-stage card writes the scenario only: FlowGate runs the code Cases after it ends
        # and hands only the Cases left to a later request (``ts_code_first``); no case result is recorded here
        result_section = (
            "## Server assembled report contract\n"
            "Do NOT write or upload TSR markdown. The server assembles the report from the recorded case results.\n"
            "A 409 report_server_generated is expected for any attempted TSR write: do not ask a question about it.\n"
            "Never start or wait for a server run: FlowGate runs the code Cases itself.\n\n"
            "## This request: the scenario only\n"
            "---\n"
            f"{read_line}Write or correct it as that section says, save it, then end. The EXPECTED result comes from "
            "the requirement, never from the current implementation.\n"
            "- Record NO case result in this request -- no ai, manual or external Case either -- and upload no "
            "evidence. The code Cases come first.\n"
            "- Do NOT run the automated (code) Cases yourself -- not with the case run action, not one by one. "
            "When you end, FlowGate then runs every code Case in order on the server (each PASS/FAIL recorded, then the "
            "next; a FAIL does not stop it).\n"
            "- After that run FlowGate hands only the ai/manual/external Cases still without a result to the AI in a "
            "new request. With none left the report is assembled and no AI is called.\n"
            "- A TS without any code Case is no exception: nothing runs, and its Cases come to the AI in that new "
            "request. End this one without a result all the same.\n\n"
            "Cases of this request (attempt: the evidence attempt of the case; for reference only -- they are recorded "
            "in the later request, not in this one):\n"
            f"{entry_block}\n\n"
            "Automated Cases -- server run only (do not submit):\n"
            f"{server_block}\n\n"
        )
    else:
        result_section = (
            "## Server assembled report contract\n"
            "Do NOT write or upload TSR markdown. Record results and evidence per case; the server assembles the report.\n"
            "A 409 report_server_generated is expected for any attempted TSR write: do not ask a question about it. "
            "Continue with the result entry and let the server assemble the report.\n"
            "Resolve open case remarks first, then record the Cases listed under \"Cases you record\". Never start or "
            "wait for a server run: FlowGate runs the code Cases itself.\n"
            "Completion means all case results are recorded and the server report is assembled, not a document submission.\n\n"
            "## AI/manual/external result entry\n"
            "---\n"
            f"{read_line}Verify ONLY the Cases listed under \"Cases you record\" and "
            "submit one result per Case ID. The EXPECTED result comes from the requirement, never "
            "from the current implementation.\n"
            "- `ai` Cases (AI check) are verified by you: follow the procedure against the actual "
            "behaviour or source, compare it with the expected result and check points, and attach "
            "the evidence you observed (log, structured output, file, url, screenshot).\n"
            "- Submit PASS/FAIL only for what you actually verified; otherwise BLOCKED (with the "
            "reason) or NOT_RUN.\n"
            "- A prose report alone is not a result submission. Record every Case you own with "
            "the result entry, with actual observations and evidence; use BLOCKED or "
            "NOT_RUN when verification could not be completed.\n"
            "- Never report PASS for a case you did not verify, and never weaken an expected "
            f"result to match the actual one.{no_edit}\n"
            "- The automated Cases are NOT yours: their official result comes from the FlowGate "
            "server run only. An automated Case the server has no runner for stays NOT_RUN -- "
            "do not submit it either.\n"
            f"{hand_off}"
            f"{chain_note}\n"
            "Cases you record (attempt: the evidence attempt of the case):\n"
            f"{entry_block}\n\n"
            "Automated Cases -- server run only (do not submit):\n"
            f"{server_block}\n\n"
        )
    # This card's values only; how to run, record, upload evidence and handle remarks is in cards/test
    return (
        terminal_prompt.prepare("## Document information\n"
        "---\n"
        f"project: {project}\n"
        f"module: {doc.get('module') or 'none'}\n"
        f"group: {doc.get('group_id')}\n"
        "type: TS (test specification, test_contract_version: 2)\n"
        f"title: {doc.get('title') or ''}\n\n"
        f"{continuous_block}"
        f"{scenario_block}"
        "## Test card values\n"
        "---\n"
        f"TS: {doc['doc_id']}\n"
        f"How to run cases, record results and evidence, and handle remarks: GET {api_base_url}/help/items/cards/test\n"
        "Use the Bearer below. Only this TS is authorized.\n\n"
        f"{result_section}"
        f"{_reference_section(api_base_url, doc['doc_id'], ref_doc_ids)}"
        "## Authorization\n"
        "---\n"
        f"Authorization: Bearer {raw_token}\n", kind='test_write_run' if one_stage else 'test_spec', locale=locale)
    )


# run kind -> the function that executes a job of that kind, registered by the package that owns the kind
RUN_KIND_EXECUTORS: dict = {}


def execute_run(run: dict) -> None:
    # Safety net: the inner executor finalizes the run row on every
    # *expected* path (setup_failed / passed / failed), but an unexpected exception anywhere
    # in it — or in port allocation / scratch setup before its try-block — would otherwise leave
    # the row at status="running". The live worker cannot reap that (only startup's
    # mark_orphaned_running clears it), so the doc would be pinned by run_in_progress and every
    # future re-run would 409 — the exact "re-run impossible" symptom this group fixes. Guarantee
    # the row is terminalized, then re-raise so the worker loop still logs the failure as before.
    try:
        executor = RUN_KIND_EXECUTORS.get(db_test_runs._run_kind(run))
        if executor is not None:
            executor(run)
        elif run.get("contract_version") == test_spec_service.CONTRACT_SPEC:
            from flowgate.ai.invoke import spec_execution as spec_execution_service
            spec_execution_service.execute(run)
        else:
            _execute_run_inner(run)
    except Exception:
        try:
            current = db_test_runs.get_run(run["run_id"])
            if current and current.get("status") == "running":
                db_test_runs.finish_run(
                    run_id=run["run_id"], status="failed", error="internal_error"
                )
                doc = db_docs.get_by_id(run["doc_id"])
                if doc is not None:
                    _emit_finished(doc, db_test_runs.get_run(run["run_id"]) or run, None)
        except Exception:
            logger.warning(
                "execute_run safety-net finalize failed for %s",
                run.get("run_id"),
                exc_info=True,
            )
        raise


def _execute_run_inner(run: dict) -> None:
    run_id = run["run_id"]
    active = _register_active_run(run_id)
    try:
        doc = db_docs.get_by_id(run["doc_id"])
        if doc is None:
            db_test_runs.finish_run(
                run_id=run_id, status="failed", error="doc_not_found"
            )
            return

        if _bail_if_cancelled(run_id, doc, active):
            return

        # : resolve the group's worktree (work branch), not base(main).
        # group_id is the switch in resolve_project_src_root that selects the git
        # worktree via git_service.effective_src_root; without it a git-integrated
        # group runs its test commands in base(main), so TS cases that reference
        # files created on the work branch fail with a fast exit-1 (file-not-found)
        # even though CRUD/document views (which do pass group_id) show them present.
        root = storage_paths.resolve_project_src_root(
            doc.get("project_id"),
            doc.get("branch") or "main",
            group_id=doc.get("group_id"),
        )
        if root is None or not root.is_dir():
            logger.warning(
                "test-run %s: src_root missing (project_id=%s resolved=%s)",
                run_id,
                doc.get("project_id"),
                root,
            )
            db_test_runs.finish_run(
                run_id=run_id,
                status="failed",
                error="src_root_missing",
            )
            _emit_finished(doc, db_test_runs.get_run(run_id) or run, None)
            return

        _record_source_root(doc, run, root)

        if _bail_if_cancelled(run_id, doc, active):
            return

        port = _allocate_port()
        scratch = _scratch_dir(doc, run_id)
        services: list[dict] = []
        setup_failed = False
        setup_error = None

        try:
            scratch.mkdir(parents=True, exist_ok=True)
            env = _execution_env(port, scratch)
            db_test_runs.set_run_port(run_id, port)
            run = db_test_runs.get_run(run_id) or {**run, "port": port}

            all_items = db_test_runs.list_cases(run_id)
            setup_steps = [item for item in all_items if (item.get("kind") or "case") in {"setup", "service", "wait"}]
            cases = [item for item in all_items if (item.get("kind") or "case") == "case"]
            teardown_steps = [item for item in all_items if (item.get("kind") or "case") == "teardown"]
            run_started = time.monotonic()
            setup_failed, setup_error = _execute_setup(
                doc, run, setup_steps, root, port, scratch, env, services, run_started, active
            )

            if not setup_failed:
                for idx, case in enumerate(cases, start=1):
                    if active.cancel_event.is_set():
                        # contract: remaining cases are not executed — leave them NULL,
                        # not timeout (that would be a false statistic reading "ran but overran").
                        break
                    if time.monotonic() - run_started > RUN_TIMEOUT_SEC:
                        db_test_runs.mark_case_finished(
                            case_id=case["id"],
                            result="timeout",
                            exit_code=None,
                            duration_ms=0,
                            output_tail="[run timeout: not executed]",
                        )
                        refreshed = {
                            **case,
                            "result": "timeout",
                            "exit_code": None,
                            "duration_ms": 0,
                        }
                        _emit_case_finished(doc, run, refreshed, idx, len(cases))
                        continue
                    _execute_case(doc, run, case, idx, len(cases), root, port, scratch, env, active)

            _execute_teardown(doc, run, teardown_steps, root, port, scratch, env, run_started, active)
        finally:
            _finalize_services(services, active)
            _remove_scratch(scratch)

        with _get_run_lock(run_id):
            if active.cancel_event.is_set():
                _finalize_cancelled(run_id, doc)
                cancelled = True
            else:
                cancelled = False
                final_cases = [
                    item
                    for item in db_test_runs.list_cases(run_id)
                    if (item.get("kind") or "case") == "case"
                ]
                if setup_failed:
                    db_test_runs.finish_run(
                        run_id=run_id,
                        status="failed",
                        case_passed=0,
                        case_failed=0,
                        error=setup_error or "setup_failed",
                    )
                    status = "failed"
                    tsr_doc_id = None
                    report_error = None
                else:
                    passed = sum(1 for case in final_cases if case.get("result") == "pass")
                    failed = sum(1 for case in final_cases if case.get("result") in {"fail", "timeout"})
                    status = "passed" if failed == 0 else "failed"
                    tsr_doc_id = None
                    report_error = None
                    if status == "passed" and not process_service.is_group_disposed(doc.get("group_id")):
                        try:
                            all_final_items = db_test_runs.list_cases(run_id)
                            finished_for_tsr = db_test_runs.get_run(run_id) or run
                            tsr_doc_id = assemble_tsr(
                                doc,
                                finished_for_tsr,
                                all_final_items,
                                locale=finished_for_tsr.get("locale") or "ko",
                            )
                        except Exception as exc:
                            # a passed run with no report is not a success — record it as a
                            # distinct terminal error rather than leaving a green run whose TSR never existed.
                            logger.warning("TSR assembly failed for %s: %s", run_id, exc, exc_info=True)
                            status = "failed"
                            report_error = "report_assembly_failed"
                        # reflect this passed run's setup/case commands into the project's
                        # verified test-command registry (L §2-4). Must never affect the run verdict (L §5) — the
                        # reflect call swallows its own errors; this guard mirrors the TSR disposed/passed gate.
                        # Still reflected on report_assembly_failed by intent: every case passed, so the commands
                        # are verified — only the report write failed, which says nothing about the commands.
                        try:
                            passed_items = db_test_runs.list_cases(run_id)
                            test_command_service.reflect_from_passed_run(doc, passed_items)
                            # also reflect this run's setup/run command into the GLOBAL engine
                            # recipe (auto-learn, L §2-4). Self-isolating like the 0152 reflect — never affects verdict.
                            engine_recipe_service.reflect_from_passed_run(
                                doc, db_test_runs.get_run(run_id) or run, passed_items
                            )
                        except Exception as exc:
                            logger.warning(
                                "test-command reflect failed for %s: %s", run_id, exc, exc_info=True
                            )

                    db_test_runs.finish_run(
                        run_id=run_id,
                        status=status,
                        case_passed=passed,
                        case_failed=failed,
                        tsr_doc_id=tsr_doc_id,
                        error=report_error,
                    )
            finished_run = db_test_runs.get_run(run_id) or run

        if cancelled:
            # risks 1/4/5: cancelled runs must never reach TSR assembly,
            # auto-recovery, or the chain-failure alarm — reuse the existing
            # test_run_finished/group_view_refresh broadcast only.
            _emit_finished(doc, finished_run, None)
            return

        _emit_finished(doc, finished_run, tsr_doc_id)
        if setup_failed:
            _handle_setup_stage_failure(
                doc, finished_run, db_test_runs.list_cases(run_id)
            )
            continue_chain_after_test_gate(doc, finished_run)
            return

        if report_error is not None:
            # terminal, so it must NOT enter the 0157 recovery loop below — every
            # case passed, so there is no INFRA fault to repair and re-firing green tests cannot
            # produce the missing report. Surface it once and stop.
            _maybe_notify_chain_failure(doc, finished_run)
        elif status == "failed":
            _handle_terminal_case_failure(
                doc, finished_run, db_test_runs.list_cases(run_id)
            )
        # the run row is terminal now, so the chain can be told the gate outcome
        # (resume the next head on PASS past a TSR target; stay stopped otherwise).
        continue_chain_after_test_gate(doc, finished_run)
    finally:
        _unregister_active_run(run_id)


class TestRunWorker:
    def __init__(self, poll_interval: float = RUNNER_POLL_SEC) -> None:
        self._poll_interval = poll_interval
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="test-run-worker")
        self._thread.start()
        logger.info("[TestRunWorker] started")

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                run = db_test_runs.pick_next_running()
                if run is not None:
                    execute_run(run)
            except Exception:
                logger.exception("[TestRunWorker] processing failed")
            self._stop.wait(self._poll_interval)


_worker: Optional[TestRunWorker] = None
_worker_lock = threading.Lock()


def get_worker() -> TestRunWorker:
    global _worker
    with _worker_lock:
        if _worker is None:
            _worker = TestRunWorker()
        return _worker


def startup() -> None:
    try:
        orphaned = db_test_runs.list_active_spec_runs()
        db_test_runs.mark_orphaned_running()
        for row in orphaned:
            run = db_test_runs.get_run(row["run_id"])
            doc = db_docs.get_by_id(row["doc_id"])
            if run is not None and doc is not None:
                _settle_execution_tsr(doc, run)
                # the disposable run copy a restart left behind.
                _remove_scratch(_flowless_scratch_dir(doc, run["run_id"]))
        _resume_failure_origin_after_restart()
    except Exception:
        logger.warning("failed to recover test runs", exc_info=True)
    get_worker().start()
