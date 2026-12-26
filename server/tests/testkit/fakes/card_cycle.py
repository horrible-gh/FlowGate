"""The stand-ins of the test card cycle tests (``tests/flow/card/test_test_card_cycle.py``): the review assignment, the
stored rows of a consumed review loop, the execution stage's finish, the scenario's case rows and the review
submission route, each with the server parts the cycle reads replaced. Every helper takes pytest's ``monkeypatch``."""
import json
import os
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

from flowgate.delivery.verify.repository import scenario_store
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import spec_results
from flowgate.flow.card.settings import brief_stage, test_cycle, ts_execution
from flowgate.flow.card.settings.review import assigned, exhaustion
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.workspace.document.repository import document_review_rounds as review_rounds

TEST_NODE = {"node_key": "k", "node_type": "document", "doc_type": "TS"}


def review_assignment(monkeypatch, plan_result_type, review_count=1):
    """The result review ``start_stage`` assigns after the execution AI (``exec-ai``) wrote the scenario."""
    rows = {("att", sa.RESULT, 0): {"attempt_id": "att", "stage": sa.RESULT, "seq": 0, "actor": sa.AI,
                                    "provider_id": "exec-ai", "plan_instruction_type": None,
                                    "plan_result_type": plan_result_type}}
    monkeypatch.setattr(sa.run_steps, "require_guard", lambda flow_id: None)
    monkeypatch.setattr(sa, "enabled", lambda: True)
    monkeypatch.setattr(sa.store, "read", lambda attempt, stage, seq: rows.get((attempt, stage, seq)))
    monkeypatch.setattr(sa.store, "has_any", lambda attempt: True)
    monkeypatch.setattr(sa.store, "insert_if_absent", lambda row: (row, False))
    monkeypatch.setattr(sa, "_initialize_pending", lambda *args: None)
    monkeypatch.setattr(sa, "_slot_value", lambda *args: (None, None))
    monkeypatch.setattr(sa.resolve, "read_card_role_inputs",
                        lambda flow_id, node: SimpleNamespace(stored={"review_count": review_count}))
    monkeypatch.setattr(sa.resolve, "resolve_role",
                        lambda *args, **kwargs: SimpleNamespace(outcome="ai", provider_id="review-ai", source="card"))
    monkeypatch.setattr(sa, "assignment_from", lambda stage, r, starter: {
        "actor": sa.AI, "provider_id": "review-ai", "provider_name": "review", "source": "card"})
    return sa.start_stage("flow", {"run_id": "run", "started_by": "u"}, TEST_NODE, "att", sa.RESULT_REVIEW, 0,
                          author=sa.AI, project_id="p")


def recorded_review_loops(monkeypatch):
    """The review loop requests a test card's brief review makes, in order; no AI starts."""
    loops = []

    def start(project_id, flow_id, doc_id, issued_to, loop, basis_note, node_key=None, **_options):
        loops.append(loop)
        return {"run_id": "loop"}

    monkeypatch.setattr(brief_stage.auto_approval, "start_review_loop", start)
    return loops


def no_stored_card_values(monkeypatch):
    """The card has no stored settings of its own."""
    monkeypatch.setattr(assigned.repository, "values", lambda flow_id, node_key: {})


def stored_card_values(monkeypatch, stored, next_card=True):
    """The card's stored settings are ``stored``; ``next_card``: a card comes after it."""
    monkeypatch.setattr(exhaustion.repository, "values", lambda flow_id, node_key: dict(stored))
    monkeypatch.setattr(exhaustion, "has_next_card", lambda flow_id, node_key: next_card)


def recorded_card_puts(monkeypatch):
    """New cards store nothing yet; every value ``card_init`` stores is recorded as ``(node_key, name, value)``."""
    from flowgate.ai.roles import card_init  # noqa: PLC0415
    puts = []
    monkeypatch.setattr(card_init.repository, "values", lambda flow_id, key: {})
    monkeypatch.setattr(card_init.repository, "put",
                        lambda flow_id, key, name, value, by, source=None: puts.append((key, name, value)) or True)
    monkeypatch.setattr(card_init.repository, "bump_version", lambda flow_id, key: None)
    return puts


