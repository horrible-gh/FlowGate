"""Document-query endpoint tests (the earlier change, the plan scenarios 1–20).

Exercise /outline, /section, /meta, /relations, search match positions, and save-response
change summaries through real HTTP. Read and write actual temporary document files:
coordinate calculations depend on file reading and cannot be proved with simulated bodies.

Frontmatter is essential: _NR_BODY has eight frontmatter lines and its search term is
at file line 18, body line 10. Omitting the body-to-file conversion
incorrectly returns 10, a bug that documents without frontmatter cannot expose.
"""
from __future__ import annotations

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

PROJECT = "testprj"
MODULE = "__ALL__"
GROUP = "testprj-__ALL__-0370"
DOC_R = "testprj-__ALL__-0370-R0001"
DOC_NR = "testprj-__ALL__-0370-NR0003"
DOC_T = "testprj-__ALL__-0370-T0004"
DOC_PLAIN = "testprj-__ALL__-0370-N0002"

MARKER = "zqmarkerunique"

# Eight frontmatter lines plus body; the annotated line numbers define expectations.
_NR_BODY = (
    "---\n"                       # 1
    "project: testprj\n"          # 2
    "module: __ALL__\n"           # 3
    "group: 0370\n"               # 4
    "type: NR\n"                  # 5
    "doc_number: 0003-NR\n"       # 6
    "title: 조사 보고서\n"          # 7
    "---\n"                       # 8
    "\n"                          # 9   ← body_line_start
    "## 1. 조사 범위\n"             # 10  s1
    "\n"                          # 11
    "첫 구간 본문입니다.\n"          # 12
    "\n"                          # 13
    "## 2. 액션바 구조 분석\n"       # 14  s2
    "\n"                          # 15
    "### 2.1 현재 구성\n"           # 16  s3
    "\n"                          # 17
    f"여기에 {MARKER} 가 있다.\n"    # 18: search term, at body line 10
    "\n"                          # 19
    "### 2.2 다른 모드\n"           # 20  s4
    "\n"                          # 21
    "두 번째 하위 본문.\n"           # 22
    "\n"                          # 23
    "## 3. 결론\n"                 # 24  s5
    "\n"                          # 25
    "마지막 줄.\n"                  # 26
)

# Prose without headings: an empty outline must still return 200 (scenario 2).
_PLAIN_BODY = "짧은 산문 한 줄.\n또 한 줄 있다.\n"

# Two headings with identical names (scenario 5).
_T_BODY = (
    "## 변경 파일\n"      # 1  s1
    "\n"                 # 2
    "- a.py\n"           # 3
    "\n"                 # 4
    "## 부록\n"           # 5  s2
    "\n"                 # 6
    "### 변경 파일\n"     # 7  s3
    "\n"                 # 8
    "- b.py\n"           # 9
)


# ── harness (test_content_search_0123 / test_inbox_edit_filepath_repoint_0301) ──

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
        try:
            yield _MockTxn(self._conn)
        except BaseException:
            self._conn.rollback()
            raise
        self._conn.commit()

    def close(self):
        self._conn.close()


class _MockTxn:
    def __init__(self, conn):
        self._conn = conn
        self._last_cursor = None

    def execute(self, sql: str, params=None):
        self._last_cursor = self._conn.execute(sql, params or [])
        return self._last_cursor  # L#1/L#2: actual CAS count, inside the real transaction.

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
def storage_root(tmp_path_factory):
    prev = os.environ.get("FLOWGATE_STORAGE_DIR")
    root = str(tmp_path_factory.mktemp("fg_doc_query_0370"))
    os.environ["FLOWGATE_STORAGE_DIR"] = root
    yield Path(root)
    if prev is None:
        os.environ.pop("FLOWGATE_STORAGE_DIR", None)
    else:
        os.environ["FLOWGATE_STORAGE_DIR"] = prev


