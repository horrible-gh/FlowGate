"""F175-11: a chat call is taken with the narrower of the mode its screen showed and the stored mode, never wider;
a narrowed call leaves the stored mode and the edit-once claim as they were."""
import pytest

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import service as token_service
from flowgate.infra.db.connection import get_store
from flowgate.interaction.chat.repository import user_chat_source_access
from testkit.seed import flow_card


def issue(flow, chat, user, shown):
    return token_service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="chat",
                               doc_ref=chat["doc_id"], issued_to=user["user_id"], client_source_access_mode=shown)


def stored_row(flow, user):
    return user_chat_source_access.get(user["user_id"], flow["project_id"], flow["group_id"])


def grant(issued):
    return issued["source_access"], issued["command_access"], issued["one_shot_claimed"], issued["card_read"]


@pytest.mark.parametrize("stored", ["execute", "edit_once", "edit"])
def test_a_call_shown_as_read_is_a_plain_read_call(flow, chat, admin_user, stored):
    flow_card.chat_mode(admin_user, flow, stored)
    before = stored_row(flow, admin_user)
    assert grant(issue(flow, chat, admin_user, "read_only")) == ("read", None, False, False)
    assert stored_row(flow, admin_user) == before


def test_a_stored_read_mode_is_the_cap(flow, chat, admin_user):
    flow_card.chat_mode(admin_user, flow, "read_only")
    assert grant(issue(flow, chat, admin_user, "edit")) == ("read", None, False, False)


def test_execute_shown_on_edit_once_takes_no_claim(flow, chat, admin_user):
    flow_card.chat_mode(admin_user, flow, "edit_once")
    before = stored_row(flow, admin_user)
    assert grant(issue(flow, chat, admin_user, "execute")) == ("read", "execute", False, False)
    assert stored_row(flow, admin_user) == before


@pytest.mark.parametrize("shown", [None, "edit_once", "edit"])
def test_no_or_an_equally_wide_shown_mode_keeps_the_stored_mode(flow, chat, admin_user, shown):
    flow_card.chat_mode(admin_user, flow, "edit")
    assert grant(issue(flow, chat, admin_user, shown)) == ("read_write", None, False, False)


def stale_claim(flow, chat, user):
    """An earlier edit-once call's claim nobody settled, old enough for the stale-claim recovery to take it back."""
    flow_card.chat_mode(user, flow, "edit_once")
    earlier = issue(flow, chat, user, None)
    assert earlier["one_shot_claimed"]
    get_store()._execute("UPDATE user_chat_source_access SET one_shot_claimed_at = ? WHERE one_shot_token_id = ?",
                         ["2000-01-01T00:00:00+00:00", earlier["token_id"]])
    row = stored_row(flow, user)
    assert (row["source_access_mode"], row["one_shot_token_id"]) == ("read_only", earlier["token_id"])
    return earlier["token_id"], row


@pytest.mark.parametrize("shown", ["read_only", "execute"])
def test_a_call_shown_narrower_than_edit_once_leaves_an_earlier_stale_claim_as_it_was(flow, chat, admin_user, shown):
    earlier_token, before = stale_claim(flow, chat, admin_user)
    assert grant(issue(flow, chat, admin_user, shown)) == ("read", None, False, False)
    assert stored_row(flow, admin_user) == before
    assert db_tokens.get_by_id(earlier_token)["revoked_at"] is None


@pytest.mark.parametrize("shown", [None, "edit_once", "edit"])
def test_a_call_that_may_claim_still_recovers_the_stale_claim_and_claims_anew(flow, chat, admin_user, shown):
    earlier_token, _before = stale_claim(flow, chat, admin_user)
    issued = issue(flow, chat, admin_user, shown)
    assert grant(issued) == ("read_write", None, True, False)
    row = stored_row(flow, admin_user)
    assert (row["source_access_mode"], row["one_shot_token_id"]) == ("read_only", issued["token_id"])
    assert db_tokens.get_by_id(earlier_token)["revoked_at"]


def test_the_narrowing_table():
    for shown in (None, "edit", "edit_once"):
        for stored in ("read_only", "execute", "edit_once", "edit"):
            assert token_service.narrow_chat_mode(stored, shown) == stored
    assert {token_service.narrow_chat_mode(s, "read_only") for s in ("execute", "edit_once", "edit")} == {"read_only"}
    assert [token_service.narrow_chat_mode(s, "execute") for s in ("read_only", "execute", "edit_once", "edit")] == [
        "read_only", "execute", "execute", "execute"]
