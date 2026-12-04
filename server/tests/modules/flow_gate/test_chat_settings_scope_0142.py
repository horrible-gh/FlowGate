"""Chat settings storage scope: execution limits per user, the chat AI per user and Flow.

The settings window saves everything through /me/chat-settings. The chat timeout, command
timeout and card follow-up limit are one value per user; the AI pick is one value per user and
Flow; only the context checkpoint stays per chat.
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.interaction.chat.repository import user_chat_command_policy as policy_db
from flowgate.interaction.chat.repository import user_chat_execution_limits as limits_db
from flowgate.interaction.chat.repository import user_chat_flow_provider as flow_db
from flowgate.interaction.chat.repository import user_chat_settings as chat_settings_db
from flowgate.interaction.chat.repository import user_chat_source_access as access
from flowgate.interaction.chat.runtime import card_followup as followup
from flowgate.interaction.chat.runtime import command as runtime_commands
from flowgate.interaction.chat.runtime import settings as css
from flowgate.interaction.chat.runtime import settings_routes
# Fixtures of the real admission path (chat scope), reused for the run-path check of the chat limit.
from tests.integration.ai_run_identity.test_ai_run_identity_0138 import identity_db  # noqa: F401
from tests.modules.flow_gate.test_read_chat_parallel_0067 import SqlStore, admission_setup  # noqa: F401

MIGRATION = Path(__file__).resolve().parents[3] / "sql" / "migrations" / "sqlite" / "224_chat_settings_scope.sql"

PROJECT = "p"
FLOW_X = (PROJECT, "p.m.0001")
FLOW_Y = (PROJECT, "p.m.0002")
CHAT_A = "p.m.0001.0002-CH"
CHAT_B = "p.m.0002.0002-CH"


class Store:
    def __init__(self, connection):
        self.db = connection
        self.db.row_factory = sqlite3.Row

    def _execute(self, sql, params=()):
        cursor = self.db.execute(sql, params)
        self.db.commit()
        return cursor

    def _execute_affected(self, sql, params=()):
        return self._execute(sql, params).rowcount

    def _fetch_one(self, sql, params=()):
        row = self.db.execute(sql, params).fetchone()
        return dict(row) if row else None

    @contextmanager
    def transaction(self):
        yield self

    def count(self, table):
        return self.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


@pytest.fixture
def store(migrated_sqlite_db, monkeypatch):
    db = sqlite3.connect(str(migrated_sqlite_db("chat_settings_scope_0142.db")), check_same_thread=False)
    value = Store(db)
    for module in (limits_db, flow_db, chat_settings_db, policy_db, access, css):
        monkeypatch.setattr(module, "get_store", lambda: value)
    from flowgate.account.settings.ai import service as ai_settings_service
    monkeypatch.setattr(ai_settings_service, "selectable_provider",
                        lambda project_id, provider_id, user_id: None if provider_id == "nope" else {"id": provider_id})
    yield value
    db.close()


@pytest.fixture
def client(store, monkeypatch):
    monkeypatch.setattr(settings_routes.backends, "has_permission", lambda *_a: True)
    monkeypatch.setattr(settings_routes.backends, "get_project", lambda project_id: {"project_id": project_id})
    monkeypatch.setattr(settings_routes.backends, "get_group", lambda group_id: {"group_id": group_id, "project_id": PROJECT})
    app = FastAPI()
    app.include_router(settings_routes.router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "owner"}
    with TestClient(app) as test_client:
        yield test_client


def _scope_query(scope):
    return f"?project_id={scope[0]}&group_id={scope[1]}"


# 1. Limits saved while chat A (Flow X) is open apply to chat B of Flow Y on every run path.

def test_limits_saved_in_one_chat_apply_to_another_flow(store, client, monkeypatch):
    body = {"timeout_seconds": 120, "command_timeout_seconds": 60, "card_followup_limit": 2}
    assert client.patch("/me/chat-settings" + _scope_query(FLOW_X), json=body).status_code == 200
    seen = client.get("/me/chat-settings" + _scope_query(FLOW_Y)).json()["settings"]
    assert {key: seen[key] for key in body} == body
    assert css.execution_limits_safe("owner") == body

    run = {"issued_to": "owner", "doc_ref": CHAT_B, "project_id": FLOW_Y[0], "group_id": FLOW_Y[1], "run_id": "run"}

    monkeypatch.setattr(runtime_commands, "_authorize_run", lambda *a: None)
    monkeypatch.setattr(runtime_commands, "worktree_root", lambda *a, **kw: Path("."))
    monkeypatch.setattr(runtime_commands.policy, "resolve", lambda *a: None)
    monkeypatch.setattr(runtime_commands, "resolve_policy", lambda user: "reject")
    monkeypatch.setattr(runtime_commands.db, "create", lambda **kw: kw)
    monkeypatch.setattr(runtime_commands, "_run_closed", lambda *a: False)
    monkeypatch.setattr(runtime_commands, "_note_progress", lambda *a: None)
    monkeypatch.setattr(runtime_commands, "_notify", lambda *a: None)
    assert runtime_commands._create_request(dict(run), {"program": "echo"}, token_id="token")["timeout_seconds"] == 60

    from flowgate.interaction.chat.session import commands as session_commands
    monkeypatch.setattr(session_commands, "_authorize_run", lambda *a: None)
    monkeypatch.setattr(session_commands, "_require_command_access", lambda *a: None)
    monkeypatch.setattr(session_commands, "worktree_root", lambda *a, **kw: Path("."))
    monkeypatch.setattr(session_commands.policy, "resolve", lambda *a: None)
    monkeypatch.setattr(session_commands, "resolve_policy", lambda user: session_commands.c.POLICY_REJECT)
    monkeypatch.setattr(session_commands.repo, "insert_command", lambda **kw: kw)
    monkeypatch.setattr(session_commands.repo, "get_command", lambda *a: None)
    monkeypatch.setattr(session_commands.activity, "resolve_run", lambda *a: None)
    monkeypatch.setattr(session_commands, "note_progress", lambda *a: None)
    monkeypatch.setattr(session_commands, "_notify", lambda *a: None)
    assert session_commands._create_request(dict(run), {"program": "echo"}, token_id="token")["timeout_seconds"] == 60


class _DeadlineReached(Exception):
    """Stops the real admission where the chat run's time limit is written into the run."""


