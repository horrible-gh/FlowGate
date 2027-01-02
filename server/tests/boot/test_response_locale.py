"""Texts that are shown without being stored first come out in ko, en and ja."""
import json
import re

import pytest

from flowgate.shared import locale as request_locale
from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_graph import ai_starts  # noqa: F401 -- fixture
from testkit.fakes.response_locale import ended_scenario_writer, recorded_approval, spent_self_check  # noqa: F401
from testkit.fakes.workspace_document_url import web  # noqa: F401 -- fixture
from testkit.seed import ai_roles, cards, delivery_verify, flow_card, flow_graph, workspace_project

HANGUL = re.compile("[\uac00-\ud7a3]")


@pytest.fixture(params=["ko", "en", "ja"])
def language(request):
    return request.param


@pytest.fixture
def speaking(language):
    """The current request's language, for what is called without HTTP."""
    token = request_locale.set_current_locale(language)
    yield language
    request_locale.reset_current_locale(token)


@pytest.fixture
def flow(admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="T")


def test_computed_labels(store, speaking):
    from flowgate.workspace.question import search
    from flowgate.workspace.question.repository import question_search_audits

    row = {}
    search._decorate(row)

    assert row["author_label"] == {"ko": "미확인", "en": "Unknown", "ja": "未確認"}[speaking]
    assert question_search_audits.summary(None)["label"] == {"ko": "기록 없음", "en": "No record",
                                                             "ja": "記録なし"}[speaking]


def test_a_deleted_turn_reads_in_its_own_language_else_the_requests(speaking):
    from flowgate.workspace.conversation.turns import markdown

    turn = {"speaker": "user", "created_at": "2026-01-01T00:00:00+09:00", "deleted_at": "x", "body": "secret"}
    expected = {"ko": "삭제된 메세지", "en": "Deleted message", "ja": "削除されたメッセージ"}

    assert markdown._row_to_legacy_turn(turn)["body"] == expected[speaking]
    assert markdown._row_to_legacy_turn({**turn, "locale": "ja"})["body"] == expected["ja"]


def test_instruction_gate_and_work_plan_refusals(store, document, speaking, tmp_path):
    from flowgate.flow.card.completion import instruction
    from flowgate.flow.workflow.pipeline import service as pipeline_service
    from flowgate.flow.workplan.plan import service as work_plan_service

    with pytest.raises(instruction.InstructionRefused) as refused:
        instruction.approve(document["doc_id"], requested_by=None)
    plan = tmp_path / "plan.json"
    plan.write_text("{}", encoding="utf-8")
    with pytest.raises(work_plan_service.WorkPlanUnreadable) as unreadable:
        work_plan_service.load_body(plan)

    assert refused.value.code == "body_refused"
    assert pipeline_service._empty_body_approval_message(speaking) in str(refused.value)
    assert bool(HANGUL.search(str(unreadable.value))) == (speaking == "ko")


def test_self_check_allowance_notice(store, speaking):
    from flowgate.delivery.report.self_check import service_view

    shown = service_view.public({"verify_stage_key": "stage", "verify_max_runs": 10, "verify_timeout_sec": 60})

    assert bool(HANGUL.search(shown["verification"]["notice"])) == (speaking == "ko")


def test_a_corrupted_step_label_reads_as_the_type_name(store, flow, admin_user, speaking):
    from flowgate.flow.workflow.decision import sequence_query
    from flowgate.workspace.document.repository.document_type_labels import get_type_name

    requirement = seed.documents.create_document(flow, admin_user, type_code="R")
    sequence = workspace_project.add_workflow_sequence(requirement, ("D",))
    store._execute("UPDATE workflow_sequence_items SET label = '?????' WHERE sequence_id = ?", [sequence])

    item, = sequence_query.get_workflow_sequence(requirement["doc_id"])["items"]

    assert item["label"] == get_type_name("D", speaking)


def test_a_new_scenario_body(store, card_flow, admin_user, language):
    from flowgate.flow.card.scenario import service, service_base
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.infra.storage.body import body_read_state
    from flowgate.workspace.document.repository import documents

    flow_id = card_flow["group_id"]
    node = service.card_node(flow_id, flow_card.test_card(card_flow, admin_user)["node_key"])

    scenario = with_flow_guard(flow_id, lambda: service.ensure_scenario_held(
        flow_id, node, by=admin_user["user_id"], locale=language, created_via="human"))

    body = body_read_state(documents.get_by_id(scenario["anchor_doc_id"]))[1]
    assert service_base.GUIDES[language].format(scenario_id=scenario["scenario_id"]).strip() in body


