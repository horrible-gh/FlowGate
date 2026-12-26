"""A write or a review requested on an idle run takes the run back to work, and the settlement of that request may queue
starts of other cards (here a confirm card's automatic approval). They run once, after the commit and outside the Flow
guard, and not at all when the request is rolled back; the card that asked is started once, by its own requester. The
starts here are the real ones: only the provider launch behind them is replaced (``ai_executor``)."""
import pytest

from flowgate.ai.invoke.engine import runtime
from flowgate.flow.card.settings import repository as card_settings
from flowgate.flow.card.settings.review import assigned
from flowgate.flow.card.settings.runtime import auto_approval, flow_access, run_steps
from flowgate.flow.card.settings.stages import assignment as stages
from flowgate.flow.graph.engine.nodes import dispatch
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.flow.graph.run.execution import scheduling
from flowgate.flow.graph.run.execution import service as execution
from flowgate.flow.graph.run.execution import store as ledger
from flowgate.flow.graph.store import run_store
from flowgate.infra.db.connection import get_store
from testkit import seed, wait
from testkit.fakes.flow_card import broken_settlement, card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_graph import ai_starts  # noqa: F401 -- fixture
from testkit.seed import flow_card_review, flow_graph

LOOP = {"review_count": 1, "rework_provider_id": None, "review_criteria": "document_type_default",
        "rework_timeout_sec": 1800, "failure_restart_max_attempts": 0, "total_timeout_sec": 3600}
CONFIRMS = ("gate_auto_confirm_requested", "gate_auto_confirm_failed")


class IdleRun:
    """An idle run with an open AI card, an open card of a person and an open confirm card approved automatically,
    whose approval nobody has asked for yet."""

    def __init__(self, flow, user, provider):
        self.flow, self.flow_id, self.user, self.provider = flow, flow["group_id"], user, provider
        seed.documents.create_document(flow, user, type_code="R", title="Requirement")
        cards = [flow_graph.root("r"), flow_graph.card("ai"), flow_graph.gate("gate"),
                 {"alias": "person", "node_type": "document", "doc_type": "T", "label": "Person",
                  "assignee": flow_graph.human(user)}]
        self.keys = flow_graph.confirm(flow, user, cards, [("r", "ai"), ("r", "gate"), ("r", "person")])["keys"]
        self.setting("auto_approve", False)
        self.setting("merge_mode", "hold")
        self.run_id = flow_graph.start(flow, user, mode="full")["run_id"]
        for alias in ("ai", "person"):
            flow_graph.end_execution(flow_graph.running_execution(self.run_id, self.keys[alias]))
        get_store()._execute("UPDATE graph_runs SET status = 'idle', idle_reason = 'waiting_confirm' WHERE run_id = ?",
                             [self.run_id])
        self.setting("auto_approve", True)
        assert self.states("ai", "person", "gate") == ("open", "open", "open")

    def setting(self, field, value):
        card_settings.put(self.flow_id, self.keys["gate"], field, value, self.user["user_id"])

    def states(self, *aliases):
        states = flow_graph.node_states(self.run_id)
        return tuple(states[self.keys[alias]] for alias in aliases)

    def confirms(self):
        return [cause for key, _old, _new, cause in flow_graph.run_events(self.run_id) if cause in CONFIRMS]

    def attempt(self, alias):
        return run_store.active_attempt_id(self.run_id, self.keys[alias])

    def requested(self, alias):
        """The executions of the card nobody has taken yet."""
        return [row["exec_id"] for row in scheduling.requests(self.run_id) if row["attempt_id"] == self.attempt(alias)]

    def owner(self, exec_id):
        """The AI run that took the execution; None while nobody has started it."""
        return ledger.get(exec_id)["ai_run_id"]

    def result_stage(self, defer):
        """The AI card's instruction stage has ended: its result writer is requested."""
        run_store.set_stage(self.run_id, self.keys["ai"], dispatch.INSTRUCTION_STAGE)
        dispatch.start_result_stage(self.flow_id, self.run_id, self.keys["ai"], self.user["user_id"], None,
                                    self.flow["project_id"], attempt_id=self.attempt("ai"), idle_ok=True, defer=defer)

    def result(self):
        """The person's card holds its written result; returns the document."""
        run = {"run_id": self.run_id, "node_key": self.keys["person"]}
        doc_id = flow_card_review.reviewed_document(self.flow, self.user, run, stages.RESULT_REVIEW)
        flow_card_review.judged_by_node(run, stages.RESULT_REVIEW, doc_id)
        return doc_id

    def review_stage(self, after):
        """The person's result is assigned to a review AI, whose loop is requested inside the caller's guard. Returns
        the assignment as stored after it."""
        doc_id, attempt_id = self.result(), self.attempt("person")
        run = {"run_id": self.run_id, "node_key": self.keys["person"], "attempt_id": attempt_id}
        flow_card_review.spent_review(self.flow, run, stages.RESULT_REVIEW, doc_id)
        get_store()._execute("UPDATE graph_stage_assignments SET stage_state = 'active', verdict = NULL, "
                             "provider_id = ?, rework_provider_id = NULL WHERE attempt_id = ? AND stage = ?",
                             [self.provider["id"], attempt_id, stages.RESULT_REVIEW])

        def body():
            run_row = run_store.run_by_id(self.run_id)
            node = run_steps.run_node_row(self.flow_id, run_row, self.keys["person"])
            assigned.ensure_intent_locked(
                self.flow_id, run_row, node, stages.current_review_assignment(attempt_id, stages.RESULT_REVIEW),
                run_steps.document_row(doc_id), assigned.HELD, after)

        flow_access.with_flow_guard(self.flow_id, body)
        return stages.current_review_assignment(attempt_id, stages.RESULT_REVIEW)

    def review_loop(self):
        return {**LOOP, "reviewer_provider_id": self.provider["id"]}

    def person_review(self):
        """A person asks for the review of the result: the request takes its own guard."""
        doc_id = self.result()
        with graph_execution_hooks.explicit_request():
            return execution.request_loop(self.flow["project_id"], self.flow_id, doc_id, self.user["user_id"],
                                          self.review_loop(), "basis", self.keys["person"])

    def person_review_started(self):
        """The same request with the start its requester makes; returns the started AI run (None: refused)."""
        doc_id = self.result()
        with graph_execution_hooks.explicit_request():
            return auto_approval.start_review_loop(
                self.flow["project_id"], self.flow_id, doc_id, self.user["user_id"], self.review_loop(),
                lambda _reason: "basis", self.keys["person"])


