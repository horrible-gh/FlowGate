"""A test card in review on stored rows, for the tests of its approval by the server (``tests/flow/card/
judged_approval/``): the card with its cases and its review AI (``card_of``), the states its
cases may be in when the review AI ends (``every_case_judged``, ``one_case_failed`` and ``NOT_JUDGED``) and what the
card shows afterwards (``assert_approved`` / ``assert_in_review`` / ``assert_not_approved``, with broken cases left
``assert_went_on`` / ``assert_stopped``). Everything it calls is the server's own; the
review AI and its loop are rows of ``testkit.seed.judged_review``."""
import json
from types import SimpleNamespace

from flowgate.ai.roles import assignment_store, role_store
from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.completion import repository as completions
from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.review import assigned_base, assigned_entries, exhaustion, judged
from flowgate.flow.card.settings.runtime import auto_approval, run_reads
from flowgate.flow.card.settings.stages import view
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.document.repository import document_review_rounds as review_rounds
from flowgate.workspace.document.repository import document_reviews, documents
from testkit.seed import flow_graph, judged_review
from testkit.seed.providers import register_provider

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}


class Card:
    """A test card in review: two cases run by a person's hand, judged by the test, and the review AI at work."""

    def __init__(self, flow, run, user):
        self.flow, self.run, self.user = flow, run, user
        self.scenario, _ = service.ensure_scenario(flow["group_id"], run["node_key"], by=user["user_id"])
        self.doc_id = self.scenario["anchor_doc_id"]
        self.actor = {"kind": "human", "user_id": user["user_id"], "name": "tester", "is_admin": True}
        self.runs, self.review = {}, None

    def register(self, *labels):
        return service.register_cases(self.scenario, [
            {"case_label": label, "title": label, **MANUAL} for label in labels], by="ai")

    def done(self, case, **result):
        run, = service.start_runs(self.scenario, [case["case_id"]], self.actor)
        self.runs[case["case_id"]] = service.record_result(run, result or {"state": "done", "outcome": "pass"},
                                                           self.actor)

    def judge(self, case, verdict="pass"):
        """The review AI's verdict on the case's run; on a case with no run it is given without one."""
        run = self.runs.get(case["case_id"]) or {}
        service.record_reviews(self.scenario, [{"case_id": case["case_id"], "verdict": verdict,
                                                "exec_id": run.get("exec_id")}],
                               reviewer_kind="ai", reviewer_name="reviewer")

    @property
    def cases(self):
        """The registered cases as stored now, in their order."""
        return scenario_store.list_cases(self.scenario["scenario_id"])

    @property
    def approval_kind(self):
        """How the scenario was approved, by its approval snapshot."""
        scenario = scenario_store.get_scenario(self.scenario["scenario_id"])
        return scenario_store.get_approval(scenario["approved_snapshot_id"])["approval_kind"]

    def in_review(self, author="ai", rounds=None):
        self.review = judged_review.review_of(self.flow, self.run, self.doc_id, author=author, rounds=rounds)
        return self

    def submitted(self, verdict):
        """The review AI's own verdict on the scenario in this round."""
        document_reviews.insert_review(self.doc_id, review_rounds.round_revision(self.doc), self.user["user_id"],
                                       verdict, json.dumps([]), None, now_iso(), review_run_id=self.review["run_id"])

    def run_ends(self):
        """The review AI run's end reaches the card."""
        assigned_entries.after_loop_end(self.flow["group_id"], {"run_id": self.review["run_id"]}, self.review["ref"],
                                        False)

    @property
    def doc(self):
        return documents.get_by_id(self.doc_id)

    @property
    def states(self):
        states = flow_graph.node_states(self.run["run_id"])
        return states[self.run["node_key"]], states.get(self.run["next_key"])

    def records(self, cause):
        return exhaustion.records(self.run["run_id"], self.run["node_key"], self.run["attempt_id"], cause)

    @property
    def verdict(self):
        return assignment_store.read(*self.review["ref"])["verdict"]

    @property
    def node_run(self):
        return run_reads.node_run(self.run["run_id"], self.run["node_key"])

    @property
    def shown(self):
        """What the run read tells of the card's approval."""
        return view.wire(self.flow["group_id"], self.node_run, self.run["attempt_id"], self.wait_reason)

    @property
    def wait_reason(self):
        """Why the card waits for a person."""
        return auto_approval.approval_wait_reason(self.flow["group_id"], self.node_run)

    @property
    def completion(self):
        return completions.live(self.run["run_id"], self.run["node_key"], self.run["attempt_id"], self.doc_id)

    def assign_ai_roles(self):
        """The card's roles are AIs' from now on, three reviews at most: what a command that asks it again resolves."""
        flow_id, key, by = self.flow["group_id"], self.run["node_key"], self.user["user_id"]

        def body():
            repository.put(flow_id, key, "review_count", 3, by)
            for role in role_store.ROLES:
                provider = register_provider(name=f"The {role} AI")
                role_store.write_slot(flow_id, key, role_store.RoleSlot(
                    role, role_store.RoleValue(role_store.ASSIGNED, str(provider["id"]), provider["name"]),
                    "card_explicit", by, now_iso()))
        with_flow_guard(flow_id, body)

    def review_due_by_command(self):
        """An explicit command would ask the card's review AI again."""
        run = run_reads.active_run(self.flow["group_id"])
        return assigned_base.rerequest_due(self.flow["group_id"], run, self.node_run, None) is not None


