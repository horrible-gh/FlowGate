"""A person's answer registered through the Q&A route lets the asking card go on.

The answer route (``tapi_routes._register_answer_response``) writes under the document's guard
(``run_in_document_guard``: the Flow's guard for a document in a Flow). The answer hook used to fire inside that guard's
transaction, so the card's resume (``question_wait._answered`` -> ``wake_graph_run`` -> ``with_flow_guard``) failed its
"not inside an open transaction" assertion; ``on_question_answered`` swallowed it and the card stayed in review until a
person approved it by hand. The existing suites called ``register_answer`` outside any guard and never saw it.

``flow_guard.after_release`` now queues the hook until the guard has committed and released its in-process lock.

Same real SQLite Graph / stage fixtures as ``test_fg_action_guard_v02gui_0015``; only the question reads and provider
starts are fakes.
"""
from __future__ import annotations

import pytest

from test_fg_action_guard_v02gui_0015 import _ask_stored, _written_result_asked
from test_fg_card_settings import (  # noqa: F401 — fixtures used by name
    legacy_cards, FA, db_path, decided, env,
)
from test_fg_card_settings_review import WORK_RUN, _review_status
from test_fg_question_pending_0111 import (  # noqa: F401 — fixtures used by name
    ROOT, _row, card_outputs_port, questions,
)

pytestmark = pytest.mark.usefixtures("legacy_cards")


# ── after_release ────────────────────────────────────────────────────────────

def test_outside_a_guard_the_caller_runs_it_inline(env):
    from flowgate.flow.graph.canvas import flow_guard
    from flowgate.infra.db.connection import get_store

    ran = []
    assert flow_guard.after_release(lambda: ran.append("x")) is False
    with get_store().transaction():                 # a plain transaction is no guard either
        assert flow_guard.after_release(lambda: ran.append("x")) is False
    assert ran == []


def test_a_released_callback_runs_after_the_guard_and_may_take_the_same_flow_guard(env):
    from flowgate.flow.graph.canvas import flow_guard
    from flowgate.infra.db.connection import in_transaction

    seen: list = []

    def inner():
        seen.append(("inner", flow_guard.held_guard()))
        return "ok"

    def later():
        seen.append(("later", in_transaction(), flow_guard.held_guard()))
        seen.append(("nested", flow_guard.with_flow_guard(FA, inner)))

    def body():
        assert flow_guard.after_release(later) is True
        seen.append("body")
        return "written"

    assert flow_guard.with_flow_guard(FA, body) == "written"
    assert seen == ["body", ("later", False, None), ("inner", ("flow", FA)), ("nested", "ok")]


def test_a_rolled_back_guard_drops_its_released_callbacks(env):
    from flowgate.flow.graph.canvas import flow_guard

    ran: list = []

    def body():
        flow_guard.after_release(lambda: ran.append("later"))
        raise RuntimeError("rolled back")

    with pytest.raises(RuntimeError):
        flow_guard.with_flow_guard(FA, body)
    flow_guard.with_flow_guard(FA, lambda: None)    # a later guard runs nothing left over
    assert ran == []


def test_a_failing_released_callback_fails_neither_the_write_nor_the_next_callback(env):
    from flowgate.flow.graph.canvas import flow_guard

    ran: list = []

    def body():
        flow_guard.after_release(lambda: 1 / 0)
        flow_guard.after_release(lambda: ran.append("next"))
        return "written"

    assert flow_guard.with_flow_guard(FA, body) == "written"
    assert ran == ["next"]


def test_the_answer_hook_waits_for_the_guard_of_the_answer_route(env, monkeypatch):
    from flowgate.ai.invoke import run_end_hooks as ai_run_end_hooks
    from flowgate.flow.graph.canvas import flow_guard
    from flowgate.infra.db.connection import in_transaction
    from flowgate.workspace.question import q as q_service

    item_id = _ask_stored("air_hook_asker", ["계속"])
    calls: list = []
    monkeypatch.setitem(ai_run_end_hooks._handlers, ai_run_end_hooks.ON_QUESTION_ANSWERED,
                        lambda answer: calls.append((answer["item_id"], in_transaction(), flow_guard.held_guard())))
    flow_guard.run_in_document_guard(ROOT, lambda: q_service.register_answer(
        ROOT, item_id, "계속 진행하십시오.", author_kind="human", author_id="u_kim"))
    assert calls == [(item_id, False, None)]
    q_service.register_answer(ROOT, _ask_stored("air_hook_asker", ["계속"]), "바로", author_kind="human",
                              author_id="u_kim")      # no guard held: the hook runs at once, as before
    assert len(calls) == 2 and calls[1][1:] == (False, None)


# ── the card goes on (the stuck card the answer could not move) ─────────────

def test_a_persons_answer_through_the_guarded_route_lets_the_result_go_on(env, decided, monkeypatch, questions):
    """A result writer that wrote its report and asked before its clean end waits for the answer; a person's answer
    registered as the route registers it (under the document's guard) takes the card's next step: with no review, the
    automatic approval and the node done."""
    from flowgate.flow.graph.canvas.flow_guard import run_in_document_guard
    from flowgate.workspace.question import q as q_service

    key, result = _written_result_asked(env, monkeypatch, questions, (("review_count", 0), ("review_ai", "aip_review")))
    item_id = _ask_stored(WORK_RUN, ["요구사항만 기준으로 마무리"])
    questions["asked"][WORK_RUN] = []               # the asker's questions read as all answered
    run_in_document_guard(ROOT, lambda: q_service.register_answer(
        ROOT, item_id, "요구사항만 기준으로 레포트를 마무리하십시오.", author_kind="human", author_id="u_kim"))
    assert _review_status(result) == "approved"
    assert _row(env, key)["status"] == "done"