@pytest.fixture
def chat_leases(tmp_path, monkeypatch):
    from flowgate.ai.invoke.repository import chat_ai_leases, group_ai_leases
    leases = SqlStore(str(tmp_path / "chat_leases.sqlite"))
    leases.connection().executescript((MIGRATION.parent / "209_chat_ai_leases.sql").read_text(encoding="utf-8"))
    monkeypatch.setattr(chat_ai_leases, "get_store", lambda: leases)
    monkeypatch.setattr(chat_ai_leases, "_memory_mode", lambda: False)
    group_ai_leases._memory.clear()
    yield leases
    group_ai_leases._memory.clear()


def test_admission_applies_the_chat_limit_saved_in_another_flow(store, client, identity_db, chat_leases,
                                                                admission_setup, monkeypatch, tmp_path):
    admission, kwargs, _calls, _revokes = admission_setup
    user = kwargs["issued_to"]
    client.app.dependency_overrides[get_current_user] = lambda: {"user_id": user}
    # Saved while a chat of Flow X is open ...
    assert client.patch("/me/chat-settings" + _scope_query(FLOW_X), json={"timeout_seconds": 120}).status_code == 200
    # ... and the chat run admitted is a chat of another Flow.
    assert kwargs["action_scope"] == "chat" and kwargs["group_id"] != FLOW_X[1]

    monkeypatch.setattr(admission._svc(), "request_run_scratch_sweep", lambda _project_id: None)
    monkeypatch.setattr(admission._svc(), "_create_scratch", lambda *a, **k: tmp_path / "scratch")
    monkeypatch.setattr(admission.carryover, "bind_run_scratch", lambda *a, **k: None)
    monkeypatch.setattr(admission.storage_paths, "resolve_project_src_root", lambda *a, **k: tmp_path)
    monkeypatch.setattr(admission.review, "resolve_review_count", lambda *a, **k: 0)

    def deadline(_started_at, timeout_sec):
        raise _DeadlineReached(timeout_sec)

    monkeypatch.setattr(admission, "_deadline_iso", deadline)
    with pytest.raises(_DeadlineReached) as reached:
        admission.start_run(**kwargs)
    assert reached.value.args == (120,)


