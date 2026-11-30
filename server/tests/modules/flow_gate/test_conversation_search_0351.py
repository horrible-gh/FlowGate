"""Conversation-turn search + merge into document search (the earlier change, T4, the earlier implementation).

Full-schema harness (mirrors test_content_search_0123.py): all sqlite migrations
applied to a real temp DB, so both `documents` (title/status/project_id/…) and
`conversation_turns`/`conversation_docs` exist together for the JOIN this feature adds.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
os.environ["FLOWGATE_TOKEN_PEPPER_ACTIVE_ID"] = "test1"
os.environ["FLOWGATE_TOKEN_PEPPER_test1"] = "test-pepper-value-123"

_SERVER_DIR = Path(__file__).resolve().parents[3]
_SCHEMA_DIR = _SERVER_DIR / "sql" / "migrations" / "sqlite"
sys.path.insert(0, str(_SERVER_DIR))

_GROUP = "testprj-__ALL__-0351search"
_TURN_MARKER = "zturnmarkerxyz"
_STALE_FILE_MARKER = "zstalefilemarkerxyz"
_FAILED_FILE_MARKER = "zfailedfilemarkerxyz"


class _MockDB:
    def __init__(self, db_path: str):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")

    def execute(self, sql: str, params=None):
        self._conn.execute(sql, params or [])
        self._conn.commit()

    def fetch_one(self, sql: str, params=None):
        row = self._conn.execute(sql, params or []).fetchone()
        return dict(row) if row else None

    def fetch_all(self, sql: str, params=None):
        return [dict(r) for r in self._conn.execute(sql, params or []).fetchall()]

    @contextmanager
    def begin_transaction(self):
        yield _MockTxn(self._conn)

    def close(self):
        self._conn.close()


class _MockTxn:
    def __init__(self, conn):
        self._conn = conn
        self._last_cursor = None

    def execute(self, sql: str, params=None):
        self._last_cursor = self._conn.execute(sql, params or [])
        self._conn.commit()

    def fetch_one(self):
        if self._last_cursor is None:
            return None
        row = self._last_cursor.fetchone()
        return dict(row) if row else None

    def fetch_all(self):
        if self._last_cursor is None:
            return []
        return [dict(r) for r in self._last_cursor.fetchall()]


@pytest.fixture(scope="module")
def storage_root():
    prev = os.environ.get("FLOWGATE_STORAGE_DIR")
    root = tempfile.mkdtemp(prefix="fg_conv_search_")
    os.environ["FLOWGATE_STORAGE_DIR"] = root
    yield Path(root)
    if prev is None:
        os.environ.pop("FLOWGATE_STORAGE_DIR", None)
    else:
        os.environ["FLOWGATE_STORAGE_DIR"] = prev


@pytest.fixture(scope="module")
def tmp_db():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    mock_db = _MockDB(db_path)
    for sql_file in sorted(_SCHEMA_DIR.glob("*.sql")):
        try:
            mock_db._conn.executescript(sql_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    mock_db._conn.commit()
    yield mock_db, db_path
    mock_db.close()
    os.unlink(db_path)


@pytest.fixture(scope="module", autouse=True)
def patch_store(tmp_db):
    mock_db, _ = tmp_db
    from flowgate.infra.db import connection as conn_mod

    original_store = conn_mod.STORE

    class _PatchedStore(conn_mod.FlowGateStore):
        def __init__(self):
            self._db = mock_db
            self._sq = None

        def _sql(self, key: str) -> str:
            raise NotImplementedError

    conn_mod.STORE = _PatchedStore()
    # Module-scoped seed fixtures run before the function-scoped startup fixture.
    from flowgate.flow.graph.ports import card_document_ports
    from flowgate.flow.card.document_edit import integration
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(card_document_ports, "_handlers", dict(card_document_ports._handlers))
        integration.register()
        try:
            yield
        finally:
            conn_mod.STORE = original_store


def _write_doc_file(storage_root: Path, rel_path: str, body: str) -> None:
    target = storage_root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")


def _seed_turns(doc_id: str, bodies: list[str], start: int = 1) -> None:
    from flowgate.workspace.conversation.repository import conversation_turns as turn_store

    for offset, body in enumerate(bodies):
        seq = start + offset
        key = f"search-seed:{doc_id}:{seq}"
        turn_store.insert_migrated_turn(
            doc_id=doc_id, seq=seq, speaker="user" if seq % 2 else "ai",
            participant_key="user:u1" if seq % 2 else "provider:legacy:x",
            display_name=None if seq % 2 else "Claude",
            locale="ko" if seq % 2 else None,
            body=body, body_hash=hashlib.sha256(body.encode()).hexdigest(),
            based_on_seq=seq - 1, idempotency_key=key,
            idempotency_hash=hashlib.sha256(key.encode()).hexdigest(),
            created_at=f"2026-07-29T10:{seq:02d}:00+09:00",
        )


@pytest.fixture(scope="module")
def seed_data(tmp_db, storage_root):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.workspace.project.repository import projects
    from flowgate.account.identity.repository import users
    from flowgate.workspace.conversation.repository import conversation_turns as turn_store
    from flowgate.infra.db.connection import get_store, now_iso
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    content_search_service.reset_cache()

    projects.create({"project_id": "testprj", "project_name": "Test Project"})
    users.create({
        "user_id": "usr_test_001", "username": "testuser",
        "email": "test@example.com", "password": "hashed_pw",
    })

    store = get_store()
    now = now_iso()
    store._execute(
        "INSERT OR IGNORE INTO roles (role_id, role_name, created_at, updated_at) VALUES (?,?,?,?)",
        ["role_worker", "Worker", now, now],
    )
    for perm in ["document.create", "document.read", "document.update"]:
        store._execute(
            "INSERT OR IGNORE INTO permissions (permission_id, permission_name, created_at) VALUES (?,?,?)",
            [perm, perm, now],
        )
        store._execute(
            "INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?,?)",
            ["role_worker", perm],
        )
    store._execute(
        "INSERT OR IGNORE INTO user_project_roles (user_id, project_id, role_id, granted_at) VALUES (?,?,?,?)",
        ["usr_test_001", "testprj", "role_worker", now],
    )
    db_groups.create({
        "group_id": _GROUP, "project_id": "testprj", "module": "__ALL__", "title": "Search Group",
    })

    # CH #1: migrated — its stale file body must be EXCLUDED from doc-body search
    # (T4 §5), and its turns must be found by turn search instead.
    migrated_rel = "documents/testprj/main/0351search/0001-CH_doc.md"
    _write_doc_file(
        storage_root, migrated_rel,
        f"---\ntitle: chat\n---\n\nThis stale frozen file still says {_STALE_FILE_MARKER}.\n",
    )
    db_docs.create({
        "doc_id": "testprj.__ALL__.0351search.0001-CH", "project_id": "testprj",
        "type_code": "CH", "seq": 1, "title": "Migrated Chat", "group_id": _GROUP,
        "module": "__ALL__", "owner_id": "usr_test_001", "status": "open",
        "file_path": migrated_rel,
    })
    turn_store.ensure_migration_row("testprj.__ALL__.0351search.0001-CH")
    store._execute(
        "UPDATE conversation_docs SET migration_state = 'migrated' WHERE doc_id = ?",
        ["testprj.__ALL__.0351search.0001-CH"],
    )
    _seed_turns(
        "testprj.__ALL__.0351search.0001-CH",
        [f"hello {_TURN_MARKER} one", f"hello {_TURN_MARKER} two",
         f"hello {_TURN_MARKER} three", f"hello {_TURN_MARKER} four"],
    )
    # Also plant the stale marker in a turn so we can prove doc-body search never
    # matches it via the file (it would only ever match via the turn path).
    _seed_turns(
        "testprj.__ALL__.0351search.0001-CH", [f"turn says {_STALE_FILE_MARKER} too"], start=5,
    )

    # CH #2: migration FAILED — its file stays the record of truth and must still be
    # searchable via the ordinary document-body path.
    failed_rel = "documents/testprj/main/0351search/0002-CH_doc.md"
    _write_doc_file(
        storage_root, failed_rel,
        f"---\ntitle: chat\n---\n\nThis LEGACY body still says {_FAILED_FILE_MARKER}.\n",
    )
    db_docs.create({
        "doc_id": "testprj.__ALL__.0351search.0002-CH", "project_id": "testprj",
        "type_code": "CH", "seq": 2, "title": "Failed Chat", "group_id": _GROUP,
        "module": "__ALL__", "owner_id": "usr_test_001", "status": "open",
        "file_path": failed_rel,
    })
    turn_store.ensure_migration_row("testprj.__ALL__.0351search.0002-CH")
    store._execute(
        "UPDATE conversation_docs SET migration_state = 'failed' WHERE doc_id = ?",
        ["testprj.__ALL__.0351search.0002-CH"],
    )

    # A non-CH document — used to prove the `type` facet suppresses turn results.
    other_rel = "documents/testprj/main/0351search/0003-R_doc.md"
    _write_doc_file(storage_root, other_rel, "# Root\n\nUnrelated body.\n")
    db_docs.create({
        "doc_id": "testprj.__ALL__.0351search.0003-R", "project_id": "testprj",
        "type_code": "R", "seq": 3, "title": "Other Root", "group_id": _GROUP,
        "module": "__ALL__", "owner_id": "usr_test_001", "status": "open",
        "file_path": other_rel,
    })
    yield


def _build_client():
    from flowgate.workspace.project.listing.routes import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _issue_bearer(tmp_path, user_id: str = "usr_test_001", project: str = "testprj") -> str:
    from flowgate.account.identity.tokens import service as token_service

    issued = token_service.issue(
        project=project, group_id=_GROUP, action_scope="new", doc_ref=None, issued_to=user_id,
    )
    return issued["raw_token"]


def _get(client, path, raw):
    return client.get(path, headers={"Authorization": f"Bearer {raw}"})


# ── Unit tests ──

def test_turn_search_finds_matches_across_turns(seed_data):
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    # Override the production per-doc cap so all four are visible; the earlier implementation orders
    # newest turns first, with descending seq as the deterministic tie-breaker.
    items = content_search_service.search_conversation_turns(
        q=_TURN_MARKER, project="testprj", per_doc=10,
    )
    assert len(items) == 4
    assert all(i["match_kind"] == "conversation_turn" for i in items)
    assert all(i["doc_id"] == "testprj.__ALL__.0351search.0001-CH" for i in items)
    assert all(_TURN_MARKER in i["snippet"] for i in items)
    assert [i["seq"] for i in items] == [4, 3, 2, 1]


def test_turn_search_caps_results_per_document(seed_data):
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    items = content_search_service.search_conversation_turns(
        q=_TURN_MARKER, project="testprj", per_doc=2,
    )
    assert len(items) == 2
    assert [i["seq"] for i in items] == [4, 3]


def test_turn_search_percent_and_underscore_are_literal_not_wildcards(seed_data):
    from flowgate.infra.db.connection import get_store, now_iso
    from flowgate.workspace.conversation.repository import conversation_turns as turn_store
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    literal_body = "50%_off coupon zwildcardlitmarker"
    turn_store.insert_migrated_turn(
        doc_id="testprj.__ALL__.0351search.0001-CH", seq=50, speaker="user",
        participant_key="user:u1", display_name=None, locale="ko", body=literal_body,
        body_hash=hashlib.sha256(literal_body.encode()).hexdigest(), based_on_seq=49,
        idempotency_key="wildcard-lit-1",
        idempotency_hash=hashlib.sha256(b"wildcard-lit-1").hexdigest(),
        created_at=now_iso(),
    )
    hits = content_search_service.search_conversation_turns(q="50%_off", project="testprj")
    assert any("zwildcardlitmarker" in i["snippet"] for i in hits)
    # A query with the SAME characters but not actually present in any turn must not
    # match everything via an unescaped wildcard interpretation.
    no_hits = content_search_service.search_conversation_turns(q="zzz%zzz_zzz", project="testprj")
    assert no_hits == []


def test_turn_search_is_case_insensitive(seed_data):
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    items = content_search_service.search_conversation_turns(q=_TURN_MARKER.upper(), project="testprj")
    assert len(items) > 0


def test_turn_search_snippet_is_at_most_120_characters(seed_data):
    from flowgate.infra.db.connection import now_iso
    from flowgate.workspace.conversation.repository import conversation_turns as turn_store
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    marker = "zsnippetlengthmarker"
    body = "a" * 80 + marker + "b" * 200
    turn_store.insert_migrated_turn(
        doc_id="testprj.__ALL__.0351search.0001-CH", seq=51, speaker="user",
        participant_key="user:u1", display_name=None, locale="ko", body=body,
        body_hash=hashlib.sha256(body.encode()).hexdigest(), based_on_seq=50,
        idempotency_key="snippet-limit-1",
        idempotency_hash=hashlib.sha256(b"snippet-limit-1").hexdigest(),
        created_at=now_iso(),
    )
    hits = content_search_service.search_conversation_turns(q=marker, project="testprj")
    assert len(hits) == 1
    assert hits[0]["snippet"].startswith("…") and hits[0]["snippet"].endswith("…")
    assert len(hits[0]["snippet"].strip("…")) <= content_search_service.SEARCH_SNIPPET_CHARS


def test_turn_search_hides_partial_rows_while_migration_is_in_progress(seed_data):
    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    doc_id = "testprj.__ALL__.0351search.0001-CH"
    store = get_store()
    store._execute(
        "UPDATE conversation_docs SET migration_state = 'in_progress' WHERE doc_id = ?", [doc_id],
    )
    try:
        assert content_search_service.search_conversation_turns(
            q=_TURN_MARKER, project="testprj",
        ) == []
    finally:
        store._execute(
            "UPDATE conversation_docs SET migration_state = 'migrated' WHERE doc_id = ?", [doc_id],
        )


# ── Deduplicate against body-search results ──

def test_migrated_ch_stale_file_body_is_excluded_from_document_body_search(seed_data):
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    page, total = content_search_service.search_document_bodies(q=_STALE_FILE_MARKER, project="testprj")
    assert total == 0
    assert page == []


def test_failed_ch_file_body_is_still_searchable(seed_data):
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    page, total = content_search_service.search_document_bodies(q=_FAILED_FILE_MARKER, project="testprj")
    assert total == 1
    assert page[0]["doc_id"] == "testprj.__ALL__.0351search.0002-CH"
    assert page[0]["match_kind"] == "document_body"
    assert page[0]["matched_in"] == "body"


# ── Combined HTTP endpoint ──

def test_merged_endpoint_carries_both_match_kinds(seed_data, tmp_path):
    client = _build_client()
    raw = _issue_bearer(tmp_path)

    resp = _get(client, f"/api/v1/search/documents/content?q={_TURN_MARKER}&project=testprj", raw)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    kinds = {i["match_kind"] for i in data["items"]}
    assert kinds == {"conversation_turn"}
    assert data["turn_total"] == len(data["items"])
    # total/offset/limit keep their pre-existing document-body-only meaning.
    assert data["total"] == 0


def test_merged_endpoint_type_facet_excludes_turn_results(seed_data, tmp_path):
    client = _build_client()
    raw = _issue_bearer(tmp_path)

    resp = _get(client, f"/api/v1/search/documents/content?q={_TURN_MARKER}&project=testprj&type=R", raw)
    assert resp.status_code == 200
    data = resp.json()
    assert data["items"] == []
    assert data["turn_total"] == 0


def test_merged_endpoint_document_body_and_turn_hits_coexist(seed_data, tmp_path):
    client = _build_client()
    raw = _issue_bearer(tmp_path)

    resp = _get(client, f"/api/v1/search/documents/content?q={_FAILED_FILE_MARKER}&project=testprj", raw)
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    body_hits = [i for i in data["items"] if i["match_kind"] == "document_body"]
    assert len(body_hits) == 1
    assert body_hits[0]["doc_id"] == "testprj.__ALL__.0351search.0002-CH"


def test_turn_search_scopes_projects_before_limit(seed_data, tmp_path, monkeypatch):
    from flowgate.workspace.document.core.lookup import content_search as content_search_service
    from flowgate.ai.source import auth_outbound
    assert content_search_service.search_conversation_turns(
        q=_TURN_MARKER, allowed_projects=[], limit=1) == []
    assert content_search_service.search_conversation_turns(
        q=_TURN_MARKER, allowed_projects=["unreadable"], limit=1) == []
    assert len(content_search_service.search_conversation_turns(
        q=_TURN_MARKER, allowed_projects=["testprj"], limit=1)) == 1
    client = _build_client()
    raw = _issue_bearer(tmp_path)
    response = _get(client, f"/api/v1/search/documents/content?q={_TURN_MARKER}", raw)
    assert response.status_code == 200
    assert response.json()["turn_total"] > 0
    assert all(item["group_title"] == "Search Group" for item in response.json()["items"])


# F82 / #53: scopes, stable keyset pages, and rank-before-limit regression.
@pytest.fixture
def many_search_turns(seed_data):
    from flowgate.infra.db.connection import get_store
    first = "testprj.__ALL__.0351search.0001-CH"
    second = "testprj.__ALL__.0351search.0002-CH"
    marker = "f82_search_marker"
    store = get_store()
    store._execute("UPDATE conversation_docs SET migration_state = 'migrated' WHERE doc_id = ?", [second])
    _seed_turns(first, [marker] * 70, start=100)
    _seed_turns(second, [marker], start=100)
    # Equal timestamps force the keyset's seq tie-breaker on every page.
    store._execute("UPDATE conversation_turns SET created_at = ? WHERE doc_id = ? AND seq >= 100",
                   ["2026-11-24T08:00:00+09:00", first])
    store._execute("UPDATE conversation_turns SET created_at = ? WHERE doc_id = ? AND seq >= 100",
                   ["2026-11-23T08:00:00+09:00", second])
    try:
        yield first, second, marker
    finally:
        for doc_id in (first, second):
            store._execute("DELETE FROM conversation_turns WHERE doc_id = ? AND seq >= 100", [doc_id])
        store._execute("UPDATE conversation_docs SET migration_state = 'failed' WHERE doc_id = ?", [second])


@pytest.mark.parametrize("sort", ["asc", "desc"])
def test_scoped_cursor_exhausts_without_duplicates_or_gaps(many_search_turns, sort):
    from flowgate.workspace.document.core.lookup import content_search as svc
    first, _, marker = many_search_turns
    cursor = None
    seqs = []
    while True:
        page, cursor = svc.search_conversation_turns_page(
            marker, doc_id=first, sort=sort, cursor=cursor, limit=7, include_matches=False)
        seqs.extend(item["seq"] for item in page)
        if cursor is None:
            break
        assert len(seqs) <= 70
    assert seqs == sorted(range(100, 170), reverse=sort == "desc")


def test_rank_before_limit_preserves_other_conversation(many_search_turns):
    from flowgate.workspace.document.core.lookup import content_search as svc
    first, second, marker = many_search_turns
    for scope in ({}, {"group_id": _GROUP}):
        page, cursor = svc.search_conversation_turns_page(marker, include_matches=False, **scope)
        assert [item["doc_id"] for item in page] == [first] * 3 + [second]
        assert cursor is None
    assert svc.search_conversation_turns_page(marker, group_id="missing")[0] == []
    assert svc.search_conversation_turns_page(marker, doc_id=first, allowed_projects=[])[0] == []


@pytest.mark.parametrize("sort", ["asc", "desc"])
def test_cursor_ignores_appended_turns(many_search_turns, sort):
    from flowgate.workspace.document.core.lookup import content_search as svc
    from flowgate.infra.db.connection import get_store
    first, _, marker = many_search_turns
    page, cursor = svc.search_conversation_turns_page(marker, doc_id=first, sort=sort, limit=50,
                                                     include_matches=False)
    _seed_turns(first, [marker], start=170)
    get_store()._execute("UPDATE conversation_turns SET created_at = ? WHERE doc_id = ? AND seq = 170",
                        ["2026-11-24T08:00:00+09:00", first])
    rest, cursor = svc.search_conversation_turns_page(marker, doc_id=first, sort=sort, cursor=cursor,
                                                     include_matches=False)
    assert cursor is None
    assert [i["seq"] for i in page + rest] == sorted(range(100, 170), reverse=sort == "desc")


def test_cursor_rejects_changed_conditions_and_malformed_values(many_search_turns):
    from flowgate.workspace.document.core.lookup import content_search as svc
    first, second, marker = many_search_turns
    _, cursor = svc.search_conversation_turns_page(marker, doc_id=first, limit=1, include_matches=False)
    for changed in ({"doc_id": second}, {"sort": "asc"}, {"status": "closed"}, {"q": "other"}):
        kwargs = dict(q=marker, doc_id=first, cursor=cursor, include_matches=False)
        kwargs.update(changed)
        with pytest.raises(ValueError):
            svc.search_conversation_turns_page(**kwargs)
    for bad in ("", "%%%", "W10=", "e30=", "x" * 4097):
        with pytest.raises(ValueError):
            svc.search_conversation_turns_page(marker, doc_id=first, cursor=bad)


def test_scoped_http_cursor_and_validation(many_search_turns, tmp_path):
    first, second, marker = many_search_turns
    client = _build_client()
    raw = _issue_bearer(tmp_path)
    url = "/api/v1/search/documents/content"
    headers = {"Authorization": f"Bearer {raw}"}
    params = dict(q=marker, doc_id=first, sort="asc", limit=7, include_matches="false")
    response = client.get(url, params=params, headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert [i["seq"] for i in data["items"]] == list(range(100, 107))
    assert data["next_cursor"] and data["turn_total"] == 7
    params["cursor"] = data["next_cursor"]
    response = client.get(url, params=params, headers=headers)
    assert response.status_code == 200
    assert [i["seq"] for i in response.json()["items"]] == list(range(107, 114))
    for bad in ({"sort": "wrong"}, {"doc_id": first, "group_id": _GROUP},
                {"cursor": "bad"}, {"doc_id": first, "cursor": "bad"},
                {"doc_id": " "}, {"group_id": " "}):
        assert client.get(url, params=dict(q=marker, **bad), headers=headers).status_code == 400
    response = client.get(url, params=dict(q=marker, group_id=_GROUP), headers=headers)
    assert response.status_code == 200
    assert {i["doc_id"] for i in response.json()["items"]} == {first, second}
    assert response.json()["next_cursor"] is None


# F82 / #55: compact single-conversation wire contract.
@pytest.mark.parametrize("sort", ["asc", "desc"])
def test_compact_http_total_snapshot_and_no_detail_queries(many_search_turns, tmp_path, sort):
    from flowgate.workspace.document.core.lookup import content_search as svc
    first, _, marker = many_search_turns
    client = _build_client()
    headers = {"Authorization": f"Bearer {_issue_bearer(tmp_path)}"}
    params = dict(q=marker, doc_id=first, sort=sort, limit=50)
    with patch.object(svc, "_turn_matches", side_effect=AssertionError("detail queried")), \
         patch.object(svc, "search_document_bodies", side_effect=AssertionError("body queried")):
        response = client.get("/api/v1/search/documents/content", params=params, headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 70 and data["turn_total"] == 50
        assert data["doc_id"] == first
        assert "after_seq=<seq-1>&through_seq=<seq>&limit=1" in data["turn_read"]
        assert "hits_per_doc" not in data and "context_lines" not in data
        assert all(set(item) == {"seq", "speaker", "display_name", "created_at", "snippet"}
                   for item in data["items"])
        _seed_turns(first, [marker], start=170)
        params["cursor"] = data["next_cursor"]
        rest = client.get("/api/v1/search/documents/content", params=params, headers=headers).json()
        assert rest["total"] == 70 and rest["turn_total"] == 20
        assert rest["next_cursor"] is None
        assert [i["seq"] for i in data["items"] + rest["items"]] == sorted(range(100, 170), reverse=sort == "desc")


def test_compact_size_and_explicit_detail(many_search_turns, tmp_path):
    import json
    from flowgate.infra.db.connection import get_store
    first, _, marker = many_search_turns
    body = "가" * 80 + marker + "나" * 900
    get_store()._execute("UPDATE conversation_turns SET body = ? WHERE doc_id = ? AND seq >= 100", [body, first])
    client = _build_client()
    headers = {"Authorization": f"Bearer {_issue_bearer(tmp_path)}"}
    params = dict(q=marker, doc_id=first, limit=50)
    compact = client.get("/api/v1/search/documents/content", params=params, headers=headers).json()
    compact_chars = len(json.dumps(compact, ensure_ascii=False, separators=(",", ":")))
    assert compact["turn_total"] == 50
    assert all(len(i["snippet"]) == 152 and marker in i["snippet"] for i in compact["items"])
    assert compact_chars < 15000
    detailed = client.get("/api/v1/search/documents/content", params=dict(params, include_matches="true", hits_per_doc=999, context_lines=999), headers=headers).json()
    from flowgate.workspace.document.core.lookup import outline
    assert detailed["total"] == 70
    assert detailed["hits_per_doc"] == outline.HITS_PER_DOC_MAX
    assert detailed["context_lines"] == outline.CONTEXT_LINES_MAX
    assert detailed["items"][0]["matches"][0]["locator"]["unit"] == "turn"
    assert detailed["items"][0]["match_total"] == 1
    print(f"compact_50_chars={compact_chars}; detailed_50_chars={len(json.dumps(detailed, ensure_ascii=False, separators=(',', ':')))}")


@pytest.mark.parametrize("scope", [{}, {"group_id": _GROUP}, {"doc_id": "testprj.__ALL__.0351search.0003-R"}])
def test_other_search_defaults_still_equal_explicit_true(seed_data, tmp_path, scope):
    client = _build_client()
    headers = {"Authorization": f"Bearer {_issue_bearer(tmp_path)}"}
    params = dict(q="Unrelated" if "doc_id" in scope else _TURN_MARKER, **scope)
    url = "/api/v1/search/documents/content"
    default = client.get(url, params=params, headers=headers).json()
    explicit = client.get(url, params=dict(params, include_matches="true"), headers=headers).json()
    assert default == explicit
    assert default["items"] and all("matches" in item for item in default["items"])
    assert "hits_per_doc" in default and "turn_read" not in default


def test_compact_empty_filtered_and_nonchat_cursor(seed_data, tmp_path):
    client = _build_client()
    headers = {"Authorization": f"Bearer {_issue_bearer(tmp_path)}"}
    url = "/api/v1/search/documents/content"
    for extra in ({"q": "no-such-turn"}, {"q": _TURN_MARKER, "status": "closed"},
                  {"q": _TURN_MARKER, "type": "R"}):
        data = client.get(url, params=dict(doc_id="testprj.__ALL__.0351search.0001-CH", **extra), headers=headers).json()
        assert data["items"] == [] and data["total"] == 0 and data["turn_total"] == 0
    assert client.get(url, params=dict(q="Unrelated", doc_id="testprj.__ALL__.0351search.0003-R", cursor="bad"), headers=headers).status_code == 400


def test_turn_read_template_reads_exactly_one_turn(seed_data, tmp_path, monkeypatch):
    from flowgate.workspace.conversation.turns import query
    doc_id = "testprj.__ALL__.0351search.0001-CH"
    monkeypatch.setattr(query, "_readable_document", lambda _: {"doc_id": doc_id})
    monkeypatch.setattr(query, "_ensure_readable_rows", lambda _: None)
    monkeypatch.setattr(query, "resolve_actor", lambda _: {"participant_key": "user:u1", "speaker": "user"})
    monkeypatch.setattr(query.message_image_service, "for_range", lambda *_: {})
    result = query.list_turns(doc_id=doc_id, actor={"kind": "session"}, after_seq=1, through_seq=2, limit=1)
    assert [t["seq"] for t in result["turns"]] == [2]
    assert _TURN_MARKER in result["turns"][0]["body"]


def test_compact_search_guidance_matches_contract(seed_data, monkeypatch):
    from flowgate.ai.prompt import invoke_mention as ims
    from flowgate.interaction.help import content
    monkeypatch.setattr(ims.conversation_turns, "current_head_seq", lambda _: 0)
    text = ims.build_conversation_mention(
        doc_id="testprj.__ALL__.0351search.0001-CH", project="testprj",
        module="__ALL__", group_name=_GROUP, raw_token="test-placeholder",
        token_id="test-placeholder", api_base_url="http://example.test/api/v1")
    assert "Search results carry only seq, speaker, display_name, created_at and a short snippet" in text
    assert "turns?after_seq=<seq-1>&through_seq=<seq>&limit=1" in text
    assert text.index("Search within this conversation:") < text.index("Search results carry only")
    help_search = content._content_document_access({"base_url": "/flowgate/api/v1", "locale": "en", "project": "testprj"})["partial"]["content_search"]
    assert "defaults to false" in help_search["parameters"]["include_matches"]
    assert "Non-conversation" in help_search["parameters"]["cursor"]
    assert "max_seq" in help_search["response"]["total"]
    assert "through_seq=<seq>&limit=1" in help_search["response"]["turn_read"]
    assert "include_matches=true" in help_search["url"]


@pytest.mark.parametrize("state", ["failed", "pending", "in_progress", None])
@pytest.mark.parametrize("include_matches", [None, "false", "true"])
def test_unmigrated_scoped_search_preserves_file_title_and_id(seed_data, tmp_path, state, include_matches):
    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.conversation.repository import conversation_turns
    store = get_store()
    doc_id = "testprj.__ALL__.0351search.0002-CH"
    if state is None:
        store._execute("DELETE FROM conversation_docs WHERE doc_id = ?", [doc_id])
    else:
        store._execute("UPDATE conversation_docs SET migration_state = ? WHERE doc_id = ?", [state, doc_id])
    client = _build_client()
    headers = {"Authorization": f"Bearer {_issue_bearer(tmp_path)}"}
    try:
        title = store._fetch_one("SELECT title FROM documents WHERE doc_id = ?", [doc_id])["title"]
        for query, matched_in in ((_FAILED_FILE_MARKER, "body"), (title, "title"), (doc_id, "doc_id")):
            params = dict(q=query, doc_id=doc_id)
            if include_matches is not None:
                params["include_matches"] = include_matches
            response = client.get("/api/v1/search/documents/content", params=params, headers=headers)
            assert response.status_code == 200
            data = response.json()
            assert data["total"] == 1 and data["turn_total"] == 0
            assert data["next_cursor"] is None and "turn_read" not in data
            assert len(data["items"]) == 1
            item = data["items"][0]
            assert item["doc_id"] == doc_id and item["matched_in"] == matched_in
            assert item["group_title"] == "Search Group"
            assert ("matches" in item) == (include_matches != "false")
            if include_matches != "false":
                if matched_in == "body":
                    assert item["matches"] and item["match_total"] >= 1
                else:
                    # Title/id hits have no body location in the existing contract.
                    assert item["matches"] == [] and item["match_total"] == 0
    finally:
        conversation_turns.ensure_migration_row(doc_id)
        store._execute("UPDATE conversation_docs SET migration_state = 'failed' WHERE doc_id = ?", [doc_id])
