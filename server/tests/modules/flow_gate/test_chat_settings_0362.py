"""Group the earlier implementation — per-user chat settings and the recent-turn context window.

Three things are pinned here, in the order the work was specified:

1. the window arithmetic and the mention text it produces (scenario 11~15),
2. the settings the window is read from, in both directions,
3. the table those settings live in, including the constraints DB0011 deliberately did
   NOT put in the schema.

The recurring theme is that a setting must never be able to break a conversation: an
unknown value arriving in a save is refused, but an unknown value already in storage is
repaired on the way out and the call proceeds.
"""
from __future__ import annotations

import inspect
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _text_only_message_images(monkeypatch):
    # This suite's chat fixtures predate message images and contain no images.
    # Actual linked images are covered by test_message_image_delivery_0029.
    from flowgate.workspace.conversation.media import image_delivery as message_image_delivery
    monkeypatch.setattr(message_image_delivery, "image_count", lambda *args, **kwargs: 0)
    from flowgate.workspace.question import policy as question_policy
    monkeypatch.setattr(question_policy, "text", lambda *args, **kwargs: "")

from fastapi import FastAPI
from starlette.testclient import TestClient

from flowgate.interaction.chat.runtime import settings_routes as chat_settings_routes
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.interaction.chat.repository import user_chat_settings as store
from flowgate.interaction.chat.runtime import settings as css
from flowgate.workspace.conversation.turns import query as conversation_query_service
from flowgate.ai.prompt import invoke_mention as ims

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "sql" / "migrations"
MIGRATION_NAME = "076_user_chat_settings.sql"
DIALECTS = ("sqlite", "mysql", "postgres")


# ── fakes ─────────────────────────────────────────────────────────────────────

class _FakeStore:
    """Stands in for FlowGateStore so the SQL can be read without a database."""

    def __init__(self, row=None):
        self.row = row
        self.fetched: list[tuple] = []
        self.executed: list[tuple] = []

    def _fetch_one(self, sql, params=None):
        self.fetched.append((sql, params))
        return self.row

    def _execute(self, sql, params=None):
        self.executed.append((sql, params))


@pytest.fixture
def fake_store(monkeypatch):
    fake = _FakeStore()
    monkeypatch.setattr(store, "get_store", lambda: fake)
    return fake


class _MemoryStore:
    """A one-row settings store with the same surface the service calls."""

    def __init__(self, row=None):
        self.row = row
        self.writes: list[dict] = []

    def get(self, user_id):
        return self.row

    def upsert(self, user_id, *, columns, unset_columns, updated_at):
        self.writes.append(dict(columns))
        base = self.row or {"user_id": user_id, **unset_columns, "created_at": updated_at}
        base = {k: v for k, v in base.items() if k != "updated_at"}
        base.update(columns)
        base["updated_at"] = updated_at
        self.row = base


class _MemorySourceAccessStore:
    """a one-row source-access store standing in for
    db.user_chat_source_access -- the second, independent storage
    resolve_chat_settings/save_chat_settings now always consults."""

    def __init__(self, row=None):
        self.row = row
        self.writes: list[dict] = []

    def get(self, user_id):
        return self.row

    def resolve_source_access_mode(self, user_id):
        return self.row["source_access_mode"] if self.row else "read_only"

    def upsert(self, user_id, mode, updated_at):
        self.writes.append({"source_access_mode": mode})
        self.row = {"user_id": user_id, "source_access_mode": mode, "updated_at": updated_at}


class _MemoryCommandPolicyStore:
    """the third, independent storage (db.user_chat_command_policy)."""

    def __init__(self, row=None):
        self.row = row
        self.writes: list[dict] = []

    def get(self, user_id):
        return self.row

    def upsert(self, user_id, policy, updated_at):
        self.writes.append({"command_policy": policy})
        self.row = {"user_id": user_id, "command_policy": policy, "updated_at": updated_at}


class _MemoryExecutionLimitsStore:
    """The per-user chat execution limits (db.user_chat_execution_limits)."""

    def __init__(self, row=None):
        self.row = row
        self.writes: list[dict] = []

    def get(self, user_id):
        return self.row

    def upsert(self, user_id, values, updated_at):
        self.writes.append(dict(values))
        self.row = {**(self.row or {"user_id": user_id}), **values, "updated_at": updated_at}


class _FakeTransactionStore:
    """Just enough of FlowGateStore for save_chat_settings' ``with get_store().transaction():``
    -- a real connection is not needed to prove the split-write logic itself."""

    @contextmanager
    def transaction(self):
        yield self