@pytest.fixture
def idle(card_flow, admin_user, ai_starts):  # noqa: F811
    """The idle run. Its cards were opened with recorded starts only; from here on an AI start is the real one."""
    provider = seed.providers.register_provider()
    flow_graph.assign_ai_roles(admin_user, provider)
    run = IdleRun(card_flow, admin_user, provider)
    ai_starts.jobs.clear()
    ai_starts.start_for_real()
    return run


@pytest.fixture
def launches(idle, ai_executor):
    """``launches()``: the execution of every AI launched since the run was idle, in order. A launched AI keeps running
    until the test ends."""
    ai_executor.hold()
    yield lambda: [call["run"]["graph_exec_id"] for call in ai_executor.calls]
    started = [call["run"] for call in ai_executor.calls]
    for run in started:
        run["cancel_event"].set()
    ai_executor.release()
    wait.until(lambda: not any(runtime.is_run_live(run["run_id"]) for run in started), timeout=10,
               message="a launched AI never ended")


def launched_once(launches, exec_id):
    wait.until(launches, timeout=10, message="the card that asked was never launched")
    wait.never(lambda: len(launches()) > 1, message="an AI was launched twice")
    assert launches() == [exec_id]


@pytest.mark.parametrize("request_name, alias", [("result_stage", "ai"), ("review_stage", "person")])
def test_jobs_of_a_request_inside_a_guard_start_its_card_first_and_each_start_once(
        idle, launches, ai_starts, request_name, alias):  # noqa: F811
    after = []

    getattr(idle, request_name)(after)

    own, = idle.requested(alias)
    assert flow_graph.run_row(idle.run_id)["status"] == "running"
    assert (idle.owner(own), idle.states("gate"), launches()) == (None, ("open",), [])    # nothing ran inside the guard
    after_each = []
    for job in after:                                            # as the caller runs them, after its commit
        job()
        after_each.append((idle.owner(own) is not None, *idle.states("gate")))
    assert after_each == [(True, "open"), (True, "done")]        # its own start, then the queued one
    launched_once(launches, own)
    assert [job["graph_exec_id"] for job in ai_starts.jobs] == ([own] if request_name == "result_stage" else [])
    assert idle.confirms() == ["gate_auto_confirm_requested"]


def test_a_request_with_its_own_guard_runs_the_queued_starts_once_and_leaves_its_own_to_the_requester(idle, launches):
    own = idle.person_review()

    assert idle.states("gate") == ("done",)
    assert idle.confirms() == ["gate_auto_confirm_requested"]
    assert idle.requested("person") == [own] and idle.owner(own) is None
    assert launches() == []


def test_a_review_a_person_asks_for_is_started_once_behind_the_queued_starts(idle, launches):
    started = idle.person_review_started()

    assert started is not None                                   # not refused as already running
    own, = [row["exec_id"] for row in scheduling.requests(idle.run_id)]
    assert idle.owner(own) == started["run_id"]
    launched_once(launches, own)
    assert idle.states("gate") == ("done",)
    assert idle.confirms() == ["gate_auto_confirm_requested"]


def test_a_rolled_back_request_inside_a_guard_hands_over_no_start(idle, broken_settlement):  # noqa: F811
    after = []
    broken_settlement()

    assignment = idle.review_stage(after)
    run_service.run_jobs(after)

    assert (assignment["stage_state"], assignment["fail_cause"]) == ("failed", stages.REVIEW_NOT_STARTED)
    assert idle.states("gate") == ("open",) and idle.confirms() == []
    assert idle.requested("person") == []


def test_a_rolled_back_request_with_its_own_guard_runs_no_start(idle, broken_settlement):  # noqa: F811
    broken_settlement()

    with pytest.raises(RuntimeError, match="settlement failed"):
        idle.person_review()

    assert idle.states("gate") == ("open",) and idle.confirms() == []
    assert idle.requested("person") == []