@pytest.fixture(scope="module")
def tmp_db(tmp_path_factory):
    db_path = str(tmp_path_factory.mktemp("query-db") / "query.db")
    mock_db = _MockDB(db_path)
    for sql_file in sorted(_SCHEMA_DIR.glob("*.sql")):
        try:
            mock_db._conn.executescript(sql_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — some migrations re-add existing objects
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
            # Read registered SQL through the real store path, falling back to files without _sq.
            # /meta and /relations include registered-SQL values such as answer counts and review history.
            return conn_mod.FlowGateStore._sql(self, key)

    conn_mod.STORE = _PatchedStore()
    yield
    conn_mod.STORE = original_store


def _write_doc_file(storage_root: Path, rel_path: str, body: str) -> None:
    target = storage_root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")


@pytest.fixture(scope="module")
def document_write_gate():
    """Register the real startup gate in this isolated app, then restore it."""
    from flowgate.flow.card.document_edit.rules import write_gate
    from flowgate.flow.graph.ports import card_document_ports

    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(card_document_ports._handlers,
                   card_document_ports.DOCUMENT_WRITE_GATE, write_gate.dispatch)
        yield


@pytest.fixture(scope="module", autouse=True)
def seed_data(tmp_db, storage_root, patch_store, document_write_gate):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.workspace.project.repository import projects
    from flowgate.account.identity.repository import users
    from flowgate.infra.db.connection import get_store, now_iso
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    content_search_service.reset_cache()
    projects.create({"project_id": PROJECT, "project_name": "Test Project"})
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
    for perm in ("document.create", "document.read", "document.update"):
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
        ["usr_test_001", PROJECT, "role_worker", now],
    )
    db_groups.create({
        "group_id": GROUP, "project_id": PROJECT, "module": MODULE,
        "title": "문서 조회 도구",
    })

    def _doc(doc_id, type_code, seq, title, rel, body, **extra):
        _write_doc_file(storage_root, rel, body)
        payload = {
            "doc_id": doc_id, "project_id": PROJECT, "type_code": type_code,
            "seq": seq, "title": title, "group_id": GROUP, "module": MODULE,
            "owner_id": "usr_test_001", "status": "open", "file_path": rel,
            "revision_no": 0,
        }
        payload.update(extra)
        db_docs.create(payload)

    _doc(DOC_R, "R", 1, "문서 조회 도구", "documents/testprj/main/0370/0001-R_doc.md",
         "필요한 부분만 가져올 수 있도록 도구를 만든다.\n")
    _doc(DOC_PLAIN, "N", 2, "산문만 있는 문서",
         "documents/testprj/main/0370/0002-N_doc.md", _PLAIN_BODY)
    _doc(DOC_NR, "NR", 3, "조사 보고서", "documents/testprj/main/0370/0003-NR_doc.md",
         _NR_BODY, triggered_by=DOC_R)
    _doc(DOC_T, "T", 4, f"작업지시 {MARKER} 제목에만",
         "documents/testprj/main/0370/0004-T_doc.md", _T_BODY, target_id=DOC_NR)
    yield


def _client():
    from flowgate.workspace.document.core.v1_routes import router as doc_router
    from flowgate.workspace.project.listing.routes import router as list_router

    app = FastAPI()
    app.include_router(doc_router)
    app.include_router(list_router)
    return TestClient(app)


def _bearer(tmp_path) -> str:
    from flowgate.account.identity.tokens import service as token_service

    issued = token_service.issue(
        project=PROJECT, group_id=GROUP, action_scope="new",
        doc_ref=None, issued_to="usr_test_001",
    )
    return issued["raw_token"]


def _get(path, raw, client=None):
    client = client or _client()
    return client.get(path, headers={"Authorization": f"Bearer {raw}"})


# ── Scenarios 1–2: outline lookup ──

def test_outline_lists_sections_without_any_body_text(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_NR}/outline", _bearer(tmp_path))
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["document_lines"] == 26
    assert data["body_line_start"] == 9, "머리말 8줄 뒤가 본문 시작이다"
    assert data["section_total"] == 5
    assert data["truncated"] is False
    assert data["content_sha256"] and len(data["content_sha256"]) == 64
    assert [(i["section_id"], i["line_start"], i["line_end"]) for i in data["items"]] == [
        ("s1", 10, 13), ("s2", 14, 23), ("s3", 16, 19), ("s4", 20, 23), ("s5", 24, 26),
    ]
    assert data["items"][2]["heading_path"] == ["2. 액션바 구조 분석", "2.1 현재 구성"]
    assert data["items"][1]["has_children"] is True
    assert data["items"][0]["has_children"] is False
    # Returning body text in the outline would defeat bounded document retrieval.
    assert MARKER not in resp.text


def test_outline_max_level_filters_items_but_not_section_ids(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_NR}/outline?max_level=2", _bearer(tmp_path))
    data = resp.json()
    assert [i["section_id"] for i in data["items"]] == ["s1", "s2", "s5"]
    assert data["section_total"] == 5, "거르기 전 전체 개수를 그대로 말한다"
    assert data["max_level"] == 2


def test_outline_of_a_document_without_headings_is_200_not_404(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_PLAIN}/outline", _bearer(tmp_path))
    assert resp.status_code == 200, "목차가 비었다고 404 를 주면 문서가 없는 줄 안다"
    data = resp.json()
    assert data["items"] == [] and data["section_total"] == 0
    assert data["document_lines"] == 2 and data["body_line_start"] == 1


# ── Scenarios 3–8: section reads ──