def test_url_import_refusals(client, document, web, language):
    from flowgate.workspace.document.core.url_import import MESSAGES

    web.serve("https://docs.example.test/broken", status=503)
    headers = {"Accept-Language": language}
    body = {"doc_id": document["doc_id"], "url": "https://docs.example.test/broken"}

    empty = client.post("/api/v1/documents/import-url", json={**body, "url": "  "}, headers=headers)
    upstream = client.post("/api/v1/documents/import-url", json=body, headers=headers)

    assert empty.json()["detail"] == {"code": "url_required", "message": MESSAGES["url_required"][language]}
    assert upstream.status_code == 502
    assert upstream.json()["detail"]["message"] == MESSAGES["upstream_status"][language].format(status=503)


def test_document_type_lists(client, flow, document, api_client, admin_user, language):
    headers = {"Accept-Language": language}
    worker = api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])

    console = client.get("/api/v1/documents/types/list", headers=headers)
    settings = client.get(f"/api/v1/projects/{flow['project_id']}/document-types", headers=headers)
    listing = worker.get("/api/v1/list/doc-types?limit=200", headers=headers)
    helped = worker.get("/api/v1/help/doc_type", headers=headers)

    assert console.status_code == settings.status_code == listing.status_code == helped.status_code == 200
    for answer in (console.json(), settings.json()["data"], listing.json()["items"], helped.json()):
        assert bool(HANGUL.search(str(answer))) == (language == "ko")


def test_a_changed_system_type_answers_without_korean(client, flow, store, language):
    stored = store._fetch_one(
        "SELECT id, type_name, description, sort_order FROM document_types WHERE project_id IS NULL "
        "AND type_code = 'CH'", [])

    response = client.patch(f"/api/v1/projects/{flow['project_id']}/document-types/{stored['id']}",
                            json={"sort_order": stored["sort_order"]}, headers={"Accept-Language": language})

    assert response.status_code == 200
    answer = {field: response.json()[field] for field in ("type_name", "description")}
    assert bool(HANGUL.search(str(answer))) == (language == "ko")
    assert language != "ko" or answer == {"type_name": stored["type_name"], "description": stored["description"]}


def test_a_question_responder_is_named_in_the_request_language(card_flow, admin_user, ai_starts, speaking):
    from flowgate.flow.graph.engine.run import service_read

    line = flow_graph.working_line(card_flow, admin_user, 1)
    run_id, card = flow_graph.start(card_flow, admin_user)["run_id"], line["keys"]["a"]
    execution = flow_graph.running_execution(run_id, card)
    flow_graph.ai_question(line["root_doc_id"], admin_user, execution["ai_run_id"])

    responder, = service_read.qa_responders(run_id, card_flow["group_id"], [card])

    assert responder["label"] == {"ko": "Card a · Q 답변", "en": "Card a · Q answer",
                                  "ja": "Card a · Q回答"}[speaking]


def test_an_automatic_approval_is_noted_in_the_request_language(card_flow, admin_user, speaking):
    from flowgate.delivery.gate.decisions.intake import automatic
    from flowgate.flow.card.settings import repository as card_settings
    from flowgate.flow.graph.store import run_store

    graph = flow_graph.confirm(card_flow, admin_user, [flow_graph.root("r"), flow_graph.gate("g")], [("r", "g")])
    gate = graph["keys"]["g"]
    for field, value in (("auto_approve", True), ("merge_mode", "hold")):
        card_settings.put(card_flow["group_id"], gate, field, value, admin_user["user_id"])

    run_id = flow_graph.start(card_flow, admin_user)["run_id"]

    memo = {"ko": "자동 승인", "en": "Automatic approval", "ja": "自動承認"}[speaking]
    assert flow_graph.node_states(run_id)[gate] == "done"
    assert memo in [event.get("reason") for event in run_store.events(run_id) if event.get("node_key") == gate]
    asked, = [event for event in run_store.events(run_id) if event.get("cause") == automatic.REQUESTED]
    assert json.loads(asked["payload_json"])["auto_locale"] == speaking


def test_refusing_an_empty_card_document_speaks_the_request_language(client, card_flow, admin_user, language):
    from flowgate.flow.workflow.pipeline import service as pipeline_service

    card = flow_card.custom_card(card_flow, admin_user)
    request = flow_card.decision_request(client, card_flow, card, "instruction")

    response = client.post(
        f"/api/v1/flows/{card_flow['group_id']}/nodes/{card['node_key']}/documents/instruction/decision",
        json=request, headers={"Accept-Language": language})

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "document_decision_gate_refused"
    assert response.json()["error"]["params"]["detail"] == pipeline_service._empty_body_approval_message(language)


def test_a_human_approval_of_an_empty_instruction_is_refused_in_the_request_language(
        card_flow, admin_user, recorded_approval, speaking):
    from flowgate.flow.card.completion import gates, human
    from flowgate.flow.workflow.pipeline import service as pipeline_service

    card = flow_card.custom_card(card_flow, admin_user)
    doc = flow_card.line_document(card_flow, card, "instruction")

    with pytest.raises(gates.GateRefused) as refused:
        human.instruction_approval(card_flow["group_id"], card, doc["doc_id"])

    assert str(refused.value) == pipeline_service._empty_body_approval_message(speaking)