@pytest.fixture
def memory_store(monkeypatch):
    mem = _MemoryStore()
    monkeypatch.setattr(css, "chat_settings_store", mem)
    monkeypatch.setattr(css, "source_access_store", _MemorySourceAccessStore())
    monkeypatch.setattr(css, "command_policy_store", _MemoryCommandPolicyStore())
    monkeypatch.setattr(css, "execution_limits_store", _MemoryExecutionLimitsStore())
    monkeypatch.setattr(css, "get_store", lambda: _FakeTransactionStore())
    return mem


# ── 1. the window ─────────────────────────────────────────────────────────────

class TestContextWindow:
    def test_recent_long_conversation_uses_a_sliding_window(self):
        assert css.resolve_context_window(
            head_seq=30, mode="recent", turns=20
        ) == (10, 10)

    def test_short_conversation_folds_nothing(self):
        assert css.resolve_context_window(
            head_seq=8, mode="recent", turns=20
        ) == (0, 0)

    def test_all_always_starts_from_zero(self):
        assert css.resolve_context_window(
            head_seq=0, mode="all", turns=20
        ) == (0, 0)

    def test_empty_conversation(self):
        assert css.resolve_context_window(
            head_seq=0, mode="recent", turns=20
        ) == (0, 0)

    def test_window_contract_has_no_provider_cursor_parameter(self):
        assert "last_read" not in inspect.signature(css.resolve_context_window).parameters


# ── 2. the mention ────────────────────────────────────────────────────────────

class TestFoldedMention:
    DOC = "flowgate.default.0362.0006-CH"

    @staticmethod
    def _build(monkeypatch, *, head_seq, last_read=0, settings=None, **overrides):
        monkeypatch.setattr(ims, "_chat_lookup_sections", lambda **_kwargs: [])
        monkeypatch.setattr(
            ims.conversation_turns, "current_head_seq", lambda doc_id: head_seq
        )
        monkeypatch.setattr(
            ims.conversation_turns, "get_last_read_seq", lambda *_a: last_read
        )
        resolved = css.defaults()
        resolved.update(settings or {})
        monkeypatch.setattr(
            ims.chat_settings_service, "resolve_chat_settings_safe", lambda _u: resolved
        )
        args = {
            "doc_id": TestFoldedMention.DOC,
            "project": "flowgate",
            "module": "default",
            "group_name": "flowgate.default.0362",
            "raw_token": "RAW",
            "token_id": "tok_20260731_091844",
            "api_base_url": "http://h:1/api/v1",
            "user_id": "usr_admin",
        }
        args.update(overrides)
        return ims.build_conversation_mention(**args)

    def test_fold_notice_reproduces_the_agreed_wording(self, monkeypatch):
        text = self._build(monkeypatch, head_seq=30)
        assert (
            "This invocation's context is the latest 20 turns (seq 11 to 30).\n"
            "Turns before seq 11 are not included. Read them only when the request depends on them:\n"
            f"GET http://h:1/api/v1/conversation/{self.DOC}/turns?before_seq=11\n"
            "If `prev_before_seq` is not null, call again with that value to keep going further back.\n"
            "Paging back does not consume this token either."
        ) in text

    def test_start_paragraph_describes_this_invocation_window(self, monkeypatch):
        text = self._build(monkeypatch, head_seq=30)
        assert "after_seq starts this invocation's window, not persisted model memory" in text
        assert "Read the conversation context selected for this invocation:" in text
        assert "head is metadata" in text
        assert "opening of the conversation" not in text
        for stale in (
            "Read what you have not read yet",
            "YOUR last read position",
            "your own last read position",
            "moved forward to the recent-conversation range",
        ):
            assert stale not in text

    def test_notice_sits_between_the_start_paragraph_and_the_reply_instructions(self, monkeypatch):
        text = self._build(monkeypatch, head_seq=30)
        assert (
            text.index("after_seq starts this invocation's window")
            < text.index("This invocation's context is the latest")
            < text.index("To reply, append ONE turn")
        )

    def test_provider_cursor_does_not_shrink_the_new_invocation_window(self, monkeypatch):
        text = self._build(
            monkeypatch,
            head_seq=23,
            last_read=21,
            settings={"context_mode": "recent", "context_turns": 10},
            provider_id="prov_claude_opus_5",
        )
        assert "?after_seq=13&include_head=1" in text
        assert "turns?before_seq=14" in text
        assert "This invocation's context is the latest 10 turns (seq 14 to 23)." in text

    def test_a_single_folded_turn_reads_as_one_turn(self, monkeypatch):
        text = self._build(monkeypatch, head_seq=21)
        assert "This invocation's context is the latest 20 turns (seq 2 to 21)." in text
        assert "Turns before seq 2 are not included." in text

    def test_short_conversation_uses_the_same_invocation_wording_and_adds_no_fold_notice(self, monkeypatch):
        text = self._build(monkeypatch, head_seq=8)
        assert "after_seq starts this invocation's window, not persisted model memory" in text
        assert "last read position" not in text
        assert "Turns before seq" not in text
        assert "?after_seq=0&include_head=1" in text

    def test_all_starts_at_zero_without_asking_for_the_head_or_provider_cursor(self, monkeypatch):
        seen: list[str] = []
        monkeypatch.setattr(ims, "_chat_lookup_sections", lambda **_kwargs: [])
        monkeypatch.setattr(
            ims.conversation_turns,
            "current_head_seq",
            lambda doc_id: seen.append(doc_id) or 30,
        )
        monkeypatch.setattr(
            ims.conversation_turns,
            "get_last_read_seq",
            lambda *_a: (_ for _ in ()).throw(AssertionError("provider cursor must not be read")),
        )
        chosen = css.defaults()
        chosen["context_mode"] = "all"
        monkeypatch.setattr(
            ims.chat_settings_service, "resolve_chat_settings_safe", lambda _u: chosen
        )
        text = ims.build_conversation_mention(
            doc_id=self.DOC, project="flowgate", module="default",
            group_name="flowgate.default.0362", raw_token="RAW",
            token_id="tok_20260731_092155", api_base_url="http://h:1/api/v1",
            user_id="usr_admin", provider_id="prov_claude_opus_5",
        )
        assert seen == []
        assert "?after_seq=0&include_head=1" in text
        assert "last read position" not in text
        assert "folded" not in text

    def test_an_unreachable_settings_store_still_produces_a_mention(self, monkeypatch):
        monkeypatch.setattr(ims, "_chat_lookup_sections", lambda **_kwargs: [])
        monkeypatch.setattr(ims.conversation_turns, "current_head_seq", lambda doc_id: 8)

        def _boom(_user_id):
            raise RuntimeError("settings store is down")

        monkeypatch.setattr(css, "chat_settings_store", type("X", (), {"get": staticmethod(_boom)}))
        text = ims.build_conversation_mention(
            doc_id=self.DOC, project="flowgate", module="default",
            group_name="flowgate.default.0362", raw_token="RAW",
            token_id="tok", api_base_url="http://h:1/api/v1", user_id="usr_admin",
        )
        assert "?after_seq=0&include_head=1" in text