def test_card_followup_reads_the_user_value(store, monkeypatch):
    row = {"group_id": FLOW_Y[1], "chat_doc_id": CHAT_B, "user_id": "owner", "project_id": PROJECT,
           "state": followup.ARMED, "wakes_used": 1}
    taken, closed = [], []
    monkeypatch.setattr(followup, "available", lambda: True)
    monkeypatch.setattr(followup, "get", lambda _flow_id: dict(row))
    monkeypatch.setattr(followup, "_mode", lambda *_a: followup.EDIT)
    monkeypatch.setattr(followup, "_take", lambda _flow_id, used: taken.append(used) or False)
    monkeypatch.setattr(followup, "_close", lambda flow_id: closed.append(flow_id) or False)

    css.save_chat_settings("owner", {"card_followup_limit": 2}, FLOW_X)
    followup.on_run_stopped(FLOW_Y[1], "run-1", "completed")
    assert (taken, closed) == ([1], [])

    css.save_chat_settings("owner", {"card_followup_limit": 1}, FLOW_X)
    followup.on_run_stopped(FLOW_Y[1], "run-1", "completed")
    assert (taken, closed) == ([1], [FLOW_Y[1]])


# 2. Saving only the limits creates no user_chat_settings row.

def test_limits_alone_keep_is_default(store):
    body = css.save_chat_settings("owner", {"timeout_minutes": 2, "command_timeout_seconds": 0, "card_followup_limit": 0})
    assert body["is_default"] is True
    assert body["settings"]["timeout_seconds"] == 120
    assert chat_settings_db.get("owner") is None
    assert store.count("user_chat_settings") == 0


# 3. The AI is one value per Flow.

def test_flow_ai_is_shared_by_the_chats_of_that_flow_only(store, monkeypatch):
    css.save_chat_settings("owner", {"provider_id": "sonnet"}, FLOW_X)
    assert css.resolve_chat_settings("owner", FLOW_X)[0]["provider_id"] == "sonnet"
    assert css.resolve_chat_settings("owner", FLOW_Y)[0]["provider_id"] is None
    assert css.flow_provider_safe("other", *FLOW_X) is None

    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.flow.graph.engine.nodes import ai_node_starter
    started = []
    monkeypatch.setattr(ai_node_starter, "api_base_url", lambda _user: "http://test/api/v1")
    monkeypatch.setattr(ai_invoke_service, "start_run", lambda **kw: started.append(kw) or {"run_id": "ai-1"})
    _my_default_ai(monkeypatch, personal=[], project_default="haiku")
    for flow, chat in ((FLOW_X, "p.m.0001.0004-CH"), (FLOW_Y, CHAT_B)):
        row = {"group_id": flow[1], "project_id": flow[0], "user_id": "owner", "chat_doc_id": chat}
        assert followup.start_chat(row, "run-1", "completed", 1, 3) == "ai-1"
    # Flow Y has no pick: the AI the screen shows as my default there, named explicitly.
    assert [(kw["provider_id"], kw["client_provider_origin"]) for kw in started] == [
        ("sonnet", "stored"), ("haiku", "default_fallback")]