def test_section_by_name_returns_the_heading_line_and_its_body(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_NR}/section?section=2.1 현재 구성", _bearer(tmp_path))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["resolved_by"] == "section" and data["ambiguous"] is False
    loc = data["locator"]
    assert (loc["line_start"], loc["line_end"]) == (16, 19)
    assert loc["section_id"] == "s3" and loc["level"] == 3
    assert loc["ref"] == f"{DOC_NR}@r0#L16-19"
    assert data["heading"] == "### 2.1 현재 구성"
    assert data["text"].startswith("### 2.1 현재 구성"), "제목 줄 자신도 포함한다"
    assert MARKER in data["text"]
    # An AI token reads the answer without its empty fields -- no continuation
    # means no ``next_locator`` key (the console-user shape keeps the null, see the test below).
    assert data["lines"] == 4 and data["truncated"] is False and "next_locator" not in data


def test_section_by_name_id_lines_and_chars_all_agree(tmp_path):
    """Name, line, and character lookup return the same locator (scenarios 3–4)."""
    raw = _bearer(tmp_path)
    client = _client()
    by_name = _get(f"/api/v1/document/{DOC_NR}/section?section=2.1 현재 구성", raw, client).json()
    loc = by_name["locator"]
    by_id = _get(f"/api/v1/document/{DOC_NR}/section?section_id=s3", raw, client).json()
    by_lines = _get(f"/api/v1/document/{DOC_NR}/section?lines=16-19", raw, client).json()
    by_chars = _get(
        f"/api/v1/document/{DOC_NR}/section?chars={loc['char_start']}-{loc['char_end']}",
        raw, client,
    ).json()

    for other, expected_by in ((by_id, "section_id"), (by_lines, "lines"), (by_chars, "chars")):
        assert other["resolved_by"] == expected_by
        assert other["locator"] == loc, "resolved_by 만 다르고 로케이터는 같아야 한다"
        assert other["text"] == by_name["text"]


def test_section_include_children_false_returns_only_its_own_body(tmp_path):
    raw = _bearer(tmp_path)
    client = _client()
    whole = _get(f"/api/v1/document/{DOC_NR}/section?section_id=s2", raw, client).json()
    own = _get(
        f"/api/v1/document/{DOC_NR}/section?section_id=s2&include_children=false", raw, client
    ).json()
    assert whole["locator"]["line_end"] == 23
    assert own["locator"]["line_end"] == 15
    assert own["include_children"] is False


def test_section_truncation_resumes_exactly_where_it_stopped(tmp_path):
    """Never truncate within a line; following next_locator reconstructs the original."""
    raw = _bearer(tmp_path)
    client = _client()
    head = _get(
        f"/api/v1/document/{DOC_NR}/section?section_id=s2&max_chars=30", raw, client
    ).json()
    assert head["truncated"] is True
    assert head["text"].endswith("\n"), "줄 가운데를 자르지 않는다"
    nxt = head["next_locator"]
    assert nxt is not None and nxt["line_start"] == head["locator"]["line_end"] + 1
    assert nxt["char_start"] == head["locator"]["char_end"]

    tail = _get(
        f"/api/v1/document/{DOC_NR}/section?chars={nxt['char_start']}-{nxt['char_end']}"
        f"&max_chars=100000", raw, client,
    ).json()
    whole = _get(f"/api/v1/document/{DOC_NR}/section?section_id=s2", raw, client).json()
    assert head["text"] + tail["text"] == whole["text"]


def test_section_reads_the_first_of_two_same_named_headings_and_says_so(tmp_path):
    """Ambiguity must not stall unattended work (scenario 5)."""
    resp = _get(f"/api/v1/document/{DOC_T}/section?section=변경 파일", _bearer(tmp_path))
    assert resp.status_code == 200
    data = resp.json()
    assert data["ambiguous"] is True
    assert data["locator"]["section_id"] == "s1"
    assert [c["section_id"] for c in data["candidates"]] == ["s1", "s3"]
    assert data["candidates"][1]["heading_path"] == ["부록", "변경 파일"]


def test_section_accepts_the_english_alias(tmp_path):
    """Load the `변경 파일` / `Changed Files` alias from existing parser constants."""
    resp = _get(f"/api/v1/document/{DOC_T}/section?section=Changed Files", _bearer(tmp_path))
    assert resp.status_code == 200
    assert resp.json()["locator"]["section_id"] == "s1"


def test_section_not_found_returns_404_with_candidates(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_NR}/section?section=검증 결과", _bearer(tmp_path))
    assert resp.status_code == 404
    data = resp.json()
    assert data["ok"] is False and data["section_total"] == 5
    assert data["error_message"].startswith("section not found")
    assert data["candidates"], "빈 404 를 주면 작업자가 목차를 다시 부른다"