# ── 3. reading the settings ───────────────────────────────────────────────────

class TestResolveSettings:
    def test_maximum_is_999_and_independent_of_the_read_page_cap(self):
        # Rev.4: a selection range, not a page size. The worker pages
        # through next_after_seq, so a value above one page still delivers N turns.
        assert css.CONTEXT_TURNS_MAX == 999
        assert css.CONTEXT_TURNS_MAX > conversation_query_service.TURN_LIMIT_MAX
        assert css.domain()["context_turns_max"] == 999

    @pytest.mark.parametrize("value", [1, 200, 201, 999])
    def test_save_accepts_the_whole_range(self, value):
        css.validate_patch({"context_turns": value})  # raises on a refusal

    @pytest.mark.parametrize("value", [0, -1, 1000, 1.5, "20", None, True])
    def test_out_of_range_or_non_integer_is_refused_not_corrected(self, value):
        with pytest.raises(css.ChatSettingsError):
            css.validate_patch({"context_turns": value})

    def test_never_saved_is_the_defaults_and_says_so(self, memory_store):
        settings, is_default = css.resolve_chat_settings("u1")
        assert is_default is True
        assert settings == {
            "send_action": "none", "context_mode": "checkpoint_recent",
            "context_turns": 20, "checkpoint_max_turns": 5, "updated_at": None,
            # merged in from the separate source-access storage,
            # defaulting to read_only regardless of this (never-saved) legacy row.
            "source_access_mode": "read_only",
            # likewise from its own storage, default user_approval.
            "command_policy": "user_approval",
            # one value per user in their own storage; None = the default.
            "timeout_seconds": None, "command_timeout_seconds": None, "card_followup_limit": None,
        }

    def test_unknown_user_is_treated_like_someone_who_never_saved(self, memory_store):
        settings, is_default = css.resolve_chat_settings(None)
        assert is_default is True
        expected = css.defaults()
        expected["source_access_mode"] = css.SOURCE_ACCESS_DEFAULT
        expected["command_policy"] = css.COMMAND_POLICY_DEFAULT
        expected.update({"timeout_seconds": None, "command_timeout_seconds": None, "card_followup_limit": None})
        assert settings == expected

    def test_a_saved_row_comes_back_as_saved(self, memory_store):
        memory_store.row = {
            "user_id": "u1", "send_action": "invoke_ai", "context_mode": "recent",
            "context_turns": 30, "created_at": "x", "updated_at": "2026-07-30T18:22:41+09:00",
        }
        settings, is_default = css.resolve_chat_settings("u1")
        assert is_default is False
        assert settings["context_turns"] == 30
        assert settings["updated_at"] == "2026-07-30T18:22:41+09:00"

    def test_only_the_broken_field_is_reverted(self, memory_store):
        # scenario 17: one unusable value must not take a good one down with it.
        memory_store.row = {
            "user_id": "u1", "send_action": "invoke_ai", "context_mode": "last_week",
            "context_turns": 20, "created_at": "x", "updated_at": "t",
        }
        settings, _ = css.resolve_chat_settings("u1")
        assert settings["context_mode"] == "checkpoint_recent"
        assert settings["send_action"] == "invoke_ai"

    def test_reading_never_writes(self, memory_store):
        memory_store.row = {
            "user_id": "u1", "send_action": "nonsense", "context_mode": "nonsense",
            "context_turns": -3, "created_at": "x", "updated_at": "t",
        }
        css.resolve_chat_settings("u1")
        # A repair written back would erase the value that explains the problem.
        assert memory_store.writes == []
        assert memory_store.row["send_action"] == "nonsense"

    @pytest.mark.parametrize(
        "stored,expected",
        [
            (10, 10),
            (css.CONTEXT_TURNS_MAX + 50, css.CONTEXT_TURNS_MAX),  # a lowered cap: keep as much as possible
            (0, css.CONTEXT_TURNS_DEFAULT),                        # not a shrunken domain, a wrong value
            (-5, css.CONTEXT_TURNS_DEFAULT),
            ("abc", css.CONTEXT_TURNS_DEFAULT),                    # SQLite affinity lets this past the CHECK
            (True, css.CONTEXT_TURNS_DEFAULT),
            (None, css.CONTEXT_TURNS_DEFAULT),
        ],
    )
    def test_turn_count_repairs(self, memory_store, stored, expected):
        memory_store.row = {
            "user_id": "u1", "send_action": "none", "context_mode": "recent",
            "context_turns": stored, "created_at": "x", "updated_at": "t",
        }
        settings, _ = css.resolve_chat_settings("u1")
        assert settings["context_turns"] == expected

    def test_response_carries_the_limits_so_no_screen_holds_its_own_copy(self, memory_store):
        body = css.settings_response("u1")
        assert body["domain"] == {
            "send_action": ["copy_mention", "invoke_ai", "none"],
            # [checkpoint] and its no-checkpoint fallback.
            "context_mode": ["recent", "all", "checkpoint"],
            "context_turns_presets": [5, 10, 15, 20, 30],
            "context_turns_min": 1,
            "context_turns_max": css.CONTEXT_TURNS_MAX,
            "context_checkpoint_fallback_turns": 5,
            # "execute" (commands only) -- the earlier change.
            "source_access_mode": ["read_only", "execute", "edit", "edit_once"],
            "command_policy": ["always_approve", "user_approval", "reject"],
        }
        assert "updated_at" not in body["defaults"]
        # the defaults envelope carries the source-access default too.
        assert body["defaults"]["source_access_mode"] == "read_only"


