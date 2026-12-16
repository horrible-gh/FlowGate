"""A manual Git run that stops on a group update (pull) conflict.

Real Git + SQLite jobs. The update conflict session is shown as the group's conflict row
(git/status), so the ordinary conflict card works on it; resolving it lets the same run go on
to merge and push, aborting it stops the run with ``merge_aborted``.
"""
import threading

import pytest
from fastapi import HTTPException

from flowgate.infra.db.connection import get_store
from flowgate.delivery.gate.merge import review as gs
from flowgate.infra.git import execution as ex
from flowgate.delivery.gate.merge import conflict, resolver_continue
from flowgate.delivery.gate.repository import git_concurrency
from testkit.seed import infra_git
from testkit.seed.manual_merge import KEEP_OURS, NAMING_OURS, drive, on_base, tick, waiting_on_rewrite


def conflict_row(gid):
    rows = gs.project_git_status(gs._project_of_group(gid))["status"]["pending"]
    return next((r for r in rows if r["group_id"] == gid and r["status"] == "conflict"), None)


def waiting_on_update(slot):
    infra_git.edit(slot, "same.txt", "work\n")
    infra_git.upstream_change(slot, "same.txt", "base\n")
    run = infra_git.start_run(slot, scope="push")
    view = drive(slot, run["jobId"], lambda v: v["mergeId"] is not None)
    return slot.group_id, run["jobId"], view


@pytest.fixture
def next_runs(monkeypatch):
    """F179-2: the runs the server starts to go on, recorded instead of started; each is admitted as
    admission does (``bind_run``). No background loop: the tests call ``pump``."""
    started = []
    monkeypatch.setattr(resolver_continue, "ensure_loop", lambda: None)
    monkeypatch.setattr("flowgate.flow.graph.engine.nodes.ai_node_starter.api_base_url",
                        lambda user_id=None: "http://127.0.0.1:8000/flowgate/api/v1")
    monkeypatch.setattr("flowgate.delivery.gate.git_routes._resolve_conflict_mention_builder",
                        lambda **kwargs: kwargs)

    def start_run(**kwargs):
        run = {"run_id": f"run-next-{len(started) + 1}", "merge_id": kwargs["merge_id"],
               "action_scope": "resolve_conflict"}
        started.append({**kwargs, "run_id": run["run_id"]})
        resolver_continue.bind_run(run)
        return {"run_id": run["run_id"]}
    monkeypatch.setattr(resolver_continue, "_start_run", start_run)
    return started


def person_starts(merge_id, run_id="run-ai-1", provider_id="prov-a", api_base_url=None):
    """A person's [AI 호출] admitted as ``run_id``."""
    admit = lambda **_: resolver_continue.bind_run(  # noqa: E731
        {"run_id": run_id, "merge_id": merge_id, "action_scope": "resolve_conflict"})
    resolver_continue.human_started(admit, provider_id=provider_id, user_id="u1", locale="ko",
                                    messages=["keep both sides"])(api_base_url=api_base_url)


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
    from flowgate.ai.invoke.engine import chain_control, runtime
    gid, _job_id, merge_id = _on_the_next_run(slot)
    svc = runtime._svc()
    nxt = {"run_id": "run-next-1", "action_scope": "resolve_conflict", "merge_id": merge_id, "group_id": gid,
           "mode": "single", "status": "running", "cancel_event": threading.Event()}
    with svc._runs_lock:                 # run-next-1 is live in the engine
        svc._runs["run-next-1"] = nxt
    try:
        assert chain_control.cancel_run("run-ai-1") == {"ok": True, "run_id": "run-ai-1", "status": "finished"}
        assert nxt["cancel_event"].is_set() and nxt["status"] == "cancelling"   # the run going on now stops too
        assert progress(merge_id)["cancelled"] is True
    finally:
        with svc._runs_lock:
            svc._runs.pop("run-next-1", None)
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


def test_screen_reads_the_resolver_as_working_between_two_runs(slot, next_runs, monkeypatch):
    from starlette.requests import Request
    from flowgate.ai.invoke import routes as ai_routes
    gid, _job_id, merge_id = waiting_on_eight(slot)
    monkeypatch.setattr(ai_routes, "_require_user", lambda request: {"issued_to": "u1", "is_admin": True})
    request = Request({"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": []})

    def active(**asked):
        import json
        return json.loads(ai_routes.get_active_ai_invoke(gid, request, **asked).body)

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


