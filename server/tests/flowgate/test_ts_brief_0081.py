"""TS brief: an optional free-markdown line, omitted by default, handed to case writing and test execution."""
import pytest
from test_fg_card_settings import env, db_path, legacy_cards, decided, FA, FB, _h, _sql, node, put_draft, setting, get_settings
from test_fg_document_decisions_0126 import decisions_env, _card, _get, _request, _post, _body

pytestmark = pytest.mark.usefixtures("legacy_cards")

BRIEF = "## 범위\n- 로그인 화면만\n## 실행 제약\n- git 사용 금지\n"


def _brief_line(shown):
    return next(line for line in shown if line["slot"] == "brief")


def _t_docs(env, flow):
    return _sql(env["db"], "SELECT COUNT(*) AS n FROM documents WHERE group_id = ? AND type_code = 'T'", (flow,))[0]["n"]


def _write_brief(flow, key, text):
    from flowgate.flow.card.documents import compose, document_access as legacy_adapter
    return compose.write_line(legacy_adapter.load_flow(flow), key, "brief", text, "u_kim")


def test_a_new_ts_card_shows_its_brief_omitted_and_makes_no_document(env):
    body = put_draft(env, FB, 0, [node("tmp_ts", "TS", "시험")])
    key = body["key_map"]["tmp_ts"]
    shown = body["card_documents"][key]
    assert [(line["slot"], line["doc_type"]) for line in shown] == [("brief", "T"), ("scenario", "TS"), ("report", "TSR")]
    brief = _brief_line(shown)
    assert (brief["doc_id"], brief["author"], brief["instruction_omitted"]) == (None, "human", True)
    assert _t_docs(env, FB) == 0
    canvas = env["client"].get(f"/api/v1/flows/{FB}/canvas", headers=_h()).json()
    card = next(n for n in canvas["nodes"] if n["node_key"] == key)
    assert card["card_documents"] == shown
    field = get_settings(env, FB, key)["fields"]["instruction"]
    assert (field["value"], field["stored"], field["default"]) == ("omit", False, "omit")


def test_brief_in_use_is_written_by_a_person_and_has_no_approval(env):
    from flowgate.flow.card.documents import lines
    from flowgate.flow.card.document_edit import target
    from flowgate.flow.card.documents import document_access as legacy_adapter
    key = put_draft(env, FB, 0, [node("tmp_ts", "TS", "시험")])["key_map"]["tmp_ts"]
    setting(env, FB, key, "instruction", "use")
    answer = _write_brief(FB, key, BRIEF)
    assert answer["doc_type"] == "T" and answer["bound_as_result"] is False
    assert answer["line"]["instruction_omitted"] is False and answer["line"]["has_body"] is True
    node_row = {"node_key": key, "node_type": "document", "doc_type": "TS"}
    assert lines.brief_text(FB, node_row) == BRIEF.strip()
    _node, spec = target.check_card(legacy_adapter.load_flow(FB), key, "brief")
    assert (spec.slot, spec.doc_type) == ("brief", "T")
    setting(env, FB, key, "instruction", "omit")
    assert lines.brief_text(FB, node_row) is None
    assert _brief_line(lines.CardView(FB, {d["doc_id"]: d for d in legacy_adapter.flow_documents(FB)})
                       .lines_for(node_row))["instruction_omitted"] is True


def test_omitted_brief_keeps_the_scenario_stage():
    from flowgate.flow.card.settings import fields
    from flowgate.flow.card.settings.stages import assignment as stage_assignment
    node_row = {"node_key": "k", "node_type": "document", "doc_type": "TS"}
    brief = {"instruction_brief": True}
    for stored in ({}, {"instruction": "omit", **brief}, {"instruction": "use", **brief}, {"instruction": "use"}):
        assert stage_assignment.stage_plan_of(fields.TEST, node_row, stored) == {"instruction_type": "TS", "result_type": "TSR"}
    assert stage_assignment.stage_plan_of(fields.TEST, node_row, {"instruction": "omit"}) == {
        "instruction_type": None, "result_type": "TSR"}                  # stored before the brief: no scenario stage


def test_an_earlier_stored_omit_keeps_its_meaning_until_the_brief_is_saved(env):
    from flowgate.flow.card.settings import fields, repository, settings
    from flowgate.flow.card.settings.stages import assignment as stage_assignment
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    key = put_draft(env, FB, 0, [node("tmp_ts", "TS", "시험")])["key_map"]["tmp_ts"]
    with_flow_guard(FB, lambda: repository.put(FB, key, "instruction", "omit", "u_kim"))
    node_row = {"node_key": key, "node_type": "document", "doc_type": "TS"}
    assert stage_assignment.stage_plan_of(fields.TEST, node_row, repository.values(FB, key))["instruction_type"] is None
    assert settings.required_instruction(FB, node_row) is None
    field = get_settings(env, FB, key)["fields"]["instruction"]
    assert (field["value"], field["stored"]) == ("omit", False)
    setting(env, FB, key, "instruction", "omit")                         # saved for the brief on the settings screen
    assert repository.values(FB, key)["instruction_brief"] is True
    assert stage_assignment.stage_plan_of(fields.TEST, node_row, repository.values(FB, key))["instruction_type"] == "TS"
    assert settings.required_instruction(FB, node_row) == "TS"


