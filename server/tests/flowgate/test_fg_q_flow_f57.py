"""F57 ⓪-서버 (0057 0001-R 4.3.1 rules 1~4, 4.3.2 server side; Q-1 Q-2 Q-3 Q-4 Q-6 Q-7) — the Q flow is part of the run.

작업 → Q → 답변 → 작업 → 검수: once a writer's questions are answered the same writer works again (rule 1, no review
round), an AI-side responder failure goes to another AI instead of a person (rule 2), a hand-off to a person says why
(rule 3), the run neither opens the next card nor completes while a question is the AI's (rule 4), 다음 단계 / 전체
실행 are refused while an AI answers and Stop hands the question to a person (4.3.2). The 0001-R 4.2-3 paths are
replayed: F32 (a rework AI's question inside the review loop), F42 (an unanswered question stopping the next card) and
v02gui 0028/0029 (Q624, ``responder_state=failed``).
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("TESTING", "1")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
os.environ.setdefault("ALLOWED_ORIGIN", "http://localhost")
os.environ.setdefault("CONTEXT", "/flowgate")
os.environ.setdefault("DB_TYPE", "sqlite")

from flowgate.flow.card.settings.wait import question as wait
from flowgate.flow.card.settings.wait import question_turn as turn
from flowgate.workspace.question import q as q_service
from flowgate.ai.invoke.engine import review

NODE = {"node_key": "card", "node_type": "document", "doc_type": "T", "assignee_provider_id": "worker"}
RUN = {"run_id": "asker-run", "provider_id": "worker", "issued_to": "owner"}


@pytest.fixture(autouse=True)
def _fresh_retries():
    turn._retries.clear()
    turn._backoff.clear()
    yield
    turn._retries.clear()
    turn._backoff.clear()
    for timer in list(turn._timers.values()):
        timer.cancel()
    turn._timers.clear()


def _item(**kw) -> dict:
    base = {"id": 624, "seq": 1, "anchor_doc_id": "flowgate.v02gui.0029.0001-T", "answer_count": 0,
            "asker_kind": "ai", "asker_ai_run_id": "asker-run", "responder_state": None, "responder_run_id": None,
            "responder_error_code": None, "responder_error_message": None, "responder_attempts": 0}
    base.update(kw)
    return base


# ── whose turn (rules 2 / 3 / 4.3.2) ────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kw, expected", [
    ({}, "ai"),                                                                         # nobody claimed it yet
    ({"responder_state": "dispatched", "responder_run_id": "r", "responder_attempts": 1}, "ai"),
    ({"responder_state": "failed", "responder_error_code": "run_in_progress"}, "ai"),     # capacity, unclaimed
    ({"responder_state": "failed", "responder_error_code": "provider_failed", "responder_attempts": 1}, "ai"),
    ({"responder_state": "failed", "responder_error_code": "interrupted", "responder_attempts": 1}, "ai"),
    ({"responder_state": "failed", "responder_error_code": "no_independent_responder"}, "human"),
    # an earlier build wrote spent retries as a person's: now an AI-side failure again (rule 2), never a person's
    ({"responder_state": "failed", "responder_error_code": "responder_retry_exhausted", "responder_attempts": 6}, "ai"),
    ({"responder_state": "user_decision", "responder_error_code": "user_decision_required"}, "human"),
    ({"responder_state": "user_decision", "responder_error_code": "stopped_by_user"}, "human"),
    ({"asker_kind": "human"}, "human"),                                                 # a person's own question
    ({"answer_count": 1}, None),
])
def test_turn(kw, expected):
    assert turn.turn(_item(**kw)) == expected


def test_an_ai_side_failure_is_retried_fast_then_once_per_interval_and_never_becomes_a_person_s(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(turn.time, "monotonic", lambda: clock["now"])
    item = _item(responder_state="failed", responder_error_code="provider_failed", responder_attempts=1)
    assert turn.retry_due(item) and not turn.retry_waiting(item)
    for _ in range(turn.RETRY_DISPATCH_MAX):
        turn.note_retry(item)
    assert turn.spent(item) and not turn.retry_due(item) and turn.retry_waiting(item)
    assert turn.turn(item) == "ai" and turn.handoff(item) == {}  # spent: still the AI's, no hand-off
    claimed = dict(item, responder_attempts=2)                  # a retry that claimed the item counts on durably
    assert turn.retry_due(claimed)
    spent = dict(item, id=700, responder_attempts=turn.RESPONDER_ATTEMPTS_MAX)
    assert not turn.retry_due(spent) and turn.retry_waiting(spent)
    clock["now"] += turn.RETRY_BACKOFF_SEC                      # the interval is over: one more try
    assert turn.retry_due(spent) and not turn.retry_waiting(spent)
    turn.note_retry(spent)                                      # that try starts the next interval
    assert not turn.retry_due(spent) and turn.retry_waiting(spent) and turn.turn(spent) == "ai"
    clock["now"] += turn.RETRY_BACKOFF_SEC
    assert turn.retry_due(dict(spent, responder_attempts=turn.RESPONDER_ATTEMPTS_MAX + 1))
    assert not hasattr(turn, "exhaust_spent") and "responder_retry_exhausted" not in turn.PERSON_CODES


def test_a_spent_question_gets_one_interval_timer_that_reconciles_its_flow(monkeypatch):
    started, fired = [], []

    class FakeTimer:
        def __init__(self, delay, fn, args=()):
            self.delay, self.fn, self.args, self.daemon = delay, fn, args, False
            started.append(self)

        def start(self):
            pass

        def cancel(self):
            pass

    monkeypatch.setattr(turn.threading, "Timer", FakeTimer)
    monkeypatch.setattr(wait, "reconcile", lambda flow_id: fired.append(flow_id))
    monkeypatch.setattr(wait.question_reads, "open_ai_questions", lambda fid: [])   # answered meanwhile: no next timer
    spent = _item(responder_state="failed", responder_error_code="provider_failed",
                  responder_attempts=turn.RESPONDER_ATTEMPTS_MAX)
    assert turn.schedule_retry("flow", spent) is True
    assert turn.schedule_retry("flow", spent) is False           # one timer per item
    assert turn.schedule_retry("flow", _item(id=1)) is False     # not spent: nothing to wait for
    assert len(started) == 1 and started[0].daemon and 0 < started[0].delay <= turn.RETRY_BACKOFF_SEC + 1
    started[0].fn(*started[0].args)
    assert fired == ["flow"] and turn._timers == {}


def test_rotate_puts_the_failed_provider_last():
    picks = [("reviewer", "card_review_ai"), ("third", "default"), ("fourth", "default")]
    assert turn.rotate(picks, "reviewer")[0] == ("third", "default")
    assert turn.rotate(picks, "reviewer")[-1] == ("reviewer", "card_review_ai")
    assert turn.rotate([("reviewer", "x")], "reviewer") == [("reviewer", "x")]       # one candidate: itself again
    assert turn.rotate(picks, None) == picks


def test_rule_3_policy_item_is_kept_and_read_back():
    message = turn.escalation_message("운영 DB 행을 지워야 합니다. 선택지: 지움 / 보관",
                                      "운영 데이터를 삭제하거나 별도로 조작해야 하면 사전에 상담한다")
    assert message.startswith(turn.POLICY_PREFIX)
    item = _item(responder_state="user_decision", responder_error_code="user_decision_required",
                 responder_error_message=message)
    view = turn.handoff(item)
    assert view["handoff_kind"] == turn.KIND_POLICY
    assert view["handoff_policy_item"] == "운영 데이터를 삭제하거나 별도로 조작해야 하면 사전에 상담한다"
    assert turn.escalation_message("reason", None) == "reason"
    assert turn.handoff(_item()) == {}                                                  # the AI's turn: no hand-off
    no_ai = turn.handoff(_item(responder_state="failed", responder_error_code="no_independent_responder",
                               responder_error_message="질문한 AI와 다른 켜진 AI가 없어"))
    assert no_ai["handoff_kind"] == turn.KIND_NO_RESPONDER and no_ai["handoff_reason"]


def test_rule_3_escalate_stores_the_policy_item(monkeypatch):
    from flowgate.workspace.question.repository import question_items as db_items, questions as db_questions

    row = {"id": 7, "question_id": 1, "answer_count": 0, "responder_run_id": "resp", "responder_state": "dispatched"}
    written = {}
    monkeypatch.setattr(db_questions, "get_container_by_doc", lambda doc_id: {"id": 1, "status": "pending"})
    monkeypatch.setattr(db_items, "get_by_pk", lambda pk: dict(row))
    monkeypatch.setattr(db_items, "escalate_responder",
                        lambda pk, run_id, code, message: written.update(code=code, message=message) or True)
    monkeypatch.setattr(q_service, "_announce_responder_state", lambda *a, **kw: None)
    q_service.escalate_to_user("doc", 7, "권한이 필요합니다", writer_ai_run_id="resp",
                               policy_item="권한이 없어 설치나 권한 상승이 필요하면 묻는다")
    assert written["message"].splitlines()[0] == turn.POLICY_PREFIX + "권한이 없어 설치나 권한 상승이 필요하면 묻는다"
    assert written["message"].splitlines()[1] == "권한이 필요합니다"


def test_rule_3_the_responder_is_told_to_name_the_policy_item(monkeypatch):
    from flowgate.ai.invoke import q_answer_invoke
    from flowgate.workspace.question import policy as question_policy

    monkeypatch.setattr(question_policy, "text", lambda *a, **kw: "## AI가 사용자에게 묻는 것\n- 운영 데이터 삭제")
    monkeypatch.setattr(q_answer_invoke.db_groups, "get_by_id", lambda gid: None)
    monkeypatch.setattr(q_answer_invoke, "_source_tool_block", lambda *a: [])
    monkeypatch.setattr(q_answer_invoke, "_document_lookup_block", lambda *a: [])
    text = q_answer_invoke.build_answer_mention(doc={"doc_id": "d", "group_id": "g", "project_id": "p"},
                                                item={"id": 1, "seq": 1, "body": "q"}, raw_token="t",
                                                scratch_dir="/s", api_base_url="http://x", issued_to="u")
    assert "policy_item" in text and "사용자에게 묻는 것" in text


# ── rule 2: Q624 (v02gui 0028/0029 responder_state=failed) goes to another AI, not a person ─────────────────────

@pytest.fixture
def routing(monkeypatch):
    from flowgate.ai.roles import role_store, record_store
    monkeypatch.setattr(record_store, "available", lambda: False)
    monkeypatch.setattr(role_store, "available", lambda: False)
    stored = {"run_ai": "worker", "review_ai": "reviewer"}
    chain = [{"id": "worker"}, {"id": "reviewer"}, {"id": "third"}]
    calls, failed = [], []
    monkeypatch.setattr(wait.repository, "values", lambda *a: stored)
    monkeypatch.setattr(wait.run_reads, "project_of", lambda fid: "flowgate")
    monkeypatch.setattr(wait.auto_approval, "default_reviewer", lambda pid: "worker")
    monkeypatch.setattr(wait.question_reads, "flow_ai_busy", lambda fid: False)
    monkeypatch.setattr(review.ai_settings_service, "resolve_effective", lambda pid: {"providers": chain})
    monkeypatch.setattr(wait.question_reads, "ask_responder",
                        lambda *a, **kw: calls.append((a, kw)) or {"run_id": "answer-run"})

    def fail(item_id, code, message, **kw):
        failed.append((item_id, code, message))
        return True

    monkeypatch.setattr(q_service, "mark_responder_failed", fail)
    return stored, chain, calls, failed


def test_q624_a_failed_responder_is_retried_with_another_ai_first(routing):
    _, _, calls, failed = routing
    item = _item(responder_state="failed", responder_error_code="provider_failed", responder_attempts=1,
                 responder_run_id="old-run", responder_requested_provider_id="reviewer")
    assert wait._dispatch("flow", NODE, RUN, [item], False) is True
    args, kw = calls[0]
    assert args[3] == "third"                                   # the AI that failed goes behind the others
    assert ("reviewer", "card_review_ai") in kw["responder_candidates"]
    assert failed == [] and turn.retries(item) == 1


def test_q624_with_one_other_ai_it_tries_the_same_one_again(routing):
    _, chain, calls, failed = routing
    chain[:] = [{"id": "worker"}, {"id": "reviewer"}]
    item = _item(responder_state="failed", responder_error_code="interrupted", responder_attempts=1,
                 responder_requested_provider_id="reviewer")
    assert wait._dispatch("flow", NODE, RUN, [item], False) is True
    assert calls[0][0][3] == "reviewer" and failed == []


def test_q624_spent_retries_never_go_to_a_person_and_are_tried_again_after_the_interval(routing, monkeypatch):
    _, _, calls, failed = routing
    clock = {"now": 50.0}
    monkeypatch.setattr(turn.time, "monotonic", lambda: clock["now"])
    item = _item(responder_state="failed", responder_error_code="provider_failed",
                 responder_attempts=turn.RESPONDER_ATTEMPTS_MAX, responder_requested_provider_id="reviewer")
    assert wait._dispatch("flow", NODE, RUN, [item], False) is False
    assert calls == [] and failed == []                         # waits for its interval; no person's turn written
    assert wait.responder_pending(item)                         # the run still holds it as the AI's ("Q 답변 중")
    clock["now"] += turn.RETRY_BACKOFF_SEC
    assert wait._dispatch("flow", NODE, RUN, [item], False) is True
    assert calls[0][0][3] == "third" and failed == []           # another AI first, as for the fast retries
    assert wait._dispatch("flow", NODE, RUN, [item], False) is False    # the next interval began with that try


def test_rule_4_a_spent_question_still_blocks_the_next_card_and_the_run_s_end(monkeypatch):
    from flowgate.flow.card.settings.runtime import question_reads
    from flowgate.flow.graph.store import run_store
    from flowgate.flow.graph.run.execution import settle

    spent = _item(asker_ai_run_id="air_a", responder_state="failed", responder_error_code="provider_failed",
                  responder_attempts=turn.RESPONDER_ATTEMPTS_MAX)
    monkeypatch.setattr(question_reads, "open_ai_questions", lambda fid: [dict(spent)])
    monkeypatch.setattr(run_store, "ai_runs_of_node", lambda run_id, key: ["air_a"] if key == "gn_a" else [])
    monkeypatch.setattr(settle, "_completion", lambda ctx, state: (True, None))
    ctx = SimpleNamespace(run_id="run_1", flow_id="flow", run={"status": "running"})
    rows = [{"run_id": "run_1", "node_key": "gn_a", "status": "done"}]
    assert turn.blocking_nodes("flow", "run_1", rows) == frozenset({"gn_a"})
    assert settle.idle_reason(ctx, rows, SimpleNamespace(pending=[])) == settle.IDLE_NEEDS_INTERVENTION


def test_only_no_other_ai_goes_to_a_person_at_once_with_its_reason(routing):
    _, chain, calls, failed = routing
    chain[:] = [{"id": "worker"}]
    assert wait._dispatch("flow", NODE, RUN, [_item()], False) is False
    assert calls == [] and failed[0][1] == "no_independent_responder"
    assert "다른 켜진 AI가 없어" in failed[0][2]


def test_q624_follow_after_the_failed_responder_s_end_dispatches_again(routing, monkeypatch):
    _, _, calls, _ = routing
    item = _item(responder_state="failed", responder_error_code="provider_failed", responder_attempts=1,
                 responder_requested_provider_id="reviewer")
    settled = []
    monkeypatch.setattr(wait.question_reads, "askers_answered_by", lambda run_id: {"asker-run"})
    monkeypatch.setattr(wait.run_reads, "ai_run_record", lambda rid: {**RUN, "group_id": "flow"})
    monkeypatch.setattr(wait, "_waiting", lambda *a: ("work", NODE, None))
    monkeypatch.setattr(wait, "open_questions", lambda *a: [item])
    monkeypatch.setattr(wait.run_reads, "active_run_id", lambda fid: "graph-run")
    monkeypatch.setattr(wait.question_reads, "open_ai_questions", lambda fid: [item])
    monkeypatch.setattr(wait.run_reads, "settle_graph_run", lambda fid: settled.append(fid))

    def start(*a, **kw):                                        # the retry claims the item, as the answer service does
        calls.append((a, kw))
        item.update(responder_state="dispatched", responder_run_id="answer-run-2", responder_attempts=2)
        return {"run_id": "answer-run-2"}

    monkeypatch.setattr(wait.question_reads, "ask_responder", start)
    wait.follow({"run_id": "answer-run", "group_id": "flow"})
    assert len(calls) == 1 and calls[0][0][3] == "third"
    assert settled == ["flow"]                                  # the run is judged again after a responder's end


# ── rule 1: the writer works again with the answers (no review round) ──────────────────────────────────────────

def test_rule_1_answered_work_phase_starts_the_review_with_the_writer_s_rework(monkeypatch):
    from flowgate.flow.card.settings import fields
    from flowgate.flow.card.settings.review import stage as review_stage

    seen = []
    monkeypatch.setattr(wait.run_reads, "ai_run_record", lambda rid: {**RUN, "group_id": "flow"})
    monkeypatch.setattr(wait, "_waiting", lambda *a: ("work", NODE, None))
    monkeypatch.setattr(wait, "open_questions", lambda *a: [])
    monkeypatch.setattr(wait.action_guard, "blocks", lambda *a: False)
    monkeypatch.setattr(wait.question_reads, "wake_graph_run", lambda fid: True)
    monkeypatch.setattr(wait.run_reads, "settle_graph_run", lambda fid: None)
    monkeypatch.setattr(review_stage, "_after_work", lambda flow_id, run, answered=False: seen.append(
        (answered, fields.answer_rework_active(),
         fields.review_loop({"review_count": 2}, reviewer="reviewer", reworker="worker").get("answer_rework"))))
    wait._answered("flow", "asker-run")
    assert seen == [(True, True, True)]
    assert not fields.answer_rework_active()
    assert "answer_rework" not in fields.review_loop({"review_count": 2}, reviewer="reviewer", reworker="worker")
    with fields.answer_rework():                                 # a loop with no rework AI has no writer to send back
        assert "answer_rework" not in fields.review_loop({"review_count": 1}, reviewer="reviewer", reworker=None)


def test_rule_1_the_loop_request_starts_in_rework():
    from flowgate.flow.graph.run.execution import service as execution

    base = {"review_baseline_id": 3, "starts_with_rework": False, "baseline_revision_no": 2}
    assert execution._loop_baseline(base, {"answer_rework": True, "rework_provider_id": "worker"})[
        "starts_with_rework"] is True
    assert execution._loop_baseline(base, {"rework_provider_id": "worker"}) == base
    assert execution._loop_baseline(base, {"answer_rework": True, "rework_provider_id": None}) == base


GATE = {
    "review_count": 1, "reviewer_provider_id": "reviewer", "review_criteria": "document_type_default",
    "rework_provider_id": "worker", "rework_timeout_sec": 1800, "rework_message": "", "failure_restart_max_attempts": 0,
    "total_timeout_sec": 3600, "review_baseline_id": 10, "baseline_revision_no": 3, "starts_with_rework": True,
    "round_no": 1, "current_stage": "rework", "attempts_used": 0, "review_run_id": "loop-run",
    "doc": {"revision_no": 3, "doc_review_status": "pending_review"},
}


def test_rule_1_the_answer_rework_is_no_review_round():
    first = review.resolve_document_review_loop_gate({**GATE})
    assert first["current_stage"] == "rework"                    # the writer works first
    landed = review.resolve_document_review_loop_gate({**GATE, "last_hop_kind": "rework",
                                                       "last_hop_outcome": "succeeded",
                                                       "doc": {"revision_no": 4, "doc_review_status": "revised"}})
    assert landed["current_stage"] == "review"                   # review_count 1 still reviews: no round was used
    unchanged = review.resolve_document_review_loop_gate({**GATE, "last_hop_kind": "rework",
                                                          "last_hop_outcome": "succeeded"})
    assert unchanged["current_stage"] == "review"                # an answer rework that changed nothing: reviewed
    rejected = review.resolve_document_review_loop_gate({**GATE, "last_hop_kind": "rework",
                                                         "last_hop_outcome": "succeeded",
                                                         "doc": {"revision_no": 3, "doc_review_status": "rejected"}})
    assert rejected["current_stage"] == "rework"                 # a rejected-start loop: as before


# ── F32: a rework AI's question inside the review loop → the rework AI works again, then review ─────────────────

@pytest.mark.parametrize("wait_row, stage", [
    ({"asked_hop_kind": "rework", "resume_stage": "review", "hop_outcome": "succeeded"}, "rework"),
    ({"asked_hop_kind": "rework", "resume_stage": "review", "hop_outcome": None}, "rework"),
    ({"asked_hop_kind": "rework", "resume_stage": "review", "hop_outcome": "failed"}, "review"),
    ({"asked_hop_kind": "review", "resume_stage": "rework", "hop_outcome": "succeeded"}, "rework"),
    ({"asked_hop_kind": "review", "resume_stage": "review", "hop_outcome": "succeeded"}, "review"),
])
def test_f32_the_parked_loop_resumes_with_the_rework_ai(wait_row, stage):
    from flowgate.flow.card.settings.wait import question_loop

    assert question_loop.resume_stage(wait_row) == stage


# ── rule 4 / F42: no next card and no completion while a question is the AI's ──────────────────────────────────

@pytest.fixture
def flow_questions(monkeypatch):
    from flowgate.flow.card.settings.runtime import question_reads
    from flowgate.flow.graph.store import run_store

    state = {"items": [_item(asker_ai_run_id="air_a")], "runs": {"gn_a": ["air_a"], "gn_b": ["air_b"]}}
    monkeypatch.setattr(question_reads, "open_ai_questions", lambda fid: [dict(i) for i in state["items"]])
    monkeypatch.setattr(run_store, "ai_runs_of_node", lambda run_id, key: list(state["runs"].get(key, [])))
    return state


ROWS = [{"run_id": "run_1", "node_key": "gn_a", "status": "done"},
        {"run_id": "run_1", "node_key": "gn_b", "status": "open"}]


def test_rule_4_blocking_nodes_are_the_cards_whose_question_is_the_ai_s(flow_questions):
    assert turn.blocking_nodes("flow", "run_1", ROWS) == frozenset({"gn_a"})
    flow_questions["items"][0].update(responder_state="user_decision", responder_error_code="user_decision_required")
    assert turn.blocking_nodes("flow", "run_1", ROWS) == frozenset()   # rule 3: a person's may remain
    flow_questions["items"][0].update(responder_state="failed", responder_error_code="provider_failed")
    assert turn.blocking_nodes("flow", "run_1", ROWS) == frozenset({"gn_a"})   # rule 2: still the AI's


def test_f42_the_next_card_waits_for_its_predecessor_s_answer(flow_questions, monkeypatch):
    from flowgate.flow.graph.run.execution import settle
    from flowgate.flow.graph.run.execution import scheduling

    monkeypatch.setattr(settle.engine, "command_candidates", lambda revision, state: ["gn_c", "gn_d"])
    monkeypatch.setattr(scheduling, "confirmed_inputs_ready", lambda ctx, found, state: list(found))
    monkeypatch.setattr(settle.engine, "node_runs", lambda run_id: [dict(r) for r in ROWS])
    edges = [SimpleNamespace(source="gn_a", target="gn_c"), SimpleNamespace(source="gn_b", target="gn_d")]
    ctx = SimpleNamespace(run_id="run_1", flow_id="flow", revision=SimpleNamespace(live_edges=lambda: edges))
    assert settle._candidates(ctx, SimpleNamespace(pending=[])) == ["gn_d"]
    flow_questions["items"][0].update(answer_count=1)
    assert settle._candidates(ctx, SimpleNamespace(pending=[])) == ["gn_c", "gn_d"]


def test_rule_4_the_run_does_not_complete_with_a_question_the_ai_s(flow_questions, monkeypatch):
    from flowgate.flow.graph.run.execution import settle

    monkeypatch.setattr(settle, "_completion", lambda ctx, state: (True, None))
    ctx = SimpleNamespace(run_id="run_1", flow_id="flow", run={"status": "running"})
    assert settle.idle_reason(ctx, ROWS, SimpleNamespace(pending=[])) == settle.IDLE_NEEDS_INTERVENTION
    flow_questions["items"][0].update(responder_state="user_decision", responder_error_code="stopped_by_user")
    assert settle.idle_reason(ctx, ROWS, SimpleNamespace(pending=[])) == settle.IDLE_COMPLETED


# ── 4.3.2: 다음 단계 / 전체 실행 refused while an AI answers; Stop hands the question to a person ────────────────

@pytest.fixture
def run_service(monkeypatch):
    from flowgate.flow.graph.engine.run import service

    monkeypatch.setattr(service, "require_writable", lambda flow_id: None)
    monkeypatch.setattr(service, "_restore_check_once", lambda: None)
    return service


@pytest.mark.parametrize("status", ["paused", "idle"])
def test_q6_resume_is_refused_while_an_ai_answers(run_service, monkeypatch, status):
    from flowgate.flow.graph.engine.errors import GraphApiError

    run = {"run_id": "run_1", "group_id": "flow", "status": status}
    monkeypatch.setattr(run_service, "_guarded_run", lambda run_id, body_of, **kw: body_of(dict(run), []))
    monkeypatch.setattr(run_service, "qa_responding_nodes", lambda run_id, flow_id, *a, **kw: frozenset({"gn_1"}))
    with pytest.raises(GraphApiError) as refused:
        run_service.resume_run({"group_id": "flow", "project_id": "p"}, "run_1", None, "u", mode="full")
    assert refused.value.status == 409 and refused.value.code == run_service.QA_RESPONDING_CODE


def test_q7_stop_hands_the_ai_s_questions_to_a_person(run_service, monkeypatch):
    calls = []
    monkeypatch.setattr(run_service.run_store, "run_by_id", lambda run_id: {"run_id": run_id, "group_id": "flow",
                                                                           "status": "running"})
    monkeypatch.setattr(turn, "stop_ai_turns", lambda flow_id, user_id: calls.append(("handed", flow_id)) or [624])
    monkeypatch.setattr(run_service.run_state_ports, "stop",
                        lambda group, run_id, reason, user_id: calls.append(("stop", run_id)) or {"ok": True})
    run_service.stop_run({"group_id": "flow"}, "run_1", None, "u")
    assert calls == [("handed", "flow"), ("stop", "run_1")]


# F57-3 (Q-7): an idle run whose card's question an AI holds ("실행 중 · Q 답변 중" on the band) takes 일시정지 / 중지 too

def _idle_controls(run_service, monkeypatch, responding):
    calls = []
    run = {"run_id": "run_1", "group_id": "flow", "status": "idle", "idle_reason": "waiting_answer",
           "active_group_id": "flow"}
    monkeypatch.setattr(run_service, "_guarded_run", lambda run_id, body_of, **kw: body_of(dict(run), []))
    monkeypatch.setattr(run_service.run_store, "run_by_id", lambda run_id: dict(run))
    monkeypatch.setattr(run_service, "qa_responding_nodes",
                        lambda run_id, flow_id, *a, **kw: frozenset({"gn_1"}) if responding else frozenset())
    monkeypatch.setattr(run_service, "_hold_flow", lambda r: calls.append(("hold", r["run_id"])))
    monkeypatch.setattr(run_service.run_store, "set_run_status",
                        lambda run_id, expected, status, *a: calls.append(("status", expected, status)) or 1)
    monkeypatch.setattr(run_service, "load_context", lambda *a, **kw: "ctx")
    monkeypatch.setattr(run_service, "emit_run_status",
                        lambda ctx, before, after, cause, reason: calls.append(("event", before, after, cause)))
    monkeypatch.setattr(run_service, "run_payload", lambda run_id, with_nodes: {"run_id": run_id})
    monkeypatch.setattr(turn, "stop_ai_turns", lambda flow_id, user_id: calls.append(("handed", flow_id)) or [624])
    monkeypatch.setattr(run_service.run_state_ports, "stop",
                        lambda group, run_id, reason, user_id: calls.append(("stop", run_id)) or {"ok": True})
    return calls


def test_q7_an_idle_run_an_ai_answers_for_pauses(run_service, monkeypatch):
    calls = _idle_controls(run_service, monkeypatch, responding=True)
    out = run_service.pause_run({"group_id": "flow", "project_id": "p"}, "run_1", None, "u")
    assert out == {"run": {"run_id": "run_1"}}
    assert calls == [("hold", "run_1"), ("status", "idle", "paused"), ("event", "idle", "paused", "user_pause")]


def test_q7_an_idle_run_an_ai_answers_for_stops_its_answer_and_stays_idle(run_service, monkeypatch):
    calls = _idle_controls(run_service, monkeypatch, responding=True)
    out = run_service.stop_run({"group_id": "flow"}, "run_1", None, "u")
    assert calls == [("handed", "flow")]                      # the answering AI stops; nothing of the run to kill
    assert out["run"] == {"run_id": "run_1"} and out["unconfirmed_exec_ids"] == []


def test_q7_an_idle_run_nobody_answers_for_is_still_refused(run_service, monkeypatch):
    from flowgate.flow.graph.engine.errors import GraphApiError

    calls = _idle_controls(run_service, monkeypatch, responding=False)
    with pytest.raises(GraphApiError) as refused:
        run_service.pause_run({"group_id": "flow", "project_id": "p"}, "run_1", None, "u")
    assert refused.value.status == 409 and refused.value.code == "run_not_running"
    run_service.stop_run({"group_id": "flow"}, "run_1", None, "u")
    assert calls == [("stop", "run_1")]                       # the ordinary Stop path decides (409 there), no hand-off


def test_q7_stop_ai_turns_cancels_the_responder_and_marks_a_person_s_turn(monkeypatch):
    from flowgate.flow.card.settings.runtime import question_reads
    from flowgate.workspace.question.repository import question_items as db_items
    from flowgate.ai.invoke.engine import chain

    items = [_item(id=1, responder_state="dispatched", responder_run_id="resp", responder_attempts=1),
             _item(id=2),
             _item(id=3, responder_state="user_decision", responder_error_code="user_decision_required")]
    escalated, set_state, cancelled = [], [], []
    monkeypatch.setattr(question_reads, "open_ai_questions", lambda fid: items)
    monkeypatch.setattr(db_items, "escalate_responder",
                        lambda pk, run_id, code, msg: escalated.append((pk, run_id, code)) or True)
    monkeypatch.setattr(db_items, "set_responder_state",
                        lambda pk, state, code=None, msg=None, **kw: set_state.append((pk, state, code)) or True)
    monkeypatch.setattr(chain, "cancel_run", lambda run_id: cancelled.append(run_id) or {})
    assert turn.stop_ai_turns("flow", "u") == [1, 2]
    assert escalated == [(1, "resp", turn.STOPPED_BY_USER)]
    assert set_state == [(2, "user_decision", turn.STOPPED_BY_USER)]
    assert cancelled == ["resp"]


# ── API for the screen card (F57-3): card Q state and the run tab's Q-answer AIs ───────────────────────────────

def test_the_run_tab_lists_q_answer_ais_by_card_name(monkeypatch):
    from flowgate.flow.graph.engine.run import service
    from flowgate.flow.graph.store import run_store
    from flowgate.ai.invoke.engine import finalize
    from flowgate.flow.card.identity import document_cards

    asked = {"air_1": [_item(id=9, seq=4, responder_state="dispatched", responder_run_id="resp",
                             responder_requested_provider_id="reviewer", responder_attempts=1),
                       _item(id=10, seq=5, responder_state="user_decision")]}
    monkeypatch.setattr(run_store, "ai_runs_of_node", lambda run_id, key: ["air_1"])
    monkeypatch.setattr(finalize, "open_questions_raised_by_run", lambda fid, rid: [dict(i) for i in asked.get(rid, [])])
    monkeypatch.setattr(document_cards, "card_titles", lambda fid, keys: {"gn_1": "작업 B"})
    listed = service.qa_responders("run_1", "flow", ["gn_1"])
    assert listed == [{"label": "작업 B · Q 답변", "node_key": "gn_1", "card_name": "작업 B", "item_id": 9, "seq": 4,
                       "doc_id": "flowgate.v02gui.0029.0001-T", "responder_run_id": "resp", "provider_id": "reviewer",
                       "state": "answering"}]
    assert service.qa_responders("run_1", "flow", []) == []


# ── rule 4: a failed question read holds the next card and the run's end (never "nothing blocks") ─────────────────

def test_rule_4_an_unread_question_state_opens_nothing_and_never_completes(monkeypatch):
    from flowgate.flow.card.settings.runtime import question_reads
    from flowgate.flow.graph.run.execution import settle
    from flowgate.flow.graph.run.execution import scheduling

    def broken(fid):
        raise RuntimeError("db down")

    monkeypatch.setattr(question_reads, "open_ai_questions", broken)
    monkeypatch.setattr(settle.engine, "command_candidates", lambda revision, state: ["gn_c", "gn_d"])
    monkeypatch.setattr(scheduling, "confirmed_inputs_ready", lambda ctx, found, state: list(found))
    monkeypatch.setattr(settle.engine, "node_runs", lambda run_id: [dict(r) for r in ROWS])
    monkeypatch.setattr(settle, "_completion", lambda ctx, state: (True, None))
    edges = [SimpleNamespace(source="gn_a", target="gn_c"), SimpleNamespace(source="gn_b", target="gn_d")]
    ctx = SimpleNamespace(run_id="run_1", flow_id="flow", revision=SimpleNamespace(live_edges=lambda: edges),
                          run={"status": "running"})
    assert settle.question_blocked(ctx, ROWS) is settle.QUESTIONS_UNREAD and settle.QUESTIONS_UNREAD
    assert settle._candidates(ctx, SimpleNamespace(pending=[])) == []          # no next card opened unread
    assert settle._qa_held_past(ctx, ROWS) is True                              # a running run keeps working
    assert settle.idle_reason(ctx, ROWS, SimpleNamespace(pending=[])) == settle.IDLE_ERROR    # never completed
    idle = SimpleNamespace(run_id="run_1", flow_id="flow", run={"status": "idle", "idle_reason": "needs_intervention"})
    assert settle.idle_reason(idle, ROWS, SimpleNamespace(pending=[])) == "needs_intervention"  # kept as judged
    # the read recovers: the same settlement opens the cards and completes
    monkeypatch.setattr(question_reads, "open_ai_questions", lambda fid: [])
    assert settle._candidates(ctx, SimpleNamespace(pending=[])) == ["gn_c", "gn_d"]
    assert settle.idle_reason(ctx, ROWS, SimpleNamespace(pending=[])) == settle.IDLE_COMPLETED


# ── rule 1 / Q-1 on a card with no review: the writer reworks with the answers, then the card approves ────────────

def test_q1_the_answer_rework_loop_has_one_rework_hop_and_no_review_round():
    from flowgate.flow.card.settings import fields

    loop = fields.answer_rework_loop({"review_count": 0}, reworker="worker", reviewer=None)
    assert loop["answer_rework"] is True and loop[fields.ANSWER_REWORK_ONLY_KEY] is True
    assert loop["rework_provider_id"] == "worker" and loop["reviewer_provider_id"] == "worker"
    assert loop["review_count"] == 1                             # the loop row's CHECK; no review hop runs
    assert not fields.answer_rework_active()
    gate = {**GATE, "answer_rework_only": True}
    assert review.resolve_document_review_loop_gate({**gate})["current_stage"] == "rework"    # the writer first
    for doc in ({"revision_no": 4, "doc_review_status": "revised"}, {"revision_no": 3, "doc_review_status": "pending_review"}):
        done = review.resolve_document_review_loop_gate({**gate, "last_hop_kind": "rework",
                                                         "last_hop_outcome": "succeeded", "doc": doc})
        assert (done["current_stage"], done["stop_reason"]) == ("stopped", "review_passed")
        assert done["stop_detail"] == review.ANSWER_REWORK_DONE_DETAIL and done["round_no"] == 1
    failed = review.resolve_document_review_loop_gate({**gate, "last_hop_kind": "rework", "last_hop_outcome": "failed",
                                                       "failure_restart_max_attempts": 1, "attempts_used": 1})
    assert failed["current_stage"] == "rework"                   # a failed rework is retried, never approved


def test_q1_an_unchanged_answer_rework_is_progress_but_a_rejected_rework_still_needs_a_revision():
    bundle = {"last_hop_kind": "rework", "starts_with_rework": True, "baseline_revision_no": 3, "round_no": 1,
              "review_run_id": "loop-run"}
    assert review.check_expected_progress(bundle, {"revision_no": 3, "doc_review_status": "pending_review"}, [])
    assert not review.check_expected_progress(bundle, {"revision_no": 3, "doc_review_status": "rejected"}, [])
    assert review.check_expected_progress(bundle, {"revision_no": 4, "doc_review_status": "revised"}, [])


def test_q1_the_loop_request_tells_its_gate_it_is_an_answer_rework(monkeypatch):
    import json as _json
    from flowgate.flow.graph.run.execution import service as execution

    rows = {"e1": {"request_json": _json.dumps({"type": "loop", "loop": {"answer_rework_only": True}})},
            "e2": {"request_json": _json.dumps({"type": "loop", "loop": {"answer_rework": True}})},
            "e3": {"request_json": "not json"}}
    monkeypatch.setattr(execution.ledger, "get", lambda exec_id: rows.get(exec_id))
    assert execution.answer_rework_only("e1") is True
    assert [execution.answer_rework_only(e) for e in ("e2", "e3", "missing", None)] == [False] * 4
    assert execution._ACTIONS["answer_rework_only"] is execution.answer_rework_only


@pytest.fixture
def no_review(monkeypatch):
    """A result assignment with no review (``no_review``) of an AI writer, and the loop its answer rework runs as."""
    from flowgate.flow.card.settings import fields
    from flowgate.flow.card.settings.review import assigned
    from flowgate.flow.card.settings.stages import assignment as sa

    a = {"attempt_id": "att_1", "stage": sa.RESULT_REVIEW, "seq": 1, "run_id": "run_1", "node_key": "gn_1",
         "actor": sa.NO_REVIEW, "author": sa.AI, "author_provider_id": "worker", "stage_state": sa.ACTIVE}
    state = {"loop": None, "requested": [], "approved": [], "claimed": [], "recorded": []}
    monkeypatch.setattr(assigned.store, "read", lambda *k: dict(a))
    monkeypatch.setattr(assigned.run_reads, "node_run", lambda run_id, key: {"result_doc_id": "doc_r"})
    monkeypatch.setattr(assigned, "review_target", lambda a, row: "doc_r")
    monkeypatch.setattr(assigned, "_doc", lambda doc_id: {"doc_id": doc_id, "revision_no": 2} if doc_id else None)
    monkeypatch.setattr(assigned.run_steps, "loop_of_assignment", lambda *k: state["loop"])
    monkeypatch.setattr(assigned, "auto_approve", lambda flow_id, a, mode, jobs: state["approved"].append(a["seq"]))
    monkeypatch.setattr(assigned, "_claim", lambda flow_id, a, verdict, **kw: state["claimed"].append(verdict) or True)
    monkeypatch.setattr(assigned, "record_once", lambda *args, **kw: state["recorded"].append(args[5]))

    def request(flow_id, a, mode):
        state["requested"].append((mode, fields.answer_rework_active()))
        state["loop"] = {"current_stage": "rework", "stop_reason": None}    # the loop now runs as this assignment's
        return True

    monkeypatch.setattr(assigned, "_request_answer_rework", request)
    return assigned, a, state


def test_q1_no_review_card_reworks_with_the_answers_then_approves(no_review):
    """작업 → Q → 답변 → 같은 작업 AI 재작업 → 승인, through ``drive_review_assignment``: the answered step requests the
    writer's rework instead of approving, a look while it works approves nothing, and the loop's end approves."""
    from flowgate.flow.card.settings import fields

    assigned, a, state = no_review
    with fields.answer_rework():                                # ``question_wait._answered`` -> ``_after_work``
        assigned.drive_review_assignment("flow", a, assigned.HELD, [])
    assert state["requested"] == [(assigned.HELD, True)] and state["approved"] == []
    assigned.drive_review_assignment("flow", a, assigned.AUTO, [])          # a reconcile while the writer reworks
    assert state["approved"] == [] and len(state["requested"]) == 1
    state["loop"] = {"current_stage": "stopped", "stop_reason": "review_passed",
                     "stop_detail": review.ANSWER_REWORK_DONE_DETAIL}
    assigned.drive_review_assignment("flow", a, assigned.AUTO, [])          # ``after_loop_end`` of that loop
    assert state["approved"] == [1] and state["claimed"] == []


def test_q1_no_review_card_without_answers_approves_at_once_and_a_failed_rework_is_not_approved(no_review):
    from flowgate.flow.card.settings import fields

    assigned, a, state = no_review
    assigned.drive_review_assignment("flow", a, assigned.AUTO, [])          # no answered questions: as before
    assert state["approved"] == [1] and state["requested"] == []
    state["approved"].clear()
    state["loop"] = {"current_stage": "stopped", "stop_reason": "retry_exhausted"}
    with fields.answer_rework():
        assigned.drive_review_assignment("flow", a, assigned.HELD, [])
    assert state["approved"] == [] and state["claimed"] == ["not_passed:retry_exhausted"]
    assert state["recorded"] == ["review_not_passed:retry_exhausted"]


def test_q1_legacy_approve_card_starts_the_rework_loop_when_answered(monkeypatch):
    from flowgate.flow.card.settings import fields
    from flowgate.flow.card.settings.review import stage as review_stage

    started, approved = [], []
    monkeypatch.setattr(review_stage.run_reads, "node_of_ai_run", lambda fid, rid: (NODE, "doc_r"))
    monkeypatch.setattr(review_stage.run_reads, "attempt_of_ai_run", lambda run: None)
    monkeypatch.setattr(review_stage.run_reads, "active_run_id", lambda fid: "run_1")
    monkeypatch.setattr(review_stage.run_reads, "active_attempt_id", lambda run_id, key: None)
    monkeypatch.setattr(review_stage.question_wait, "hold", lambda *a, **kw: False)
    monkeypatch.setattr(review_stage.action_guard, "blocks", lambda *a: False)
    monkeypatch.setattr(review_stage.repository, "values", lambda fid, key: {"review_count": 0, "run_ai": "worker"})
    monkeypatch.setattr(fields, "after_result", lambda kind, stored: fields.APPROVE)   # a card with no review
    monkeypatch.setattr(review_stage, "_answered_result_hold", lambda *a: "hold")
    monkeypatch.setattr(review_stage, "_start_result_review",
                        lambda *a, **kw: started.append((kw.get("rework_only"), kw.get("hold"))))
    monkeypatch.setattr(review_stage.auto_approval, "approve", lambda *a, **kw: approved.append(a[1]))
    monkeypatch.setattr(review_stage, "_step_hold", lambda *a: _Owned())
    run = {**RUN, "end_reason": "exited", "stop_code": None}
    with fields.answer_rework():
        review_stage._after_work("flow", run, answered=True)
    assert started == [(True, "hold")] and approved == []
    review_stage._after_work("flow", run, answered=False)                   # no answers: approved at once
    assert approved == ["doc_r"]


class _Owned:
    def __enter__(self):
        return True

    def __exit__(self, *exc):
        return False


# ── 4.2-3 replays, chained: Q624 failure → retry → answer → the card goes on; F42 answer → next card ────────────────

def test_q624_chain_failure_retry_answer_then_the_writer_reworks(routing, monkeypatch):
    """v02gui 0028/0029 Q624 end to end inside the question wait (doubles for the AI starts and the Graph): the failed
    responder's end dispatches another AI, its answer ends the wait, and the card's step goes on as rule 1 says (the
    writer's rework, ``_after_work`` inside ``fields.answer_rework``) with the run judged again."""
    from flowgate.flow.card.settings import fields
    from flowgate.flow.card.settings.review import stage as review_stage

    _, _, calls, failed = routing
    item = _item(responder_state="failed", responder_error_code="provider_failed", responder_attempts=1,
                 responder_requested_provider_id="reviewer")
    after_work, settled, woken = [], [], []
    monkeypatch.setattr(wait.question_reads, "askers_answered_by", lambda run_id: {"asker-run"})
    monkeypatch.setattr(wait.run_reads, "ai_run_record", lambda rid: {**RUN, "group_id": "flow"})
    monkeypatch.setattr(wait, "_waiting", lambda *a: ("work", NODE, None))
    monkeypatch.setattr(wait, "open_questions", lambda *a: [] if item["answer_count"] else [item])
    monkeypatch.setattr(wait.run_reads, "active_run_id", lambda fid: "graph-run")
    monkeypatch.setattr(wait.question_reads, "open_ai_questions", lambda fid: [] if item["answer_count"] else [item])
    monkeypatch.setattr(wait.run_reads, "settle_graph_run", lambda fid: settled.append(fid))
    monkeypatch.setattr(wait.action_guard, "blocks", lambda *a: False)
    monkeypatch.setattr(wait.question_reads, "wake_graph_run", lambda fid: woken.append(fid) or True)
    monkeypatch.setattr(review_stage, "_after_work",
                        lambda flow_id, run, answered=False: after_work.append((answered, fields.answer_rework_active())))

    def start(*a, **kw):
        calls.append((a, kw))
        item.update(responder_state="dispatched", responder_run_id="answer-run-2", responder_attempts=2)
        return {"run_id": "answer-run-2"}

    monkeypatch.setattr(wait.question_reads, "ask_responder", start)
    wait.follow({"run_id": "answer-run", "group_id": "flow"})               # 1. the failed responder ended
    assert len(calls) == 1 and calls[0][0][3] == "third" and failed == [] and after_work == []
    item.update(answer_count=1, responder_state="answered")                  # 2. the other AI answered
    wait.follow({"run_id": "answer-run-2", "group_id": "flow"})
    assert after_work == [(True, True)] and woken == ["flow"]               # 3. the writer reworks, the run goes on
    assert settled and len(calls) == 1


def test_f42_chain_the_answer_opens_the_next_card_and_lets_the_run_end(flow_questions, monkeypatch):
    from flowgate.flow.graph.run.execution import settle
    from flowgate.flow.graph.run.execution import scheduling

    monkeypatch.setattr(settle.engine, "command_candidates", lambda revision, state: ["gn_c"])
    monkeypatch.setattr(scheduling, "confirmed_inputs_ready", lambda ctx, found, state: list(found))
    monkeypatch.setattr(settle.engine, "node_runs", lambda run_id: [dict(r) for r in ROWS])
    monkeypatch.setattr(settle, "_completion", lambda ctx, state: (True, None))
    edges = [SimpleNamespace(source="gn_a", target="gn_c")]
    ctx = SimpleNamespace(run_id="run_1", flow_id="flow", revision=SimpleNamespace(live_edges=lambda: edges),
                          run={"status": "running"})
    state = SimpleNamespace(pending=[])
    flow_questions["items"][0].update(responder_state="failed", responder_error_code="provider_failed",
                                      responder_attempts=turn.RESPONDER_ATTEMPTS_MAX)
    assert settle._candidates(ctx, state) == []                              # spent retries: still blocks
    assert settle.idle_reason(ctx, ROWS, state) == settle.IDLE_NEEDS_INTERVENTION
    flow_questions["items"][0].update(answer_count=1)                        # the interval retry answered it
    assert settle._candidates(ctx, state) == ["gn_c"]
    assert settle.idle_reason(ctx, ROWS, state) == settle.IDLE_COMPLETED


# ── rejection 2 (rej_01M8T54B3DGXBAZT): Q-1 the AI that asked reworks / Q-2·Q-4 the interval timer goes on / Q-3 ───

class _FakeTimer:
    started: list = []

    def __init__(self, delay, fn, args=()):
        self.delay, self.fn, self.args, self.daemon = delay, fn, args, False
        _FakeTimer.started.append(self)

    def start(self):
        pass

    def cancel(self):
        pass


@pytest.fixture
def timers(monkeypatch):
    _FakeTimer.started = []
    monkeypatch.setattr(turn.threading, "Timer", _FakeTimer)
    return _FakeTimer.started


def _spent(**kw):
    return _item(responder_state="failed", responder_error_code="provider_failed",
                 responder_attempts=turn.RESPONDER_ATTEMPTS_MAX, **kw)


def test_q2_an_overdue_spent_question_nothing_put_out_still_gets_its_timer(monkeypatch, timers):
    """Already past its interval (``retry_due``, not ``retry_waiting``) but not dispatched — the Flow's AI was busy —
    it is still the AI's and gets a timer (``RETRY_RECHECK_SEC``) through the same scheduling the events use."""
    clock = {"now": 1000.0}
    monkeypatch.setattr(turn.time, "monotonic", lambda: clock["now"])
    overdue = _spent()
    assert turn.retry_waiting(overdue)                          # its interval starts
    clock["now"] += turn.RETRY_BACKOFF_SEC + 5
    assert turn.retry_due(overdue) and not turn.retry_waiting(overdue) and turn.interval_phase(overdue)
    wait._schedule_retries("flow", [overdue, _item(id=1)])      # an unspent item gets none
    assert [t.delay for t in timers] == [turn.RETRY_RECHECK_SEC] and set(turn._timers) == {624}


def test_q2_the_interval_timer_goes_on_until_the_question_is_put_out(monkeypatch, timers):
    """The timer's reconcile put nothing out (the Flow busy), then the question read failed: each time a next timer;
    once a responder took it (dispatched) no timer is left, and an answered one leaves none either."""
    clock = {"now": 1000.0}
    monkeypatch.setattr(turn.time, "monotonic", lambda: clock["now"])
    item = _spent()
    reads = {"value": [item]}
    fired = []

    def read(flow_id):
        if isinstance(reads["value"], Exception):
            raise reads["value"]
        return [dict(i) for i in reads["value"]]

    monkeypatch.setattr(wait.question_reads, "open_ai_questions", read)
    monkeypatch.setattr(wait, "reconcile", lambda flow_id: fired.append(flow_id))   # busy: it dispatches nothing
    assert turn.schedule_retry("flow", item) is True
    clock["now"] += turn.RETRY_BACKOFF_SEC + 1
    timers[-1].fn(*timers[-1].args)                             # 1. fired, nothing put out
    assert fired == ["flow"] and len(timers) == 2 and timers[-1].delay == turn.RETRY_RECHECK_SEC
    assert set(turn._timers) == {624} and turn.turn(item) == "ai"
    reads["value"] = RuntimeError("db down")
    timers[-1].fn(*timers[-1].args)                             # 2. the re-check read failed: unknown, kept
    assert len(timers) == 3 and timers[-1].delay == turn.RETRY_RECHECK_SEC and set(turn._timers) == {624}
    reads["value"] = [dict(item, responder_state="dispatched", responder_run_id="answer-run-3")]
    timers[-1].fn(*timers[-1].args)                             # 3. a responder took it: the timer ends
    assert len(timers) == 3 and turn._timers == {} and fired == ["flow"] * 3
    turn.schedule_retry("flow", item)
    reads["value"] = []                                         # answered
    timers[-1].fn(*timers[-1].args)
    assert turn._timers == {}


def test_q2_a_retried_responder_that_failed_again_gets_its_next_interval(monkeypatch, timers):
    clock = {"now": 1000.0}
    monkeypatch.setattr(turn.time, "monotonic", lambda: clock["now"])
    item = _spent()
    monkeypatch.setattr(wait, "reconcile", lambda flow_id: turn.note_retry(item))      # the try went out ...
    monkeypatch.setattr(wait.question_reads, "open_ai_questions", lambda fid: [dict(item)])  # ... and failed again
    turn.schedule_retry("flow", item)
    clock["now"] += turn.RETRY_BACKOFF_SEC + 1
    timers[-1].fn(*timers[-1].args)
    assert len(timers) == 2 and turn.RETRY_BACKOFF_SEC <= timers[-1].delay <= turn.RETRY_BACKOFF_SEC + 1


def _legacy_after_work(monkeypatch, step):
    """``review_stage._after_work`` of the legacy path up to the loop request: the card set up with ``card-ai`` (its
    ``run_ai`` and assignee) while the run that asked actually ran on ``fallback-ai``."""
    from flowgate.flow.card.settings import fields
    from flowgate.flow.card.settings.review import stage as review_stage

    loops = []
    node = dict(NODE, assignee_provider_id="card-ai")
    monkeypatch.setattr(review_stage.run_reads, "node_of_ai_run", lambda fid, rid: (node, "doc_r"))
    monkeypatch.setattr(review_stage.run_reads, "attempt_of_ai_run", lambda run: None)
    monkeypatch.setattr(review_stage.run_reads, "active_run_id", lambda fid: "run_1")
    monkeypatch.setattr(review_stage.run_reads, "active_attempt_id", lambda run_id, key: None)
    monkeypatch.setattr(review_stage.run_reads, "project_of", lambda fid: "p")
    monkeypatch.setattr(review_stage.run_reads, "attempt_owns", lambda *a: True)
    monkeypatch.setattr(review_stage.question_wait, "hold", lambda *a, **kw: False)
    monkeypatch.setattr(review_stage.action_guard, "blocks", lambda *a: False)
    monkeypatch.setattr(review_stage.repository, "values",
                        lambda fid, key: {"review_count": 1 if step == fields.REVIEW else 0, "run_ai": "card-ai",
                                          "review_ai": "reviewer"})
    monkeypatch.setattr(fields, "after_result", lambda kind, stored: step)
    monkeypatch.setattr(review_stage, "_answered_result_hold", lambda *a: _Owned())
    monkeypatch.setattr(review_stage.auto_approval, "start_review_loop",
                        lambda project_id, flow_id, doc_id, issuer, loop, note, key, attempt_id=None:
                        loops.append(dict(loop)) or "exec_1")
    monkeypatch.setattr(review_stage.auto_approval, "approve", lambda *a, **kw: loops.append("approved"))
    monkeypatch.setattr(review_stage, "_step_hold", lambda *a: _Owned())
    return review_stage, {**RUN, "provider_id": "fallback-ai", "end_reason": "exited", "stop_code": None}, loops


@pytest.mark.parametrize("step", ["review", "approve"])
def test_q1_legacy_the_ai_that_asked_reworks_even_when_the_card_names_another(monkeypatch, step):
    """Rejection 2 / Q-1: after answers the legacy path's rework AI is the provider the asking run actually ran on
    (a fallback AI, or the card's AI before its assignment changed), for a review card and an immediate-approval card
    alike — never the card's current ``run_ai`` / assignee. Without answers the card's set-up decides, as before."""
    from flowgate.flow.card.settings import fields

    review_stage, run, loops = _legacy_after_work(monkeypatch, step)
    with fields.answer_rework():
        review_stage._after_work("flow", run, answered=True)
    [loop] = loops
    assert loop["rework_provider_id"] == "fallback-ai"
    assert loop.get(fields.ANSWER_REWORK_KEY) is True
    if step == "approve":
        assert loop.get(fields.ANSWER_REWORK_ONLY_KEY) is True      # the one-hop answer rework, then the approval
    loops.clear()
    review_stage._after_work("flow", run, answered=False)          # no answers: as before
    assert loops == (["approved"] if step == "approve" else [loops[0]])
    if step == "review":
        assert loops[0]["rework_provider_id"] == "card-ai"


def test_q1_assigned_the_answer_rework_goes_to_the_writer_not_the_card_s_set_up(monkeypatch):
    """The assigned path (``no_review``): the rework AI is the writer the records prove (``author_provider_id``, the
    token of the run that wrote and asked), not the card's ``run_ai`` / assignee changed since."""
    from flowgate.flow.card.settings import fields
    from flowgate.flow.card.settings.review import assigned
    from flowgate.flow.card.settings.stages import assignment as sa
    from flowgate.flow.graph.run.execution import service as execution

    a = {"attempt_id": "att_1", "stage": sa.RESULT_REVIEW, "seq": 1, "run_id": "run_1", "node_key": "gn_1",
         "actor": sa.NO_REVIEW, "author": sa.AI, "author_provider_id": "fallback-ai", "stage_state": sa.ACTIVE}
    requested, started = [], []
    monkeypatch.setattr(assigned, "_context", lambda fid, run_id, key: ({"run_id": run_id},
                                                                         {"node_key": key, "assignee_provider_id": "card-ai"}))
    monkeypatch.setattr(assigned.run_reads, "node_run", lambda run_id, key: {"result_doc_id": "doc_r"})
    monkeypatch.setattr(assigned, "review_target", lambda a, row: "doc_r")
    monkeypatch.setattr(assigned, "_doc", lambda doc_id: {"doc_id": doc_id, "revision_no": 2} if doc_id else None)
    monkeypatch.setattr(assigned.repository, "values", lambda fid, key: {"review_count": 0, "run_ai": "card-ai"})
    monkeypatch.setattr(assigned.run_reads, "project_of", lambda fid: "p")
    monkeypatch.setattr(assigned.auto_approval, "default_reviewer", lambda project_id: "reviewer")
    monkeypatch.setattr(assigned.auto_approval, "submit_for_card_review", lambda *a, **kw: None)
    monkeypatch.setattr(assigned.auto_approval, "last_rejection", lambda doc_id: None)
    monkeypatch.setattr(assigned.run_reads, "run_issuer", lambda row: "owner")
    monkeypatch.setattr(assigned, "hold_of", lambda *a: _Owned())
    monkeypatch.setattr(assigned.flow_access, "with_flow_guard", lambda fid, fn: fn())
    monkeypatch.setattr(assigned.run_steps, "isolated", lambda fn, name: fn())
    monkeypatch.setattr(execution, "request_loop_locked",
                        lambda project_id, flow_id, doc_id, issuer, loop, note, key, **kw: requested.append(dict(loop))
                        or "exec_1")
    monkeypatch.setattr(assigned, "_start_loop", lambda *args: started.append(args[-1]))
    with fields.answer_rework():
        assert assigned._request_answer_rework("flow", a, assigned.HELD) is True
    assert [loop["rework_provider_id"] for loop in requested] == ["fallback-ai"] and started == ["exec_1"]


@pytest.fixture
def escalate_route(monkeypatch):
    """The escalate route itself; the token, the document's project and the encoding gate are stand-ins, and the
    hand-off it makes is recorded (no item row is written by a refused request)."""
    from flowgate.workspace.question import tapi_routes as routes

    calls = []
    monkeypatch.setattr(routes, "_resolve_writer", lambda request, doc_id: ("u1", "ai", "responder-run"))
    monkeypatch.setattr(routes, "_doc_project_or_403", lambda *a, **kw: "p")
    monkeypatch.setattr(routes, "_encoding_gate", lambda request, texts, fields: (None, dict(texts)))
    monkeypatch.setattr(routes.q_service, "escalate_to_user",
                        lambda doc_id, item_id, reason, **kw: calls.append((reason, kw.get("policy_item")))
                        or {"state": "user_decision"})
    return routes, calls


@pytest.mark.parametrize("policy_item", [None, "", "   ", "\n\t"])
def test_q3_a_hand_off_without_its_policy_item_is_refused_and_changes_nothing(escalate_route, policy_item):
    import json

    routes, calls = escalate_route
    body = routes.EscalateRequest(reason="운영 데이터를 지워야 하는지 사용자가 정해야 합니다", policy_item=policy_item)
    response = routes.post_escalate_to_user("doc", 7, body, SimpleNamespace(headers={}, state=SimpleNamespace()))
    assert response.status_code == 422
    assert json.loads(response.body)["error"] == {"code": "policy_item_required", "field": "policy_item"}
    assert calls == []                                          # the item is never touched: still the AI's turn


def test_q3_a_hand_off_naming_its_policy_item_is_stored_with_it(escalate_route):
    routes, calls = escalate_route
    body = routes.EscalateRequest(reason="삭제 범위를 사용자가 정해야 합니다",
                                  policy_item="  운영 데이터를 삭제하거나   별도로 조작해야 하면 사전에 상담한다 ")
    response = routes.post_escalate_to_user("doc", 7, body, SimpleNamespace(headers={}, state=SimpleNamespace()))
    assert response.status_code == 200
    assert calls == [("삭제 범위를 사용자가 정해야 합니다", "운영 데이터를 삭제하거나 별도로 조작해야 하면 사전에 상담한다")]