def test_next_run_refused_at_admission_is_not_a_run_without_progress(slot, next_runs, monkeypatch):
    gid, job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    assert progress(merge_id)["stalls"] == 1
    refusal = [HTTPException(status_code=409, detail={"code": "run_in_progress", "message": "busy"})]

    def refuse(**_):
        raise refusal[0]
    monkeypatch.setattr(resolver_continue, "_start_run", refuse)
    assert resolver_continue.pump(merge_id) and "refusals" not in progress(merge_id)   # a wait, not a refusal
    refusal[0] = HTTPException(status_code=422, detail={"code": "provider_unavailable", "message": "AI off"})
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


def test_ai_service_is_reached_outside_the_continuation_lock(slot, next_runs, monkeypatch):
    """Admission holds the run registry lock while ``bind_run`` takes ``LOCK``: ``pump`` must not hold ``LOCK``
    while it looks a run up or starts one, or the two wait on each other."""
    from flowgate.ai.invoke import service as ai
    from flowgate.ai.invoke.engine.runtime import _runs_lock
    _gid, _job_id, merge_id = waiting_on_eight(slot)
    person_starts(merge_id)
    free = []

    def lock_free_elsewhere():
        got = []

        def probe():
            taken = resolver_continue.LOCK.acquire(timeout=2)
            if taken:
                resolver_continue.LOCK.release()
            got.append(taken)
        other = threading.Thread(target=probe)
        other.start()
        other.join()
        free.append(got == [True])

    lookup, start = ai.get_run_record, resolver_continue._start_run

    def looked_up(run_id):
        lock_free_elsewhere()
        return lookup(run_id)

    def admitted(**kwargs):
        lock_free_elsewhere()
        with _runs_lock:             # as _register_run: the registry lock, then bind_run
            return start(**kwargs)
    monkeypatch.setattr(ai, "get_run_record", looked_up)
    monkeypatch.setattr(resolver_continue, "_start_run", admitted)
    assert resolver_continue.pump(merge_id)     # running: the run is looked up, found ended, judged
    assert progress(merge_id)["phase"] == "pending"
    assert resolver_continue.pump(merge_id)     # pending: the next run is admitted
    assert [r["run_id"] for r in next_runs] == ["run-next-1"] and free and all(free)


def test_update_conflict_is_a_conflict_row_and_resolving_it_pushes(slot):
    gid, job_id, view = waiting_on_update(slot)
    # The run waits on the update session: still running, parked at the group update, nothing skipped.
    assert view["status"] == "running" and view["completed"] == ["commit"], view
    assert view["steps"][view["cursor"]] == "update" and not view["skipped"]
    session = gs.db_git.get_session(view["mergeId"])
    assert gs.db_git.session_kind(session) == gs.db_git.SESSION_KIND_GROUP_UPDATE
    # git/status names it as the group's conflict, the row the conflict card is drawn from.
    row = conflict_row(gid)
    assert row is not None and row["merge_id"] == view["mergeId"] and row["review_state"] is None
    assert git_concurrency.list_locks_in_scope(slot.project_id) == []
    # Waiting is no failure: another round keeps the same wait.
    assert ex.view(tick(job_id))["mergeId"] == view["mergeId"]
    resolved = conflict.resolve_conflicts(gid, view["mergeId"],
                                          [{"path": "same.txt", "content": "base\nwork\n"}], True)
    assert resolved["result"]["status"] == "updated"
    assert conflict_row(gid) is None
    done = drive(slot, job_id, lambda v: v["status"] != "running")
    assert done["status"] == "complete", done
    assert done["completed"] == ["commit", "update", "merge", "push"]
    assert on_base(slot, "same.txt") == "base\nwork\n"
    assert git_concurrency.list_locks_in_scope(slot.project_id) == []


