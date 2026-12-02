"""F57 ⓪ (0057 0001-R 4.3.2, Q-5 / Q-6 / Q-8) — a question an AI holds is part of the run.

Before: a card AI that asked and ended left the run idle (a person's wait) while the card's Q&A responder answered in
the background — the band, the buttons and the "command ended" notice all read it as stopped, 다음 단계 / 전체 실행 were
offered and no 일시정지 / 중지. Now a running / paused run whose open card's own question an AI holds stays working
(``settle.working`` -> ``_qa_held``), so it stays running: 다음 단계 / 전체 실행 are refused as for any running run
(``resume_run`` ``run_not_stopped``), 일시정지 / 중지 are offered and no idle notice is shown. "An AI holds it"
(``run_service.qa_responding_nodes``):

1. its responder answers it (``dispatched``, the responder run live) — as W1 (0143) told an idle run;
2. or no responder claimed it yet (``question_wait.responder_pending``) — the gap before the responder starts — bounded by
   ``QA_PENDING_GRACE_SEC`` from the item's last touch, never without a time, so a question nobody dispatches cannot
   keep a run working forever;
3. a question handed to a person (``failed`` / ``user_decision``), answered, or a failed read is not held: the run goes
   idle as before. An idle run is never woken by it.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

FLOW = "flow_f57"
ASKER, RESPONDER = "air_asker", "air_responder"
NOW = datetime.now(timezone.utc)


def _iso(seconds_ago: float) -> str:
    return (NOW - timedelta(seconds=seconds_ago)).isoformat().replace("+00:00", "Z")


@pytest.fixture()
def reads(monkeypatch):
    """The reads ``qa_responding_nodes`` makes, as stand-ins (as ``test_fg_run_wire_qa_responding_0143``)."""
    from flowgate.flow.graph.store import run_store
    from flowgate.ai.invoke.engine import finalize
    from flowgate.ai.invoke.engine import runtime as ai_runtime

    state = {
        "rows": [{"run_id": "run_1", "node_key": "gn_1", "status": "open"}],
        "ai_runs": {"gn_1": [ASKER]},
        "asked": {ASKER: [{"id": 1, "asker_kind": "ai", "asker_ai_run_id": ASKER, "answer_count": 0,
                           "responder_state": None, "responder_run_id": None, "anchor_doc_id": "doc_1",
                           "created_at": _iso(30), "updated_at": _iso(30)}]},
        "live": set(),
        "node_runs_reads": 0,
    }

    def node_runs(run_id):
        state["node_runs_reads"] += 1
        return [dict(r) for r in state["rows"]]

    def asked(flow_id, ai_run_id):
        if isinstance(state["asked"], Exception):
            raise state["asked"]
        return [dict(i) for i in state["asked"].get(ai_run_id, [])]

    monkeypatch.setattr(run_store, "node_runs", node_runs)
    monkeypatch.setattr(run_store, "ai_runs_of_node", lambda run_id, key: list(state["ai_runs"].get(key, [])))
    monkeypatch.setattr(finalize, "open_questions_raised_by_run", asked)
    monkeypatch.setattr(ai_runtime, "is_run_live", lambda run_id: run_id in state["live"])
    return state


def _item(reads) -> dict:
    return reads["asked"][ASKER][0]


def _nodes(rows=None):
    from flowgate.flow.graph.engine.run import service as run_service
    return run_service.qa_responding_nodes("run_1", FLOW, rows, now=NOW)


# ── 1. qa_responding_nodes: what an AI holds ─────────────────────────────────────────────────────────────────

def test_an_unclaimed_recent_question_is_the_ai_s_turn(reads):
    assert _nodes() == frozenset({"gn_1"})


def test_an_unclaimed_run_in_progress_refusal_is_still_the_ai_s_turn(reads):
    _item(reads).update(responder_state="failed", responder_error_code="run_in_progress", responder_attempts=0)
    assert _nodes() == frozenset({"gn_1"})


def test_a_dispatched_responder_counts_only_while_its_run_is_live(reads):
    _item(reads).update(responder_state="dispatched", responder_run_id=RESPONDER, created_at=_iso(86400),
                        updated_at=_iso(86400))
    assert _nodes() == frozenset()
    reads["live"].add(RESPONDER)
    assert _nodes() == frozenset({"gn_1"})          # a live responder has no time bound


@pytest.mark.parametrize("state, code", [("failed", "no_independent_responder"),
                                         ("user_decision", None), ("user_decision", "stopped_by_user"),
                                         ("answered", None)])
def test_a_question_handed_to_a_person_failed_or_answered_is_not_held(reads, state, code):
    # F57 ⓪-서버 rule 2: an AI-side failure (``provider_exhausted`` before) is no longer a person's — see below
    _item(reads).update(responder_state=state, responder_error_code=code)
    assert _nodes() == frozenset()


def test_an_ai_side_responder_failure_is_still_the_ai_s_turn_even_with_its_fast_retries_spent(reads):
    from flowgate.flow.card.settings.wait import question_turn

    question_turn._backoff.clear()
    _item(reads).update(responder_state="failed", responder_error_code="provider_exhausted", responder_attempts=1,
                        responder_run_id="air_old")
    assert _nodes() == frozenset({"gn_1"})          # rule 2: it goes to another AI, the run stays "Q 답변 중"
    _item(reads).update(responder_attempts=question_turn.RESPONDER_ATTEMPTS_MAX)
    assert _nodes() == frozenset({"gn_1"})          # spent fast retries: its next try waits, still the AI's (never a person's)
    question_turn._backoff.clear()


def test_an_answered_item_is_not_held(reads):
    _item(reads).update(answer_count=1)
    assert _nodes() == frozenset()


def test_an_unclaimed_question_is_held_only_within_the_grace(reads):
    from flowgate.flow.graph.engine.run import service as run_service

    old = run_service.QA_PENDING_GRACE_SEC + 60
    _item(reads).update(created_at=_iso(old), updated_at=_iso(old))
    assert _nodes() == frozenset()                   # nobody dispatched it in time: a person's wait, as before
    _item(reads).update(updated_at=_iso(10))         # touched since (a refused start recorded): the AI's turn again
    assert _nodes() == frozenset({"gn_1"})
    _item(reads).update(created_at=None, updated_at=None)
    assert _nodes() == frozenset()                   # no time: never held


def test_an_unclaimed_question_with_nothing_to_dispatch_on_is_not_held(reads):
    _item(reads).update(anchor_doc_id=None)
    assert _nodes() == frozenset()


def test_the_rows_the_caller_read_are_judged_without_reading_them_again(reads):
    assert _nodes([{"run_id": "run_1", "node_key": "gn_1", "status": "open"}]) == frozenset({"gn_1"})
    assert reads["node_runs_reads"] == 0
    assert _nodes([{"run_id": "run_1", "node_key": "gn_1", "status": "review"}]) == frozenset()


def test_a_failed_read_holds_nothing(reads):
    reads["asked"] = RuntimeError("db down")
    assert _nodes() == frozenset()


# ── 2. settle.working: the run stays running while an AI holds its card's question ───────────────────────────

@pytest.fixture()
def quiet(monkeypatch):
    """No execution, hand-off, merge, gate job, auto-resolve or command card works: only the question decides."""
    from flowgate.flow.graph.run.execution import store as execution_store
    from flowgate.flow.graph.run.result import merge as result_merge
    from flowgate.delivery.gate.decisions.intake import run_hold
    from flowgate.flow.card.merge import auto_resolve
    from flowgate.card_commands import engine as command_cards

    monkeypatch.setattr(execution_store, "working", lambda run_id: False)
    monkeypatch.setattr(execution_store, "handing_off", lambda run_id: False)
    monkeypatch.setattr(result_merge, "in_progress", lambda run_id: False)
    monkeypatch.setattr(run_hold, "gate_live", lambda run_id: False)
    monkeypatch.setattr(auto_resolve, "working", lambda run_id: False)
    monkeypatch.setattr(command_cards, "working", lambda run_id: False)


@pytest.fixture()
def held(monkeypatch):
    """``run_service.qa_responding_nodes`` as a stand-in: what it answers and what it was asked."""
    from flowgate.flow.graph.engine.run import service as run_service

    state = {"answer": frozenset({"gn_1"}), "calls": []}

    def nodes(run_id, flow_id, rows=None, **_):
        state["calls"].append([r["node_key"] for r in rows or ()])
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return state["answer"]

    monkeypatch.setattr(run_service, "qa_responding_nodes", nodes)
    return state


OPEN = [{"run_id": "run_1", "node_key": "gn_1", "status": "open"}]


def _ctx(status, idle_reason=None):
    # ``node_rows``: the run's graph nodes ``settle._node_type`` reads (no command card among them).
    return SimpleNamespace(run_id="run_1", flow_id=FLOW, run={"status": status, "idle_reason": idle_reason}, node_rows={})


@pytest.mark.parametrize("status", ["running", "paused"])
def test_a_running_or_paused_run_whose_card_s_question_an_ai_holds_is_working(quiet, held, status):
    from flowgate.flow.graph.run.execution import settle

    assert settle.working(_ctx(status), OPEN)
    assert held["calls"] == [["gn_1"]]


@pytest.mark.parametrize("status, reason", [("idle", "needs_intervention"), ("idle", "stopped"), ("stopping", None)])
def test_it_never_wakes_an_idle_run_nor_holds_a_stopping_one(quiet, held, status, reason):
    from flowgate.flow.graph.run.execution import settle

    assert not settle.working(_ctx(status, reason), OPEN)


def test_no_open_row_reads_nothing(quiet, held, monkeypatch):
    from flowgate.flow.graph.run.execution import settle
    from flowgate.flow.card.settings.runtime import question_reads

    assert not settle.working(_ctx("running"), [])
    # a card past its step is judged by rule 4's Flow-wide read only (no open-card read): no AI-turn question, no hold
    monkeypatch.setattr(question_reads, "open_ai_questions", lambda fid: [])
    assert not settle.working(_ctx("running"), [{"run_id": "run_1", "node_key": "gn_1", "status": "review"}])
    assert held["calls"] == []


def test_an_unread_question_state_of_a_past_card_keeps_the_run_working(quiet, held, monkeypatch):
    """F57 ⓪ rule 4: when the questions cannot be read, whether one still blocks is unknown — the running run keeps
    working (it opens nothing and does not complete) instead of being judged as if nothing blocked."""
    from flowgate.flow.graph.run.execution import settle
    from flowgate.flow.card.settings.runtime import question_reads

    def broken(fid):
        raise RuntimeError("db down")

    monkeypatch.setattr(question_reads, "open_ai_questions", broken)
    assert settle.working(_ctx("running"), [{"run_id": "run_1", "node_key": "gn_1", "status": "review"}])
    assert held["calls"] == []


def test_nothing_held_or_a_failed_read_lets_the_run_go_idle(quiet, held):
    from flowgate.flow.graph.run.execution import settle

    held["answer"] = frozenset()
    assert not settle.working(_ctx("running"), OPEN)
    held["answer"] = RuntimeError("db down")
    assert not settle.working(_ctx("running"), OPEN)


def test_the_real_read_keeps_it_running_until_the_question_goes_to_a_person(quiet, reads):
    from flowgate.flow.graph.run.execution import settle

    assert settle.working(_ctx("running"), OPEN)                 # the responder is about to start
    _item(reads).update(responder_state="dispatched", responder_run_id=RESPONDER)
    reads["live"].add(RESPONDER)
    assert settle.working(_ctx("running"), OPEN)                 # it answers now
    _item(reads).update(responder_state="user_decision")
    assert not settle.working(_ctx("running"), OPEN)             # a person's turn: idle, as before
