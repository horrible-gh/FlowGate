"""Which passes of a test card's cases came after a fix, and which failed cases of a Flow have not passed since.

One rule, whatever way the case came to pass: it failed before its pass now, and the source besides its tests differs
between the two. The case is every case that is the same one: of another test card under the same label and title, or
linked by ``retest_of`` (in the same card too).

A run's own fail stands for the source the run was made on, a verdict for the source it was given on. While its card
runs, that is the tree the run was made on; once the card ended, the Flow's tree and the branch of the card's line. A
verdict kept before its source was (``judged_source``) is placed by its time: the run's source while the card ran, else
the commit each branch was at. Only the same tree is compared at the two times: that an attempt's tree differs from the
Flow's, or one line from another, is no fix. What cannot be compared is a plain pass.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional

from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.flow.graph.ports import graph_source_hooks


@dataclass(frozen=True)
class _Verdict:
    """A fail or a pass of a case: a run's own outcome (no ``review_id``) or a review's verdict (no ``exec_id``: given
    without a run). ``order``: its time and, within a second, the order its record was made in."""
    case_id: str
    exec_id: Optional[str]
    review_id: Optional[str]
    at: datetime
    order: tuple


def _order(at, record_id: str) -> Optional[tuple]:
    moment = graph_source_hooks.moment(at)
    return moment and (moment, record_id.partition("_")[2])


def _before(one: _Verdict, other: _Verdict) -> bool:
    return one.order < other.order and one.at <= other.at


class _History:
    """The cases of a Flow with their fails and passes, removed cases included and cancelled runs left out."""

    def __init__(self, flow_id: str):
        self.cases = {case["case_id"]: case for case in store.list_flow_cases(flow_id)}
        self.fails: dict[str, list[_Verdict]] = {}
        self.passes: dict[str, list[_Verdict]] = {}
        self._ran_well: dict[str, list[_Verdict]] = {}      # runs that ended well, judged or not
        self._started: dict[str, Optional[tuple]] = {}
        self._began: dict[str, tuple] = {}                  # the first run or verdict of each card
        for run in store.list_flow_run_results(flow_id):
            order = self._started[run["exec_id"]] = _order(run["started_at"], run["exec_id"])
            self._begin(run["case_id"], order)
            if run["outcome"] in ("fail", "pass") and order:
                ended = graph_source_hooks.moment(run["finished_at"]) or order[0]
                kept = self.fails if run["outcome"] == "fail" else self._ran_well
                kept.setdefault(run["case_id"], []).append(
                    _Verdict(run["case_id"], run["exec_id"], None, ended, order))
        for review in store.list_flow_reviews(flow_id):
            verdict = self.verdict(review)
            if verdict and (verdict.exec_id is None or verdict.exec_id in self._started):
                self._begin(review["case_id"], verdict.order)
                kept = self.fails if review["verdict"] == "fail" else self.passes
                kept.setdefault(review["case_id"], []).append(verdict)

    def _begin(self, case_id: str, order: Optional[tuple]) -> None:
        scenario_id = self.cases[case_id]["scenario_id"]
        if order:
            self._began[scenario_id] = min(order, self._began.get(scenario_id, order))

    @staticmethod
    def verdict(review: dict) -> Optional[_Verdict]:
        order = _order(review["created_at"], review["review_id"])
        return order and _Verdict(review["case_id"], review["exec_id"], review["review_id"], order[0], order)

    def ran_well(self, case_id: str, exec_id: str) -> Optional[_Verdict]:
        """The run's own pass; None when it did not end well."""
        return next((run for run in self._ran_well.get(case_id, []) if run.exec_id == exec_id), None)

    def same(self, case_id: str) -> set[str]:
        """``case_id`` and the cases that are the same one, also through one another."""
        return self._reach(case_id, lambda at, other: _same_name(at, other) or at["retest_of"] == other["case_id"]
                           or other["retest_of"] == at["case_id"])

    def passed_since(self, case_id: str) -> bool:
        """The case, or one that tests it again, passed after its last fail or ran well and waits for its verdict."""
        last = max(self.fails[case_id], key=lambda fail: (fail.at, fail.order))
        again = self._reach(case_id, lambda at, other: _same_name(at, other) or other["retest_of"] == at["case_id"])
        return any(_before(last, passed) for key in again
                   for passed in (*self.passes.get(key, []), *self._ran_well.get(key, [])))

    def of_a_later_card(self, fail: _Verdict, passed: _Verdict) -> bool:
        """The fail is of a card that began later, of a run made after the one that passes: it says nothing of the
        earlier card."""
        failed, home = (self.cases[one.case_id]["scenario_id"] for one in (fail, passed))
        made = self._started.get(fail.exec_id) or fail.order
        run = self._started.get(passed.exec_id)
        return failed != home and self._began[failed] > self._began[home] and run is not None and made > run

    def _reach(self, case_id: str, linked) -> set[str]:
        if case_id not in self.cases:
            return {case_id}
        found, left = {case_id}, [self.cases[case_id]]
        while left:
            at = left.pop()
            for other in self.cases.values():
                if other["case_id"] not in found and linked(at, other):
                    found.add(other["case_id"])
                    left.append(other)
        return found