def _my_default_ai(monkeypatch, *, personal, project_default, mine=None):
    """My own runnable AI, my default among them (or None) and the project's default for me."""
    from flowgate.account.settings.ai import service as ai_settings_service
    monkeypatch.setattr(ai_settings_service, "personal_selectable", lambda _user_id: list(personal))
    monkeypatch.setattr(ai_settings_service, "personal_default_id",
                        lambda _user_id, own: mine if mine in {p["id"] for p in own} else None)
    monkeypatch.setattr(ai_settings_service, "resolve_effective",
                        lambda *_a: {"providers": [{"id": project_default, "name": project_default}],
                                     "default_provider_id": project_default, "source": "project",
                                     "registered_count": 1})


# 4. Saving the AI never touches the source access mode or its one-shot claim.

def test_flow_ai_leaves_source_access_alone(store):
    claimed_at = datetime.now(timezone.utc).isoformat()
    access.upsert("owner", *FLOW_X, "edit_once", claimed_at)
    store._execute(
        "UPDATE user_chat_source_access SET one_shot_token_id = 'tok', one_shot_claimed_at = ? WHERE user_id = 'owner'",
        [claimed_at],
    )
    css.save_chat_settings("owner", {"provider_id": "sonnet"}, FLOW_X)
    css.save_chat_settings("owner", {"provider_id": "opus"}, FLOW_Y)
    row = access.get("owner", *FLOW_X)
    assert (row["source_access_mode"], row["one_shot_token_id"], row["one_shot_claimed_at"]) == ("edit_once", "tok", claimed_at)
    assert access.get("owner", *FLOW_Y) is None
    assert store.count("user_chat_source_access") == 1


# 5. Refused values name their field.

@pytest.mark.parametrize("body,field", [
    ({"timeout_seconds": 59}, "timeout_seconds"),
    ({"timeout_seconds": 604801}, "timeout_seconds"),
    ({"timeout_minutes": 0}, "timeout_minutes"),
    ({"command_timeout_seconds": 1801}, "command_timeout_seconds"),
    ({"command_timeout_seconds": "60"}, "command_timeout_seconds"),
    ({"card_followup_limit": 11}, "card_followup_limit"),
    ({"card_followup_limit": True}, "card_followup_limit"),
    ({"provider_id": "nope"}, "provider_id"),
    ({"provider_id": 3}, "provider_id"),
])
def test_refused_values_are_a_422_naming_the_field(store, client, body, field):
    response = client.patch("/me/chat-settings" + _scope_query(FLOW_X), json=body)
    assert response.status_code == 422
    assert response.json()["error"]["field"] == field
    assert css.execution_limits_safe("owner") == {"timeout_seconds": None, "command_timeout_seconds": None,
                                                  "card_followup_limit": None}
    assert css.flow_provider_safe("owner", *FLOW_X) is None


def test_provider_without_scope_is_a_422(store, client):
    response = client.patch("/me/chat-settings", json={"provider_id": "sonnet"})
    assert response.status_code == 422
    assert response.json()["error"]["field"] == "provider_id"


@pytest.mark.parametrize("query,body,field", [
    ("?project_id=p", {"provider_id": "sonnet"}, "provider_id"),
    ("?group_id=p.m.0001", {"provider_id": "sonnet"}, "provider_id"),
    ("?project_id=p&group_id=", {"provider_id": "sonnet"}, "provider_id"),
    ("?project_id=p", {"provider_id": "sonnet", "timeout_seconds": 120}, "provider_id"),
    # The source mode keeps naming itself (it comes first in the PATCH field order).
    ("?project_id=p", {"source_access_mode": "edit"}, "source_access_mode"),
    ("?project_id=p", {"provider_id": "sonnet", "source_access_mode": "edit"}, "source_access_mode"),
])
def test_an_incomplete_scope_names_the_scoped_field_sent(store, client, query, body, field):
    response = client.patch("/me/chat-settings" + query, json=body)
    assert response.status_code == 422
    assert response.json()["error"]["field"] == field
    assert css.flow_provider_safe("owner", *FLOW_X) is None
    assert css.execution_limits_safe("owner")["timeout_seconds"] is None