def anchor_scenario(monkeypatch, anchors, change_seq=0):
    """The documents ``anchors`` (doc ids) anchor a test card scenario whose change number is the returned row's
    ``change_seq`` (change it to change the scenario). ``anchors`` None: no scenario may be read at all."""
    scenario = {"scenario_id": "tsn", "change_seq": change_seq}

    def by_anchor(doc_id):
        if anchors is None:
            raise AssertionError(f"the scenario of {doc_id} was read")
        return dict(scenario, anchor_doc_id=doc_id) if doc_id in anchors else None

    monkeypatch.setattr(scenario_store, "get_scenario_by_anchor", by_anchor)
    return scenario


class CardWorld:
    """The stored rows ``consume_loop_verdict`` reads and writes after the loop stopped: the review assignment, the
    node run in review, the scenario (revision 2, the rework's) and its change number (``scenario["change_seq"]``), the
    run events, the automatic approval (the contact that completes the node and starts the next card; the review round
    each approval pinned is kept in ``rounds``) and every person path (take-over, B-1, a new review).

    The loop's verdict rows: ``verdict_round`` is the round its last verdict was registered in (the round the world
    starts in), ``passed`` the round of a pass that answers the current submission (None: no pass). ``between`` (when
    set) runs right after the pass is read: a change made there lands between the pass and the approval.
    ``next_card``: a card comes after this one; ``broken``: the broken cases the scenario has."""

    def __init__(self, monkeypatch, a, doc, stored=None, change_seq=0, next_card=True, broken=()):
        self.key = (a["attempt_id"], a["stage"], a["seq"])
        self.rows = {self.key: dict(a, stage_state=sa.ACTIVE, verdict=None)}
        self.docs = {doc["doc_id"]: dict(doc)}
        self.events, self.approved, self.person, self.rounds = [], [], [], []
        mp = monkeypatch
        self.scenario = anchor_scenario(mp, [doc["doc_id"]], change_seq)
        self.verdict_round = review_rounds.round_revision(doc)
        self.passed, self.between = None, None
        mp.setattr(review_rounds, "decided_round", lambda d, review_run_id: self.verdict_round)
        mp.setattr(assigned.run_reads, "passed_round", self._passed_round)
        mp.setattr(assigned.flow_access, "with_flow_guard", lambda flow_id, body: body())
        mp.setattr(sa.store, "read", lambda attempt, stage, seq: self.rows.get((attempt, stage, seq)))
        mp.setattr(sa.store, "update_state", self._update_state)
        mp.setattr(sa, "current_review_assignment", lambda attempt, stage: self.rows.get(self.key))
        mp.setattr(sa, "issued_to_of", lambda node, run, actor=None: "u")
        mp.setattr(assigned.run_reads, "node_run",
                   lambda run_id, key: {"status": "review", "result_doc_id": doc["doc_id"], "stage": sa.RESULT})
        mp.setattr(assigned.run_reads, "attempt_hold", lambda *args: nullcontext(True))
        mp.setattr(assigned.run_steps, "document_row",
                   lambda doc_id: dict(self.docs[doc_id]) if doc_id in self.docs else None)
        mp.setattr(assigned.run_steps, "rejection_count", lambda d: d.get("rejection_count") or 0)
        mp.setattr(assigned.run_steps, "run_by_id", lambda run_id: {"run_id": run_id, "started_by": "u"})
        mp.setattr(assigned.run_steps, "run_node_row", lambda flow_id, run, key: dict(TEST_NODE))
        mp.setattr(assigned.run_steps, "taken_judged", lambda *args: False)
        mp.setattr(assigned.run_steps, "append_run_event",
                   lambda run_id, cause, reason, extra, ctx=None: self.events.append((cause, dict(extra))))
        mp.setattr(exhaustion, "records", lambda run_id, key, attempt, cause: [
            e for c, e in self.events if c == cause and e.get("node_key") == key and e.get("attempt_id") == attempt])
        mp.setattr(assigned.repository, "values", lambda flow_id, node_key: dict(stored or {}))
        mp.setattr(exhaustion, "has_next_card", lambda flow_id, node_key: next_card)
        mp.setattr(ts_execution.test_cycle, "broken_cases", lambda doc, measure=True: list(broken))
        mp.setattr(assigned, "approval_wait_reasons_for", lambda *args: [])
        mp.setattr(assigned.auto_approval, "approve", self._approve)
        for name in ("take_over_submission", "record_once", "open_review_stage_locked"):
            mp.setattr(assigned, name, lambda *args, _name=name, **kw: self.person.append(_name))

    def _passed_round(self, doc_id):
        passed = self.passed
        if self.between is not None:
            self.between()
        return passed

    def _update_state(self, attempt, stage, seq, state, new_state, verdict=None):
        row = self.rows[(attempt, stage, seq)]
        if row["stage_state"] != state:
            return False
        row.update(stage_state=new_state, verdict=verdict)
        return True

    def _approve(self, flow_id, doc_id, actor, authority=None, *, node_key=None, attempt_id=None, mark=None,
                 expected_revision=None, author=None, expected_round=None, cause=None):
        self.docs[doc_id]["doc_review_status"] = "approved"
        self.approved.append((doc_id, expected_revision, authority, node_key))
        self.rounds.append(expected_round)
        return True


