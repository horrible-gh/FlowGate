"""An edit-once chat call that a restart, the late-end recovery or a manual release ends is over like any other: the
button shows read and its token changes nothing more. A lease the dead process took in the startup's own second is still
reclaimed."""
from datetime import datetime, timedelta, timezone

import pytest

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.engine import admission_recovery
from flowgate.ai.invoke.repository import group_ai_leases
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.infra.db.connection import now_iso
from flowgate.interaction.chat.repository import user_chat_source_access
from flowgate.interaction.chat.runtime import shown_mode
from testkit import seed
from testkit.seed import flow_card

RUN_ID = "run-of-the-edit-once"


@pytest.fixture(autouse=True)
def db_leases(db_lease_recovery):
    """Group leases on the test database and no remote Job holds."""


def admitted(flow, chat, user):
    """An edit-once call as admission leaves it: the claim taken and committed, its lease held; returns its token id."""
    flow_card.chat_mode(user, flow, "edit_once")
    issued = token_service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="chat",
                                 doc_ref=chat["doc_id"], issued_to=user["user_id"])
    group_ai_leases.acquire(group_id=flow["group_id"], project_id=flow["project_id"], run_id=RUN_ID, chain_id=None,
                            action_scope="chat", worker_identity=user["user_id"])
    assert group_ai_leases.activate(flow["group_id"], RUN_ID, issued["token_id"], "chat", user["user_id"], 60)
    assert user_chat_source_access.commit(
        user["user_id"], flow["project_id"], flow["group_id"], issued["token_id"], now_iso()) == "COMMITTED"
    assert shown(flow, chat, user) == "edit_once" and may(issued["token_id"]) == "read_write"
    return issued["token_id"]


def shown(flow, chat, user):
    return shown_mode.shown(user["user_id"], flow["project_id"], flow["group_id"], chat["doc_id"]).mode


def may(token_id):
    """What the source tools let the token do now; None once it is revoked."""
    token = db_tokens.get_by_id(token_id)
    return None if token["revoked_at"] else tool_registry.kind_for_token(token)[0]


def lease_row(run_id):
    return group_ai_leases.get_store()._fetch_one("SELECT * FROM group_ai_leases WHERE run_id = ?", [run_id])


@pytest.mark.parametrize("cancelled", [True, False], ids=["cancelled-before", "cut-off"])
def test_a_restart_ends_the_edit_once(flow, chat, admin_user, cancelled):
    token_id = admitted(flow, chat, admin_user)
    if cancelled:
        token_service.end_chat_run(lease_row(RUN_ID))
        assert (shown(flow, chat, admin_user), may(token_id)) == ("read_only", "read")

    assert admission_recovery.startup_recover_leases() == 1

    assert lease_row(RUN_ID) is None
    assert (shown(flow, chat, admin_user), may(token_id)) == ("read_only", None)


def test_a_manual_release_ends_the_edit_once(flow, chat, admin_user):
    token_id = admitted(flow, chat, admin_user)

    assert admission_recovery.force_release_group_lease(flow["group_id"])["released"] is True

    assert (shown(flow, chat, admin_user), may(token_id)) == ("read_only", "read")


def test_a_mode_saved_during_the_call_outlives_its_end(flow, chat, admin_user):
    token_id = admitted(flow, chat, admin_user)
    flow_card.chat_mode(admin_user, flow, "execute")

    token_service.end_chat_run({"token_id": token_id})

    assert (shown(flow, chat, admin_user), may(token_id)) == ("execute", "read")


def test_the_end_of_a_run_of_another_kind_leaves_its_token_as_it_is(flow, chat, admin_user):
    issued = token_service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="new",
                                 doc_ref=chat["doc_id"], issued_to=admin_user["user_id"])
    before = db_tokens.get_by_id(issued["token_id"])

    token_service.end_chat_run({"token_id": issued["token_id"]})

    assert db_tokens.get_by_id(issued["token_id"]) == before


def test_a_lease_taken_in_the_startup_second_is_reclaimed_but_a_later_one_stays(
        project, flow, chat, admin_user, scripted_lease_stamps):
    second = datetime.now(timezone(timedelta(hours=9))).replace(microsecond=0)
    # dead process's acquire, a sibling's later acquire, then the startup boundary -- all in one second
    stamps = [second.replace(microsecond=us).isoformat(timespec="microseconds") for us in (100000, 900000, 500000)]
    scripted_lease_stamps(stamps)
    admitted(flow, chat, admin_user)
    sibling = seed.flows.create_flow(project)
    group_ai_leases.acquire(group_id=sibling["group_id"], project_id=project["project_id"], run_id="run-sibling",
                            chain_id=None, action_scope="chat", worker_identity=admin_user["user_id"])
    assert lease_row(RUN_ID)["acquired_at"][:19] == lease_row("run-sibling")["acquired_at"][:19]

    assert admission_recovery.startup_recover_leases() == 1

    assert lease_row(RUN_ID) is None and lease_row("run-sibling") is not None
