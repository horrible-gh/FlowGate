"""F81-29: a test card's instruction AI writes its empty brief before the cases (``card_settings.brief_stage``)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
os.environ.setdefault("ALLOWED_ORIGIN", "http://localhost")
os.environ.setdefault("CONTEXT", "/flowgate")
os.environ.setdefault("DB_TYPE", "sqlite3")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from flowgate.flow.card.settings import brief_stage, fields  # noqa: E402
from flowgate.flow.card.settings.stages import assignment as sa  # noqa: E402

TS = {"node_key": "n1", "node_type": "document", "doc_type": "TS"}
USE = {"instruction": "use", "instruction_brief": True}


def test_the_brief_writer_is_the_instruction_ai_of_a_used_brief_only():
    assert fields.brief_writer({**USE, "instruction_ai": " aip_a "}) == "aip_a"
    assert fields.brief_writer({**USE}) is None
    assert fields.brief_writer({**USE, "instruction_ai": "  "}) is None
    assert fields.brief_writer({"instruction": "omit", "instruction_brief": True, "instruction_ai": "aip_a"}) is None
    assert fields.brief_writer({"instruction": "use", "instruction_ai": "aip_a"}) is None    # an earlier stored value
    names = [f.name for f in fields.fields_of(fields.TEST)]
    assert {"instruction_ai", "instruction_review_ai", "instruction_review_count"} <= set(names)
    view = fields.view(fields.TEST, {}, (0, 1, 2))
    assert (view["instruction_ai"]["value"], view["instruction_review_count"]["value"]) == (None, 0)


@pytest.mark.parametrize("state, stored, node, expected", [
    ({"document": {"doc_id": "b"}, "readable": True, "body": ""}, {**USE, "instruction_ai": "aip_a"}, TS, "due"),
    ({"document": {"doc_id": "b"}, "readable": True, "body": "written"}, {**USE, "instruction_ai": "aip_a"}, TS, None),
    ({"document": {"doc_id": "b"}, "readable": False, "body": ""}, {**USE, "instruction_ai": "aip_a"}, TS, None),
    ({"document": None, "readable": False, "body": ""}, {**USE, "instruction_ai": "aip_a"}, TS, None),
    ({"document": {"doc_id": "b"}, "readable": True, "body": ""}, {**USE}, TS, None),
    ({"document": {"doc_id": "b"}, "readable": True, "body": ""}, {"instruction": "omit", "instruction_ai": "aip_a"},
     TS, None),
    ({"document": {"doc_id": "b"}, "readable": True, "body": ""}, {**USE, "instruction_ai": "aip_a"},
     {**TS, "doc_type": "T"}, None),
])
def test_the_brief_is_written_only_when_used_blank_and_an_instruction_ai_is_set(monkeypatch, state, stored, node,
                                                                                 expected):
    monkeypatch.setattr(brief_stage.card_lines, "brief_line_state", lambda flow_id, n: state)
    found = brief_stage.due("f", node, stored)
    assert (found == ({"doc_id": "b"}, "aip_a")) if expected else found is None


def test_the_screen_reads_omitted_and_written(monkeypatch):
    monkeypatch.setattr(brief_stage.card_lines, "brief_line_state", lambda flow_id, n: {"body": "x"})
    assert brief_stage.view("f", TS, USE) == {"omitted": False, "written": True}
    monkeypatch.setattr(brief_stage.card_lines, "brief_line_state", lambda flow_id, n: {"body": ""})
    assert brief_stage.view("f", TS, {}) == {"omitted": True, "written": False}


class _Ctx:
    flow_id, project_id, run_id = "f", "p", "r"

    def __init__(self, jobs=None):
        self.jobs = [] if jobs is None else jobs
        self.node_rows = {"n1": dict(TS)}


def test_the_opening_holds_the_case_writer_ai_or_person_for_a_due_brief(monkeypatch):
    monkeypatch.setattr(brief_stage, "due", lambda flow_id, node, stored: ({"doc_id": "b"}, "aip_a"))
    monkeypatch.setattr(brief_stage.legacy, "root_doc_id", lambda ctx: "root")
    a = {"attempt_id": "att", "actor": sa.AI, "stage_state": sa.ACTIVE, "reused_doc_id": None}
    for held in (a, {**a, "actor": sa.PERSON, "stage_state": sa.WAITING}):
        ctx = _Ctx()
        assert brief_stage.defer(ctx, TS, held, "u", {}) is True and len(ctx.jobs) == 1
    for other in ({**a, "reused_doc_id": "ts"}, {**a, "actor": sa.WAIT_UNAVAILABLE}, {**a, "stage_state": sa.FAILED}):
        ctx = _Ctx()
        assert brief_stage.defer(ctx, TS, other, "u", {}) is False and ctx.jobs == []
    monkeypatch.setattr(brief_stage, "due", lambda flow_id, node, stored: None)
    assert brief_stage.defer(_Ctx(), TS, a, "u", {}) is False


def test_the_brief_writer_carries_the_attempt_it_was_started_for():
    job = {"run_id": "r", "node_key": "n1", "attempt_id": "att"}
    run = {"invocation_origin": brief_stage.origin(job)}
    assert brief_stage.bound(run) == {"graph_run_id": "r", "node_key": "n1", "attempt_id": "att"}
    assert brief_stage.bound({"invocation_origin": {"origin_kind": "card_assigned"}}) is None
    assert brief_stage.bound({}) is None


def _ended(attempt="att", **extra):
    origin = brief_stage.origin({"run_id": "r", "node_key": "n1", "attempt_id": attempt})
    return {"group_id": "f", "run_id": "aiv_1", "mode": "single", "action_scope": "edit", "doc_ref": "b",
            "end_reason": "exited", "stop_code": None, "issued_to": "u", "invocation_origin": origin, **extra}


def _review_end(**extra):
    return _ended(action_scope="review", document_review_loop={"review_count": 1}, invocation_origin=None,
                  graph_exec_id="gx", **extra)


@pytest.fixture()
def waiting(monkeypatch):
    calls = []
    target = {"run": {"run_id": "r"}, "node": dict(TS), "attempt_id": "att", "row": {},
              "assignment": {"actor": sa.AI}}
    monkeypatch.setattr(brief_stage, "_waiting", lambda flow_id, doc_id: target if doc_id == "b" else None)
    monkeypatch.setattr(brief_stage, "_proceed", lambda *a: calls.append(("proceed",) + a))
    monkeypatch.setattr(brief_stage, "_fail", lambda *a: calls.append(("fail",) + a))
    monkeypatch.setattr(brief_stage, "_review", lambda *a: False)
    monkeypatch.setattr(brief_stage.card_lines, "brief_line_state", lambda flow_id, n: {"body": "brief"})
    monkeypatch.setattr(brief_stage.legacy, "attempt_of_ai_run",
                        lambda run: {"gx": "att", "gx_old": "att_old"}.get(run.get("graph_exec_id")))
    return calls


def test_a_written_brief_goes_on_to_the_case_writer_ai_or_person(waiting):
    assert brief_stage.finish(_ended()) is True
    waiting_target = brief_stage._waiting("f", "b")
    waiting_target["assignment"] = {"actor": sa.PERSON, "stage_state": sa.WAITING}
    assert brief_stage.finish(_ended()) is True
    assert waiting == [("proceed", "f", "n1", "att", "u")] * 2


def test_a_brief_writer_that_failed_or_wrote_nothing_fails_the_case_stage(waiting, monkeypatch):
    assert brief_stage.finish(_ended(end_reason="timeout")) is True
    monkeypatch.setattr(brief_stage.card_lines, "brief_line_state", lambda flow_id, n: {"body": ""})
    assert brief_stage.finish(_ended()) is True
    assert waiting == [("fail", "f", "r", "n1", "att", "invoke_failed")] * 2


def test_a_run_started_for_an_earlier_attempt_changes_nothing(waiting):
    assert brief_stage.finish(_ended(attempt="att_old")) is True
    assert brief_stage.finish(_ended(attempt="att_old", end_reason="timeout")) is True
    assert brief_stage.finish(_review_end(graph_exec_id="gx_old")) is True
    assert waiting == []


def test_a_brief_review_end_goes_on_and_other_runs_are_not_taken(waiting, monkeypatch):
    from flowgate.flow.card.settings.wait import question_loop as question_loop_wait

    monkeypatch.setattr(question_loop_wait, "parked", lambda run: False)
    assert brief_stage.finish(_review_end()) is True
    assert waiting == [("proceed", "f", "n1", "att", "u")]
    assert brief_stage.finish(_review_end(doc_ref="other")) is False
    assert brief_stage.finish(_ended(invocation_origin=None)) is False          # an edit run that is no brief writer
    assert brief_stage.finish(_ended(mode="continuous")) is False
    assert brief_stage.finish(_ended(action_scope="new")) is False
    assert brief_stage.finish(_ended(document_review_loop={"review_count": 1})) is False
    assert len(waiting) == 1


def test_the_written_brief_reaches_the_case_writer_prompt(monkeypatch):
    """The brief writer's end → ``_proceed`` → ``act_instruction_stage`` → the case writer's start: its mention
    carries the brief the instruction AI wrote."""
    from modules.flow_gate.graph_workflow.services import ai_node_starter, card_settings_ports, run_apply
    from flowgate.card_documents import lines

    written = "로그인 실패 3회 잠금 케이스를 쓴다"
    legacy = brief_stage.legacy
    node = dict(TS)
    active = {"run_id": "r", "started_by": "u"}
    case_writer = {"attempt_id": "att", "stage": sa.INSTRUCTION, "seq": 0, "run_id": "r", "node_key": "n1",
                   "actor": sa.AI, "provider_id": "aip_case", "source": "card", "stage_state": sa.ACTIVE,
                   "reused_doc_id": None}
    target = {"run": active, "node": node, "attempt_id": "att", "row": {}, "assignment": case_writer}
    monkeypatch.setattr(lines.repository, "available", lambda: True)
    monkeypatch.setattr(lines.card_settings, "values", lambda flow_id, key: dict(USE))
    monkeypatch.setattr(lines, "brief_line_state",
                        lambda flow_id, n: {"document": {"doc_id": "b"}, "readable": True, "body": written})
    monkeypatch.setattr(brief_stage, "_waiting", lambda flow_id, doc_id: target if doc_id == "b" else None)
    monkeypatch.setattr(brief_stage.repository, "values", lambda flow_id, key: {**USE, "instruction_review_count": 0})
    monkeypatch.setattr(legacy, "with_flow_guard", lambda flow_id, body: body())
    monkeypatch.setattr(legacy, "settle_graph_run", lambda flow_id: None)
    monkeypatch.setattr(legacy, "active_run", lambda flow_id: active)
    monkeypatch.setattr(legacy, "active_attempt_id", lambda run_id, key: "att")
    monkeypatch.setattr(legacy, "run_node_row", lambda flow_id, run, key: node)
    monkeypatch.setattr(legacy, "attempt_owns", lambda *a: True)
    monkeypatch.setattr(legacy, "project_of", lambda flow_id: "p")
    monkeypatch.setattr(legacy, "live_dispatch_token", lambda run_id, key: "tok")
    monkeypatch.setattr(legacy, "set_dispatch_error", lambda *a: pytest.fail(f"dispatch error {a}"))
    monkeypatch.setattr(legacy, "set_stage", lambda *a: None)
    monkeypatch.setattr(legacy, "request_write", lambda job: None)
    monkeypatch.setattr(run_apply, "load_context", lambda run, project_id, actor, jobs: _Ctx(jobs))
    monkeypatch.setattr(sa, "stage_plan", lambda attempt_id: {"instruction_type": "TS", "result_type": "TSR"})
    monkeypatch.setattr(sa, "instruction_line_document", lambda flow_id, n, plan: {"doc_id": None, "written": False})
    monkeypatch.setattr(legacy, "ai_job", lambda ctx, n, provider, issued_to, token, stage, refs=None: {
        "flow_id": ctx.flow_id, "project_id": ctx.project_id, "node_key": n["node_key"], "node": n,
        "provider_id": provider, "issued_to": issued_to, "doc_ref": "root", "doc_type": "TS", "stage": stage})
    mentions, started = [], []
    monkeypatch.setattr(ai_node_starter.db_documents, "get_by_id", lambda doc_id: {"doc_id": doc_id})
    monkeypatch.setattr(ai_node_starter.token_service, "issue",
                        lambda **kw: {"raw_token": "raw", "token_id": "t", "scratch_dir": "/s"})
    monkeypatch.setattr(ai_node_starter, "_map_if_open", lambda job, token_id, ai_run_id=None: False)
    monkeypatch.setattr(ai_node_starter, "api_base_url", lambda user_id=None: "http://x")
    monkeypatch.setattr(ai_node_starter, "_module_of", lambda flow_id: "m")
    monkeypatch.setattr(ai_node_starter.mention_service, "build_mention_from_token_rec", lambda **kw: "MENTION")
    monkeypatch.setattr(card_settings_ports, "upstream_notice", lambda job: None)
    monkeypatch.setattr(ai_node_starter.ai_start_precheck, "node_mention", lambda mention, job, ai_run_id: mention)
    monkeypatch.setattr(ai_node_starter.card_memo_hooks, "prepend_memo_section",
                        lambda mention, flow_id, node_key=None: mention)
    monkeypatch.setattr(ai_node_starter.ai_invoke_service, "start_run",
                        lambda **kw: mentions.append(kw["issue_builder"]("aiv_2")["mention"]) or kw)

    def start_ai(job):
        started.append(job)
        ai_node_starter.start_ai_invoke(job)

    monkeypatch.setattr(legacy, "start_ai", start_ai)
    assert brief_stage.finish(_ended()) is True
    assert [(j["stage"], j["provider_id"], j["assignment_ref"]) for j in started] == \
        [(sa.INSTRUCTION, "aip_case", {"attempt_id": "att", "stage": sa.INSTRUCTION, "seq": 0})]
    assert len(mentions) == 1 and written in mentions[0] and mentions[0].endswith("MENTION")