def finish_direct(monkeypatch, left=None, *, may_return=True, ts=None):
    """The execution stage's finish (``_finish_direct``) with ``left`` as the cases still open — or, given ``ts`` (a
    scenario anchor), the self-check reading its scenario; returns its outcome and the calls it made."""
    calls = {}
    if ts is None:
        monkeypatch.setattr(ts_execution.test_cycle, "open_cases", lambda ts: left)
    monkeypatch.setattr(ts_execution.test_cycle, "may_return", lambda flow_id, key, attempt: may_return)
    monkeypatch.setattr(ts_execution, "load_context", lambda *args: SimpleNamespace(jobs=[]))
    monkeypatch.setattr(ts_execution.stages, "act_result_stage",
                        lambda ctx, node, a, issued_to, doc_id, plan, **kw: calls.setdefault("returned", kw) and None)
    monkeypatch.setattr(
        ts_execution.stages, "take_written_result",
        lambda ctx, node, a, issued_to, doc, plan, **kw: calls.setdefault("review", doc["doc_id"]) and None)
    monkeypatch.setattr(ts_execution.stages, "fail", lambda a, cause, *args, **kw: calls.setdefault("failed", cause))
    monkeypatch.setattr(ts_execution.run_steps, "set_dispatch_error", lambda run_id, key, error: None)
    outcome = ts_execution._finish_direct(
        {"run_id": "run"}, TEST_NODE, {"provider_id": "exec-ai"}, "att", ts or {"doc_id": "ts", "project_id": "p"},
        {"instruction_type": None, "result_type": "TS"}, {"group_id": "flow", "issued_to": "u"}, [])
    return outcome, calls


def exhaustion_decisions(monkeypatch, rows, decided=exhaustion.DECIDED):
    """The run's server decisions of the cause ``decided`` (the spent review count's by default) are ``rows``; returns
    the reads made ``(run_id, node_key, attempt_id, cause)``."""
    asked = []

    def records(run_id, node_key, attempt_id, cause):
        asked.append((run_id, node_key, attempt_id, cause))
        return list(rows) if cause == decided else []
    monkeypatch.setattr(exhaustion, "records", records)
    return asked


@contextmanager
def refused_approvals(monkeypatch):
    """``with refused_approvals(monkeypatch):`` the gates of the automatic approval refuse every document, as for one
    whose body cannot be read for a moment (``approval_refused``)."""
    def refuse(doc):
        raise RuntimeError("the document body could not be read")

    with monkeypatch.context() as patch:
        patch.setattr(assigned.auto_approval, "completion_gates", refuse)
        yield


class ServerStopped(BaseException):
    """The server process ended here: no handler of the code under test answers it."""


@contextmanager
def server_stops_at_the_completion(monkeypatch, *, applied):
    """``with server_stops_at_the_completion(monkeypatch, applied=True):`` the server ends once the completion an
    approval recorded is committed and applied (the card done), or, ``applied`` False, committed and not applied yet.
    Nothing after that point runs. An error when no completion was recorded."""
    from flowgate.flow.card.completion import completion

    apply = completion.apply

    def stop(flow_id, completion_id):
        if applied:
            apply(flow_id, completion_id)
        raise ServerStopped(completion_id)

    with monkeypatch.context() as patch:
        patch.setattr(completion, "apply", stop)
        try:
            yield
        except ServerStopped:
            return
    raise AssertionError("no completion was recorded")


