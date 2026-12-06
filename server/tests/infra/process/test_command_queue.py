"""The command queue: registration, admission, the worker's run and the callers' waiting.

State machine of a request (``command_runs.status``):
none -> queued (enqueue) | failed (line refused);
queued -> running (controller claims it) | cancelled (cancel) | failed (wait limit, refused later);
running -> completed | failed | cancelled (its worker), see test_command_queue_cancel and
test_command_queue_recovery for cancel, force end and restart recovery.
"""
import os

import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: some flowgate modules imported first form a circular import)
from flowgate.delivery.report.self_check import proof
from flowgate.infra.git.locks import instance_registry
from flowgate.infra.process import command_limits, command_queue, command_runs
from testkit import wait
from testkit.fakes.infra_process import command_settings, held, queue_controller, ram_ceilings  # noqa: F401
from testkit.seed import infra_process as seed

LINES = ("ai", "card", "test", "selfcheck")


def status_of(row):
    return command_runs.get(row["run_id"])["status"]


def finished(row, timeout=30):
    return command_queue.wait(row["run_id"], timeout_sec=timeout)


# -- registration --------------------------------------------------------------------------------

def test_registered_request_waits_in_the_queue_with_its_details(store, tmp_path):
    row = command_queue.enqueue("ai", ["tool", "--x"], tmp_path, env_ref="child", timeout_seconds=30,
                                source_ref="card:one", requested_by="u1")
    assert row["run_id"].startswith("cr_") and row["status"] == "queued"
    assert (row["cmd_line"], row["argv"], row["cwd"]) == ("ai", ["tool", "--x"], str(tmp_path))
    assert (row["env_ref"], row["timeout_seconds"], row["source_ref"], row["requested_by"]) == (
        "child", 30, "card:one", "u1")
    assert row["host_node_key"] == instance_registry.node_key() and row["summary"] == "tool --x"
    assert row["lease_owner"] is None and row["error_code"] is None and row["finished_at"] is None
    assert row["requeue_count"] == 0 and row["cancel_requested"] is False and row["enqueued_at"]


@pytest.mark.parametrize("line", LINES)
def test_every_line_accepts_a_request(store, tmp_path, line):
    assert command_queue.enqueue(line, ["x"], tmp_path)["status"] == "queued"


@pytest.mark.parametrize("line, argv", [("batch", ["x"]), ("", ["x"]), ("ai", []), ("ai", [1]), ("ai", ["x", None])])
def test_request_with_unknown_line_or_bad_argv_is_refused(store, tmp_path, line, argv):
    with pytest.raises(command_queue.QueueError):
        command_queue.enqueue(line, argv, tmp_path)
    assert command_queue.queued_counts() == {}


@pytest.mark.xfail(strict=True, raises=pytest.fail.Exception,
                   reason="server bug: enqueue accepts a plain string as argv (it is split into characters)")
def test_request_whose_argv_is_a_string_is_refused(store, tmp_path):
    with pytest.raises(command_queue.QueueError):
        command_queue.enqueue("ai", "echo hi", tmp_path)


@pytest.mark.parametrize("given, stored", [(None, 0), (-5, 0), (0, 0), (45, 45)])
def test_time_limit_of_a_request_is_never_negative(store, tmp_path, given, stored):
    assert command_queue.enqueue("ai", ["x"], tmp_path, timeout_seconds=given)["timeout_seconds"] == stored


def test_long_command_has_a_shortened_summary(store, tmp_path):
    summary = command_queue.enqueue("ai", ["x" * 300], tmp_path)["summary"]
    assert len(summary) == command_runs.SUMMARY_CHARS and summary.endswith("…")


def test_same_command_registered_twice_is_two_requests(store, tmp_path):
    first = command_queue.enqueue("ai", ["x"], tmp_path, source_ref="card:one")
    second = command_queue.enqueue("ai", ["x"], tmp_path, source_ref="card:one")
    assert first["run_id"] != second["run_id"]
    assert command_queue.queued_counts() == {"ai": 2}


