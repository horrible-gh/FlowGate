"""Regression: review-request tokens must be scoped "review", not "edit".

Covers the regression.0001 ("copying a review mention let you modify the document") whose
root cause was that request_review issued an action_scope="edit"
token while advertising "review", so the recipient could replay it as action:edit
and overwrite the target document.

Two invariants are locked here:
  1. request_review() issues an action_scope="review" token (matches its advertised
     scope), so it can no longer pass _handle_edit's `!= "edit"` scope guard.
  2. _handle_review enforces `action_scope == "review"`, so an edit/new token can no
     longer be replayed as a review (and the normal review path still works).
"""
from __future__ import annotations

import os
from unittest.mock import MagicMock
import pytest

from inbox_client import post_inbox as _raw_post_inbox
from store_transaction_support import build_live_sqlite_db, install_live_sqlite_store

os.environ.setdefault("TESTING", "1")

# invariants 2 and 3 below are about who the inbox lets
# through, which is an HTTP-level contract. They used to assert it by calling the private
# `_handle_review` / `_handle_edit` under `asyncio.run(...)`, and broke when those became
# plain `def`s dispatched onto a worker thread — while the 403s they guard never moved.
# Posting to /api/v1/inbox checks the same refusals at the boundary an attacker actually
# reaches, and the `action` key each body now carries is what routes it there.


def post_inbox(body: dict):
    """Submit legacy review cases through the mandatory dry-run preflight."""
    if body.get("action") == "review" and not body.get("dry_run") and not body.get("receipt"):
        candidate = dict(body, dry_run=True)
        dry = _raw_post_inbox(candidate)
        if dry.status_code != 200:
            return dry
        body = dict(body, receipt=dry.json()["receipt"])
    return _raw_post_inbox(body)


# ── Invariant 1: request_review issues a review-scoped token ───────────────────────────
def test_request_review_issues_review_scope(monkeypatch):
    from flowgate.flow.workflow.decision import service

    doc = {
        "doc_id": "flowgate.default.0057.0001-B",
        "project_id": "flowgate",
        "group_id": "flowgate.default.0057",
        "module": "default",
        "type_code": "B",
        "seq": 1,
        "title": "Bug",
    }
    monkeypatch.setattr(service.db_documents, "get_by_id", lambda _doc_id: doc)
    monkeypatch.setattr(service.db_documents, "fetch_recent_group_docs", lambda **_kw: [])
    monkeypatch.setattr(service.mention_service, "build_review_mention", lambda **_kw: "MENTION")
    issue = MagicMock(return_value={
        "raw_token": "review-token",
        "token_id": "tok-1",
        "expires_at": "2026-06-15T00:00:00+00:00",
        "scratch_dir": "C:/scratch/tok-1",
    })
    monkeypatch.setattr(service.token_service, "issue", issue)

    result = service.request_review(
        doc_id=doc["doc_id"],
        issued_to="user-1",
        api_base_url="http://localhost/flowgate/api/v1",
    )

    # The issued scope must be "review" — NOT "edit" (the the regression.0001 defect).
    assert issue.call_args.kwargs["action_scope"] == "review"
    # And the advertised scope in the response must match what was actually issued.
    assert result["action_scope"] == "review"


# ── Invariant 2: _handle_review enforces the review scope ───────────────────────────────
def _review_body() -> dict:
    return {
        "action": "review",
        "project": "flowgate",
        "doc_id": "flowgate.default.0057.0001-B",
        "verdict": "pass",
        "findings": [],
        "comment": "ok",
    }


def test_handle_review_rejects_non_review_scope_token(monkeypatch):
    """An edit-scoped token replayed as action:review is now rejected (403)."""
    from flowgate.workspace.document.inbox import routes as inbox_routes

    monkeypatch.setattr(inbox_routes.token_service, "verify", lambda _raw: {
        "token_id": "tok-1",
        "project": "flowgate",
        "issued_to": "user-1",
        "action_scope": "edit",  # the dangerous case from the review.0003
        "doc_ref": "flowgate.default.0057.0001-B",
    })

    resp = post_inbox(_review_body())
    assert resp.status_code == 403
    assert resp.json()["error_message"] == "Context binding mismatch. Use the correct token."