# 7. The Flow's AI that can no longer be selected is not used by a card follow-up.

def test_card_followup_uses_the_default_ai_when_the_flow_ai_is_no_longer_selectable(store, monkeypatch):
    css.save_chat_settings("owner", {"provider_id": "sonnet"}, FLOW_X)
    from flowgate.account.settings.ai import service as ai_settings_service
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.flow.graph.engine.nodes import ai_node_starter
    started = []
    monkeypatch.setattr(ai_node_starter, "api_base_url", lambda _user: "http://test/api/v1")
    monkeypatch.setattr(ai_invoke_service, "start_run", lambda **kw: started.append(kw) or {"run_id": "ai-1"})
    row = {"group_id": FLOW_X[1], "project_id": FLOW_X[0], "user_id": "owner", "chat_doc_id": CHAT_A}
    # My default is my own runnable AI ("mine"); the project's default for me is a system AI.
    _my_default_ai(monkeypatch, personal=[{"id": "mine", "owner_scope": "user"}], project_default="haiku", mine="mine")

    # Disabled (or taken out of the project's list) after it was saved.
    monkeypatch.setattr(ai_settings_service, "selectable_provider", lambda project_id, provider_id, user_id: None)
    assert css.flow_provider_safe("owner", *FLOW_X) == "sonnet"  # the stored pick stays (the screen names it)
    assert css.flow_provider_for_run("owner", *FLOW_X) is None
    assert css.default_provider_for_run("owner", PROJECT) == "mine"
    assert followup.start_chat(row, "run-1", "completed", 1, 3) == "ai-1"

    # A check that cannot be made (project gone) is the default AI too, never an error.
    def lookup_failed(*_a):
        raise LookupError("project")

    monkeypatch.setattr(ai_settings_service, "selectable_provider", lookup_failed)
    assert followup.start_chat(row, "run-2", "completed", 2, 3) == "ai-1"
    for kw in started:
        assert (kw["provider_id"], kw["provider_pinned"], kw["client_provider_origin"]) == ("mine", True, "default_fallback")

    # Without an own default AI it is the project's default for me.
    _my_default_ai(monkeypatch, personal=[], project_default="haiku")
    followup.start_chat(row, "run-3", "completed", 3, 3)
    assert (started[-1]["provider_id"], started[-1]["client_provider_origin"]) == ("haiku", "default_fallback")

    # A default that cannot be read either leaves the choice to admission (nothing named), never an error.
    monkeypatch.setattr(ai_settings_service, "personal_selectable", lookup_failed)
    assert css.default_provider_for_run("owner", PROJECT) is None
    followup.start_chat(row, "run-4", "completed", 3, 3)
    assert (started[-1]["provider_id"], started[-1]["provider_pinned"], started[-1]["client_provider_origin"]) == (
        None, None, None)

    # Selectable again: the Flow's AI is used and pinned.
    monkeypatch.setattr(ai_settings_service, "selectable_provider",
                        lambda project_id, provider_id, user_id: {"id": provider_id})
    followup.start_chat(row, "run-5", "completed", 3, 3)
    assert (started[-1]["provider_id"], started[-1]["provider_pinned"], started[-1]["client_provider_origin"]) == (
        "sonnet", True, "stored")


class _ProviderChosen(Exception):
    """Stops the real admission once its provider tiers chose the AI the run starts on."""