# ── 4. saving the settings ────────────────────────────────────────────────────

class TestSaveSettings:
    def test_only_the_sent_field_is_written(self, memory_store):
        css.save_chat_settings("u1", {"send_action": "copy_mention"})
        assert memory_store.writes == [{"send_action": "copy_mention"}]

    def test_switching_to_all_leaves_the_turn_count_where_it_was(self, memory_store):
        css.save_chat_settings("u1", {"context_mode": "recent", "context_turns": 45})
        css.save_chat_settings("u1", {"context_mode": "all"})
        assert memory_store.row["context_turns"] == 45
        assert memory_store.row["context_mode"] == "all"

    def test_saving_flips_is_default_and_answers_with_a_fresh_read(self, memory_store):
        body = css.save_chat_settings("u1", {"context_turns": 45})
        assert body["is_default"] is False
        assert body["settings"]["context_turns"] == 45
        assert body["settings"]["updated_at"]

    def test_an_empty_patch_creates_no_row(self, memory_store):
        body = css.save_chat_settings("u1", {})
        # A defaults row here would flip is_default to false and block the hand-over
        # of the [전송 시] value still sitting in some other browser, forever.
        assert memory_store.writes == []
        assert memory_store.row is None
        assert body["is_default"] is True

    @pytest.mark.parametrize(
        "patch,field,message",
        [
            ({"send_action": "auto_copy"}, "send_action",
             "send_action must be one of copy_mention, invoke_ai, none."),
            ({"context_mode": "last_week"}, "context_mode",
             "context_mode must be one of recent, all, checkpoint."),
            ({"context_turns": 0}, "context_turns",
             f"context_turns must be between 1 and {css.CONTEXT_TURNS_MAX}."),
            ({"context_turns": css.CONTEXT_TURNS_MAX + 1}, "context_turns",
             f"context_turns must be between 1 and {css.CONTEXT_TURNS_MAX}."),
            ({"context_turns": "20"}, "context_turns", "context_turns must be an integer."),
            ({"context_turns": True}, "context_turns", "context_turns must be an integer."),
            ({"send_action": None}, "send_action", "send_action must not be null."),
            ({"auto_copy": True}, "auto_copy", "unknown field: auto_copy."),
        ],
    )
    def test_rejections(self, memory_store, patch, field, message):
        with pytest.raises(css.ChatSettingsError) as exc:
            css.save_chat_settings("u1", patch)
        assert exc.value.field == field
        assert exc.value.message == message
        assert memory_store.writes == []

    def test_the_range_message_quotes_the_live_limits(self, memory_store):
        with pytest.raises(css.ChatSettingsError) as exc:
            css.validate_patch({"context_turns": 0})
        assert str(css.CONTEXT_TURNS_MIN) in exc.value.message
        assert str(css.CONTEXT_TURNS_MAX) in exc.value.message

    def test_several_bad_fields_always_report_the_same_one(self, memory_store):
        with pytest.raises(css.ChatSettingsError) as exc:
            css.validate_patch({"context_turns": 0, "send_action": "auto_copy"})
        assert exc.value.field == "send_action"


