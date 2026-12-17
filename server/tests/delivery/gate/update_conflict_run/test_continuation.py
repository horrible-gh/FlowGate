"""Server continuation, cancellation and handover of a manual conflict resolution."""
import threading

from fastapi import HTTPException

from flowgate.delivery.gate.merge import review as gs
from flowgate.delivery.gate.merge import conflict, resolver_continue
from flowgate.infra.git import execution as ex
from testkit.fakes.merge_resolver import live_resolver
from testkit.seed import infra_git
from testkit.seed.manual_merge import drive, person_starts, tick


def progress(merge_id):
    return gs.db_git.session_context(gs.db_git.get_session(merge_id)).get(resolver_continue.STATE_KEY)


PARTS = [f"part{i}.txt" for i in range(8)]


def waiting_on_eight(slot):
    for name in PARTS:
        infra_git.edit(slot, name, "work\n")
        infra_git.upstream_change(slot, name, "base\n")
    run = infra_git.start_run(slot, scope="push")
    view = drive(slot, run["jobId"], lambda v: v["mergeId"] is not None)
    assert len(gs.db_git.remaining_conflicts(view["mergeId"])) == 8
    return slot.group_id, run["jobId"], view["mergeId"]


def test_continue_rule_is_the_same_for_every_session():
    decide = resolver_continue.decide
    assert decide(8, 5, 1, "turn_limit") == (resolver_continue.CONTINUE, 0)
    assert decide(8, 8, 0, "provider_failed") == (resolver_continue.CONTINUE, 1)
    assert decide(8, 8, 1, "turn_limit") == (resolver_continue.HAND_OVER, 2)
    assert decide(8, 3, 0, "cancelled")[0] == resolver_continue.HAND_OVER


def test_turn_limit_with_files_left_goes_on_with_the_same_ai(slot, next_runs):
    gid, job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    conflict.resolve_conflicts(gid, merge_id, [{"path": p, "content": "base\nwork\n"} for p in PARTS[:3]],
                               False, resolver_run_id="run-ai-1")
    assert conflict.note_resolver_finished(
        merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit", "provider_id": "prov-a"}) is False
    assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"] is None
    waiting = ex.view(tick(job_id))
    assert waiting["status"] == "running" and waiting["conflictAi"] == {"state": "running", "runId": "run-ai-1"}
    assert resolver_continue.pump(merge_id) is True
    (nxt,) = next_runs
    assert (nxt["provider_id"], nxt["provider_pinned"], nxt["issued_to"], nxt["continuation_locale"],
            nxt["merge_id"], nxt["action_scope"]) == ("prov-a", True, "u1", "ko", merge_id, "resolve_conflict")
    assert nxt["mention_builder"]["messages"] == ["keep both sides"]
    state = progress(merge_id)
    assert (state["run_id"], state["phase"], state["start_remaining"], state["stalls"]) == ("run-next-1", "running", 5, 0)


def test_ai_failure_goes_on_once_then_two_runs_without_progress_hand_back(slot, next_runs):
    gid, job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    overloaded = {"run_id": "run-ai-1", "outcome": "error", "end_reason": "provider_failed",
                  "error_message": "overloaded", "provider_id": "prov-a"}
    assert conflict.note_resolver_finished(merge_id, overloaded) is False
    assert resolver_continue.pump(merge_id) is True
    assert [r["run_id"] for r in next_runs] == ["run-next-1"] and progress(merge_id)["stalls"] == 1
    # The next run leaves all eight as well: two in a row, handed back exactly as before.
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-next-1", "stop_code": "turn_limit"}) is True
    attempt = conflict.list_conflicts(gid, merge_id)["resolver_attempt"]
    assert (attempt["run_id"], attempt["state"], attempt["code"], attempt["remaining"]) == (
        "run-next-1", "failed", "turn_limit", 8)
    assert progress(merge_id) is None
    assert resolver_continue.pump(merge_id) is False and len(next_runs) == 1
    assert ex.view(tick(job_id))["conflictAi"]["state"] == "failed"


def test_person_stopping_the_run_is_not_continued(slot, next_runs):
    gid, _job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    conflict.resolve_conflicts(gid, merge_id, [{"path": PARTS[0], "content": "base\nwork\n"}],
                               False, resolver_run_id="run-ai-1")
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "end_reason": "cancelled"}) is True
    assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"]["code"] == "cancelled"
    assert progress(merge_id) is None
    assert resolver_continue.pump(merge_id) is False and next_runs == []