def test_card_followup_on_a_gone_flow_ai_is_admitted_on_the_default_ai_the_screen_shows(
        store, identity_db, chat_leases, admission_setup, monkeypatch, tmp_path):
    admission, kwargs, _calls, _revokes = admission_setup
    user, project, flow, chat = kwargs["issued_to"], kwargs["project_id"], kwargs["group_id"], kwargs["doc_ref"]
    from flowgate.account.settings.ai import service as ai_settings_service
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.ai.providers import provider_capability as provider_capability_service
    from flowgate.flow.graph.engine.nodes import ai_node_starter
    # The project runs one system AI; my default is my own runnable AI (an Agent CLI).
    system = {"id": "prov-1", "name": "P1", "owner_scope": "system"}
    mine = {"id": "mine", "name": "My CLI", "owner_scope": "user"}
    monkeypatch.setattr(ai_settings_service, "resolve_effective",
                        lambda *_a: {"providers": [system], "default_provider_id": "prov-1",
                                     "source": "project", "registered_count": 1})
    monkeypatch.setattr(ai_settings_service, "personal_selectable", lambda user_id: [mine] if user_id == user else [])
    monkeypatch.setattr(ai_settings_service, "personal_default_id",
                        lambda user_id, own: "mine" if user_id == user and mine in own else None)
    monkeypatch.setattr(ai_settings_service, "apply_user_order", lambda _user_id, providers: providers)
    monkeypatch.setattr(admission.ai_execution_policy_service, "execution_policy_payload", lambda *_a: {})
    monkeypatch.setattr(provider_capability_service, "provider_capabilities", lambda *_a: {})

    # The Flow's AI was saved, then disabled: it can no longer be selected.
    css.save_chat_settings(user, {"provider_id": "sonnet"}, (project, flow))
    monkeypatch.setattr(ai_settings_service, "selectable_provider", lambda *_a: None)
    # The composer of this chat shows my default AI (the runtime provider list the screen reads).
    screen_default = admission.list_runtime_providers(project, user)["default_provider_id"]
    assert screen_default == "mine"

    monkeypatch.setattr(admission._svc(), "request_run_scratch_sweep", lambda _project_id: None)
    monkeypatch.setattr(admission._svc(), "_create_scratch", lambda *a, **k: tmp_path / "scratch")
    monkeypatch.setattr(admission.carryover, "bind_run_scratch", lambda *a, **k: None)
    monkeypatch.setattr(admission.storage_paths, "resolve_project_src_root", lambda *a, **k: tmp_path)
    monkeypatch.setattr(admission.review, "resolve_review_count", lambda *a, **k: 0)

    def chosen(_doc_ref, _doc_type, provider):
        raise _ProviderChosen(provider.get("id"))

    monkeypatch.setattr(provider_capability_service, "capability_finding", chosen)
    passed = []

    def admit(**kw):
        # The card follow-up's own provider arguments, admitted by the real start_run of this chat.
        choice = {key: kw[key] for key in ("provider_id", "provider_pinned", "client_provider_origin")}
        passed.append(choice)
        return admission.start_run(**{**kwargs, **choice})

    monkeypatch.setattr(ai_node_starter, "api_base_url", lambda _user: "http://test/api/v1")
    monkeypatch.setattr(ai_invoke_service, "start_run", admit)
    row = {"group_id": flow, "project_id": project, "user_id": user, "chat_doc_id": chat}
    with pytest.raises(_ProviderChosen) as reached:
        followup.start_chat(row, "run-1", "completed", 1, 3)
    assert reached.value.args == (screen_default,)
    assert passed == [{"provider_id": "mine", "provider_pinned": True, "client_provider_origin": "default_fallback"}]

    # Contrast (another chat, so no chat lease is shared): admitted without a choice, the run takes the system AI
    # chain and my own default AI is left out -- what the follow-up did before it named the default.
    with pytest.raises(_ProviderChosen) as unnamed:
        admission.start_run(**{**kwargs, "doc_ref": "chat-b", "provider_id": None})
    assert unnamed.value.args == ("prov-1",)