# ── 5. the endpoint ───────────────────────────────────────────────────────────

def _client() -> TestClient:
    app = FastAPI()
    app.include_router(chat_settings_routes.router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "u1", "username": "U"}
    return TestClient(app)


class TestChatSettingsEndpoint:
    def test_handlers_stay_synchronous(self):
        # The store below is synchronous; an async handler would block the loop for
        # every other request.
        assert not inspect.iscoroutinefunction(chat_settings_routes.get_my_chat_settings)
        assert not inspect.iscoroutinefunction(chat_settings_routes.patch_my_chat_settings)

    def test_get_answers_with_defaults_for_a_new_user(self, memory_store):
        body = _client().get("/me/chat-settings").json()
        assert body["ok"] is True
        assert body["is_default"] is True
        assert body["settings"]["send_action"] == "none"
        assert body["domain"]["context_turns_max"] == css.CONTEXT_TURNS_MAX

    def test_patch_saves_and_returns_the_stored_settings(self, memory_store):
        response = _client().patch("/me/chat-settings", json={"context_turns": 45})
        assert response.status_code == 200
        assert response.json()["settings"]["context_turns"] == 45
        assert memory_store.writes == [{"context_turns": 45}]

    def test_patch_out_of_range_is_a_422_naming_the_field(self, memory_store):
        response = _client().patch("/me/chat-settings", json={"context_turns": 0})
        assert response.status_code == 422
        assert response.json() == {
            "ok": False,
            "error": {
                "code": "invalid_request",
                "field": "context_turns",
                "message": f"context_turns must be between 1 and {css.CONTEXT_TURNS_MAX}.",
            },
        }
        assert memory_store.writes == []

    def test_an_unknown_key_is_refused_rather_than_ignored(self, memory_store):
        response = _client().patch("/me/chat-settings", json={"auto_copy": True})
        assert response.status_code == 422
        assert response.json()["error"]["field"] == "auto_copy"

    def test_a_string_number_is_not_quietly_coerced(self, memory_store):
        response = _client().patch("/me/chat-settings", json={"context_turns": "20"})
        assert response.status_code == 422
        assert response.json()["error"]["message"] == "context_turns must be an integer."

    def test_the_address_names_no_user(self):
        paths = {route.path for route in chat_settings_routes.router.routes}
        assert paths == {"/me/chat-settings"}