def test_stop_while_the_next_run_is_awaited_hands_back(slot, next_runs):
    from flowgate.ai.invoke.engine import chain_control
    gid, job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    conflict.resolve_conflicts(gid, merge_id, [{"path": PARTS[0], "content": "base\nwork\n"}],
                               False, resolver_run_id="run-ai-1")
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    assert ex.view(tick(job_id))["conflictAi"] == {"state": "running", "runId": "run-ai-1"}
    # The stop goes to the run id the screen shows; that run is over (here: no longer in memory either).
    assert chain_control.cancel_run("run-ai-1") == {"ok": True, "run_id": "run-ai-1", "status": "finished"}
    assert progress(merge_id) is None
    assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"]["code"] == "cancelled"
    assert resolver_continue.pump(merge_id) is False and next_runs == []


def _on_the_next_run(slot):
    """A person's run resolved one file and ended at its turn limit; the server went on to ``run-next-1``."""
    gid, job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    conflict.resolve_conflicts(gid, merge_id, [{"path": PARTS[0], "content": "base\nwork\n"}],
                               False, resolver_run_id="run-ai-1")
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    assert resolver_continue.pump(merge_id) is True
    state = progress(merge_id)
    assert (state["run_id"], state["run_ids"], state["phase"]) == ("run-next-1", ["run-ai-1", "run-next-1"], "running")
    return gid, job_id, merge_id


def test_stop_of_the_earlier_run_stops_the_next_run_and_hands_back(slot, next_runs):
    """The screen still shows run-ai-1 when the server has gone on to run-next-1; the stop goes to run-ai-1."""
    from flowgate.ai.invoke.engine import chain_control
    gid, _job_id, merge_id = _on_the_next_run(slot)
    with live_resolver(gid, merge_id, "run-next-1") as nxt:
        assert chain_control.cancel_run("run-ai-1") == {"ok": True, "run_id": "run-ai-1", "status": "finished"}
        assert nxt["cancel_event"].is_set() and nxt["status"] == "cancelling"   # the run going on now stops too
        assert progress(merge_id)["cancelled"] is True
    # run-next-1 ends (here: judged by the loop, as after its stop); the person gets the conflict back.
    assert resolver_continue.pump(merge_id) is True
    assert progress(merge_id) is None and len(next_runs) == 1
    attempt = conflict.list_conflicts(gid, merge_id)["resolver_attempt"]
    assert (attempt["run_id"], attempt["state"], attempt["code"]) == ("run-next-1", "failed", "cancelled")
    assert resolver_continue.pump(merge_id) is False and len(next_runs) == 1


def test_stop_of_the_earlier_run_while_the_run_after_is_awaited_hands_back_now(slot, next_runs):
    from flowgate.ai.invoke.engine import chain_control
    gid, _job_id, merge_id = _on_the_next_run(slot)
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-next-1", "stop_code": "turn_limit"}) is False
    assert progress(merge_id)["phase"] == "pending"
    assert chain_control.cancel_run("run-ai-1") == {"ok": True, "run_id": "run-ai-1", "status": "finished"}
    assert progress(merge_id) is None
    attempt = conflict.list_conflicts(gid, merge_id)["resolver_attempt"]
    assert (attempt["run_id"], attempt["state"], attempt["code"]) == ("run-next-1", "failed", "cancelled")
    assert resolver_continue.pump(merge_id) is False and len(next_runs) == 1