def card_of(flow: dict, user: dict, after: int = 1, *, followed: bool = True) -> Card:
    """The test card of ``flow`` in its running run with ``after`` work cards behind it, no case registered yet;
    ``followed`` False: no card after it."""
    return Card(flow, judged_review.card_run(flow, user, after, followed=followed), user)


def every_case_judged(card, second="pass"):
    """Two cases that ran and passed; ``second``: the verdict of the second one."""
    cases = SimpleNamespace(**dict(zip(("first", "second"), card.register("TC-001", "TC-002"))))
    card.done(cases.first)
    card.done(cases.second)
    card.judge(cases.first)
    card.judge(cases.second, second)
    return cases


def one_case_failed(card):
    """Two cases that ran, the second one judged a fail: it is a broken case."""
    return every_case_judged(card, "fail")


def a_fail_without_a_run(card):
    """One case passed; the other was never run and the review AI gave it a fail."""
    first, second = card.register("TC-001", "TC-002")
    card.done(first)
    card.judge(first)
    card.judge(second, "fail")


def one_case_left(card):
    first, second = card.register("TC-001", "TC-002")
    card.done(first)
    card.done(second)
    card.judge(first)


def case_changed_after_its_verdict(card):
    cases = every_case_judged(card)
    service.update_case(cases.second, {"expected": "two rows", "expected_definition_version": 1}, by="chat")


def case_added_after_the_verdicts(card):
    every_case_judged(card)
    card.register("TC-003")


def remark_on_a_case_without_a_verdict(card):
    one_case_left(card)
    second = scenario_store.list_cases(card.scenario["scenario_id"])[1]
    service.add_remark(card.scenario, second, {"text": "the expected list is wrong"}, author_kind="ai",
                       author_name="reviewer")


def broken_case(card):
    first, second = card.register("TC-001", "TC-002")
    card.done(first)
    card.done(second, state="broken", broken_reason="the page did not open")
    card.judge(first)
    card.judge(second, "fail")


def no_case(card):
    pass


NOT_JUDGED = [one_case_left, case_changed_after_its_verdict, case_added_after_the_verdicts,
              remark_on_a_case_without_a_verdict, broken_case, no_case]


def before_the_evidence(monkeypatch, read) -> list:
    """What ``read()`` answers each time an approval without a passed review was made and its evidence is not stored
    yet: what an AI the approval itself started finds. The evidence is stored right after, as always."""
    found, store = [], exhaustion.approved

    def approved(*args):
        found.append(read())
        return store(*args)

    monkeypatch.setattr(exhaustion, "approved", approved)
    return found


def assert_approved(card):
    assert card.doc["doc_review_status"] == "approved" and card.states == ("done", "open")
    assert card.approval_kind == "all_judged"
    assert (len(card.records(judged.DECIDED)), len(card.records(judged.WITHDRAWN))) == (1, 0)
    assert (card.completion["cause"], card.completion["actor_kind"]) == ("no_review_submitted", "system")
    assert card.shown["judged_approval"] == {"doc_id": card.doc_id, "revision_no": int(card.doc["revision_no"] or 0)}


def assert_went_on(card, broken):
    """Approved unpassed with ``broken`` broken cases left, the next card opened."""
    assert card.doc["doc_review_status"] == "approved" and card.states == ("done", "open")
    assert card.approval_kind == "review_exhausted_continue"
    assert card.verdict == "auto_approved" and len(card.records(exhaustion.DECIDED)) == 1
    assert card.records(judged.DECIDED) == []
    assert card.shown["review_exhaustion_approval"]["left_broken"] == broken
    assert card.shown["left_broken"] is None


def assert_stopped(card, broken):
    """In review for a person because of ``broken`` broken cases, nothing decided for the card."""
    assert card.doc["doc_review_status"] != "approved" and card.states[0] == "review" and card.states[1] != "open"
    assert card.verdict == "not_passed:cases_left_broken" and card.wait_reason == "review_not_passed:cases_left_broken"
    assert card.completion is None and card.shown["left_broken"] == broken
    assert card.records(exhaustion.DECIDED) == card.records(judged.DECIDED) == []


def assert_in_review(card):
    assert card.doc["doc_review_status"] == "pending_review" and card.states[1] != "open"
    assert card.completion is None and card.shown["judged_approval"] is None


def assert_not_approved(card):
    assert_in_review(card)
    assert card.records(judged.DECIDED) == []


def assert_completed(card):
    """The review ended with every case digested: the server approved the card as passed by the review AI."""
    assert card.doc["doc_review_status"] == "approved" and card.states[0] == "done"
    scenario = scenario_store.get_scenario(card.scenario["scenario_id"])
    assert scenario_store.get_approval(scenario["approved_snapshot_id"])["approval_kind"] == "review_pass"
    assert card.completion["cause"] == "ai_review_passed"