def _title(title) -> str:
    return " ".join(str(title or "").split())


def _same_name(one: dict, other: dict) -> bool:
    """Cases of two test cards under the same label and title."""
    return (one["scenario_id"] != other["scenario_id"] and one["case_label"] == other["case_label"]
            and bool(_title(one["title"])) and _title(one["title"]) == _title(other["title"]))


class _Sources:
    """The sources the verdicts of one reading stand for, each found once and only when it is asked for. A source is
    shaped as a run keeps it (``basis.product_changed``)."""

    def __init__(self, scenario: dict, doc: dict, history: _History):
        self._doc, self._flow_id, self._history = doc, scenario["flow_id"], history
        self._runs: dict[str, dict] = {}
        self._reviews: dict[str, dict] = {}
        self._ended: dict[tuple, bool] = {}
        self._lines: dict[str, Optional[str]] = {}
        self._untold: set = set()            # what this reading already failed to compare or find

    def fixed(self, fail: _Verdict, passed: _Verdict) -> bool:
        return bool(self._changed(fail, passed)) and not self._put_right(fail)

    def _put_right(self, fail: _Verdict) -> bool:
        """The fail was turned into a pass on the same run while the source was the same: only the verdict was wrong."""
        return fail.exec_id is not None and any(
            passed.exec_id == fail.exec_id and _before(fail, passed) and self._changed(fail, passed) is False
            for passed in self._history.passes.get(fail.case_id, []))

    def _changed(self, fail: _Verdict, passed: _Verdict) -> Optional[bool]:
        """Whether the source besides its tests differs between the two; None when it cannot be told."""
        ran_on = self._run_tree(passed)
        ran = ran_on is not None and self._run_tree(fail) is not None
        if ran and fail.exec_id == passed.exec_id:
            return False                     # a run is only judged on its own source while its card runs
        attempt, line, failed_line = self._in_attempt(passed), self._line(passed), self._line(fail)
        if ran:
            told = self._differs(self._run_tree(fail), ran_on)
            # equal trees are no fix wherever they are; a difference tells one only between trees of one kind
            if told is False or (told and attempt == self._in_attempt(fail) and line == failed_line):
                return told
        if line and attempt and ran_on is not None:      # it ran on what its line held, whatever the Flow's tree holds
            told = self._differs(self._line_tree(fail, line), self._line_tree(passed, line))
            if told is not None:
                return told
        told = [self._differs(self._flow_tree(fail), self._flow_tree(passed))]
        told += [self._differs(self._line_tree(fail, one), self._line_tree(passed, one))
                 for one in sorted({line, failed_line} - {None})]
        return True if True in told else None if None in told else False

    def _differs(self, before: Optional[dict], after: Optional[dict]) -> Optional[bool]:
        return test_basis.product_changed(self._doc, before, after, untold=self._untold) if before and after else None

    def _run(self, exec_id: str) -> dict:
        if exec_id not in self._runs:
            self._runs[exec_id] = store.get_run(exec_id) or {}
        return self._runs[exec_id]

    def _judged(self, verdict: _Verdict) -> dict:
        """What the review kept of the source it was given on; empty when it kept none."""
        if verdict.review_id is None:
            return {}
        if verdict.review_id not in self._reviews:
            self._reviews[verdict.review_id] = store.get_review(verdict.review_id) or {}
        kept = self._reviews[verdict.review_id].get("judged_source")
        return kept if isinstance(kept, dict) else {}

    def _on_run(self, verdict: _Verdict) -> bool:
        """The verdict stands for the source of its run: the run's own fail, or a verdict given while the card ran."""
        return verdict.exec_id is not None and (verdict.review_id is None or not self._card_ended(verdict))

    def _card_ended(self, verdict: _Verdict) -> bool:
        case = self._history.cases[verdict.case_id]
        key = (case["scenario_id"], verdict.at)
        if key not in self._ended:
            self._ended[key] = graph_source_hooks.card_ended_at(self._flow_id, case["node_key"], verdict.at)
        return self._ended[key]

    def _line(self, verdict: _Verdict) -> Optional[str]:
        """The branch of the line the verdict's card is on; None on the Flow's own."""
        node_key = self._history.cases[verdict.case_id]["node_key"]
        if node_key not in self._lines:
            self._lines[node_key] = graph_source_hooks.card_line(self._flow_id, node_key)
        return self._lines[node_key]

    def _line_tree(self, verdict: _Verdict, branch: str) -> Optional[dict]:
        """The source the line ``branch`` held at the verdict. The branch is gone once the line was joined."""
        kept = self._judged(verdict).get("line") or (
            _binding(self._run(verdict.exec_id)).get("line") if self._on_run(verdict) else None) or {}
        commit = kept.get("commit") if kept.get("branch") == branch else None
        commit = commit or test_basis.branch_commit(self._doc, verdict.at, branch=branch, untold=self._untold)
        return _as_run({"commit": commit, "dirty": False}) if commit else None

    def _in_attempt(self, verdict: _Verdict) -> bool:
        if verdict.exec_id is None:
            return bool(self._judged(verdict).get("attempt"))
        run = self._run(verdict.exec_id)
        return bool(run.get("attempt_id") or _binding(run).get("execution_token_id"))

    def _run_tree(self, verdict: _Verdict) -> Optional[dict]:
        """The source of the tree the case runs on, for a verdict given while its card ran."""
        judged = self._judged(verdict)
        if judged:
            return _as_run(judged.get("run_tree"))
        return self._run(verdict.exec_id) if self._on_run(verdict) else None

    def _flow_tree(self, verdict: _Verdict) -> Optional[dict]:
        """The source the Flow's tree held at the verdict."""
        kept = self._judged(verdict).get("flow_tree")
        if not kept and self._on_run(verdict):
            run = self._run(verdict.exec_id)
            if not self._in_attempt(verdict):
                return run
            kept = _binding(run).get("flow_tree")
        if kept:
            return _as_run(kept)
        commit = test_basis.branch_commit(self._doc, verdict.at, untold=self._untold)
        return _as_run({"commit": commit, "dirty": False}) if commit else None