@pytest.mark.parametrize("line", LINES)
def test_refused_line_records_a_failed_request_at_once(store, command_settings, tmp_path, line):
    command_settings(**{f"{line}_concurrency": 0})
    row = command_queue.run(line, ["x"], tmp_path)
    assert (row["status"], row["error_code"]) == ("failed", command_queue.DISABLED) and row["finished_at"]
    assert command_queue.dispatch_once() == 0 and command_queue.queued_counts() == {}


# -- admission: line concurrency, host, RAM budget -----------------------------------------------

def test_line_starts_its_oldest_requests_up_to_its_concurrency(store, held):
    first, second, third = (held.enqueue("ai") for _ in range(3))
    assert command_queue.dispatch_once() == 2
    rows = [command_runs.get(r["run_id"]) for r in (first, second, third)]
    assert [r["status"] for r in rows] == ["running", "running", "queued"]
    assert all(r["lease_owner"] and r["lease_until"] and r["started_at"] for r in rows[:2])
    assert command_queue.dispatch_once() == 0
    held.release()
    wait.until(lambda: all(status_of(r) == "completed" for r in (first, second)))
    assert command_queue.dispatch_once() == 1
    done = finished(third)
    assert done["status"] == "completed" and "held" in done["stdout_tail"]


def test_full_line_is_passed_over_for_a_younger_request_of_another_line(store, held, command_settings):
    command_settings(ai_concurrency=1)
    held.enqueue("ai")
    assert command_queue.dispatch_once() == 1
    waiting, card = held.enqueue("ai"), held.enqueue("card")
    assert command_queue.dispatch_once() == 1
    assert (status_of(waiting), status_of(card)) == ("queued", "running")


def test_request_of_another_host_is_left_to_that_host(store, tmp_path):
    command_runs.create("cr_elsewhere", "ai", "other-host", ["x"], str(tmp_path), env_ref=None,
                        timeout_seconds=0, source_ref=None, requested_by=None)
    assert command_queue.dispatch_once() == 0
    assert command_runs.get("cr_elsewhere")["status"] == "queued" and command_queue.queued_counts() == {}


def test_line_switched_off_after_registration_fails_the_waiting_request(store, command_settings, tmp_path):
    row = command_queue.enqueue("ai", ["x"], tmp_path)
    command_settings(ai_concurrency=0)
    assert command_queue.dispatch_once() == 0
    done = command_runs.get(row["run_id"])
    assert (done["status"], done["error_code"]) == ("failed", command_queue.DISABLED)


def test_request_needing_more_ram_than_the_budget_fails(store, ram_ceilings, command_settings, tmp_path):
    command_settings(ram_budget_mb=1024, ai_ram_mb=2048)
    row = command_queue.enqueue("ai", ["x"], tmp_path)
    assert command_queue.dispatch_once() == 0
    done = command_runs.get(row["run_id"])
    assert (done["status"], done["error_code"]) == ("failed", command_queue.OVER_BUDGET)


def test_request_waits_for_the_ram_a_running_one_holds(store, ram_ceilings, command_settings, tmp_path):
    command_settings(ram_budget_mb=4096, card_ram_mb=3072)
    holder = seed.claimed_run("ai", "holder#1", tmp_path, lease_offset=600, ram_mb=3072)
    card = command_queue.enqueue("card", seed.python_argv("print('ram')"), tmp_path, timeout_seconds=30)
    assert command_queue.dispatch_once() == 0 and status_of(card) == "queued"
    assert command_queue.usage()["reserved_mb"] == 3072
    assert command_runs.finish(holder["run_id"], "holder#1", command_runs.COMPLETED)
    assert command_queue.dispatch_once() == 1
    assert finished(card)["status"] == "completed"