# ── 5b. a saved 1..999 reaches the invocation (Rev.4, the earlier implementation) ───────

class _WindowRoute:
    """Stands in for ``conversation_routes._list_authenticated`` with the real paging rules.

    A page is capped at ``TURN_LIMIT_MAX`` (a request above it is trimmed, not refused) and
    ``next_after_seq`` is the last delivered seq whenever more rows follow the page --
    the same two rules ``conversation_query_service.list_turns`` applies.
    """

    def __init__(self, head_seq):
        self.head_seq = head_seq
        self.calls: list[tuple] = []

    def __call__(self, _doc, _raw, after_seq, before_seq, limit, include_head):
        import json as _json
        from types import SimpleNamespace

        self.calls.append((after_seq, before_seq, limit, include_head))
        effective = min(
            conversation_query_service.TURN_LIMIT_DEFAULT if limit is None else int(limit),
            conversation_query_service.TURN_LIMIT_MAX,
        )
        rows = list(range(after_seq + 1, self.head_seq + 1))
        picked = rows[:effective]
        more = len(rows) > effective
        body = {
            "ok": True,
            "head_seq": self.head_seq,
            "limit": effective,
            "next_after_seq": picked[-1] if (more and picked) else None,
            "has_more": more,
            "truncated_by": "limit" if more else None,
            "turns": [{"seq": s, "role": "user", "body": str(s)} for s in picked],
            "head": {"opening_turns": []} if include_head else None,
        }
        return SimpleNamespace(status_code=200, body=_json.dumps(body).encode("utf-8"))


