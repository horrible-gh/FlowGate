"""A rejected test card started again: a scenario already reworked since its rejection goes to its review, one that is
not starts with the rework. The three starts (the locked and the plain Graph request, the AI invoke start) agree."""
import json

import pytest

from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings import test_cycle
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.flow.graph.run.execution import service as execution
from flowgate.flow.graph.run.execution import store as ledger
from flowgate.flow.workflow.pipeline import service as pipeline_service
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.document.repository import document_review_rounds as review_rounds
from flowgate.workspace.document.repository import document_reviews, documents
from testkit import seed, wait
from testkit.fakes.ai_invoke import provider_process  # noqa: F401 -- fixture
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_sources  # noqa: F401 -- fixture
from testkit.seed import flow_card, flow_card_review, flow_graph

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
LOOP = {"review_count": 3, "reviewer_provider_id": "prov_review", "rework_provider_id": "prov_rework",
        "review_criteria": "document_type_default", "rework_timeout_sec": 1800, "failure_restart_max_attempts": 0,
        "total_timeout_sec": 3600}
ISSUES = [{"locus": "TC-002", "note": "the expected list is wrong"}]


class Card:
    """A test card's scenario of two cases, reviewed (the first passed, the second remarked) and rejected."""

    def __init__(self, scenario, user):
        self.scenario, self.user, self.doc_id = scenario, user, scenario["anchor_doc_id"]
        self.actor = {"kind": "human", "user_id": user["user_id"], "name": "tester", "is_admin": True}
        self.first, self.second = service.register_cases(scenario, [
            {"case_label": "TC-001", "title": "first", **MANUAL},
            {"case_label": "TC-002", "title": "second", **MANUAL}], by="ai")
        passed, self.run = self.done(self.first), self.done(self.second)
        service.record_reviews(scenario, [{"case_id": self.first["case_id"], "exec_id": passed["exec_id"],
                                           "verdict": "pass"}], reviewer_kind="ai", reviewer_name="reviewer")
        self.remark = service.add_remark(scenario, self.second, {"text": "the expected list is wrong"},
                                         author_kind="ai", author_name="reviewer")
        documents.update(self.doc_id, {"doc_review_status": "pending_review"})
        self.reject()

    @property
    def doc(self):
        return documents.get_by_id(self.doc_id)

    @property
    def rejections(self):
        return json.loads(self.doc["rejection_history"])

    def reject(self):
        pipeline_service.transition_document_review(
            doc_id=self.doc_id, action="reject", actor_user_id=self.user["user_id"],
            user_permissions={"document.reject"}, comment="TC-002 is wrong")

    def done(self, case):
        run, = service.start_runs(self.scenario, [case["case_id"]], self.actor)
        return service.record_result(run, {"state": "done", "outcome": "pass"}, self.actor)

    def fix(self):
        case = scenario_store.get_case(self.second["case_id"])
        service.update_case(case, {"expected": f"{case['expected']} of two rows",
                                   "expected_definition_version": case["definition_version"]}, by="chat")

    def resolve(self):
        service.update_remark(self.remark["remark_id"], {"state": "resolved"})

    def evidence(self):
        service.upload_evidence(self.run, filename="page.txt", data=b"two rows\n", kind="screenshot", actor=self.actor)


def reworked(card):
    card.fix()
    card.done(card.second)
    card.resolve()


def untouched(card):
    pass


def evidence_only(card):
    card.evidence()
    card.resolve()


def remark_left(card):
    card.fix()
    card.done(card.second)


def not_run_again(card):
    card.fix()
    card.resolve()


def removed(card):
    service.remove_case(card.second, by="chat")


def failed_case_kept(card):
    """The remarked case is judged a fail and nothing ran it again: it is broken, the execution AI's to look at first."""
    service.record_reviews(card.scenario, [{"case_id": card.second["case_id"], "exec_id": card.run["exec_id"],
                                            "verdict": "fail"}], reviewer_kind="human", reviewer_name="tester")
    card.done(card.first)


REVIEW_FIRST = [reworked, removed]
REWORK_FIRST = [untouched, evidence_only, remark_left, not_run_again, failed_case_kept]
STARTS = [(change, "review", "revised") for change in REVIEW_FIRST] + [
    (change, "rework", "rejected") for change in REWORK_FIRST]