# 8. Saving the AI or the limits never runs the one-shot claim sweep; GET still does.

def test_saving_ai_or_limits_leaves_a_stale_one_shot_claim_alone(store, client, monkeypatch):
    from flowgate.account.identity.repository import tokens as db_tokens
    monkeypatch.setattr(db_tokens, "get_by_id", lambda _token_id: None)  # the claim's token is gone
    stale = (datetime.now(timezone.utc) - timedelta(seconds=css.ONE_SHOT_CLAIM_STALE_SEC + 60)).isoformat()
    access.upsert("owner", *FLOW_X, "read_only", stale)
    store._execute(
        "UPDATE user_chat_source_access SET one_shot_token_id = 'tok', one_shot_claimed_at = ? WHERE user_id = 'owner'",
        [stale],
    )
    claimed = ("read_only", "tok", stale)

    def claim():
        row = access.get("owner", *FLOW_X)
        return row["source_access_mode"], row["one_shot_token_id"], row["one_shot_claimed_at"]

    for body in ({"provider_id": "sonnet"}, {"provider_id": None}, {"timeout_seconds": 120},
                 {"provider_id": "opus", "card_followup_limit": 1}):
        response = client.patch("/me/chat-settings" + _scope_query(FLOW_X), json=body)
        assert response.status_code == 200
        assert claim() == claimed
    assert css.flow_provider_safe("owner", *FLOW_X) == "opus"

    # The same stale claim is one the sweep repairs: GET (unchanged) still runs it.
    assert client.get("/me/chat-settings" + _scope_query(FLOW_X)).status_code == 200
    assert claim()[:2] == ("edit_once", None)


# 9. Migration: per user (and Flow) the newest non-NULL value, each value on its own.

def test_migration_moves_the_newest_value_of_each_setting():
    db = sqlite3.connect(":memory:")
    db.executescript(
        "CREATE TABLE documents (doc_id TEXT, project_id TEXT, group_id TEXT);"
        "CREATE TABLE user_conversation_settings (user_id TEXT, doc_id TEXT, provider_id TEXT,"
        " timeout_seconds INTEGER, command_timeout_seconds INTEGER, card_followup_limit INTEGER, updated_at TEXT);"
        "INSERT INTO documents VALUES ('x1','p','p.m.0001'),('x2','p','p.m.0001'),('y1','p','p.m.0002'),('y2','p','p.m.0002');"
        "INSERT INTO user_conversation_settings VALUES"
        " ('u1','x1','pa',600,NULL,2,'2026-12-01T01:00:00Z'),"
        " ('u1','x2','pb',NULL,30,NULL,'2026-12-01T03:00:00Z'),"
        " ('u1','y1',NULL,900,0,NULL,'2026-12-01T02:00:00Z'),"
        " ('u1','y2','pd',NULL,NULL,NULL,'2026-12-01T00:00:00Z'),"
        " ('u1','gone','pz',NULL,NULL,NULL,'2026-12-01T09:00:00Z'),"
        " ('u2','x1',NULL,NULL,NULL,NULL,'2026-12-01T05:00:00Z');"
    )
    db.executescript(MIGRATION.read_text(encoding="utf-8"))
    assert db.execute(
        "SELECT user_id, timeout_seconds, command_timeout_seconds, card_followup_limit, updated_at "
        "FROM user_chat_execution_limits ORDER BY user_id").fetchall() == [
        ("u1", 900, 30, 2, "2026-12-01T03:00:00Z")]
    assert db.execute(
        "SELECT user_id, project_id, group_id, provider_id FROM user_chat_flow_provider ORDER BY group_id").fetchall() == [
        ("u1", "p", "p.m.0001", "pb"), ("u1", "p", "p.m.0002", "pd")]
    # The old columns stay where they were.
    assert db.execute("SELECT COUNT(*) FROM user_conversation_settings WHERE provider_id IS NOT NULL").fetchone() == (4,)
    db.close()
