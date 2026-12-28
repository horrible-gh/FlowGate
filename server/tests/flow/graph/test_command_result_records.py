"""``GET /runs/{run_id}/command-result``: the AI launch records a command tells (their output, their refusals, the
command they belong to, which of them fail it), the whole answer compared with
``expected_command_results/<case>.json``."""
from datetime import datetime, timedelta

import pytest

from testkit import command_result_view as view
from testkit.fakes.flow_graph_command_result import command_clock  # noqa: F401  (fixture)
from testkit.seed import ai_invoke, flow_graph
from testkit.seed import flow_graph_command_result as results


@pytest.fixture
def line(flow, admin_user, command_clock):  # noqa: F811
    """A run whose AI works on card ``a``: ``results.working`` with ``key`` and ``names``."""
    made = results.working(flow, admin_user)
    return {**made, "key": made["keys"]["a"], "names": {"<ai>": made["provider"]["id"]}}


def shifted(told: str, ms: int) -> str:
    return (datetime.fromisoformat(told) + timedelta(milliseconds=ms)).isoformat(timespec="milliseconds")


def told_records(body) -> list[str]:
    return [message["inv_id"] for message in body["command_result"]["messages"] if message["kind"] == "invocation"]


def test_where_the_output_of_a_launch_comes_from(client, admin_user, line):
    run_id, key, names = line["run_id"], line["key"], line["names"]

    results.command_record(run_id, key, "own-output", "call_failed", result_detail="exit_nonzero", exit_code=1)
    results.launch_output("own-output", body="The answer of this launch.", stderr_tail="own stderr",
                          detail="own detail", register_errors_json='["not registered"]')
    view.expect("output_of_the_launch", view.read(client, run_id), names)

    ai_invoke.finished_run(line["document"], admin_user, run_id="aiv_expected", last_message="The run's last message.",
                           stderr_tail="run stderr", stop_code="run_stop")
    for number, inv_id in ((1, "first-launch"), (2, "last-launch")):
        results.command_record(run_id, key, inv_id, "call_failed", ai_run_id="aiv_expected", launch_no=number)
    view.expect("output_of_the_run", view.read(client, run_id), names)

    results.command_record(run_id, key, "run-is-gone", "call_failed")
    view.expect("output_not_preserved", view.read(client, run_id), names)

    results.command_record(run_id, key, "still-running", "running")
    results.command_record(run_id, key, "never-launched", "admission_refused")
    view.expect("output_none", view.read(client, run_id), names)


def test_refused_start_tells_the_reason_of_its_card(client, line):
    provider = line["provider"]
    results.run_event(line["run_id"], "stage_failed", "start_failed", node_key=line["key"], stage="result",
                      fail_cause="start_failed", provider_id=provider["id"], provider_name=provider["name"],
                      fail_detail={"reason": "owner_no_project_access", "requested_provider_id": provider["id"]})

    results.command_record(line["run_id"], line["key"], "refused", "admission_refused", requested_ai_id=provider["id"])

    view.expect("refusal_reason", view.read(client, line["run_id"]), line["names"])


def test_same_refusal_twice_is_told_once(client, line):
    for inv_id in ("refused-first", "refused-again"):
        results.command_record(line["run_id"], line["key"], inv_id, "admission_refused",
                               requested_ai_id=line["provider"]["id"])

    body = view.read(client, line["run_id"])

    assert told_records(body) == ["refused-first"]
    view.expect("repeated_refusal", body, line["names"])


def test_start_refused_while_the_same_execution_runs_is_left_out(client, line):
    same = {"graph_exec_id": "execution-expected"}
    results.command_record(line["run_id"], line["key"], "launched", "running", **same)
    results.command_record(line["run_id"], line["key"], "duplicate", "admission_refused",
                           result_detail="run_in_progress", **same)

    body = view.read(client, line["run_id"])

    assert told_records(body) == ["launched"]
    view.expect("duplicate_start", body, line["names"])


def test_records_belong_to_the_command_whose_time_they_were_made_in(client, flow, admin_user,
                                                                   command_clock):  # noqa: F811
    waiting = results.waiting(flow, admin_user)
    run_id = waiting["run_id"]
    first = view.read(client, run_id)["command_result"]
    command_clock.advance(1000)
    flow_graph.start(flow, admin_user)
    second = view.read(client, run_id)["command_result"]
    assert second["command_seq"] > first["command_seq"] and second["ended"]
    assert shifted(first["ended_at"], 1) < shifted(second["started_at"], -1)

    for inv_id, at in {
        "before-first": shifted(first["started_at"], -1), "at-first-start": first["started_at"],
        "at-first-end": first["ended_at"], "after-first-end": shifted(first["ended_at"], 1),
        "before-second": shifted(second["started_at"], -1), "at-second-start": second["started_at"],
        "at-second-end": second["ended_at"], "after-second-end": shifted(second["ended_at"], 1),
    }.items():
        results.command_record(run_id, waiting["keys"]["a"], inv_id, at=at)
    older, latest = view.read(client, run_id, first["command_seq"]), view.read(client, run_id)

    assert told_records(older) == ["at-first-start", "at-first-end"]
    assert told_records(latest) == ["at-second-start", "at-second-end"]
    view.expect("records_of_the_first_command", older)
    view.expect("records_of_the_second_command", latest)


def test_record_made_long_after_the_start_of_a_command_still_going(client, line, command_clock):  # noqa: F811
    command_clock.advance(10000)

    results.command_record(line["run_id"], line["key"], "much-later")

    view.expect("record_of_a_running_command", view.read(client, line["run_id"]), line["names"])


def test_failed_launch_counts_only_after_the_last_success(client, line):
    run_id, key = line["run_id"], line["key"]
    results.command_record(run_id, key, "failed-first", "call_failed")
    results.command_record(run_id, key, "succeeded-next")
    view.expect("failure_before_success", view.read(client, run_id), line["names"])

    results.command_record(run_id, key, "failed-last", "call_failed")

    view.expect("failure_after_success", view.read(client, run_id), line["names"])


def test_failed_responder_whose_question_went_to_a_person_is_no_failure(client, admin_user, line):
    item_id = results.handed_question(line["document"], admin_user, "aiv_responder")

    results.command_record(line["run_id"], line["key"], "responder", "call_failed", origin_kind="card_qa",
                           inv_role="qa_response", purpose="qa_response", qa_item_id=str(item_id),
                           qa_card_class="qa_legacy")

    view.expect("question_handed_to_a_person", view.read(client, line["run_id"]), line["names"])


def test_unreadable_model_list_of_a_record_tells_no_model(client, line):
    results.command_record(line["run_id"], line["key"], "broken-models", confirmed_model_state="confirmed",
                           confirmed_model_values_json="not json", confirmed_coverage="full", unverifiable_reason=None,
                           actual_ai_id=line["provider"]["id"], actual_ai_name=line["provider"]["name"])

    view.expect("broken_model_list", view.read(client, line["run_id"]), line["names"])