@pytest.fixture
def run(card_flow, admin_user):  # noqa: F811
    """A test card open in its running Graph run."""
    from flowgate.flow.graph.store import run_store

    seed.documents.create_document(card_flow, admin_user, type_code="R", title="Requirement")
    node = {"alias": "ts", "node_type": "document", "doc_type": "TS", "label": "Test",
            "assignee": flow_graph.human(admin_user)}
    graph = flow_graph.confirm(card_flow, admin_user, [flow_graph.root("r"), node], [("r", "ts")])
    run_id, key = flow_graph.start(card_flow, admin_user)["run_id"], graph["keys"]["ts"]
    get_store()._execute("UPDATE graph_runs SET status = 'running' WHERE run_id = ?", [run_id])
    return {"run_id": run_id, "node_key": key, "attempt_id": run_store.active_attempt_id(run_id, key)}


@pytest.fixture
def running_card(card_flow, admin_user, run):  # noqa: F811
    scenario, _ = service.ensure_scenario(card_flow["group_id"], run["node_key"], by=admin_user["user_id"])
    flow_card_review.judged_by_node(run, "result_review", scenario["anchor_doc_id"])
    return Card(scenario, admin_user)


def request_locked(flow, card, run, loop):
    return with_flow_guard(flow["group_id"], lambda: execution.request_loop_locked(
        flow["project_id"], flow["group_id"], card.doc_id, card.user["user_id"], loop, "basis", run["node_key"],
        assignment_ref={"attempt_id": run["attempt_id"], "stage": "result_review", "seq": 1}, jobs=[]))


def request_plain(flow, card, run, loop):
    return execution.request_loop(flow["project_id"], flow["group_id"], card.doc_id, card.user["user_id"], loop,
                                  "basis", run["node_key"])


REQUESTS = [request_locked, request_plain]


@pytest.mark.parametrize("request_loop", REQUESTS)
@pytest.mark.parametrize("change, stage, status", STARTS)
def test_a_rejected_card_is_requested_from_the_stage_its_scenario_stands_at(card_flow, running_card, run,  # noqa: F811
                                                                            request_loop, change, stage, status):
    change(running_card)

    row = ledger.get(request_loop(card_flow, running_card, run, LOOP))

    loop = json.loads(row["request_json"])["loop"]
    assert (row["kind"], loop["current_stage"], bool(loop["starts_with_rework"])) == (stage, stage, stage == "rework")
    assert running_card.doc["doc_review_status"] == status


def test_a_rejection_stored_without_its_cases_is_judged_by_the_change_number(card_flow, running_card):  # noqa: F811
    items = [{key: value for key, value in item.items() if key != "scenario_work"} for item in running_card.rejections]
    documents.update(running_card.doc_id, {"rejection_history": json.dumps(items)})
    running_card.resolve()
    assert test_cycle.reworked_since_rejection(running_card.doc) is False

    reworked(running_card)

    assert test_cycle.reworked_since_rejection(running_card.doc) is True


@pytest.mark.parametrize("request_loop", REQUESTS)
def test_a_rework_with_answered_questions_still_goes_first(card_flow, running_card, run, request_loop):  # noqa: F811
    reworked(running_card)

    row = ledger.get(request_loop(card_flow, running_card, run, {**LOOP, "answer_rework": True}))

    assert row["kind"] == "rework" and running_card.doc["doc_review_status"] == "rejected"


@pytest.mark.parametrize("request_loop", REQUESTS)
def test_a_refused_request_leaves_the_rejection(card_flow, running_card, run, request_loop):  # noqa: F811
    reworked(running_card)
    get_store()._execute("UPDATE graph_runs SET status = 'stopping' WHERE run_id = ?", [run["run_id"]])

    with pytest.raises(graph_source_hooks.GraphAttemptInactive):
        request_loop(card_flow, running_card, run, LOOP)

    assert running_card.doc["doc_review_status"] == "rejected"


def test_a_rejected_document_of_another_kind_is_never_taken_as_reworked(card_flow, admin_user):  # noqa: F811
    doc = seed.documents.create_document(card_flow, admin_user, type_code="TR", status="open")
    documents.update(doc["doc_id"], {"doc_review_status": "rejected", "revision_no": 2})

    assert test_cycle.reworked_since_rejection(documents.get_by_id(doc["doc_id"])) is False


# ── the AI invoke start: the loop runs, its hops played by the provider process ──

