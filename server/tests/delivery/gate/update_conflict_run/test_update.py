"""A manual Git run that stops on a group update (pull) conflict.

Real Git + SQLite jobs. The update conflict session is shown as the group's conflict row
(git/status), so the ordinary conflict card works on it; resolving it lets the same run go on
to merge and push, aborting it stops the run with ``merge_aborted``.
"""
import pytest

from flowgate.infra.db.connection import get_store
from flowgate.delivery.gate.merge import review as gs
from flowgate.infra.git import execution as ex
from flowgate.delivery.gate.merge import conflict, resolver_continue
from flowgate.delivery.gate.repository import git_concurrency
from testkit.seed import infra_git
from testkit.seed.manual_merge import KEEP_OURS, NAMING_OURS, drive, on_base, person_starts, tick, waiting_on_rewrite


def conflict_row(slot):
    rows = gs.project_git_status(slot.project_id)["status"]["pending"]
    return next((r for r in rows if r["group_id"] == slot.group_id and r["status"] == "conflict"), None)


def waiting_on_update(slot):
    infra_git.edit(slot, "same.txt", "work\n")
    infra_git.upstream_change(slot, "same.txt", "base\n")
    run = infra_git.start_run(slot, scope="push")
    view = drive(slot, run["jobId"], lambda v: v["mergeId"] is not None)
    return slot.group_id, run["jobId"], view


def test_update_conflict_is_a_conflict_row_and_resolving_it_pushes(slot):
    gid, job_id, view = waiting_on_update(slot)
    # The run waits on the update session: still running, parked at the group update, nothing skipped.
    assert view["status"] == "running" and view["completed"] == ["commit"], view
    assert view["steps"][view["cursor"]] == "update" and not view["skipped"]
    session = gs.db_git.get_session(view["mergeId"])
    assert gs.db_git.session_kind(session) == gs.db_git.SESSION_KIND_GROUP_UPDATE
    # git/status names it as the group's conflict, the row the conflict card is drawn from.
    row = conflict_row(slot)
    assert row is not None and row["merge_id"] == view["mergeId"] and row["review_state"] is None
    assert git_concurrency.list_locks_in_scope(slot.project_id) == []
    # Waiting is no failure: another round keeps the same wait.
    assert ex.view(tick(job_id))["mergeId"] == view["mergeId"]
    resolved = conflict.resolve_conflicts(gid, view["mergeId"],
                                          [{"path": "same.txt", "content": "base\nwork\n"}], True)
    assert resolved["result"]["status"] == "updated"
    assert conflict_row(slot) is None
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
    assert conflict_row(slot) is None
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
    #    same AI, nothing failed is shown in between.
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
    assert conflict_row(slot) is None


def test_update_conflict_resolve_announces_the_closed_session(slot, gate_notices):
    gid, _job_id, view = waiting_on_update(slot)
    closed = gate_notices.listen()
    conflict.resolve_conflicts(gid, view["mergeId"], [{"path": "same.txt", "content": "base\nwork\n"}], True)
    assert closed() == [(gid, view["mergeId"], "done")]


def test_closed_session_notice_waits_for_the_commit(slot, gate_notices):
    gid, _job_id, view = waiting_on_update(slot)
    closed = gate_notices.listen()
    with get_store().transaction():
        gs.db_git.close_session(view["mergeId"], "done")
        # A reader woken now would still find the session open.
        assert closed() == []
    assert closed() == [(gid, view["mergeId"], "done")]


def test_closed_session_notice_is_for_update_sessions_only(store, merge_session_rows, gate_notices):
    sessions = {
        3: {"merge_id": 3, "group_id": "g1", "kind": gs.db_git.SESSION_KIND_GROUP_UPDATE},
        4: {"merge_id": 4, "group_id": "g1", "kind": gs.db_git.SESSION_KIND_MERGE},
        5: {"merge_id": 5, "group_id": None, "kind": gs.db_git.SESSION_KIND_GROUP_UPDATE},
    }
    merge_session_rows.stored(sessions, kinds=True)
    merge_session_rows.project_of_groups("proj")
    closed = gate_notices.listen()
    for merge_id in (4, 5, 99):
        gs.db_git.close_session(merge_id, "aborted")
    assert closed() == []
    gs.db_git.close_session(3, "aborted")
    assert closed() == [("g1", 3, "aborted")]
    # Registered once on the session close notice.
    assert [cb.__name__ for cb in gs.db_git._close_listeners].count("_announce_update_session_closed") == 1