class TestSavedTurnCountReachesTheInvocation:
    """Save N through the endpoint, read it back with GET, then check that BOTH consumers
    of the stored setting -- the copied mention and the API-provider context read -- start
    at after_seq = max(0, head - N) and the API read really delivers the N turns."""

    DOC = "flowgate.default.0362.0006-CH"

    @staticmethod
    def _save_and_reread(client, n):
        saved = client.patch("/me/chat-settings", json={"context_mode": "recent", "context_turns": n})
        assert saved.status_code == 200
        assert saved.json()["settings"]["context_turns"] == n
        reread = client.get("/me/chat-settings").json()
        assert reread["is_default"] is False
        assert reread["settings"]["context_mode"] == "recent"
        assert reread["settings"]["context_turns"] == n  # not corrected on the way out
        return reread["settings"]

    def _mention_after_seq(self, monkeypatch, head_seq):
        monkeypatch.setattr(ims, "_chat_lookup_sections", lambda **_kwargs: [])
        monkeypatch.setattr(ims.conversation_turns, "current_head_seq", lambda _doc: head_seq)
        text = ims.build_conversation_mention(
            doc_id=self.DOC, project="flowgate", module="default",
            group_name="flowgate.default.0362", raw_token="RAW",
            token_id="tok_0012", api_base_url="http://h:1/api/v1", user_id="u1",
        )
        marker = f"/conversation/{self.DOC}/turns?after_seq="
        return int(text.split(marker)[1].split("&")[0]), text

    def _api_window(self, monkeypatch, head_seq):
        from flowgate.workspace.conversation.turns import routes as conversation_routes
        from flowgate.ai.invoke.engine import worker as ai_worker

        route = _WindowRoute(head_seq)
        monkeypatch.setattr(conversation_routes, "_authenticate", lambda *_a: ({}, None))
        monkeypatch.setattr(ai_worker.conversation_turns, "current_head_seq", lambda _doc: head_seq)
        monkeypatch.setattr(conversation_routes, "_list_authenticated", route)
        status, payload = ai_worker._conversation_context(
            {"doc_ref": self.DOC, "issued_to": "u1"}, "raw-token"
        )
        assert status == 200
        return payload, route

    @pytest.mark.parametrize(
        "n,head_seq",
        [
            (1, 40),       # lower bound
            (10, 23),      # a preset
            (200, 1000),   # exactly one page
            (201, 1000),   # first value that needs a second page
            (250, 1000),   # N > 200: page cap, then continuation
            (999, 1500),   # upper bound over five pages
            (999, 999),    # head == N: nothing folded
            (999, 40),     # head < N: starts at 0, delivers what exists
            (5, 3),        # head < N with a small N
        ],
    )
    def test_saved_value_is_what_both_paths_use(self, memory_store, monkeypatch, n, head_seq):
        client = _client()
        self._save_and_reread(client, n)
        expected_after = max(0, head_seq - n)

        mention_after, text = self._mention_after_seq(monkeypatch, head_seq)
        payload, route = self._api_window(monkeypatch, head_seq)

        assert mention_after == expected_after
        assert payload["context_window"] == {
            "mode": "recent", "context_turns": n,
            "after_seq": expected_after, "folded": expected_after,
        }
        # The mention and the API read agree on the start of the window.
        assert payload["context_window"]["after_seq"] == mention_after

        delivered = [turn["seq"] for turn in payload["turns"]]
        assert delivered == list(range(expected_after + 1, head_seq + 1))
        assert len(delivered) == min(n, head_seq)
        assert route.calls[0][0] == expected_after
        assert route.calls[0][2] == n  # the saved N is what the worker asks for first
        assert [call[3] for call in route.calls] == [True] + [False] * (len(route.calls) - 1)
        assert ("folded" in text) is (expected_after > 0)

    def test_above_one_page_the_cap_splits_the_read_and_still_delivers_n(self, memory_store, monkeypatch):
        self._save_and_reread(_client(), 999)
        payload, route = self._api_window(monkeypatch, 1500)
        assert conversation_query_service.TURN_LIMIT_MAX < 999
        # 999 = 4 * 200 + 199: each follow-up asks only for what is still missing.
        assert [call[2] for call in route.calls] == [999, 799, 599, 399, 199]
        assert [call[0] for call in route.calls] == [501, 701, 901, 1101, 1301]
        assert len(payload["turns"]) == 999
        assert payload["turns"][0]["seq"] == 502  # after_seq=501 is exclusive
        assert payload["turns"][-1]["seq"] == 1500

    def test_all_mode_ignores_the_saved_count_and_starts_at_zero(self, memory_store, monkeypatch):
        client = _client()
        self._save_and_reread(client, 999)
        assert client.patch("/me/chat-settings", json={"context_mode": "all"}).status_code == 200
        reread = client.get("/me/chat-settings").json()["settings"]
        assert (reread["context_mode"], reread["context_turns"]) == ("all", 999)  # count kept
        mention_after, text = self._mention_after_seq(monkeypatch, 1500)
        assert mention_after == 0
        assert "folded" not in text

    def test_preset_then_direct_value_then_all_then_direct_value_again(self, memory_store, monkeypatch):
        client = _client()
        for n in (10, 999, 1, 250):
            self._save_and_reread(client, n)
            mention_after, _text = self._mention_after_seq(monkeypatch, 1500)
            assert mention_after == 1500 - n
        client.patch("/me/chat-settings", json={"context_mode": "all"})
        assert self._mention_after_seq(monkeypatch, 1500)[0] == 0
        self._save_and_reread(client, 999)
        assert self._mention_after_seq(monkeypatch, 1500)[0] == 501

    def test_a_refused_value_leaves_the_last_saved_one_in_force(self, memory_store, monkeypatch):
        client = _client()
        self._save_and_reread(client, 999)
        for bad in (0, 1000):
            assert client.patch("/me/chat-settings", json={"context_turns": bad}).status_code == 422
        assert client.get("/me/chat-settings").json()["settings"]["context_turns"] == 999
        assert self._mention_after_seq(monkeypatch, 1500)[0] == 501


# ── 6. the store's SQL ────────────────────────────────────────────────────────

class TestStoreSql:
    def test_reading_is_a_single_keyed_lookup(self, fake_store):
        store.get("u1")
        sql, params = fake_store.fetched[0]
        assert "WHERE user_id = ?" in sql
        assert params == ["u1"]
        assert fake_store.executed == []

    def test_upsert_updates_only_the_sent_column(self, fake_store):
        store.upsert(
            "u1",
            columns={"send_action": "copy_mention"},
            unset_columns=css.defaults(),
            updated_at="T",
        )
        sql, params = fake_store.executed[0]
        set_clause = sql.split("DO UPDATE SET")[1]
        assert "send_action = excluded.send_action" in set_clause
        assert "updated_at = excluded.updated_at" in set_clause
        assert "context_mode" not in set_clause
        assert "context_turns" not in set_clause
        # created_at in the SET list would reset "when this row first appeared" on
        # every save and leave the column meaning nothing.
        assert "created_at" not in set_clause
        # All six values still travel, because the INSERT branch has NOT NULL columns
        # the request did not mention.
        assert params == ["u1", "copy_mention", "recent", 20, "T", "T"]

    def test_an_empty_patch_never_reaches_the_table(self, fake_store):
        with pytest.raises(ValueError):
            store.upsert("u1", columns={}, unset_columns=css.defaults(), updated_at="T")
        assert fake_store.executed == []