@pytest.fixture
def card(card_flow, admin_user):  # noqa: F811
    node = flow_card.test_card(card_flow, admin_user)
    scenario, _ = service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])
    return Card(scenario, admin_user)


@pytest.fixture
def play(client, card_flow, storage_root, provider_process):  # noqa: F811
    """``play(card, *hops)``: start the review loop of the card's scenario, each hop doing its ``work(run)``; returns
    the ended loop row."""
    from flowgate.ai.invoke import service as ai_invoke_service

    provider = seed.providers.register_provider(name="Loop AI")

    def start(card, *hops):
        for work in hops:
            provider_process.exits(0, work=work)
        response = client.post("/api/v1/ai-invoke/start", json={
            "project": card_flow["project_id"], "module": card_flow.get("module") or "none",
            "group": card_flow["group_id"].rsplit(".", 1)[1], "doc_ref": card.doc_id, "action_scope": "review",
            "mode": "single", "document_review_loop": {
                **LOOP, "reviewer_provider_id": provider["id"], "rework_provider_id": provider["id"]}})
        assert response.status_code == 200, response.text
        run_id = response.json()["run_id"]
        wait.until(lambda: not ai_invoke_service.is_run_live(run_id), timeout=15, message="the loop did not end")
        return db_loops.get(run_id)

    return start


def verdict(card, answer, seen):
    """A review hop: note the document's status, then register ``answer``."""
    def work(run):
        seen.append(("review", card.doc["doc_review_status"]))
        document_reviews.insert_review(card.doc_id, review_rounds.round_revision(card.doc), card.user["user_id"],
                                       answer, json.dumps(ISSUES if answer == "issues" else []), None, now_iso(),
                                       review_run_id=run["run_id"])
    return work


def rework(card, change, seen):
    def work(run):
        seen.append(("rework", card.doc["doc_review_status"]))
        change(card)
    return work


def test_a_reworked_card_is_reviewed_and_its_next_issues_are_a_rejection_of_their_own(card, play):
    reworked(card)
    seen = []

    loop = play(card, verdict(card, "issues", seen), rework(card, reworked, seen), verdict(card, "pass", seen))

    assert seen == [("review", "revised"), ("rework", "rejected"), ("review", "revised")]
    assert len(card.rejections) == 2
    assert (loop["starts_with_rework"], loop["stop_reason"]) == (0, "review_passed")


def test_an_untouched_card_starts_with_its_rework(card, play):
    seen = []

    loop = play(card, rework(card, reworked, seen), verdict(card, "pass", seen))

    assert seen == [("rework", "rejected"), ("review", "revised")]
    assert (loop["starts_with_rework"], loop["stop_reason"]) == (1, "review_passed")


def test_a_rework_that_only_had_the_remarks_left_to_resolve_goes_to_the_review(card, play):
    remark_left(card)
    seen = []

    loop = play(card, rework(card, Card.resolve, seen), verdict(card, "pass", seen))

    assert seen == [("rework", "rejected"), ("review", "revised")]
    assert loop["stop_reason"] == "review_passed"


def test_a_reworked_card_on_a_changed_source_asks_the_execution_ai_first(scenario_sources, card, play):  # noqa: F811
    """Every case passed, then the source changed: the execution AI looks whether the change concerns one. Running none
    again is its answer, and the review comes next."""
    card.fix()
    run = card.done(card.second)
    service.record_reviews(card.scenario, [{"case_id": card.second["case_id"], "exec_id": run["exec_id"],
                                            "verdict": "pass"}], reviewer_kind="ai", reviewer_name="reviewer")
    card.resolve()
    assert test_cycle.reworked_since_rejection(card.doc) is True
    scenario_sources().fingerprints.update(group="f2", attempt="f2")
    assert test_cycle.reworked_since_rejection(card.doc) is False
    seen = []

    loop = play(card, rework(card, untouched, seen), verdict(card, "pass", seen))

    assert seen == [("rework", "rejected"), ("review", "revised")]
    assert loop["stop_reason"] == "review_passed"


def test_a_rework_that_changes_nothing_still_fails(card, play):
    seen = []

    loop = play(card, rework(card, Card.resolve, seen))

    assert seen == [("rework", "rejected")] and loop["stop_reason"] == "retry_exhausted"
    assert card.doc["doc_review_status"] == "rejected"