def test_two_locators_at_once_is_422(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_NR}/section?section_id=s3&lines=16-19", _bearer(tmp_path))
    assert resp.status_code == 422
    assert resp.json()["error_message"] == (
        "specify exactly one of section, section_id, lines, chars"
    )


def test_no_locator_at_all_is_also_422(tmp_path):
    assert _get(f"/api/v1/document/{DOC_NR}/section", _bearer(tmp_path)).status_code == 422


def test_line_start_out_of_range_is_422_but_end_overflow_clamps(tmp_path):
    raw = _bearer(tmp_path)
    client = _client()
    bad = _get(f"/api/v1/document/{DOC_NR}/section?lines=400-450", raw, client)
    assert bad.status_code == 422
    assert bad.json()["document_lines"] == 26

    ok = _get(f"/api/v1/document/{DOC_NR}/section?lines=24-450", raw, client)
    assert ok.status_code == 200 and ok.json()["locator"]["line_end"] == 26


def test_stale_revision_is_409_and_wins_over_a_missing_section(tmp_path):
    """Pin the earlier implementation ordering: case 6  precedes case 8.

    Report revision changes first, or workers may assume a heading was deleted
    and search elsewhere instead of refreshing the outline.
    """
    raw = _bearer(tmp_path)
    resp = _get(
        f"/api/v1/document/{DOC_NR}/section?section_id=s99&revision_no=7", raw
    )
    assert resp.status_code == 409
    data = resp.json()
    assert data["requested_revision_no"] == 7 and data["current_revision_no"] == 0
    assert data["content_sha256"], "어느 판을 읽었는지 지문으로 알려 준다"


def test_matching_revision_passes_through(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_NR}/section?section_id=s1&revision_no=0", _bearer(tmp_path))
    assert resp.status_code == 200


def test_missing_document_and_missing_token(tmp_path):
    raw = _bearer(tmp_path)
    gone = _get(f"/api/v1/document/testprj-__ALL__-0370-XX9999/outline", raw)
    assert gone.status_code == 404
    assert _client().get(f"/api/v1/document/{DOC_NR}/outline").status_code == 401


# ── Scenario 12: metadata without the body ──

def test_meta_omits_the_content_key_entirely(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_NR}/meta", _bearer(tmp_path))
    assert resp.status_code == 200
    data = resp.json()
    assert "content" not in data, "null 로 두면 '본문이 빈 문서' 와 구별이 안 된다"
    assert MARKER not in resp.text
    body = data["body"]
    assert body["present"] is True
    assert (body["chars"], body["lines"], body["body_line_start"]) == (len(_NR_BODY), 26, 9)
    assert body["section_total"] == 5
    assert body["outline_url"].endswith(f"/document/{DOC_NR}/outline")
    assert data["answers_count"] == 0
    # Preserve existing lookup field names and values.
    assert data["type"] == "NR" and data["title"] == "조사 보고서"
    assert data["triggered_by"] == DOC_R and data["stored_path"]


def test_meta_of_an_unreadable_body_is_still_200(tmp_path):
    from flowgate.workspace.document.repository import documents as db_docs

    doc_id = "testprj-__ALL__-0370-N9999"
    db_docs.create({
        "doc_id": doc_id, "project_id": PROJECT, "type_code": "N", "seq": 9999,
        "title": "파일이 없는 문서", "group_id": GROUP, "module": MODULE,
        "owner_id": "usr_test_001", "status": "open", "file_path": "", "revision_no": 0,
    })
    resp = _get(f"/api/v1/document/{doc_id}/meta", _bearer(tmp_path))
    assert resp.status_code == 200
    # For an AI token the null fingerprint and outline url are left out.
    assert resp.json()["body"] == {
        "state": "file_path_missing", "present": False, "chars": 0, "lines": 0, "body_line_start": 1,
        "section_total": 0,
    }


def _console_user(monkeypatch):
    from flowgate.workspace.document.core import v1_routes as document_routes

    monkeypatch.setattr(
        document_routes, "verify_bearer", lambda request: {"_is_user_jwt": True, "issued_to": "usr_test_001"}
    )