def test_handle_review_accepts_review_scope_token(monkeypatch, tmp_path):
    """The normal review path still works with a review-scoped token (no regression)."""
    from flowgate.workspace.document.inbox import routes as inbox_routes

    from flowgate.workspace.document.repository import document_reviews as db_reviews

    monkeypatch.setattr(inbox_routes.token_service, "verify", lambda _raw: {
        "token_id": "tok-1",
        "project": "flowgate",
        "issued_to": "user-1",
        "action_scope": "review",
        "doc_ref": "flowgate.default.0057.0001-B",
    })
    monkeypatch.setattr(inbox_routes, "has_permission", lambda *_a, **_k: True)
    monkeypatch.setattr(inbox_routes.db_docs, "get_by_id", lambda _id: {
        "doc_id": "flowgate.default.0057.0001-B",
        "group_id": "flowgate.default.0057",
        "revision_no": 0,
        "title": "Bug",
    })
    insert = MagicMock()
    monkeypatch.setattr(db_reviews, "insert_review", insert)
    monkeypatch.setattr(inbox_routes.token_service, "consume", MagicMock())
    # The receipt row is durable and FK-bound, so preflight needs a migrated store
    # containing the token, project and document named by this regression case.
    db = build_live_sqlite_db(tmp_path / "flowgate.db")
    now = "2026-09-12T00:00:00+09:00"
    db.conn.execute(
        "INSERT INTO projects (project_id, project_name, created_at, updated_at) "
        "VALUES (?, ?, ?, ?)",
        ("flowgate", "FlowGate", now, now),
    )
    db.conn.execute(
        "INSERT INTO groups (group_id, project_id, module, title, status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("flowgate.default.0057", "flowgate", "default", "Review group",
         "in_progress", now, now),
    )
    db.conn.execute(
        "INSERT INTO documents (doc_id, project_id, group_id, type_code, seq, title, "
        "revision_no, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("flowgate.default.0057.0001-B", "flowgate", "flowgate.default.0057",
         "B", 1, "Bug", 0, now, now),
    )
    db.conn.execute(
        "INSERT INTO users (user_id, username, email, password, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        ("user-1", "reviewer-0057", "reviewer-0057@example.com", "hashed", now, now),
    )
    db.conn.execute(
        "INSERT INTO tokens (token_id, hash, pepper_id, project, doc_ref, action_scope, "
        "issued_to, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("tok-1", "hash-0057", "p1", "flowgate", "flowgate.default.0057.0001-B",
         "review", "user-1", now, "2036-09-12T00:00:00+09:00"),
    )
    db.conn.commit()
    install_live_sqlite_store(monkeypatch, db)

    resp = post_inbox(_review_body())
    assert resp.status_code == 201, resp.text
    insert.assert_called_once()


# ── Invariant 3: the tokens schema actually persists a "review" scope ───────────────────
def test_tokens_table_accepts_review_scope(all_migrations_db):
    """A "review" action_scope must survive the real INSERT (migration 042).

    Invariant 1 above mocks token_service.issue, so it proves request_review *asks* for
    "review" but never touches the DB. The live defect was downstream: the tokens
    table CHECK from migration 036 only allowed ('new','edit','workflow_decide'), so the
    real INSERT raised IntegrityError → /documents/review-request returned 500. This
    exercises the migrated schema end-to-end so the schema/code mismatch can't recur.
    """
    conn = all_migrations_db
    # __SYSTEM__ project + usr_admin user are seeded by the conftest fixture; group_id
    # is nullable, so this is a minimal FK-satisfying token row.
    conn.execute(
        "INSERT INTO tokens "
        "(token_id, hash, pepper_id, project, group_id, doc_ref, action_scope, "
        " issued_to, created_at, expires_at) "
        "VALUES (?, ?, ?, ?, NULL, ?, 'review', ?, datetime('now'), datetime('now', '+8 hours'))",
        ["tok_review_scope_test", "hash_review_scope_test", "p1",
         "__SYSTEM__", "flowgate.default.0057.0005-TR", "usr_admin"],
    )
    row = conn.execute(
        "SELECT action_scope FROM tokens WHERE token_id = ?",
        ["tok_review_scope_test"],
    ).fetchone()
    assert row is not None and row["action_scope"] == "review"
    # Clean up so the session-scoped fixture stays reusable.
    conn.execute("DELETE FROM tokens WHERE token_id = ?", ["tok_review_scope_test"])
    conn.commit()


# ── Invariant 2 (reverse direction): a review token cannot edit ────────────────────────
def test_handle_edit_rejects_review_scope_token(monkeypatch):
    """The original exploit: a review token used for action:edit is rejected (403).

    This is what closes the regression.0001 end-to-end — _handle_edit's existing `!= "edit"`
    scope guard now sees a "review" scope and refuses the overwrite.
    """
    from flowgate.workspace.document.inbox import routes as inbox_routes

    monkeypatch.setattr(inbox_routes.token_service, "verify", lambda _raw: {
        "token_id": "tok-1",
        "project": "flowgate",
        "issued_to": "user-1",
        "action_scope": "review",
        "doc_ref": "flowgate.default.0057.0001-B",
    })
    monkeypatch.setattr(inbox_routes, "has_permission", lambda *_a, **_k: True)

    body = {
        "action": "edit",
        "project": "flowgate",
        "module": "default",
        "group_name": "flowgate.default.0057",
        "doc_id": "flowgate.default.0057.0001-B",
        "edit_reason": "worker_self",
        "content": "ATTACKER OVERWRITE",
    }
    resp = post_inbox(body)
    assert resp.status_code == 403
    assert resp.json()["error_message"] == "Context binding mismatch. Use the correct token."


@pytest.fixture(autouse=True)
def scope_routing_store(monkeypatch):
    from store_transaction_support import install_null_transaction_store
    from flowgate.workspace.document.inbox import routes as inbox_routes
    install_null_transaction_store(monkeypatch)
    monkeypatch.setattr(inbox_routes.db_docs, "get_by_id", lambda doc_id: {
        "doc_id":doc_id, "group_id":"flowgate.default.0057", "project_id":"flowgate",
        "revision_no":0, "type_code":"B", "module":"default", "status":"open", "title":"Bug",
    })
