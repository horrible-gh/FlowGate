"""F57 ⓪ (0057 0001-R 4.2-3, 7장 완료 기준 9) — the Q624 and F42 paths replayed on the real Graph engine: the card's
question no longer stops the card, and the run goes on to the next card and to its end.

On the real SQLite DB, routes, Graph engine, execution ledger, run-end port, question wait, settle and run read of
``test_fg_question_pending_0111`` (its fixtures; an AI card whose instruction AI wrote the instruction and asked). The
stand-ins are those of that harness — the AI starts (a recorder), the asking run's finalized row, the questions it asked
and the responder's start — plus the Flow-wide question read (``question_reads.open_ai_questions``, the same items),
the widened candidate list of a retry (two AIs) and the interval timer (a recorded ``threading.Timer`` and clock):

- Q624 (v02gui 0028/0029, ``responder_state=failed``): the responder fails on the AI side -> its end puts the question
  to another AI at once (no person's turn) -> that AI answers -> the card's step goes on (its instruction approved,
  its result stage requested on the ledger, the run running) -> its result is approved and the run completes;
- F42 (a question that stayed unanswered stopped the next card): every fast retry failed -> the question stays the
  AI's, nothing goes to a person, the next card stays closed and the run does not complete -> the interval timer
  alone puts it to another AI -> the answer lets the card finish and the next card open.
"""
from __future__ import annotations

import pytest

from test_fg_card_approval_0056 import _current
from test_fg_card_settings import AI, FA, _h, _sql, _start, edge, node, put_draft  # noqa: F401
from test_fg_card_settings_review import WORK_RUN, _admin_and_reviewer, _executions_ended, _result, _review_status, \
    _run_ended, _start_ai
from test_fg_question_pending_0111 import (  # noqa: F401 — fixtures used by name
    INSTRUCTION_RUN, QUESTION, RESPONDER_RUN, _ai_run_finished, _answer, _asked_instruction, _ended, _executions, _row,
    card_outputs_port, db_path, decided, env, legacy_cards, questions,
)
from flowgate.flow.card.settings.wait import question_turn as turn

pytestmark = pytest.mark.usefixtures("legacy_cards")

ITEM = QUESTION["id"]
OTHER_AI = "aip_other"


@pytest.fixture(autouse=True)
def document_write_port_0138(monkeypatch):
    """As ``test_fg_command_result_qa_0143``: this older harness seeds documents before any app lifespan registers the
    document write gate — the real gate is registered and the harness's fixture writes bypass it."""
    import test_fg_card_settings_review as review_harness
    import test_fg_question_pending_0111 as pending_harness
    from flowgate.flow.card.document_edit.rules import write_gate
    from flowgate.workspace.document.repository import documents
    from flowgate.flow.graph.ports import card_document_ports

    monkeypatch.setitem(card_document_ports._handlers, card_document_ports.DOCUMENT_WRITE_GATE, write_gate.dispatch)
    real_update = documents.update

    def seed_update(doc_id, updates):
        if set(updates) <= {"file_path", "doc_review_status"} and updates.get("file_path") == f"docs/{doc_id}.md":
            return documents._update_document(doc_id, updates)
        return real_update(doc_id, updates)

    def seeded(function):
        def call(*args, **kwargs):
            with monkeypatch.context() as m:
                m.setattr(documents, "update", seed_update)
                return function(*args, **kwargs)
        return call

    written = seeded(review_harness._write_written)
    monkeypatch.setattr(review_harness, "_write_written", written)
    monkeypatch.setattr(pending_harness, "_write_written", written)
    global _write_written, _result_doc
    _write_written = written
    _result_doc = seeded(_result)


@pytest.fixture(autouse=True)
def _fresh_turns():
    turn._retries.clear()
    turn._backoff.clear()
    yield
    for timer in list(turn._timers.values()):
        timer.cancel()
    turn._timers.clear()
    turn._retries.clear()
    turn._backoff.clear()


class _Timer:
    def __init__(self, delay, fn, args=()):
        self.delay, self.fn, self.args, self.daemon = delay, fn, args, False

    def start(self):
        _Timer.started.append(self)

    def cancel(self):
        pass