def _binding(run: dict) -> dict:
    return (run.get("basis_detail") or {}).get("binding") or {}


def _as_run(source: Optional[dict]) -> Optional[dict]:
    return source and {"source_commit": source.get("commit"), "source_dirty": source.get("dirty"),
                       "basis_detail": {"binding": {key: source.get(key) for key in (
                           "product_source", "product_uncommitted")}}}


def passed_after_fix(scenario: dict, doc: Optional[dict], passing: dict[str, dict],
                     ran: Optional[dict[str, str]] = None) -> set[str]:
    """The case ids whose pass came after a fix, of ``passing`` (``{case_id: review}``, the verdicts that pass now) and
    of ``ran`` (``{case_id: exec_id}``, the runs that pass now by their own outcome, without a verdict)."""
    if not doc or not (passing or ran):
        return set()
    history = _History(scenario["flow_id"])
    if not history.fails:
        return set()
    sources, fixed = _Sources(scenario, doc, history), set()
    passes = {case_id: history.verdict(review) for case_id, review in passing.items()}
    passes.update({case_id: history.ran_well(case_id, exec_id) for case_id, exec_id in (ran or {}).items()})
    for case_id, passed in passes.items():
        if passed and any(sources.fixed(fail, passed) for same in history.same(case_id)
                          for fail in history.fails.get(same, [])
                          if _before(fail, passed) and not history.of_a_later_card(fail, passed)):
            fixed.add(case_id)
    return fixed


def unanswered(scenario: dict, items: Iterable[tuple[str, str]]) -> tuple[list[str], list[dict]]:
    """``(labels, failed cases)`` of new cases of the scenario (``items``: label and title) that name no case they test
    again: the labels no case of another test card has with the same title, and the Flow's failed cases that did not
    pass since. Both empty when nothing is to be asked."""
    history = _History(scenario["flow_id"])
    labels = [label for label, title in items if not any(_same_name(
        {"scenario_id": scenario["scenario_id"], "case_label": label, "title": title}, case)
        for case in history.cases.values())]
    failed = [history.cases[case_id] for case_id in history.fails if not history.passed_since(case_id)]
    return (labels, failed) if labels and failed else ([], [])
