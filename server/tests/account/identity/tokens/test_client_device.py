"""The screen a chat AI call was made from (``tokens.client_device``): only a chat token issued for the mobile screen
has no card surface; the value is fixed on the token at issue time."""
import re
from pathlib import Path

import pytest

from flowgate.account.identity.repository import tokens as stored_tokens
from flowgate.account.identity.tokens import client_device, service
from testkit import seed

SERVER_DIR = Path(__file__).resolve().parents[4]
MOBILE = {"action_scope": "chat", "client_device": "mobile"}
DESKTOP = {"action_scope": "chat", "client_device": "desktop"}
UNTOLD = {"action_scope": "chat", "client_device": None}


@pytest.fixture
def conversation(flow, admin_user):
    return seed.conversations.create_conversation(flow, admin_user)


def issue(document, user, *, scope="chat", device=None) -> dict:
    return service.issue(project=document["project_id"], group_id=document["group_id"], action_scope=scope,
                         doc_ref=document["doc_id"], issued_to=user["user_id"], client_device=device)


@pytest.mark.parametrize("token, hidden", [
    (MOBILE, True),
    (DESKTOP, False),
    (UNTOLD, False),
    ({"action_scope": "edit", "client_device": "mobile"}, False),   # a card worker's token is never a chat token
    (None, False),
])
def test_only_a_mobile_chat_token_has_no_card_surface(token, hidden):
    assert client_device.hides_cards(token) is hidden


@pytest.mark.parametrize("run, hidden", [
    (MOBILE, True),
    (DESKTOP, False),
    ({"action_scope": "edit", "client_device": "mobile"}, False),
    (None, False),
])
def test_run_is_judged_by_its_own_screen(run, hidden):
    assert client_device.run_hides_cards(run) is hidden


@pytest.mark.parametrize("device, hidden", [("mobile", True), ("desktop", False), (None, False)])
def test_run_without_its_own_screen_is_judged_by_its_token(conversation, admin_user, device, hidden):
    token = issue(conversation, admin_user, device=device)

    assert client_device.run_hides_cards({"action_scope": "chat", "token_id": token["token_id"]}) is hidden
    assert client_device.run_hides_cards({"action_scope": "chat", "current_token_id": token["token_id"]}) is hidden


@pytest.mark.parametrize("device", ["mobile", "desktop", None])
def test_chat_token_row_keeps_the_screen_it_was_issued_for(conversation, admin_user, device):
    token = issue(conversation, admin_user, device=device)

    assert stored_tokens.get_by_id(token["token_id"])["client_device"] == device


def test_token_of_another_scope_does_not_keep_a_screen(document, admin_user):
    token = issue(document, admin_user, scope="edit", device="mobile")

    assert stored_tokens.get_by_id(token["token_id"])["client_device"] is None


@pytest.mark.parametrize("dialect", ["sqlite", "postgres", "mysql"])
def test_every_dialect_has_the_migration_adding_the_column(dialect):
    sql = (SERVER_DIR / "sql" / "migrations" / dialect / "225_tokens_client_device.sql").read_text(encoding="utf-8")

    assert re.search(r"ALTER TABLE tokens ADD COLUMN (IF NOT EXISTS )?client_device", sql)