@pytest.fixture
def replay(monkeypatch, questions):
    """The stand-ins above. ``handed``: questions marked a person's by the dispatch (none expected)."""
    from flowgate.flow.card.settings.runtime import question_reads
    from flowgate.ai.invoke.engine import review as v01_review

    state = {"handed": [], "clock": {"now": 5000.0}, "timers": []}
    _Timer.started = state["timers"]
    monkeypatch.setattr(turn.threading, "Timer", _Timer)
    monkeypatch.setattr(turn.time, "monotonic", lambda: state["clock"]["now"])
    monkeypatch.setattr(question_reads, "open_ai_questions", lambda flow_id: [
        dict(item, asker_ai_run_id=run_id) for run_id, items in questions["asked"].items() for item in items])
    monkeypatch.setattr(v01_review, "question_responder_candidates",
                        lambda project_id, asker, picks: [("aip_review", "card_review_ai"), (OTHER_AI, "default")])
    monkeypatch.setattr(question_reads, "mark_question_responder_failed",
                        lambda item_id, issued_to, reason: state["handed"].append((item_id, reason)))

    def ask(doc_id, item_id, issued_to, provider, source, **kw):
        questions["responders"].append((item_id, provider))
        for items in questions["asked"].values():
            for item in items:
                if item["id"] == item_id:          # the claim: dispatched to that AI
                    item.update(responder_state="dispatched", responder_run_id=RESPONDER_RUN,
                                responder_requested_provider_id=provider,
                                responder_attempts=int(item.get("responder_attempts") or 0) + 1)
        return {"run_id": RESPONDER_RUN}

    monkeypatch.setattr(question_reads, "ask_responder", ask)
    return state


def _responder_failed(questions, attempts):
    """The dispatched responder failed on the AI side (``provider_failed``) and its run ended (``follow``)."""
    from flowgate.flow.card.settings.wait import question as question_wait

    item = questions["asked"][INSTRUCTION_RUN][0]
    item.update(responder_state="failed", responder_error_code="provider_failed", responder_attempts=attempts)
    questions["answered_by"][RESPONDER_RUN] = {INSTRUCTION_RUN}
    question_wait.follow({"run_id": RESPONDER_RUN, "group_id": FA})
    questions["answered_by"].pop(RESPONDER_RUN, None)
    return item


def _result_written_and_ended(env, monkeypatch, job):
    """The card's result writer writes its report (the inbox's Graph contact and token consume) and ends on its own."""
    from flowgate.flow.graph.http import v01_contact
    from flowgate.account.identity.tokens import service as token_service

    _heads, token = _start_ai(monkeypatch, job, WORK_RUN)
    result = _result_doc(81, "TR")
    v01_contact.after_inbox_registered(FA, result, "TR", token)
    token_service.consume(token, "flowgate", result)
    _executions_ended()
    _run_ended(WORK_RUN)
    return result


def _node_status(env, key):
    rows = _sql(env["db"], "SELECT status FROM graph_node_runs WHERE node_key = ?", (key,))
    return rows[0]["status"] if rows else None


def test_q624_replay_a_failed_responder_goes_to_another_ai_and_the_run_goes_on_to_its_end(env, decided, monkeypatch,
                                                                                         questions, replay):
    key, line_doc, _exec = _asked_instruction(env, monkeypatch, questions, stop_code=None,
                                              body="## 작업\n\n지시 AI가 쓴 지시서\n")
    assert questions["responders"] == [(ITEM, "aip_review")]                # the card's responder first

    item = _responder_failed(questions, attempts=1)                         # 1. Q624: responder_state=failed
    assert questions["responders"][-1] == (ITEM, OTHER_AI)                  # another AI at once
    assert replay["handed"] == [] and turn.turn(item) == "ai" and turn.handoff(item) == {}
    run = _current(env)
    assert run["idle_reason"] != "completed" and _row(env, key)["stage"] == "instruction"
    execs = len(_executions(env))

    _answer(questions, INSTRUCTION_RUN, "ai")                                # 2. that AI answered
    [job] = env["jobs"]
    env["jobs"].clear()
    assert (job["node_key"], job["stage"]) == (key, "result") and _review_status(line_doc) == "approved"
    assert len(_executions(env)) == execs + 1 and _executions(env)[-1]["status"] == "requested"
    run = _current(env)
    assert run["status"] == "running" and run["idle_reason"] is None        # the Graph run resumed

    result = _result_written_and_ended(env, monkeypatch, job)               # 3. the card finishes, the run ends
    assert _node_status(env, key) == "done" and _review_status(result) == "approved"
    run = _current(env)
    assert (run["status"], run["idle_reason"]) == ("idle", "completed")