def test_late_stop_of_an_earlier_resolve_does_not_stop_a_new_press(slot, next_runs):
    _gid, _job_id, merge_id = _on_the_next_run(slot)
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-next-1", "end_reason": "cancelled"}) is True
    person_starts(merge_id, run_id="run-ai-2", provider_id="prov-b")
    assert progress(merge_id)["run_ids"] == ["run-ai-2"]
    assert resolver_continue.stop("run-ai-1", merge_id) is None
    assert resolver_continue.stop("run-next-1", merge_id) is None
    state = progress(merge_id)
    assert (state["run_id"], state["phase"], state.get("cancelled")) == ("run-ai-2", "running", None)


def test_screen_reads_the_resolver_as_working_between_two_runs(slot, next_runs, client):
    gid, _job_id, merge_id = waiting_on_eight(slot)

    def active(**asked):
        response = client.get("/api/v1/ai-invoke/active", params={"group_id": gid, **asked})
        assert response.status_code == 200, response.text
        return response.json()

    assert resolver_continue.going_on(gid) is None and active(conflict_resolve=True)["active"] is False
    person_starts(merge_id)
    conflict.resolve_conflicts(gid, merge_id, [{"path": PARTS[0], "content": "base\nwork\n"}],
                               False, resolver_run_id="run-ai-1")
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    # No run is live now; the conflict screens (and only they) still read the resolver as working.
    shown = active(conflict_resolve=True)
    assert (shown["active"], shown["run_id"], shown["status"], shown["action_scope"]) == (
        True, "run-ai-1", "running", "resolve_conflict")
    assert active()["active"] is False
    assert resolver_continue.pump(merge_id) is True
    assert resolver_continue.going_on(gid)["run_id"] == "run-next-1"
    # Stopped by a person: handed back, so the screen shows the conflict again.
    assert resolver_continue.stop("run-next-1", merge_id) == "run-next-1"
    assert resolver_continue.going_on(gid) is None and active(conflict_resolve=True)["active"] is False


def test_stop_after_the_judgment_but_before_the_run_finished_is_not_continued(slot, next_runs):
    gid, _job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    conflict.resolve_conflicts(gid, merge_id, [{"path": PARTS[0], "content": "base\nwork\n"}],
                               False, resolver_run_id="run-ai-1")
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    assert progress(merge_id)["phase"] == "pending"
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "end_reason": "cancelled"}) is True
    assert progress(merge_id) is None and resolver_continue.pump(merge_id) is False and next_runs == []


def test_stop_of_a_running_run_is_kept_over_a_restart(slot, next_runs):
    gid, _job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    conflict.resolve_conflicts(gid, merge_id, [{"path": PARTS[0], "content": "base\nwork\n"}],
                               False, resolver_run_id="run-ai-1")
    # cancel_run of the live run calls this; it is written on the session before the run's end is.
    assert resolver_continue.stop("run-ai-1", merge_id) == "run-ai-1" and progress(merge_id)["cancelled"] is True
    # Restart: the run is gone with its end never noted; the loop judges it from what was kept.
    assert resolver_continue.pump(merge_id) is True
    assert progress(merge_id) is None and next_runs == []
    assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"]["code"] == "cancelled"