def test_a_console_user_keeps_every_field_of_meta_and_section(tmp_path, monkeypatch):
    """Only an AI token is slimmed; a person's answer is byte for byte what it was."""
    worker = _bearer(tmp_path)
    ai_meta = _get(f"/api/v1/document/{DOC_NR}/meta", worker)
    ai_section = _get(f"/api/v1/document/{DOC_NR}/section?section=2.1 현재 구성", worker)
    _console_user(monkeypatch)
    human_meta = _get(f"/api/v1/document/{DOC_NR}/meta", "console")
    human_section = _get(f"/api/v1/document/{DOC_NR}/section?section=2.1 현재 구성", "console")

    meta = human_meta.json()
    for key in ("ai_review", "ai_review_history", "test_run", "test_run_history", "rejection_history"):
        assert key in meta, key
    assert meta["ai_review"] is None and meta["rejection_history"] == []
    section = human_section.json()
    assert section["next_locator"] is None and section["candidates"] == []

    # The AI answer is the same answer with the empty fields taken away -- nothing else differs.
    from flowgate.ai.invoke import response_slim as ai_response_slim

    assert ai_meta.json() == ai_response_slim.drop_empty(meta)
    assert ai_section.json() == ai_response_slim.drop_empty(
        section, keep=ai_response_slim.SECTION_KEEP, whole=ai_response_slim.SECTION_WHOLE)
    assert set(ai_meta.json()) < set(meta) and set(ai_section.json()) < set(section)
    assert len(ai_meta.text) < len(human_meta.text)
    print(f"SIZE|meta:ai_vs_console|{len(ai_meta.text)}|{len(human_meta.text)}")
    print(f"SIZE|section:ai_vs_console|{len(ai_section.text)}|{len(human_section.text)}")


def test_outline_keeps_an_empty_items_list_for_an_ai_token(tmp_path):
    """A document without headings is 200 with ``items: []`` -- the empty list is the answer."""
    data = _get(f"/api/v1/document/{DOC_PLAIN}/outline", _bearer(tmp_path)).json()
    assert data["items"] == []
    assert data["section_total"] == 0 and data["truncated"] is False


def test_outline_of_an_unreadable_body_is_404(tmp_path):
    resp = _get("/api/v1/document/testprj-__ALL__-0370-N9999/outline", _bearer(tmp_path))
    assert resp.status_code == 404


# ── Scenario 13: relationships ──

def test_relations_walks_the_group_and_the_pointers(tmp_path):
    resp = _get(f"/api/v1/document/{DOC_NR}/relations", _bearer(tmp_path))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    group = data["group"]
    assert group["group_id"] == GROUP and group["title"] == "문서 조회 도구"
    assert group["seq"] == 3
    assert group["prev_doc"]["doc_id"] == DOC_PLAIN
    assert group["next_doc"]["doc_id"] == DOC_T
    assert data["triggered_by"]["doc_id"] == DOC_R
    assert data["triggered_by"]["type"] == "R"
    assert data["target"] is None
    assert [r["doc_id"] for r in data["referenced_by"]] == [DOC_T], (
        "referenced_by 는 거꾸로 이 문서를 가리키는 문서다"
    )
    assert data["superseded_by"] is None
    assert data["revisions"] == []
    assert data["answers_count"] == 0
    assert data["workflow"]["decided"] is False, "워크플로 결정이 없으면 전부 null 한 벌"


def test_relations_workflow_maps_the_slot_and_its_neighbours(monkeypatch):
    """Workflow-slot mapping operates on item lists, not SQL; test that calculation separately."""
    from flowgate.workspace.document.core import v1_routes as document_routes
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

    items = [
        {"item_seq": 1, "type": "N", "label": "조사지시", "status": "done",
         "doc_class": "R", "result_doc_id": "g.0002-N"},
        {"item_seq": 2, "type": "NR", "label": "조사레포트", "status": "done",
         "doc_class": "R", "result_doc_id": DOC_NR},
        {"item_seq": 3, "type": "T", "label": "작업지시", "status": "done",
         "doc_class": "R", "result_doc_id": "g.0004-T"},
    ]
    monkeypatch.setattr(db_wfseq, "get_sequence_for_member_doc",
                        lambda doc_id: {"id": 1, "doc_id": DOC_R})
    monkeypatch.setattr(db_wfseq, "get_sequence_items", lambda seq_id: items)

    wf = document_routes._relations_workflow(DOC_NR)
    assert wf["decided"] is True and wf["root_doc_id"] == DOC_R
    assert (wf["item_seq"], wf["type"], wf["label"]) == (2, "NR", "조사레포트")
    assert wf["prev_item"]["result_doc_id"] == "g.0002-N"
    assert wf["next_item"]["item_seq"] == 3


# ── Scenarios 9–11: match positions and context ──

