"""A cancelled edit-once chat call gives its one time back before its lease goes (finalize, or the post-process
recovery); a finished call and a mode the user saved after the commit -- in the same second too -- stay."""
from datetime import datetime

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.engine import admission_start_launch, worker_launch
from flowgate.infra.db.connection import now_iso
from flowgate.interaction.chat.repository import user_chat_source_access
from flowgate.interaction.chat.session import integration
from testkit.seed import flow_card


def committed_call(flow, chat, user, **run_fields):
    """An edit-once call admitted and committed the way admission does it; returns its run record."""
    flow_card.chat_mode(user, flow, "edit_once")
    issued = token_service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="chat",
                                 doc_ref=chat["doc_id"], issued_to=user["user_id"])
    assert issued["one_shot_claimed"]
    stamp = datetime.now(admission_start_launch._COMMIT_TZ).isoformat(timespec="microseconds")
    outcome = user_chat_source_access.commit(user["user_id"], flow["project_id"], flow["group_id"], issued["token_id"], stamp)
    assert outcome == "COMMITTED"
    assert saved(flow, user) == "read_only"
    return {"run_id": "run-cancel-restore", "action_scope": "chat", "project_id": flow["project_id"],
            "group_id": flow["group_id"], "chat_edit_once_commit": {"user_id": user["user_id"], "updated_at": stamp},
            **run_fields}


def saved(flow, user):
    return user_chat_source_access.resolve_source_access_mode(user["user_id"], flow["project_id"], flow["group_id"])


def test_the_commit_stamp_never_equals_a_whole_second_stamp():
    stamp = datetime.now(admission_start_launch._COMMIT_TZ).isoformat(timespec="microseconds")
    assert len(stamp) == len(now_iso()) + 7
    assert stamp[:19] + stamp[26:] != stamp


def test_a_cancelled_call_gets_edit_once_back_once(flow, chat, admin_user):
    run = committed_call(flow, chat, admin_user, end_reason="cancelled")
    integration._restore_edit_once(run)
    assert saved(flow, admin_user) == "edit_once"
    assert "chat_edit_once_commit" not in run


def test_a_finished_call_stays_read_only(flow, chat, admin_user):
    run = committed_call(flow, chat, admin_user, end_reason="exited")
    integration._restore_edit_once(run)
    assert saved(flow, admin_user) == "read_only"


def test_a_read_only_save_in_the_commit_second_is_kept(flow, chat, admin_user):
    run = committed_call(flow, chat, admin_user, end_reason="cancelled")
    stamp = run["chat_edit_once_commit"]["updated_at"]
    same_second = stamp[:19] + stamp[26:]
    user_chat_source_access.upsert(admin_user["user_id"], flow["project_id"], flow["group_id"], "read_only", same_second)
    integration._restore_edit_once(run)
    assert saved(flow, admin_user) == "read_only"


def test_the_post_process_recovery_restores_before_its_release(flow, chat, admin_user):
    run = committed_call(flow, chat, admin_user, end_reason="cancelled")
    worker_launch._restore_cancelled_edit_once(run)
    assert saved(flow, admin_user) == "edit_once"
    # the late finalize of the recovered run does nothing more
    user_chat_source_access.upsert(admin_user["user_id"], flow["project_id"], flow["group_id"], "read_only", now_iso())
    integration._restore_edit_once({**run, "post_process_recovered": True})
    assert saved(flow, admin_user) == "read_only"
