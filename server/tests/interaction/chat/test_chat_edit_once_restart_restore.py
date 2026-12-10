"""After a server restart, startup_recover_leases gives a cancelled edit-once chat call its one time back from what
its lease row (the DB table, not the test mirror) records; a call the restart only cut off, and a mode the user saved
after the commit, stay. The marks come from the real calls: admission's commit transaction and cancel_run. A restore
that cannot be stored keeps the lease row for the next try, and a lease the dead process took in the startup's own
second is still reclaimed."""
import threading
from datetime import datetime

import pytest
from fastapi import HTTPException

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.invoke.engine import admission_recovery, admission_start_launch, chain_control
from flowgate.ai.invoke.engine.providers import remote_supervisor
from flowgate.ai.invoke.repository import group_ai_leases
from flowgate.interaction.chat.repository import user_chat_source_access
from testkit import seed
from testkit.seed import flow_card

RUN_ID = "run-restart-restore"


@pytest.fixture(autouse=True)
def db_leases(monkeypatch):
    """Group leases on the test database, no remote Job holds, no waits between restore tries."""
    monkeypatch.setattr(group_ai_leases, "_using_memory", lambda: False)
    monkeypatch.setattr(remote_supervisor, "held_run_ids", lambda: set())
    monkeypatch.setattr(admission_recovery, "_RESTORE_RETRY_DELAYS_SEC", (0, 0))


@pytest.fixture
def live_runs(monkeypatch):
    """The process's run registry; whatever a test registers dies with the 'process' (restart())."""
    svc = chain_control._svc()
    added = []

    def stop_commands(run, announce):
        announce()
        return True

    monkeypatch.setattr(chat_run_hooks, "chat_run_cancel", stop_commands)

    def register(run):
        with svc._runs_lock:
            svc._runs[run["run_id"]] = run
        added.append(run["run_id"])

    yield register
    forget(added)


def forget(run_ids):
    svc = chain_control._svc()
    with svc._runs_lock:
        for run_id in run_ids:
            svc._runs.pop(run_id, None)


def admitted(flow, chat, user, live_runs, run_id=RUN_ID):
    """An edit-once call admitted the way admission does it: claim, DB lease, then the commit transaction."""
    flow_card.chat_mode(user, flow, "edit_once")
    issued = token_service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="chat",
                                 doc_ref=chat["doc_id"], issued_to=user["user_id"])
    assert issued["one_shot_claimed"]
    lease = group_ai_leases.acquire(group_id=flow["group_id"], project_id=flow["project_id"], run_id=run_id,
                                    chain_id=None, action_scope="chat", worker_identity=user["user_id"])
    assert lease["run_id"] == run_id
    assert group_ai_leases.activate(flow["group_id"], run_id, issued["token_id"], "chat", user["user_id"], 60)
    run = {"run_id": run_id, "status": "running", "action_scope": "chat", "project_id": flow["project_id"],
           "group_id": flow["group_id"], "chat_edit_once_token_id": issued["token_id"],
           "cancel_event": threading.Event(), "proc": None}
    stamp = datetime.now(admission_start_launch._COMMIT_TZ).isoformat(timespec="microseconds")
    outcome = admission_start_launch._commit_edit_once(user_chat_source_access, user["user_id"], run, run_id,
                                                       issued["token_id"], stamp, holds_group_lease=True)
    assert outcome == "COMMITTED"
    row = lease_row(run_id)
    assert (row["edit_once_user_id"], row["edit_once_committed_at"]) == (user["user_id"], stamp)
    assert saved(flow, user) == "read_only"
    live_runs(run)
    return run, stamp


def cancel(run):
    assert chain_control.cancel_run(run["run_id"])["status"] == "cancelling"
    assert lease_row(run["run_id"])["cancel_requested_at"]


def lease_row(run_id):
    return group_ai_leases.get_store()._fetch_one("SELECT * FROM group_ai_leases WHERE run_id = ?", [run_id])


def saved(flow, user):
    return user_chat_source_access.resolve_source_access_mode(user["user_id"], flow["project_id"], flow["group_id"])


def restart(*run_ids):
    """The process dies with its runs; the next one runs its startup recovery."""
    forget(run_ids or [RUN_ID])
    return admission_recovery.startup_recover_leases()


def test_a_cancelled_call_gets_edit_once_back_at_startup(flow, chat, admin_user, live_runs):
    run, _ = admitted(flow, chat, admin_user, live_runs)
    cancel(run)
    assert restart() == 1
    assert lease_row(RUN_ID) is None
    assert saved(flow, admin_user) == "edit_once"


def test_a_call_the_restart_cut_off_stays_read_only(flow, chat, admin_user, live_runs):
    admitted(flow, chat, admin_user, live_runs)
    assert restart() == 1
    assert lease_row(RUN_ID) is None
    assert saved(flow, admin_user) == "read_only"


def test_a_mode_saved_after_the_commit_is_kept(flow, chat, admin_user, live_runs):
    run, stamp = admitted(flow, chat, admin_user, live_runs)
    cancel(run)
    same_second = stamp[:19] + stamp[26:]
    user_chat_source_access.upsert(admin_user["user_id"], flow["project_id"], flow["group_id"], "execute", same_second)
    assert restart() == 1
    assert saved(flow, admin_user) == "execute"