def test_a_recovered_result_document_is_titled_in_the_request_language(card_flow, admin_user, speaking):
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.run.recovery import service as recovery

    card, = cards.add_cards(card_flow, admin_user, ["Work"], node_type="document", doc_type="T")
    old = flow_card.line_document(card_flow, card, "report")

    with_flow_guard(card_flow["group_id"],
                    lambda: recovery.fresh_result(card_flow, card, admin_user["user_id"]))

    new = flow_card.line_document(card_flow, card, "report")
    assert new["doc_id"] != old["doc_id"]
    assert new["title"] == "Work · " + {"ko": "레포트", "en": "Report", "ja": "レポート"}[speaking]


def test_self_check_admission_asks_for_its_allowance_in_the_request_language(store, spent_self_check, speaking):
    from flowgate.delivery.report.self_check import service_target, service_view

    with pytest.raises(service_view.SelfCheckError) as refused:
        service_target._admit({"project_id": "project-1"}, {}, None)

    (asked, allowance), = spent_self_check
    assert (refused.value.code, asked) == ("selfcheck_quota_exhausted", speaking)
    assert bool(HANGUL.search(allowance["notice"])) == (speaking == "ko")


def finished_spec_run(ts, runner, language):
    """An ended specification run of ``ts`` whose Cases all passed, stored with ``language``."""
    from flowgate.delivery.verify.repository import ts_runs
    from flowgate.delivery.verify.runs import spec

    cases = spec.parse_spec(delivery_verify.SPEC_AUTO_BODY)["cases"]
    run = ts_runs.insert_run(
        doc_id=ts["doc_id"], revision_no=ts.get("revision_no") or 0, triggered_via="ui", runner_id=runner["user_id"],
        cases=[{"kind": "case", "case_no": case["case_id"], "title": case["title"], "cmd": "", "expect": ""}
               for case in cases],
        locale=language, contract_version=2,
        result_meta=json.dumps({"run_kind": "spec_execution", "spec_cases": cases,
                                "selected_case_ids": [case["case_id"] for case in cases]}))
    for row, case in zip(ts_runs.list_cases(run["run_id"]), cases):
        ts_runs.set_execution_case_result(case_row_id=row["id"], status="PASS", actual="ok",
                                          case_meta=spec.case_row_to_meta({**case, "status": "PASS"}))
    ts_runs.finish_run(run_id=run["run_id"], status="passed", case_passed=len(cases), case_failed=0)
    return ts_runs.get_run(run["run_id"])


def assert_report_in(run_id, language):
    from flowgate.delivery.verify.repository import ts_runs

    report = flow_card.document(ts_runs.get_run(run_id)["tsr_doc_id"])
    assert report["title"] == {"ko": "테스트 레포트 — Scenario", "en": "Test Report — Scenario",
                               "ja": "テストレポート — Scenario"}[language]
    assert bool(HANGUL.search(flow_card.body_text(report["doc_id"]))) == (language == "ko")


# The two assemblies below run with no request, so the language comes from the stored run alone.

def test_the_report_of_a_finished_test_card_uses_the_runs_language(card_flow, admin_user, ended_scenario_writer, language):
    from flowgate.flow.card.settings import ts_execution

    attempt = ai_roles.stage_attempt(card_flow)
    ts = delivery_verify.create_ts(card_flow, admin_user, delivery_verify.SPEC_AUTO_BODY)
    run = finished_spec_run(ts, admin_user, language)

    assert ts_execution.finish(ended_scenario_writer(ts, attempt)) is True

    assert_report_in(run["run_id"], language)


def test_the_report_of_a_code_run_uses_the_runs_language(card_flow, admin_user, language):
    from flowgate.flow.card.settings import ts_code_first

    attempt = ai_roles.stage_attempt(card_flow)
    ts = delivery_verify.create_ts(card_flow, admin_user, delivery_verify.SPEC_AUTO_BODY)
    run = finished_spec_run(ts, admin_user, language)

    ts_code_first._assembled_report(ts, attempt["attempt_id"])

    assert_report_in(run["run_id"], language)


def test_an_approved_scenario_queues_its_run_and_report_in_the_request_language(card_flow, admin_user, speaking):
    from flowgate.ai.invoke import spec_execution
    from flowgate.delivery.verify.runs import spec
    from flowgate.flow.card.completion import own_effects
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard

    ts = delivery_verify.create_ts(card_flow, admin_user, delivery_verify.SPEC_AUTO_BODY)
    parsed = spec.parse_spec(delivery_verify.SPEC_AUTO_BODY)
    selected = spec_execution.automated_selection(parsed["cases"])

    admitted = with_flow_guard(card_flow["group_id"],
                               lambda: own_effects._admit(ts, parsed, selected, admin_user["user_id"]))

    assert admitted["run"]["locale"] == speaking
    assert_report_in(admitted["run"]["run_id"], speaking)