def test_stopped_run_killed_with_exit_code_is_cancelled_not_ai_error(slot, next_runs):
    """A stop kills the running run (exit code -9): the card says stopped, not AI failure."""
    gid, _job_id, merge_id = waiting_on_eight(slot)
    killed = {"outcome": "error", "end_reason": "worker_error", "exit_code": -9, "error_message": "killed"}
    person_starts(merge_id)
    assert resolver_continue.stop("run-ai-1", merge_id) == "run-ai-1"     # the stop mark only
    assert conflict.note_resolver_finished(merge_id, {**killed, "run_id": "run-ai-1"}) is True
    attempt = conflict.list_conflicts(gid, merge_id)["resolver_attempt"]
    assert (attempt["code"], attempt.get("reason_summary")) == ("cancelled", None) and progress(merge_id) is None
    person_starts(merge_id, run_id="run-ai-2")                           # the run's own stop event
    event = threading.Event()
    event.set()
    assert conflict.note_resolver_finished(merge_id, {**killed, "run_id": "run-ai-2", "cancel_event": event}) is True
    assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"]["code"] == "cancelled" and next_runs == []


def test_new_person_start_drops_the_earlier_failure_and_a_late_end_changes_nothing(slot, next_runs):
    gid, job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "end_reason": "cancelled"}) is True
    assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"]["state"] == "failed"
    person_starts(merge_id, run_id="run-ai-2", provider_id="prov-b")
    assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"] is None
    # The earlier run's end arrives after the new run was admitted (its lease was released first).
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"] is None
    state = progress(merge_id)
    assert (state["run_id"], state["provider_id"], state["phase"], state["stalls"]) == ("run-ai-2", "prov-b", "running", 0)
    assert ex.view(tick(job_id))["conflictAi"] == {"state": "running", "runId": "run-ai-2"}


def test_next_run_starts_at_the_address_the_person_started_from(slot, next_runs):
    _gid, _job_id, merge_id = waiting_on_eight(slot)
    outside = "https://fg.example/flowgate/api/v1"
    person_starts(merge_id, api_base_url=outside)
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    assert progress(merge_id)["api_base_url"] == outside      # on the session: a restart reads it there
    assert resolver_continue.pump(merge_id)
    (nxt,) = next_runs
    assert nxt["api_base_url"] == outside and nxt["mention_builder"]["request"].url.hostname == "fg.example"
    assert progress(merge_id)["api_base_url"] == outside      # and the run after that too


def test_next_run_refused_at_admission_is_not_a_run_without_progress(slot, resolver_admission):
    gid, job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    assert progress(merge_id)["stalls"] == 1
    resolver_admission.refusal = HTTPException(status_code=409, detail={"code": "run_in_progress", "message": "busy"})
    assert resolver_continue.pump(merge_id) and "refusals" not in progress(merge_id)   # a wait, not a refusal
    resolver_admission.refusal = HTTPException(status_code=422, detail={"code": "provider_unavailable", "message": "AI off"})
    for n in range(1, resolver_continue.REFUSAL_LIMIT):
        assert resolver_continue.pump(merge_id)
        state = progress(merge_id)
        assert (state["phase"], state["stalls"], state["refusals"]) == ("pending", 1, n)
        assert conflict.list_conflicts(gid, merge_id)["resolver_attempt"] is None
        assert ex.view(tick(job_id))["conflictAi"]["state"] == "running"
    assert resolver_continue.pump(merge_id)
    attempt = conflict.list_conflicts(gid, merge_id)["resolver_attempt"]
    assert progress(merge_id) is None and (attempt["state"], attempt["code"]) == ("failed", "ai_error")
    assert "AI off" in attempt["reason_summary"]


def test_ai_service_is_reached_outside_the_continuation_lock(slot, next_runs, lock_checks):
    """Admission holds the run registry lock while ``bind_run`` takes ``LOCK``: ``pump`` must not hold ``LOCK``
    while it looks a run up or starts one, or the two wait on each other."""
    _gid, _job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    assert resolver_continue.pump(merge_id)     # running: the run is looked up, found ended, judged
    assert progress(merge_id)["phase"] == "pending"
    assert resolver_continue.pump(merge_id)     # pending: the next run is admitted
    assert [r["run_id"] for r in next_runs] == ["run-next-1"]
    assert {name for name, _ in lock_checks} == {"get_run_record", "start_run"}
    assert all(free for _, free in lock_checks)