def test_oldest_request_waiting_for_ram_is_not_overtaken_by_a_younger_one(store, ram_ceilings, command_settings,
                                                                          tmp_path):
    command_settings(ram_budget_mb=4096, card_ram_mb=3072, test_ram_mb=64)
    seed.claimed_run("ai", "holder#1", tmp_path, lease_offset=600, ram_mb=3072)
    card = command_queue.enqueue("card", ["x"], tmp_path)
    young = command_queue.enqueue("test", ["x"], tmp_path)
    assert command_queue.dispatch_once() == 0
    assert (status_of(card), status_of(young)) == ("queued", "queued")


# -- the worker's run ----------------------------------------------------------------------------

@pytest.mark.parametrize("code, exit_code, out, err", [
    ("print('hello')", 0, "hello", ""),
    ("import sys; sys.stderr.write('bad'); sys.exit(3)", 3, "", "bad"),
])
def test_started_request_ends_completed_with_the_process_result(store, tmp_path, code, exit_code, out, err):
    row = command_queue.enqueue("test", seed.python_argv(code), tmp_path, timeout_seconds=30)
    assert command_queue.dispatch_once() == 1
    done = finished(row)
    assert (done["status"], done["exit_code"], done["error_code"]) == ("completed", exit_code, None)
    assert out in (done["stdout_tail"] or "") and err in (done["stderr_tail"] or "")
    assert done["lease_until"] is None and done["finished_at"] and done["timed_out"] is False


def test_command_over_its_time_limit_fails_as_timed_out(store, held):
    row = held.enqueue("ai", timeout_seconds=1)
    assert command_queue.dispatch_once() == 1
    done = finished(row)
    assert (done["status"], done["error_code"], done["timed_out"]) == ("failed", command_queue.TIMED_OUT, True)


def test_unknown_env_reference_fails_the_request_without_running_it(store, tmp_path):
    row = command_queue.enqueue("ai", ["x"], tmp_path, env_ref="no_such_builder")
    assert command_queue.dispatch_once() == 1
    done = finished(row)
    assert (done["status"], done["error_code"]) == ("failed", command_queue.ENV_UNKNOWN)
    assert done["exit_code"] is None and done["target_pid"] is None


def test_registered_env_builder_and_the_run_marker_reach_the_command(store, tmp_path):
    command_queue.register_env("probe_env", lambda arg: {**os.environ, "PROBE_VALUE": arg or ""})
    code = f"import os; print(os.environ['PROBE_VALUE'], os.environ['{proof.MARKER_ENV}'])"
    row = command_queue.enqueue("ai", seed.python_argv(code), tmp_path, env_ref="probe_env:blue",
                                timeout_seconds=30)
    assert command_queue.dispatch_once() == 1
    done = finished(row)
    assert done["status"] == "completed" and f"blue {row['run_id']}" in done["stdout_tail"]


# -- callers waiting ------------------------------------------------------------------------------

def test_started_controller_runs_a_request_the_caller_waits_for(store, queue_controller, tmp_path):
    done = command_queue.run("ai", seed.python_argv("print('ran')"), tmp_path, timeout_seconds=30,
                             wait_timeout_sec=30)
    assert done["status"] == "completed" and "ran" in done["stdout_tail"]
    assert command_queue.start() is False


def test_wait_with_a_time_limit_returns_the_row_as_it_is(store, tmp_path):
    row = command_queue.enqueue("ai", ["x"], tmp_path)
    assert command_queue.wait(row["run_id"], timeout_sec=0)["status"] == "queued"


def test_wait_for_an_unknown_request_returns_nothing(store):
    assert command_queue.wait("cr_missing", timeout_sec=0) is None


def test_wait_with_a_cancel_answer_cancels_the_waiting_request(store, tmp_path):
    row = command_queue.enqueue("ai", ["x"], tmp_path)
    done = command_queue.wait(row["run_id"], cancelled=lambda: True)
    assert (done["status"], done["error_code"]) == ("cancelled", command_queue.CANCELLED)