def stored_requests(monkeypatch, rows):
    """The attempt's stored requests are ``rows``."""
    store = SimpleNamespace(_fetch_all=lambda statement: rows)
    monkeypatch.setattr("flowgate.infra.db.connection.get_store", lambda: store)


def finishing_spec_run(monkeypatch, run):
    """``finalize_spec_results`` reads ``run`` on the card's own cycle and may not start a report, a failure review
    or a chain."""
    def refused(*args, **kwargs):
        raise AssertionError("no report, failure review or chain on the card's own cycle")

    monkeypatch.setattr(spec_results, "writes_no_report", lambda doc: True)
    monkeypatch.setattr(spec_results.db_test_runs, "get_run", lambda run_id: run)
    monkeypatch.setattr(spec_results, "_emit_finished", lambda *args: None)
    for name in ("assemble_tsr", "_handle_spec_failure", "continue_chain_after_test_gate"):
        monkeypatch.setattr(spec_results, name, refused)


def open_cases_of(monkeypatch, rows, *, meta, judged=None, raised=False):
    """The cases the self-check leaves open for the scenario whose stored run holds ``rows`` and ``meta``, with the
    source now judged as ``judged`` (or its measurement failing)."""
    record = {"run_id": "r1", "result_meta": json.dumps(meta)}
    monkeypatch.setattr(spec_results, "current_case_rows", lambda doc, parsed=None: (record, rows))

    def verdict(doc, basis, cases=None, **kw):
        if raised:
            raise RuntimeError("worktree gone")
        return judged

    monkeypatch.setattr(test_basis, "verdict", verdict)
    return [(c["case_id"], c.get("reason")) for c in test_cycle.open_cases({"doc_id": "ts"})]


def document_review(monkeypatch, rows, *, own_cycle=True):
    """A TS of the document era whose document keeps the case rows ``rows``, run on the source ``B1`` that is the
    source now; ``own_cycle`` False: a TS outside the test card's own cycle."""
    record = {"run_id": "r1", "result_meta": json.dumps({"test_basis": {"basis_id": "B1"}})}
    monkeypatch.setattr(test_cycle, "scenario_only", lambda doc: own_cycle)
    monkeypatch.setattr(test_cycle, "scenario_of", lambda doc: None)
    monkeypatch.setattr(spec_results, "current_case_rows", lambda doc, parsed=None: (record, rows))
    monkeypatch.setattr(test_basis, "verdict",
                        lambda doc, basis, cases=None, **kw: {"state": test_basis.VALID, "live_basis_id": "B1"})


def review_end_of(monkeypatch, rows, *, own_cycle=True):
    """What the end of a review of such a TS (``document_review``) comes to."""
    document_review(monkeypatch, rows, own_cycle=own_cycle)
    return test_cycle.review_end({"doc_id": "ts", "type_code": "TS", "group_id": "flow"}, None)


def review_submission_route(monkeypatch, rows):
    """The review submission route with the scenario ``ts`` on the card's own cycle, case rows ``rows`` and a token
    of its card; recording the review provenance is an error. Returns the route module."""
    key = "FLOWGATE_AGENT_PEPPER_ID"        # the route's imports may mirror it into the environment: put back after
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)
    from flowgate.flow.card.identity import document_mentions
    from flowgate.flow.graph.run import integration as run_integration
    from flowgate.shared import ai_run_ports
    from flowgate.workspace.document.inbox import routes_review

    doc = {"doc_id": "ts", "type_code": "TS", "group_id": "flow", "project_id": "p", "revision_no": 2}
    monkeypatch.setattr(routes_review.token_service, "verify",
                        lambda raw: {"issued_to": "u", "project": "p", "token_id": "t", "group_id": "flow"})
    monkeypatch.setattr(routes_review, "_check_context_binding", lambda **kw: None)
    monkeypatch.setattr(routes_review, "has_permission", lambda *args: True)
    monkeypatch.setattr(routes_review.db_docs, "get_by_id", lambda doc_id: dict(doc))
    monkeypatch.setattr(routes_review, "_disposed_group_fail", lambda *args: None)
    monkeypatch.setattr(routes_review, "_encoding_guard", lambda **kw: None)
    monkeypatch.setattr(document_mentions, "find", lambda *args: [])

    def recorded(*args, **kwargs):
        raise AssertionError("a refused verdict records nothing")

    monkeypatch.setattr(routes_review, "_review_provenance", recorded)
    document_review(monkeypatch, rows)
    monkeypatch.setitem(ai_run_ports._handlers, ai_run_ports.SCENARIO_ONLY, run_integration._scenario_only)
    monkeypatch.setitem(ai_run_ports._handlers, ai_run_ports.CASE_REVIEW_END, run_integration._case_review_end)
    return routes_review