def test_f42_replay_spent_retries_keep_the_question_the_ai_s_until_it_is_answered_and_the_next_card_opens(
        env, decided, monkeypatch, questions, replay):
    _admin_and_reviewer(env)
    first = put_draft(env, FA, 0, [node("tmp_r", "R"), node("tmp_a", "T", assignee=AI), node("tmp_b", "T", assignee=AI)],
                      [edge("tmp_e1", "tmp_r", "tmp_a"), edge("tmp_e2", "tmp_a", "tmp_b")])
    a, b = first["key_map"]["tmp_a"], first["key_map"]["tmp_b"]
    confirmed = env["client"].post(f"/api/v1/flows/{FA}/graph/revisions", json={"draft_version": 1}, headers=_h())
    assert confirmed.status_code == 201, confirmed.text
    _start(env)
    [job] = env["jobs"]
    env["jobs"].clear()
    assert (job["node_key"], job["stage"]) == (a, "instruction")
    _start_ai(monkeypatch, job, INSTRUCTION_RUN)                             # a's instruction AI writes and asks
    _write_written(job["target_doc_id"], "## 작업\n\n지시 AI가 쓴 지시서\n")
    questions["asked"][INSTRUCTION_RUN] = [dict(QUESTION)]
    _ai_run_finished(env, INSTRUCTION_RUN, job["graph_exec_id"], stop_code=None, doc_ref=job["target_doc_id"])
    _ended(env, INSTRUCTION_RUN, job["graph_exec_id"], action_scope="edit", doc_ref=job["target_doc_id"],
           stop_code=None, outcome="complete")
    assert questions["responders"] == [(ITEM, "aip_review")]

    item = _responder_failed(questions, attempts=turn.RESPONDER_ATTEMPTS_MAX)   # 1. every fast retry failed
    assert questions["responders"] == [(ITEM, "aip_review")]                 # it waits for its interval ...
    assert replay["handed"] == [] and turn.turn(item) == "ai"               # ... still the AI's, no person's
    assert set(turn._timers) == {ITEM} and len(replay["timers"]) == 1       # its interval timer
    run = _current(env)                                                      # a run read: nothing else moves it
    assert run["idle_reason"] != "completed" and _node_status(env, b) != "open" and env["jobs"] == []
    assert questions["responders"] == [(ITEM, "aip_review")]

    replay["clock"]["now"] += turn.RETRY_BACKOFF_SEC + 1                     # 2. the interval is over:
    timer = replay["timers"][-1]
    timer.fn(*timer.args)                                                    # its timer alone puts it out
    assert questions["responders"][-1] == (ITEM, OTHER_AI) and len(questions["responders"]) == 2
    assert replay["handed"] == [] and _node_status(env, b) != "open"
    for left in [t for t in replay["timers"] if t is not timer]:            # a re-check armed before it went out
        if left.fn and turn._timers.get(ITEM) is left:
            assert left.delay == turn.RETRY_RECHECK_SEC
            left.fn(*left.args)                                              # sees it dispatched: nothing more
    assert turn._timers == {} and len(questions["responders"]) == 2

    _answer(questions, INSTRUCTION_RUN, "ai")                                # 3. answered: a goes on
    [work] = env["jobs"]
    env["jobs"].clear()
    assert (work["node_key"], work["stage"]) == (a, "result")
    _result_written_and_ended(env, monkeypatch, work)
    assert _node_status(env, a) == "done"
    opened = [j for j in env["jobs"] if j["node_key"] == b]                  # the next card opened, its AI started
    assert [j["stage"] for j in opened] == ["instruction"] and _node_status(env, b) == "open"
    run = _current(env)
    assert run["status"] == "running" and run["idle_reason"] is None