def test_search_match_locator_is_in_file_coordinates_not_body_coordinates(tmp_path):
    """Frontmatter exposes this bug: body line 10 is file line 18."""
    resp = _get(
        f"/api/v1/search/documents/content?q={MARKER}&project={PROJECT}&context_lines=2",
        _bearer(tmp_path),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["context_lines"] == 2 and data["hits_per_doc"] == 3
    hit = next(i for i in data["items"] if i["doc_id"] == DOC_NR)
    assert hit["matched_in"] == "body" and hit["match_total"] == 1
    match = hit["matches"][0]
    loc = match["locator"]
    assert loc["line_start"] == 18, (
        "본문 기준 10 을 답하면 좌표 변환을 빠뜨린 것이다"
    )
    assert loc["unit"] == "line" and loc["ref"] == f"{DOC_NR}@r0#L18-18"
    assert loc["section_id"] == "s3", "매치가 어느 구간 안인지도 같이 알려 준다"
    assert loc["heading_path"] == ["2. 액션바 구조 분석", "2.1 현재 구성"]
    # Character offsets must point to the actual match in the source file.
    assert _NR_BODY[match["match_char_start"]: match["match_char_end"]] == MARKER
    assert match["text"] == f"여기에 {MARKER} 가 있다."
    assert match["before"] == ["### 2.1 현재 구성", ""], "앞 두 줄을 원문 그대로, 순서대로"
    assert match["after"] == ["", "### 2.2 다른 모드"]


def test_search_context_lines_zero_empties_the_neighbours(tmp_path):
    resp = _get(
        f"/api/v1/search/documents/content?q={MARKER}&project={PROJECT}&context_lines=0",
        _bearer(tmp_path),
    )
    hit = next(i for i in resp.json()["items"] if i["doc_id"] == DOC_NR)
    match = hit["matches"][0]
    assert match["before"] == [] and match["after"] == []
    assert match["text"], "맞은 줄 자신은 그대로 있다"


def test_search_does_not_invent_a_place_for_a_title_only_match(tmp_path):
    """A non-body match must not invent a first-line location (scenario 10)."""
    resp = _get(
        f"/api/v1/search/documents/content?q={MARKER}&project={PROJECT}", _bearer(tmp_path)
    )
    hit = next(i for i in resp.json()["items"] if i["doc_id"] == DOC_T)
    assert hit["matched_in"] == "title"
    assert hit["matches"] == [] and hit["match_total"] == 0


def test_search_without_matches_is_byte_identical_to_the_old_response(tmp_path):
    """include_matches=false omits both keys, preserving compatibility with the current UI."""
    raw = _bearer(tmp_path)
    client = _client()
    off = _get(
        f"/api/v1/search/documents/content?q={MARKER}&project={PROJECT}&include_matches=false",
        raw, client,
    ).json()
    on = _get(
        f"/api/v1/search/documents/content?q={MARKER}&project={PROJECT}", raw, client
    ).json()
    for item in off["items"]:
        assert "matches" not in item and "match_total" not in item
    stripped = [
        {k: v for k, v in i.items() if k not in ("matches", "match_total")}
        for i in on["items"]
    ]
    assert stripped == off["items"], "기존 키는 뜻도 값도 그대로다"
    assert (off["total"], off["scope"], off["turn_total"]) == (
        on["total"], on["scope"], on["turn_total"]
    )


def test_search_hits_per_doc_caps_the_returned_places(tmp_path, storage_root):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.workspace.document.core.lookup import content_search as content_search_service

    doc_id = "testprj-__ALL__-0370-N0008"
    rel = "documents/testprj/main/0370/0008-N_doc.md"
    needle = "repeatedneedle"
    _write_doc_file(storage_root, rel, "".join(f"{needle} 줄 {i}\n" for i in range(6)))
    db_docs.create({
        "doc_id": doc_id, "project_id": PROJECT, "type_code": "N", "seq": 8,
        "title": "반복 문서", "group_id": GROUP, "module": MODULE,
        "owner_id": "usr_test_001", "status": "open", "file_path": rel, "revision_no": 0,
    })
    content_search_service.reset_cache()

    resp = _get(
        f"/api/v1/search/documents/content?q={needle}&project={PROJECT}&hits_per_doc=2",
        _bearer(tmp_path),
    )
    data = resp.json()
    assert data["hits_per_doc"] == 2
    hit = next(i for i in data["items"] if i["doc_id"] == doc_id)
    assert hit["match_total"] == 6, "match_total 은 문서 안에서 찾은 전체 개수다"
    assert len(hit["matches"]) == 2, "matches 는 그중 hits_per_doc 개까지"
    assert [m["locator"]["line_start"] for m in hit["matches"]] == [1, 2]


def test_search_out_of_range_knobs_are_clamped_and_echoed_honestly(tmp_path):
    resp = _get(
        f"/api/v1/search/documents/content?q={MARKER}&project={PROJECT}"
        f"&context_lines=99&hits_per_doc=99", _bearer(tmp_path),
    )
    data = resp.json()
    assert data["context_lines"] == 10 and data["hits_per_doc"] == 10, (
        "서버가 지키지도 않은 숫자를 되울리면 안 된다"
    )


# ── Scenarios 14–16: post-save change summaries ──

def test_inbox_edit_response_carries_the_change_summary(tmp_path, storage_root):
    """Perform a real inbox edit and verify its response includes a summary.

    Replace only token verification/consumption at the module boundary, as in 0301:
    this test measures the Step 10 response, not the token table.
    """
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.infra.storage import paths as storage_paths

    doc_id = "testprj-__ALL__-0370-TR0005"
    rel = "documents/testprj/main/0370/0005-TR_doc.md"
    before_body = "## 1. 개요\n\n옛 줄\n\n## 2. 사라질 것\n\n가\n"
    _write_doc_file(storage_root, rel, before_body)
    db_docs.create({
        "doc_id": doc_id, "project_id": PROJECT, "type_code": "TR", "seq": 5,
        "title": "작업 레포트", "group_id": GROUP, "module": MODULE,
        "owner_id": "usr_test_001", "status": "open", "file_path": rel, "revision_no": 0,
    })

    scratch = tmp_path / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    token_rec = {
        "token_id": "tok_test_0370", "project": PROJECT, "action_scope": "edit",
        "doc_ref": doc_id, "issued_to": "usr_test_001", "scratch_dir": str(scratch),
    }
    after_body = "## 1. 개요\n\n새 줄\n한 줄 더\n\n## 3. 새로 생길 것\n\n나\n"

    with patch("flowgate.account.identity.rbac.permission.has_permission", return_value=True), \
            patch.object(token_service, "verify", return_value=token_rec), \
            patch.object(token_service, "consume", return_value=True), \
            patch.object(git_service, "worktree_untracked_summary", return_value={
                "total_count": 3, "excluded_artifact_count": 2,
                "staged_new_file_count": 1,
            }):
        app = FastAPI()
        app.include_router(inbox_routes.router)
        resp = TestClient(app).post(
            "/api/v1/inbox",
            json={
                "project": PROJECT, "module": MODULE, "group": "0370",
                "action": "edit", "doc_id": doc_id, "edit_reason": "worker_self",
                "commit_message": "test(inbox): verify TR edit change summary",
                "content": after_body,
            },
            headers={"Authorization": "Bearer dummy-token"},
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    # Existing fields retain their values; change_summary is added alongside them.
    assert data["ok"] is True and data["revision_no"] == 1
    assert data["worktree_untracked"] == {
        "total_count": 3, "excluded_artifact_count": 2,
        "staged_new_file_count": 1,
    }
    summary = data["change_summary"]
    assert summary["changed"] is True
    assert summary["before"]["revision_no"] == 0 and summary["after"]["revision_no"] == 1
    assert summary["before"]["lines"] == 7 and summary["after"]["lines"] == 8
    # Four of seven old lines remain: three removed, four of eight new lines added.
    assert summary["lines_added"] == 4 and summary["lines_removed"] == 3
    assert [s["heading_path"] for s in summary["sections_added"]] == [["3. 새로 생길 것"]]
    assert [s["heading_path"] for s in summary["sections_removed"]] == [["2. 사라질 것"]]
    assert [s["heading_path"] for s in summary["sections_changed"]] == [["1. 개요"]]
    changed = summary["sections_changed"][0]
    assert (changed["lines_added"], changed["lines_removed"]) == (2, 1), (
        "구간 안에서만 다시 견주므로 문서 전체 숫자와 다르다"
    )
    assert summary["truncated"] is False
    # Summary is response-only: no new table or column.
    assert "change_summary" not in (db_docs.get_by_id(doc_id) or {})


def test_inbox_edit_summary_failure_does_not_fail_the_save(tmp_path, storage_root):
    """Summary failure must not undo save success or cause workers to submit twice."""
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.workspace.document.core.lookup import change_summary as change_summary_service
    from flowgate.account.identity.tokens import service as token_service

    doc_id = "testprj-__ALL__-0370-TR0006"
    rel = "documents/testprj/main/0370/0006-TR_doc.md"
    _write_doc_file(storage_root, rel, "## A\n\n가\n")
    db_docs.create({
        "doc_id": doc_id, "project_id": PROJECT, "type_code": "TR", "seq": 6,
        "title": "작업 레포트 2", "group_id": GROUP, "module": MODULE,
        "owner_id": "usr_test_001", "status": "open", "file_path": rel, "revision_no": 0,
    })
    scratch = tmp_path / "scratch2"
    scratch.mkdir(parents=True, exist_ok=True)
    token_rec = {
        "token_id": "tok_test_0370b", "project": PROJECT, "action_scope": "edit",
        "doc_ref": doc_id, "issued_to": "usr_test_001", "scratch_dir": str(scratch),
    }

    def _boom(**kwargs):
        raise RuntimeError("summary exploded")

    with patch("flowgate.account.identity.rbac.permission.has_permission", return_value=True), \
            patch.object(token_service, "verify", return_value=token_rec), \
            patch.object(token_service, "consume", return_value=True), \
            patch.object(change_summary_service, "build_text", _boom):
        app = FastAPI()
        app.include_router(inbox_routes.router)
        resp = TestClient(app).post(
            "/api/v1/inbox",
            json={
                "project": PROJECT, "module": MODULE, "group": "0370",
                "action": "edit", "doc_id": doc_id, "edit_reason": "worker_self",
                "commit_message": "test(inbox): verify TR edit change summary",
                "content": "## A\n\n나\n",
            },
            headers={"Authorization": "Bearer dummy-token"},
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["revision_no"] == 1, "저장은 성공한다"
    assert data["change_summary"] == {"changed": None, "error": "summary unavailable"}


def test_inbox_new_tr_response_carries_worktree_untracked(tmp_path):
    """action=new has its own response block; prove the positive TR contract there."""
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.account.identity.tokens import service as token_service

    scratch = tmp_path / "scratch_new_tr"
    scratch.mkdir(parents=True, exist_ok=True)
    token_rec = {
        "token_id": "tok_test_0370_new_tr", "project": PROJECT, "action_scope": "new",
        "doc_ref": DOC_R, "issued_to": "usr_test_001", "scratch_dir": str(scratch),
    }
    content = "## 작업 결과\n\n신규 TR 응답 검증.\n\n## 변경 파일\n\n없음\n\n## 단계별 확인\n\n없음\n"
    expected = {
        "total_count": 5, "excluded_artifact_count": 3,
        "staged_new_file_count": 2,
    }

    with patch("flowgate.account.identity.rbac.permission.has_permission", return_value=True), \
            patch.object(token_service, "verify", return_value=token_rec), \
            patch.object(token_service, "consume", return_value=None), \
            patch.object(git_service, "worktree_untracked_summary", return_value=expected):
        app = FastAPI()
        app.include_router(inbox_routes.router)
        resp = TestClient(app).post(
            "/api/v1/inbox",
            json={
                "project": PROJECT, "module": MODULE, "group_name": GROUP,
                "prev_doc_id": DOC_R, "action": "new", "doc_type": "TR",
                "title": "0370 신규 TR 미추적 요약 확인", "content": content,
                "commit_message": "test(inbox): verify TR untracked summary",
            },
            headers={"Authorization": "Bearer dummy-token"},
        )

    assert resp.status_code == 201, resp.text
    assert resp.json()["worktree_untracked"] == expected

def test_inbox_new_response_carries_the_change_summary(tmp_path, storage_root):
    """Perform a real inbox creation and verify its summary (scenario 15).

    With no prior revision, before is null and the entire document is added.
    Line numbers refer to the saved file and must match outline calculations.
    Counting the submitted body happens to agree here because it lacks frontmatter;
    this test pins the shared calculation path rather than relying on that coincidence.
    """
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.account.identity.tokens import service as token_service

    scratch = tmp_path / "scratch_new"
    scratch.mkdir(parents=True, exist_ok=True)
    token_rec = {
        "token_id": "tok_test_0370_new", "project": PROJECT, "action_scope": "new",
        "doc_ref": DOC_R, "issued_to": "usr_test_001", "scratch_dir": str(scratch),
    }
    content = "## 1. 새 구간\n\n0370 4세트 변경 요약 신규 등록 확인용 본문.\n\n## 2. 둘째 구간\n\n둘째 줄.\n"

    with patch("flowgate.account.identity.rbac.permission.has_permission", return_value=True), \
            patch.object(token_service, "verify", return_value=token_rec), \
            patch.object(token_service, "consume", return_value=None):
        app = FastAPI()
        app.include_router(inbox_routes.router)
        resp = TestClient(app).post(
            "/api/v1/inbox",
            json={
                "project": PROJECT, "module": MODULE, "group_name": GROUP,
                "prev_doc_id": DOC_R, "action": "new", "doc_type": "N",
                "title": "0370 4세트 신규 등록 확인",
                "content": content,
            },
            headers={"Authorization": "Bearer dummy-token"},
        )

    assert resp.status_code == 201, resp.text
    data = resp.json()
    summary = data["change_summary"]
    assert summary["changed"] is True and summary["before"] is None
    assert summary["after"]["lines"] == 7 and summary["after"]["section_total"] == 2
    assert summary["lines_added"] == 7 and summary["lines_removed"] == 0
    assert [s["heading_path"] for s in summary["sections_added"]] == [
        ["1. 새 구간"], ["2. 둘째 구간"],
    ]
    assert summary["sections_removed"] == [] and summary["sections_unchanged"] == 0
    assert "worktree_untracked" not in data, "N is not a source-mutating document type"
    assert f"@r0#L" in summary["sections_added"][0]["ref"]
    # Summary is response-only: no new table or column.
    from flowgate.workspace.document.repository import documents as db_docs
    assert "change_summary" not in (db_docs.get_by_id(data["doc_id"]) or {})