def review_run(monkeypatch, doc, run_id):
    """A live review run ``run_id`` of ``doc`` (the inbox registers its verdicts under ``run_id``) with the end of a
    test card's review wired; returns ``token(issued_to)``, which issues a new review token of the run for ``doc`` (as
    a stage retry does) and returns its raw value."""
    key = "FLOWGATE_AGENT_PEPPER_ID"        # the inbox's imports may mirror it into the environment: put back after
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)
    from flowgate.account.identity.tokens import service as token_service  # noqa: PLC0415
    from flowgate.ai.invoke.engine import runtime  # noqa: PLC0415
    from flowgate.flow.graph.run import integration as run_integration  # noqa: PLC0415
    from flowgate.shared import ai_run_ports  # noqa: PLC0415

    monkeypatch.setitem(runtime._svc()._runs, run_id, {
        "run_id": run_id, "group_id": doc["group_id"], "status": "running", "doc_ref": doc["doc_id"],
        "action_scope": "review"})
    monkeypatch.setitem(ai_run_ports._handlers, ai_run_ports.SCENARIO_ONLY, run_integration._scenario_only)
    monkeypatch.setitem(ai_run_ports._handlers, ai_run_ports.CASE_REVIEW_END, run_integration._case_review_end)

    def token(issued_to):
        return token_service.issue(project=doc["project_id"], group_id=doc["group_id"], action_scope="review",
                                   doc_ref=doc["doc_id"], issued_to=issued_to, ai_run_id=run_id)["raw_token"]
    return token


def scenario_changed_at_review_write(monkeypatch, scenario_id):
    """A change of the scenario lands inside the review registration, right after its review row is written; returns
    ``restore()``, after which a registration writes as before."""
    from flowgate.workspace.document.repository import document_reviews  # noqa: PLC0415

    original = document_reviews.insert_review

    def insert(*args, **kwargs):
        row = original(*args, **kwargs)
        scenario_store.bump_change_seq(scenario_id)
        return row

    monkeypatch.setattr(document_reviews, "insert_review", insert)
    return lambda: monkeypatch.setattr(document_reviews, "insert_review", original)


def scenario_on_cards(monkeypatch, showing):
    """The scenario is shown on the cards ``showing`` (a list, or the exception reading the card lines raises) while
    an attempt of the old path (its result a TSR) runs it."""
    from flowgate.flow.card.documents import lines as card_lines  # noqa: PLC0415
    from flowgate.flow.graph.run import integration as run_integration  # noqa: PLC0415
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415
    from flowgate.shared import ai_run_ports  # noqa: PLC0415

    def nodes(flow_id, doc_id):
        if isinstance(showing, Exception):
            raise showing
        return showing

    monkeypatch.setattr(card_lines, "node_keys_showing", nodes)
    monkeypatch.setitem(ai_run_ports._handlers, ai_run_ports.ON_TEST_CARD, run_integration._on_test_card)
    monkeypatch.setattr(run_store, "active_run", lambda flow_id: {"run_id": "run"})
    monkeypatch.setattr(run_store, "active_attempt_id", lambda run_id, key: "att")
    monkeypatch.setattr(sa, "stage_plan", lambda attempt: {"instruction_type": "T", "result_type": "TSR"})


def approval_admission(monkeypatch):
    """``admit_on_approval`` for a test card's scenario; opening a report fails the test."""
    from flowgate.ai.invoke import spec_execution  # noqa: PLC0415
    from flowgate.delivery.verify.runs import service as runner  # noqa: PLC0415

    def opened(*args, **kwargs):
        raise AssertionError("no report for a test card's scenario")

    monkeypatch.setattr(spec_execution, "_insert_run", lambda *args, **kwargs: {"run_id": "r1"})
    monkeypatch.setattr(spec_execution.db_test_runs, "get_run", lambda run_id: None)
    monkeypatch.setattr(spec_results, "writes_no_report", lambda doc: True)
    monkeypatch.setattr(runner, "open_execution_tsr", opened)
    return spec_execution.admit_on_approval
