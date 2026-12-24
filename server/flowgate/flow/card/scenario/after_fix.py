"""Which passes of a test card's cases came after a fix: the case failed in an earlier run, of the same card or of an
earlier test card of the Flow, and the source besides its tests changed between that run and the passing one.

A case of another test card is the same case when both its label and its title are the same, or when one names the
other (``retest_of``: a retest under another label or title).
"""
from __future__ import annotations

from typing import Optional

from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.runs import basis as test_basis


def passed_after_fix(scenario: dict, doc: Optional[dict], passing: dict[str, str]) -> set[str]:
    """The case ids of ``passing`` (``{case_id: exec_id}``, the runs that pass now) whose pass came after a fix.

    A pass whose sources cannot be compared is a plain pass, and so is one after a fail given without a run. Sources
    are compared only with an earlier failed run (of any definition version, cancelled ones left out)."""
    if not doc or not passing:
        return set()
    every = store.list_flow_cases(scenario["flow_id"])
    runs: dict[str, list[dict]] = {}
    for run in store.list_flow_run_results(scenario["flow_id"]):
        runs.setdefault(run["case_id"], []).append(run)
    untold: set = set()                      # the commits this reading already failed to compare
    return {case_id for case_id, exec_id in passing.items()
            if _fixed(doc, exec_id, [run for same in _same_cases(case_id, every) for run in runs.get(same, [])], untold)}


def _fixed(doc: dict, exec_id: str, runs: list[dict], untold: set) -> bool:
    at = next((_order(run) for run in runs if run["exec_id"] == exec_id), None)
    failed = [run["exec_id"] for run in runs if at and _order(run) < at and _failed(run)]
    if not failed:
        return False
    after = store.get_run(exec_id)
    return any(test_basis.product_changed(doc, store.get_run(before), after, untold=untold) for before in failed)


def _order(run: dict) -> tuple[str, str]:
    return str(run["started_at"] or ""), run["exec_id"]


def _failed(run: dict) -> bool:
    """The run's result was a fail: its newest review says so, or with no review its own outcome."""
    return (run["verdict"] or run["outcome"]) == "fail"


def _same_cases(case_id: str, every: list[dict]) -> set[str]:
    """``case_id`` and the cases of the Flow's other test cards that are the same case, also through one another."""
    by_id = {case["case_id"]: case for case in every}
    if case_id not in by_id:
        return {case_id}
    home, found, left = by_id[case_id]["scenario_id"], {case_id}, [by_id[case_id]]
    while left:
        at = left.pop()
        for other in every:
            if other["case_id"] not in found and other["scenario_id"] != home and _same(at, other):
                found.add(other["case_id"])
                left.append(other)
    return found


def _same(one: dict, other: dict) -> bool:
    if other["case_id"] == one["retest_of"] or one["case_id"] == other["retest_of"]:
        return True
    title = _title(one)
    return (bool(title) and title == _title(other) and one["case_label"] == other["case_label"]
            and other["state"] == "active")


def _title(case: dict) -> str:
    return " ".join(str(case["title"] or "").split())