def test_a_person_saves_the_brief_through_the_slot_revisions_route(env, monkeypatch):
    from flowgate.flow.card.document_edit import routes as edit_routes
    from flowgate.flow.card.document_edit.rules import guards
    from flowgate.flow.card.documents import lines
    from flowgate.workspace.document.repository import document_revisions, documents
    monkeypatch.setattr(guards, "has_permission", lambda *a, **k: True)
    env["client"].app.include_router(edit_routes.router)
    key = put_draft(env, FB, 0, [node("tmp_ts", "TS", "시험")])["key_map"]["tmp_ts"]
    setting(env, FB, key, "instruction", "use")
    doc_id = _write_brief(FB, key, "## 범위\n- 처음\n")["line"]["doc_id"]
    rows = _sql(env["db"], "SELECT slot, doc_type FROM graph_node_documents WHERE group_id = ? AND doc_id = ?", (FB, doc_id))
    assert [(r["slot"], r["doc_type"]) for r in rows] == [("brief", "T")]
    revision = documents.get_by_id(doc_id)["revision_no"]
    res = env["client"].post(f"/api/v2/flows/{FB}/nodes/{key}/slots/brief/document/revisions", headers=_h(),
                             json={"expected_doc_id": doc_id, "expected_revision": revision, "content": BRIEF,
                                   "idempotency_key": "brief-save-1"})
    assert res.status_code == 200, res.text
    assert res.json()["line"]["slot"] == "brief"
    assert document_revisions.list_by_doc(doc_id)
    assert lines.brief_text(FB, {"node_key": key, "node_type": "document", "doc_type": "TS"}) == BRIEF.strip()


def _mention(monkeypatch, job):
    from flowgate.flow.graph.engine.nodes import ai_node_starter
    from flowgate.flow.graph.ports import card_settings_ports
    from flowgate.ai.invoke import service as ai_invoke_service, start_precheck as ai_start_precheck
    from flowgate.flow.card.identity import card_memo_hooks
    from flowgate.ai.prompt.mention import service as mention_service
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.account.identity.tokens import service as token_service
    monkeypatch.setattr(ai_node_starter, "_map_if_open", lambda *a, **k: False)
    monkeypatch.setattr(token_service, "issue", lambda **kw: {"token_id": "tok", "raw_token": "raw", "scratch_dir": "s"})
    monkeypatch.setattr(mention_service, "build_mention_from_token_rec", lambda **kw: "MENTION")
    monkeypatch.setattr(test_run_service, "_build_test_run_mention", lambda **kw: "MENTION")
    monkeypatch.setattr(ai_start_precheck, "node_mention", lambda mention, job, run_id: mention)
    monkeypatch.setattr(card_memo_hooks, "prepend_memo_section", lambda mention, flow_id, node_key=None: mention)
    monkeypatch.setattr(card_settings_ports, "upstream_notice", lambda job: None)
    out = []
    monkeypatch.setattr(ai_invoke_service, "start_run", lambda **kw: out.append(kw["issue_builder"]()) or {"run_id": "r"})
    ai_node_starter.start_ai_invoke(job)
    return out[0]["mention"]


@pytest.mark.parametrize("stage", ["instruction", "result"])
def test_case_writing_and_execution_prompts_carry_a_written_brief(env, monkeypatch, stage):
    key = put_draft(env, FA, 0, [node("tmp_r", "R"), node("tmp_ts", "TS", "시험")])["key_map"]["tmp_ts"]
    job = {"flow_id": FA, "project_id": "flowgate", "run_id": "run_1", "node_key": key,
           "node": {"node_key": key, "node_type": "document", "doc_type": "TS"}, "issued_to": "u_kim",
           "doc_ref": f"{FA}.0001-R", "doc_type": "TS", "result_doc_type": "TS" if stage == "instruction" else "TSR",
           "stage": stage, "card_settings": {}, "action_scope": "new", "target_doc_id": None, "ref_doc_ids": None}
    assert _mention(monkeypatch, job) == "MENTION"                       # omitted by default: unchanged
    setting(env, FA, key, "instruction", "use")
    _write_brief(FA, key, "\n  \n")
    assert _mention(monkeypatch, job) == "MENTION"                       # blank: the same as omitted
    from flowgate.flow.card.documents import lines
    _body(lines.line_document(FA, key, "brief", "document", "TS")["doc_id"], BRIEF)
    assert _mention(monkeypatch, job) == "## 지시서\n---\n" + BRIEF.strip() + "\n\nMENTION"


def test_zero_case_scenario_is_still_refused_with_a_written_brief(decisions_env):
    env = decisions_env
    key = _card(env, "TS")
    setting(env, FA, key, "instruction", "use")
    _write_brief(FA, key, BRIEF)
    view = _get(env, key)
    assert set(view["documents"]) == {"scenario", "report"}
    _body(view["documents"]["scenario"]["doc_id"], "---\ntest_contract_version: 2\n---\n## 시험 사양\n")
    response = _post(env, key, _request(env, key, "scenario"), "scenario", status=409)
    assert response["error"]["code"] == "scenario_no_cases"
