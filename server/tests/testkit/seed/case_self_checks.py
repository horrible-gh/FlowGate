"""Test cases a chat AI may ask to judge itself: a test card's scenario with manual cases, and their runs."""
from contextlib import contextmanager

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}


def scenario(flow, user, *labels):
    """``(scenario, [case, ...])`` of a new test card of ``flow``."""
    from flowgate.flow.card.scenario import service
    from testkit.seed import flow_card

    node = flow_card.test_card(flow, user)
    row, _made = service.ensure_scenario(flow["group_id"], node["node_key"], by=user["user_id"])
    return row, service.register_cases(row, [{"case_label": label, **MANUAL} for label in labels], by="ai")


def start(row, case, user):
    """A run of the case that is left running; its ``exec_id``."""
    from flowgate.flow.card.scenario import service

    run, = service.start_runs(row, [case["case_id"]], _person(user))
    return run["exec_id"]


def carry_out(row, case, user, **result):
    """A run of the case with its result (``done`` / ``pass`` when none is given); its ``exec_id``."""
    from flowgate.flow.card.scenario import service

    run, = service.start_runs(row, [case["case_id"]], _person(user))
    service.record_result(run, result or {"state": "done", "outcome": "pass"}, _person(user))
    return run["exec_id"]


@contextmanager
def held(exec_id):
    """Another writer's open transaction on the run: a write that waits for the run goes on when the block ends."""
    from flowgate.infra.db.connection import get_store

    with get_store().transaction() as store:
        store._execute("UPDATE test_case_runs SET state = state WHERE exec_id = ?", [exec_id])
        yield


def verdicts(exec_id):
    """The verdicts stored on the run, the oldest first."""
    from flowgate.delivery.verify.repository import scenario_store

    return [row["verdict"] for row in scenario_store.list_run_reviews(exec_id)]


def _person(user):
    return {"kind": "human", "user_id": user["user_id"], "name": "tester", "is_admin": True}