def test_update_conflict_abort_stops_the_run(slot):
    gid, job_id, view = waiting_on_update(slot)
    before = slot.work("rev-parse", "HEAD")
    conflict.abort_merge(gid, view["mergeId"])
    stopped = drive(slot, job_id, lambda v: v["status"] != "running")
    assert stopped["status"] == "stopped" and stopped["error"] == "merge_aborted", stopped
    assert stopped["completed"] == ["commit"]
    assert conflict_row(gid) is None
    assert slot.work("rev-parse", "HEAD") == before
    # Nothing of the Flow reached the target: it still has the base side only.
    assert on_base(slot, "same.txt") == "base\n"


def test_update_conflict_sessions_picks_open_group_updates_of_listed_slots(merge_session_rows):
    from flowgate.infra.git import status
    open_sessions = [
        {"merge_id": 3, "group_id": "g1", "kind": gs.db_git.SESSION_KIND_GROUP_UPDATE},
        {"merge_id": 4, "group_id": "g2", "kind": gs.db_git.SESSION_KIND_MERGE},
        {"merge_id": 5, "group_id": "other", "kind": gs.db_git.SESSION_KIND_GROUP_UPDATE},
    ]
    merge_session_rows.open(open_sessions)
    found = status.update_conflict_sessions([{"group_id": "g1"}, {"group_id": "g2"}])
    assert list(found) == ["g1"] and found["g1"]["merge_id"] == 3
    merge_session_rows.open_unreadable(RuntimeError("db"))
    assert status.update_conflict_sessions([{"group_id": "g1"}]) == {}


def test_rewritten_side_is_refused_bare_recorded_as_ai_failure_then_accepted_declared(slot, next_runs):
    gid, job_id, view = waiting_on_rewrite(slot)
    merge_id = view["mergeId"]
    assert view["conflictAi"] is None
    files = [{"path": "naming.py", "content": NAMING_OURS}]
    # The update merge writes the base block too, so "both sides changed" can be judged here as well.
    assert "\n||||||| " in (slot.path / "naming.py").read_text(encoding="utf-8")
    # 1) Keeping one side without saying why is still refused, and nothing is written.
    person_starts(merge_id)
    with pytest.raises(conflict.GitServiceError) as refused:
        conflict.resolve_conflicts(gid, merge_id, files, True, resolver_run_id="run-ai-1")
    assert refused.value.code == "conflict_side_dropped"
    # 2) The refusal is on the session. That run ends with the conflict left: the server goes on with the
    #    same AI (F179-2), nothing failed is shown in between.
    attempt = conflict.list_conflicts(gid, merge_id)["resolver_attempt"]
    assert (attempt["run_id"], attempt["state"], attempt["code"]) == ("run-ai-1", "rejected", "conflict_side_dropped")
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-ai-1", "stop_code": "turn_limit"}) is False
    assert ex.view(tick(job_id))["conflictAi"] == {"state": "running", "runId": "run-ai-1"}
    assert resolver_continue.pump(merge_id) and [r["run_id"] for r in next_runs] == ["run-next-1"]
    #    The next run is refused the same way and ends: two runs in a row left the file, so it FAILED and
    #    both the conflicts answer and the waiting run say so (no more silent "waiting for conflict").
    with pytest.raises(conflict.GitServiceError):
        conflict.resolve_conflicts(gid, merge_id, files, True, resolver_run_id="run-next-1")
    assert conflict.note_resolver_finished(merge_id, {"run_id": "run-next-1", "stop_code": "turn_limit"}) is True
    waiting = ex.view(tick(job_id))
    assert waiting["status"] == "running" and waiting["mergeId"] == merge_id
    assert waiting["conflictAi"]["state"] == "failed"
    assert waiting["conflictAi"]["code"] == "conflict_side_dropped" and waiting["conflictAi"]["path"] == "naming.py"
    # 3) The same text with the declaration passes: every line the base added is still carried by
    #    the rewritten function (reworded), so no side was dropped. The same run goes on to push.
    resolved = conflict.resolve_conflicts(
        gid, merge_id, [{**files[0], "supersede": KEEP_OURS}], True, resolver_run_id="run-ai-2")
    assert resolved["result"]["status"] == "updated"
    done = drive(slot, job_id, lambda v: v["status"] != "running")
    assert done["status"] == "complete" and done["conflictAi"] is None, done
    assert on_base(slot, "naming.py") == NAMING_OURS