# ── 7. the table ──────────────────────────────────────────────────────────────

@pytest.fixture
def chat_settings_db(all_migrations_db):
    conn = all_migrations_db
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "INSERT OR IGNORE INTO users(user_id,username,email,password,is_active,is_admin,"
        "first_login_required,created_at,updated_at) VALUES "
        "('usr_0362','chat0362','chat0362@test','pw',1,0,0,datetime('now'),datetime('now'))"
    )
    conn.commit()
    yield conn
    conn.execute("DELETE FROM user_chat_settings WHERE user_id = 'usr_0362'")
    conn.execute("DELETE FROM users WHERE user_id = 'usr_0362'")
    conn.commit()


def _insert(conn, **overrides):
    row = {
        "user_id": "usr_0362", "send_action": "none", "context_mode": "recent",
        "context_turns": 20, "created_at": "T", "updated_at": "T",
    }
    row.update(overrides)
    conn.execute(
        "INSERT INTO user_chat_settings "
        "(user_id, send_action, context_mode, context_turns, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [row["user_id"], row["send_action"], row["context_mode"],
         row["context_turns"], row["created_at"], row["updated_at"]],
    )


class TestMigration:
    def test_it_ships_for_every_dialect(self):
        # check_db_ready compares the DB_TYPE directory against the migrations table, so
        # a single-dialect migration leaves the other engines "ready" without the table.
        for dialect in DIALECTS:
            assert (MIGRATIONS_DIR / dialect / MIGRATION_NAME).is_file(), dialect

    def test_the_number_is_not_shared_with_another_file(self):
        # The loader reads *.sql in sort order; a duplicate number has hidden a file before.
        for dialect in DIALECTS:
            names = sorted(p.name for p in (MIGRATIONS_DIR / dialect).glob("076_*.sql"))
            assert names == [MIGRATION_NAME], (dialect, names)

    def test_it_only_adds(self):
        for dialect in DIALECTS:
            body = (MIGRATIONS_DIR / dialect / MIGRATION_NAME).read_text(encoding="utf-8")
            assert "ALTER TABLE" not in body
            assert "DROP TABLE" not in body

    def test_one_row_per_user(self, chat_settings_db):
        _insert(chat_settings_db)
        with pytest.raises(sqlite3.IntegrityError):
            _insert(chat_settings_db)
        chat_settings_db.rollback()

    def test_the_two_closed_domains_are_enforced(self, chat_settings_db):
        for column, value in (("send_action", "auto_copy"), ("context_mode", "last_week")):
            with pytest.raises(sqlite3.IntegrityError):
                _insert(chat_settings_db, **{column: value})
            chat_settings_db.rollback()

    def test_zero_turns_is_refused(self, chat_settings_db):
        # n = 0 means the invoked AI does not even receive the message it must answer.
        with pytest.raises(sqlite3.IntegrityError):
            _insert(chat_settings_db, context_turns=0)
        chat_settings_db.rollback()

    def test_the_upper_bound_is_left_to_the_code(self, chat_settings_db):
        # The cap (CONTEXT_TURNS_MAX) is code, not schema, and moves. A CHECK here would turn
        # lowering that constant into a table-rebuild migration that fails on old rows.
        _insert(chat_settings_db, context_turns=100_000)
        chat_settings_db.rollback()

    def test_no_column_carries_a_default(self, chat_settings_db):
        # The one source of truth for defaults is the service; a second copy in the
        # schema is a copy that eventually disagrees.
        columns = chat_settings_db.execute(
            "PRAGMA table_info(user_chat_settings)"
        ).fetchall()
        assert columns, "user_chat_settings is missing"
        for column in columns:
            assert column["dflt_value"] is None, column["name"]
            assert column["notnull"] == 1, column["name"]

    def test_deleting_the_user_takes_the_settings_with_them(self, chat_settings_db):
        _insert(chat_settings_db)
        chat_settings_db.commit()
        chat_settings_db.execute("DELETE FROM users WHERE user_id = 'usr_0362'")
        chat_settings_db.commit()
        left = chat_settings_db.execute(
            "SELECT COUNT(*) AS n FROM user_chat_settings WHERE user_id = 'usr_0362'"
        ).fetchone()
        assert left["n"] == 0