def test_a_lease_taken_in_the_startup_second_is_reclaimed_but_a_later_one_stays(
        project, flow, chat, admin_user, live_runs, monkeypatch):
    second = datetime.now(admission_start_launch._COMMIT_TZ).replace(microsecond=0)
    # dead process's acquire, a sibling's later acquire, then the startup boundary -- all in one second
    stamps = [second.replace(microsecond=us).isoformat(timespec="microseconds") for us in (100000, 900000, 500000)]
    monkeypatch.setattr(group_ai_leases, "stamp_us", lambda: stamps.pop(0))
    run, _ = admitted(flow, chat, admin_user, live_runs)
    cancel(run)
    sibling = seed.flows.create_flow(project)
    group_ai_leases.acquire(group_id=sibling["group_id"], project_id=project["project_id"], run_id="run-sibling",
                            chain_id=None, action_scope="chat", worker_identity=admin_user["user_id"])
    assert lease_row(RUN_ID)["acquired_at"][:19] == lease_row("run-sibling")["acquired_at"][:19]
    assert restart() == 1
    assert lease_row(RUN_ID) is None and lease_row("run-sibling") is not None
    assert saved(flow, admin_user) == "edit_once"


def test_one_storage_error_is_retried_in_the_same_startup(flow, chat, admin_user, live_runs, monkeypatch):
    run, _ = admitted(flow, chat, admin_user, live_runs)
    cancel(run)
    real, failures = user_chat_source_access.restore_once, []

    def flaky(*args):
        if not failures:
            failures.append(1)
            raise RuntimeError("database is locked")
        return real(*args)

    monkeypatch.setattr(user_chat_source_access, "restore_once", flaky)
    assert restart() == 1
    assert failures == [1] and lease_row(RUN_ID) is None
    assert saved(flow, admin_user) == "edit_once"


def test_a_lasting_storage_error_keeps_the_lease_for_the_next_startup(flow, chat, admin_user, live_runs, monkeypatch):
    run, stamp = admitted(flow, chat, admin_user, live_runs)
    cancel(run)
    real = user_chat_source_access.restore_once

    def broken(*args):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(user_chat_source_access, "restore_once", broken)
    assert restart() == 0
    kept = lease_row(RUN_ID)
    assert kept["edit_once_committed_at"] == stamp and kept["cancel_requested_at"]
    assert saved(flow, admin_user) == "read_only"
    monkeypatch.setattr(user_chat_source_access, "restore_once", real)
    assert restart() == 1
    assert lease_row(RUN_ID) is None
    assert saved(flow, admin_user) == "edit_once"


def test_the_remote_hold_release_keeps_the_lease_until_the_restore_is_stored(
        flow, chat, admin_user, live_runs, monkeypatch):
    run, _ = admitted(flow, chat, admin_user, live_runs)
    cancel(run)
    forget([RUN_ID])
    real = user_chat_source_access.restore_once

    def broken(*args):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(user_chat_source_access, "restore_once", broken)
    with pytest.raises(RuntimeError):
        admission_recovery.resume_remote_held_recovery(RUN_ID)
    assert lease_row(RUN_ID) is not None and saved(flow, admin_user) == "read_only"
    monkeypatch.setattr(user_chat_source_access, "restore_once", real)
    admission_recovery.resume_remote_held_recovery(RUN_ID)
    assert lease_row(RUN_ID) is None
    assert saved(flow, admin_user) == "edit_once"


def test_an_unrecorded_cancel_is_refused_and_stops_nothing(flow, chat, admin_user, live_runs, monkeypatch):
    run, _ = admitted(flow, chat, admin_user, live_runs)

    def broken(*args):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(group_ai_leases, "mark_cancel_requested", broken)
    with pytest.raises(HTTPException) as refused:
        chain_control.cancel_run(RUN_ID)
    assert refused.value.status_code == 503
    assert run["status"] == "running" and not run["cancel_event"].is_set()
    assert lease_row(RUN_ID)["cancel_requested_at"] is None


def test_a_second_cancel_keeps_the_first_stamp(flow, chat, admin_user, live_runs):
    run, _ = admitted(flow, chat, admin_user, live_runs)
    cancel(run)
    first = lease_row(RUN_ID)["cancel_requested_at"]
    assert group_ai_leases.mark_cancel_requested(flow["group_id"], RUN_ID, "2999-01-01T00:00:00+09:00")
    assert lease_row(RUN_ID)["cancel_requested_at"] == first


def test_a_commit_whose_mark_finds_no_lease_is_rolled_back(flow, chat, admin_user):
    flow_card.chat_mode(admin_user, flow, "edit_once")
    issued = token_service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="chat",
                                 doc_ref=chat["doc_id"], issued_to=admin_user["user_id"])
    run = {"run_id": RUN_ID, "project_id": flow["project_id"], "group_id": flow["group_id"]}
    stamp = datetime.now(admission_start_launch._COMMIT_TZ).isoformat(timespec="microseconds")
    with pytest.raises(admission_start_launch.EditOnceMarkLost):
        admission_start_launch._commit_edit_once(user_chat_source_access, admin_user["user_id"], run, RUN_ID,
                                                 issued["token_id"], stamp, holds_group_lease=True)
    row = user_chat_source_access.get(admin_user["user_id"], flow["project_id"], flow["group_id"])
    assert row["one_shot_token_id"] == issued["token_id"]