# -- status lists -------------------------------------------------------------------------------------

def test_status_lists_show_waiting_and_running_requests_per_line(store, tmp_path):
    running = seed.claimed_run("ai", "holder#1", tmp_path, argv=["tool", "one"], lease_offset=600)
    waiting = command_queue.enqueue("ai", ["tool", "two"], tmp_path)
    card = command_queue.enqueue("card", ["tool", "three"], tmp_path)
    lists = command_queue.lists()
    assert [i["request_id"] for i in lists["ai"]["running"]] == [running["run_id"]]
    assert [i["request_id"] for i in lists["ai"]["waiting"]] == [waiting["run_id"]]
    assert [(i["request_id"], i["summary"], i["status"]) for i in lists["card"]["waiting"]] == [
        (card["run_id"], "tool three", "queued")]
    assert lists["test"] == {"waiting": [], "running": []}
    usage = command_queue.usage()
    assert (usage["running"]["ai"], usage["waiting"]["ai"], usage["waiting"]["card"]) == (1, 1, 1)
    assert command_queue.queued_counts() == {"ai": 1, "card": 1}


def test_lists_are_ordered_oldest_first_with_unstamped_last_and_capped():
    items = [{"request_id": "none", "enqueued_at": None}, {"request_id": "b", "enqueued_at": "2026-01-02"},
             {"request_id": "a", "enqueued_at": "2026-01-01"}]
    assert [i["request_id"] for i in command_queue.order_items(items, limit=2)] == ["a", "b"]
    assert [i["request_id"] for i in command_queue.order_items(items)] == ["a", "b", "none"]


# -- Self-check runs admitted on the same line -------------------------------------------------------

def test_selfcheck_run_on_a_switched_off_line_is_refused(store, command_settings):
    command_settings(selfcheck_concurrency=0)
    with pytest.raises(command_queue.Refused) as refused:
        command_queue.selfcheck_slot("scr_1", wait_sec=0)
    assert refused.value.reason == command_limits.DISABLED and refused.value.code("selfcheck") == "selfcheck_disabled"
    assert refused.value.text == command_limits.REFUSAL_TEXT[command_limits.DISABLED]


@pytest.mark.parametrize("cancelled, reason, detail", [
    (None, command_limits.WAIT_EXPIRED, None),
    (lambda: "lease_lost", command_limits.CANCELLED, "lease_lost"),
])
def test_selfcheck_run_does_not_get_a_line_a_request_holds(store, command_settings, tmp_path, cancelled, reason,
                                                           detail):
    command_settings(selfcheck_concurrency=1)
    seed.claimed_run("selfcheck", "holder#1", tmp_path, lease_offset=600)
    with pytest.raises(command_queue.Refused) as refused:
        command_queue.selfcheck_slot("scr_1", wait_sec=0, cancelled=cancelled)
    assert (refused.value.reason, refused.value.detail) == (reason, detail)


def test_selfcheck_run_with_room_gets_a_slot_that_only_it_may_spawn_under(store, tmp_path):
    slot = command_queue.selfcheck_slot("scr_1", wait_sec=0)
    try:
        assert slot.selfcheck_run == "scr_1" and slot.line == command_limits.SELFCHECK
        with pytest.raises(command_queue.QueueError):
            command_queue.spawn_selfcheck(slot, ["x"], tmp_path, {}, 5, "scr_2")
    finally:
        slot.release()


def test_selfcheck_run_needing_more_ram_than_the_budget_is_refused(store, ram_ceilings, command_settings):
    command_settings(ram_budget_mb=1024, selfcheck_ram_mb=2048)
    with pytest.raises(command_queue.Refused) as refused:
        command_queue.selfcheck_slot("scr_1", wait_sec=0)
    assert refused.value.reason == command_limits.OVER_BUDGET