def test_declared_side_that_really_lost_a_line_is_still_refused_with_that_line(slot):
    # The rewritten function WITHOUT its log line: the base's two log lines are gone for real.
    lost = NAMING_OURS.replace(
        "        logger.info('flow naming skipped reason=%s flow=%s target=%s', step, flow, kind)\n", "")
    gid, job_id, view = waiting_on_rewrite(slot, ours=lost)
    merge_id = view["mergeId"]
    with pytest.raises(conflict.GitServiceError) as refused:
        conflict.resolve_conflicts(gid, merge_id, [{"path": "naming.py", "content": lost, "supersede": KEEP_OURS}],
                                   True, resolver_run_id="run-ai-3")
    assert refused.value.code == "conflict_supersede_invalid"
    problem = refused.value.details["files"][0]
    assert problem["condition"] == "dropped_lines_removed" and len(problem["removed_lines"]) == 2
    attempt = conflict.list_conflicts(gid, merge_id)["resolver_attempt"]
    assert attempt["code"] == "conflict_supersede_invalid" and attempt["line_count"] == 2
    assert "reason=empty_message" in attempt["lines"][0]
    assert ex.view(tick(job_id))["mergeId"] == merge_id      # still waiting, nothing committed


def test_resolver_that_resolved_everything_is_no_failure(merge_session_rows):
    merge_session_rows.stored({7: {"merge_id": 7, "status": "open", "group_id": "g"}})
    merge_session_rows.remaining([])
    assert conflict.note_resolver_finished(7, {"run_id": "r"}) is False
    merge_session_rows.stored({})
    assert conflict.note_resolver_finished(7, {"run_id": "r"}) is False


# ── a closed group update session is announced, whatever closed it ─────────────────────────────────────
# An update conflict never writes the group status, so nothing told an open screen that it had
# ended: the Flow tab kept its conflict mark after the session was aborted. Every close now sends
# git_status_changed (reason update_session_closed) for the group.

def test_update_conflict_abort_announces_the_closed_session(slot, gate_notices):
    gid, _job_id, view = waiting_on_update(slot)
    closed = gate_notices.listen()
    conflict.abort_merge(gid, view["mergeId"])
    assert closed() == [(gid, view["mergeId"], "aborted")]
    assert conflict_row(gid) is None


def test_update_conflict_resolve_announces_the_closed_session(slot, gate_notices):
    gid, _job_id, view = waiting_on_update(slot)
    closed = gate_notices.listen()
    conflict.resolve_conflicts(gid, view["mergeId"], [{"path": "same.txt", "content": "base\nwork\n"}], True)
    assert closed() == [(gid, view["mergeId"], "done")]


def test_closed_session_notice_waits_for_the_commit(slot, gate_notices):
    gid, _job_id, view = waiting_on_update(slot)
    closed = gate_notices.listen()
    with get_store().transaction():
        gs._announce_update_session_closed(view["mergeId"], "done")
        # A reader woken now would still find the session open.
        assert closed() == []
    assert closed() == [(gid, view["mergeId"], "done")]


def test_closed_session_notice_is_for_update_sessions_only(merge_session_rows, gate_notices):
    sessions = {
        3: {"merge_id": 3, "group_id": "g1", "kind": gs.db_git.SESSION_KIND_GROUP_UPDATE},
        4: {"merge_id": 4, "group_id": "g1", "kind": gs.db_git.SESSION_KIND_MERGE},
        5: {"merge_id": 5, "group_id": None, "kind": gs.db_git.SESSION_KIND_GROUP_UPDATE},
    }
    merge_session_rows.stored(sessions, kinds=True)
    merge_session_rows.project_of_groups("proj")
    closed = gate_notices.listen()
    for merge_id in (4, 5, 99):
        gs._announce_update_session_closed(merge_id, "aborted")
    assert closed() == []
    gs._announce_update_session_closed(3, "aborted")
    assert closed() == [("g1", 3, "aborted")]
    # Registered once on the session close notice.
    assert [cb.__name__ for cb in gs.db_git._close_listeners].count("_announce_update_session_closed") == 1
